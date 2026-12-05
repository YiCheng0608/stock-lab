"""Add the board decision table.

Revision ID: 0057_corporate_decisions
Revises: 0056_quarterly_statement_expenses

``corporate_decisions`` keeps one announcement of the stored MOPS ``t05st02``
lists whose subject is a board decision on a dividend or a capital reduction
(``source=mops_t05st02``, Issue #1273, #1270 decision 7430745258): 發言日期, 發言時間,
序號, 主旨, its ``kind`` and the ``rule_version`` that gave it, the market the list
gave on the day of the query, and the instrument (NULL when none holds the
date).  Only the research database is written (``worker.board_decisions``); the
production database gets the empty table, so both keep one schema.  Additive: no
existing row is read or changed.  The downgrade drops the table and its rows;
``decisions backfill --reapply`` rebuilds them from the stored raw.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import (
    Column,
    Date,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    inspect,
)

revision = "0057_corporate_decisions"
down_revision = "0056_quarterly_statement_expenses"
branch_labels = None
depends_on = None

TABLE = "corporate_decisions"


def upgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        Column("id", Integer, primary_key=True),
        Column("instrument_id", Integer, ForeignKey("instruments.id"), nullable=True),
        Column("symbol", String(length=30), nullable=False),
        Column("announced_date", Date, nullable=False),
        Column("announced_time", String(length=8), nullable=False),
        Column("serial_number", Integer, nullable=False),
        Column("kind", String(length=40), nullable=False),
        Column("title", Text, nullable=False),
        Column("market_kind_at_query", String(length=10), nullable=False),
        Column("query_date", Date, nullable=False),
        Column(
            "raw_payload_id", Integer, ForeignKey("raw_payloads.id"), nullable=False
        ),
        Column("source", String(length=40), nullable=False),
        Column("rule_version", String(length=40), nullable=False),
        UniqueConstraint(
            "symbol",
            "announced_date",
            "announced_time",
            "serial_number",
            name="uq_corporate_decisions",
        ),
    )
    for column in (
        "instrument_id",
        "announced_date",
        "kind",
        "query_date",
        "raw_payload_id",
    ):
        op.create_index(f"ix_{TABLE}_{column}", TABLE, [column])


def downgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
