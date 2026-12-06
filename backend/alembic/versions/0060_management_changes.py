"""Add the management change table.

Revision ID: 0060_management_changes
Revises: 0059_capital_reduction_terms

``management_changes`` keeps one row an officer that the 主旨 of a stored MOPS
material-information event names with a change word (Issue #1324, #1319
decision 7453054574): the ``events`` row, its instrument, 發言日期 and 發言時間,
the officer (``role``), the subject's own 辭任／新任… words (``change_hint``),
whether it is a 補充／更正／簡歷 subject (``amendment``), the subject and the
``rule_version`` that gave the row.  Only the research database is written
(``worker.management_changes``); the production database gets the empty table,
so both keep one schema.  Additive: no existing row is read or changed.  The
downgrade drops the table and its rows; ``management-changes backfill``
rebuilds them from ``events`` with no request.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    inspect,
)

revision = "0060_management_changes"
down_revision = "0059_capital_reduction_terms"
branch_labels = None
depends_on = None

TABLE = "management_changes"


def upgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        Column("id", Integer, primary_key=True),
        Column(
            "event_id",
            Integer,
            ForeignKey("events.id", ondelete="CASCADE"),
            nullable=False,
        ),
        Column("instrument_id", Integer, ForeignKey("instruments.id"), nullable=True),
        Column("announced_date", Date, nullable=False),
        Column("announced_time", String(length=8), nullable=True),
        Column("role", String(length=20), nullable=False),
        Column("change_hint", String(length=40), nullable=True),
        Column("amendment", Boolean, nullable=False),
        Column("title", Text, nullable=False),
        Column("rule_version", String(length=40), nullable=False),
        UniqueConstraint("event_id", "role", name="uq_management_changes"),
    )
    # event_id is the first column of uq_management_changes: no index of its own.
    for column in ("instrument_id", "announced_date", "role"):
        op.create_index(f"ix_{TABLE}_{column}", TABLE, [column])


def downgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
