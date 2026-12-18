"""Add the record of the sent morning messages.

Revision ID: 0080_notify_sends
Revises: 0079_commodity_prices

``notify_sends`` keeps one row for each message of each ``notify --send`` run
(Issue #1603): when it went, its trigger, its text and the hash of its card, the
AI list it showed (reading id, prompt version, input hash and where the input
is), each pick's reasons, the day's state and its gaps.  Append only: the two
triggers refuse an UPDATE or a DELETE, and a second send of the day adds rows.
Additive: no existing row is read or changed; the table starts empty.  The
downgrade drops the table, its triggers and the record in it.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import (
    JSON,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    inspect,
)

revision = "0080_notify_sends"
down_revision = "0079_commodity_prices"
branch_labels = None
depends_on = None

TABLE = "notify_sends"
# As app.models.NOTIFY_SEND_GUARDS, written out: a migration does not import
# the models of a later day.
GUARDS = (
    "CREATE TRIGGER IF NOT EXISTS notify_sends_no_update BEFORE UPDATE ON notify_sends"
    " BEGIN SELECT RAISE(ABORT, 'notify_sends is append-only'); END",
    "CREATE TRIGGER IF NOT EXISTS notify_sends_no_delete BEFORE DELETE ON notify_sends"
    " BEGIN SELECT RAISE(ABORT, 'notify_sends is append-only'); END",
)


def upgrade() -> None:
    if not inspect(op.get_bind()).has_table(TABLE):
        op.create_table(
            TABLE,
            Column("id", Integer, primary_key=True),
            Column("run_id", String(length=32), nullable=False),
            Column("session_date", Date, nullable=False),
            Column("kind", String(length=10), nullable=False),
            Column("trigger", String(length=20), nullable=False),
            Column("outcome", String(length=20), nullable=False),
            Column("mode", String(length=20), nullable=True),
            Column("detail", Text, nullable=False),
            Column("sent_at", DateTime, nullable=False),
            Column("message_text", Text, nullable=False),
            Column("text_sha256", String(length=64), nullable=False),
            Column("caption", Text, nullable=False),
            Column("card_sha256", String(length=64), nullable=True),
            Column("card_pages", Integer, nullable=False),
            Column("briefing_state", String(length=20), nullable=True),
            Column("stale_date", Date, nullable=True),
            Column(
                "reading_id",
                Integer,
                ForeignKey("ai_list_readings.id"),
                nullable=True,
            ),
            Column(
                "day_reading_id",
                Integer,
                ForeignKey("ai_list_readings.id"),
                nullable=True,
            ),
            Column("prompt_version", String(length=40), nullable=True),
            Column("llm_model", String(length=80), nullable=True),
            Column("input_hash", String(length=64), nullable=True),
            Column("input_location", String(length=80), nullable=True),
            Column("picks_json", JSON, nullable=False),
            Column("gaps_json", JSON, nullable=False),
            Column("created_at", DateTime, nullable=False),
        )
        op.create_index(f"ix_{TABLE}_run_id", TABLE, ["run_id"])
        op.create_index(f"ix_{TABLE}_session_date", TABLE, ["session_date"])
    for guard in GUARDS:
        op.execute(guard)


def downgrade() -> None:
    op.execute("DROP TRIGGER IF EXISTS notify_sends_no_update")
    op.execute("DROP TRIGGER IF EXISTS notify_sends_no_delete")
    if inspect(op.get_bind()).has_table(TABLE):
        op.drop_table(TABLE)
