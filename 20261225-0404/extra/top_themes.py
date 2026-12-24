"""News per theme on the copy, with the condition GET /api/news?theme_id= uses (read-only)."""
import json, sqlite3, sys
from sqlalchemy import create_engine, func, select
from sqlalchemy.dialects import sqlite
from sqlalchemy.orm import Session
from app.models import NewsItem, ThemeGroup
from app.news_theme_filter import theme_news_condition

engine = create_engine(
    "sqlite://",
    creator=lambda: sqlite3.connect("file:/db/stock.db?mode=ro&immutable=1", uri=True, check_same_thread=False),
)
rows = []
with Session(engine) as db:
    for group in db.scalars(select(ThemeGroup).order_by(ThemeGroup.id)).all():
        query = select(func.count()).select_from(NewsItem).where(theme_news_condition(db, group.id))
        rows.append((db.scalar(query), group.id, group.name))
    rows.sort(key=lambda r: (-r[0], r[1]))
    for n, gid, name in rows[:10]:
        print(n, gid, name)
    for n, gid, name in rows:
        if "通信網路" in (name or ""):
            print("通信網路:", n, gid, name)
    query = select(func.count()).select_from(NewsItem).where(theme_news_condition(db, rows[0][1]))
    print("\nSQL (first theme):\n", query.compile(dialect=sqlite.dialect(), compile_kwargs={"literal_binds": False}))
