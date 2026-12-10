"""Drop the indexes another index of the same table already covers.

Revision ID: 0071_drop_redundant_indexes
Revises: 0070_governance_evaluations

Each index of ``app.migrations.REDUNDANT_INDEXES`` is the leading part of a longer index of its table, or has
the same columns as a unique one (Issue #1442, #1434 AC-4 7573691691 item 3
(a)).  SQLite reads a lookup on the leading columns from the covering index,
so no query loses its index; the research database saves about 1.8 GB and
production about 0.2 GB, and every later write maintains one index fewer.

Only ordinary, full-column indexes are dropped: no UNIQUE index or constraint
(``sqlite_autoindex_*``), partial or expression index.  Before any DDL the
upgrade checks each one that exists (``app.migrations.drop_plan``): it must be ordinary and some other index
of its table that stays must start with its columns; otherwise the upgrade
stops and nothing is dropped.  An index that is not there (a table created
after the models dropped ``index=True``) is skipped.  The downgrade creates
them again (``CREATE INDEX IF NOT EXISTS``); no row is read or changed.
"""

from __future__ import annotations

from alembic import op

from app.migrations import create_redundant_indexes, drop_redundant_indexes

revision = "0071_drop_redundant_indexes"
down_revision = "0070_governance_evaluations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    drop_redundant_indexes(op.get_bind())


def downgrade() -> None:
    create_redundant_indexes(op.get_bind())
