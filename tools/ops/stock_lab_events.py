"""stock-lab's event source for the event monitor (#1460, parent #1432; docs/ops/MONITOR.md
「專案的事件來源」).

tools/ops/workflow.json ``event_sources`` names this module; event_queue.py loads it and
calls the functions of its event source interface (event_queue.py, 「project event
sources」):

  events(logs, origin, now)  the scheduler's daily and news job logs (job_events) and
                             the watchdog's gh refused by GitHub (watchdog_events)
  status(logs)               the end line of the newest daily and news log and the last
                             watchdog line (job_tails), under the STATUS keys
  replay_tier(event, memo)   wake_replay.py's tier of a stored job_end event (#1509)
  HOST_PROGRAMS              ("docker",): what the host runner reads the logs with (#1514)
  calls()                    this poll's docker calls: (name, seconds, result) each (#1613)

LOGS is the directory of the job logs (<data>/logs): daily-YYYYMMDD.log, news-…, the
.log.gz job.py leaves of one older than 7 days (#1440), and watchdog.log. Moved here from
event_queue.py unchanged: the event ids, kinds, refs, summaries and tiers and the
monitor-state.json ``jobs`` lines are what they were.

Where the logs are (#1509): in the scheduler container, where serve runs the monitor, LOGS
is the volume's /data/logs. The host runner (monitor_runner.sh, MONITOR_RUNNER=launchd) has
no such directory: the logs stay in the volume, and this module runs itself in the
scheduler container (`docker exec … stock_lab_events.py read /data/logs ORIGIN NOW`), which
prints the events and status lines as one JSON object; the logs are not copied out (a
daily log is about 6.5 MB). Every docker call ends within DOCKER_TIMEOUT. docker missing,
not answering, no scheduler container, a timeout, or a container of an older version
(no read entry, or an answer of another shape) raise: event_queue.py then logs
source_failed with the reason and the poll goes on without this source.

  stock_lab_events.py read LOGS ORIGIN NOW   {"format": 1, "events": [...], "status": {...}}
Test hooks: STOCK_EVENTS_DOCKER_TIMEOUT (seconds), STOCK_EVENTS_DOCKER (the docker program,
default docker on PATH).
"""

from __future__ import annotations

import gzip
import json
import os
import re
import subprocess
import sys
import time
import zlib
from pathlib import Path

if __name__ == "__main__":  # read, in the container: event_queue.py is beside this file
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import event_queue as eq  # noqa: E402

JOB_FILES = 2  # newest log files read per job
END_LINE = re.compile(r"^===== (\S+) end (.*)$")
# watchdog.sh's line for a gh call GitHub refused (#337): "<UTC> gh_auth_failed exit=…
# date=<Taipei day> | …"
GH_AUTH_LINE = re.compile(r"^(\S+) gh_auth_failed .*?\bdate=(\d{4}-\d{2}-\d{2})")
WATCHDOG_LOG = "watchdog.log"
# (key in monitor-state.json jobs, label patrol.sh prints), in order.
STATUS = (
    ("daily", "排程 daily"),
    ("news", "排程 news"),
    ("watchdog", "看門狗"),
)


# Where the logs are when the monitor is not in the scheduler container (#1509).
HOST_RUNNERS = ("launchd",)
# What a host runner needs on its PATH for container_read (#1514): monitor_runner.sh install
# and trial refuse without it, and put its directory into the agent's PATH.
HOST_PROGRAMS = ("docker",)
SERVICE = "scheduler"  # docker-compose.yml's service that runs serve, and the monitor
CONTAINER_LOGS = "/data/logs"
CONTAINER_SCRIPT = "/app/tools/ops/stock_lab_events.py"
READ_FORMAT = 1
DOCKER_TIMEOUT = 30.0
# This poll's answer from the container: status() follows events() in one poll.
_read: dict = {}
# This poll's docker calls (#1613): (name, seconds, result), result ok, timeout or exit<N>
# (missing: docker could not be run); event_queue.py record prints them for monitor.sh's
# calls line (docs/ops/MONITOR.md 每輪的呼叫耗時).
_calls: list[tuple[str, float, str]] = []


def calls() -> list[tuple[str, float, str]]:
    """This poll's docker calls, in order (none where the logs are read here)."""
    return list(_calls)


def events(logs: Path, origin: float, now: float) -> list[dict]:
    if _in_container_only():
        found, lines = container_read(origin, now)
        _read["status"] = lines
        return found
    return job_events(logs, origin) + watchdog_events(logs, origin)


def status(logs: Path) -> dict:
    if _in_container_only():
        if "status" not in _read:
            _read["status"] = container_read(0, 0)[1]
        return _read["status"]
    return job_tails(logs)


def _in_container_only() -> bool:
    """The runner says the logs are not here (monitor.sh --runner, MONITOR_RUNNER)."""
    return os.environ.get("MONITOR_RUNNER") in HOST_RUNNERS


