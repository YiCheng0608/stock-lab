"""Which news belongs to a theme, as one SQL condition for the ``/api/news`` list (#1824).

``app.api._news_theme_ids`` answers the same question for one item: which themes it has.  Asking that
of every item to keep one theme cost several statements per item (about 70,000 a request); here the
theme's memberships are read and checked once, and the database keeps the items that match.
"""

from __future__ import annotations

from sqlalchemy import ColumnElement, and_, exists, false, func, or_, select
from sqlalchemy.orm import Session

from .models import Event, GroupMembership, Instrument, NewsItem, ThemeGroup
from .news import _is_verified_theme_for_instrument, is_verified_theme


def theme_news_condition(db: Session, theme_id: str) -> ColumnElement[bool]:
    """True for the items whose ``_news_theme_ids`` contains ``theme_id``.

    The statement must outer join ``Event`` on ``NewsItem.event_id``.  An item with an event belongs to
    the theme when the event's stock was a verified member on the event's date; an item without one when
    its stored rule relations name the theme.  Conflicting times and unverified themes match nothing.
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
    member_on_the_day = exists().where(
        # Keep the "+ 0": it hides the id from the planner. Without it SQLite looks up every news item's stock once
        # per verified id (instrument_id=? AND rowid=?): 1.4 s for the largest theme, 0.33 s with it (#1824).
        (GroupMembership.id + 0).in_(verified),
        GroupMembership.instrument_id == Event.instrument_id,
        GroupMembership.valid_from <= Event.event_date,
        or_(
            GroupMembership.valid_to.is_(None),
            GroupMembership.valid_to >= Event.event_date,
        ),
    )
    stored = func.json_each(NewsItem.theme_ids_json).table_valued("value")
    named = exists(select(1).select_from(stored).where(stored.c.value == theme_id))
    return and_(
        or_(
            NewsItem.time_consistency.is_(None),
            NewsItem.time_consistency != "conflict",
        ),
        or_(
            and_(Event.id.is_not(None), member_on_the_day),
            and_(Event.id.is_(None), named),
        ),
    )
