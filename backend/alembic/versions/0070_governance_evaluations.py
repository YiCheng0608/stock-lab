"""Add the corporate governance evaluation table of the research database.

Revision ID: 0070_governance_evaluations
Revises: 0069_tpex_warrants

``governance_evaluations`` keeps one company's 公司治理評鑑 result of one edition
(屆) of the TWSE 公司治理中心: its group (the 上市／上櫃 list or an industry and
market-value group), market, code (``instrument_id`` NULL when no instrument of
the code has a bar), ``rated`` with the band or ``excluded``, how far the edition
published the group, the PDF's cover and path dates and the first session a
study may use it (Issue #1447, #1430 decision 7572806451).  Each row names its
source, data date and raw payload.  Only the research database is written
(``worker.governance_evaluations``); the production database gets the empty
table, so both keep one schema.  Additive: no existing row is read or changed.
The downgrade drops the table and its rows; ``governance-evaluations backfill
--reapply`` rebuilds them from the stored raw with no request.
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

revision = "0070_governance_evaluations"
down_revision = "0069_tpex_warrants"
branch_labels = None
depends_on = None

TABLE = "governance_evaluations"


def upgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        Column("id", Integer, primary_key=True),
        Column("edition", Integer, nullable=False),
        Column("eval_year", Integer, nullable=False),
        Column("group_name", String(length=30), nullable=False),
        Column("market", String(length=10), nullable=True),
        Column("symbol", String(length=20), nullable=False),
        Column("instrument_id", Integer, ForeignKey("instruments.id"), nullable=True),
        Column("name_in_source", String(length=120), nullable=True),
        Column("status", String(length=20), nullable=False),
        Column("pct_from", Integer, nullable=True),
        Column("pct_to", Integer, nullable=True),
        Column("published_to_pct", Integer, nullable=True),
        Column("cover_date", Date, nullable=False),
        Column("path_date", Date, nullable=False),
        Column("available_date", Date, nullable=False),
        Column("source", String(length=40), nullable=False),
        Column("data_as_of", Date, nullable=False),
        Column(
            "raw_payload_id", Integer, ForeignKey("raw_payloads.id"), nullable=False
        ),
        Column("collected_at", DateTime, nullable=False),
        UniqueConstraint(
            "edition",
            "group_name",
            "market",
            "symbol",
            name="uq_governance_evaluations",
        ),
    )
    for column in ("instrument_id", "available_date"):
        op.create_index(f"ix_{TABLE}_{column}", TABLE, [column])


def downgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