def _timeout() -> float:
    try:
        value = float(os.environ.get("STOCK_EVENTS_DOCKER_TIMEOUT") or DOCKER_TIMEOUT)
    except ValueError:
        value = DOCKER_TIMEOUT
    return value if value > 0 else DOCKER_TIMEOUT


def _docker(*args: str) -> str:
    """stdout of one docker call within _timeout(); RuntimeError with the reason."""
    limit = _timeout()
    started = time.monotonic()

    def note(result: str) -> None:
        _calls.append((f"docker_{args[0]}", time.monotonic() - started, result))

    try:
        done = subprocess.run(
            [os.environ.get("STOCK_EVENTS_DOCKER") or "docker", *args],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=limit,
        )
    except FileNotFoundError:
        note("missing")
        raise RuntimeError("docker 找不到（沒裝或不在 PATH）") from None
    except subprocess.TimeoutExpired:
        note("timeout")
        raise RuntimeError(f"docker {args[0]} 逾時（{limit:g} 秒）") from None
    except OSError as e:
        note("missing")
        raise RuntimeError(f"docker 無法執行：{e}") from None
    note("ok" if done.returncode == 0 else f"exit{done.returncode}")
    if done.returncode != 0:
        err = [
            x.strip()
            for x in done.stderr.decode("utf-8", errors="replace").splitlines()
            if x.strip()
        ]
        tail = err[-1] if err else "沒有訊息"
        raise RuntimeError(
            f"docker {args[0]} 失敗（exit {done.returncode}）：{eq.one_line(tail, 120)}"
        )
    return done.stdout.decode("utf-8", errors="replace")


def _container() -> str:
    """The running scheduler container of the production compose project."""
    project = os.environ.get("STOCK_COMPOSE_PROJECT") or eq.WORKFLOW.get(
        "compose_project"
    )
    if not project:
        raise RuntimeError(
            "找不到正式 compose project（workflow.json compose_project）"
        )
    out = _docker(
        "ps",
        "--filter",
        f"label=com.docker.compose.project={project}",
        "--filter",
        f"label=com.docker.compose.service={SERVICE}",
        # Not a one-off `compose run scheduler …` (deploy.sh does the same, #342).
        "--filter",
        "label=com.docker.compose.oneoff=False",
        "--format",
        "{{.ID}}",
    )
    ids = out.split()
    if not ids:
        raise RuntimeError(f"容器不在（compose project {project} 的 {SERVICE} 沒在跑）")
    return ids[0]


def container_read(origin: float, now: float) -> tuple[list[dict], dict]:
    """(events, status lines) read in the scheduler container by its own copy of this
    module (read below); RuntimeError when it cannot be had."""
    out = _docker(
        "exec",
        _container(),
        "python",
        "-X",
        "utf8",
        CONTAINER_SCRIPT,
        "read",
        CONTAINER_LOGS,
        repr(float(origin)),
        repr(float(now)),
    )
    try:
        doc = json.loads(out)
    except ValueError:
        doc = None
    if (
        not isinstance(doc, dict)
        or doc.get("format") != READ_FORMAT
        or not isinstance(doc.get("events"), list)
        or not isinstance(doc.get("status"), dict)
    ):
        shown = eq.one_line(out, 80) if out.strip() else "沒有輸出"
        raise RuntimeError(
            f"容器裡的 {Path(CONTAINER_SCRIPT).name} 是舊版或回的格式不對（{shown}）"
        )
    return doc["events"], doc["status"]


def read(logs: Path, origin: float, now: float) -> dict:
    """What container_read asks for: the events and status lines of LOGS, read here."""
    return {
        "format": READ_FORMAT,
        "events": job_events(logs, origin) + watchdog_events(logs, origin),
        "status": job_tails(logs),
    }


def _fields(rest: str) -> dict:
    return dict(p.split("=", 1) for p in rest.split() if "=" in p)


def _job_logs(logs: Path, job: str) -> list[Path]:
    """The logs of JOB, oldest first: <job>-YYYYMMDD.log and the .log.gz job.py leaves of
    one older than 7 days (#1440)."""
    files = [*logs.glob(f"{job}-*.log"), *logs.glob(f"{job}-*.log.gz")]
    return sorted(files, key=lambda p: p.name.removesuffix(".gz"))


def _read_log(path: Path) -> str:
    """A job log, gzipped or not; OSError, EOFError (cut short) or zlib.error (damaged)
    when it cannot be read."""
    if path.name.endswith(".gz"):
        with gzip.open(path, "rb") as stream:
            return stream.read().decode("utf-8", errors="replace")
    return path.read_text(encoding="utf-8", errors="replace")


