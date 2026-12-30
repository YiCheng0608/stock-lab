"""Which news belongs to a theme, as one SQL condition for the ``/api/news`` list (#1824).

``app.api._news_theme_ids`` answers the same question for one item: which themes it has.  Asking that
of every item to keep one theme cost several statements per item (about 70,000 a request); here the
theme's memberships are read and checked once, and the database keeps the items that match.

``symbol_news_condition`` does the same for the list's ``symbol`` (#1956), the conditions after it
for ``q`` and the relation filters, and ``news_list_page`` for the deduplication, the order and the
total, so that a page reads its own items and not the whole list (#1961).
"""

from __future__ import annotations

import json
import sys
from collections.abc import Iterable
from datetime import date, datetime
from functools import lru_cache
from typing import Any

from sqlalchemy import (
    ColumnElement,
    DateTime,
    Select,
    and_,
    case,
    desc,
    exists,
    false,
    func,
    literal,
    literal_column,
    null,
    or_,
    select,
    tuple_,
    type_coerce,
    union_all,
)
from sqlalchemy.orm import Session, aliased

from .models import Event, GroupMembership, Instrument, NewsItem, ThemeGroup
from .news import _is_verified_theme_for_instrument, is_verified_theme


# What the order of the list puts first between two items of one time.
NEWS_TIME_BASIS_RANK = {
    "published": 4,
    "event": 3,
    "event_date": 2,
    "collected": 1,
    "unverified": 0,
}
NEWS_TIME_PRECISION_RANK = {"datetime": 2, "date": 1, "none": 0}


def symbol_news_condition(symbol: str) -> ColumnElement[bool]:
    """True for the items with a related stock whose stored code contains ``symbol``, in any case.

    ``symbols_json`` holds bare codes and ``exchange:code``; both are ASCII, which is what SQLite's
    ``lower`` folds.
    """

    stored = func.json_each(NewsItem.symbols_json).table_valued("value")
    needle = symbol.strip().casefold()
    return exists(
        select(1)
        .select_from(stored)
        .where(func.instr(func.lower(stored.c.value), needle) > 0)
    )


@lru_cache(maxsize=1)
def _folded_characters() -> dict[str, str]:
    """What ``str.casefold`` changes and SQLite's ``lower``, which folds A to Z, does not."""

    return {
        char: folded
        for char in map(chr, range(128, sys.maxunicode + 1))
        if (folded := char.casefold()) != char
    }


def text_news_condition(needle: str) -> ColumnElement[bool]:
    """True for the items whose title, summary, source and codes contain ``needle`` in any case.

    ``needle`` is casefolded.  ``casefold`` works character by character, so only the characters
    that fold into one of the needle's can make a match ``lower`` misses: those are replaced.
    """

    stored = func.json_each(NewsItem.symbols_json).table_valued("value")
    codes = select(func.group_concat(stored.c.value, " ")).scalar_subquery()
    parts = (NewsItem.title, NewsItem.summary, NewsItem.source_name, codes)
    haystack: Any = func.coalesce(parts[0], "")
    for part in parts[1:]:
        haystack = haystack.op("||")(" ").op("||")(func.coalesce(part, ""))
    haystack = func.lower(haystack)
    wanted = set(needle)
    for char, folded in _folded_characters().items():
        if not wanted.isdisjoint(folded):
            haystack = func.replace(haystack, char, folded)
    return func.instr(haystack, needle) > 0


def related_news_condition() -> ColumnElement[bool]:
    """True for the items with a verified stock: ``symbols_json`` is not empty."""

    return func.json_array_length(NewsItem.symbols_json) > 0


def watched_news_condition(keys: Iterable[str]) -> ColumnElement[bool]:
    """True for the items with a related stock among ``keys``, as ``symbols_json`` writes them."""

    stored = func.json_each(NewsItem.symbols_json).table_valued("value")
    # One bound value, whatever the length of the watchlist.
    watched = func.json_each(json.dumps(sorted(keys))).table_valued("value")
    return exists(
        select(1).select_from(stored).where(stored.c.value.in_(select(watched.c.value)))
    )


