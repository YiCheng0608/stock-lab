"""Shared response cache and cache headers of the product API (#1666; rules: docs/spec/api_cache.md).

Installed on the API router as its ``route_class`` (``CachedRoute``), so it needs no middleware and no change in
``app.main``. Every route falls in one of three classes, decided on its route template (``/api/stocks/{exchange}/{symbol}``):

* **shared** (``SHARED_ROUTES``): market data that is the same for whoever asks. A GET's 200 JSON body is kept in this
  process under a key of the request's own path (path parameters included), the sorted query, the data date, the
  program version, the write stamp, the Taipei calendar day and the database; any one of them changing is a miss. The
  answer carries ``ETag`` (the key's hash), ``X-Data-Date``, ``X-Data-Version`` and ``Cache-Control: private, no-cache``
  (the browser revalidates, no proxy keeps it); an ``If-None-Match`` naming the current tag, weak (``W/``, as nginx's gzip
  rewrites it) or strong, is a 304 without computing anything. A shared route asked with a personal filter
  (``PERSONAL_QUERY``) is answered as personal. A few shared answers carry fields derived from holdings, plans or the
  watchlist (``PERSONAL_FIELD_ROUTES``): the write stamp moves on every such save, and the front end marks them stale
  after its own writes.
* **personal** (``PERSONAL_ROUTES``): holdings, tracking plans, the risk setting and anything built from them. Never
  kept; ``Cache-Control: private, no-store`` so no proxy or browser cache keeps it either.
* everything else: unchanged.

The write stamp (``write_stamp``) is the database file's and its WAL's size and modification time (every commit by any
process, the scheduler's daily included, moves one of them) plus a count of this process's own committed writes on the
same engine (the only signal an in-memory database has). The data date is the navbar's (``/api/data-date``), read once
per stamp. The program version is ``STOCK_GIT_HEAD``, else ``STOCK_IMAGE_TAG``, else ``dev``.

Requests for the same key that come while one is computing wait for its answer (#1794); when it fails, or its answer is
not one to keep, each computes its own. ``HomePrewarm`` asks this app for the home page's shared answers once the
database has been quiet for a moment, through the same route, handler and key as a browser's request, so the page
opens on a hit; it is off unless ``STOCK_HOME_PREWARM`` is on (docker-compose.yml turns it on).

Off (``STOCK_API_CACHE=0``) every request is computed again and no shared header is sent (the rollback of #1666);
personal routes still say ``no-store``. ``STOCK_API_CACHE_TTL_SECONDS`` (default 300) bounds how long an entry lives even
when nothing changed, for the few views that read the clock; ``STOCK_API_CACHE_MAX_ENTRIES`` (default 512) and
``STOCK_API_CACHE_MAX_BYTES`` (default 64 MiB of bodies) bound memory.
Both are read on every request, so a test or an operator can turn the cache off without a restart of the module.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import os
import threading
import time
import weakref
from collections import OrderedDict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import timedelta
from itertools import count
from typing import Any

from fastapi.routing import APIRoute
from sqlalchemy import event
from sqlalchemy.engine import Engine
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import Response

from . import perf_timing
from .clock import utcnow

logger = logging.getLogger("stock_lab.cache")

ENABLED_ENV = "STOCK_API_CACHE"
TTL_ENV = "STOCK_API_CACHE_TTL_SECONDS"
MAX_ENTRIES_ENV = "STOCK_API_CACHE_MAX_ENTRIES"
MAX_BYTES_ENV = "STOCK_API_CACHE_MAX_BYTES"
DEFAULT_TTL_SECONDS = 300.0
DEFAULT_MAX_ENTRIES = 512
# The api container has mem_limit 1g; a 1,500-bar answer is a few hundred KB.
DEFAULT_MAX_BYTES = 64 * 1024 * 1024
VERSION_ENVS = ("STOCK_GIT_HEAD", "STOCK_IMAGE_TAG")

DATA_DATE_HEADER = "X-Data-Date"
DATA_VERSION_HEADER = "X-Data-Version"
CACHE_STATUS_HEADER = "X-Cache"
# Read by the front end across origins (configure_cors exposes them).
EXPOSED_HEADERS = ("ETag", DATA_DATE_HEADER, DATA_VERSION_HEADER, CACHE_STATUS_HEADER)
# private: the browser may keep and revalidate it, no proxy stores it (PERSONAL_FIELD_ROUTES carry personal fields).
SHARED_CACHE_CONTROL = "private, no-cache"
PERSONAL_CACHE_CONTROL = "private, no-store"
PERSONAL_VARY = "Authorization, Cookie"

# Route templates (with the /api prefix) whose answer holds no holding, plan, setting or watchlist choice.
SHARED_ROUTES = frozenset(
    {
        "/api/data-date",
        "/api/home/summary",
        "/api/stocks",
        "/api/stocks/{exchange}/{symbol}/bars",
        "/api/themes",
        "/api/theme-heat",
        "/api/candidates",
        "/api/mainstream",
        "/api/h2",
        "/api/strategy-lists/{strategy}",
        "/api/glossary",
        "/api/compare",
        "/api/workbench/flow",
        "/api/workbench/hot-stocks",
    }
)
# Shared routes whose answer also carries fields derived from holdings, tracking plans or the watchlist
# (instrument_dict's is_watchlisted, decision's hold_observe / reduce_exit, candidate_view's open_plan_id). Kept shared:
# the write stamp changes the key on every save, and the front end marks these stale after its own writes
# (docs/spec/api_cache.md 欄位).
PERSONAL_FIELD_ROUTES = frozenset({"/api/stocks", "/api/candidates"})
# Route templates whose answer is built from holdings, tracking plans, the risk setting or the watchlist.
PERSONAL_ROUTES = frozenset(
    {
        "/api/home/holdings",
        "/api/dashboard",
        "/api/ai-list",
        "/api/ai-list/trace",
        "/api/settings/risk",
        "/api/actions",
        "/api/actions/{exchange}/{symbol}",
        "/api/stocks/{exchange}/{symbol}",
        "/api/portfolio",
        "/api/portfolio/{position_id}",
        "/api/tracking",
        "/api/tracking/plans/{plan_id}",
        "/api/tracking/plans/{plan_id}/cancel",
        "/api/tracking/{signal_key}",
        "/api/workbench/mine",
    }
)
# A shared route asked with one of these (any value but false) answers for this user's watchlist: personal.
PERSONAL_QUERY = frozenset({"watchlist_only", "held_only"})
FALSE_VALUES = frozenset({"", "0", "false", "False", "no", "off"})

# A request waits this long for the one computing the same answer, then computes its own: longer than the slowest opening
# seen (11 s), so it only ends a wait for a computation that is stuck.
FLIGHT_WAIT_SECONDS = 20.0

# ---- the home page's answers computed ahead (#1794) ----
PREWARM_ENV = "STOCK_HOME_PREWARM"
PREWARM_ON = ("on", "1", "true", "yes")
PREWARM_OFF = ("", "off", "0", "false", "no")
# The shared requests of the home page, exactly as the browser sends them (tools/perf/requests.json's ``home`` page).
HOME_SHARED_REQUESTS = (
    "/api/data-date",
    "/api/home/summary",
    "/api/candidates",
    "/api/themes?board=industry&limit=5",
)
PREWARM_POLL_SECONDS = 2.0
# The write stamp must have stood still this long: a daily commits again and again.
PREWARM_SETTLE_SECONDS = 6.0
# Two rounds never start closer than this, whatever is written.
PREWARM_MIN_INTERVAL_SECONDS = 30.0
# With nothing written, a round again at this share of the TTL, before the entries expire; a round leaves alone an entry
# younger than PREWARM_FRESH_SHARE, which then lasts past the next round (0.2 + 0.7 < 1).
PREWARM_REFRESH_SHARE = 0.7
# While rounds keep failing the pause doubles from the shortest interval up to this.
PREWARM_MAX_BACKOFF_SECONDS = 600.0
PREWARM_FRESH_SHARE = 0.2
# Set in the ASGI scope of a prewarm request, never from a header.
PREWARM_SCOPE_KEY = "stock_lab.home_prewarm"

WRITE_VERBS = ("INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER")


def enabled() -> bool:
    return os.environ.get(ENABLED_ENV, "1").strip().lower() not in {
        "0",
        "false",
        "no",
        "off",
    }


def _number(env: str, default: float) -> float:
    try:
        value = float(os.environ.get(env, ""))
    except ValueError:
        return default
    return value if value > 0 else default


def program_version() -> str:
    for name in VERSION_ENVS:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return "dev"


def taipei_day() -> str:
    return (utcnow() + timedelta(hours=8)).date().isoformat()


# ---- write stamp ----

_WROTE = "_stock_lab_cache_wrote"
_tokens = count(1)
_engines: weakref.WeakKeyDictionary[Engine, list[int]] = weakref.WeakKeyDictionary()
_engines_lock = threading.Lock()


def _engine_state(engine: Engine) -> list[int]:
    """[unique token, committed write count] of an engine; the token never repeats even if the object id does."""
    with _engines_lock:
        state = _engines.get(engine)
        if state is None:
            state = _engines[engine] = [next(_tokens), 0]
        return state


def _after_cursor_execute(conn, _cursor, statement, _parameters, _context, _many):
    if isinstance(statement, str) and statement.lstrip()[:7].upper().startswith(
        WRITE_VERBS
    ):
        conn.info[_WROTE] = True


def _on_commit(conn):
    if conn.info.pop(_WROTE, False):
        state = _engine_state(conn.engine)
        with _engines_lock:
            state[1] += 1


def _on_rollback(conn):
    conn.info.pop(_WROTE, None)


_listening = False


def install_write_listeners() -> None:
    """Count committed writes on every Engine (the app's and any a test builds); idempotent."""
    global _listening
    if _listening:
        return
    event.listen(Engine, "after_cursor_execute", _after_cursor_execute)
    event.listen(Engine, "commit", _on_commit)
    event.listen(Engine, "rollback", _on_rollback)
    _listening = True


def _file_signature(engine: Engine) -> tuple[int, ...]:
    url = engine.url
    database = url.database or ""
    if (
        url.get_backend_name() != "sqlite"
        or not database
        or database == ":memory:"
        or "mode=memory" in str(url)
    ):
        return ()
    signature: list[int] = []
    for path in (database, database + "-wal"):
        try:
            stat = os.stat(path)
        except OSError:
            signature.extend((-1, -1))
        else:
            signature.extend((stat.st_size, stat.st_mtime_ns))
    return tuple(signature)


def write_stamp(engine: Engine) -> tuple[int, tuple[int, ...], int]:
    """(engine token, file signature, this process's committed writes): any commit since moves it."""
    token, writes = _engine_state(engine)
    return token, _file_signature(engine), writes


# ---- the store ----


@dataclass(frozen=True)
class Entry:
    body: bytes
    media_type: str
    etag: str
    data_date: str | None
    data_version: str
    stored: float


class ResponseCache:
    """An LRU of shared answers; the key already says everything that makes an answer stale."""

    def __init__(self) -> None:
        self._entries: OrderedDict[str, Entry] = OrderedDict()
        self._bytes = 0
        self._lock = threading.Lock()
        # (engine token, file signature, writes) -> data date, so the date costs one query per write.
        self._dates: OrderedDict[tuple, str | None] = OrderedDict()

    def get(self, key: str, ttl: float) -> Entry | None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            if time.monotonic() - entry.stored > ttl:
                self._bytes -= len(self._entries.pop(key).body)
                return None
            self._entries.move_to_end(key)
            return entry

    def age(self, key: str) -> float | None:
        """Seconds since KEY was stored, or None; does not count as a use."""
        with self._lock:
            entry = self._entries.get(key)
            return None if entry is None else time.monotonic() - entry.stored

    def put(
        self, key: str, entry: Entry, max_entries: int, max_bytes: int | None = None
    ) -> None:
        limit = DEFAULT_MAX_BYTES if max_bytes is None else max_bytes
        with self._lock:
            if len(entry.body) > limit:
                return
            old = self._entries.pop(key, None)
            if old is not None:
                self._bytes -= len(old.body)
            self._entries[key] = entry
            self._bytes += len(entry.body)
            while len(self._entries) > max_entries or self._bytes > limit:
                _, dropped = self._entries.popitem(last=False)
                self._bytes -= len(dropped.body)

    def size(self) -> int:
        """Bytes of the kept bodies."""
        with self._lock:
            return self._bytes

    def data_date(self, stamp: tuple, read: Callable[[], str | None]) -> str | None:
        with self._lock:
            if stamp in self._dates:
                return self._dates[stamp]
        value = read()
        with self._lock:
            self._dates[stamp] = value
            while len(self._dates) > 64:
                self._dates.popitem(last=False)
        return value

    def keys(self) -> list[str]:
        with self._lock:
            return list(self._entries)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._bytes = 0
            self._dates.clear()


CACHE = ResponseCache()


def route_class(path: str, query: Iterable[tuple[str, str]] = ()) -> str:
    """'shared', 'personal' or 'other' for a route template and its query."""
    if path in PERSONAL_ROUTES:
        return "personal"
    if path in SHARED_ROUTES:
        if any(
            name in PERSONAL_QUERY and value not in FALSE_VALUES
            for name, value in query
        ):
            return "personal"
        return "shared"
    return "other"


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# Per event loop (the api has one; each TestClient its own): the answers being computed, by cache key.
_flights: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[str, asyncio.Future]
] = weakref.WeakKeyDictionary()


