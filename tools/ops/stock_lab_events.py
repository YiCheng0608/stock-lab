"""stock-lab's event source for the event monitor (#1460, parent #1432; docs/ops/MONITOR.md
「專案的事件來源」).

tools/ops/workflow.json ``event_sources`` names this module; event_queue.py loads it and
calls the two functions of its event source interface (event_queue.py, 「事件來源」):

  events(logs, origin, now)  the scheduler's daily and news job logs (job_events) and
                             the watchdog's gh refused by GitHub (watchdog_events)
  status(logs)               the end line of the newest daily and news log and the last
                             watchdog line (job_tails), under the STATUS keys

LOGS is the directory of the job logs (<data>/logs): daily-YYYYMMDD.log, news-…, the
.log.gz job.py leaves of one older than 7 days (#1440), and watchdog.log. Moved here from
event_queue.py unchanged: the event ids, kinds, refs, summaries and tiers and the
monitor-state.json ``jobs`` lines are what they were.
"""

from __future__ import annotations

import gzip
import re
import zlib
from pathlib import Path

import event_queue as eq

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


def events(logs: Path, origin: float, now: float) -> list[dict]:
    return job_events(logs, origin) + watchdog_events(logs, origin)


def status(logs: Path) -> dict:
    return job_tails(logs)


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
