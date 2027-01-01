"""The daily process check (#1762; docs/ops/MONITOR.md 流程健檢): fixed limits, no LLM.

  process_health.py tick LOGS [--orca EXE]   the resident monitor's call (monitor.sh, every 10
                                             minutes): checks once a day after ``daily_at``
                                             and prints one line when it did
  process_health.py run LOGS [--orca EXE]    checks now and prints every result; writes nothing

Each check compares one number with its limit in tools/ops/workflow.json ``process_health``
(docs/ops/WORKFLOW_CONFIG.md); one whose limit is null does not run. Its state is
``ok``, ``over`` (the number is above the limit) or ``unread``: what cannot be read is said to
be so, never taken as fine nor as over.

  waiting           commitments open over the limit in hours, counted from the first one
                    they replaced, with no --wait-reason and no --after still to happen; and
                    those past due that long
  coordinators      coordinator sessions running at once on this host: the heartbeat's, the
                    retired ones, and any other that marked events done. One that has written
                    its handoff marker and is not retired yet is being replaced: not counted
  restored_tabs     tabs Orca opened again by itself in one minute, the most in 24 hours
  disk              the numbers below disk_guard's limits in its last report, which is
                    unread when older than DISK_AGE; the limits themselves are disk_guard's
  ci_minutes        median minutes of the PR CI runs that passed, 24 hours
  ci_cancelled      PR CI runs cancelled, 24 hours
  handoffs          coordinator sessions retired, 24 hours
  schedule_overlap  Orca automations that start in the hours of the scheduled jobs
                    (commitments.AVOID): those that repeat, by their hours and minutes, and
                    those that run once, at a set time. One an event may start is unread, with
                    a time of its own or without

Outside calls a day: gh 1 (the newest 100 PR runs of ci.yml), orca 1 (automations list), ps 1.

A daily check appends a line to <LOGS>/process-health.jsonl: {"at", "day", "results":
[{"check", "state", "value", "limit", "text", "items"}], "told", "alert"}. ``alert`` is what
event_queue.py makes the day's one process_health event of: there is one when something is
over or unread that was not told in the last TELL_AGAIN days, or the weekly check
(process_health_weekly.py) is due. ``told`` is what the alert was about.
Test hook: PROCESS_HEALTH_NOW (epoch seconds).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import statistics
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import commitments
import workflow_config

TAIPEI = timezone(timedelta(hours=8))
HOUR = 3600
DAY = 24 * HOUR
HISTORY = "process-health.jsonl"
WEEKLY = "process-health-weekly.jsonl"  # process_health_weekly.py's, one line a run
DISK_AGE = 26 * HOUR  # disk_guard cleans, and reports, once a day
TELL_AGAIN = 7 * DAY
WEEKLY_EVERY = 7 * DAY
FEW_RUNS = 5  # a median of fewer runs says nothing
CALL_TIMEOUT = 60.0
CI_WORKFLOW = "ci.yml"
ORCA_LOG = "Library/Application Support/orca/logs/daemon.log"


class Unread(Exception):
    """Something could not be read; str() is the reason."""


def now() -> float:
    return float(os.environ.get("PROCESS_HEALTH_NOW") or time.time())


def iso(at: float) -> str:
    return datetime.fromtimestamp(int(at), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch(text) -> float | None:
    try:
        at = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        return None
    return at.timestamp() if at.tzinfo else None


def taipei(at: float) -> datetime:
    return datetime.fromtimestamp(at, TAIPEI)


def call(*args: str, **env: str) -> str:
    """stdout of one command; Unread with the reason. The reason never quotes ps, whose
    output has the environment of other processes."""
    what = " ".join(args[:2])
    try:
        done = subprocess.run(
            args,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=CALL_TIMEOUT,
            env={**os.environ, **env},
        )
    except subprocess.TimeoutExpired:
        raise Unread(f"{what} 逾時（{CALL_TIMEOUT:g} 秒）") from None
    except OSError as e:
        raise Unread(f"{args[0]} 無法執行（{e.strerror or e}）") from None
    if done.returncode != 0:
        err = done.stderr.decode("utf-8", errors="replace").split("\n")
        tail = next((x.strip() for x in reversed(err) if x.strip()), "沒有訊息")
        raise Unread(f"{what} 失敗（exit {done.returncode}）：{tail[:120]}")
    return done.stdout.decode("utf-8", errors="replace")


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError as e:
        raise Unread(f"讀不到 {path.name}（{e.strerror or e}）") from None


def json_lines(text: str) -> list[dict]:
    """The objects of a JSON Lines text; a line cut off or not an object is left out."""
    out = []
    for line in text.split("\n"):
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            out.append(item)
    return out


def rows_of(path: Path) -> list[dict]:
    """The lines of a file that may not be there yet. One cut off inside a character (a full
    disk) is left out like any other."""
    return json_lines(read_text(path)) if path.is_file() else []


# --- the checks ------------------------------------------------------------------------
# Each takes (Inputs, limit) and returns (value, text, items): over when value > limit;
# items, when there are any, are told one by one (a new one is news while an old one lasts).


class Inputs:
    def __init__(self, logs: Path, at: float, orca: str) -> None:
        self.logs, self.at, self.orca = logs, at, orca
        config = os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"
        self.sessions = Path(config) / "sessions"
        self.orca_log = Path.home() / ORCA_LOG
        self._runs: list[dict] | Unread | None = None

    def runs(self) -> list[dict]:
        """The PR runs of CI created in the last day, read once for both CI checks."""
        if self._runs is None:
            try:
                self._runs = read_runs(self.at)
            except Unread as e:
                self._runs = e
        if isinstance(self._runs, Unread):
            raise self._runs
        return self._runs


def read_runs(at: float) -> list[dict]:
    path = f"repos/{workflow_config.repo()}/actions/workflows/{CI_WORKFLOW}/runs"
    query = f"event=pull_request&per_page=100&created=>={iso(at - DAY)}"
    try:
        return json.loads(call("gh", "api", f"{path}?{query}"))["workflow_runs"]
    except (ValueError, KeyError, TypeError):
        raise Unread("gh api 的 CI 清單讀不懂") from None


def waited_since(c: dict, added: dict[str, list[dict]]) -> float:
    """When the wait of C began: the first commitment it took the place of."""
    first, todo, seen = commitments._epoch(c["at"]), [c], {c["id"]}
    while todo:
        for cid in commitments.strings(todo.pop(), "replaces"):
            if cid not in seen:
                seen.add(cid)
                olds = added.get(cid, [])
                todo += olds
                first = min([first, *(commitments._epoch(o["at"]) for o in olds)])
    return first


def unreasoned_waits(logs: Path, at: float, hours: float) -> list[tuple[float, dict]]:
    """(hours waited, commitment) of what waits too long with no reason, longest first."""
    if not (logs / commitments.FILE).is_file():
        raise Unread(f"沒有 {commitments.FILE}")
    try:
        records, bad = commitments.read(str(logs))
        if bad:
            raise Unread(f"{commitments.FILE} 第 {bad[0]} 列讀不懂")
        book = commitments.Book(records)
        found = []
        for c in book.open:
            waited = (at - waited_since(c, book.added)) / HOUR
            due = c.get("due") and commitments._epoch(c["due"])
            late = (at - due) / HOUR if due else 0
            # holds: None when GitHub would have to be asked; then it may still be waited for.
            after = commitments.strings(c, "after")
            pending = any(book.holds(ref) is not True for ref in after)
            if late > hours or (
                waited > hours and not c.get("wait_reason") and not pending
            ):
                found.append((waited, c))
    except (OSError, KeyError, TypeError, ValueError) as e:
        raise Unread(f"{commitments.FILE} 讀不懂（{type(e).__name__}）") from None
    return sorted(found, key=lambda x: -x[0])


def waiting(x: Inputs, limit: float):
    found = unreasoned_waits(x.logs, x.at, limit)
    longest = max((h for h, _ in found), default=0)
    text = f"等超過 {limit} 小時而沒寫合格理由（或逾期這麼久）的 {len(found)} 則"
    if found:
        text += "：" + "、".join(
            f"#{c.get('issue')}（{c['id']}，{h / 24:.1f} 天）" for h, c in found[:8]
        )
    return longest, text, [f"#{c.get('issue')}" for _, c in found]


def running_sessions(folder: Path) -> set[str]:
    """The sessions Claude Code runs on this host: its <config>/sessions/<pid>.json, when a
    process with that pid and that start (procStart) is there."""
    files = {}
    for path in folder.glob("*.json"):
        try:
            doc = json.loads(path.read_text("utf-8"))
            if path.stem.isdigit() and isinstance(doc["sessionId"], str):
                files[path.stem] = (doc["sessionId"], doc["procStart"].split())
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    if not files:
        raise Unread(f"{folder} 沒有執行中的 session 檔")
    # Every process: ps -p fails when one of the pids has ended.
    out = call("ps", "-axo", "pid=,lstart=", LC_ALL="C", TZ="UTC")
    alive = {
        p: rest.split()
        for p, _, rest in (r.strip().partition(" ") for r in out.splitlines())
    }
    return {
        session for pid, (session, start) in files.items() if alive.get(pid) == start
    }


def ids_of(path: Path, required: bool) -> set[str]:
    return {
        r["session_id"]
        for r in (json_lines(read_text(path)) if required else rows_of(path))
        if isinstance(r.get("session_id"), str)
    }


def coordinators(x: Inputs, limit: float):
    beat = next(iter(json_lines(read_text(x.logs / "coordinator-heartbeat.json"))), {})
    current = beat.get("session_id")
    if not isinstance(current, str):
        raise Unread("coordinator-heartbeat.json 沒有 session_id")
    retired = ids_of(x.logs / "retired-coordinators.jsonl", True) - {current}
    known = {current} | retired | ids_of(x.logs / "events-done.jsonl", False)
    leaving = {s for s in known - retired if (x.logs / f"handoff-{s}.json").exists()}
    live = (running_sessions(x.sessions) & known) - (leaving - {current})
    text = f"同時在跑的統籌 {len(live)} 個"
    if len(live) > limit:
        text += "：" + "、".join(
            s[:8]
            + ("（現任）" if s == current else "（已退役）" if s in retired else "")
            for s in sorted(live)
        )
    return len(live), text, []


def restored_tabs(x: Inputs, limit: float):
    minutes: dict[str, int] = {}
    seen = False
    for row in json_lines(read_text(x.orca_log)):
        at = epoch(row.get("ts"))
        if at is None or at > x.at:
            continue
        seen = True
        if at >= x.at - DAY and row.get("declaredIntent") == "automatic-restore":
            minute = f"{taipei(at):%m-%d %H:%M}"
            minutes[minute] = minutes.get(minute, 0) + 1
    if not seen:
        raise Unread("Orca 的 daemon.log 沒有看得懂的列")
    if not minutes:
        return 0, "24 小時內 Orca 沒有自己重開分頁", []
    minute, most = max(minutes.items(), key=lambda m: m[1])
    return most, f"Orca 一次自己重開 {most} 個分頁（台北 {minute}）", []


def disk(x: Inputs, limit: float):
    try:
        report = json.loads(read_text(x.logs / "disk-guard.json"))
        at, after = epoch(report["at"]), report["after"]
        rows = [("主機", after["host"]), ("Docker", after["docker"])]
        parts = [(n, r["free"], r["min_gb"]) for n, r in rows]
        bad = [n for n, free, _ in parts if free is None]
        low = [
            (n, f / 10**9, m) for n, f, m in parts if f is not None and f < m * 10**9
        ]
    except (ValueError, KeyError, TypeError):
        raise Unread("disk-guard.json 讀不懂") from None
    if at is None or x.at - at > DISK_AGE:
        raise Unread("disk-guard.json 超過 26 小時沒更新（每日清理沒跑）")
    if bad and not low:
        raise Unread(f"上次清理量不到 {'、'.join(bad)} 的可用空間")
    text = "清理後磁碟都在門檻以上"
    if low:
        text = "清理後仍低於門檻：" + "、".join(
            f"{n} {free:.1f} GB（門檻 {least}）" for n, free, least in low
        )
        if bad:
            text += f"；{'、'.join(bad)} 的可用空間讀不到"
    return len(low), text, []


def ci_minutes(x: Inputs, limit: float):
    try:
        took = [
            (epoch(r["updated_at"]) - epoch(r["run_started_at"])) / 60
            for r in x.runs()
            if r["conclusion"] == "success"
        ]
    except (KeyError, TypeError):
        raise Unread("gh api 的 CI 清單讀不懂") from None
    if len(took) < FEW_RUNS:
        return 0, f"PR CI 24 小時只有 {len(took)} 次通過，不到 {FEW_RUNS} 次不判", []
    median = round(statistics.median(took), 1)
    return median, f"PR CI 中位數 {median} 分（{len(took)} 次通過）", []


def ci_cancelled(x: Inputs, limit: float):
    runs = x.runs()
    n = sum(isinstance(r, dict) and r.get("conclusion") == "cancelled" for r in runs)
    more = "，只看最新 100 次" if len(runs) >= 100 else ""
    return n, f"PR CI 被取消 {n} 次（共 {len(runs)} 次{more}）", []


def handoffs(x: Inputs, limit: float):
    rows = json_lines(read_text(x.logs / "retired-coordinators.jsonl"))
    times = [epoch(r.get("retired_at")) for r in rows]
    n = sum(t is not None and x.at - DAY < t <= x.at for t in times)
    return n, f"24 小時換手 {n} 次", []


def cron_values(field: str, top: int) -> list[int]:
    """The numbers 0 to ``top`` a cron field stands for; ValueError when it is not a list of
    numbers, ranges and ``*``, the last two with a step or without."""
    out: set[int] = set()
    for part in field.split(","):
        m = re.fullmatch(r"(?:\*|(\d+)-(\d+))(?:/(\d+))?|(\d+)", part, re.ASCII)
        if not m:
            raise ValueError(part)
        first, last, step, one = m.groups()
        low, high = int(first or one or 0), int(last or one or top)
        if not low <= high <= top:
            raise ValueError(part)
        out.update(range(low, high + 1, int(step or 1)))  # a step of 0 is a ValueError
    return sorted(out)


def rrule_minutes(rule: str) -> list[int] | None:
    """The minutes of a day an automation starts at: an RRULE's BYHOUR with BYMINUTE, every
    hour's BYMINUTE when it is FREQ=HOURLY with nothing else, or the first two fields of a
    five-field cron. Its days are not looked at. None when the rule is none of them."""
    parts = dict(p.split("=", 1) for p in rule.split(";") if "=" in p)
    cron = rule.split()
    try:
        if not parts and len(cron) == 5:
            minutes, hours = cron_values(cron[0], 59), cron_values(cron[1], 23)
            return [60 * h + m for h in hours for m in minutes]
        if parts.keys() == {"FREQ", "BYMINUTE"} and parts["FREQ"] == "HOURLY":
            minutes = [int(m) for m in parts["BYMINUTE"].split(",")]
            if not all(0 <= m <= 59 for m in minutes):
                return None
            return [60 * h + m for h in range(24) for m in minutes]
        hours = [int(h) for h in parts["BYHOUR"].split(",")]
        return [60 * h + int(m) for h in hours for m in parts["BYMINUTE"].split(",")]
    except (KeyError, ValueError):
        return None


def once_at(once) -> datetime | None:
    """When an automation that runs once does, in Taipei time; None when it has no time. Orca
    writes ``by`` as epoch milliseconds: 13 digits, from 2001 to 2286. Seconds have 10."""
    by = once.get("by") if isinstance(once, dict) else None
    if type(by) is not int or not 10**12 <= by < 10**13:  # a bool is an int too
        return None
    return taipei(by / 1000)


def schedule_overlap(x: Inputs, limit: float):
    if x.orca in ("", "none"):
        raise Unread("沒有 orca")
    try:
        doc = json.loads(call(x.orca, "automations", "list", "--json"))
        rows = [
            (a["name"], a["rrule"], a["timezone"], a.get("once"), a.get("on"))
            for a in doc["result"]["automations"]
            if a["enabled"]
        ]
    except (ValueError, KeyError, TypeError):
        raise Unread("orca automations list 的輸出讀不懂") from None
    hits, unknown = [], []
    for name, rule, zone, once, events in rows:
        if events:  # one of them may start it at any time
            unknown.append(name)
            continue
        at = None if rule else once_at(once)
        if at:  # a moment, whatever the zone
            day, starts = f"{at:%Y-%m-%d} ", [60 * at.hour + at.minute]
        else:
            day, starts = "", rrule_minutes(rule or "")
            if starts is None or zone != "Asia/Taipei":
                unknown.append(name)
                continue
        for start, end in commitments.AVOID:
            for m in starts:
                clock = f"{m // 60:02d}:{m % 60:02d}"
                if start <= clock < end:
                    hits.append((name, day + clock, start, end))
    if unknown and not hits:
        raise Unread(f"看不懂這些 Orca 排程的時間：{'、'.join(unknown)}")
    text = f"{len(rows)} 個 Orca 排程都不在正式排程的時段"
    if hits:
        text = "Orca 排程撞到正式排程的時段：" + "、".join(
            f"「{n}」{t}（{a}～{b}）" for n, t, a, b in hits
        )
    return len(hits), text, [n for n, *_ in hits]


# In the order they are told; the names are the keys of workflow.json process_health.limits.
CHECKS = {
    "waiting": waiting,
    "coordinators": coordinators,
    "restored_tabs": restored_tabs,
    "disk": disk,
    "ci_minutes": ci_minutes,
    "ci_cancelled": ci_cancelled,
    "handoffs": handoffs,
    "schedule_overlap": schedule_overlap,
}


def check_all(x: Inputs, limits: dict) -> list[dict]:
    out = []
    for name, check in CHECKS.items():
        limit = limits.get(name)
        if limit is None:
            continue
        row = {"check": name, "limit": limit, "value": None, "items": []}
        try:
            value, text, items = check(x, limit)
            row |= {"value": value, "text": text, "items": items}
            row["state"] = "over" if value > limit else "ok"
        except Unread as e:
            row |= {"state": "unread", "text": f"{name} 讀不到：{e}"}
        except Exception as e:  # noqa: BLE001 - one check's fault is not the others'
            row |= {"state": "unread", "text": f"{name} 讀不到（{type(e).__name__}）"}
        out.append(row)
    return out


# --- once a day --------------------------------------------------------------------------


def history(logs: Path) -> list[dict]:
    return rows_of(logs / HISTORY)


def weekly_due(logs: Path, at: float) -> bool:
    """No weekly check that finished in the last WEEKLY_EVERY (an hour less: the run asked
    for last week began after that day's check)."""
    rows = rows_of(logs / WEEKLY)
    done = [epoch(r.get("at")) for r in rows if r.get("type") == "run"]
    return not any(t is not None and at - t < WEEKLY_EVERY - HOUR for t in done)


def keys(row: dict) -> list[str]:
    if row["state"] == "ok":
        return []
    if row["state"] == "unread":
        return [f"{row['check']}:unread"]
    return [f"{row['check']}:{i}" for i in row["items"]] or [row["check"]]


def daily(logs: Path, at: float, orca: str, limits: dict) -> dict:
    results = check_all(Inputs(logs, at, orca), limits)
    told = {
        k
        for h in history(logs)
        if at - (epoch(h.get("at")) or 0) < TELL_AGAIN
        for k in h.get("told") or []
    }
    wrong = [r for r in results if r["state"] != "ok"]
    fresh = [r for r in wrong if set(keys(r)) - told]
    parts = [
        r["text"] + ("" if r["state"] == "unread" else f"，上限 {r['limit']}")
        for r in fresh
    ]
    if parts and len(wrong) > len(fresh):
        rest = "、".join(r["check"] for r in wrong if r not in fresh)
        parts.append(f"已經提過、還沒好：{rest}")
    if weekly_due(logs, at):
        parts.append("每週檢查到期，請跑 bash tools/ops/process_health.sh weekly")
    day = f"{taipei(at):%Y-%m-%d}"
    return {
        "at": iso(at),
        "day": day,
        "results": results,
        "told": [k for r in fresh for k in keys(r)],
        "alert": {"id": f"process_health:{day}", "summary": "；".join(parts)}
        if parts
        else None,
    }


def append(path: Path, row: dict) -> None:
    """One line at the end; a last line cut off by a crash is closed first. As
    commitments.append: a write that fails or stops half way (a full disk) is taken back
    before OSError is raised."""
    data = (json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8")
    with open(path, "a+b", buffering=0) as f:
        size = f.seek(0, os.SEEK_END)
        if size:
            f.seek(-1, os.SEEK_END)
            if f.read(1) != b"\n":
                data = b"\n" + data
        try:
            if f.write(data) != len(data):
                raise OSError(f"只寫進一部分：{path}")
        except OSError:
            f.truncate(size)
            raise


def due(logs: Path, at: float, daily_at: str) -> bool:
    local = taipei(at)
    days = [h.get("day") for h in history(logs)]
    return f"{local:%H:%M}" >= daily_at and f"{local:%Y-%m-%d}" not in days


def lines(row: dict) -> list[str]:
    names = {"ok": "正常", "over": "超過", "unread": "讀不到"}
    return [
        f"[{names[r['state']]}] {r['text']}（{r['check']}，上限 {r['limit']}）"
        for r in row["results"]
    ]


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", newline="\n")
    parser = argparse.ArgumentParser(prog="process_health.py")
    parser.add_argument("command", choices=("tick", "run"))
    parser.add_argument("logs", type=Path)
    parser.add_argument("--orca", default="orca")
    args = parser.parse_args(argv)
    settings = workflow_config.get("process_health")
    at = now()
    if args.command == "tick" and not due(args.logs, at, settings["daily_at"]):
        return 0
    row = daily(args.logs, at, args.orca, settings["limits"])
    if args.command == "run":
        print("\n".join(lines(row)))
        return 0
    append(args.logs / HISTORY, row)
    counts = {
        s: sum(r["state"] == s for r in row["results"])
        for s in ("ok", "over", "unread")
    }
    print(
        " ".join(f"{k}={v}" for k, v in counts.items())
        + f" alert={int(bool(row['alert']))}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
