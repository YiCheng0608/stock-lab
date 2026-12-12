"""Add the patent grants table of the research database.

Revision ID: 0078_patent_grants
Revises: 0077_user_settings

``patent_grants`` keeps one applicant of one granted patent of 智慧局's 專利公告
公報 (from 2013-01, 卷 40 期 1), only the grants with a Taiwan applicant: the
issue, 公告日, kind, certificate and application numbers, application date,
main IPC, how many citations, the applicant's names and country, the listed
company the name map gives (or the parent of a subsidiary, no foreign key),
and the first day a study may use it (Issue #1522, #1450 decision 7580581816).
Each row names its source and raw payload.  Only the research database is
written (``worker.patent_gazette``); the production database gets the empty
table, so both keep one schema.  Additive: no existing row is read or changed.
The downgrade drops the table and its rows; ``patent-gazette apply`` rebuilds
them from the stored raw with no request.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import (
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    UniqueConstraint,
    inspect,
)

revision = "0078_patent_grants"
down_revision = "0077_user_settings"
branch_labels = None
depends_on = None

TABLE = "patent_grants"


def upgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        Column("id", Integer, primary_key=True),
        Column("volume", Integer, nullable=False),
        Column("issue", Integer, nullable=False),
        Column("announce_date", Date, nullable=False),
        Column("kind", String(length=4), nullable=True),
        Column("certificate_number", String(length=20), nullable=False),
        Column("application_number", String(length=20), nullable=True),
        Column("application_date", Date, nullable=True),
        Column("ipc_main", String(length=40), nullable=True),
        Column("patent_citations", Integer, nullable=True),
        Column("other_citations", Integer, nullable=True),
        Column("applicant_count", Integer, nullable=False),
        Column("applicant_seq", Integer, nullable=False),
        Column("applicant_name_zh", String(length=400), nullable=True),
        Column("applicant_name_en", String(length=400), nullable=True),
        Column("applicant_country", String(length=10), nullable=True),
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
            "certificate_number",
            "applicant_seq",
            name="uq_patent_grants",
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
