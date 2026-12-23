"""Per-request timing of the product API (#1662): route template, status, first byte, total, SQL count and time.

Installed by ``app.main`` only when ``STOCK_PERF_TIMING`` is on (``config.perf_timing_enabled``); off, neither the
middleware nor the SQLAlchemy listeners exist and the API is what it was before. Fields and the benchmark that reads
them: docs/ops/PERF_TIMING.md.

One JSON line per request on stdout (``docker compose logs api``), ``"kind": "api_timing"``, and the same line appended to
``<data>/logs/perf/api-YYYYMMDD.jsonl`` (Taipei day; #1668), which the scheduler's perf-rollup job sums into
``perf_rollups`` and deletes after 14 days (``app.perf_trend``). What a line holds is fixed by ``record_line``: the route
template (``/api/stocks/{exchange}/{symbol}``, never the path or its values), the method, the status, the outcome, the
times, the SQL count and time, the cache field, the program version and a correlation id. The id is the proxy's
``X-Request-Id`` (nginx's random ``$request_id``) when it is 32 lowercase hex digits, else a fresh random one; it says
nothing about who asked. No query string, header, body, account, holding or setting is read into a line.

``proc_cpu_ms`` and ``proc_majflt`` say why a page was slow (#1794): the CPU time and the major page faults (memory read
back from disk) of the whole api process between the request's start and end. Requests sent together share them, so
they are not one request's own.

The SQL listeners count the statements a request's own context sends (a ``ContextVar`` that the threadpool running sync
handlers and dependencies copies), so the scheduler or another request on the same engine is not counted.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import sys
import time
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

try:
    import resource
except ImportError:  # Windows, where only the tests run
    resource = None

from sqlalchemy import event
from sqlalchemy.engine import Engine

REQUEST_ID_HEADER = b"x-request-id"
REQUEST_ID = re.compile(r"[0-9a-f]{32}")
UNMATCHED_ROUTE = "(unmatched)"
LOG_KIND = "api_timing"
# 2 (#1668): ``ver``, the program version. 3 (#1794): ``proc_cpu_ms``, ``proc_majflt``.
LOG_VERSION = 3
# Where the lines are kept for the trend: <data>/logs/perf (app.perf_trend reads, the perf-rollup job deletes).
PERF_LOG_SUBDIR = ("logs", "perf")
API_LOG_PREFIX = "api-"
TAIPEI = timezone(timedelta(hours=8))
TIMED_SCOPE_KEY = "stock_lab.perf_timed"

logger = logging.getLogger("stock_lab.perf")


@dataclass
class RequestTiming:
    sql_count: int = 0
    sql_seconds: float = 0.0
    # None until a later task's cache says hit (True) or miss (False) (#1663～#1666).
    cache: bool | None = None


def process_usage() -> tuple[float, int | None]:
    """(CPU seconds, major page faults) of this process so far; the faults are None where the system does not say."""
    faults = resource.getrusage(resource.RUSAGE_SELF).ru_majflt if resource else None
    return time.process_time(), faults


_current: ContextVar[RequestTiming | None] = ContextVar(
    "stock_lab_request_timing", default=None
)


def current() -> RequestTiming | None:
    """This request's timing, or None outside a timed request (timing off, the scheduler, a test)."""
    return _current.get()


def mark_cache(hit: bool) -> None:
    """Record whether this request was answered from a cache; a no-op outside a timed request."""
    timing = _current.get()
    if timing is not None:
        timing.cache = bool(hit)


_STARTED = "_stock_lab_perf_started"


def _before_cursor_execute(conn, _cursor, _statement, _parameters, context, _many):
    if _current.get() is None:
        return
    now = time.perf_counter()
    if context is not None:
        # On the statement's own execution context, so two threads sharing a connection cannot swap start times.
        setattr(context, _STARTED, now)
    else:
        conn.info.setdefault(_STARTED, []).append(now)


def _after_cursor_execute(conn, _cursor, _statement, _parameters, context, _many):
    _finish(conn, context)


def _handle_error(exception_context):
    _finish(exception_context.connection, exception_context.execution_context)


