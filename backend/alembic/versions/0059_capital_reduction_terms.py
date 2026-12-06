"""Add the capital reduction terms table.

Revision ID: 0059_capital_reduction_terms
Revises: 0058_fund_holdings

``capital_reduction_terms`` keeps the terms of the capital reduction behind each
``trading_halts`` row, one to one (Issue #1322, #1319 decision 7453054574): new
shares per thousand, cash refunded per share, the TWSE cash dividend and the
cash capital increase done with it, from TWSE ``TWTAVUDetail``
(``source=twse_twtavudetail``) or the stored TPEx ``revivt`` 詳細資料
(``source=tpex_revivt``).  Only the research database is written
(``worker.capital_reduction_terms``); the production database gets the empty
table, so both keep one schema.  Additive: no existing row is read or changed.
The downgrade drops the table and its rows; ``reduction-terms backfill --reapply``
rebuilds them with no request: the downgrade keeps ``raw_payloads``, and a TWSE
stop without a row rereads the latest stored answer of its endpoint.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import (
    JSON,
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    inspect,
)

revision = "0059_capital_reduction_terms"
down_revision = "0058_fund_holdings"
branch_labels = None
depends_on = None

TABLE = "capital_reduction_terms"


def upgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        Column("id", Integer, primary_key=True),
        Column(
            "trading_halt_id",
            Integer,
            ForeignKey("trading_halts.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        Column("source", String(length=40), nullable=False),
        Column("listed", Boolean, nullable=False),
        Column("new_shares_per_thousand", Float, nullable=True),
        Column("refund_per_share", Float, nullable=True),
        Column("cash_dividend_per_share", Float, nullable=True),
        Column("capital_increase_shares", Float, nullable=True),
        Column("subscription_price", Float, nullable=True),
        Column("endpoint", String(length=500), nullable=False),
        Column("data_as_of", String(length=40), nullable=False),
        Column("collected_at", DateTime, nullable=False),
        Column(
            "raw_payload_id", Integer, ForeignKey("raw_payloads.id"), nullable=False
        ),
        Column("details_json", JSON, nullable=False),
    )
    op.create_index(f"ix_{TABLE}_raw_payload_id", TABLE, ["raw_payload_id"])


def downgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
