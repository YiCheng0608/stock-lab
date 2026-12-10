"""One-time row deletes that slim the research database (Issue #1442).

Research tools read none of these rows (``tools/research/synthetic_history.py``
``EMPTY``; #1434 AC-4 7573691691 item 3), and each can be rebuilt from the
stored market data (``docs/ops/RESEARCH_DB.md`` 研究 DB 瘦身):

* ``data_quality`` ``instrument`` rows that repeat the state of the key's row
  before them (status, missing fields and source), the rows the collect no
  longer writes (``pipeline._record_instrument_quality``).  Each key keeps its
  first row and every row where the state changed, so "the newest row on or
  before a date" reads the same everywhere.
* every row of ``signal_evaluations``, ``technical_features`` and
  ``technical_indicators``; the tables stay.
* ``signals`` other than the backtest namespace ``backtest-<run_id>-``, with
  their ``signal_settlements`` and ``strategy_levels`` rows.  A signal another
  table refers to (``daily_candidates``, ``tracking_plans``) stays and is
  counted in ``signals_kept_referenced``.

Deletes run in batches, one commit and ``wal_checkpoint(TRUNCATE)`` each, so the
WAL stays small and a stopped run resumes: a repeat deletes nothing more.  With
foreign keys on, deleting a signal looks up every table that refers to it; a
referring column no index starts with (``daily_candidates.signal_id``) gets a
temporary index for the signal deletes, dropped after them, so a delete is not
a scan of that table.  The
file does not shrink; ``VACUUM INTO`` does that (RESEARCH_DB).  Only on the
research database (``quarterly_xbrl.research_refusal``), holding its
maintenance mode (``worker.cli``).  ``dry_run`` only counts.
"""

from __future__ import annotations

import time
from typing import Any, Callable

from sqlalchemy import Engine

from worker.quarterly_xbrl import research_refusal

BACKTEST_PATTERN = "backtest-%"
CLEARED_TABLES = ("signal_evaluations", "technical_features", "technical_indicators")
# Rows derived from a signal, deleted with it.
SIGNAL_CHILDREN = ("signal_evaluations", "signal_settlements", "strategy_levels")
DEFAULT_BATCH = 50_000
QUALITY_KEYS_PER_BATCH = 200
# Bound parameters per statement (``app.news``, #791).
IDS_PER_STATEMENT = 500
TEMPORARY_INDEX_PREFIX = "tmp_1442_"

# The rows of one ``instrument`` key that repeat the state of the row before.
_REPEATED_QUALITY = """
SELECT id FROM (
    SELECT id, status, missing_fields_json, source,
           lag(status) OVER key_order AS previous_status,
           lag(missing_fields_json) OVER key_order AS previous_missing,
           lag(source) OVER key_order AS previous_source,
           row_number() OVER key_order AS position
    FROM data_quality
    WHERE entity_type = 'instrument' AND entity_key IN ({keys})
    WINDOW key_order AS (PARTITION BY entity_key ORDER BY as_of_date, id)
)
WHERE position > 1
  AND status IS previous_status
  AND missing_fields_json IS previous_missing
  AND source IS previous_source
"""


def _scalar(connection, sql: str, params: tuple = ()) -> Any:
    return connection.exec_driver_sql(sql, params).scalar()


def _commit(connection) -> None:
    """Commit the batch, then fold the WAL back into the file and empty it."""

    connection.commit()
    connection.exec_driver_sql("PRAGMA wal_checkpoint(TRUNCATE)")
    connection.commit()


def _referring(connection, parent: str) -> list[tuple[str, str]]:
    """(table, column) of every foreign key that refers to ``parent``."""

    found = []
    for (table,) in connection.exec_driver_sql(
        "SELECT name FROM main.sqlite_schema WHERE type='table' ORDER BY name"
    ).all():
        for row in connection.exec_driver_sql(
            f'PRAGMA main.foreign_key_list("{table}")'
        ).all():
            if row[2] == parent:
                found.append((table, row[3]))
    return found


def _starts_an_index(connection, table: str, column: str) -> bool:
    """Whether a non-partial index of ``table`` starts with ``column``."""

    for row in connection.exec_driver_sql(f'PRAGMA main.index_list("{table}")').all():
        # A partial index, or one an interrupted run left behind, does not count.
        if row[4] or str(row[1]).startswith(TEMPORARY_INDEX_PREFIX):
            continue
        first = connection.exec_driver_sql(
            f'PRAGMA main.index_info("{row[1]}")'
        ).first()
        if first is not None and first[2] == column:
            return True
    return False


def _unindexed_referrers(connection) -> list[tuple[str, str]]:
    """The columns referring to ``signals`` that no index starts with."""

    return [
        (table, column)
        for table, column in _referring(connection, "signals")
        if not _starts_an_index(connection, table, column)
    ]


