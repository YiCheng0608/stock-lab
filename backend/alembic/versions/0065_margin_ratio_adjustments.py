"""Add the margin ratio adjustments table of the research database.

Revision ID: 0065_margin_ratio_adjustments
Revises: 0064_large_trader_positions

``margin_ratio_adjustments`` keeps one adjustment of a security's margin ratio
(降低融資比率、提高融券保證金成數): one (code, reason, 起日) of TWSE ``BFIB9U``
(2011 on, one request a quarter) or one run of one adjustment in the TPEx
margin report's 備註 the research database already has
(``margin_lists.members_json``, 2007-06-01 on, 0 requests).  Each row names its source, data date and, for
TWSE, its raw payload; ``instrument_id`` is NULL when no instrument matches
(Issue #1374, #1369 decision 7505776146).  Only the research database is
written (``worker.margin_ratio``); the production database gets the empty
table, so both keep one schema.  Additive: no existing row is read or changed.
The downgrade drops the table and its rows; ``margin-ratio backfill
--reapply`` rebuilds them from the stored raw and ``margin_lists`` with no
request.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    inspect,
)

revision = "0065_margin_ratio_adjustments"
down_revision = "0064_large_trader_positions"
branch_labels = None
depends_on = None

TABLE = "margin_ratio_adjustments"


def upgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        Column("id", Integer, primary_key=True),
        Column("exchange", String(length=10), nullable=False),
        Column("instrument_id", Integer, ForeignKey("instruments.id"), nullable=True),
        Column("symbol", String(length=20), nullable=False),
        Column("name", String(length=120), nullable=True),
        Column("start_date", Date, nullable=True),
        Column("resume_date", Date, nullable=True),
        Column("financing_cut", Integer, nullable=True),
        Column("short_margin_raise", Integer, nullable=True),
        Column("reasons_json", JSON, nullable=False),
        Column("readable", Boolean, nullable=False),
        Column("entry_key", String(length=80), nullable=False),
        Column("detail_json", JSON, nullable=False),
        Column("source", String(length=40), nullable=False),
        Column("data_as_of", Date, nullable=False),
        Column("raw_payload_id", Integer, ForeignKey("raw_payloads.id"), nullable=True),
        Column("collected_at", DateTime, nullable=False),
        UniqueConstraint("source", "entry_key", name="uq_margin_ratio_adjustment"),
    )
    for column in ("instrument_id", "symbol", "raw_payload_id"):
        op.create_index(f"ix_{TABLE}_{column}", TABLE, [column])


def downgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
