"""Official-event to product-news projection.

This module is intentionally conservative: it only projects rows that already
exist in the official Event table.  It never turns an endpoint into an
article, and it never infers a positive or negative market impact from an
event type alone.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, time, timezone
from typing import Any, Iterable, Iterator, TypeVar

from sqlalchemy import Connection, or_, select, update
from sqlalchemy import event as sa_event
from sqlalchemy import text as sql_text
from sqlalchemy.orm import ORMExecuteState, Session, object_session
from sqlalchemy.orm.attributes import flag_modified

from .clock import utcnow
from .fingerprints import aggregate, digest, taxonomy_digest
from .json_storage import json_length_sql
from .models import (
    Event,
    GroupMembership,
    Instrument,
    NewsItem,
    NewsProjectionState,
    ThemeGroup,
)
from .taxonomy import INDUSTRY_DISPLAY_ZH, canonical_group_id, canonical_industry_label

_T = TypeVar("_T")

_SOURCE_NAMES = {
    "mops_material_information": "MOPS",
    "tpex_suspension_history": "TPEx 停復牌資料",
    "tpex_suspension": "TPEx 停牌資料",
    "twse_suspension": "TWSE 停牌資料",
}


def is_verified_theme(group: ThemeGroup | None) -> bool:
    """Return whether a theme is safe to expose in product news.

    Legacy groups can still exist for audit, but a pending/unknown display
    name must never turn an internal industry code or English fallback into a
    user-facing relationship.
    """

    return bool(
        group
        and group.active
        and (group.display_name_zh or "").strip()
        and group.name_status in {"official", "verified", "approved"}
    )


def _membership_has_exchange_source(membership: GroupMembership, exchange: str) -> bool:
    """Require the exchange provenance written by the official collector."""

    source = str(membership.source or "").casefold()
    exchange_token = f"exchange={exchange}".casefold()
    return exchange_token in source


def _is_verified_theme_for_instrument(
    group: ThemeGroup | None,
    membership: GroupMembership,
    instrument: Instrument | None,
) -> bool:
    """Validate a group against the instrument's source taxonomy.

    ``name_status=official`` alone is not sufficient: a legacy exchange code
    can have been attached to the wrong market-wide group while still carrying
    an apparently official display name.  Unknown mappings fail closed.
    """

    if not instrument or not is_verified_theme(group):
        return False
    if not _membership_has_exchange_source(membership, instrument.exchange):
        return False
    assert group is not None
    if group.group_type == "official_industry":
        label = canonical_industry_label(instrument.exchange, instrument.industry)
        if not label:
            return False
        if group.id != canonical_group_id("industry", label):
            return False
        expected_name = f"Industry · {label}"
        return (
            group.name == expected_name
            and group.display_name_zh == INDUSTRY_DISPLAY_ZH.get(label)
        )
    if group.group_type == "etf":
        category = str(instrument.etf_category or "").strip().casefold()
        if instrument.instrument_type != "etf" or not category:
            return False
        if group.id != canonical_group_id("etf", category):
            return False
        return group.name == f"ETF · {category}"
    if group.group_type == "daily_hot_group":
        return group.id == canonical_group_id("new-listings", "new-listings")
    return False


def _is_official_event(event: Event) -> bool:
    source = (event.source or "").casefold()
    return source == "official" or source.startswith(("mops", "twse", "tpex"))


def _source_name(event: Event) -> str:
    if event.source in _SOURCE_NAMES:
        return _SOURCE_NAMES[event.source]
    source = event.source or ""
    if source.startswith("mops"):
        return "MOPS"
    if source.startswith("tpex"):
        return "TPEx"
    if source.startswith("twse"):
        return "TWSE"
    return source or "官方資料來源"


def _source_url(event: Event) -> tuple[str | None, str]:
    # An Event endpoint is a feed/report endpoint, not an item-level article
    # URL.  Only expose absolute HTTP(S) values as clickable links.
    endpoint = (event.endpoint or "").strip()
    if endpoint.startswith("https://") or endpoint.startswith("http://"):
        return endpoint, "feed"
    return None, "none"


def _source_item_id(event: Event) -> str | None:
    details = event.details_json or {}
    for key in ("source_item_id", "item_id", "Serial", "serial", "id"):
        value = details.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return None


def _parse_datetime(value: object) -> datetime | None:
    """Return a naive UTC instant for an official-event time marker.

    Database DateTime values are naive UTC in this project (NEWS_SPEC §6).  An
    offset-aware value (``Z``, ``+08:00``) is converted to UTC before the
    tzinfo is dropped, so the same instant is stored whatever offset the source
    used.  A naive value already follows the database convention and is kept
    as is.  A date without a time of day is not an instant and is rejected.
    """

    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        date.fromisoformat(text)
    except ValueError:
        pass
    else:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.utcoffset() is not None:
        try:
            parsed = parsed.astimezone(timezone.utc)
        except OverflowError:
            return None
    return parsed.replace(tzinfo=None)


def _parse_embedded_date(value: object) -> list[date]:
    """Find explicit dates in structured MOPS evidence or its description.

    This is only a consistency check.  It never promotes a text date to a
    publication/event timestamp, which is important for avoiding look-ahead
    or false chronology.
    """

    text = str(value or "")
    result: list[date] = []
    for year_text, month_text, day_text in re.findall(
        r"(?<!\d)(20\d{2})[\-/年](\d{1,2})[\-/月](\d{1,2})日?", text
    ):
        try:
            result.append(date(int(year_text), int(month_text), int(day_text)))
        except ValueError:
            continue
    for year_text, month_text, day_text in re.findall(
        r"(?<!\d)(1\d{2})[\-/年](\d{1,2})[\-/月](\d{1,2})日?", text
    ):
        try:
            result.append(date(int(year_text) + 1911, int(month_text), int(day_text)))
        except ValueError:
            continue
    return list(dict.fromkeys(result))


def _mops_time_consistency(event: Event) -> str:
    """Classify source/date conflicts without guessing a replacement time."""

    if not (event.source or "").casefold().startswith("mops"):
        return "verified"
    details = event.details_json or {}
    explicit = str(details.get("time_consistency") or "").strip().casefold()
    if explicit in {"conflict", "inconsistent", "quarantine"}:
        return "conflict"
    for key in ("mentioned_date", "content_date", "fact_date", "event_date_in_text"):
        values = _parse_embedded_date(details.get(key))
        if values and any(value != event.event_date for value in values):
            return "conflict"
    values = _parse_embedded_date(event.description)
    if any(value != event.event_date for value in values):
        return "conflict"
    return "verified"


def _event_published_at(event: Event) -> datetime | None:
    details = event.details_json or {}
    for key in ("published_at", "PublishedAt", "publication_time", "publish_time"):
        parsed = _parse_datetime(details.get(key))
        if parsed is not None:
            return parsed
    return None


def _event_at_from_evidence(event: Event) -> datetime | None:
    details = event.details_json or {}
    for key in ("event_at", "event_time", "EventTime"):
        parsed = _parse_datetime(details.get(key))
        if parsed is not None:
            return parsed
    return None


def _temporal_fields(event: Event) -> dict[str, object]:
    published_at = _event_published_at(event)
    event_at = _event_at_from_evidence(event)
    consistency = _mops_time_consistency(event)
    if published_at is not None:
        return {
            "published_at": published_at,
            "event_at": event_at,
            "event_date": event.event_date,
            "display_time": published_at,
            "time_basis": "published",
            "time_precision": "datetime",
            "time_consistency": consistency,
        }
    if event_at is not None:
        return {
            "published_at": None,
            "event_at": event_at,
            "event_date": event.event_date,
            "display_time": event_at,
            "time_basis": "event",
            "time_precision": "datetime",
            "time_consistency": consistency,
        }
    return {
        "published_at": None,
        "event_at": None,
        "event_date": event.event_date,
        "display_time": datetime.combine(event.event_date, time.min),
        "time_basis": "event_date",
        "time_precision": "date",
        "time_consistency": consistency,
    }


def _theme_ids_for_event(db: Session, event: Event) -> list[str]:
    if not event.instrument_id:
        return []
    instrument = db.get(Instrument, event.instrument_id)
    if not instrument:
        return []
    rows = db.execute(
        select(GroupMembership, ThemeGroup)
        .join(ThemeGroup, ThemeGroup.id == GroupMembership.group_id)
        .where(
            GroupMembership.instrument_id == event.instrument_id,
            GroupMembership.valid_from <= event.event_date,
            (
                GroupMembership.valid_to.is_(None)
                | (GroupMembership.valid_to >= event.event_date)
            ),
            ThemeGroup.active.is_(True),
        )
        .order_by(GroupMembership.group_id)
    ).all()
    return _verified_theme_ids_from_rows(event, instrument, rows)


def _verified_theme_ids_from_rows(
    event: Event,
    instrument: Instrument | None,
    rows: Iterable[tuple[GroupMembership, ThemeGroup]],
) -> list[str]:
    """Resolve event themes from already-loaded membership rows.

    The news projector handles many events per request.  Keeping the strict
    exchange-aware validation in this helper lets the projector batch-load
    instruments, memberships, and groups instead of issuing one query per
    event.
    """

    if not instrument:
        return []
    return list(
        dict.fromkeys(
            group.id
            for membership, group in rows
            if membership.valid_from <= event.event_date
            and (membership.valid_to is None or membership.valid_to >= event.event_date)
            if _is_verified_theme_for_instrument(group, membership, instrument)
        )
    )


def _canonical_key(event: Event) -> str:
    # Event already has a database identity constraint.  Reusing its semantic
    # fields keeps this projection stable if its integer id changes between a
    # fixture database and an official database.
    instrument_key = str(event.instrument_id or "market")
    raw = "|".join(
        (
            event.source or "",
            instrument_key,
            event.event_date.isoformat(),
            event.event_type or "",
            event.title or "",
        )
    )
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
    return f"official-event:{digest}"


def _content_hash(
    event: Event, instrument: Instrument | None, theme_ids: list[str]
) -> str:
    payload = {
        "source": event.source,
        "event_date": event.event_date.isoformat(),
        "event_type": event.event_type,
        "title": event.title,
        "description": event.description,
        "instrument": f"{instrument.exchange}:{instrument.symbol}"
        if instrument
        else None,
        "theme_ids": theme_ids,
        "details": event.details_json or {},
    }
    encoded = json.dumps(
        payload, ensure_ascii=False, sort_keys=True, default=str
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _event_at(event: Event) -> datetime:
    return datetime.combine(event.event_date, time.min)


# Bound values per IN query.  SQLite before 3.32 binds at most 999 variables
# per statement (32766 since); 500 leaves room under either for the query's
# other parameters (Issue #791).
_IN_BATCH_SIZE = 500


def _batches(values: list[_T]) -> Iterator[list[_T]]:
    for start in range(0, len(values), _IN_BATCH_SIZE):
        yield values[start : start + _IN_BATCH_SIZE]


# Events read per segment of a full projection.  Loading every Event and
# NewsItem at once took more than 2 GB on the research database (about
# 690,000 of each); a segment is flushed before the next is read, so its rows
# can be freed (Issue #791).
_EVENT_SEGMENT_SIZE = 5000


def sync_news_from_events(db: Session, events: Iterable[Event] | None = None) -> int:
    """Upsert NewsItem rows for official Events and return changed row count.

    The operation is safe to call after every official collect and is also
    useful as a one-time projection for an existing official database.  It
    does not delete historical NewsItem rows, including rows later marked
    duplicate/retracted by an operator.

    Without ``events`` every stored Event is projected, read in id order in
    segments of ``_EVENT_SEGMENT_SIZE``.
    """

    if events is not None:
        return _project_events(db, list(events))
    changed = 0
    last_id = 0
    while True:
        segment = db.scalars(
            select(Event)
            .where(Event.id > last_id)
            .order_by(Event.id)
            .limit(_EVENT_SEGMENT_SIZE)
        ).all()
        if not segment:
            return changed
        last_id = segment[-1].id
        changed += _project_events(db, segment)
        # Flushed and no longer referenced here: the session holds clean rows
        # weakly, so the segment's Events and NewsItems can be freed.
        del segment


def _project_events(db: Session, events: list[Event]) -> int:
    event_rows = [event for event in events if _is_official_event(event)]
    # Projection is called by the writers and the news GETs (#1665: not the
    # dashboard).  Batch-load the
    # small relational context once so a market-sized event set cannot turn
    # into an N+1 query storm.
    # Each IN list goes in batches of _IN_BATCH_SIZE values: a full projection
    # of a large database has more keys than SQLite binds in one statement
    # (Issue #791).
    instrument_ids = sorted(
        {int(event.instrument_id) for event in event_rows if event.instrument_id}
    )
    instruments_by_id = {
        instrument.id: instrument
        for batch in _batches(instrument_ids)
        for instrument in db.scalars(
            select(Instrument).where(Instrument.id.in_(batch))
        ).all()
    }
    memberships_by_instrument: dict[int, list[tuple[GroupMembership, ThemeGroup]]] = {}
    for batch in _batches(instrument_ids):
        # Batches follow the sorted ids, so each instrument's rows stay in
        # group order as with one query.
        for membership, group in db.execute(
            select(GroupMembership, ThemeGroup)
            .join(ThemeGroup, ThemeGroup.id == GroupMembership.group_id)
            .where(
                GroupMembership.instrument_id.in_(batch),
                ThemeGroup.active.is_(True),
            )
            .order_by(GroupMembership.instrument_id, GroupMembership.group_id)
        ).all():
            memberships_by_instrument.setdefault(membership.instrument_id, []).append(
                (membership, group)
            )
    canonical_keys = sorted({_canonical_key(event) for event in event_rows})
    items_by_key = {
        item.canonical_key: item
        for batch in _batches(canonical_keys)
        for item in db.scalars(
            select(NewsItem).where(NewsItem.canonical_key.in_(batch))
        ).all()
    }

    changed = 0
    for event in event_rows:
        instrument = (
            instruments_by_id.get(event.instrument_id) if event.instrument_id else None
        )
        theme_ids = _verified_theme_ids_from_rows(
            event,
            instrument,
            memberships_by_instrument.get(event.instrument_id, []),
        )
        canonical_key = _canonical_key(event)
        item = items_by_key.get(canonical_key)
        is_new = item is None
        if item is None:
            item = NewsItem(canonical_key=canonical_key)
            db.add(item)
            items_by_key[canonical_key] = item

        tracked_fields = (
            "dedupe_cluster_id",
            "category",
            "source_kind",
            "source_name",
            "source_url",
            "source_url_kind",
            "source_item_id",
            "title",
            "summary",
            "language",
            "published_at",
            "event_at",
            "event_date",
            "time_basis",
            "time_precision",
            "time_consistency",
            "display_time",
            "collected_at",
            "symbols_json",
            "theme_ids_json",
            "impact_scope",
            "impact_direction",
            "impact_rationale",
            "impact_method",
            "confidence",
            "raw_payload_id",
            "event_id",
            "content_hash",
            "status",
        )
        before = {field: getattr(item, field, None) for field in tracked_fields}

        source_url, source_url_kind = _source_url(event)
        temporal = _temporal_fields(event)
        time_conflict = temporal["time_consistency"] == "conflict"
        values = {
            "dedupe_cluster_id": canonical_key,
            "category": "company" if instrument else "taiwan",
            "source_kind": "official_disclosure",
            "source_name": _source_name(event),
            "source_url": source_url,
            "source_url_kind": source_url_kind,
            "source_item_id": _source_item_id(event),
            "title": event.title,
        }
        for key, value in values.items():
            setattr(item, key, value)
        # Do not reactivate an item that an operator or a later reconciliation
        # explicitly marked duplicate/retracted/superseded.
        item_status = item.status
        if is_new or item_status in {None, "active", "quarantined"}:
            item.status = "quarantined" if time_conflict else "active"
        # A missing official description remains missing.  No summary is
        # synthesized from a title or event type.
        item.summary = event.description
        item.language = "zh-Hant"
        for key, value in temporal.items():
            setattr(item, key, value)
        item.collected_at = event.collected_at
        # A time-conflicted MOPS row remains available by id for audit, but it
        # must not create a product association, theme context, or action
        # priority until an operator verifies the chronology.
        item.symbols_json = (
            [] if time_conflict else ([instrument.symbol] if instrument else [])
        )
        item.theme_ids_json = [] if time_conflict else theme_ids
        item.impact_scope = (
            "market" if time_conflict else ("instrument" if instrument else "market")
        )
        item.impact_direction = "unknown"
        item.impact_rationale = None
        item.impact_method = (
            "time_consistency_conflict" if time_conflict else "default_unknown"
        )
        item.confidence = (
            "unknown" if time_conflict else ("high" if instrument else "unknown")
        )
        item.raw_payload_id = event.raw_payload_id
        item.event_id = event.id
        item.content_hash = _content_hash(event, instrument, theme_ids)
        after = {field: getattr(item, field, None) for field in tracked_fields}
        changed += int(is_new or before != after)
    db.flush()
    return changed


# Bump when a change to this module makes the projection of an unchanged Event
# differ (fields, theme validation, time rules): the stored fingerprint then no
# longer matches and the next GET (or ``worker.cli news-project``) projects
# every Event again (#476).
NEWS_PROJECTION_VERSION = "news_projection_v1"
NEWS_PROJECTION_STATE_KEY = "official_events"

# Events: rows, the newest id and times, and content totals.  ``updated_at``
# moves on every ORM write that changes a row; the totals catch a Core or raw
# SQL correction that left it alone (#476 review 6644932172).
_EVENT_AGGREGATE = (
    "SELECT count(*), max(id), max(collected_at), max(updated_at), "
    "total(length(title)), total(length(description)), "
    f"total({json_length_sql('details_json')}), total(length(source)), total(length(endpoint)), "
    "total(raw_payload_id), total(instrument_id), total(julianday(event_date)), "
    "total(length(event_type)) FROM events"
)
_NEWS_AGGREGATE = "SELECT count(*), max(id) FROM news_items WHERE event_id IS NOT NULL"


def news_projection_basis(db: Session) -> dict[str, object]:
    """What the official-event projection depends on, as cheap aggregates."""

    return {
        "version": NEWS_PROJECTION_VERSION,
        "events": aggregate(db, _EVENT_AGGREGATE),
        "news_items": aggregate(db, _NEWS_AGGREGATE),
        "taxonomy": taxonomy_digest(db),
    }


def project_news(db: Session) -> int:
    """Project every official Event and record the fingerprint it ran against.

    The worker calls it before committing a write of Events or memberships;
    the GETs call it through ``ensure_news_projection`` when the stored
    fingerprint is stale.  Returns the changed NewsItem count.
    """

    changed = sync_news_from_events(db)
    _record_projection(db)
    return changed


def _record_projection(db: Session) -> None:
    basis = news_projection_basis(db)
    state = db.get(NewsProjectionState, NEWS_PROJECTION_STATE_KEY)
    if state is None:
        state = NewsProjectionState(key=NEWS_PROJECTION_STATE_KEY)
        db.add(state)
    state.fingerprint = digest(basis)
    # Written even when equal to what this session loaded: a correction in this
    # transaction marked the stored row stale behind the loaded object.
    flag_modified(state, "fingerprint")
    state.basis_json = basis
    state.projected_at = utcnow()
    db.flush()


# What the projection of one stored Event reads besides the Event row itself
# (``sync_news_from_events``, ``_verified_theme_ids_from_rows``,
# ``_is_verified_theme_for_instrument``): the memberships and groups whole, and
# of the instruments that existed at the checkpoint only exchange, symbol and
# industry.  An instrument created later has a new id no stored Event refers
# to, and a status change is not read by the projection (Issue #715).
_PROJECTION_INPUT_QUERIES = (
    "SELECT * FROM group_memberships ORDER BY id",
    "SELECT * FROM theme_groups ORDER BY id",
    "SELECT id, exchange, symbol, industry FROM instruments "
    "WHERE id <= :max_instrument_id ORDER BY id",
)


def _projection_inputs_digest(db: Session, max_instrument_id: int) -> str:
    hasher = hashlib.sha256()
    for sql in _PROJECTION_INPUT_QUERIES:
        hasher.update(b"\x00")
        for row in db.execute(sql_text(sql), {"max_instrument_id": max_instrument_id}):
            hasher.update(repr(tuple(row)).encode("utf-8"))
            hasher.update(b"\x01")
    return hasher.hexdigest()


@dataclass(frozen=True)
class ProjectionCheckpoint:
    """The projection state before a writer touches Events (Issue #715)."""

    current: bool
    inputs_digest: str
    max_event_id: int
    max_instrument_id: int
    taken_at: datetime


def projection_checkpoint(db: Session) -> ProjectionCheckpoint:
    """Record, before any write, whether every stored Event is projected.

    ``full_projection_reason`` then says whether projecting only the Events the
    writer touched equals a full projection.  Costs the fingerprint's
    aggregates and the small taxonomy tables; no Event or NewsItem is loaded.
    """

    taken_at = utcnow()
    state = db.get(NewsProjectionState, NEWS_PROJECTION_STATE_KEY)
    current = state is not None and state.fingerprint == digest(
        news_projection_basis(db)
    )
    max_instrument_id = int(
        db.scalar(sql_text("SELECT coalesce(max(id), 0) FROM instruments")) or 0
    )
    return ProjectionCheckpoint(
        current=current,
        inputs_digest=_projection_inputs_digest(db, max_instrument_id),
        max_event_id=int(
            db.scalar(sql_text("SELECT coalesce(max(id), 0) FROM events")) or 0
        ),
        max_instrument_id=max_instrument_id,
        taken_at=taken_at,
    )


def full_projection_reason(
    db: Session, checkpoint: ProjectionCheckpoint, touched_ids: Iterable[int]
) -> str | None:
    """Why projecting only ``touched_ids`` would differ from ``project_news``.

    None when, since ``checkpoint``: every stored Event was projected (the
    fingerprint was current), what the projection reads besides the Event did
    not change, and no Event outside ``touched_ids`` was inserted or written
    through the ORM (another process, after the checkpoint).  A full projection
    would then change no other NewsItem (Issue #715).
    """

    if not checkpoint.current:
        return "fingerprint_stale"
    if (
        _projection_inputs_digest(db, checkpoint.max_instrument_id)
        != checkpoint.inputs_digest
    ):
        return "projection_inputs_changed"
    db.flush()
    touched = set(touched_ids)
    others = db.scalars(
        select(Event.id).where(
            or_(
                Event.id > checkpoint.max_event_id,
                Event.updated_at >= checkpoint.taken_at,
            )
        )
    ).all()
    if any(event_id not in touched for event_id in others):
        return "concurrent_event_write"
    return None


def project_touched_news(db: Session, events: Iterable[Event]) -> int:
    """Project ``events`` only and record the fingerprint as ``project_news`` does.

    Call it only when ``full_projection_reason`` returned None: the fingerprint
    then says every stored Event is projected, which it is.  The cost follows
    ``events``, not the stored history (Issue #715).  Returns the changed
    NewsItem count.
    """

    rows = sorted({event.id: event for event in events}.values(), key=lambda e: e.id)
    changed = sync_news_from_events(db, rows)
    _record_projection(db)
    return changed


# What a GET compares (#1869): the newest ids and the counts, from indexes alone.
# ``_EVENT_AGGREGATE`` begins with the same two values, so the stored basis has them.
_EVENT_COUNT = "SELECT count(*), max(id) FROM events"
# A fingerprint no digest equals: a stored Event changed since the projection.
_STALE = "stale"


def _mark_projection_stale(connection: Connection | Session) -> None:
    connection.execute(
        update(NewsProjectionState)
        .where(NewsProjectionState.key == NEWS_PROJECTION_STATE_KEY)
        .values(fingerprint=_STALE)
    )


@sa_event.listens_for(Event, "after_update")
def _event_corrected(_mapper: Any, connection: Connection, target: Event) -> None:
    """An ORM correction marks the projection stale in its own transaction."""

    session = object_session(target)
    if session is None or session.is_modified(target):
        _mark_projection_stale(connection)


@sa_event.listens_for(Session, "do_orm_execute")
def _events_corrected_by_statement(state: ORMExecuteState) -> None:
    """So does an ``update(Event)`` statement, which moves no ``updated_at``."""

    if state.is_update and state.statement.table.name == Event.__tablename__:
        _mark_projection_stale(state.session)


def ensure_news_projection(db: Session) -> bool:
    """Project only when the inputs changed since the last projection.

    Returns whether anything was written (the caller commits).  Runs on every
    news GET, so it reads indexes and the small taxonomy tables, never the
    Event rows (#1869: 124 MB from disk).  A correction through the ORM or an
    ``update(Event)`` left the state marked stale.  Raw SQL that rewrites an
    Event in place is seen by the writers' full fingerprint
    (``projection_checkpoint``: the next collect) or ``news-project``.
    """

    state = db.get(NewsProjectionState, NEWS_PROJECTION_STATE_KEY)
    events = aggregate(db, _EVENT_COUNT)
    items = aggregate(db, _NEWS_AGGREGATE)
    if state is None and events[0] == "0" and items[0] == "0":
        # No Event and no projected item: a projection would write nothing,
        # so a read of such a database stays a read.
        return False
    if state is not None and state.fingerprint != _STALE:
        stored = state.basis_json
        if (
            stored.get("version") == NEWS_PROJECTION_VERSION
            and stored.get("events", [])[:2] == events
            and stored.get("news_items") == items
            and stored.get("taxonomy") == taxonomy_digest(db)
        ):
            return False
    project_news(db)
    return True
