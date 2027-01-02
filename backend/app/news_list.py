"""The news page's lists, worked out when news is written and not when the page opens (#1978).

``/api/news`` deduplicates, orders and counts the news it lists
(``news_theme_filter.news_list_page``), so a page took longer with every item stored.
Three tables hold the result for what the news page asks for:

- ``news_list_entries``: the kept items of each tab, and of each tab's items with a stock
  (``verified_only``), in the order of the list; a page is one range of the primary key;
- ``news_list_totals``: how many each of them keeps;
- ``news_item_symbols``: the stored codes of every item, by code, for ``symbol`` and
  ``watchlist_only``, with the columns the list is made from.  Their items are still
  deduplicated by ``listed_page``, after the filter, but only those of the stocks asked
  for are read, and not from ``news_items``.

``news_list_state`` says whether they are current.  Triggers (``app.models.NEWS_LIST_MARKS``)
raise ``version`` in the transaction of any write that can change a list, raw SQL included;
``built_version`` is the version the tables were made from, ``rules`` the ``NEWS_LIST_RULES``
they were made by.  While either differs the page is made as before: slower, and right.
``update_news_list`` makes them equal again; the jobs that write news call it after their
commit, and a job that collects many days calls it once (``news_list_updated_once``).
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from sqlalchemy import (
    ColumnElement,
    DateTime,
    Select,
    String,
    and_,
    bindparam,
    desc,
    func,
    literal_column,
    or_,
    select,
    text,
    type_coerce,
)
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from .models import NewsItem, NewsItemSymbol
from .news_theme_filter import (
    NEWS_TIME_BASIS_RANK,
    NEWS_TIME_PRECISION_RANK,
    _sort_columns,
)

LOGGER = logging.getLogger("stock_lab.news_list")

# The tabs of the news page (frontend/src/news/newsView.ts) as it asks for them.
TABS = (
    ("category", "domestic"),
    ("category", "international"),
    ("source_kind", "official_disclosure"),
)
VERIFIED = "&verified_only"
SCOPES = tuple(
    f"{field}={value}{relation}" for field, value in TABS for relation in ("", VERIFIED)
)
# How the lists are made: raise it with any change to the tabs, to what _wanted keeps or to
# the order, so that lists stored by the program before count as old
# (test_a_change_of_the_rules_needs_a_new_number).
NEWS_LIST_RULES = 1
# News written while the lists are worked out makes them old before they are stored.
ATTEMPTS = 3

_STATE = text(
    "SELECT version, built_version, rules, builds FROM news_list_state WHERE id = 1"
)
_IS_CURRENT = f"version = built_version AND rules = {NEWS_LIST_RULES}"
_CURRENT = text(f"SELECT version FROM news_list_state WHERE id = 1 AND {_IS_CURRENT}")
# Set inside news_list_updated_once: whether an update was asked for there.
_PUT_OFF: ContextVar[list[bool] | None] = ContextVar("news_list_put_off", default=None)
# news_item_symbols in the order _wanted makes a row; the first two are its key.
_CODE_ROW = tuple(column.name for column in NewsItemSymbol.__table__.columns)
_ENTRY = "sort_time, sort_basis, sort_precision, canonical_key, news_id"
_NEWEST_FIRST = ", ".join(f"{column} DESC" for column in _ENTRY.split(", "))


def stored_scope(
    *, category: str | None, source_kind: str | None, verified_only: bool
) -> str | None:
    """The stored list of a request with no other filter, or None when there is none."""

    if bool(category) == bool(source_kind):
        return None
    tab = ("category", category) if category else ("source_kind", source_kind)
    # The pair itself: a value of the request may hold what a scope is written with.
    if tab not in TABS:
        return None
    return f"{tab[0]}={tab[1]}{VERIFIED if verified_only else ''}"


def current_version(db: Session) -> int | None:
    """The version of the news the lists are current for; None while they are old."""

    return db.execute(_CURRENT).scalar()


def news_list_is_current(db: Session) -> bool:
    return current_version(db) is not None


def stored_page(
    db: Session, scope: str, *, after: tuple[Any, ...] | None, limit: int
) -> tuple[list[int], bool, int] | None:
    """What ``news_list_page`` returns, from the stored list; None when it is not current.

    One statement, so that the page, the total and the state are of one moment.
    """

    values: dict[str, Any] = {"scope": scope, "rows": limit + 1}
    below = ""
    if after is not None:
        below = f"AND ({_ENTRY}) < (:time, :basis, :precision, :canonical_key, :id) "
        values |= {
            # As SQLAlchemy stores a DateTime.
            "time": after[0].isoformat(sep=" ", timespec="microseconds"),
            "basis": after[1],
            "precision": after[2],
            "canonical_key": after[3],
            "id": after[4],
        }
    rows = db.execute(
        text(
            "SELECT totals.total, page.news_id FROM news_list_state AS state "
            "JOIN news_list_totals AS totals ON totals.scope = :scope "
            f"LEFT JOIN (SELECT {_ENTRY} FROM news_list_entries WHERE scope = :scope "
            f"{below}ORDER BY {_NEWEST_FIRST} LIMIT :rows) AS page "
            f"WHERE state.id = 1 AND {_IS_CURRENT} "
            f"ORDER BY {_NEWEST_FIRST}"
        ),
        values,
    ).all()
    if not rows:
        return None
    ids = [row.news_id for row in rows if row.news_id is not None]
    return ids[:limit], len(ids) > limit, rows[0].total


def codes_containing(db: Session, symbol: str) -> list[str]:
    """The stored codes that contain ``symbol`` in any case, as ``symbol_news_condition``.

    One step of the primary key for each distinct code, whatever the news of each.
    """

    return list(
        db.execute(
            text(
                "WITH RECURSIVE codes(code) AS ("
                "SELECT min(code) FROM news_item_symbols UNION ALL "
                "SELECT (SELECT min(code) FROM news_item_symbols WHERE code > codes.code) "
                "FROM codes WHERE code IS NOT NULL) "
                "SELECT code FROM codes WHERE instr(lower(code), :needle) > 0"
            ),
            {"needle": symbol.strip().casefold()},
        ).scalars()
    )


def news_with_codes(codes: Iterable[str]) -> ColumnElement[bool]:
    """True for the items with one of the stored ``codes``, found from the codes' side."""

    # One bound value, whatever the number of codes.
    of_codes = text(
        "SELECT news_id FROM news_item_symbols "
        "WHERE code IN (SELECT value FROM json_each(:news_codes))"
    ).bindparams(bindparam("news_codes", json.dumps(sorted(codes))))
    return NewsItem.id.in_(of_codes)


