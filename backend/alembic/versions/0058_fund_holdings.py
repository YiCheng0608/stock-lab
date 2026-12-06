"""Add the fund holdings table.

Revision ID: 0058_fund_holdings
Revises: 0057_corporate_decisions

``fund_holdings`` keeps one holding of a domestic fund of SITCA's 基金投資明細
(Issue #1312, #1 decision 7451426614): the monthly top ten (IN2629,
``top10_monthly``) and the quarterly holdings over 1% of net assets (IN2630,
``over1pct_quarterly``), the source's strings as written, the instrument (NULL
when none holds the period's last day), ``available_date`` by
``available_rule``, ``first_seen_at`` and the raw it came from.  Both databases
write it (``worker.fund_holdings``: the research one backfills, the production
one collects each new period).  Additive: no existing row is read or changed.
The downgrade drops the table and its rows; ``fund-holdings reread`` rebuilds
them from the stored raw.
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

revision = "0058_fund_holdings"
down_revision = "0057_corporate_decisions"
branch_labels = None
depends_on = None

TABLE = "fund_holdings"


def upgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        Column("id", Integer, primary_key=True),
        Column("period", String(length=7), nullable=False),
        Column("disclosure", String(length=24), nullable=False),
        Column("fund_type", String(length=10), nullable=False),
        Column("fund_name", String(length=400), nullable=False),
        Column("line_no", Integer, nullable=False),
        Column("rank", Integer, nullable=True),
        Column("asset_kind", String(length=60), nullable=False),
        Column("security_code", String(length=60), nullable=False),
        Column("security_name", String(length=200), nullable=False),
        Column("instrument_id", Integer, ForeignKey("instruments.id"), nullable=True),
        Column("amount", Float, nullable=True),
        Column("nav_pct", Float, nullable=True),
        Column("available_date", Date, nullable=True),
        Column("available_rule", String(length=40), nullable=False),
        Column("first_seen_at", DateTime, nullable=False),
        Column("collected_at", DateTime, nullable=False),
        Column(
            "raw_payload_id", Integer, ForeignKey("raw_payloads.id"), nullable=False
        ),
        Column("source", String(length=40), nullable=False),
        UniqueConstraint(
            "period",
            "disclosure",
            "fund_type",
            "fund_name",
            "line_no",
            name="uq_fund_holdings",
        ),
    )
    for column in ("period", "security_code", "instrument_id", "raw_payload_id"):
        op.create_index(f"ix_{TABLE}_{column}", TABLE, [column])


def downgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
