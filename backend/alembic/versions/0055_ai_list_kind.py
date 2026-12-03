"""Add ``list_kind`` to the AI list tables.

Revision ID: 0055_ai_list_kind
Revises: 0054_ai_list_plans

Issue #1230 (#1223 決定 7386772231 Q9 A): the day's AI lists become two, the
hold list (``ai_hold_v1``) and the short one (#1231), in the same two tables.
``ai_list_readings.list_kind`` and ``ai_list_picks.list_kind`` are ``short`` or
``hold``, NOT NULL; every stored row is an ``ai_list_v1`` one and becomes
``hold`` (the column's default fills them; a pick then has its reading's kind).
SQLite adds a NOT NULL column only with a default, so the column keeps
``DEFAULT 'hold'`` here; the writer always sets it (the models have no default).

The downgrade refuses while a ``short`` row is kept (the old tables cannot tell
it from a hold one); else it drops the two columns (SQLite 3.35's
``DROP COLUMN``: no index or constraint uses them), every other value as it was.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import Column, String, inspect, text

revision = "0055_ai_list_kind"
down_revision = "0054_ai_list_plans"
branch_labels = None
depends_on = None

TABLES = ("ai_list_readings", "ai_list_picks")
COLUMN = "list_kind"
HOLD = "hold"


def _has_column(bind, table: str) -> bool:
    return COLUMN in {column["name"] for column in inspect(bind).get_columns(table)}


def upgrade() -> None:
    bind = op.get_bind()
    for table in TABLES:
        # A database create_all made from the current models has it already.
        if not _has_column(bind, table):
            op.add_column(
                table,
                Column(COLUMN, String(length=10), nullable=False, server_default=HOLD),
            )


def downgrade() -> None:
    bind = op.get_bind()
    for table in TABLES:
        if not _has_column(bind, table):
            continue
        other = bind.execute(
            text(f'SELECT count(*) FROM "{table}" WHERE {COLUMN} <> :hold'),
            {"hold": HOLD},
        ).scalar()
        if other:
            raise RuntimeError(
                f"cannot downgrade 0055: {other} {table} rows are not hold lists;"
                " the old tables cannot tell them apart"
            )
    for table in TABLES:
        if _has_column(bind, table):
            op.execute(text(f'ALTER TABLE "{table}" DROP COLUMN "{COLUMN}"'))
