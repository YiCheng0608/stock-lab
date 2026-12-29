"""Free disk space, and what is deleted when it runs low (#1760; docs/ops/LOCAL.md 磁碟不足自動清理).

Two numbers, both in GB (10^9 bytes): the host's (``df`` of the data directory) and the
Docker VM's (``df`` in the production project's running scheduler container, or its api
while that is stopped, never a new container). On macOS they differ: OrbStack gives space freed in its VM back later. The
limits, the daily time and the hours to stay out of are tools/ops/workflow.json
``disk_guard`` (docs/ops/WORKFLOW_CONFIG.md).

  disk_guard.py patrol LOGS                 patrol.sh's lines; always exit 0: what cannot be
                                            read is printed as 讀不到 with the reason
  disk_guard.py tick LOGS --names RE        the resident monitor's call (monitor.sh, every
                                            10 minutes): cleans when a number is below its
                                            limit, and once a day; prints one line when it did
  disk_guard.py run LOGS --names RE [--dry-run]   cleans now (not in the hours to stay out
                                            of); prints the report as one JSON line
  disk_guard.py need LOGS --names RE [--copy-of PATH --to volume|host]   before work that
                                            takes space: not enough, it cleans first; exit 1
                                            with what is missing when it still is not. A
                                            dispatch (dispatch.sh) cleans below the limits
                                            too (unless that was done under 3 hours ago), but
                                            is refused only below the dispatch_*_min_gb, and
                                            what cannot be read stops nothing. --copy-of: the
                                            size of PATH in that container with its
                                            -wal, and COPY_MARGIN, in the Docker VM or on the
                                            host; what cannot be read is a refusal

--names is coordinator_lib.sh's task_name_re, the one place the task names' rule is written:
run it through disk_guard.sh. --owners "N=ours N=<reason>…" says which numbers are this
project's (coordinator_lib.sh task_owners, #1948, #1973): the images named for any other stay,
one not listed with no_task_file. "none" is that none is listed; "?", nothing, or no --owners
is not known: every task's image stays, and the rest is cleaned as ever.
--problem REASON (docker_config_problem) deletes nothing.

Exit 2 for anything unexpected (a full disk that takes no report): 1 is `need`'s refusal alone.

Deleted, whether or not the task is open; only what can be made again, and never by force (the
-f of `builder prune` only skips its question):
  - containers named research-* that ended over 24 hours ago;
  - images with a repository or tag named for a task (--names), as repository:tag, that no
    container (stopped ones too) uses and that were neither built nor tagged for 24 hours,
    when the number is this project's (--owners);
  - volumes with Docker's com.docker.volume.anonymous label and a 64-hex name, that no
    container (stopped ones too) refers to and that were created over 24 hours ago. The user
    agreed to this (#1790, issue 1 comment 7973033899): workflow.json
    disk_guard.anonymous_volumes is "delete"; anything else, or no key, only lists them;
  - build cache, with no build running: what was not used for 24 hours; all of it only below
    a dispatch_*_min_gb or when `need` lacks room, as the next build then starts from nothing.
Never: a volume with a name (a research volume no container mounts looks unused), any other
image or container. A listing or a time that cannot be read keeps what it would decide. DB
copies (<task>_db) over 12 hours old and anything else over 1 GB are listed, not deleted.

One run at a time (a lock on <LOGS>/disk-guard.lock, released when its process ends). A run
writes <LOGS>/disk-guard.json; still below a limit after it, the report has ``alert``, which
event_queue.py makes a disk_low event of (a new one after 12 hours at the earliest). After a
run the next automatic one is 3 hours away at the earliest.
Test hook: DISK_GUARD_NOW (epoch seconds).
"""

from __future__ import annotations

import argparse
import contextlib
import json
import math
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import workflow_config