def listed_with_codes(
    codes: Iterable[str],
    *,
    category: str | None,
    source_kind: str | None,
    also: Iterable[str] | None,
) -> Select[Any]:
    """The listed items with one of the stored ``codes``, for ``listed_page``.

    With ``also``, only those that have one of its codes too.  An item with a code is one of
    ``verified_only`` as well.
    """

    def among(values: Iterable[str]) -> Select[Any]:
        # One bound value, whatever the number of codes.
        return select(
            func.json_each(json.dumps(sorted(values))).table_valued("value").c.value
        )

    row = NewsItemSymbol
    items = select(
        row.news_id.label("id"),
        row.canonical_key,
        row.dedupe_cluster_id,
        row.content_hash,
        type_coerce(row.display_time, DateTime).label("display_time"),
        type_coerce(row.sort_time, DateTime).label("sort_time"),
        row.sort_basis,
        row.sort_precision,
    ).where(row.code.in_(among(codes)), row.listed == 1)
    if category:
        items = items.where(row.category == category)
    if source_kind:
        items = items.where(row.source_kind == source_kind)
    if also is not None:
        # The plus keeps it off the second column of the key: SQLite would look for each of
        # these items under each of the codes, 2,000 codes by 5,000 items for ``symbol=2``.
        own_id: Any = literal_column("+news_item_symbols.news_id")
        items = items.where(
            own_id.in_(select(row.news_id).where(row.code.in_(among(also))))
        )
    # An item is there once for each of its codes.
    return items.distinct()


