"""Add the evening's group and theme rankings that nothing changes afterwards.

Revision ID: 0088_group_rank_snapshots
Revises: 0087_us_adr_daily

``group_rank_snapshots`` keeps one row for each trading day and board (Issue #1848):
every group's rank, score, 20-session excess and member counts, and until when it may
still be replaced (``freeze_at``, the next session's open).  The three triggers refuse a
DELETE, an UPDATE from ``freeze_at`` on, and an INSERT over an existing row or, as the
daily's, from ``freeze_at`` on.  Additive: no existing row is read or changed; the table
starts empty (``worker.cli rank-snapshot --backfill`` fills the days it can prove).  The
downgrade drops the table, its triggers and the rankings in it, which nothing rebuilds.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import (
    JSON,
    Column,
    Date,
    DateTime,
    Integer,
    String,
    UniqueConstraint,
    inspect,
)

revision = "0088_group_rank_snapshots"
down_revision = "0087_us_adr_daily"
branch_labels = None
depends_on = None

TABLE = "group_rank_snapshots"
# As app.models.RANK_SNAPSHOT_GUARDS, written out: a migration does not import the
# models of a later day.
GUARDS = (
    "CREATE TRIGGER IF NOT EXISTS group_rank_snapshots_no_delete"
    " BEFORE DELETE ON group_rank_snapshots"
    " BEGIN SELECT RAISE(ABORT, 'group_rank_snapshots rows are never deleted'); END",
    "CREATE TRIGGER IF NOT EXISTS group_rank_snapshots_frozen"
    " BEFORE UPDATE ON group_rank_snapshots"
    " WHEN datetime('now') >= substr(OLD.freeze_at, 1, 19)"
    " OR NEW.freeze_at > OLD.freeze_at"
    " OR NEW.id <> OLD.id"
    " OR NEW.trading_date <> OLD.trading_date"
    " OR NEW.board <> OLD.board"
    " BEGIN SELECT RAISE(ABORT, 'group_rank_snapshots row is frozen'); END",
    "CREATE TRIGGER IF NOT EXISTS group_rank_snapshots_no_replace"
    " BEFORE INSERT ON group_rank_snapshots"
    " WHEN EXISTS (SELECT 1 FROM group_rank_snapshots WHERE id = NEW.id"
    " OR (trading_date = NEW.trading_date AND board = NEW.board))"
    " OR (NEW.basis = 'daily'"
    " AND datetime('now') >= substr(NEW.freeze_at, 1, 19))"
    " BEGIN SELECT RAISE(ABORT,"
    " 'group_rank_snapshots row exists or its cutoff has passed'); END",
)


def upgrade() -> None:
    if not inspect(op.get_bind()).has_table(TABLE):
        op.create_table(
            TABLE,
            Column("id", Integer, primary_key=True),
            Column("trading_date", Date, nullable=False),
            Column("board", String(length=20), nullable=False),
            Column("source_version", String(length=80), nullable=False),
            Column("groups_json", JSON, nullable=False),
            Column("basis", String(length=20), nullable=False),
            Column("source_computed_at", DateTime, nullable=True),
            Column("freeze_at", DateTime, nullable=False),
            Column("captured_at", DateTime, nullable=False),
            Column("code_head", String(length=64), nullable=True),
            UniqueConstraint(
                "trading_date", "board", name="uq_group_rank_snapshot_day_board"
            ),
        )
    for guard in GUARDS:
        op.execute(guard)


def downgrade() -> None:
    if inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
