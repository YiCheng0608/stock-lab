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

    def __init__(self, stage):
        self.stage = stage
        super().__init__()

    def bind_expression(self, bindvalue):
        return func.sl_pack(bindvalue, self.stage)

    def result_processor(self, dialect, coltype):
        loads = self.impl_instance.result_processor(dialect, coltype)
        return lambda value: loads(unpack(value))