TAIPEI = timezone(timedelta(hours=8))
GB = 10**9
HOUR = 3600
REPORT = "disk-guard.json"
LOCK = "disk-guard.lock"
KEEP = 24 * HOUR  # younger than this is never deleted
COPY_AGE = 12 * HOUR
LISTED_SIZE = GB
RETRY = 3 * HOUR
ALERT_EVERY = 12 * HOUR
COPY_MARGIN = 2 * GB  # left free beside a DB copy
LOCK_WAIT = 300.0  # `need` waits this long for a cleanup that runs
READ_TIMEOUT = 30.0
PATROL_TIMEOUT = 5.0
SIZES_TIMEOUT = 180.0  # docker system df -v walks every volume (24 s on 2026-12-23)
DELETE_TIMEOUT = 120.0
PRUNE_TIMEOUT = 900.0  # the longest single step
# Minutes before a quiet window in which nothing is started any more: no step reaches it.
LEAD = math.ceil(PRUNE_TIMEOUT / 60)
ANONYMOUS = "com.docker.volume.anonymous"
RESEARCH = "research-"
UNITS = {"B": 1, "KB": 10**3, "MB": 10**6, "GB": 10**9, "TB": 10**12}


class Unread(Exception):
    """Something could not be read; str() is the reason."""


def now() -> float:
    return float(os.environ.get("DISK_GUARD_NOW") or time.time())


