"""Pack one closed task's evidence directory into a tar.zst (Issue #1440).

sweep.sh calls it for <data>/evidence/<n>/ once Issue n reads back closed, no worktree and
no commitment not kept yet holds n, and nothing in the directory changed for 30 days. Here:

1. the Issue closed more than --days days ago (--closed-at, the API's closed_at), else
   ``evidence_recent:<n>``;
2. ``tar -cf - -C <evidence> <n> | zstd -3`` to a temporary file next to it;
3. that file unpacked into a new temporary directory (``zstd -dc | tar -xf -``, the
   command docs/ops/LOCAL.md gives for reading it) and compared with <n>/ entry by entry:
   the same paths, the same kinds, the same sha256 for every file, the same link targets;
4. only then it becomes <evidence>/<n>.tar.zst and <n>/ is deleted.

Any failure keeps <n>/ as it was and leaves no archive or temporary file behind. An
<n>.tar.zst already there keeps <n>/ too (``evidence_kept:<n>:archive_exists``), so a run
again packs nothing twice. <evidence> or <n> reached through a link is refused.

Usage: evidence_pack.py EVIDENCE N --closed-at ISO [--days 30]
Prints one sweep step: evidence_packed:<n>:<bytes of the archive>, evidence_recent:<n>,
evidence_kept:<n>:<why> or evidence_failed:<n>:<why>. Exit 0, also for a failure (the step
says so); 64 for bad arguments.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

LEVEL = "-3"
# No AppleDouble ._ files from macOS' tar: they would differ from the directory.
TAR_ENV = {**os.environ, "COPYFILE_DISABLE": "1"}


class Failed(Exception):
    """A step that failed; the text is the reason in the printed step."""


def entries(root: Path) -> dict[str, tuple]:
    """Every path under ROOT (relative, /-separated) with its kind and content: a file's
    sha256, a link's target; links are not followed."""

    out: dict[str, tuple] = {}
    for top, dirs, files in os.walk(root):
        for name in dirs + files:
            path = Path(top) / name
            rel = path.relative_to(root).as_posix()
            if path.is_symlink():
                out[rel] = ("link", os.readlink(path))
            elif path.is_dir():
                out[rel] = ("dir",)
            elif path.is_file():
                digest = hashlib.sha256()
                with path.open("rb") as stream:
                    while chunk := stream.read(1 << 20):
                        digest.update(chunk)
                out[rel] = ("file", digest.hexdigest())
            else:
                out[rel] = ("other",)
    return out


def _pipe(first: list[str], second: list[str], what: str) -> None:
    """FIRST | SECOND; Failed(WHAT) unless both exit 0."""

    try:
        producer = subprocess.Popen(
            first, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=TAR_ENV
        )
    except OSError as error:
        raise Failed(f"{what}_not_run:{first[0]}") from error
    try:
        consumer = subprocess.run(
            second,
            stdin=producer.stdout,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=TAR_ENV,
            check=False,
        )
    except OSError as error:
        producer.kill()
        producer.wait()
        raise Failed(f"{what}_not_run:{second[0]}") from error
    finally:
        assert producer.stdout is not None
        producer.stdout.close()
    if producer.wait() != 0 or consumer.returncode != 0:
        raise Failed(f"{what}_failed")


def pack(evidence: Path, n: str) -> int:
    """Pack EVIDENCE/N (steps 2 to 4); returns the archive's size. Raises Failed."""

    source = evidence / n
    target = evidence / f"{n}.tar.zst"
    if os.path.realpath(evidence) != os.path.abspath(evidence):
        raise Failed("evidence_is_a_link")
    if source.is_symlink() or not source.is_dir():
        raise Failed("not_a_directory")
    if os.path.lexists(target):
        raise Failed("archive_exists")
    before = entries(source)
    fd, name = tempfile.mkstemp(
        dir=evidence, prefix=f".{n}.", suffix=".tar.zst.partial"
    )
    os.close(fd)
    partial = Path(name)
    unpacked = None
    try:
        unpacked = Path(tempfile.mkdtemp(prefix=f"evidence-{n}-"))
        _pipe(
            ["tar", "-cf", "-", "-C", str(evidence), n],
            ["zstd", LEVEL, "-q", "-f", "-o", str(partial)],
            "pack",
        )
        _pipe(
            ["zstd", "-dc", str(partial)],
            ["tar", "-xf", "-", "-C", str(unpacked)],
            "unpack",
        )
        if sorted(p.name for p in unpacked.iterdir()) != [n]:
            raise Failed("unpack_mismatch")
        if entries(unpacked / n) != before:
            raise Failed("unpack_mismatch")
        # Not written to since it was read: a file added meanwhile would be lost.
        if entries(source) != before:
            raise Failed("changed_while_packing")
        os.replace(partial, target)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
    finally:
        if unpacked is not None:
            shutil.rmtree(unpacked, ignore_errors=True)
    size = target.stat().st_size
    try:
        shutil.rmtree(source)
    except OSError as error:
        # The archive holds everything; what is left of <n>/ keeps the next run off it.
        raise Failed("delete_failed") from error
    return size


def closed_days(closed_at: str, now: float) -> float | None:
    try:
        closed = datetime.fromisoformat(closed_at.replace("Z", "+00:00"))
    except ValueError:
        return None
    if closed.tzinfo is None:
        return None
    return (now - closed.timestamp()) / 86400


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("evidence", type=Path)
    parser.add_argument("n")
    parser.add_argument("--closed-at", required=True)
    parser.add_argument("--days", type=int, default=30)
    args = parser.parse_args(argv)
    n = args.n
    if not n.isdigit() or not n.isascii():
        parser.error("N 要是 Issue 號（數字）")
    age = closed_days(args.closed_at, time.time())
    if age is None:
        print(f"evidence_kept:{n}:closed_at_unreadable")
        return 0
    if age <= args.days:
        print(f"evidence_recent:{n}")
        return 0
    try:
        size = pack(args.evidence, n)
    except Failed as error:
        kept = str(error) in ("archive_exists", "not_a_directory")
        print(f"evidence_{'kept' if kept else 'failed'}:{n}:{error}")
        return 0
    except OSError as error:
        print(f"evidence_failed:{n}:{type(error).__name__}")
        return 0
    print(f"evidence_packed:{n}:{size}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
