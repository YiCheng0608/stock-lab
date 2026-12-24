"""Index the news without an event that name a theme.

Revision ID: 0089_news_feed_themes_index
Revises: 0088_group_rank_snapshots

``/api/news?theme_id=`` also lists the media items whose stored relations name
the theme (Issue #1869).  To find them it read the row of every item without an
event, about 170 MB from disk once the pages had left the memory.  The partial
index ``ix_news_feed_themes`` holds only those that name any theme (1,322 rows,
about 70 KB on the production copy) and answers from the index alone.

SQLite uses it only for a query that carries the same two terms
(``app.news_theme_filter``).  ``event_id`` is always NULL in it and is there on
purpose: with ``theme_ids_json`` alone SQLite does not choose the index.

Additive: no row is read out or changed.  The downgrade drops the index.
"""

from __future__ import annotations

from alembic import op
from sqlalchemy import inspect

# The same statement as the models and the fallback step (app.migrations).
INDEX = (
    "CREATE INDEX IF NOT EXISTS ix_news_feed_themes"
    " ON news_items (event_id, theme_ids_json)"
    " WHERE event_id IS NULL AND theme_ids_json != '[]'"
)

revision = "0089_news_feed_themes_index"
down_revision = "0088_group_rank_snapshots"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = inspect(op.get_bind())
    # A partial legacy schema in the migration tests may lack the table or a
    # column; every real database has both.
    if not inspector.has_table("news_items"):
        return
    columns = {column["name"] for column in inspector.get_columns("news_items")}
    if {"event_id", "theme_ids_json"} <= columns:
        op.execute(INDEX)


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS ix_news_feed_themes")
