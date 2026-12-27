"""Ex-rights days announced ahead by the exchanges (Issue #1942, docs/spec/ai_list.md).

An ex-rights day's ``corporate_actions`` row is written by that day's evening daily, so
on its morning only the announcement knows of it.  Each daily keeps both exchanges'
announcement tables as raw captures (``worker.sources.ANNOUNCED_ACTION_FEEDS``: TWSE
``TWT48U_ALL``, TPEx ``tpex_exright_prepost``); this module reads the latest one of each
and nothing of it is written to the database.

``basis_changed`` is the one question the page, the 08:45 message and the intraday alerts
ask of an AI list's levels.  What must stay on stored rows only (the evening's
``ai_list_open_checks``, adding a pick to the tracking, the list's own input) calls
``ai_list.corporate_action_after`` or reads ``corporate_actions`` itself.
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from .ai_list import corporate_action_after
from .models import Instrument, RawPayload
from .raw_paths import read_raw_bytes

LOGGER = logging.getLogger(__name__)


class AnnouncedActions:
    """The announced ex-rights days of each exchange's latest capture.

    Make one per request or run: an exchange's file is read once, when first asked.
    Only the latest capture counts, so a cancelled or moved day is gone with it.
    Without a capture, or with one that cannot be read, the exchange has no
    announcements and the caller is left with the stored rows; only the unreadable one
    is a warning in the log.  AS_OF (naive UTC) reads only the captures collected by
    then.

    The latest capture is the one of the highest ``raw_payloads.id``: this relies on
    ids growing in the order of collection.  Both endpoints take no date and answer
    the announcements of the moment, so a newer row is a newer table.  The table has
    no index on endpoint; from the newest id back the walk stops at the first match,
    where ordering by ``collected_at`` would read and sort every row (#1942 decision
    8119443537).
    """

    def __init__(self, db: Session, as_of: datetime | None = None) -> None:
        self.db = db
        self.as_of = as_of
        self._days: dict[str, dict[str, set[date]]] = {}

    def _read(self, exchange: str) -> dict[str, set[date]]:
        # worker.sources is imported on use, as the other app modules do.
        from worker.sources import ANNOUNCED_ACTION_FEEDS, announced_action_dates

        if exchange not in ANNOUNCED_ACTION_FEEDS:
            return {}
        source, endpoint, *_keys = ANNOUNCED_ACTION_FEEDS[exchange]
        query = select(RawPayload.payload_path).where(
            RawPayload.source == source, RawPayload.endpoint == endpoint
        )
        if self.as_of is not None:
            query = query.where(RawPayload.collected_at <= self.as_of)
        found = self.db.execute(query.order_by(RawPayload.id.desc()).limit(1)).first()
        if found is None:
            LOGGER.info("announced ex-rights: no capture exchange=%s", exchange)
            return {}
        try:
            return announced_action_dates(
                json.loads(read_raw_bytes(found[0])), exchange
            )
        except Exception as error:  # noqa: BLE001 - the stored rows still answer
            LOGGER.warning(
                "announced ex-rights unreadable exchange=%s error=%s",
                exchange,
                type(error).__name__,
            )
            return {}

    def between(self, exchange: str, symbol: str, after: date, through: date) -> bool:
        """Whether SYMBOL has an announced day after AFTER and on or before THROUGH."""

        if exchange not in self._days:
            self._days[exchange] = self._read(exchange)
        days = self._days[exchange].get(symbol, ())
        return any(after < day <= through for day in days)


def basis_changed(
    db: Session,
    instrument_id: int,
    after: date,
    through: date,
    announced: AnnouncedActions,
) -> bool:
    """Whether the stock has a corporate action, stored or announced, dated after AFTER
    and on or before THROUGH: levels of AFTER are then on another basis."""

    if corporate_action_after(db, instrument_id, after, through):
        return True
    stock = db.get(Instrument, instrument_id)
    return stock is not None and announced.between(
        stock.exchange, stock.symbol, after, through
    )
