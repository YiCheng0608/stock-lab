"""Opt in per SQLite file, audit, compress or restore one bounded rowid range."""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.json_storage import COLUMNS, pack, read_stage, stage_path, unpack  # noqa: E402


def set_stage(db: Path, stage: int) -> None:
    if stage not in (0, 1, 2):
        raise ValueError("invalid stage")
    f = tempfile.NamedTemporaryFile(dir=db.parent, delete=False)
    tmp = Path(f.name)
    try:
        with f:
            f.write(f"{stage}\n".encode())
            f.flush()
            os.fsync(f.fileno())
        # NamedTemporaryFile is 0600: readers under another uid would fail every checkout.
        tmp.chmod(0o644)
        os.replace(tmp, stage_path(db))
    finally:
        tmp.unlink(missing_ok=True)


def convert(con, table, *, apply=False, restore=False, after=None, limit=100):
    column, _ = COLUMNS[table]
    if not 1 <= limit <= 10000:
        raise ValueError("limit must be 1..10000")
    changed = delta = scanned = 0
    # Materialize only keys. Don't hold a read snapshot or lock during compression.
    if after is not None and not -(2**63) <= after <= 2**63 - 1:
        raise ValueError("after outside SQLite rowid range")
    keys = (
        []
        if after == 2**63 - 1
        else con.execute(
            f"SELECT rowid FROM {table} WHERE rowid>=? ORDER BY rowid LIMIT ?",
            (after + 1 if after is not None else -(2**63), limit),
        ).fetchall()
    )
    select = f"SELECT {column} FROM {table} WHERE rowid=?"
    for (key,) in keys:
        row = con.execute(select, (key,)).fetchone()
        if row is None:
            raise RuntimeError(f"concurrent deletion: {table} {key}")
        (old,) = row
        plain = unpack(old)
        new = plain if restore else pack(old)
        if new != old:
            if apply:
                with con:
                    cursor = con.execute(
                        f"UPDATE {table} SET {column}=? WHERE rowid=? AND {column} IS ?",
                        (new, key, old),
                    )
                    if cursor.rowcount != 1:
                        raise RuntimeError(f"concurrent change: {table} {key}")
                    (stored,) = con.execute(select, (key,)).fetchone()
                    if stored != new or unpack(stored) != plain:
                        raise RuntimeError(f"verification failed: {table} {key}")
            changed += 1
            delta += (len(old) if isinstance(old, bytes) else len(old.encode())) - (
                len(new) if isinstance(new, bytes) else len(new.encode())
            )
        scanned += 1
        after = key
    return dict(
        scanned=scanned,
        changed=changed,
        saved_bytes=delta,
        after=after,
        done=scanned < limit,
        applied=apply,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    op = parser.add_mutually_exclusive_group(required=True)
    op.add_argument("--set-stage", type=int, choices=(0, 1, 2))
    op.add_argument("--table", choices=sorted(COLUMNS))
    parser.add_argument("--after", type=int)
    parser.add_argument("--batches", type=int, default=1)
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--restore", action="store_true")
    a = parser.parse_args()
    db = a.db.resolve(strict=True)
    mode = "rw" if a.apply and a.table else "ro"
    with closing(
        sqlite3.connect(f"{db.as_uri()}?mode={mode}", uri=True, timeout=0.25)
    ) as con:
        if a.set_stage is not None:
            if not a.apply or a.restore:
                parser.error("--set-stage requires --apply without --restore")
            for table, (column, stage) in COLUMNS.items():
                if stage <= a.set_stage:
                    con.execute(f"SELECT {column} FROM {table} LIMIT 0")
            set_stage(db, a.set_stage)
            print(json.dumps({"stage": read_stage(db)}))
            return
        if a.batches < 1:
            parser.error("--batches must be positive")
        for batch in range(a.batches):
            if batch:
                time.sleep(0.25)
            if a.apply:
                stage = read_stage(db)
                if (a.restore and stage != 0) or (
                    not a.restore and stage < COLUMNS[a.table][1]
                ):
                    parser.error(
                        "enable the table's stage before conversion, stage 0 before restore"
                    )
            progress = convert(
                con,
                a.table,
                apply=a.apply,
                restore=a.restore,
                after=a.after,
                limit=a.limit,
            )
            print(json.dumps({"table": a.table, **progress}), flush=True)
            if progress["done"]:
                break
            a.after = progress["after"]


if __name__ == "__main__":
    main()
