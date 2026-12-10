"""Add property, plant and equipment, and investment property to quarterly_statements.

Revision ID: 0074_quarterly_statement_real_estate
Revises: 0073_quarterly_statement_contract_liabilities

Issue #1463: two more quarter-end totals of the MOPS quarterly XBRL archive
(``source=mops_tifrs_zip``, #1459 7586980891 section 1, decision 7587052223): property,
plant and equipment, and investment property.  Thousand NTD as the other amounts,
nullable ``ADD COLUMN``s: the table is not rebuilt and every existing row reads null
until ``fundamentals statements-apply`` rereads the stored archives (research database
only; the production database's table stays empty).  The downgrade drops the columns
and their values, which that rerun rebuilds.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import Column, Float, inspect

revision = "0074_quarterly_statement_real_estate"
down_revision = "0073_quarterly_statement_contract_liabilities"
branch_labels = None
depends_on = None

# The same names as the fallback step (app.migrations._ADDITIVE_COLUMNS).
AMOUNTS = ("ppe", "investment_property")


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
