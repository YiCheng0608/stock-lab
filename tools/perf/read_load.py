#!/usr/bin/env python3
"""Read load standing in for an overlapping daily/news run in bench.py's overlap rounds (#1662, docs/ops/PERF_TIMING.md).

Opens the DB read-only (``mode=ro``) and scans the large tables the scheduled jobs read, over and over, until
--seconds pass or it is stopped. It writes nothing, so it adds disk and CPU contention but no write lock; that limit
is stated with every result. Run it only on a copy (a ``task-<n>_`` volume), never on the production volume.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
import time

# Whole-table reads like the daily's indicator and score passes; a table that is missing is skipped.
QUERIES = (
    "SELECT instrument_id, count(*), avg(close), max(high), min(low), sum(volume) FROM market_bars GROUP BY instrument_id",
    "SELECT count(*), sum(length(coalesce(title, ''))) FROM news_items",
    "SELECT instrument_id, max(trading_date) FROM chip_snapshots GROUP BY instrument_id",
    "SELECT count(*) FROM signals",
)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--db", default="/data/stock.db")
    parser.add_argument(
        "--seconds",
        type=float,
        default=3600.0,
        help="stop after this long (safety limit)",
    )
    args = parser.parse_args(argv)
    conn = sqlite3.connect("file:%s?mode=ro" % args.db, uri=True)
    deadline = time.monotonic() + args.seconds
    passes = 0
    skipped = set()
    while time.monotonic() < deadline:
        for query in QUERIES:
            if query in skipped:
                continue
            try:
                conn.execute(query).fetchall()
            except sqlite3.OperationalError as exc:
                if "no such" not in str(exc):
                    raise
                skipped.add(query)
                print("skipped: %s (%s)" % (query, exc), file=sys.stderr, flush=True)
        passes += 1
        print("pass %d" % passes, file=sys.stderr, flush=True)
    conn.close()


if __name__ == "__main__":
    main()
