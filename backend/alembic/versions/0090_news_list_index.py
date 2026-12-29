"""Index every column the news list reads.

Revision ID: 0090_news_list_index
Revises: 0089_news_feed_themes_index

``/api/news`` goes through all the news of a tab, or of the whole table for one
stock, for its filters, its deduplication and its total (Issues #1956, #1961).  It
read the rows for that: over 2 seconds for the first open once their pages had left
the memory.  ``ix_news_list`` holds the columns it needs (21 MB on the production
copy) and the rows are not read.  ``category`` comes first, so that a tab reads only
its own part.  SQLite uses it only for a query that hides the status, the time
consistency and the source kind from their own indexes (``app.api.news``).

Additive: no row is read out or changed.  The downgrade drops the index.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import inspect

# The same statement as the models and the fallback step (app.migrations).
INDEX = (
    "CREATE INDEX IF NOT EXISTS ix_news_list ON news_items ("
    "category, source_kind, status, time_consistency, "
    "impact_direction, symbols_json, canonical_key, "
    "dedupe_cluster_id, content_hash, display_time, "
    "time_basis, time_precision, published_at, event_at, "
    "event_date, event_id, collected_at)"
)
COLUMNS = frozenset(INDEX.partition("(")[2].rstrip(")").split(", "))

revision = "0090_news_list_index"
down_revision = "0089_news_feed_themes_index"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = inspect(op.get_bind())
    # A partial legacy schema in the migration tests may lack the table or a
    # column; every real database has both.
    if not inspector.has_table("news_items"):
        return
    columns = {column["name"] for column in inspector.get_columns("news_items")}
    if columns >= COLUMNS:
        op.execute(INDEX)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_news_list")
