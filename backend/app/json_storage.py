"""SQLite JSON storage shared by the ORM and standalone stdlib readers."""

from __future__ import annotations

import sqlite3
import zlib
from pathlib import Path

# Keys are the only identifiers allowed in the conversion tool.
COLUMNS = {
    "ingestion_runs": ("metadata_json", 1),
    "group_daily_scores": ("details_json", 1),
    "group_daily_score_archive": ("details_json", 1),
    "technical_features": ("features_json", 2),
    "signals": ("rule_evidence_json", 2),
    "signal_evaluations": ("adjusted_ohlc_json", 2),
    "strategy_levels": ("conditions_json", 2),
    "fundamental_snapshots": ("data_json", 2),
    "monthly_revenues": ("data_json", 2),
    "quarterly_statements": ("data_json", 2),
    "events": ("details_json", 2),
}
MAGIC = b"SLJ\x01"
LIMIT = 64 * 1024 * 1024


def unpack(value):
    if not isinstance(value, bytes):
        return value
    if not value.startswith(MAGIC):
        raise ValueError("unknown JSON storage format")
    stream = zlib.decompressobj()
    raw = stream.decompress(value[len(MAGIC) + 8 :], LIMIT + 1)
    if len(raw) > LIMIT or not stream.eof or stream.unused_data:
        raise ValueError("invalid compressed JSON")
    text = raw.decode("utf-8")
    if value[4:12] != f"{len(text):08d}".encode():
        raise ValueError("wrong stored character count")
    return text


def pack(value):
    if not isinstance(value, str) or len(value) < 96:
        return value
    raw = value.encode("utf-8")
    if len(raw) > LIMIT:
        return value
    candidate = MAGIC + f"{len(value):08d}".encode() + zlib.compress(raw, 3)
    if len(candidate) >= len(raw):
        return value
    if unpack(candidate) != value:
        raise ValueError("JSON compression verification failed")
    return candidate


def json_length_sql(column: str) -> str:
    """Keep fingerprints independent of storage without inflating blobs.

    Only pass a static column identifier. The eight ASCII digits after MAGIC
    count characters (SQLite length(TEXT)), not UTF-8 bytes.
    """
    return (
        f"CASE WHEN typeof({column})='blob' THEN CAST(substr({column},5,8) AS INTEGER) "
        f"ELSE length({column}) END"
    )


def json_reader(con: sqlite3.Connection) -> sqlite3.Connection:
    """Register on a fresh connection, before opening any cursors."""
    con.create_function("sl_json", 1, unpack, deterministic=True)
    return con


def stage_path(db: Path) -> Path:
    return db.with_name(db.name + ".json-stage")


def read_stage(db: Path) -> int:
    try:
        value = stage_path(db).read_text(encoding="ascii").strip()
    except FileNotFoundError:
        return 0
    if value not in ("0", "1", "2"):
        raise ValueError("invalid JSON storage stage")
    return int(value)