def _sort_columns(
    basis_rank: dict[str, int], precision_rank: dict[str, int]
) -> tuple[Any, Any, Any]:
    """The time ``app.api._news_time_view`` shows, and the ranks of its basis and precision."""

    stored = and_(
        NewsItem.display_time.is_not(None),
        NewsItem.time_basis.in_(basis_rank),
        NewsItem.time_precision.in_(precision_rank),
    )
    # Rows without a usable display time, as _news_time_view reads them. The event is
    # read only for such a row without its own date.
    events_date = (
        select(Event.event_date)
        .where(Event.id == NewsItem.event_id)
        .correlate(NewsItem)
        .scalar_subquery()
    )
    day = func.coalesce(NewsItem.event_date, events_date)
    midnight = type_coerce(day, DateTime).op("||")(literal_column("' 00:00:00.000000'"))
    fallbacks = (
        (NewsItem.published_at, "published", "datetime"),
        (NewsItem.event_at, "event", "datetime"),
        (midnight, "event_date", "date"),
        (NewsItem.collected_at, "collected", "datetime"),
    )

    def pick(when_stored: Any, values: list[Any], otherwise: Any) -> Any:
        return case(
            (stored, when_stored),
            *(
                (source.is_not(None), value)
                for (source, _, _), value in zip(fallbacks, values, strict=True)
            ),
            else_=otherwise,
        )

    return (
        type_coerce(
            pick(
                NewsItem.display_time,
                [source for source, _, _ in fallbacks],
                literal(datetime.min, DateTime),
            ),
            DateTime,
        ),
        pick(
            case(basis_rank, value=NewsItem.time_basis),
            [basis_rank[basis] for _, basis, _ in fallbacks],
            0,
        ),
        pick(
            case(precision_rank, value=NewsItem.time_precision),
            [precision_rank[precision] for _, _, precision in fallbacks],
            0,
        ),
    )


def news_list_page(
    db: Session,
    query: Select[Any],
    *,
    after: tuple[Any, ...] | None,
    limit: int,
    basis_rank: dict[str, int],
    precision_rank: dict[str, int],
) -> tuple[list[int], bool, int]:
    """One page of ``query``'s items, by ``listed_page``."""

    time, basis, precision = _sort_columns(basis_rank, precision_rank)
    return listed_page(
        db,
        query.with_only_columns(
            NewsItem.id,
            NewsItem.canonical_key,
            NewsItem.dedupe_cluster_id,
            NewsItem.content_hash,
            NewsItem.display_time,
            time.label("sort_time"),
            basis.label("sort_basis"),
            precision.label("sort_precision"),
            maintain_column_froms=True,
        ),
        after=after,
        limit=limit,
    )


def listed_page(
    db: Session,
    items: Select[Any],
    *,
    after: tuple[Any, ...] | None,
    limit: int,
) -> tuple[list[int], bool, int]:
    """One page of ``items``: their ids, whether more follow, and the list's total.

    ``items`` selects an item once, with the columns ``news_list_page`` gives it.
    The list is deduplicated newest first (display time, canonical key, id): an item is left out
    when an item already kept has one of its three keys, in any of the three columns.  SQLite
    settles that without handing over the list.  Among the items that share a key:

    - one that comes first for each of its keys is kept, as nothing before it has them;
    - one that shares a key with such an item is left out;
    - the rest only follow items that are not kept for certain (A and B share a key, B and C
      another).  Nothing certain to be kept has their keys, so they are settled among themselves:
      they are read, and walked here.  The stored news has none.

    The page is then ordered by the key of ``_sort_columns``, canonical key and id; ``after`` is
    that key of a cursor.
    """

    # MATERIALIZED: what is read more than once is made once, whatever SQLite's own choice.
    listed = items.cte("listed").prefix_with("MATERIALIZED")
    item = listed.c
    keys = (item.canonical_key, item.dedupe_cluster_id, item.content_hash)
    keyed = (
        union_all(
            *(
                select(
                    key.label("key"), item.id, item.display_time, item.canonical_key
                ).where(
                    key != "",
                    # An item's own keys are often the same one; it is counted once.
                    *(key != func.coalesce(other, "") for other in keys[:n]),
                )
                for n, key in enumerate(keys)
            )
        )
        .cte("keyed")
        .prefix_with("MATERIALIZED")
    )
    shared = select(keyed.c.key).group_by(keyed.c.key).having(func.count() > 1)
    linked = (
        select(
            keyed.c.key,
            keyed.c.id,
            func.dense_rank()
            .over(
                order_by=(
                    desc(keyed.c.display_time).nullslast(),
                    desc(keyed.c.canonical_key),
                    desc(keyed.c.id),
                )
            )
            .label("place"),
        )
        .where(keyed.c.key.in_(shared))
        .cte("linked")
    )
    placed = (
        select(
            linked.c.id,
            linked.c.place,
            func.min(linked.c.place).over(partition_by=linked.c.key).label("first"),
        )
        .cte("placed")
        .prefix_with("MATERIALIZED")
    )
    kept = (
        select(placed.c.place)
        .group_by(placed.c.place)
        .having(func.max(placed.c.place - placed.c.first) == 0)
        .cte("kept")
        .prefix_with("MATERIALIZED")
    )
    dropped = (
        select(placed.c.id)
        .where(
            placed.c.place != placed.c.first,
            placed.c.first.in_(select(kept.c.place)),
        )
        .distinct()
        .cte("dropped")
        .prefix_with("MATERIALIZED")
    )
    unsettled = (
        select(placed.c.id)
        .where(
            placed.c.place.not_in(select(kept.c.place)),
            placed.c.id.not_in(select(dropped.c.id)),
        )
        .distinct()
        .cte("unsettled")
        .prefix_with("MATERIALIZED")
    )
    sort_key = (
        item.sort_time,
        item.sort_basis,
        item.sort_precision,
        item.canonical_key,
        item.id,
    )
    columns = (*sort_key, item.dedupe_cluster_id, item.content_hash, item.display_time)
    page = select(literal("page").label("part"), null().label("total"), *columns).where(
        item.id.not_in(select(dropped.c.id)),
        item.id.not_in(select(unsettled.c.id)),
    )
    if after is not None:
        page = page.where(
            tuple_(*sort_key)
            < tuple_(
                *(
                    literal(value, column.type)
                    for value, column in zip(after, sort_key, strict=True)
                )
            )
        )
    first_of_page = (
        page.order_by(*(desc(column) for column in sort_key))
        .limit(limit + 1)
        .subquery()
    )
    count = (
        select(func.count()).select_from(listed).scalar_subquery()
        - select(func.count()).select_from(dropped).scalar_subquery()
    )
    # One statement: a second one would build the list again.
    rows = db.execute(
        union_all(
            select(first_of_page),
            select(literal("unsettled"), null(), *columns).where(
                item.id.in_(select(unsettled.c.id))
            ),
            select(literal("total"), count, *(null() for _ in columns)),
        )
    ).all()

    def order(row: Any) -> tuple[Any, ...]:
        return (
            row.sort_time,
            row.sort_basis,
            row.sort_precision,
            row.canonical_key,
            row.id,
        )

    total = next(row.total for row in rows if row.part == "total")
    found = [row for row in rows if row.part == "page"]
    seen: set[str] = set()
    for row in sorted(
        (row for row in rows if row.part == "unsettled"),
        key=lambda row: (
            row.display_time or datetime.min,
            row.canonical_key,
            row.id,
        ),
        reverse=True,
    ):
        own = {row.canonical_key, row.dedupe_cluster_id, row.content_hash} - {None, ""}
        if own & seen:
            total -= 1
            continue
        seen |= own
        if after is None or order(row) < after:
            found.append(row)
    found.sort(key=order, reverse=True)
    return [row.id for row in found[:limit]], len(found) > limit, total


