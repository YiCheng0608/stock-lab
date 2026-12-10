"""Add the block trades table of the research database.

Revision ID: 0068_block_trades
Revises: 0067_fund_flows

``block_trades`` keeps one block trade (鉅額交易, 單一證券) of TWSE ``BFIAUU``:
its date, the security (``instrument_id`` NULL when no TWSE instrument has a
bar that day; the code and name as published), 交易別 and 交割期別 as written
(NULL where the session's layout has no such column), price, shares and amount
(Issue #1436, #1428 decision 7572060615).  Each row names its source, data
date, raw payload and its position in that payload.  Only the research database
is written (``worker.block_trades``); the production database gets the empty
table, so both keep one schema.  Additive: no existing row is read or changed.
The downgrade drops the table and its rows; ``block-trades backfill --reapply``
rebuilds them from the stored raw with no request.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import (
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    inspect,
)

revision = "0068_block_trades"
down_revision = "0067_fund_flows"
branch_labels = None
depends_on = None

TABLE = "block_trades"


def upgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        Column("id", Integer, primary_key=True),
        Column("trade_date", Date, nullable=False),
        Column("instrument_id", Integer, ForeignKey("instruments.id"), nullable=True),
        Column("symbol", String(length=20), nullable=False),
        Column("name", String(length=120), nullable=True),
        Column("trade_kind", String(length=20), nullable=True),
        Column("settlement", String(length=20), nullable=True),
        Column("price", Float, nullable=True),
        Column("shares", Integer, nullable=True),
        Column("amount", Float, nullable=True),
        Column("row_number", Integer, nullable=False),
        Column("source", String(length=40), nullable=False),
        Column("data_as_of", Date, nullable=False),
        Column(
            "raw_payload_id", Integer, ForeignKey("raw_payloads.id"), nullable=False
        ),
        Column("collected_at", DateTime, nullable=False),
        UniqueConstraint("raw_payload_id", "row_number", name="uq_block_trades"),
    )
    # raw_payload_id is the first column of the unique constraint.
    for column in ("trade_date", "instrument_id"):
        op.create_index(f"ix_{TABLE}_{column}", TABLE, [column])


def downgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
