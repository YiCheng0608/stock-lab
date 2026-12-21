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

Off (``STOCK_API_CACHE=0``) every request is computed again and no shared header is sent (the rollback of #1666);
personal routes still say ``no-store``. ``STOCK_API_CACHE_TTL_SECONDS`` (default 300) bounds how long an entry lives even
when nothing changed, for the few views that read the clock; ``STOCK_API_CACHE_MAX_ENTRIES`` (default 512) and
``STOCK_API_CACHE_MAX_BYTES`` (default 64 MiB of bodies) bound memory.
Both are read on every request, so a test or an operator can turn the cache off without a restart of the module.
"""

from __future__ import annotations

import hashlib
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
                entry = CACHE.get(key, _number(TTL_ENV, DEFAULT_TTL_SECONDS))
                if entry is not None:
                    perf_timing.mark_cache(True)
                    response = Response(content=entry.body, media_type=entry.media_type)
                    return _shared_headers(
                        response, entry.etag, entry.data_date, entry.data_version, "hit"
                    )
                perf_timing.mark_cache(False)
                response = await handler(request)
                body = getattr(response, "body", None)
                if response.status_code != 200 or not isinstance(body, bytes):
                    return response
                media_type = response.media_type or "application/json"
                CACHE.put(
                    key,
                    Entry(
                        body,
                        media_type,
                        etag,
                        data_date,
                        data_version,
                        time.monotonic(),
                    ),
                    int(_number(MAX_ENTRIES_ENV, DEFAULT_MAX_ENTRIES)),
                    int(_number(MAX_BYTES_ENV, DEFAULT_MAX_BYTES)),
                )
                return _shared_headers(response, etag, data_date, data_version, "miss")

            return cached_handler

    return CachedRoute