def _loop_flights() -> dict[str, asyncio.Future]:
    return _flights.setdefault(asyncio.get_running_loop(), {})


async def _computed_by_another(key: str) -> Entry | None:
    """The answer of the request already computing KEY, once it is done; None without one, when it gave none, or when
    it is not done within FLIGHT_WAIT_SECONDS."""
    running = _loop_flights().get(key)
    if running is None:
        return None
    # wait, not await: a waiter that is cancelled must not cancel the future the others wait for.
    done, _ = await asyncio.wait({running}, timeout=FLIGHT_WAIT_SECONDS)
    return running.result() if done else None


@contextlib.contextmanager
def _flight(key: str):
    """Announce that this request computes KEY; whatever happens, the ones waiting are let go."""
    flights = _loop_flights()
    future = asyncio.get_running_loop().create_future()
    leads = flights.setdefault(key, future) is future
    try:
        yield future
    finally:
        if leads:
            del flights[key]
        if not future.done():
            future.set_result(None)


def cache_key(
    path: str, query: Iterable[tuple[str, str]], data_date: str | None, stamp: tuple
) -> str:
    """Every input a shared answer depends on; ``query`` is sorted so its order does not matter."""
    parts = [
        path,
        repr(sorted(query)),
        f"date={data_date}",
        f"version={program_version()}",
        f"stamp={stamp!r}",
        f"day={taipei_day()}",
    ]
    return "\n".join(parts)


