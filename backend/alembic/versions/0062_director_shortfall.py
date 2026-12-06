"""Add the directors' and supervisors' shareholding shortfall table.

Revision ID: 0062_director_shortfall
Revises: 0061_securities_lending_trades

``director_shortfall_monthly`` keeps one company of one siis monthly report of
one market: ``IRB100`` (董事、監察人持股不足法定成數彙總表: shares issued; the
directors' (no independent ones) and the supervisors' required shares, shares
held, 法人代表人分戶集保 and 保留運用決定權信託 shares and shortfall; 已通知) and
``IRB210`` (持股不足法定成數連續達 3 個月以上彙總表: the company and how many
months in a row).  ``instrument_id`` is NULL when no instrument matches; the
code and name are as published.  Each row names its source, report month, data
date (資料日期) and raw payload (Issue #1330, #1326 decision 7460105996).  Only
the research database is written (``worker.insider_backfill``); the production
database gets the empty table, so both keep one schema.  Additive: no existing
row is read or changed.  The downgrade drops the table and its rows;
``insider backfill --feed irb100 --feed irb210 --reapply`` rebuilds them from
the stored raw with no request.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    inspect,
)

revision = "0062_director_shortfall"
down_revision = "0061_securities_lending_trades"
branch_labels = None
depends_on = None

TABLE = "director_shortfall_monthly"


def _holders(role: str) -> list[Column]:
    return [
        Column(f"{role}_required", Integer, nullable=True),
        Column(f"{role}_held", Integer, nullable=True),
        Column(f"{role}_representative_custody", Integer, nullable=True),
        Column(f"{role}_trust", Integer, nullable=True),
        Column(f"{role}_shortfall", Integer, nullable=True),
    ]


def upgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        Column("id", Integer, primary_key=True),
        Column("period_month", Date, nullable=False),
        Column("market", String(length=10), nullable=False),
        Column("instrument_id", Integer, ForeignKey("instruments.id"), nullable=True),
        Column("symbol", String(length=20), nullable=False),
        Column("name", String(length=120), nullable=True),
        Column("shares_issued", Integer, nullable=True),
        *_holders("director"),
        *_holders("supervisor"),
        Column("notified", String(length=20), nullable=True),
        Column("consecutive_3m", Boolean, nullable=True),
        Column("consecutive_months", Integer, nullable=True),
        Column("consecutive_over_year", Boolean, nullable=True),
        Column("source", String(length=40), nullable=False),
        Column("data_as_of", Date, nullable=False),
        Column(
            "raw_payload_id", Integer, ForeignKey("raw_payloads.id"), nullable=False
        ),
        Column("collected_at", DateTime, nullable=False),
        UniqueConstraint(
            "period_month",
            "source",
            "market",
            "symbol",
            name="uq_director_shortfall_monthly",
        ),
    )
    # period_month is the first column of the unique constraint.
    for column in ("instrument_id", "raw_payload_id"):
        op.create_index(f"ix_{TABLE}_{column}", TABLE, [column])


def downgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