def _finish(conn, context) -> None:
    timing = _current.get()
    if timing is None:
        return
    if context is not None:
        started = getattr(context, _STARTED, None)
        if started is None:
            return
        setattr(context, _STARTED, None)
    else:
        stack = conn.info.get(_STARTED) if conn is not None else None
        if not stack:
            return
        started = stack.pop()
    timing.sql_count += 1
    timing.sql_seconds += time.perf_counter() - started


_listening = False


def install_sql_listeners() -> None:
    """Listen on every Engine once (the app's and any a test builds); idempotent."""
    global _listening
    if _listening:
        return
    event.listen(Engine, "before_cursor_execute", _before_cursor_execute)
    event.listen(Engine, "after_cursor_execute", _after_cursor_execute)
    event.listen(Engine, "handle_error", _handle_error)
    _listening = True


def remove_sql_listeners() -> None:
    global _listening
    if not _listening:
        return
    event.remove(Engine, "before_cursor_execute", _before_cursor_execute)
    event.remove(Engine, "after_cursor_execute", _after_cursor_execute)
    event.remove(Engine, "handle_error", _handle_error)
    _listening = False


def program_version(environ=os.environ) -> str:
    """The release tag of the image (``STOCK_IMAGE_TAG`` ``<project>-backend:<tag>``, not ``latest``), else the first 12
    characters of ``STOCK_GIT_HEAD``, else ``dev``: what a deploy sets (tools/ops/deploy.sh) and a task project lacks."""
    image = (environ.get("STOCK_IMAGE_TAG") or "").strip()
    tag = image.rsplit(":", 1)[-1] if ":" in image else ""
    if tag and tag != "latest":
        return tag[:40]
    head = (environ.get("STOCK_GIT_HEAD") or "").strip()
    return head[:12] if head else "dev"


def perf_log_dir() -> Path:
    from .config import DATA_DIR

    return DATA_DIR.joinpath(*PERF_LOG_SUBDIR)


def api_log_path(directory: Path, day) -> Path:
    return directory / f"{API_LOG_PREFIX}{day:%Y%m%d}.jsonl"


class PerfLogFile:
    """Appends each line to the Taipei day's ``api-YYYYMMDD.jsonl`` under DIRECTORY.

    One ``write`` of one line on an ``O_APPEND`` descriptor opened for it: the api is one process, a line is far below
    ``PIPE_BUF``, and a file the rollup job deleted is simply made again. A failure is one warning, never the request's.
    """

    def __init__(self, directory: Path | None = None, clock=None):
        self._directory = directory
        self._clock = clock or (lambda: datetime.now(TAIPEI))
        self._warned = False

    @property
    def directory(self) -> Path:
        if self._directory is None:
            self._directory = perf_log_dir()
        return self._directory

    def __call__(self, line: str) -> None:
        try:
            directory = self.directory
            directory.mkdir(parents=True, exist_ok=True)
            path = api_log_path(directory, self._clock().astimezone(TAIPEI).date())
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
            try:
                os.write(fd, (line + "\n").encode("utf-8"))
            finally:
                os.close(fd)
            self._warned = False
        except Exception:  # noqa: BLE001 - the file is for the trend; stdout still has the line
            if not self._warned:
                logger.warning(
                    "perf timing line not written to the perf log", exc_info=True
                )
                self._warned = True


_file = PerfLogFile()


def _default_emit(line: str) -> None:
    sys.stdout.write(line + "\n")
    sys.stdout.flush()
    _file(line)


def request_id(raw_headers) -> str:
    """The proxy's id when it is one of ours (32 lowercase hex), else a new random one."""
    for name, value in raw_headers:
        if bytes(name).lower() == REQUEST_ID_HEADER:
            text = bytes(value).decode("latin-1")
            if REQUEST_ID.fullmatch(text):
                return text
            break
    return secrets.token_hex(16)


def route_template(scope) -> str:
    """The matched route's path template (``scope["route"]``, set by the router), never the request path."""
    route = scope.get("route")
    path = getattr(route, "path", None)
    return path if isinstance(path, str) and path else UNMATCHED_ROUTE


