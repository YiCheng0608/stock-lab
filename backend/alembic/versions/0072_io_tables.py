"""Add the input-output table tables of the research database.

Revision ID: 0072_io_tables
Revises: 0071_drop_redundant_indexes

``io_flows`` keeps one cell of one DGBAS 產業關聯表 (edition, year, table kind,
the source's row and column codes, value and unit), with the date it is taken as
published, how (``file_date`` or ``conservative``) and the first session a study
may use it; ``io_sectors`` the codes and names of each table's rows and columns
(Issue #1453, #1450 decision 7580581816).  Each row names its source, data date
and raw payload.  Only the research database is written (``worker.io_tables``);
the production database gets the empty tables, so both keep one schema.
Additive: no existing row is read or changed.  The downgrade drops the tables
and their rows; ``io-tables backfill --reapply`` rebuilds them from the stored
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

revision = "0072_io_tables"
down_revision = "0071_drop_redundant_indexes"
branch_labels = None
depends_on = None

FLOWS = "io_flows"
SECTORS = "io_sectors"


def upgrade() -> None:
    present = inspect(op.get_bind())
    if not present.has_table(FLOWS):
        op.create_table(
            FLOWS,
            Column("id", Integer, primary_key=True),
            Column("edition", String(length=10), nullable=False),
            Column("year", Integer, nullable=False),
            Column("table_kind", String(length=40), nullable=False),
            Column("row_code", String(length=20), nullable=False),
            Column("col_code", String(length=20), nullable=False),
            Column("value", Float, nullable=False),
            Column("unit", String(length=40), nullable=False),
            Column("available_date", Date, nullable=True),
            Column("available_basis", String(length=20), nullable=False),
            Column("source", String(length=40), nullable=False),
            Column("data_as_of", Date, nullable=False),
            Column(
                "raw_payload_id",
                Integer,
                ForeignKey("raw_payloads.id"),
                nullable=False,
            ),
            Column("collected_at", DateTime, nullable=False),
            UniqueConstraint(
                "edition",
                "year",
                "table_kind",
                "row_code",
                "col_code",
                name="uq_io_flows",
            ),
        )
        op.create_index(f"ix_{FLOWS}_available_date", FLOWS, ["available_date"])
    if not present.has_table(SECTORS):
        op.create_table(
            SECTORS,
            Column("id", Integer, primary_key=True),
            Column("edition", String(length=10), nullable=False),
            Column("year", Integer, nullable=False),
            Column("table_kind", String(length=40), nullable=False),
            Column("axis", String(length=10), nullable=False),
            Column("code", String(length=20), nullable=False),
            Column("name", String(length=80), nullable=False),
            Column("position", Integer, nullable=False),
            Column("is_total", Boolean, nullable=False),
            Column("source", String(length=40), nullable=False),
            Column("data_as_of", Date, nullable=False),
            Column(
                "raw_payload_id",
                Integer,
                ForeignKey("raw_payloads.id"),
                nullable=False,
            ),
            UniqueConstraint(
                "edition",
                "year",
                "table_kind",
                "axis",
                "code",
                name="uq_io_sectors",
            ),
        )


def downgrade() -> None:
    present = inspect(op.get_bind())
    for table in (SECTORS, FLOWS):
        if present.has_table(table):
            op.drop_table(table)
