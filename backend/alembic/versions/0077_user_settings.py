"""Add the user's settings table.

Revision ID: 0077_user_settings
Revises: 0076_occupation_employment

``user_settings`` keeps one setting of the user a row: ``key`` (the API's
whitelist), its value as JSON and when it was written (Issue #1508).  Only
``per_trade_risk`` (每筆風險額度, the today page's lots of the AI lists) so far.
Additive: no existing row is read or changed; the table starts empty.  The
downgrade drops the table and the user's settings in it.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import JSON, Column, DateTime, String, inspect

revision = "0077_user_settings"
down_revision = "0076_occupation_employment"
branch_labels = None
depends_on = None

TABLE = "user_settings"


def upgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        return
    op.create_table(
        TABLE,
        Column("key", String(length=64), primary_key=True),
        Column("value_json", JSON, nullable=False),
        Column("updated_at", DateTime, nullable=False),
    )


def downgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
