"""Add the XBRL note tables of the research database.

Revision ID: 0074_xbrl_notes
Revises: 0073_quarterly_statement_contract_liabilities

``xbrl_investees`` keeps one investee of a company's investee table,
``xbrl_mainland_investees`` the mainland China investment notes (``row_kind``
``investee``, ``limit``, ``guarantee``) and ``xbrl_text_blocks`` the sha256 and the
characters of thirteen text blocks, all read from the MOPS quarterly XBRL archive
(Issue #1466, #1458 decision 7591638840).  Each row names its source, data date
and raw payload.  Only the research database is written (``worker.xbrl_notes``);
the production database gets the empty tables, so both keep one schema.
Additive: no existing row is read or changed.  The downgrade drops the tables and
their rows; ``fundamentals xbrl-notes-apply`` rebuilds them from the stored
archives with no request.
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
    Text,
    UniqueConstraint,
    inspect,
)

revision = "0074_xbrl_notes"
down_revision = "0073_quarterly_statement_contract_liabilities"
branch_labels = None
depends_on = None

INVESTEES = "xbrl_investees"
MAINLAND = "xbrl_mainland_investees"
TEXTS = "xbrl_text_blocks"


def _common() -> list[Column]:
    return [
        Column("id", Integer, primary_key=True),
        Column("instrument_id", Integer, ForeignKey("instruments.id"), nullable=False),
        Column("period_end", Date, nullable=False),
        Column("fiscal_period", String(length=10), nullable=False),
        Column("announcement_date", Date, nullable=False),
        Column("announcement_basis", String(length=20), nullable=False),
        Column("report_kind", String(length=4), nullable=False),
        Column("industry_code", String(length=8), nullable=False),
        Column("source", String(length=40), nullable=False),
        Column(
            "raw_payload_id", Integer, ForeignKey("raw_payloads.id"), nullable=False
        ),
        Column("data_as_of", Date, nullable=False),
        Column("collected_at", DateTime, nullable=False),
    ]


def _amounts(*names: str) -> list[Column]:
    return [Column(name, Float, nullable=True) for name in names]


def _indexes(table: str) -> None:
    op.create_index(f"ix_{table}_period_end", table, ["period_end"])
    op.create_index(f"ix_{table}_raw_payload_id", table, ["raw_payload_id"])


def upgrade() -> None:
    present = inspect(op.get_bind())
    if not present.has_table(INVESTEES):
        op.create_table(
            INVESTEES,
            *_common(),
            Column("table_kind", String(length=10), nullable=False),
            Column("row_order", Integer, nullable=False),
            Column("investor_name", String(length=200), nullable=True),
            Column("investee_name", String(length=200), nullable=True),
            Column("location_code", String(length=20), nullable=True),
            Column("location_name", String(length=100), nullable=True),
            Column("location_tax_haven", Boolean, nullable=True),
            Column("main_business", Text, nullable=True),
            *_amounts(
                "original_investment_end",
                "original_investment_begin",
                "shares",
                "ownership",
                "book_value",
                "investee_net_income",
                "investment_income",
            ),
            UniqueConstraint(
                "instrument_id",
                "period_end",
                "fiscal_period",
                "table_kind",
                "row_order",
                name="uq_xbrl_investees",
            ),
        )
        _indexes(INVESTEES)
    if not present.has_table(MAINLAND):
        op.create_table(
            MAINLAND,
            *_common(),
            Column("row_kind", String(length=10), nullable=False),
            Column("row_order", Integer, nullable=False),
            Column("investor_name", String(length=200), nullable=True),
            Column("name", String(length=200), nullable=True),
            Column("main_business", Text, nullable=True),
            Column("paid_in_capital", Float, nullable=True),
            Column("investment_method", Text, nullable=True),
            *_amounts(
                "outflow_begin",
                "outflow",
                "inflow",
                "outflow_end",
                "investee_net_income",
                "ownership",
                "investment_income",
                "book_value",
                "repatriated_end",
                "limit_accumulated",
                "limit_authorized",
                "limit_upper",
                "guarantee_balance",
                "guarantee_used",
            ),
            UniqueConstraint(
                "instrument_id",
                "period_end",
                "fiscal_period",
                "row_kind",
                "row_order",
                name="uq_xbrl_mainland_investees",
            ),
        )
        _indexes(MAINLAND)
    if not present.has_table(TEXTS):
        op.create_table(
            TEXTS,
            *_common(),
            Column("element", String(length=120), nullable=False),
            Column("present", Boolean, nullable=False),
            Column("sha256", String(length=64), nullable=True),
            Column("chars", Integer, nullable=True),
            Column("pieces", Integer, nullable=False),
            UniqueConstraint(
                "instrument_id",
                "period_end",
                "fiscal_period",
                "element",
                name="uq_xbrl_text_blocks",
            ),
        )
        _indexes(TEXTS)


def downgrade() -> None:
    present = inspect(op.get_bind())
    for table in (TEXTS, MAINLAND, INVESTEES):
        if present.has_table(table):
            op.drop_table(table)