def _temporary_index(table: str, column: str) -> str:
    return f"{TEMPORARY_INDEX_PREFIX}{table}_{column}"


def _foreign_key_violations(connection) -> list[tuple]:
    """``foreign_key_check`` of the tables that refer to ``signals``."""

    return sorted(
        tuple(row)
        for table, _ in _referring(connection, "signals")
        for row in connection.exec_driver_sql(
            f'PRAGMA main.foreign_key_check("{table}")'
        ).all()
    )


def _signal_selection(connection) -> tuple[str, list[tuple[str, str]]]:
    """The WHERE of the signals to delete, and the tables that keep a signal."""

    keeping = [
        (table, column)
        for table, column in _referring(connection, "signals")
        if table not in SIGNAL_CHILDREN
    ]
    clauses = [f"coalesce(signal_key, '') NOT LIKE '{BACKTEST_PATTERN}'"]
    clauses += [
        f'id NOT IN (SELECT "{column}" FROM "{table}" WHERE "{column}" IS NOT NULL)'
        for table, column in keeping
    ]
    return " AND ".join(clauses), keeping


def _delete_in_batches(
    connection,
    table: str,
    where: str,
    batch: int,
    progress: Callable[[dict[str, Any]], None],
) -> int:
    deleted = 0
    while True:
        count = connection.exec_driver_sql(
            f'DELETE FROM "{table}" WHERE rowid IN '
            f'(SELECT rowid FROM "{table}" WHERE {where} LIMIT {int(batch)})'
        ).rowcount
        _commit(connection)
        deleted += count
        progress({"table": table, "deleted": deleted})
        if count < batch:
            return deleted


def _delete_signals(
    connection, where: str, batch: int, progress: Callable[[dict[str, Any]], None]
) -> dict[str, int]:
    counts = {table: 0 for table in (*SIGNAL_CHILDREN, "signals")}
    last_id = 0
    while True:
        ids = [
            row[0]
            for row in connection.exec_driver_sql(
                f"SELECT id FROM signals WHERE id > ? AND {where} "
                f"ORDER BY id LIMIT {int(batch)}",
                (last_id,),
            ).all()
        ]
        if not ids:
            connection.commit()
            return counts
        for offset in range(0, len(ids), IDS_PER_STATEMENT):
            part = tuple(ids[offset : offset + IDS_PER_STATEMENT])
            marks = ",".join("?" * len(part))
            for table in SIGNAL_CHILDREN:
                counts[table] += connection.exec_driver_sql(
                    f'DELETE FROM "{table}" WHERE signal_id IN ({marks})', part
                ).rowcount
            counts["signals"] += connection.exec_driver_sql(
                f"DELETE FROM signals WHERE id IN ({marks})", part
            ).rowcount
        _commit(connection)
        last_id = ids[-1]
        progress({"table": "signals", **counts})


def _quality_keys(connection) -> list[str]:
    return [
        row[0]
        for row in connection.exec_driver_sql(
            "SELECT DISTINCT entity_key FROM data_quality "
            "WHERE entity_type = 'instrument' ORDER BY entity_key"
        ).all()
    ]


def _repeated_quality_ids(connection, keys: list[str]) -> list[int]:
    sql = _REPEATED_QUALITY.format(keys=",".join("?" * len(keys)))
    return [row[0] for row in connection.exec_driver_sql(sql, tuple(keys)).all()]


def _delete_quality(
    connection, progress: Callable[[dict[str, Any]], None]
) -> dict[str, int]:
    keys = _quality_keys(connection)
    deleted = 0
    for start in range(0, len(keys), QUALITY_KEYS_PER_BATCH):
        chunk = keys[start : start + QUALITY_KEYS_PER_BATCH]
        ids = _repeated_quality_ids(connection, chunk)
        for offset in range(0, len(ids), IDS_PER_STATEMENT):
            part = ids[offset : offset + IDS_PER_STATEMENT]
            deleted += connection.exec_driver_sql(
                f"DELETE FROM data_quality WHERE id IN ({','.join('?' * len(part))})",
                tuple(part),
            ).rowcount
        _commit(connection)
        progress(
            {"table": "data_quality", "keys": start + len(chunk), "deleted": deleted}
        )
    return {"keys": len(keys), "deleted": deleted}


