"""Pack one closed task's evidence directory into a tar.zst (Issue #1440).

sweep.sh calls ``clean`` once, then ``pack`` for <data>/evidence/<n>/ once Issue n reads back
closed, no worktree and no commitment not kept yet holds n, the directory has no .keep, and
nothing in it changed for 30 days. ``pack``:

1. the Issue closed more than --days days ago (--closed-at, the API's closed_at), else
   ``evidence_recent:<n>``; a <n>/.keep keeps it (``evidence_kept:<n>:keep``);
2. ``tar -cf - -C <evidence> <n> | zstd -3`` to a temporary file next to it, synced;
3. that file unpacked into a new temporary directory (``zstd -dc | tar -xf -``, the
   command docs/ops/LOCAL.md gives for reading it) and compared with <n>/ entry by entry:
   the same paths, the same kinds, the same sha256 for every file, the same link targets;
   <n>/ read again must still be the same;
4. only then it becomes <evidence>/<n>.tar.zst (the directory synced too) and <n>/ is
   deleted (read-only subdirectories made writable first).

A failure before step 4 keeps <n>/ as it was and leaves no archive or temporary file behind,
also on SIGTERM, SIGHUP and SIGINT (turned into an exception, the tar and zstd it started
killed); and it writes <evidence>/.<n>.pack_failed, so sweep.sh does not pack <n>/ again
until something in it changes (a failure that comes back every time, such as a file name
macOS' tar changes, would redo the whole archive every sweep). A failure deleting <n>/
(``delete_failed``) leaves the full archive and what is left of <n>/. An <n>.tar.zst already
there keeps <n>/ (``evidence_kept:<n>:archive_exists``), so a run again packs nothing twice.
<evidence> or <n> reached through a link is refused.

``clean`` removes what a process killed with SIGKILL leaves: <evidence>/.<n>.*.tar.zst.partial
and $TMPDIR/evidence-<n>-* in which nothing changed for a day.

Usage: evidence_pack.py pack EVIDENCE N --closed-at ISO [--days 30]
       evidence_pack.py clean EVIDENCE
pack prints one sweep step: evidence_packed:<n>:<bytes of the archive>, evidence_recent:<n>,
evidence_kept:<n>:<why> or evidence_failed:<n>:<why>; clean one evidence_cleaned:<path> or
evidence_clean_failed:<path> for each leftover. Exit 0, also for a failure (the step says
so); 64 for bad arguments.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

try:
    import fcntl
except ImportError:  # Windows
    fcntl = None

LEVEL = "-3"
# No AppleDouble ._ files from macOS' tar: they would differ from the directory.
TAR_ENV = {**os.environ, "COPYFILE_DISABLE": "1"}
KEEP = ".keep"
STALE_SECONDS = 86400
PARTIAL = re.compile(r"^\.[0-9]+\..*\.tar\.zst\.partial$")
UNPACKED = re.compile(r"^evidence-[0-9]+-")


class Failed(Exception):
    """A step that failed; the text is the reason in the printed step."""


class Interrupted(BaseException):
    """SIGTERM, SIGHUP or SIGINT while packing."""


def _interrupted(signum, frame) -> None:
    raise Interrupted(signal.Signals(signum).name)


def failed_stamp(evidence: Path, n: str) -> Path:
    return evidence / f".{n}.pack_failed"


def entries(root: Path) -> dict[str, tuple]:
    """Every path under ROOT (relative, /-separated) with its kind and content: a file's
    sha256, a link's target; links are not followed. A directory it cannot list raises."""

    def fail(error: OSError) -> None:
        raise error

    out: dict[str, tuple] = {}
    for top, dirs, files in os.walk(root, onerror=fail):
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


def remove_tree(path: Path) -> None:
    """Delete PATH (not through a link), its read-only directories made writable first."""

    if path.is_symlink():
        raise OSError(f"{path} is a link")
    os.chmod(path, stat.S_IMODE(os.lstat(path).st_mode) | stat.S_IRWXU)
    for top, dirs, _ in os.walk(path):
        for name in dirs:
            p = os.path.join(top, name)
            if not os.path.islink(p):
                os.chmod(p, stat.S_IMODE(os.lstat(p).st_mode) | stat.S_IRWXU)
    shutil.rmtree(path)


def _sync(path: Path, directory: bool = False) -> None:
    """Flush PATH to the disk (F_FULLFSYNC where there is one: macOS' fsync does not)."""

    fd = os.open(
        path, os.O_RDONLY | (getattr(os, "O_DIRECTORY", 0) if directory else 0)
    )
    try:
        full = getattr(fcntl, "F_FULLFSYNC", None)
        if full is not None:
            try:
                fcntl.fcntl(fd, full)
                return
            except OSError:
                pass
        os.fsync(fd)
    finally:
        os.close(fd)


def _pipe(first: list[str], second: list[str], what: str) -> None:
    """FIRST | SECOND; Failed(WHAT) unless both exit 0. Both are killed on any exception."""

    started: list[subprocess.Popen] = []
    try:
        try:
            producer = subprocess.Popen(
                first, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=TAR_ENV
            )
        except OSError as error:
            raise Failed(f"{what}_not_run:{first[0]}") from error
        started.append(producer)
        try:
            consumer = subprocess.Popen(
                second,
                stdin=producer.stdout,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=TAR_ENV,
            )
        except OSError as error:
            raise Failed(f"{what}_not_run:{second[0]}") from error
        finally:
            assert producer.stdout is not None
            producer.stdout.close()
        started.append(consumer)
        codes = [consumer.wait(), producer.wait()]
    except BaseException:
        for process in started:
            if process.poll() is None:
                process.kill()
            process.wait()
        raise
    if codes != [0, 0]:
        raise Failed(f"{what}_failed")