def job_events(logs: Path, origin: float) -> list[dict]:
    """daily: every end line (a success is batch, a failure urgent). news: an end line
    whose news or news-llm part failed; batch when the end line before it (in the files
    read) failed the same way, (exit not 0, news_llm_exit) alike, else now: a new
    failure is looked at once (#711 決定 6880209185, review 6880734119)."""
    out = []
    for job in ("daily", "news"):
        before = None  # the failure of the end line before, None when it did not fail
        for path in _job_logs(logs, job)[-JOB_FILES:]:
            # The .log name for a gzipped one too: the event id stays what it was (#1440).
            name = path.name.removesuffix(".gz")
            try:
                text = _read_log(path)
            except (OSError, EOFError, zlib.error):
                continue
            for line in text.splitlines():
                m = END_LINE.match(line.strip())
                if not m:
                    continue
                fields = _fields(m.group(2))
                failed = fields.get("exit") != "0" or fields.get("news_llm_exit") in (
                    "1",
                    "wrapper_error",
                )
                kind = (fields.get("exit") != "0", fields.get("news_llm_exit"))
                kind = kind if failed else None
                repeated, before = kind is not None and kind == before, kind
                if (eq.epoch(m.group(1)) or 0) < origin or (
                    job == "news" and not failed
                ):
                    continue
                if job == "daily":
                    tier = eq.URGENT if failed else eq.BATCH
                else:
                    tier = eq.BATCH if repeated else eq.NOW
                out.append(
                    eq.make_event(
                        f"job:{name}:{m.group(1)}",
                        "job_end",
                        job,
                        f"{name} 結束 {m.group(2)}",
                        "",
                        at=m.group(1),
                        tier=tier,
                    )
                )
    return out


def watchdog_events(logs: Path, origin: float) -> list[dict]:
    """The watchdog's gh call GitHub refused: the gh_auth event of that Taipei day, the
    id the monitor's own refused call has too (event_queue.gh_refused_events), so the
    day has one event whichever saw it first (#338, Issue comment 6477434381)."""
    out = []
    try:
        text = (logs / WATCHDOG_LOG).read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    for line in text.splitlines():
        m = GH_AUTH_LINE.match(line.strip())
        if not m or (eq.epoch(m.group(1)) or 0) < origin:
            continue
        out.append(
            eq.make_event(
                f"gh_auth:{m.group(2)}",
                "gh_auth",
                "gh 認證",
                f"看門狗的 gh 被 GitHub 拒絕（{m.group(1)}），無法在 #1 留言：{eq.GH_AUTH_ACTION}",
                "",
                at=m.group(1),
                tier=eq.URGENT,
            )
        )
    return out


# wake_replay.py (#1509, moved from it): a news failure is a repeat when the news run
# NEWS_EVERY before it (the job runs every two hours), NEWS_SLACK of slack, failed the
# same way. The success lines are not in the queue, so this stands in for job_events'
# "the end line before it".
NEWS_EVERY = 2 * 3600
NEWS_SLACK = 600


def replay_tier(event: dict, memo: dict) -> str | None:
    """The tier job_events gives a stored job_end event, from what the queue line holds:
    daily by its exit; news batch when a news failure of the same kind (exit not 0,
    news_llm_exit) was 2 hours (10 minutes of slack) or less before it, else now. None
    for any other kind. MEMO keeps the news failures seen, in queue order."""
    if event.get("kind") != "job_end":
        return None
    summary = event.get("summary") or ""
    if event.get("ref") == "daily":
        return eq.BATCH if re.search(r"\bexit=0\b", summary) else eq.URGENT
    at = eq.epoch(event.get("at")) or eq.epoch(event.get("detected_at")) or 0
    fields = _fields(summary.split(" 結束 ", 1)[-1])
    how = (fields.get("exit") != "0", fields.get("news_llm_exit"))
    failed = memo.setdefault("news_failed", [])
    repeated = any(
        0 < at - x <= NEWS_EVERY + NEWS_SLACK and h == how for x, h in failed
    )
    failed.append((at, how))
    return eq.BATCH if repeated else eq.NOW


def job_tails(logs: Path) -> dict:
    """The end line of the newest daily and news log and the last watchdog line: what
    patrol.sh printed from the logs, which the coordinator no longer reads (in the
    container they are in the volume, #338)."""
    out = {}
    for job in ("daily", "news"):
        files = _job_logs(logs, job)
        if not files:
            out[job] = "沒有日誌"
            continue
        try:
            text = _read_log(files[-1])
        except (OSError, EOFError, zlib.error):
            text = ""
        ends = [x.strip() for x in text.splitlines() if END_LINE.match(x.strip())]
        out[job] = f"{files[-1].name} " + (
            ends[-1] if ends else "（沒有結束列，可能執行中或中斷）"
        )
    try:
        text = (logs / WATCHDOG_LOG).read_text(encoding="utf-8", errors="replace")
        out["watchdog"] = (text.splitlines() or ["沒有日誌"])[-1].strip()
    except OSError:
        out["watchdog"] = "沒有日誌"
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 4 or argv[0] != "read":
        print("usage: stock_lab_events.py read LOGS ORIGIN NOW", file=sys.stderr)
        return 64
    sys.stdout.reconfigure(newline="\n")
    doc = read(Path(argv[1]), float(argv[2]), float(argv[3]))
    print(json.dumps(doc, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