def _etag_matches(header: str | None, etag: str) -> bool:
    if not header:
        return False
    # Weak comparison (RFC 9110 8.8.3.2): nginx's gzip turns the strong tag into W/"…", which the browser sends back.
    tags = [tag.strip() for tag in header.split(",")]
    return any(tag == "*" or tag.removeprefix("W/") == etag for tag in tags)


def _personal(response: Response) -> Response:
    response.headers["Cache-Control"] = PERSONAL_CACHE_CONTROL
    response.headers["Vary"] = PERSONAL_VARY
    return response


def _shared_headers(
    response: Response,
    entry_etag: str,
    data_date: str | None,
    data_version: str,
    status: str,
) -> Response:
    response.headers["Cache-Control"] = SHARED_CACHE_CONTROL
    response.headers["ETag"] = entry_etag
    response.headers[DATA_DATE_HEADER] = data_date or ""
    response.headers[DATA_VERSION_HEADER] = data_version
    response.headers[CACHE_STATUS_HEADER] = status
    return response


class CacheContext:
    """What a shared request needs from the database: its engine and its data date (one session, opened in a thread)."""

    def __init__(
        self,
        session_provider: Callable[[Request], Any],
        read_data_date: Callable[[Any], str | None],
    ):
        self.session_provider = session_provider
        self.read_data_date = read_data_date

    def prepare(self, request: Request) -> tuple[str | None, tuple]:
        provider = self.session_provider(request)
        generator = provider()
        try:
            session = next(generator)
            engine = session.get_bind()
            stamp = write_stamp(engine)
            data_date = CACHE.data_date(stamp, lambda: self.read_data_date(session))
            return data_date, stamp
        finally:
            generator.close()