def pack(evidence: Path, n: str) -> int:
    """Pack EVIDENCE/N (steps 2 to 4); returns the archive's size. Raises Failed."""

    source = evidence / n
    target = evidence / f"{n}.tar.zst"
    if os.path.realpath(evidence) != os.path.abspath(evidence):
        raise Failed("evidence_is_a_link")
    if source.is_symlink() or not source.is_dir():
        raise Failed("not_a_directory")
    if os.path.lexists(source / KEEP):
        raise Failed("keep")
    if os.path.lexists(target):
        raise Failed("archive_exists")
    partial: Path | None = None
    unpacked: Path | None = None
    try:
        try:
            before = entries(source)
        except OSError as error:
            raise Failed("unreadable") from error
        fd, name = tempfile.mkstemp(
            dir=evidence, prefix=f".{n}.", suffix=".tar.zst.partial"
        )
        os.close(fd)
        partial = Path(name)
        unpacked = Path(tempfile.mkdtemp(prefix=f"evidence-{n}-"))
        _pipe(
            ["tar", "-cf", "-", "-C", str(evidence), n],
            ["zstd", LEVEL, "-q", "-f", "-o", str(partial)],
            "pack",
        )
        _sync(partial)
        _pipe(
            ["zstd", "-dc", str(partial)],
            ["tar", "-xf", "-", "-C", str(unpacked)],
            "unpack",
        )
        if sorted(p.name for p in unpacked.iterdir()) != [n]:
            raise Failed("unpack_mismatch")
        try:
            same = entries(unpacked / n) == before
        except OSError as error:
            raise Failed("unpack_mismatch") from error
        if not same:
            raise Failed("unpack_mismatch")
        # Not written to since it was read: a file added meanwhile would be lost.
        if entries(source) != before:
            raise Failed("changed_while_packing")
        os.replace(partial, target)
        partial = None
        _sync(evidence, directory=True)
    finally:
        if partial is not None:
            partial.unlink(missing_ok=True)
        if unpacked is not None:
            try:
                remove_tree(unpacked)
            except OSError:
                pass
    size = target.stat().st_size
    failed_stamp(evidence, n).unlink(missing_ok=True)
    try:
        remove_tree(source)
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


def _newest(path: Path) -> float:
    newest = os.lstat(path).st_mtime
    for top, dirs, files in os.walk(path):
        for name in dirs + files:
            newest = max(newest, os.lstat(os.path.join(top, name)).st_mtime)
    return newest


def clean(evidence: Path, now: float) -> list[str]:
    """Remove the leftovers of a killed pack untouched for STALE_SECONDS."""

    found = [p for p in evidence.iterdir() if PARTIAL.match(p.name) and p.is_file()]
    temp = Path(tempfile.gettempdir())
    found += [
        p
        for p in temp.iterdir()
        if UNPACKED.match(p.name) and p.is_dir() and not p.is_symlink()
    ]
    steps = []
    for path in sorted(found):
        try:
            if _newest(path) >= now - STALE_SECONDS:
                continue
            if path.is_dir():
                remove_tree(path)
            else:
                path.unlink()
            steps.append(f"evidence_cleaned:{path.as_posix()}")
        except OSError:
            steps.append(f"evidence_clean_failed:{path.as_posix()}")
    return steps


def _pack_step(args: argparse.Namespace) -> str:
    n = args.n
    age = closed_days(args.closed_at, time.time())
    if age is None:
        return f"evidence_kept:{n}:closed_at_unreadable"
    if age <= args.days:
        return f"evidence_recent:{n}"
    try:
        size = pack(args.evidence, n)
    except Failed as error:
        reason = str(error)
        if reason in (
            "archive_exists",
            "not_a_directory",
            "keep",
            "evidence_is_a_link",
        ):
            return f"evidence_kept:{n}:{reason}"
        if reason != "delete_failed":
            _stamp(args.evidence, n)
        return f"evidence_failed:{n}:{reason}"
    except Interrupted as error:
        _stamp(args.evidence, n)
        return f"evidence_failed:{n}:interrupted:{error}"
    except OSError as error:
        _stamp(args.evidence, n)
        return f"evidence_failed:{n}:{type(error).__name__}"
    return f"evidence_packed:{n}:{size}"


def _stamp(evidence: Path, n: str) -> None:
    try:
        failed_stamp(evidence, n).write_text(
            f"{datetime.now().astimezone().isoformat(timespec='seconds')}\n",
            encoding="utf-8",
        )
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("pack")
    p.add_argument("evidence", type=Path)
    p.add_argument("n")
    p.add_argument("--closed-at", required=True)
    p.add_argument("--days", type=int, default=30)
    c = sub.add_parser("clean")
    c.add_argument("evidence", type=Path)
    args = parser.parse_args(argv)
    if args.command == "clean":
        for step in clean(args.evidence, time.time()):
            print(step)
        return 0
    if not re.fullmatch(r"[1-9][0-9]*", args.n):
        parser.error("N 要是 Issue 號（數字，不以 0 開頭）")
    for signum in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
        signal.signal(signum, _interrupted)
    print(_pack_step(args), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
