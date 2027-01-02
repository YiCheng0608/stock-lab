"""Store the news page's lists, and mark them old when news is written.

Revision ID: 0090_news_list
Revises: 0089_news_feed_themes_index

``/api/news`` deduplicated, ordered and counted all the news of a tab for each page
(Issue #1978).  ``news_list_entries``, ``news_list_totals`` and ``news_item_symbols``
hold the result (``app.news_list``).  ``news_list_state`` has one row that says whether
they are current; five triggers raise its version with every write that can change a list.

Additive: no existing row is read or changed.  The tables start empty and marked old, and
the page is made as before until ``worker.cli news-project`` or the next news job fills
them.  The downgrade drops the triggers and the tables; everything in them is derived.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import Column, Integer, String, inspect

revision = "0090_news_list"
down_revision = "0089_news_feed_themes_index"
branch_labels = None
depends_on = None

# As app.models, written out: a migration does not import the models of a later day.
READ = (
    "id",
    "canonical_key",
    "dedupe_cluster_id",
    "content_hash",
    "category",
    "source_kind",
    "status",
    "time_consistency",
    "symbols_json",
    "display_time",
    "time_basis",
    "time_precision",
    "published_at",
    "event_at",
    "event_date",
    "event_id",
    "collected_at",
)
FIRST_STATE = (
    "INSERT OR IGNORE INTO news_list_state (id, version, built_version, rules, builds)"
    " VALUES (1, 1, 0, 0, 0)"
)
RAISE = " BEGIN UPDATE news_list_state SET version = version + 1 WHERE id = 1; END"
MARKS = {
    "news_list_mark_insert": "INSERT ON news_items",
    "news_list_mark_delete": "DELETE ON news_items",
    "news_list_mark_update": (
        f"UPDATE OF {', '.join(READ)} ON news_items WHEN "
        + " OR ".join(f"OLD.{column} IS NOT NEW.{column}" for column in READ)
    ),
    "news_list_mark_event_date": (
        "UPDATE OF event_date ON events WHEN OLD.event_date IS NOT NEW.event_date"
    ),
    "news_list_mark_event_delete": "DELETE ON events",
}


def _tables() -> dict[str, tuple[Column, ...]]:
    return {
        "news_list_entries": (
            Column("scope", String(80), primary_key=True, nullable=False),
            Column("sort_time", String(26), primary_key=True, nullable=False),
            Column("sort_basis", Integer, primary_key=True, nullable=False),
            Column("sort_precision", Integer, primary_key=True, nullable=False),
            Column("canonical_key", String(300), primary_key=True, nullable=False),
            Column("news_id", Integer, primary_key=True, nullable=False),
        ),
        "news_list_totals": (
            Column("scope", String(80), primary_key=True, nullable=False),
            Column("total", Integer, nullable=False),
        ),
        "news_item_symbols": (
            Column("code", String(40), primary_key=True, nullable=False),
            Column("news_id", Integer, primary_key=True, nullable=False),
            Column("listed", Integer, nullable=False),
            Column("category", String(30), nullable=False),
            Column("source_kind", String(40), nullable=False),
            Column("canonical_key", String(300), nullable=False),
            Column("dedupe_cluster_id", String(160), nullable=True),
            Column("content_hash", String(64), nullable=True),
            Column("display_time", String(26), nullable=True),
            Column("sort_time", String(26), nullable=False),
            Column("sort_basis", Integer, nullable=False),
            Column("sort_precision", Integer, nullable=False),
        ),
        "news_list_state": (
            Column("id", Integer, primary_key=True, nullable=False),
            Column("version", Integer, nullable=False),
            Column("built_version", Integer, nullable=False),
            Column("rules", Integer, nullable=False),
            Column("builds", Integer, nullable=False),
        ),
    }


def upgrade() -> None:
    found = inspect(op.get_bind())
    present = set(found.get_table_names())
    for name, columns in _tables().items():
        if name not in present:
            # The rows are their key: no second copy of it in an index.
            keyed = {} if name == "news_list_state" else {"sqlite_with_rowid": False}
            op.create_table(name, *columns, **keyed)
    op.execute(FIRST_STATE)
    # A partial legacy schema in the migration tests may lack a table or a column;
    # every real database has them.
    if not {"news_items", "events"} <= present:
        return
    if {column["name"] for column in found.get_columns("news_items")} >= set(READ):
        for name, when in MARKS.items():
            op.execute(f"CREATE TRIGGER IF NOT EXISTS {name} AFTER {when}{RAISE}")


def downgrade() -> None:
    present = set(inspect(op.get_bind()).get_table_names())
    # Before the table they write to.
    for name in MARKS:
        op.execute(f"DROP TRIGGER IF EXISTS {name}")
    for name in reversed(_tables()):
        if name in present:
            op.drop_table(name)
