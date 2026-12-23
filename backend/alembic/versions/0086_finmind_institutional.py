"""Add FinMind's TPEx institutional net buys before the official ones start.

Revision ID: 0086_finmind_institutional
Revises: 0085_industry_macro

``finmind_institutional_daily`` keeps one TPEx stock's foreign, investment trust and
dealer net shares of one session, 2007-04-23..2014-11-28, from FinMind (Issue #1755,
decision 7968712030).  Apart from ``chip_snapshots``, whose rows stay official and
unchanged; a group FinMind has no row for is NULL.  Each row names its source and
raw payload.  Only the research database is written (``worker.finmind_insti``); the
production database gets the empty table, so both keep one schema.  Additive: no
existing row is read or changed.  The downgrade drops the table and its rows;
``finmind-insti apply`` rebuilds them from the fetched files.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import (
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    inspect,
)

revision = "0086_finmind_institutional"
down_revision = "0085_industry_macro"
branch_labels = None
depends_on = None

TABLE = "finmind_institutional_daily"


def upgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        Column("id", Integer, primary_key=True),
        Column("instrument_id", Integer, ForeignKey("instruments.id"), nullable=False),
        Column("trading_date", Date, nullable=False),
        Column("foreign_net_shares", Integer, nullable=True),
        Column("trust_net_shares", Integer, nullable=True),
        Column("dealer_net_shares", Integer, nullable=True),
        Column("available_date", Date, nullable=False),
        Column("source", String(length=40), nullable=False),
        Column(
            "raw_payload_id", Integer, ForeignKey("raw_payloads.id"), nullable=False
        ),
        Column("collected_at", DateTime, nullable=False),
        UniqueConstraint(
            "instrument_id", "trading_date", name="uq_finmind_institutional_daily"
        ),
    )
    op.create_index(f"ix_{TABLE}_trading_date", TABLE, ["trading_date"])


def downgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