def iso(at: float) -> str:
    return datetime.fromtimestamp(int(at), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch(text) -> float | None:
    """Docker's RFC 3339 time; None for its zero time (year 1) and anything unreadable."""
    try:
        at = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return None
    return at.timestamp() if at.tzinfo and at.year > 1970 else None


def call(*args: str, limit: float = READ_TIMEOUT) -> str:
    """stdout of one command; Unread with the reason when it fails or takes too long."""
    what = " ".join(args[:2])
    try:
        done = subprocess.run(
            args, stdin=subprocess.DEVNULL, capture_output=True, timeout=limit
        )
    except subprocess.TimeoutExpired:
        raise Unread(f"{what} 逾時（{limit:g} 秒）") from None
    except OSError as e:
        raise Unread(f"{args[0]} 無法執行（{e.strerror or e}）") from None
    if done.returncode != 0:
        err = done.stderr.decode("utf-8", errors="replace").split("\n")
        tail = next((x.strip() for x in reversed(err) if x.strip()), "沒有訊息")
        raise Unread(f"{what} 失敗（exit {done.returncode}）：{tail[:120]}")
    return done.stdout.decode("utf-8", errors="replace")


# --- the two numbers -------------------------------------------------------------------


def available(df: str) -> int:
    """The bytes available in the one file system `df -kP` printed."""
    rows = re.findall(r"\s\d+\s+\d+\s+(-?\d+)\s+\d+%\s", df)
    if len(rows) != 1:
        raise Unread("df 的輸出讀不懂")
    return int(rows[0]) * 1024


def host_free(path: Path, limit: float) -> int:
    return available(call("df", "-kP", str(path), limit=limit))


def production(limit: float) -> str:
    """The id of the production project's running scheduler container, else its api's (a
    deploy stops the scheduler): both have the data volume."""
    project = os.environ.get("STOCK_COMPOSE_PROJECT") or workflow_config.get(
        "compose_project"
    )
    if not project:
        raise Unread("workflow.json 沒有 compose_project")
    for service in ("scheduler", "api"):
        labels = (f"project={project}", f"service={service}", "oneoff=False")
        filters = [
            x for v in labels for x in ("--filter", f"label=com.docker.compose.{v}")
        ]
        ids = call("docker", "ps", *filters, "--format", "{{.ID}}", limit=limit).split()
        if ids:
            return ids[0]
    raise Unread(f"{project} 的 scheduler 與 api 容器都沒在跑")


def docker_free(limit: float) -> int:
    df = ("df", "-kP", "/")
    return available(call("docker", "exec", production(limit), *df, limit=limit))


def copy_need(path: str) -> int:
    """The bytes a copy of the SQLite file PATH in the production container needs."""
    script = 'stat -c %s "$1" && { [ ! -e "$1-wal" ] || stat -c %s "$1-wal"; }'
    container = production(READ_TIMEOUT)
    out = call("docker", "exec", container, "sh", "-c", script, "sh", path).split()
    if not out or not all(x.isdigit() for x in out):
        raise Unread(f"讀不出 {path} 的大小")
    return sum(map(int, out)) + COPY_MARGIN


def measure(logs: Path, limit: float = READ_TIMEOUT) -> dict:
    """{"host": …, "docker": …}, each {"free": bytes or None, "min_gb", "low", "why"}."""
    limits = workflow_config.get("disk_guard")
    out = {}
    for key, read in (("host", lambda t: host_free(logs, t)), ("docker", docker_free)):
        least = limits[f"{key}_min_gb"]
        try:
            free, why = read(limit), ""
        except Unread as e:
            free, why = None, str(e)
        low = free is not None and free < least * GB
        out[key] = {"free": free, "min_gb": least, "low": low, "why": why}
    return out


def is_low(free: dict) -> bool:
    return any(x["low"] for x in free.values())


def floors() -> dict:
    """The bytes a dispatch needs: {"host": …, "docker": …}."""
    limits = workflow_config.get("disk_guard")
    return {k: limits[f"dispatch_{k}_min_gb"] * GB for k in ("host", "docker")}


def free_text(free: dict) -> str:
    parts = []
    for key, name in (("host", "主機"), ("docker", "Docker ")):
        x = free[key]
        if x["free"] is None:
            parts.append(f"{name}讀不到（{x['why']}）")
        else:
            mark = "，低於門檻" if x["low"] else ""
            parts.append(
                f"{name}可用 {x['free'] / GB:.1f} GB（門檻 {x['min_gb']}{mark}）"
            )
    return "；".join(parts)


# --- when ------------------------------------------------------------------------------


def minutes(text: str) -> int:
    return int(text[:2]) * 60 + int(text[3:])


def quiet(at: float) -> bool:
    """AT, or LEAD minutes after it, is in a window to stay out of (both ends included)."""
    t = datetime.fromtimestamp(at, TAIPEI)
    minute = t.hour * 60 + t.minute
    return any(
        minutes(start) - LEAD <= minute <= minutes(end)
        for start, end in workflow_config.get("disk_guard")["quiet"]
    )


def due(at: float, low: bool, last: dict) -> str:
    """ "low", "daily" or "" (nothing to do) for a tick at AT; LAST is the last report."""
    last_at = epoch(last.get("at")) or 0
    if quiet(at) or 0 <= at - last_at < RETRY:
        return ""
    if low:
        return "low"
    day = datetime.fromtimestamp(at, TAIPEI).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    daily = day.timestamp() + 60 * minutes(
        workflow_config.get("disk_guard")["daily_at"]
    )
    # A run that could not read Docker is not the day's.
    done_at = epoch(last.get("ok_at")) or 0
    return "daily" if at >= daily > done_at else ""


@contextlib.contextmanager
def locked(logs: Path):
    """True while this process holds the lock, False when another one does."""
    with open(logs / LOCK, "a+b") as f:
        try:
            if os.name == "nt":
                import msvcrt

                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True  # closing the file releases it


def last_report(logs: Path) -> dict:
    try:
        doc = json.loads((logs / REPORT).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


# --- what is there ---------------------------------------------------------------------


def inspect(kind: str, listing: tuple, *fields: str) -> list[list]:
    """FIELDS of every KIND. Only these are asked for: a whole inspect has the env."""
    template = "\t".join("{{json " + f + "}}" for f in fields)
    for attempt in range(3):
        ids = sorted(set(call("docker", *listing).split()))
        if not ids:
            return []
        try:
            out = call("docker", kind, "inspect", "--format", template, *ids)
            rows = [[json.loads(x) for x in r.split("\t")] for r in out.splitlines()]
        except ValueError:
            raise Unread(f"docker {kind} inspect 的輸出讀不懂") from None
        except Unread:
            # One that ended meanwhile (a --rm container) fails the call: list again.
            if attempt == 2:
                raise
            continue
        if len(rows) != len(ids) or any(len(r) != len(fields) for r in rows):
            raise Unread(f"docker {kind} inspect 的筆數不對")
        return rows
    raise AssertionError


def containers() -> list[dict]:
    rows = inspect(
        "container",
        ("ps", "-aq", "--no-trunc"),
        ".Name",
        ".State.Status",
        ".State.FinishedAt",
        ".Image",
        ".Config.Image",
        ".Mounts",
    )
    return [
        {
            "name": name.lstrip("/"),
            "state": state,
            "ended": epoch(ended),
            "image": {image, with_tag(ref)},
            "volumes": {m.get("Name") for m in mounts or [] if m.get("Name")},
        }
        for name, state, ended, image, ref, mounts in rows
    ]


def with_tag(ref: str) -> str:
    return ref if ":" in ref.rsplit("/", 1)[-1] else f"{ref}:latest"


def age_reason(at: float, *times: float | None) -> str:
    """Why the newest of TIMES keeps a thing at AT; "" when it is old enough."""
    if None in times:
        return "time_unreadable"
    return "" if at - max(times) > KEEP else "recent"


def issue_of(name: str, names: str) -> int | None:
    m = re.match(names, name) if names else None
    return int(m[2]) if m else None


def owners_of(text: str) -> dict[int, str] | None:
    """--owners: {Issue number: "ours" or why it stays}, empty for "none"; None (not known)
    for "?", for nothing (a subshell cut short prints that) and for anything else."""
    if text.strip() == "none":
        return {}
    found = [re.fullmatch(r"([0-9]+)=([a-z_]+)", x) for x in text.split()]
    if not found or not all(found):
        return None
    return {int(m[1]): m[2] for m in found if m}


def size(text) -> int:
    m = re.fullmatch(r"([\d.]+)\s*([kKMGT]?B)", str(text).strip())
    return int(float(m[1]) * UNITS[m[2].upper()]) if m else 0


def usage(names: str) -> list[dict]:
    """What takes space in Docker, largest first: {"kind", "name", "bytes", "issue"}. An
    image is what it alone holds (UniqueSize); the build cache is one row."""
    out = call("docker", "system", "df", "-v", "--format", "json", limit=SIZES_TIMEOUT)
    try:
        doc = json.loads(out)
        rows = [
            ("volume", v["Name"], size(v["Size"])) for v in doc.get("Volumes") or []
        ]
        rows += [
            ("image", f"{v['Repository']}:{v['Tag']}", size(v["UniqueSize"]))
            for v in doc.get("Images") or []
        ]
        rows += [
            ("container", v["Names"], size(str(v["Size"]).split(" (")[0]))
            for v in doc.get("Containers") or []
        ]
        cache = sum(
            size(v["Size"])
            for v in doc.get("BuildCache") or []
            if str(v.get("Shared")) != "true"
        )
    except (ValueError, KeyError, TypeError, AttributeError):
        raise Unread("docker system df 的輸出讀不懂") from None
    rows.append(("build_cache", "build cache", cache))
    found = [
        {
            "kind": kind,
            "name": name,
            "bytes": n,
            "issue": issue_of(name, names) or issue_of(name.rpartition(":")[2], names),
        }
        for kind, name, n in rows
    ]
    return sorted(found, key=lambda x: -x["bytes"])


def item_text(x: dict) -> str:
    notes = [f"#{x['issue']}"] if x.get("issue") else []
    if x.get("hours") is not None:
        notes.append(f"{x['hours']} 小時")
    tail = f"（{'，'.join(notes)}）" if notes else ""
    return f"{x['name']} {x['bytes'] / GB:.1f} GB{tail}"


# --- the cleanup -----------------------------------------------------------------------


class Cleanup:
    def __init__(
        self,
        at: float,
        names: str,
        owners: dict[int, str] | None,
        everything: bool,
        dry_run: bool,
    ):
        self.at, self.names, self.dry_run = at, names, dry_run
        self.owners = owners  # None: not known
        self.everything = everything
        self.steps: list[str] = []
        self.unread = False
        self.anonymous: list[str] = []  # listed, not deleted
        setting = workflow_config.get("disk_guard").get("anonymous_volumes")
        self.delete_anonymous = setting == "delete"
        self.started = time.monotonic()

    def skip(self, what: str, why) -> None:
        self.steps.append(f"skipped:{what}:{why}")

    def delete(self, what: str, *args: str, limit: float = DELETE_TIMEOUT) -> bool:
        """One docker call that deletes; whether WHAT is gone (or would be)."""
        if self.dry_run:
            self.steps.append(f"would_remove:{what}")
            return True
        if quiet(self.at + time.monotonic() - self.started):
            self.steps.append(f"kept:{what}:quiet_window")
            return False
        try:
            call("docker", *args, limit=limit)
        except Unread as e:
            self.steps.append(f"failed:{what}:{e}")
            return False
        self.steps.append(f"removed:{what}")
        return True

    def run(self) -> None:
        try:
            held = containers()
        except Unread as e:
            # Without them nothing can be told to be unused.
            self.unread = True
            self.skip("docker", e)
            return
        gone = [c for c in held if self.container(c)]
        held = [c for c in held if c not in gone]
        for what, part in (("images", self.images), ("volumes", self.volumes)):
            try:
                part(held)
            except Unread as e:
                self.skip(what, e)
        self.build_cache()

    def container(self, c: dict) -> bool:
        if not c["name"].startswith(RESEARCH):
            return False
        what = f"container:{c['name']}"
        why = c["state"] if c["state"] not in ("exited", "dead") else ""
        why = why or age_reason(self.at, c["ended"])
        if why:
            self.steps.append(f"kept:{what}:{why}")
            return False
        return self.delete(what, "rm", c["name"])

    def images(self, held: list[dict]) -> None:
        used = set().union(*(c["image"] for c in held))
        rows = inspect(
            "image",
            ("images", "-q", "--no-trunc"),
            ".Id",
            ".RepoTags",
            ".Created",
            ".Metadata.LastTagTime",
        )
        for id_, tags, created, tagged in rows:
            for ref in tags or []:
                repo, _, tag = ref.rpartition(":")
                issues = {issue_of(repo, self.names), issue_of(tag, self.names)}
                issues.discard(None)
                if not issues:
                    continue
                # A build all from cache keeps the old Created; its tag is new.
                why = age_reason(self.at, epoch(created), epoch(tagged))
                if id_ in used or ref in used:
                    why = "in_use"
                if self.owners is None:
                    why = "other_projects_unreadable"
                else:
                    owners = [
                        self.owners.get(n, "no_task_file") for n in sorted(issues)
                    ]
                    why = next((x for x in owners if x != "ours"), why)
                if why:
                    self.steps.append(f"kept:image:{ref}:{why}")
                else:
                    self.delete(f"image:{ref}", "rmi", ref)

    def volumes(self, held: list[dict]) -> None:
        used = set().union(*(c["volumes"] for c in held))
        rows = inspect(
            "volume", ("volume", "ls", "-q"), ".Name", ".CreatedAt", ".Labels"
        )
        for name, created, labels in rows:
            if ANONYMOUS not in (labels or {}) or not re.fullmatch(
                r"[0-9a-f]{64}", name
            ):
                continue
            why = "in_use" if name in used else age_reason(self.at, epoch(created))
            if why:
                self.steps.append(f"kept:volume:{name}:{why}")
            elif not self.delete_anonymous:
                self.anonymous.append(name)
                self.steps.append(f"kept:volume:{name}:list_only")
            else:
                self.delete(f"volume:{name}", "volume", "rm", name)

    def build_cache(self) -> None:
        try:
            out = call("docker", "buildx", "history", "ls", "--format", "json")
            states = [json.loads(x)["status"] for x in out.splitlines() if x.strip()]
        except Unread as e:
            self.skip("build_cache", e)
            return
        except (ValueError, KeyError, TypeError):
            self.skip("build_cache", "docker buildx history ls 的輸出讀不懂")
            return
        if any(s not in ("Completed", "Error", "Canceled") for s in states):
            self.steps.append("kept:build_cache:build_running")
            return
        args = ["builder", "prune", "-f", "--all"]
        if not self.everything:
            args += ["--filter", "until=24h"]
        self.delete(
            "build_cache" + ("" if self.everything else ":until=24h"),
            *args,
            limit=PRUNE_TIMEOUT,
        )


def to_list(rows: list[dict], at: float, anonymous: list[str]) -> list[dict]:
    """What a person decides on: the ANONYMOUS volumes not deleted, DB copies over
    COPY_AGE, and the rest over LISTED_SIZE."""
    created = {
        name: epoch(t)
        for name, t in inspect("volume", ("volume", "ls", "-q"), ".Name", ".CreatedAt")
    }
    out = []
    for x in rows:
        born = created.get(x["name"]) if x["kind"] == "volume" else None
        hours = None if born is None else int((at - born) // HOUR)
        copy = x["kind"] == "volume" and x["issue"] and x["name"].endswith("_db")
        unused = x["kind"] == "volume" and x["name"] in anonymous
        if unused:
            x = {**x, "anonymous": True}
            wanted = True
        elif copy:
            wanted = born is None or at - born > COPY_AGE
        else:
            wanted = x["bytes"] > LISTED_SIZE
        if wanted:
            out.append({**x, "hours": hours})
    return out


def listed_text(report: dict) -> str:
    """The listed things of a task, one by one, and the anonymous volumes as one."""
    listed = report.get("listed") or []
    parts = [item_text(x) for x in listed if x.get("issue")]
    unused = [x["bytes"] for x in listed if x.get("anonymous")]
    if unused:
        parts.append(
            f"沒人用的匿名 volume {len(unused)} 個共 {sum(unused) / GB:.1f} GB"
        )
    return "、".join(parts)


def largest_text(rows: list[dict]) -> str:
    text = "、".join(item_text(x) for x in rows)
    return f"Docker 內最大的占用：{text or '讀不到'}"


def clean(
    logs: Path,
    reason: str,
    names: str,
    owners: dict[int, str] | None,
    problem: str,
    before: dict,
    dry_run: bool = False,
    short: bool = False,
) -> dict:
    """One cleanup; the report, written to <LOGS>/disk-guard.json unless DRY_RUN. SHORT, or
    below what a dispatch needs: the whole build cache goes."""
    at = now()
    last = last_report(logs)
    everything = short or bool(shortage(before, floors()))
    job = Cleanup(at, names, owners, everything, dry_run)
    if problem or not names:
        job.skip("docker", f"config:{problem or '沒有任務資源名稱的規則'}")
    else:
        job.run()
    after = before if dry_run else measure(logs)
    rows, listed = [], []
    try:
        rows = usage(names)
        listed = to_list(rows, at, job.anonymous)
    except Unread as e:
        job.steps.append(f"skipped:usage:{e}")
    report = {
        "at": iso(at),
        "ok_at": last.get("ok_at") if job.unread else iso(at),
        "reason": reason,
        "dry_run": dry_run,
        "before": before,
        "after": after,
        "steps": job.steps,
        "listed": listed,
        "largest": rows[:5],
        "alert": None,
    }
    if is_low(after) and not dry_run:
        old = last.get("alert")
        old_at = epoch(old.get("at")) if isinstance(old, dict) else None
        if old_at is not None and at - old_at < ALERT_EVERY:
            report["alert"] = old
        else:
            report["alert"] = {
                "id": f"disk_low:{iso(at)}",
                "at": iso(at),
                "summary": alert_text(report),
            }
    if not dry_run:
        tmp = logs / f".{REPORT}.{os.getpid()}"
        tmp.write_text(json.dumps(report, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, logs / REPORT)
    return report


def alert_text(report: dict) -> str:
    text = f"清理後磁碟仍不足：{free_text(report['after'])}"
    text += f"；{largest_text(report['largest'])}"
    if listed := listed_text(report):
        text += f"；要人決定的：{listed}"
    return text


def removed(report: dict) -> int:
    return sum(str(s).startswith("removed:") for s in report.get("steps") or [])


# --- commands --------------------------------------------------------------------------


def patrol(logs: Path) -> None:
    line = f"磁碟：{free_text(measure(logs, PATROL_TIMEOUT))}"
    last = last_report(logs)
    at = epoch(last.get("at"))
    if at is None:
        print(f"{line}；還沒有自動清理的紀錄")
        return
    when = datetime.fromtimestamp(at, TAIPEI).strftime("%m-%d %H:%M")
    skipped = [s for s in last.get("steps") or [] if str(s).startswith("skipped:")]
    print(
        f"{line}；上次清理 台北 {when}，刪 {removed(last)} 項"
        + (f"，沒清：{'；'.join(skipped)}" if skipped else "")
    )
    if listed := listed_text(last):
        print(f"  只列不刪（那時的大小）：{listed}")


def tick(logs: Path, names: str, owners: dict[int, str] | None, problem: str) -> None:
    if quiet(now()):
        return
    with locked(logs) as mine:
        if not mine:
            return
        # Read inside the lock: a run that just ended counts.
        last = last_report(logs)
        if not due(now(), True, last):
            return
        free = measure(logs)
        reason = due(now(), is_low(free), last)
        if not reason:
            return
        report = clean(logs, reason, names, owners, problem, free)
    print(
        f"reason={reason} removed={removed(report)} alert={int(bool(report['alert']))} "
        f"{free_text(report['after'])}"
    )


def shortage(free: dict, needs: dict) -> str:
    """What NEEDS ({"host"/"docker": bytes}) lacks in FREE; "" when nothing known does."""
    parts = []
    for key, name in (("host", "主機"), ("docker", "Docker ")):
        have, want = free[key]["free"], needs.get(key)
        if want is not None and have is not None and have < want:
            parts.append(
                f"{name}可用 {have / GB:.1f} GB，要 {want / GB:.1f} GB，"
                f"還差 {(want - have) / GB:.1f} GB"
            )
    return "；".join(parts)


def need(
    logs: Path,
    names: str,
    owners: dict[int, str] | None,
    problem: str,
    copy_of: str,
    to: str,
) -> int:
    free = measure(logs)
    if copy_of:
        key = "docker" if to == "volume" else "host"
        try:
            needs = {key: copy_need(copy_of)}
        except Unread as e:
            print(f"量不到副本要多少空間，不做：{e}")
            return 1
        if free[key]["free"] is None:
            print(f"量不到可用空間，不做：{free[key]['why']}")
            return 1
    else:
        needs = floors()

    def wanted() -> bool:
        """Clean first: too little, or a dispatch below a limit not cleaned for lately."""
        if shortage(free, needs):
            return True
        last_at = epoch(last_report(logs).get("at")) or 0
        return not copy_of and is_low(free) and not 0 <= now() - last_at < RETRY

    if not wanted():
        print(f"磁碟：{free_text(free)}")
        return 0
    note, largest = "", []
    if quiet(now()):
        note = "（現在是不清理的時段，沒有清）"
    else:
        until = time.monotonic() + LOCK_WAIT
        while True:
            with locked(logs) as mine:
                if mine:
                    # Again: the cleanup waited for may have made the room.
                    free = measure(logs)
                    if wanted():
                        short = bool(shortage(free, needs))
                        report = clean(
                            logs, "need", names, owners, problem, free, short=short
                        )
                        largest = report["largest"]
                        note = f"（已清理，刪 {removed(report)} 項）"
                    break
            if time.monotonic() > until:
                note = "（另一次清理還沒跑完，沒有清）"
                break
            time.sleep(1)
        free = measure(logs)
    short = shortage(free, needs)
    if copy_of and free[key]["free"] is None:
        short = f"清理後量不到可用空間（{free[key]['why']}）"
    if not short:
        print(f"磁碟：{free_text(free)}{note}")
        return 0
    if not largest:
        with contextlib.suppress(Unread):
            largest = usage(names)[:5]
    print(f"磁碟空間不夠{note}：{short}；{largest_text(largest)}")
    return 1


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", newline="\n")
    parser = argparse.ArgumentParser(prog="disk_guard.py")
    parser.add_argument("command", choices=("patrol", "tick", "run", "need"))
    parser.add_argument("logs", type=Path)
    parser.add_argument("--names", default="")
    parser.add_argument("--owners", type=owners_of, default="?")
    parser.add_argument("--problem", default="")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--copy-of", default="")
    parser.add_argument("--to", choices=("volume", "host"), default="volume")
    args = parser.parse_args(argv)
    try:
        return run(args)
    except Exception as e:  # noqa: BLE001 - Python's own exit 1 would read as a refusal
        print(f"disk_guard.py 失敗：{type(e).__name__}：{e}", file=sys.stderr)
        return 2


def run(args: argparse.Namespace) -> int:
    if args.command == "patrol":
        try:
            patrol(args.logs)
        except Exception as e:  # noqa: BLE001 - patrol goes on whatever went wrong
            print(f"磁碟：讀不到（{type(e).__name__}：{e}）")
        return 0
    if args.command == "tick":
        tick(args.logs, args.names, args.owners, args.problem)
        return 0
    if args.command == "need":
        return need(
            args.logs, args.names, args.owners, args.problem, args.copy_of, args.to
        )
    if args.dry_run:
        report = clean(
            args.logs,
            "manual",
            args.names,
            args.owners,
            args.problem,
            measure(args.logs),
            True,
        )
    else:
        if quiet(now()):
            print(
                "現在是不清理的時段（workflow.json disk_guard.quiet）", file=sys.stderr
            )
            return 3
        with locked(args.logs) as mine:
            if not mine:
                print("另一次清理正在跑", file=sys.stderr)
                return 3
            report = clean(
                args.logs,
                "manual",
                args.names,
                args.owners,
                args.problem,
                measure(args.logs),
            )
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
