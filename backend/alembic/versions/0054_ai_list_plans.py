"""Let tracking plans copy an AI list pick, and add the AI list open checks.

Revision ID: 0054_ai_list_plans
Revises: 0052_index_constituent_changes

Issue #1148 (#1142 3/4 Q3-7 A):

* ``tracking_plans.signal_id`` becomes nullable and ``ai_list_pick_id``
  (``ai_list_picks.id``) is added: a plan made from the AI list
  (``source_kind=ai_list``) copies the pick's checked levels and has no signal.
  ``uq_tracking_plan_open_ai_pick`` keeps at most one plan per pick that is not
  cancelled, as ``uq_tracking_plan_open_signal`` does per signal.  SQLite drops
  NOT NULL only by rebuilding the table: ``batch_alter_table`` copies every row
  unchanged into the new definition (the new column is NULL on them).  The
  partial unique index is dropped before the copy and made again after it, so
  its ``WHERE cancelled_at IS NULL`` never depends on reflection.
* ``ai_list_open_checks`` keeps the evening's 今日不適用 check of each pick
  (``worker.ai_list_open_check``); append only.

The downgrade refuses while a plan has no signal (an AI list plan: the user's
data, which the old definition cannot hold); else it drops the column, makes
``signal_id`` NOT NULL again and drops the checks table and its rows, which
``worker.cli ai-list-open-check`` writes again from the stored bars.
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
    text,
)

revision = "0054_ai_list_plans"
down_revision = "0052_index_constituent_changes"
branch_labels = None
depends_on = None

PLANS = "tracking_plans"
OPEN_SIGNAL = "uq_tracking_plan_open_signal"
OPEN_PICK = "uq_tracking_plan_open_ai_pick"
PICK_INDEX = "ix_tracking_plans_ai_list_pick_id"
# Batch mode adds a foreign key only by name; the models' are unnamed, and the
# readiness check compares a foreign key by its columns and table.
PICK_FK = "fk_tracking_plans_ai_list_pick_id"
CHECKS = "ai_list_open_checks"
# Keep the foreign keys as written without reflecting their tables: an old database
# may lack one (strategy_versions in test_news_json_defaults' 0004-era fixtures).
KEEP_FKS = {"resolve_fks": False}
CHECK_INDEXES = ("reading_id", "check_date")


def _columns(bind) -> dict[str, dict]:
    return {column["name"]: column for column in inspect(bind).get_columns(PLANS)}


def _indexes(bind) -> set[str]:
    return {index["name"] for index in inspect(bind).get_indexes(PLANS)}


def _open_index(name: str, column: str) -> None:
    op.create_index(
        name,
        PLANS,
        [column],
        unique=True,
        sqlite_where=text("cancelled_at IS NULL"),
    )


def _upgrade_plans(bind) -> None:
    columns = _columns(bind)
    if "ai_list_pick_id" in columns and columns["signal_id"]["nullable"]:
        # A database create_all made from the current models has them already.
        if OPEN_PICK not in _indexes(bind):
            _open_index(OPEN_PICK, "ai_list_pick_id")
        return
    if OPEN_SIGNAL in _indexes(bind):
        op.drop_index(OPEN_SIGNAL, table_name=PLANS)
    with op.batch_alter_table(
        PLANS, recreate="always", reflect_kwargs=KEEP_FKS
    ) as batch:
        batch.alter_column("signal_id", existing_type=Integer(), nullable=True)
        if "ai_list_pick_id" not in columns:
            batch.add_column(Column("ai_list_pick_id", Integer, nullable=True))
            batch.create_foreign_key(
                PICK_FK, "ai_list_picks", ["ai_list_pick_id"], ["id"]
            )
    if PICK_INDEX not in _indexes(bind):
        op.create_index(PICK_INDEX, PLANS, ["ai_list_pick_id"])
    _open_index(OPEN_SIGNAL, "signal_id")
    _open_index(OPEN_PICK, "ai_list_pick_id")


def _upgrade_checks(bind) -> None:
    if CHECKS in set(inspect(bind).get_table_names()):
        return
    op.create_table(
        CHECKS,
        Column("id", Integer, primary_key=True),
        Column(
            "reading_id", Integer, ForeignKey("ai_list_readings.id"), nullable=False
        ),
        Column("pick_id", Integer, ForeignKey("ai_list_picks.id"), nullable=False),
        Column("check_date", Date, nullable=False),
        Column("list_date", Date, nullable=False),
        Column("symbol", String(length=20), nullable=False),
        Column("check_version", String(length=40), nullable=False),
        Column("status", String(length=20), nullable=False),
        Column("applicable", Boolean, nullable=True),
        Column("reason", String(length=40), nullable=True),
        Column("conditions_json", JSON, nullable=False),
        Column("open", Float, nullable=True),
        Column("bar_source", String(length=120), nullable=True),
        Column("corporate_action", Boolean, nullable=False),
        Column("computed_at", DateTime, nullable=False),
        UniqueConstraint(
            "pick_id", "check_date", "check_version", name="uq_ai_list_open_check"
        ),
    )
    for column in CHECK_INDEXES:
        op.create_index(f"ix_{CHECKS}_{column}", CHECKS, [column])


def upgrade() -> None:
    bind = op.get_bind()
    _upgrade_plans(bind)
    _upgrade_checks(bind)


def downgrade() -> None:
    bind = op.get_bind()
    without_signal = bind.execute(
        text(f"SELECT count(*) FROM {PLANS} WHERE signal_id IS NULL")
    ).scalar()
    if without_signal:
        raise RuntimeError(
            f"cannot downgrade 0054: {without_signal} tracking plans have no signal"
            " (AI list plans); the old definition cannot hold them"
        )
    if CHECKS in set(inspect(bind).get_table_names()):
        for column in CHECK_INDEXES:
            op.drop_index(f"ix_{CHECKS}_{column}", table_name=CHECKS)
        op.drop_table(CHECKS)
    indexes = _indexes(bind)
    for name in (OPEN_PICK, PICK_INDEX, OPEN_SIGNAL):
        if name in indexes:
            op.drop_index(name, table_name=PLANS)
    with op.batch_alter_table(
        PLANS, recreate="always", reflect_kwargs=KEEP_FKS
    ) as batch:
        batch.alter_column("signal_id", existing_type=Integer(), nullable=False)
        if "ai_list_pick_id" in _columns(bind):
            batch.drop_column("ai_list_pick_id")
    _open_index(OPEN_SIGNAL, "signal_id")
