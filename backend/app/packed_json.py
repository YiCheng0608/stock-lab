"""Retain the JSON DDL and serializer, decoding before SQLAlchemy deserializes."""

import sqlite3
from pathlib import Path

from sqlalchemy import JSON, Engine, TypeDecorator, event, func

from .json_storage import pack, read_stage, unpack


@event.listens_for(Engine, "checkout")
def _register(connection, record, _proxy):
    """Refresh per-file policy between checkouts, never during a transaction."""
    if not isinstance(connection, sqlite3.Connection):
        return
    if "sl_db" not in record.info:
        filename = connection.execute("PRAGMA database_list").fetchone()[2]
        record.info["sl_db"] = Path(filename) if filename else None
        connection.create_function("sl_json", 1, unpack, deterministic=True)
    db = record.info["sl_db"]
    stage = read_stage(db) if db else 0
    if record.info.get("sl_stage") == stage:
        return
    connection.create_function(
        "sl_pack",
        2,
        lambda value, required: pack(value) if stage >= required else value,
    )
    record.info["sl_stage"] = stage


class PackedJSON(TypeDecorator):
    impl = JSON
    cache_ok = True
    # JSON() (none_as_null=False) evaluates None; TypeDecorator does not inherit that,
    # so an explicit None would take the column default and an omitted nullable value
    # would be stored as 'null' text instead of SQL NULL (PR #1597 review).
    should_evaluate_none = True

    def __init__(self, stage, *, always_write=False):
        """``always_write``: assigning the attribute counts as a change even when the
        values compare equal (#1752).

        The ORM decides whether to write by comparing the new value with the loaded
        one. A document that is built up in place and assigned again holds the same
        lists and dicts as the loaded one, so both already have the new content, they
        compare equal and nothing is written. Off by default: with it on, assigning
        equal content is an UPDATE too, and moves an ``onupdate`` column.
        """
        self.stage = stage
        self.always_write = always_write
        super().__init__()

    def compare_values(self, x, y):
        # Not ``x is y``: the same dict changed in place and assigned again is lost too.
        return False if self.always_write else super().compare_values(x, y)

    def bind_expression(self, bindvalue):
        return func.sl_pack(bindvalue, self.stage)

    def result_processor(self, dialect, coltype):
        loads = self.impl_instance.result_processor(dialect, coltype)
        return lambda value: loads(unpack(value))