def _ms(seconds: float | None) -> float | None:
    return None if seconds is None else round(seconds * 1000, 3)


def record_line(
    *,
    rid,
    method,
    route,
    status,
    outcome,
    ttfb,
    total,
    timing: RequestTiming,
    proc_cpu: float | None = None,
    proc_majflt: int | None = None,
    now=None,
    version: str = "dev",
) -> str:
    """The one JSON line of a request; every field it may hold is named here."""
    return json.dumps(
        {
            "kind": LOG_KIND,
            "v": LOG_VERSION,
            "ts": (now or datetime.now(timezone.utc)).isoformat(
                timespec="milliseconds"
            ),
            "rid": rid,
            "method": method,
            "route": route,
            "status": status,
            "outcome": outcome,
            "ttfb_ms": _ms(ttfb),
            "total_ms": _ms(total),
            "sql_count": timing.sql_count,
            "sql_ms": _ms(timing.sql_seconds),
            "proc_cpu_ms": _ms(proc_cpu),
            "proc_majflt": proc_majflt,
            "cache": timing.cache,
            "ver": version,
        },
        ensure_ascii=False,
        separators=(",", ":"),
    )


class PerfTiming:
    """Pure ASGI middleware: times each HTTP request and emits ``record_line``; echoes the id as ``X-Request-Id``."""

    def __init__(self, app, emit=None):
        self.app = app
        self.emit = emit or _default_emit
        self.version = program_version()
        install_sql_listeners()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope.get(TIMED_SCOPE_KEY):
            # Not HTTP, or this request is already timed by an outer PerfTiming (one line per request). The mark is on
            # the request's own scope, not the context, so a pipelined next request on the same connection gets its own.
            await self.app(scope, receive, send)
            return
        scope[TIMED_SCOPE_KEY] = True
        started = time.perf_counter()
        cpu_before, faults_before = process_usage()
        rid = request_id(scope.get("headers") or ())
        timing = RequestTiming()
        state = {"status": None, "ttfb": None, "done": None, "disconnected": False}

        async def timed_receive():
            message = await receive()
            if message.get("type") == "http.disconnect":
                state["disconnected"] = True
            return message

        async def timed_send(message):
            kind = message.get("type")
            if kind == "http.response.start":
                state["status"] = message.get("status")
                state["ttfb"] = time.perf_counter() - started
                message = dict(message)
                message["headers"] = list(message.get("headers") or ()) + [
                    (REQUEST_ID_HEADER, rid.encode("latin-1"))
                ]
            await send(message)
            if kind == "http.response.body" and not message.get("more_body", False):
                state["done"] = time.perf_counter() - started

        token = _current.set(timing)
        outcome = "ok"
        try:
            await self.app(scope, timed_receive, timed_send)
        except BaseException as exc:  # noqa: BLE001 - recorded, then raised unchanged
            outcome = "error" if isinstance(exc, Exception) else "cancelled"
            raise
        finally:
            _current.reset(token)
            total = state["done"]
            if total is None:
                total = time.perf_counter() - started
                if outcome == "ok":
                    outcome = "cancelled"
            if state["disconnected"] and state["done"] is None:
                outcome = "cancelled"
            status = state["status"]
            if status is None and outcome == "error":
                # Raised past this middleware: Starlette's ServerErrorMiddleware, outside it, answers 500.
                status = 500
            if outcome == "ok" and isinstance(status, int) and status >= 500:
                outcome = "error"
            cpu_after, faults_after = process_usage()
            try:
                self.emit(
                    record_line(
                        rid=rid,
                        method=scope.get("method"),
                        route=route_template(scope),
                        status=status,
                        outcome=outcome,
                        ttfb=state["ttfb"],
                        total=total,
                        timing=timing,
                        proc_cpu=cpu_after - cpu_before,
                        proc_majflt=None
                        if faults_after is None or faults_before is None
                        else faults_after - faults_before,
                        version=self.version,
                    )
                )
            except Exception:  # noqa: BLE001 - timing never breaks a request
                logger.exception("perf timing line not written")
