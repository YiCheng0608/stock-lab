"""Add the daily performance rollups of the API's natural traffic.

Revision ID: 0081_perf_rollups
Revises: 0080_notify_sends

``perf_rollups`` keeps one row for each Taipei day, program version, route
template and schedule overlap (Issue #1668): sample, error, cancel and cache
counts and the median and P95 of the API's own timing lines. The scheduler's
perf-rollup job writes it from ``<data>/logs/perf``; GET requests only read it.
Additive: no existing row is read or changed; the table starts empty.  The
downgrade drops the table and the rollups in it (the job rebuilds the last 14
days from the kept lines after an upgrade again).
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import (
    Column,
    Date,
    DateTime,
    Float,
    Integer,
    String,
    UniqueConstraint,
    inspect,
)

revision = "0081_perf_rollups"
down_revision = "0080_notify_sends"
branch_labels = None
depends_on = None

TABLE = "perf_rollups"


def upgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        Column("id", Integer, primary_key=True),
        Column("day", Date, nullable=False),
        Column("version", String(length=40), nullable=False),
        Column("method", String(length=10), nullable=False),
        Column("route", String(length=200), nullable=False),
        Column("overlap", String(length=10), nullable=False),
        Column("samples", Integer, nullable=False),
        Column("ok", Integer, nullable=False),
        Column("errors", Integer, nullable=False),
        Column("cancelled", Integer, nullable=False),
        Column("cache_known", Integer, nullable=False),
        Column("cache_hits", Integer, nullable=False),
        Column("total_median_ms", Float, nullable=True),
        Column("total_p95_ms", Float, nullable=True),
        Column("ttfb_median_ms", Float, nullable=True),
        Column("ttfb_p95_ms", Float, nullable=True),
        Column("sql_count_median", Float, nullable=True),
        Column("computed_at", DateTime, nullable=False),
        UniqueConstraint(
            "day", "version", "method", "route", "overlap", name="uq_perf_rollup"
        ),
    )


def downgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
