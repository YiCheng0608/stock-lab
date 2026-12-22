"""Add the trademark registrations table of the research database.

Revision ID: 0083_trademark_registrations
Revises: 0082_workbench_flows

``trademark_registrations`` keeps one company owner of one registered trademark of
智慧局's 商標註冊案公報 (from 2011-09, 卷 38 期 17), only the registrations with an
owner at a Taiwan address: the issue, 公告日, registration and application
numbers, filing date, mark type, Nice classes, the owner's region and names (an
owner that is no company has no row, only a count), the listed company
the name map gives (or the parent of a subsidiary, no foreign key), and the
first day a study may use it (Issue #1748, #1549 decision 7645027679).  Each
row names its source and raw payload.  Only the research database is written
(``worker.trademark_gazette``); the production database gets the empty table,
so both keep one schema.  Additive: no existing row is read or changed.  The
downgrade drops the table and its rows; ``trademark-gazette apply`` rebuilds
them from the stored raw with no request.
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

revision = "0083_trademark_registrations"
down_revision = "0082_workbench_flows"
branch_labels = None
depends_on = None

TABLE = "trademark_registrations"


def upgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        Column("id", Integer, primary_key=True),
        Column("volume", Integer, nullable=False),
        Column("issue", Integer, nullable=False),
        Column("announce_date", Date, nullable=False),
        Column("register_number", String(length=20), nullable=False),
        Column("application_number", String(length=20), nullable=True),
        Column("filing_date", Date, nullable=True),
        Column("mark_type", String(length=4), nullable=True),
        Column("service_mark", Boolean, nullable=True),
        Column("class_count", Integer, nullable=True),
        Column("classes", String(length=200), nullable=True),
        Column("owner_count", Integer, nullable=False),
        Column("owner_seq", Integer, nullable=False),
        Column("owner_name_zh", String(length=400), nullable=True),
        Column("owner_name_en", String(length=400), nullable=True),
        Column("owner_region", String(length=20), nullable=True),
        Column("instrument_id", Integer, ForeignKey("instruments.id"), nullable=True),
        Column("parent_instrument_id", Integer, nullable=True),
        Column("match_method", String(length=10), nullable=True),
        Column("match_basis", String(length=40), nullable=True),
        Column("available_date", Date, nullable=True),
        Column("available_rule", String(length=40), nullable=False),
        Column("source", String(length=40), nullable=False),
        Column(
            "raw_payload_id", Integer, ForeignKey("raw_payloads.id"), nullable=False
        ),
        Column("data_as_of", Date, nullable=False),
        Column("collected_at", DateTime, nullable=False),
        UniqueConstraint(
            "volume",
            "issue",
            "register_number",
            "owner_seq",
            name="uq_trademark_registrations",
        ),
    )
    for column in (
        "announce_date",
        "instrument_id",
        "parent_instrument_id",
        "available_date",
    ):
        op.create_index(f"ix_{TABLE}_{column}", TABLE, [column])


def downgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
