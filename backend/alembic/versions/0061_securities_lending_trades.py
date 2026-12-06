"""Add the securities lending trade and fee change tables.

Revision ID: 0061_securities_lending_trades
Revises: 0060_management_changes

``securities_lending_trades`` keeps one trade of the TWSE securities lending
system (證交所借券系統) from ``t13sa710`` (歷史借券成交明細): its date, the
security (``instrument_id`` NULL when no instrument matches; the code and name
as published), 定價／競價／議借, quantity in trading units, fee rate, close,
agreed return date and days, and the ``**`` mark of a fee changed later.
``securities_lending_fee_changes`` keeps one row of ``TWTBCU`` (議借費率異動申報明細):
trade date, change date, the security and the rates after and before (Issue
#1328, #1326 decision 7460105996).  Each row names its source, data date, raw
payload and its position in that payload.  Only the research database is
written (``worker.securities_lending_trades``); the production database gets
the two empty tables, so both keep one schema.  Additive: no existing row is
read or changed.  The downgrade drops the two tables and their rows;
``securities-lending trades-backfill --reapply`` rebuilds them from the stored
raw with no request.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import (
    Boolean,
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

revision = "0061_securities_lending_trades"
down_revision = "0060_management_changes"
branch_labels = None
depends_on = None

TABLES = ("securities_lending_trades", "securities_lending_fee_changes")


def _security() -> list[Column]:
    return [
        Column("instrument_id", Integer, ForeignKey("instruments.id"), nullable=True),
        Column("symbol", String(length=20), nullable=False),
        Column("name", String(length=120), nullable=True),
    ]


def _provenance(table: str) -> list:
    return [
        Column("row_number", Integer, nullable=False),
        Column("source", String(length=40), nullable=False),
        Column("data_as_of", Date, nullable=False),
        Column(
            "raw_payload_id", Integer, ForeignKey("raw_payloads.id"), nullable=False
        ),
        Column("collected_at", DateTime, nullable=False),
        UniqueConstraint("raw_payload_id", "row_number", name=f"uq_{table}"),
    ]


def upgrade() -> None:
    tables = set(inspect(op.get_bind()).get_table_names())
    if "securities_lending_trades" not in tables:
        op.create_table(
            "securities_lending_trades",
            Column("id", Integer, primary_key=True),
            Column("trade_date", Date, nullable=False),
            *_security(),
            Column("trade_type", String(length=20), nullable=False),
            Column("quantity", Integer, nullable=True),
            Column("fee_rate", Float, nullable=True),
            Column("close_price", Float, nullable=True),
            Column("return_date", Date, nullable=True),
            Column("days", Integer, nullable=True),
            Column("fee_changed", Boolean, nullable=False),
            *_provenance("securities_lending_trades"),
        )
        # raw_payload_id is the first column of the unique constraint.
        for column in ("trade_date", "instrument_id"):
            op.create_index(
                f"ix_securities_lending_trades_{column}",
                "securities_lending_trades",
                [column],
            )
    if "securities_lending_fee_changes" not in tables:
        op.create_table(
            "securities_lending_fee_changes",
            Column("id", Integer, primary_key=True),
            Column("trade_date", Date, nullable=False),
            Column("change_date", Date, nullable=False),
            *_security(),
            Column("rate_after", Float, nullable=True),
            Column("rate_before", Float, nullable=True),
            *_provenance("securities_lending_fee_changes"),
        )
        for column in ("trade_date", "change_date", "instrument_id"):
            op.create_index(
                f"ix_securities_lending_fee_changes_{column}",
                "securities_lending_fee_changes",
                [column],
            )


def downgrade() -> None:
    for table in reversed(TABLES):
        if inspect(op.get_bind()).has_table(table):
            op.drop_table(table)
