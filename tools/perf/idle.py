"""Makes a task project's copy look left alone for a while (#1794). Usage: docs/ops/PERF_TIMING.md.

Runs inside the test project's api container (``docker exec -i task-<n>-api-1 python - < tools/perf/idle.py``), standard
library only. It asks the kernel to drop the database's (and its WAL's) pages from the page cache (``posix_fadvise``
``DONTNEED``), so the next request reads them from disk, as after other containers have used the memory. It writes
nothing to them. What it cannot do: swap out the api process's own memory, or slow the disk down.

``--touch`` also moves the database file's modification time to now: the response cache and the verified-sessions copy
(docs/spec/api_cache.md, the write stamp) miss as after a scheduler commit, without a restart and without a write to
the data. ``--no-evict`` skips the page cache part.
"""

from __future__ import annotations

import argparse
import os
import sys


def evict(path: str) -> bool:
    """Drop PATH's clean pages from the page cache; False when there is no such file."""
    try:
        fd = os.open(path, os.O_RDONLY)
    except FileNotFoundError:
        return False
    try:
        os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
    finally:
        os.close(fd)
    return True


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument(
        "--db", default=os.environ.get("STOCK_DB_PATH", "/data/stock.db")
    )
    parser.add_argument("--touch", action="store_true")
    parser.add_argument("--no-evict", action="store_true")
    args = parser.parse_args(argv)
    if not args.no_evict:
        if not evict(args.db):
            print("idle.py: no database at %s" % args.db, file=sys.stderr)
            return 1
        evict(args.db + "-wal")
    if args.touch:
        os.utime(args.db)
    return 0


if __name__ == "__main__":
    sys.exit(main())