def _wanted(
    db: Session,
) -> tuple[dict[str, set[tuple[Any, ...]]], set[tuple[Any, ...]]]:
    """The entries each stored list should have, and the rows of ``news_item_symbols``."""

    listed = and_(
        NewsItem.status == "active",
        or_(
            NewsItem.time_consistency.is_(None),
            NewsItem.time_consistency != "conflict",
        ),
    )
    sort_time, basis, precision = _sort_columns(
        NEWS_TIME_BASIS_RANK, NEWS_TIME_PRECISION_RANK
    )
    rows = db.execute(
        select(
            NewsItem.id,
            NewsItem.canonical_key,
            NewsItem.dedupe_cluster_id,
            NewsItem.content_hash,
            NewsItem.category,
            NewsItem.source_kind,
            NewsItem.symbols_json,
            type_coerce(NewsItem.display_time, String).label("shown_time"),
            type_coerce(sort_time, String).label("sort_time"),
            basis.label("basis"),
            precision.label("precision"),
            listed.label("listed"),
        )
        # Newest first, as news_list_page deduplicates.
        .order_by(
            desc(NewsItem.display_time).nullslast(),
            desc(NewsItem.canonical_key),
            desc(NewsItem.id),
        )
        .execution_options(yield_per=2000)
    )
    entries: dict[str, set[tuple[Any, ...]]] = {scope: set() for scope in SCOPES}
    seen: dict[str, set[str]] = {scope: set() for scope in SCOPES}
    codes: set[tuple[Any, ...]] = set()
    for row in rows:
        own = row.symbols_json or []
        codes.update(
            (
                code,
                row.id,
                int(row.listed),
                row.category,
                row.source_kind,
                row.canonical_key,
                row.dedupe_cluster_id,
                row.content_hash,
                row.shown_time,
                row.sort_time,
                row.basis,
                row.precision,
            )
            for code in own
        )
        if not row.listed:
            continue
        keys = {row.canonical_key, row.dedupe_cluster_id, row.content_hash} - {None, ""}
        for field, value in TABS:
            if getattr(row, field) != value:
                continue
            for relation in ("", VERIFIED) if own else ("",):
                scope = f"{field}={value}{relation}"
                # Deduplicated after the filter: a story dropped from one list may be
                # the first of its kind in another.
                if seen[scope].isdisjoint(keys):
                    seen[scope] |= keys
                    entries[scope].add(
                        (
                            row.sort_time,
                            row.basis,
                            row.precision,
                            row.canonical_key,
                            row.id,
                        )
                    )
    return entries, codes


def _change(
    connection: Connection,
    table: str,
    columns: str,
    gone: Iterable[tuple[Any, ...]],
    new: Iterable[tuple[Any, ...]],
) -> None:
    """Take the rows ``gone`` out, by their key, then put the ``new`` ones in."""

    names = columns.split(", ")
    if gone := list(gone):
        where = " AND ".join(f"{name} = ?" for name in names[: len(gone[0])])
        connection.exec_driver_sql(f"DELETE FROM {table} WHERE {where}", gone)
    if new := sorted(new):
        marks = ", ".join("?" for _ in names)
        connection.exec_driver_sql(
            f"INSERT INTO {table} ({columns}) VALUES ({marks})", new
        )


