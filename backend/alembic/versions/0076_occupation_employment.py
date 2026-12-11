"""Add the occupational wage survey table of the research database.

Revision ID: 0076_occupation_employment
Revises: 0075_xbrl_notes

``occupation_employment`` keeps one occupation of one industry group of 勞動部's
職類別薪資調查 (July of each year from 民國 99): employees and average pay as the
tables print them, a cell with no number NULL with its status, the industry and
occupation as named that year, and the first day a study may use it (Issue
#1487, #1483 decision 7605420726).  Each row names its source and raw payload.
Only the research database is written (``worker.occupation_survey``); the
production database gets the empty table, so both keep one schema.  Additive:
no existing row is read or changed.  The downgrade drops the table and its
rows; ``occupation-survey backfill --reapply`` rebuilds them from the stored raw
with no request.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import (
    JSON,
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

revision = "0076_occupation_employment"
down_revision = "0075_xbrl_notes"
branch_labels = None
depends_on = None

TABLE = "occupation_employment"


def upgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        Column("id", Integer, primary_key=True),
        Column("survey_year", Integer, nullable=False),
        Column("data_month", String(length=7), nullable=False),
        Column("table_no", Integer, nullable=False),
        Column("industry_rev", Integer, nullable=False),
        Column("industry_level", String(length=10), nullable=False),
        Column("industry_code", String(length=20), nullable=False),
        Column("industry_name", String(length=80), nullable=False),
        Column("occupation_rev", Integer, nullable=False),
        Column("occupation_level", String(length=10), nullable=False),
        Column("occupation_major", String(length=80), nullable=False),
        Column("occupation_code", String(length=20), nullable=True),
        Column("occupation_name", String(length=120), nullable=False),
        Column("position", Integer, nullable=False),
        Column("employees", Integer, nullable=True),
        Column("total_wage", Float, nullable=True),
        Column("regular_wage", Float, nullable=True),
        Column("irregular_wage", Float, nullable=True),
        Column("annual_wage", Float, nullable=True),
        Column("annual_wage_period", String(length=20), nullable=True),
        Column("value_status", String(length=16), nullable=False),
        Column("cell_status", JSON, nullable=False),
        Column("full_time_only", Boolean, nullable=False),
        Column("basis_note", String(length=80), nullable=True),
        Column("available_date", Date, nullable=True),
        Column("available_rule", String(length=40), nullable=False),
        Column("source", String(length=40), nullable=False),
        Column(
            "raw_payload_id", Integer, ForeignKey("raw_payloads.id"), nullable=False
        ),
        Column("collected_at", DateTime, nullable=False),
        UniqueConstraint(
            "survey_year",
            "industry_code",
            "occupation_major",
            "occupation_name",
            name="uq_occupation_employment",
        ),
    )
    op.create_index(f"ix_{TABLE}_available_date", TABLE, ["available_date"])


def downgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
