"""The news page's lists, worked out when news is written and not when the page opens (#1978).

``/api/news`` deduplicates, orders and counts the news it lists
(``news_theme_filter.news_list_page``), so a page took longer with every item stored.
Three tables hold the result for what the news page asks for:

- ``news_list_entries``: the kept items of each tab, and of each tab's items with a stock
  (``verified_only``), in the order of the list; a page is one range of the primary key;
- ``news_list_totals``: how many each of them keeps;
- ``news_item_symbols``: the stored codes of every item, by code, for ``symbol`` and
  ``watchlist_only``.  Their items are still deduplicated by ``news_list_page``, after
  the filter, but only those of the stocks asked for are read.

``news_list_state`` says whether they are current.  Triggers (``app.models.NEWS_LIST_MARKS``)
raise ``version`` in the transaction of any write that can change a list, raw SQL included;
``built_version`` is the version the tables were made from.  While the two differ the page is
made as before: slower, and right.  ``update_news_list`` makes them equal again; the jobs that
write news call it after their commit.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Iterable
from typing import Any

from sqlalchemy import (
    ColumnElement,
    String,
    and_,
    bindparam,
    desc,
    or_,
    select,
    text,
    type_coerce,
)
from sqlalchemy.engine import Connection
from sqlalchemy.orm import Session

from .models import NewsItem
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
# News written while the lists are worked out makes them old before they are stored.
ATTEMPTS = 3

_STATE = text("SELECT version, built_version, builds FROM news_list_state WHERE id = 1")
_CURRENT = text(
    "SELECT 1 FROM news_list_state WHERE id = 1 AND version = built_version"
)
_ENTRY = "sort_time, sort_basis, sort_precision, canonical_key, news_id"
_NEWEST_FIRST = ", ".join(f"{column} DESC" for column in _ENTRY.split(", "))


def stored_scope(
    *, category: str | None, source_kind: str | None, verified_only: bool
) -> str | None:
    """The stored list of a request with no other filter, or None when there is none."""

    if bool(category) == bool(source_kind):
        return None
    scope = f"category={category}" if category else f"source_kind={source_kind}"
    scope += VERIFIED if verified_only else ""
    return scope if scope in SCOPES else None


def news_list_is_current(db: Session) -> bool:
    return db.execute(_CURRENT).scalar() is not None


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
            "WHERE state.id = 1 AND state.version = state.built_version "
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


def _wanted(
    db: Session,
) -> tuple[dict[str, set[tuple[Any, ...]]], set[tuple[str, int]]]:
    """The entries each stored list should have, and the codes of every item."""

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
    codes: set[tuple[str, int]] = set()
    for row in rows:
        own = row.symbols_json or []
        codes.update((code, row.id) for code in own)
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
    names = columns.split(", ")
    if gone := list(gone):
        where = " AND ".join(f"{name} = ?" for name in names)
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
                "INSERT OR IGNORE INTO news_list_state (id, version, built_version, builds)"
                " VALUES (1, 1, 0, 0)"
            )
        )
        db.commit()
        state = db.execute(_STATE).one()
    if state.version == state.built_version:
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
        for row in db.execute(text("SELECT code, news_id FROM news_item_symbols"))
    }
    db.rollback()  # the reads end here; the write starts a transaction of its own
    writing = time.perf_counter()
    # The first statement takes the write lock: nothing can be written between this check
    # and the commit. ``builds`` tells of another process's update, which changed the
    # stored rows the differences were taken from.
    ours = db.execute(
        text(
            "UPDATE news_list_state SET built_version = :version, builds = builds + 1 "
            "WHERE id = 1 AND version = :version AND builds = :builds"
        ),
        {"version": state.version, "builds": state.builds},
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
        "code, news_id",
        stored_codes - codes,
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
    """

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