def theme_news_condition(db: Session, theme_id: str) -> ColumnElement[bool]:
    """True for the items whose ``_news_theme_ids`` contains ``theme_id``.

    An item with an event belongs to the theme when the event's stock was a verified member on the event's
    date; an item without one when its stored rule relations name the theme.  Conflicting times and
    unverified themes match nothing.
    """

    group = db.get(ThemeGroup, theme_id)
    if not is_verified_theme(group):
        return false()
    verified = [
        membership.id
        for membership, instrument in db.execute(
            select(GroupMembership, Instrument)
            .join(Instrument, Instrument.id == GroupMembership.instrument_id)
            .where(GroupMembership.group_id == theme_id)
        )
        if _is_verified_theme_for_instrument(group, membership, instrument)
    ]
    # The ids come from the theme's side: its stocks' events, then those events' news. Asking every stored item
    # instead read the whole news table a request (#1866).
    of_member_events = (
        select(NewsItem.id)
        .select_from(GroupMembership)
        .join(
            Event,
            and_(
                Event.instrument_id == GroupMembership.instrument_id,
                Event.event_date >= GroupMembership.valid_from,
                or_(
                    GroupMembership.valid_to.is_(None),
                    Event.event_date <= GroupMembership.valid_to,
                ),
            ),
        )
        .join(NewsItem, NewsItem.event_id == Event.id)
        .where(GroupMembership.id.in_(verified))
    )
    without_event = NewsItem.event_id.is_(None)
    # An event_id whose event is gone counts as no event, as in the per-item rule. Both sides are read from an
    # index alone (the ranges keep SQLite on them), so only such an item's row is read: asking for each event by
    # its id read the whole events table (#1869).
    linked = aliased(NewsItem)
    event_gone = NewsItem.id.in_(
        select(linked.id).where(
            linked.event_id >= 0,
            linked.event_id.not_in(
                select(Event.id).where(Event.event_date >= date.min)
            ),
        )
    )
    # Written out, not bound: SQLite uses the partial index ix_news_feed_themes
    # only for a query with its own terms. An item that names no theme matches
    # none, so the term drops nothing (#1869).
    names_a_theme = literal_column("news_items.theme_ids_json != '[]'")
    ids = [of_member_events]
    for no_event in (without_event, event_gone):
        stored = func.json_each(NewsItem.theme_ids_json).table_valued("value")
        named = exists(select(1).select_from(stored).where(stored.c.value == theme_id))
        ids.append(select(NewsItem.id).where(no_event, names_a_theme, named))
    return and_(
        or_(
            NewsItem.time_consistency.is_(None),
            NewsItem.time_consistency != "conflict",
        ),
        NewsItem.id.in_(union_all(*ids)),
    )
