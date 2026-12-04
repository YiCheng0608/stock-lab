"""Add operating expense lines, depreciation and amortisation to quarterly_statements.

Revision ID: 0056_quarterly_statement_expenses
Revises: 0055_ai_list_kind

Issue #1257: seven more items of the MOPS quarterly XBRL archive
(``source=mops_tifrs_zip``, #1253 7403938852, decision 7403987858): the year-to-date
research and development, selling and administrative expenses, the IFRS 9 impairment
in operating expenses, the operating expenses, and the cash flow statement's
depreciation and amortisation.  Thousand NTD as the other amounts, nullable ``ADD
COLUMN``s: the table is not rebuilt and every existing row reads null until
``fundamentals statements-apply`` rereads the stored archives (research database
only; the production database's table stays empty).  The downgrade drops the columns
and their values, which that rerun rebuilds.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import Column, Float, inspect

revision = "0056_quarterly_statement_expenses"
down_revision = "0055_ai_list_kind"
branch_labels = None
depends_on = None

# The same names as the fallback step (app.migrations._ADDITIVE_COLUMNS).
AMOUNTS = (
    "rd_expense_ytd",
    "selling_expense_ytd",
    "admin_expense_ytd",
    "ecl_operating_ytd",
    "operating_expense_ytd",
    "depreciation_ytd",
    "amortisation_ytd",
)


def upgrade() -> None:
    inspector = inspect(op.get_bind())
    # As 0050 does: 0001 creates every model table, so only a partial schema (the
    # old-revision fixtures) lacks it.
    if not inspector.has_table("quarterly_statements"):
        return
    columns = {
        column["name"] for column in inspector.get_columns("quarterly_statements")
    }
    for name in AMOUNTS:
        if name not in columns:
            op.add_column("quarterly_statements", Column(name, Float, nullable=True))


def downgrade() -> None:
    inspector = inspect(op.get_bind())
    if not inspector.has_table("quarterly_statements"):
        return
    columns = {
        column["name"] for column in inspector.get_columns("quarterly_statements")
    }
    # SQLite 3.35+ DROP COLUMN: no new table, but each drop rewrites every row.
    for name in reversed(AMOUNTS):
        if name in columns:
            op.get_bind().exec_driver_sql(
                f'ALTER TABLE "quarterly_statements" DROP COLUMN "{name}"'
            )