def _rebuild(db: Session) -> dict[str, Any]:
    """Work the lists out whole and store what differs, unless news was written meanwhile."""

    started = time.perf_counter()
    # Before the news is read: whatever is written from here on raises the version, and
    # then the write below finds another one and stores nothing.
    state = db.execute(_STATE).one_or_none()
    if state is None:
        db.execute(
            text(
                "INSERT OR IGNORE INTO news_list_state "
                "(id, version, built_version, rules, builds) VALUES (1, 1, 0, 0, 0)"
            )
        )
        db.commit()
        state = db.execute(_STATE).one()
    if state.version == state.built_version and state.rules == NEWS_LIST_RULES:
        return {"status": "current"}
    entries, codes = _wanted(db)
    stored: dict[str, set[tuple[Any, ...]]] = {}
    for scope in SCOPES:
        stored[scope] = {
            tuple(row)
            for row in db.execute(
                text(f"SELECT {_ENTRY} FROM news_list_entries WHERE scope = :scope"),
                {"scope": scope},
            )
        }
    stored_codes = {
        tuple(row)
        for row in db.execute(
            text(f"SELECT {', '.join(_CODE_ROW)} FROM news_item_symbols")
        )
    }
    db.rollback()  # the reads end here; the write starts a transaction of its own
    writing = time.perf_counter()
    # The first statement takes the write lock: nothing can be written between this check
    # and the commit. ``builds`` tells of another process's update, which changed the
    # stored rows the differences were taken from.
    ours = db.execute(
        text(
            "UPDATE news_list_state "
            "SET built_version = :version, rules = :rules, builds = builds + 1 "
            "WHERE id = 1 AND version = :version AND builds = :builds"
        ),
        {"version": state.version, "rules": NEWS_LIST_RULES, "builds": state.builds},
    )
    if ours.rowcount != 1:
        db.rollback()
        return {"status": "superseded"}
    connection = db.connection()
    added = removed = 0
    for scope in SCOPES:
        gone, new = stored[scope] - entries[scope], entries[scope] - stored[scope]
        added, removed = added + len(new), removed + len(gone)
        _change(
            connection,
            "news_list_entries",
            f"scope, {_ENTRY}",
            ((scope, *row) for row in gone),
            ((scope, *row) for row in new),
        )
        connection.exec_driver_sql(
            "INSERT OR REPLACE INTO news_list_totals (scope, total) VALUES (?, ?)",
            (scope, len(entries[scope])),
        )
    _change(
        connection,
        "news_item_symbols",
        ", ".join(_CODE_ROW),
        # By the key alone: a changed row goes and comes back, and a column may be NULL.
        (row[:2] for row in stored_codes - codes),
        codes - stored_codes,
    )
    db.commit()
    done = time.perf_counter()
    return {
        "status": "updated",
        "version": state.version,
        "added": added,
        "removed": removed,
        "seconds": round(done - started, 2),
        "write_seconds": round(done - writing, 2),
    }


def update_news_list(db: Session) -> dict[str, Any]:
    """Bring the stored lists up to date after the caller's commit; never raises.

    In a session of its own on the caller's database.  Failing leaves them marked old:
    the page is made as before and the next job that writes news tries again.
    Inside ``news_list_updated_once`` it is only noted.
    """

    put_off = _PUT_OFF.get()
    if put_off is not None:
        put_off.append(True)
        return {"status": "put_off"}
    result: dict[str, Any] = {"status": "failed"}
    try:
        with Session(db.get_bind()) as own:
            for attempt in range(1, ATTEMPTS + 1):
                result = {**_rebuild(own), "attempts": attempt}
                if result["status"] != "superseded":
                    return result
    except Exception as exc:  # noqa: BLE001 - the news is stored; only the page is slower
        result = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
    LOGGER.warning("news list not updated, the page is made without it: %s", result)
    return result


@contextmanager
def news_list_updated_once(session: Callable[[], Session] | None) -> Iterator[None]:
    """One update at the end for all that are asked for inside, also when nested.

    For a job that collects many days: an update reads all the news stored, so one for each
    day made a history backfill slower with every day it had added (#715, #1978).  Left by an
    error, or without ``session``, the lists stay marked old: the page is right, and slower.
    """

    if _PUT_OFF.get() is not None:
        yield
        return
    asked: list[bool] = []
    token = _PUT_OFF.set(asked)
    try:
        yield
    finally:
        _PUT_OFF.reset(token)
    if asked and session is not None:
        with session() as db:
            update_news_list(db)