def plan(connection) -> dict[str, Any]:
    """What a run would delete; reads only."""

    where, keeping = _signal_selection(connection)
    kept_referenced = {
        table: _scalar(
            connection,
            f'SELECT count(DISTINCT s.id) FROM signals s JOIN "{table}" c '
            f'ON c."{column}" = s.id '
            f"WHERE coalesce(s.signal_key, '') NOT LIKE '{BACKTEST_PATTERN}'",
        )
        for table, column in keeping
    }
    keys = _quality_keys(connection)
    repeated = 0
    for start in range(0, len(keys), QUALITY_KEYS_PER_BATCH):
        repeated += len(
            _repeated_quality_ids(
                connection, keys[start : start + QUALITY_KEYS_PER_BATCH]
            )
        )
    return {
        "data_quality_instrument_rows": _scalar(
            connection,
            "SELECT count(*) FROM data_quality WHERE entity_type = 'instrument'",
        ),
        "data_quality_instrument_keys": len(keys),
        "data_quality_repeated_rows": repeated,
        "rows": {
            table: _scalar(connection, f'SELECT count(*) FROM "{table}"')
            for table in CLEARED_TABLES
        },
        "signals": _scalar(connection, "SELECT count(*) FROM signals"),
        "signals_to_delete": _scalar(
            connection, f"SELECT count(*) FROM signals WHERE {where}"
        ),
        "signals_kept_referenced": kept_referenced,
        "referring_rows": {
            table: _scalar(connection, f'SELECT count(*) FROM "{table}"')
            for table, _ in keeping
        },
        "temporary_indexes": [
            _temporary_index(table, column)
            for table, column in _unindexed_referrers(connection)
        ],
    }


def slim(
    engine: Engine,
    *,
    dry_run: bool = False,
    batch: int = DEFAULT_BATCH,
    progress: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Delete the rows above; returns the counts before and the deletes."""

    started = time.monotonic()
    report = progress or (lambda _: None)
    with engine.connect() as connection:
        connection.commit()
        # A pragma that has no effect inside a transaction: set it outside one.
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        connection.commit()
        if not _scalar(connection, "PRAGMA foreign_keys"):
            return {"status": "failed", "error": "PRAGMA foreign_keys is not on"}
        for table in ("technical_features", "technical_indicators"):
            refers = _referring(connection, table)
            if refers:
                return {
                    "status": "refused",
                    "error": f"{table} is referred to by {refers}; not cleared",
                }
        before = plan(connection)
        # Rows that already break a foreign key are reported apart from any a
        # run would add (none: with foreign keys on such a delete fails).
        existing = _foreign_key_violations(connection)
        connection.commit()
        if dry_run:
            return {
                "status": "dry_run",
                "before": before,
                "existing_foreign_key_violations": _sample(existing),
                "seconds": round(time.monotonic() - started, 1),
            }
        deleted: dict[str, Any] = {
            "signal_evaluations": _delete_in_batches(
                connection, "signal_evaluations", "1", batch, report
            )
        }
        where, _ = _signal_selection(connection)
        temporary = [
            (_temporary_index(table, column), table, column)
            for table, column in _unindexed_referrers(connection)
        ]
        try:
            for name, table, column in temporary:
                connection.exec_driver_sql(
                    f'CREATE INDEX IF NOT EXISTS "{name}" ON "{table}"("{column}")'
                )
                _commit(connection)
                report({"temporary_index": name, "created": True})
            deleted["signals"] = _delete_signals(connection, where, batch, report)
        finally:
            connection.rollback()
            for name, _table, _column in temporary:
                connection.exec_driver_sql(f'DROP INDEX IF EXISTS "{name}"')
                _commit(connection)
                report({"temporary_index": name, "dropped": True})
        for table in ("technical_features", "technical_indicators"):
            deleted[table] = _delete_in_batches(connection, table, "1", batch, report)
        deleted["data_quality"] = _delete_quality(connection, report)
        found = _foreign_key_violations(connection)
        added = sorted(set(found) - set(existing))
        after = plan(connection)
        connection.commit()
    return {
        "status": "failed" if added else "success",
        "before": before,
        "deleted": deleted,
        "after": after,
        "temporary_indexes": [name for name, _table, _column in temporary],
        "existing_foreign_key_violations": _sample(existing),
        "foreign_key_violations": _sample(added),
        "seconds": round(time.monotonic() - started, 1),
    }


def _sample(rows: list[tuple]) -> dict[str, Any]:
    """The count and the first 20 rows of a ``foreign_key_check``."""

    return {"count": len(rows), "first": [list(row) for row in rows[:20]]}


def run_research_slim(
    *, dry_run: bool = False, batch: int = DEFAULT_BATCH, db_path=None
) -> dict[str, Any]:
    """``worker.cli research-slim``: refused off the research database."""

    refused = research_refusal(db_path)
    if refused is not None:
        return {"status": "refused", "error": refused}
    if batch < 1:
        return {"status": "refused", "error": "--batch-size must be at least 1"}
    import json
    import sys

    from app.db import engine

    def progress(item: dict[str, Any]) -> None:
        print(json.dumps(item, ensure_ascii=False), file=sys.stderr, flush=True)

    return slim(engine, dry_run=dry_run, batch=batch, progress=progress)
