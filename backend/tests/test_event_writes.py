"""No program writes ``events`` where the news projection cannot see it (#1869).

The news GETs do not read the event rows.  A correction through the ORM or a
session's ``update(Event)`` marks the projection stale (``app.models``); raw
SQL and the ``bulk_*`` methods do not, so the news would keep the old text until
the next collect.  A Core ``insert``/``delete`` is seen by the count alone, not
when the two cancel out.  A new one of any of these fails here: write through the ORM, or project in the same transaction and add the
file to ``ALLOWED`` with the reason.

Not seen: SQL whose table name is a variable (``tools/ops/convert_json.py``,
which repacks ``details_json`` and changes no content).
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCANNED = ("backend/app", "backend/worker", "backend/alembic", "tools/ops")
# File: how many such writes it has, and why the projection need not see them.
ALLOWED = {
    "backend/alembic/versions/0026_projection_snapshots.py": (
        1,
        "fills the new updated_at before any projection state exists",
    ),
    "backend/app/migrations.py": (1, "0026 again, for a runtime without Alembic"),
}
RAW_WRITE = re.compile(
    r"\b(?:update(?:\s+or\s+\w+)?|(?:insert(?:\s+or\s+\w+)?|replace)\s+into|delete\s+from)"
    r"\s+(?:main\.)?[\"'`\[]?events\b",
    re.IGNORECASE,
)
BULK = {"bulk_update_mappings", "bulk_insert_mappings", "bulk_save_objects"}


def _string(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(
            str(part.value) if isinstance(part, ast.Constant) else "{}"
            for part in node.values
        )
    return None


def event_writes(source: str) -> list[int]:
    """The lines of ``source`` that write events unseen by the projection."""

    tree = ast.parse(source)
    imports = [n for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    # Another module's own ``Event`` class (worker.fund_flows) is not the model.
    models = {
        alias.asname or alias.name
        for node in imports
        if (node.module or "").split(".")[-1] == "models"
        for alias in node.names
        if alias.name == "Event"
    }
    inserts = {"insert", "delete"} | {
        alias.asname
        for node in imports
        if (node.module or "").startswith("sqlalchemy")
        for alias in node.names
        if alias.name in ("insert", "delete") and alias.asname
    }
    prose = {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
    }

    def names_the_model(node: ast.AST) -> bool:
        return any(
            (isinstance(n, ast.Name) and n.id in models)
            or (
                isinstance(n, ast.Attribute)
                and n.attr == "Event"
                and isinstance(n.value, ast.Name)
                and n.value.id == "models"
            )
            for n in ast.walk(node)
        )

    lines = set()
    for node in ast.walk(tree):
        sql = _string(node)
        if sql is not None and id(node) not in prose and RAW_WRITE.search(sql):
            lines.add(node.lineno)
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
        if name in BULK and (models or names_the_model(node)):
            lines.add(node.lineno)
        # insert(Event), sa.delete(Event), Event.__table__.insert(), db.query(Event).delete()
        elif name in inserts and (
            any(names_the_model(arg) for arg in node.args[:1])
            or (isinstance(func, ast.Attribute) and names_the_model(func.value))
        ):
            lines.add(node.lineno)
    return sorted(lines)


def test_no_program_writes_events_unseen_by_the_news_projection():
    found = {}
    for path in sorted(p for top in SCANNED for p in (ROOT / top).rglob("*")):
        if path.suffix == ".py":
            lines = event_writes(path.read_text(encoding="utf-8"))
        elif path.suffix in (".sh", ".sql"):
            text = path.read_text(encoding="utf-8")
            lines = [
                text.count("\n", 0, m.start()) + 1 for m in RAW_WRITE.finditer(text)
            ]
        else:
            continue
        if lines:
            found[path.relative_to(ROOT).as_posix()] = lines
    unseen = {
        path: lines
        for path, lines in found.items()
        if len(lines) != ALLOWED.get(path, (0,))[0]
    }
    assert not unseen, f"writes events unseen by the news projection: {unseen}"
    assert set(ALLOWED) == set(found), "an ALLOWED file no longer writes events"


MODEL = "from app.models import Event\n"


@pytest.mark.parametrize(
    "source",
    [
        "db.execute(text('UPDATE events SET title = 1'))",
        "db.execute(text('UPDATE '\n 'events SET title = 1'))",
        "c.execute(f'update \"events\" set title = {x}')",
        "c.execute('INSERT OR IGNORE INTO events VALUES (1)')",
        "c.execute('REPLACE INTO events VALUES (1)')",
        "c.execute('delete from events where id = 1')",
        MODEL + "db.execute(insert(Event).values(title='x'))",
        MODEL
        + "from sqlalchemy.dialects.sqlite import insert as up\ndb.execute(up(Event))",
        MODEL + "db.execute(sa.delete(Event).where(Event.id == 1))",
        MODEL + "db.execute(Event.__table__.insert(), rows)",
        MODEL + "db.query(Event).delete()",
        MODEL + "db.bulk_update_mappings(Event, rows)",
        MODEL + "db.bulk_save_objects(rows)",
        "from app import models\ndb.execute(insert(models.Event))",
    ],
)
def test_an_unseen_write_is_found(source):
    assert event_writes(source)


@pytest.mark.parametrize(
    "source",
    [
        MODEL + "db.execute(update(Event).values(title='x'))",
        MODEL + "db.add(Event(title='x'))",
        MODEL + "db.execute(delete(Other).where(Other.id == 1))",
        "c.execute('SELECT * FROM events')",
        "c.execute('UPDATE events_log SET x = 1')",
        "def f():\n    '''Never DELETE FROM events.'''",
        "from .fund import Event\nrows.insert(0, Event(1))",
    ],
)
def test_a_seen_write_or_another_table_is_not(source):
    assert event_writes(source) == []
