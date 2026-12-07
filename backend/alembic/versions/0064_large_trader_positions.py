"""Add the TAIFEX 大額交易人 positions table of the research database.

Revision ID: 0064_large_trader_positions
Revises: 0063_taifex_daily

``large_trader_positions`` keeps one 大額交易人 open-interest row of one
session: a futures or option product (a call or a put), the all-months
(``999999``) or weekly row, every large trader (0) or the specific
institutions among them (1), the top five and top ten traders' buy and sell
positions and the market's open interest.  Read from the
``dlLargeTraderFutDown``/``dlLargeTraderOptDown`` answers ``taifex-daily
backfill`` stored (Issue #1336, #1315 decision 7452077903 point 4), the stock
products matched to their instruments through ``taifex_contracts``.  Only the
research database is written (``worker.large_traders``); the production
database gets the empty table, so both keep one schema.  Additive: no existing
row is read or changed.  The downgrade drops the table and its rows;
``taifex-daily large-traders`` rebuilds them from the stored raw with no
request.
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

revision = "0064_large_trader_positions"
down_revision = "0063_taifex_daily"
branch_labels = None
depends_on = None

TABLE = "large_trader_positions"


def upgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        Column("id", Integer, primary_key=True),
        Column("trade_date", Date, nullable=False),
        Column("kind", String(length=10), nullable=False),
        Column("product", String(length=10), nullable=False),
        Column("name", String(length=120), nullable=False),
        Column("instrument_id", Integer, ForeignKey("instruments.id"), nullable=True),
        Column("call_put", String(length=4), nullable=False),
        Column("expiry", String(length=10), nullable=False),
        Column("expiry_kind", String(length=10), nullable=False),
        Column("trader_type", Integer, nullable=False),
        Column("top5_buy", Integer, nullable=True),
        Column("top5_sell", Integer, nullable=True),
        Column("top10_buy", Integer, nullable=True),
        Column("top10_sell", Integer, nullable=True),
        Column("market_open_interest", Integer, nullable=True),
        Column("source", String(length=40), nullable=False),
        Column("data_as_of", Date, nullable=False),
        Column(
            "raw_payload_id", Integer, ForeignKey("raw_payloads.id"), nullable=False
        ),
        Column("collected_at", DateTime, nullable=False),
        UniqueConstraint(
            "trade_date",
            "kind",
            "product",
            "call_put",
            "expiry",
            "trader_type",
            "source",
            name="uq_large_trader_positions",
        ),
    )
    # trade_date is the first column of the unique constraint.
    for column in ("product", "instrument_id", "raw_payload_id"):
        op.create_index(f"ix_{TABLE}_{column}", TABLE, [column])


def downgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