def _refreshes(request: Request, key: str, ttl: float) -> bool:
    """A prewarm request computes again an entry that would expire before the next round; others never do."""
    if not request.scope.get(PREWARM_SCOPE_KEY):
        return False
    age = CACHE.age(key)
    return age is not None and age > ttl * PREWARM_FRESH_SHARE


def build_route_class(context: CacheContext) -> type[APIRoute]:
    install_write_listeners()

    class CachedRoute(APIRoute):
        def get_route_handler(self):
            handler = super().get_route_handler()
            path = self.path
            if path not in SHARED_ROUTES and path not in PERSONAL_ROUTES:
                return handler

            async def cached_handler(request: Request) -> Response:
                query = list(request.query_params.multi_items())
                kind = route_class(path, query)
                if kind == "personal" or request.method != "GET":
                    response = await handler(request)
                    return _personal(response) if kind == "personal" else response
                if not enabled():
                    return await handler(request)
                data_date, stamp = await run_in_threadpool(context.prepare, request)
                # The request's own path, not the route template: /strategy-lists/h2 and /x4 are two answers.
                key = cache_key(request.url.path, query, data_date, stamp)
                digest = _hash(key)
                etag = f'"{digest[:32]}"'
                data_version = _hash(
                    f"{program_version()}\n{data_date}\n{stamp!r}\n{taipei_day()}"
                )[:16]
                if _etag_matches(request.headers.get("if-none-match"), etag):
                    perf_timing.mark_cache(True)
                    return _shared_headers(
                        Response(status_code=304),
                        etag,
                        data_date,
                        data_version,
                        "revalidated",
                    )
                ttl = _number(TTL_ENV, DEFAULT_TTL_SECONDS)
                entry = None
                if not _refreshes(request, key, ttl):
                    entry = CACHE.get(key, ttl)
                if entry is None:
                    entry = await _computed_by_another(key)
                if entry is not None:
                    perf_timing.mark_cache(True)
                    response = Response(content=entry.body, media_type=entry.media_type)
                    return _shared_headers(
                        response, entry.etag, entry.data_date, entry.data_version, "hit"
                    )
                perf_timing.mark_cache(False)
                with _flight(key) as flight:
                    response = await handler(request)
                    body = getattr(response, "body", None)
                    if response.status_code != 200 or not isinstance(body, bytes):
                        return response
                    media_type = response.media_type or "application/json"
                    entry = Entry(
                        body,
                        media_type,
                        etag,
                        data_date,
                        data_version,
                        time.monotonic(),
                    )
                    CACHE.put(
                        key,
                        entry,
                        int(_number(MAX_ENTRIES_ENV, DEFAULT_MAX_ENTRIES)),
                        int(_number(MAX_BYTES_ENV, DEFAULT_MAX_BYTES)),
                    )
                    flight.set_result(entry)
                return _shared_headers(response, etag, data_date, data_version, "miss")

            return cached_handler

    return CachedRoute


