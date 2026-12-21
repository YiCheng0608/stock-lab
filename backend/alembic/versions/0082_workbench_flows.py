"""Add the stored 選股工作台族群資金流 of each trading day.

Revision ID: 0082_workbench_flows
Revises: 0081_perf_rollups

``workbench_flows`` keeps one row for each trading day and version (Issue #1717): the
whole answer of ``GET /api/workbench/flow`` for that day, written by the daily's
``workbench_flow`` step and ``worker.cli workbench-flow``; GET requests only read it and
compute a day the table lacks. Additive: no existing row is read or changed; the table
starts empty. The downgrade drops the table and the rows in it (``worker.cli
workbench-flow --since`` rebuilds them from the stored bars after an upgrade again).
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import (
    JSON,
    Column,
    Date,
    DateTime,
    Integer,
    String,
    UniqueConstraint,
    inspect,
)

revision = "0082_workbench_flows"
down_revision = "0081_perf_rollups"
branch_labels = None
depends_on = None

TABLE = "workbench_flows"


def upgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        Column("id", Integer, primary_key=True),
        Column("trading_date", Date, nullable=False),
        Column("version", String(length=40), nullable=False),
        Column("payload_json", JSON, nullable=False),
        Column("computed_at", DateTime, nullable=False),
        Column("code_head", String(length=64), nullable=True),
        UniqueConstraint("trading_date", "version", name="uq_workbench_flow_day"),
    )


def downgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
