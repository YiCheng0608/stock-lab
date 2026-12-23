"""Add the US-listed ADRs' daily bars of five Taiwan stocks.

Revision ID: 0087_us_adr_daily
Revises: 0086_finmind_institutional

``us_adr_daily`` keeps one ADR's US session from FinMind (Issue #1792, decision
7974102230), for the AI lists' last challengers only: apart from ``instruments`` and
``market_bars``.  ``first_seen_at`` is the capture that first had the row, never
rewritten.  Additive: no existing row is read or changed.  The downgrade drops the
table and its rows; the prices can be asked again, the first-seen times cannot.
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

revision = "0087_us_adr_daily"
down_revision = "0086_finmind_institutional"
branch_labels = None
depends_on = None

TABLE = "us_adr_daily"


def upgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        Column("id", Integer, primary_key=True),
        Column("symbol", String(length=10), nullable=False),
        Column("trading_date", Date, nullable=False),
        Column("open", Float, nullable=False),
        Column("high", Float, nullable=False),
        Column("low", Float, nullable=False),
        Column("close", Float, nullable=False),
        Column("adj_close", Float, nullable=False),
        Column("volume", Integer, nullable=True),
        Column("currency", String(length=3), nullable=False),
        Column("source", String(length=40), nullable=False),
        Column(
            "raw_payload_id", Integer, ForeignKey("raw_payloads.id"), nullable=False
        ),
        Column("collected_at", DateTime, nullable=False),
        Column("first_seen_at", DateTime, nullable=False),
        UniqueConstraint("symbol", "trading_date", name="uq_us_adr_daily"),
    )


def downgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
