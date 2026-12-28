"""Which news belongs to a theme, as one SQL condition for the ``/api/news`` list (#1824).

``app.api._news_theme_ids`` answers the same question for one item: which themes it has.  Asking that
of every item to keep one theme cost several statements per item (about 70,000 a request); here the
theme's memberships are read and checked once, and the database keeps the items that match.

``symbol_news_condition`` does the same for the list's ``symbol`` (#1956).
"""

from __future__ import annotations

from datetime import date

from sqlalchemy import (
    ColumnElement,
    and_,
    exists,
    false,
    func,
    literal_column,
    or_,
    select,
    union_all,
)
from sqlalchemy.orm import Session, aliased

from .models import Event, GroupMembership, Instrument, NewsItem, ThemeGroup
from .news import _is_verified_theme_for_instrument, is_verified_theme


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