# ---- the home page's shared answers, computed ahead (#1794) ----


def prewarm_enabled(environ=os.environ) -> bool:
    """STOCK_HOME_PREWARM; unset is off (tests, a bare uvicorn), an unknown value stops the API, naming it."""
    raw = environ.get(PREWARM_ENV, "").strip().lower()
    if raw in PREWARM_ON:
        return True
    if raw in PREWARM_OFF:
        return False
    raise ValueError(
        f"{PREWARM_ENV}: {environ.get(PREWARM_ENV)!r} is not one of on, off, 1, 0, true, false, yes, no"
    )


class HomePrewarm:
    """Keeps the home page's shared answers in the cache while nobody asks (docs/spec/api_cache.md 首頁預先算好).

    A round sends HOME_SHARED_REQUESTS one after another to APP itself, as GETs: the route, the handler, the key and the
    session (closed at the end of each) are a browser request's. A round starts when the write stamp (or the Taipei
    day) is new and has stood still for SETTLE_SECONDS, or when the entries near their TTL, and never sooner than
    MIN_INTERVAL_SECONDS after the last one. A failed round is one warning; the next try is a later round, and while
    they keep failing the pause doubles and only the first warning carries the traceback.
    """

    def __init__(self, app, engine: Engine) -> None:
        self.app = app
        self.engine = engine
        self._seen: tuple | None = None
        self._seen_at = 0.0
        self._warmed: tuple | None = None
        self._last_round: float | None = None
        self._failed_rounds = 0
        self._turn_failing = False

    async def run(self) -> None:
        while True:
            await asyncio.sleep(PREWARM_POLL_SECONDS)
            try:
                await self.tick()
            except Exception:  # noqa: BLE001 - without it the page is computed on request, as before
                # A turn comes every two seconds: one warning until a turn works again.
                if not self._turn_failing:
                    logger.warning("home prewarm skipped a turn", exc_info=True)
                self._turn_failing = True
            else:
                self._turn_failing = False

    async def tick(self) -> bool:
        """One look at the write stamp; True when it ran a round."""
        if not enabled():
            return False
        now = time.monotonic()
        state = (await run_in_threadpool(write_stamp, self.engine), taipei_day())
        if state != self._seen:
            self._seen, self._seen_at = state, now
        if now - self._seen_at < PREWARM_SETTLE_SECONDS:
            return False
        if self._last_round is not None:
            since = now - self._last_round
            if since < self._pause():
                return False
            ttl = _number(TTL_ENV, DEFAULT_TTL_SECONDS)
            if state == self._warmed and since < ttl * PREWARM_REFRESH_SHARE:
                return False
        self._last_round = now
        self._warmed = state if await self.round() else None
        return True

    def _pause(self) -> float:
        """Seconds between two rounds: the shortest interval, doubled for each failure in a row after the first."""
        doubled = PREWARM_MIN_INTERVAL_SECONDS * 2 ** min(
            max(self._failed_rounds - 1, 0), 10
        )
        return max(
            PREWARM_MIN_INTERVAL_SECONDS, min(doubled, PREWARM_MAX_BACKOFF_SECONDS)
        )

    async def round(self) -> bool:
        """Every request once; False (one warning) when any of them gave no answer to keep."""
        failed: list[str] = []
        error: Exception | None = None
        for target in HOME_SHARED_REQUESTS:
            try:
                status = await self._get(target)
            except Exception as exc:  # noqa: BLE001 - one bad answer must not cost the others
                failed.append(target)
                error = error or exc
            else:
                if status != 200:
                    failed.append(f"{target} ({status})")
        if failed:
            logger.warning(
                "home prewarm failed: %s",
                ", ".join(failed),
                exc_info=None if self._failed_rounds else error,
            )
            self._failed_rounds += 1
        else:
            self._failed_rounds = 0
        return not failed

    async def _get(self, target: str) -> int | None:
        path, _, query = target.partition("?")
        status: list[int] = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            if message["type"] == "http.response.start":
                status.append(message["status"])

        await self.app(
            {
                "type": "http",
                "asgi": {"version": "3.0", "spec_version": "2.3"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": path,
                "raw_path": path.encode("ascii"),
                "query_string": query.encode("ascii"),
                "root_path": "",
                "headers": [(b"host", b"127.0.0.1")],
                "client": ("127.0.0.1", 0),
                "server": ("127.0.0.1", 0),
                # Not a page someone opened: no timing line (docs/ops/PERF_TIMING.md).
                perf_timing.TIMED_SCOPE_KEY: True,
                PREWARM_SCOPE_KEY: True,
            },
            receive,
            send,
        )
        return status[0] if status else None


@contextlib.asynccontextmanager
async def home_prewarm(app, engine: Engine):
    """Runs HomePrewarm while the API is up; nothing when it or the cache is off."""
    if not prewarm_enabled() or not enabled():
        yield None
        return
    task = asyncio.create_task(HomePrewarm(app, engine).run())
    try:
        yield task
    finally:
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
