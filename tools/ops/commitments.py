"""The coordinator's commitments file (Issue #534; docs/COORDINATOR.md 無人值守運作).

A 統籌承諾 (a promise to do something later: a check at a set time, a cleanup held back)
used to live in the comment and in a one-off timer of the session that made it; the timer
dies with the session, and a handover comment that forgot one lost it (#1 6672885313).
The file keeps it across sessions: commit.sh writes it, patrol.sh lists what is not kept
yet, and take_over.sh prints the same list to the new coordinator.

File: LOGS/commitments.jsonl (LOGS is <data>/logs), appended, one JSON object per line:
  {"type": "add", "id": "c<N>", "issue", "due", "text", "url", "at", "session_id"}
      a commitment. ``due`` is UTC ISO (2026-11-07T01:23:00Z) or null (no set time: kept
      when something happens, such as a merge). ``url`` is the 統籌承諾 comment on the
      Issue ``issue`` (taken from the url). ``id`` counts up from c1. ``weekend_ok`` (only
      when add would refuse it otherwise) is the reason a trading-day job is meant on a
      weekend (#1568). Written only when given (#1759; an older line has none of them):
        "after": ["#1736", "c712"]   waits for the Issue or PR to be closed or merged, for
                                     the commitment to be kept; all of them
        "needs": ["research-db"]     what it takes for itself while it runs (NEEDS, disk:<GB>)
        "wait_reason": "hardware"    why it cannot be done now (WAIT_REASONS)
        "replaces": ["c707"]         the commitments this line takes the place of: they are
                                     no longer open, and a wait for one is a wait for this
                                     one. One line, so both or neither is written.
  {"type": "done", "id", "at", "session_id", "url"}
      kept; ``url`` (or null) is the comment that says so.
A line that cannot be read is reported by ``list`` and skipped; it never hides the rest.
add and done hold LOGS/.commitments.lock while they read and append, so two adds never
take the same id; should one id still have two adds (a hand edit), both are listed and
``list`` says so. Times are UTC ISO; NOW is epoch seconds.

Subcommands:
  add LOGS NOW SESSION --due DUE --url URL --text TEXT [--after REFS] [--needs NEEDS]
      [--wait-reason R] [--replaces IDS] [--weekend-ok REASON]
      DUE is none or YYYY-MM-DDTHH:MM[:SS] followed by Z or +HH:MM/-HH:MM; URL is
      https://github.com/<owner>/<repo>/(issues|pull)/<n>#issuecomment-<id> (workflow.json's
      github_owner and github_repo, docs/ops/WORKFLOW_CONFIG.md).
      Prints the new id. Exit 64 on a bad argument (nothing written), and when DUE's
      Taipei date is a Saturday or Sunday and TEXT names a job that runs on weekdays only
      (TRADING_DAY_JOBS, #1568) without --weekend-ok. Exit 64 as well for what the
      section "What add refuses" below lists (#1759); every reason is printed, then one
      whole command that passes once its < > are filled in. On stderr after an add: each
      commitment it replaced, whole, and those in the same slot that need disk as well.
  done LOGS NOW SESSION ID [--url URL]
      ID and --url in any order. Exit 3 when ID was never added; an ID already kept is
      reported and exits 0.
Exit 2 for add and done when the lock stays held past 5 seconds (nothing written).
  list LOGS NOW
      "未兌現的承諾：N 則（已到期 M 則）", then one line per commitment not kept, the
      ones due first, by due time; those without a time last.
  patrol LOGS NOW
      The same first line, then only what is to be handled now (#1759): past due, due
      within 24 hours, or every --after of it holds; the others are one line with their
      number. stdin is patrol.sh's GraphQL answer (the open Issues and PRs), empty when
      GitHub was not read: a wait for a number is then not judged, and counted as such.
  ac LOGS ISSUE
      The AC rule of a closed Issue (#1275; uncovered_ac below), stdin the Issue as
      `gh issue view --json body` prints it: nothing and exit 0 when every AC line is
      ticked or has a commitment not kept yet that names it (AC-2, or a range such as
      AC-1～3, AC-1～AC-4, AC-1~3 that holds it; named_ac, #1675); else exit 5 and the
      AC not covered on one line ("AC-1、AC-3"). Exit 2 when the commitments file cannot be read
      (the reason on stderr; read only when an AC line is not ticked), 1 when stdin has no
      body. Nothing is written.
  wait-ac
      The AC that would keep an Issue open for days (#1759; waiting_ac below), stdin as for
      ac: exit 5 and, on one line, each AC not ticked that waits for days to pass and gives
      no 等待理由：; 0 when there is none; 1 when stdin has no body.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys
import time
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

# Beside this file: run as a script (tools/ops is sys.path[0]), imported by overview.py,
# or loaded by path from coordinator_json.py, which has put it in sys.modules first.
import workflow_config

FILE = "commitments.jsonl"
TAIPEI = timezone(timedelta(hours=8))
REPO_URL = workflow_config.repo_url()
URL_RE = re.compile(rf"^{re.escape(REPO_URL)}/(?:issues|pull)/(\d+)#issuecomment-\d+$")
DUE_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2}))?(Z|[+-]\d{2}:\d{2})$"
)
ID_RE = re.compile(r"^c([1-9]\d*)$")


def iso(epoch: float) -> str:
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_due(text: str) -> str | None:
    """UTC ISO of DUE; raises ValueError when it is not one of the accepted forms."""
    m = DUE_RE.match(text)
    if not m:
        raise ValueError(text)
    y, mo, d, h, mi, s, zone = m.groups()
    if zone == "Z":
        tz = timezone.utc
    else:
        sign = 1 if zone[0] == "+" else -1
        tz = timezone(sign * timedelta(hours=int(zone[1:3]), minutes=int(zone[4:6])))
    when = datetime(int(y), int(mo), int(d), int(h), int(mi), int(s or 0), tzinfo=tz)
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _epoch(stamp: str) -> int:
    return int(
        datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
        .replace(tzinfo=timezone.utc)
        .timestamp()
    )


def read(logs: str) -> tuple[list[dict], list[int]]:
    """The records in order, and the line numbers that could not be read."""
    path = os.path.join(logs, FILE)
    records: list[dict] = []
    bad: list[int] = []
    try:
        with open(path, "rb") as handle:
            raw = handle.read()
    except FileNotFoundError:
        return records, bad
    for number, line in enumerate(raw.split(b"\n"), start=1):
        if not line.strip():
            continue
        try:
            record = json.loads(line.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            bad.append(number)
            continue
        ok = isinstance(record, dict) and isinstance(record.get("id"), str)
        if ok and record.get("type") == "add":
            ok = isinstance(record.get("text"), str) and (
                record.get("due") is None
                or (isinstance(record["due"], str) and _valid_iso(record["due"]))
            )
        elif ok:
            ok = record.get("type") == "done"
        if ok:
            records.append(record)
        else:
            bad.append(number)
    return records, bad


def _valid_iso(stamp: str) -> bool:
    try:
        _epoch(stamp)
    except ValueError:
        return False
    return True


def state(records: list[dict]) -> tuple[dict[str, list[dict]], set[str]]:
    """Every add by id (more than one when two adds raced past the lock, or the file was
    edited by hand: all are kept and listed), and the ids no longer open: marked done, or
    replaced by a later add (#1759)."""
    added: dict[str, list[dict]] = {}
    kept: set[str] = set()
    for record in records:
        if record["type"] == "add":
            added.setdefault(record["id"], []).append(record)
            kept.update(strings(record, "replaces"))
        else:
            kept.add(record["id"])
    return added, kept


def strings(record: dict, key: str) -> list[str]:
    """A list field of an add (after, needs, replaces); [] on a line without it."""
    value = record.get(key)
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


LOCK_WAIT = 5.0
# A lock left by a writer that died: no add or done holds it for long.
LOCK_STALE = 60.0


@contextmanager
def locked(logs: str, name: str = FILE):
    """Hold LOGS/.commitments.lock (a directory: mkdir is atomic on every file system)
    while reading the next id and appending, so two adds never take the same id. Raises
    TimeoutError when another writer holds it past LOCK_WAIT. NAME is another file of LOGS
    kept the same way, with a lock of its own (close_notify.py, #1918)."""
    path = os.path.join(logs, f".{os.path.splitext(name)[0]}.lock")
    deadline = time.monotonic() + LOCK_WAIT
    while True:
        try:
            os.mkdir(path)
            break
        except FileExistsError:
            try:
                if time.time() - os.stat(path).st_mtime > LOCK_STALE:
                    os.rmdir(path)
                    continue
            except FileNotFoundError:
                continue
            if time.monotonic() > deadline:
                raise TimeoutError(path) from None
            time.sleep(0.1)
    try:
        yield
    finally:
        os.rmdir(path)


def append(logs: str, record: dict, name: str = FILE, *following: dict) -> None:
    """One write for all records with O_APPEND; a partial last line left by a crash starts a new line. A
    write that fails or stops half way (a full disk) is taken back before OSError is
    raised, so the file is as it was (#1759); the caller holds the lock."""
    path = os.path.join(logs, name)
    line = b"".join(
        json.dumps(row, ensure_ascii=False).encode("utf-8") + b"\n"
        for row in (record, *following)
    )
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell():
                handle.seek(-1, os.SEEK_END)
                if handle.read(1) != b"\n":
                    line = b"\n" + line
    except FileNotFoundError:
        pass
    fd = os.open(
        path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o644
    )
    try:
        size = os.fstat(fd).st_size
        try:
            if os.write(fd, line) != len(line):
                raise OSError(f"只寫進一部分：{path}")
        except OSError:
            os.ftruncate(fd, size)
            raise
    finally:
        os.close(fd)


def taipei(stamp: str) -> str:
    return (
        datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
        .replace(tzinfo=timezone.utc)
        .astimezone(TAIPEI)
        .strftime("%Y-%m-%d %H:%M")
    )


def one_line(text: str) -> str:
    return " ".join(text.split())


def _due_order(c: dict):
    return (c.get("due") is None, c.get("due") or "", _number(c["id"]))


def _line(c: dict, now: int, tag: str = "", wait: str = "") -> str:
    if c.get("due") is None:
        when = "無到期時間"
    else:
        when = f"{taipei(c['due'])}（台北）"
        if _epoch(c["due"]) <= now:
            when = f"[已到期] {when}"
    issue = f"#{c['issue']}" if c.get("issue") else "#?"
    return (
        f"  [{c['id']}] {tag}{when} {issue} {wait}{one_line(c['text'])}"
        f" {c.get('url') or ''}"
    ).rstrip()


def _header(open_: list[dict], now: int) -> str:
    due = [c for c in open_ if c.get("due") and _epoch(c["due"]) <= now]
    return f"未兌現的承諾：{len(open_)} 則（已到期 {len(due)} 則）"


def _file_problems(logs: str, bad: list[int], added: dict[str, list[dict]]) -> list:
    lines = [
        f"  承諾檔第 {number} 列讀不懂，略過（{os.path.join(logs, FILE)}）"
        for number in bad
    ]
    for cid, cs in added.items():
        if len(cs) > 1:
            lines.append(
                f"  承諾檔的 id {cid} 有 {len(cs)} 筆（commit.sh list 都列），done {cid} 會一起標記"
            )
    return lines


def listing(logs: str, now: int) -> list[str]:
    records, bad = read(logs)
    book = Book(records)
    lines = [_header(book.open, now)]
    for c in sorted(book.open, key=_due_order):
        lines.append(_line(c, now, wait=book.conditions(c)))
    return lines + _file_problems(logs, bad, book.added)


def _number(cid: str) -> int:
    m = ID_RE.match(cid)
    return int(m.group(1)) if m else 0


def _options(args: list[str], allowed: set[str]) -> dict[str, str]:
    out: dict[str, str] = {}
    it = iter(args)
    for flag in it:
        if flag not in allowed:
            raise ValueError(f"unknown argument: {flag}")
        try:
            out[flag] = next(it)
        except StopIteration:
            raise ValueError(f"{flag} needs a value") from None
    return out


# --- A trading-day job on a weekend (#1568) -------------------------------------------
# Three times a commitment waited for a job that runs on weekdays only, due on a day it
# does not run: #253 (a weekday holiday), #1229 c236 (preopen on a Saturday), #1509 c479
# (daily end on a Saturday). Each time it was found only when due. add refuses a due
# whose Taipei date is a Saturday or Sunday when the text names such a job, unless
# --weekend-ok gives the reason it is meant (written as ``weekend_ok``).
# The jobs are the rows of docs/ops/SCHEDULING.md's schedule table triggered 週一至週五
# (test_trading_day_jobs_match_the_schedule_table keeps them in step), and the words a
# promise uses for them. Holidays on a weekday are not checked: their table is in the
# production DB (trading_calendar_days), which the host running commit.sh cannot read.
TRADING_DAY_JOBS = (
    "daily",
    "adr",
    "night",
    "preopen",
    "premarket-ai",
    "ai-list",
    "ai-short",
    "notify",
    "intraday",
)
TRADING_DAY_WORDS = ("premarket", "盤中", "開盤", "早盤", "夜盤")
_TRADING_DAY_RE = re.compile(
    "|".join(
        rf"(?<![A-Za-z0-9_]){re.escape(w)}(?![A-Za-z0-9_])"
        for w in sorted({*TRADING_DAY_JOBS, *TRADING_DAY_WORDS}, key=len, reverse=True)
    ),
    re.I,
)
WEEKDAYS = "一二三四五六日"


def trading_day_job(text: str) -> str | None:
    """The first trading-day job or word TEXT names, or None. An underscore counts as a
    hyphen: the modules, tables and columns write premarket_ai, ai_list_scores (PR #1569
    review), so daily_bars names daily as well; --weekend-ok takes such a promise."""
    m = _TRADING_DAY_RE.search(text.replace("_", "-"))
    return text[m.start() : m.end()] if m else None


def _next_weekday(due: str) -> str:
    """DUE moved to the Monday after its weekend, out of the windows add refuses."""
    local = _local(due)
    return _utc(_out_of_window(local + timedelta(days=7 - local.weekday())))


def weekend_refusal(due: str, text: str) -> str | None:
    """Why DUE (UTC ISO) cannot hold TEXT, or None: its Taipei date is a Saturday or
    Sunday and TEXT names a trading-day job (#1568)."""
    local = _local(due)
    if local.weekday() < 5:
        return None
    job = trading_day_job(text)
    if job is None:
        return None
    nxt = _local(_next_weekday(due))
    return (
        f"--due {local:%Y-%m-%d %H:%M}（台北）是星期{WEEKDAYS[local.weekday()]}，"
        f"--text 提到只在交易日跑的「{job}」（docs/ops/SCHEDULING.md 排程表，週一至週五）："
        f"那天沒有這一輪，未寫入。改到下一個週間日 {nxt:%Y-%m-%d}（{WEEKDAYS[nxt.weekday()]}），"
        f"例如 --due {nxt:%Y-%m-%dT%H:%M}+08:00；確定要排在那天，加 --weekend-ok <理由>"
        "（寫進承諾檔）"
    )


# --- What add refuses (#1759) -----------------------------------------------------------
# Until 2026-12-23 add took anything, and what did not fit was found hours later: #1440's
# c585 wanted a Docker with nothing else running on the morning three research DB writes
# were due; #1748's decision put #1736 last while c708 and c712 put it first; four Issues
# had two open commitments each. add now refuses, with nothing written:
#   - a second open commitment of one Issue (--replaces takes the place of the first);
#   - a wait (--after) that comes back to itself, or for something due later;
#   - two commitments in the same SLOT that need the same thing (NEEDS), unless one waits
#     for the other;
#   - a due inside AVOID;
#   - a due more than SOON away, or neither a due nor an --after, without --wait-reason.
# Each fault is corrected in a copy of what was asked, checked again, and printed as one
# whole command, so the second try passes. Only the given fields are judged, never the text.
# A commitment --replaces takes out is seen nowhere again, so where the command adds one its
# --text starts with a blank for what is left of it (_left), refused as long as it is there.
# disk:<GB> only gives a notice: how much is free then is not known now.
SOON = 24 * 3600
# Two dues less than this apart are the same slot: the longest single run so far, #1748's
# fetch, took 3.6 hours. A commitment past due and not kept counts as due now.
SLOT = 4 * 3600
# Taipei time, every day, the end not included: preopen and the AI lists; daily and night.
# The second is daily_gate.py's (#1838), never opened early: a due is a time to come, and
# whether that evening's daily succeeds is not known yet.
try:
    import daily_gate

    _NIGHT = tuple(f"{m // 60:02d}:{m % 60:02d}" for m in daily_gate.start_window())
except Exception:
    _NIGHT = ("21:15", "23:30")
AVOID = (("08:15", "08:50"), _NIGHT)
NEEDS = {
    "research-db": "研究 DB 寫入",
    "prod-copy": "正式 DB 副本",
    "quiet-docker": "安靜的 Docker（沒有正式環境以外的容器）",
}
_DISK = re.compile(r"disk:[1-9]\d*")
WAIT_REASONS = {
    "hardware": "硬體：研究 DB 寫入者、記憶體、磁碟",
    "source": "來源還沒公布",
    "forward": "前瞻紀錄，要累積的成績本身就是要看的東西",
}
REASON_BLANK = "<hardware|source|forward>"
_LEFT = re.compile(r"<c[1-9]\d* 還沒做的事>")
# The new commitment in the wait graph, before it has an id.
NEW = "本則"


def _local(due: str) -> datetime:
    when = datetime.strptime(due, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return when.astimezone(TAIPEI)


def _utc(local: datetime) -> str:
    return local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _window(local: datetime) -> tuple[str, str] | None:
    return next((w for w in AVOID if w[0] <= f"{local:%H:%M}" < w[1]), None)


def _out_of_window(local: datetime) -> datetime:
    window = _window(local)
    if window is None:
        return local
    hour, minute = window[1].split(":")
    return local.replace(hour=int(hour), minute=int(minute), second=0)


class Book:
    """The commitments as add and the listings judge them: ``open`` (not kept, not
    replaced), ``replaced`` (id: the id that took its place) and what waits for what."""

    def __init__(self, records: list[dict]) -> None:
        self.added, kept = state(records)
        self.kept = kept
        self.replaced = {
            old: r["id"]
            for r in records
            if r["type"] == "add"
            for old in strings(r, "replaces")
        }
        self.open = [c for cid, cs in self.added.items() if cid not in kept for c in cs]

    def current(self, cid: str) -> str:
        """The commitment CID stands for now: the last one that took its place."""
        seen = {cid}
        while (after := self.replaced.get(cid)) is not None and after not in seen:
            seen.add(after)
            cid = after
        return cid

    def holds(self, ref: str, numbers=None) -> bool | None:
        """Whether what --after REF waits for has happened. NUMBERS is (the open Issue
        and PR numbers, whether that is all of them), or None when GitHub was not read:
        None then, for not known."""
        if ref.startswith("c"):
            return self.current(ref) in self.kept
        if numbers is None:
            return None
        listed, whole = numbers
        if int(ref[1:]) in listed:
            return False
        return True if whole else None

    def conditions(self, c: dict, numbers=None) -> str:
        """The fields of #1759 as the listings print them, "" on a line without any."""
        parts = []
        after = strings(c, "after")
        if after:
            words = {True: "（已成立）", False: "", None: ""}
            parts.append(
                "等 " + "、".join(r + words[self.holds(r, numbers)] for r in after)
            )
        if needs := strings(c, "needs"):
            parts.append("要 " + "、".join(needs))
        if reason := c.get("wait_reason"):
            parts.append(f"等待理由 {reason}")
        return f"〔{'；'.join(parts)}〕" if parts else ""


class Plan:
    """BOOK with one more commitment, DRAFT, in it (what it replaces taken out)."""

    def __init__(self, book: Book, draft: dict) -> None:
        self.book, self.draft = book, draft
        self.rest = [c for c in book.open if c["id"] not in draft["replaces"]]
        self.nodes: dict[str, list[dict]] = {NEW: [draft]}
        for c in self.rest:
            self.nodes.setdefault(c["id"], []).append(c)

    def _next(self, node: str) -> list[str]:
        """What NODE waits for. A commitment waits for its --after; an Issue is done once
        its own open commitment is, except one that itself waits for the Issue to close
        (#1608: the monthly runs after it is closed)."""
        if node.startswith("#"):
            return [
                cid
                for cid, cs in self.nodes.items()
                if any(
                    _of_issue(c, int(node[1:])) and node not in strings(c, "after")
                    for c in cs
                )
            ]
        out = []
        for c in self.nodes.get(node, []):
            for ref in strings(c, "after"):
                if ref.startswith("c"):
                    ref = self.book.current(ref)
                    ref = NEW if ref in self.draft["replaces"] else ref
                out.append(ref)
        return out

    def path(self, start: str, goal: str) -> list[str] | None:
        """The waits from START to GOAL, both in it, or None."""
        paths, seen = [[start]], {start}
        while paths:
            path = paths.pop(0)
            if path[-1] == goal and len(path) > 1:
                return path
            for node in self._next(path[-1]):
                if node == goal:
                    return [*path, node]
                if node not in seen:
                    seen.add(node)
                    paths.append([*path, node])
        return None

    def waits_for(self) -> list[dict]:
        return [c for c in self.rest if self.path(NEW, c["id"])]

    def waited_by(self) -> list[dict]:
        return [c for c in self.rest if self.path(c["id"], NEW)]


def _clash(a: list[str], b: list[str]) -> str | None:
    """What A and B cannot both have, or None. A quiet Docker has no other container in
    it, and a research DB write and a copy of the production DB each run one."""
    kinds_a, kinds_b = ({n for n in needs if n in NEEDS} for needs in (a, b))
    if both := sorted(kinds_a & kinds_b):
        return "、".join(NEEDS[k] for k in both)
    for quiet, other in ((kinds_a, kinds_b), (kinds_b, kinds_a)):
        if "quiet-docker" in quiet and (runs := other & {"research-db", "prod-copy"}):
            names = "、".join(NEEDS[k] for k in sorted(runs))
            return f"{NEEDS['quiet-docker']}，和{names}"
    return None


def _same_slot(plan: Plan, now: int) -> list[dict]:
    """The commitments due in the slot of PLAN's draft, neither waiting for the other."""
    if plan.draft["due"] is None:
        return []
    at = max(_epoch(plan.draft["due"]), now)
    return [
        c
        for c in plan.rest
        if c.get("due") is not None
        and abs(max(_epoch(c["due"]), now) - at) < SLOT
        and not plan.path(NEW, c["id"])
        and not plan.path(c["id"], NEW)
    ]


def _left(cid: str) -> str:
    return f"<{cid} 還沒做的事>"


def _short(c: dict) -> str:
    when = "無到期時間" if c.get("due") is None else f"{taipei(c['due'])}（台北）"
    return f"[{c['id']}] {when} #{c.get('issue')} {one_line(c['text'])}"


def _wants_reason(draft: dict, now: int) -> bool:
    if draft.get("wait_reason"):
        return False
    if draft["due"] is None:
        return not draft["after"]
    return _epoch(draft["due"]) - now > SOON


def _command(draft: dict, now: int) -> str:
    """The whole commit.sh line that asks for DRAFT."""
    due = (
        "none"
        if draft["due"] is None
        else f"{_local(draft['due']):%Y-%m-%dT%H:%M}+08:00"
    )
    words = ["--due", due, "--url", draft["url"], "--text", one_line(draft["text"])]
    for flag, key in (
        ("--after", "after"),
        ("--needs", "needs"),
        ("--replaces", "replaces"),
    ):
        if draft[key]:
            words += [flag, ",".join(v.lstrip("#") for v in draft[key])]
    reason = draft.get("wait_reason")
    if reason or _wants_reason(draft, now):
        words += ["--wait-reason", reason or REASON_BLANK]
    if draft.get("weekend_ok"):
        words += ["--weekend-ok", draft["weekend_ok"]]
    return "bash tools/ops/commit.sh add " + " ".join(shlex.quote(w) for w in words)


def _adjust(draft: dict, book: Book, now: int, why: list[str]) -> bool:
    """Correct DRAFT's first fault, say it in WHY, and return True; False when none is
    left that a change of DRAFT alone can correct."""
    for cid in draft["replaces"]:
        if cid not in book.added or cid in book.kept:
            what = "已經不是未兌現的" if cid in book.added else "沒有這則承諾"
            why.append(f"--replaces {cid}：{what}")
            draft["replaces"].remove(cid)
            return True
    plan = Plan(book, draft)
    same = [c for c in plan.rest if _of_issue(c, draft["issue"])]
    if same:
        why.append(
            f"#{draft['issue']} 已有未兌現的承諾，一張單最多一則；用 --replaces 取代。"
            "取代後舊的不再列出，還沒做的事要抄進 --text 的 < >，都做完了就寫已做完：\n"
            + "\n".join(f"    {_short(c)}{book.conditions(c)}" for c in same)
        )
        ids = list(dict.fromkeys(c["id"] for c in same))
        draft["replaces"] += ids
        draft["text"] = "；".join([*map(_left, ids), draft["text"]])
        return True
    for ref in draft["after"]:
        fault = None
        if ref.startswith("c"):
            if ref not in book.added:
                fault = "沒有這則承諾"
            elif book.current(ref) in draft["replaces"]:
                fault = "就是本則要取代的，不能等它"
            elif book.holds(ref):
                fault = "已兌現，條件已成立，不必等"
        if fault is None and (path := plan.path(book.current(ref), NEW)):
            fault = "等待關係繞成一圈，或和現有的先後順序相反：" + " 等 ".join(
                [NEW, *path]
            )
            waits = [
                c for n in path if n in plan.nodes and n != NEW for c in plan.nodes[n]
            ]
            fault += "".join(f"\n    {_short(c)}{book.conditions(c)}" for c in waits)
            fault += (
                "\n    真的要改順序，先用 --replaces 改上面那幾則的 --after，再新增本則"
            )
        if fault:
            why.append(f"--after {ref.lstrip('#')}：{fault}")
            draft["after"].remove(ref)
            return True
    if draft["due"] is None:
        return False
    if not draft.get("weekend_ok") and (
        refusal := weekend_refusal(draft["due"], draft["text"])
    ):
        why.append(refusal)
        draft["due"] = _next_weekday(draft["due"])
        return True
    local = _local(draft["due"])
    if window := _window(local):
        draft["due"] = _utc(_out_of_window(local))
        why.append(
            f"--due {local:%Y-%m-%d %H:%M}（台北）落在要避開的時段 {window[0]}～{window[1]}"
            f"（排程在跑）：改到 {window[1]}"
        )
        return True
    later = [c for c in plan.waits_for() if c.get("due") and c["due"] > draft["due"]]
    if later:
        why.append(
            f"--due {taipei(draft['due'])}（台北）比它要等的還早，先後順序相反：\n"
            + "\n".join(f"    {_short(c)}" for c in later)
        )
        draft["due"] = max(c["due"] for c in later)
        return True
    clashes = [
        (c, what)
        for c in _same_slot(plan, now)
        if (what := _clash(draft["needs"], strings(c, "needs")))
    ]
    if clashes:
        why.append(
            f"--due {taipei(draft['due'])}（台北）同一時段（前後 {SLOT // 3600} 小時）"
            "有別的承諾要獨占同一樣東西；用 --after 排在它後面，或改到別的時段：\n"
            + "\n".join(f"    {what}：{_short(c)}" for c, what in clashes)
        )
        draft["after"] += dict.fromkeys(c["id"] for c, _ in clashes)
        draft["due"] = max([draft["due"], *(c["due"] for c, _ in clashes)])
        return True
    return False


def refusal(asked: dict, book: Book, now: int) -> str | None:
    """Why ASKED cannot be added, every reason, and the command that can; None when it
    can be added as it is."""
    draft = {**asked, **{k: list(asked[k]) for k in ("after", "needs", "replaces")}}
    why: list[str] = []
    # Each turn takes a ref out, adds an open commitment's or moves the due later: it ends.
    while _adjust(draft, book, now, why):
        pass
    if _wants_reason(draft, now):
        what = (
            "沒有到期時間也沒有 --after"
            if draft["due"] is None
            else f"--due {taipei(draft['due'])}（台北）在 24 小時以後"
        )
        kinds = "；".join(f"{k}（{v}）" for k, v in WAIT_REASONS.items())
        why.append(
            f"{what}：為什麼不能現在做？只有三種可以等，寫 --wait-reason：{kinds}。"
            "都不是就現在做，或排在 24 小時內"
            + (
                f"；要等這張單關閉才收尾（派工後的 review、合併、清理）就寫 --after {draft['issue']}"
                if draft["due"] is None
                else ""
            )
        )
    first = ""
    if draft["due"] is not None:
        # Those past due already are listed by every patrol; they stop nothing here.
        early = [
            c
            for c in Plan(book, draft).waited_by()
            if c.get("due") and now < _epoch(c["due"]) < _epoch(draft["due"])
        ]
        if early:
            why.append(
                f"--due {taipei(draft['due'])}（台北）比等它的承諾還晚，先後順序相反，"
                "先把等它的往後移：\n" + "\n".join(f"    {_short(c)}" for c in early)
            )
            first = "".join(
                "  "
                + _command(
                    {
                        **c,
                        "due": draft["due"],
                        "after": strings(c, "after"),
                        "needs": strings(c, "needs"),
                        "replaces": [c["id"]],
                    },
                    now,
                )
                + "\n"
                for c in early
            )
    if not why:
        return None
    return (
        "未寫入：\n"
        + "\n".join(f"- {w}" for w in why)
        + f"\n改成（照抄；< > 要自己填）：\n{first}  {_command(draft, now)}"
    )


def _refs(text: str, pattern: str, what: str) -> list[str]:
    """TEXT's comma-separated values, each once; ValueError names one that is not WHAT."""
    values = [v for v in re.split(r"[,，、\s]+", text) if v]
    for value in values:
        if not re.fullmatch(pattern, value):
            raise ValueError(f"要是{what}，逗號分隔：{value}")
    if not values:
        raise ValueError(f"是空的，要是{what}")
    return list(dict.fromkeys(values))


def _fields(opts: dict[str, str]) -> dict:
    """--after, --needs, --replaces and --wait-reason as the record holds them; raises
    ValueError with the message."""
    kinds = {
        "--after": (r"#?[1-9]\d*|c[1-9]\d*", "Issue／PR 號（1736）或承諾 id（c712）"),
        "--needs": (
            "|".join([*map(re.escape, NEEDS), _DISK.pattern]),
            f"{'、'.join(NEEDS)}、disk:<GB>",
        ),
        "--replaces": (r"c[1-9]\d*", "承諾 id（c712）"),
    }
    out: dict = {}
    for flag, (pattern, what) in kinds.items():
        try:
            out[flag[2:]] = _refs(opts[flag], pattern, what) if flag in opts else []
        except ValueError as error:
            raise ValueError(f"{flag} {error}") from None
    out["after"] = list(
        dict.fromkeys(r if r[0] in "#c" else f"#{r}" for r in out["after"])
    )
    reason = opts.get("--wait-reason")
    if reason is not None and reason not in WAIT_REASONS:
        kinds_text = "、".join(f"{k}（{v}）" for k, v in WAIT_REASONS.items())
        raise ValueError(f"--wait-reason 只收 {kinds_text}：{reason}")
    if reason:
        out["wait_reason"] = reason
    return out


def _notes(new: dict, book: Book, now: int) -> list[str]:
    """What to look over after NEW was added to BOOK: what it replaced, as a mistyped id
    shows only there, and what else wants disk in its slot."""
    notes = []
    for cid in new["replaces"]:
        for c in book.added[cid]:
            other = "" if _of_issue(c, new["issue"]) else "（別張單的，確認號碼沒打錯）"
            notes.append(f"已取代{other}：{_short(c)}")
    disk = [n for n in new["needs"] if _DISK.fullmatch(n)]
    for c in _same_slot(Plan(book, new), now) if disk else []:
        if theirs := [n for n in strings(c, "needs") if _DISK.fullmatch(n)]:
            notes.append(
                f"提醒：同一時段另一則也要磁碟，兩則一起做前先看可用空間"
                f"（本則 {'、'.join(disk)}；它 {'、'.join(theirs)}）：{_short(c)}"
            )
    return notes


def add(logs: str, now: int, session: str, args: list[str]) -> int:
    flags = {"--due", "--url", "--text", "--weekend-ok"}
    flags |= {"--after", "--needs", "--replaces", "--wait-reason"}
    try:
        opts = _options(args, flags)
        fields = _fields(opts)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 64
    missing = [f for f in ("--due", "--url", "--text") if f not in opts]
    if missing:
        print(f"必填：{'、'.join(missing)}", file=sys.stderr)
        return 64
    text = opts["--text"].strip()
    if not text:
        print("--text 是空的", file=sys.stderr)
        return 64
    if blanks := _LEFT.findall(text):
        print(
            f"--text 還有沒填的空格：{'、'.join(blanks)}。換成那則還沒做的事"
            "（bash tools/ops/commit.sh list 看全文），都做完了就寫已做完；未寫入",
            file=sys.stderr,
        )
        return 64
    m = URL_RE.match(opts["--url"])
    if not m:
        print(
            f"--url 要是承諾留言的連結：{REPO_URL}/issues/<n>#issuecomment-<id>",
            file=sys.stderr,
        )
        return 64
    if opts["--due"] == "none":
        due = None
    else:
        try:
            due = parse_due(opts["--due"])
        except ValueError:
            print(
                "--due 要是 none 或 2026-11-07T09:23+08:00／2026-11-07T01:23:00Z 這種寫法",
                file=sys.stderr,
            )
            return 64
    weekend_ok = opts.get("--weekend-ok")
    if weekend_ok is not None:
        weekend_ok = one_line(weekend_ok)
        if not weekend_ok:
            print("--weekend-ok 要寫理由", file=sys.stderr)
            return 64
        if due is None or not weekend_refusal(due, text):
            # Only a promise the check would refuse keeps the reason (PR #1569 review).
            print(
                "--weekend-ok 用不到（不是週末到期又提到交易日 job），理由未寫入",
                file=sys.stderr,
            )
            weekend_ok = None
    record = {
        "type": "add",
        "id": "",
        "issue": int(m.group(1)),
        "due": due,
        "text": text,
        "url": opts["--url"],
        "at": iso(now),
        "session_id": session or None,
    }
    if weekend_ok is not None:
        record["weekend_ok"] = weekend_ok
    with locked(logs):
        records, _ = read(logs)
        book = Book(records)
        why = refusal({**record, **fields}, book, now)
        if why:
            print(why, file=sys.stderr)
            return 64
        cid = f"c{max((_number(i) for i in book.added), default=0) + 1}"
        record["id"] = cid
        # The fields of #1759 that were given, the replaced ids in this same line.
        record.update({k: v for k, v in fields.items() if v})
        append(logs, record)
    print(cid)
    for note in _notes({**record, **fields}, book, now):
        print(note, file=sys.stderr)
    return 0


# --- What patrol.sh lists (#1759) -------------------------------------------------------


def open_numbers(answer: str) -> tuple[set[int], bool] | None:
    """The open Issue and PR numbers in patrol.sh's GraphQL answer, and whether they are
    all of them (each list's totalCount is what it holds); None when it has no list."""
    try:
        repository = json.loads(answer)["data"]["repository"]
        threads = [repository["issues"], repository["pullRequests"]]
        numbers = [{n["number"] for n in t["nodes"]} for t in threads]
    except (ValueError, KeyError, TypeError):
        return None
    whole = all(t.get("totalCount") == len(n) for t, n in zip(threads, numbers))
    return numbers[0] | numbers[1], whole


def patrol(logs: str, now: int, answer: str) -> list[str]:
    records, bad = read(logs)
    book = Book(records)
    numbers = open_numbers(answer)
    lines = [_header(book.open, now)]
    others, unread, bare = 0, 0, 0
    for c in sorted(book.open, key=_due_order):
        after = strings(c, "after")
        states = [book.holds(r, numbers) for r in after]
        ready = bool(after) and all(states)
        soon = c.get("due") is not None and _epoch(c["due"]) - now <= SOON
        if ready or soon:
            tag = "[條件成立] " if ready else ""
            lines.append(_line(c, now, tag, book.conditions(c, numbers)))
            continue
        others += 1
        unread += None in states and False not in states
        bare += c.get("due") is None and not after
    if others:
        line = f"  其餘 {others} 則沒到期、條件也還沒成立，不列（完整清單：bash tools/ops/commit.sh list）"
        if unread:
            line += f"；其中 {unread} 則的 --after 沒查到（GitHub 沒讀到或沒讀完）"
        if bare:
            line += f"；其中 {bare} 則沒寫到期也沒有 --after，巡檢不會再提醒，用 --replaces 補上"
        lines.append(line)
    return lines + _file_problems(logs, bad, book.added)


def done(logs: str, now: int, session: str, args: list[str]) -> int:
    # The id and --url in any order (PR #535 review): `done --url X c1` is c1.
    ids: list[str] = []
    url = None
    it = iter(args)
    for arg in it:
        if arg == "--url":
            url = next(it, None)
            if url is None:
                print("--url needs a value", file=sys.stderr)
                return 64
        elif arg.startswith("-"):
            print(f"unknown argument: {arg}", file=sys.stderr)
            return 64
        else:
            ids.append(arg)
    if len(ids) != 1 or not ID_RE.match(ids[0]):
        print("要給剛好一個承諾 id（c<N>）", file=sys.stderr)
        return 64
    cid = ids[0]
    if url is not None and not URL_RE.match(url):
        print("--url 要是兌現留言的連結（…#issuecomment-<id>）", file=sys.stderr)
        return 64
    with locked(logs):
        records, _ = read(logs)
        added, kept = state(records)
        if cid not in added:
            print(f"沒有這個承諾：{cid}", file=sys.stderr)
            return 3
        if cid in kept:
            by = Book(records).replaced.get(cid)
            print(f"{cid} 已被 {by} 取代" if by else f"{cid} 已標記兌現")
            return 0
        append(
            logs,
            {
                "type": "done",
                "id": cid,
                "at": iso(now),
                "session_id": session or None,
                "url": url,
            },
        )
    texts = "；".join(one_line(c["text"]) for c in added[cid])
    print(f"{cid} 已兌現：{texts}")
    return 0


# --- AC lines of a closed Issue (#1275) ----------------------------------------------
# Twice an Issue was closed by its PR with AC lines not ticked, only one of them held for
# later by a commitment (#1043 c53, #1147 c128): found days later, by hand. The rule, used
# by close_task.sh (before it deletes anything) and take_over.sh's closed step
# (coordinator_json.closed_check): every `- [ ] AC-<n>` line of the body (spaces before
# it allowed) needs a commitment not kept yet of that Issue (its issue field or its link)
# whose text names AC-<n> (no digit after it: AC-1 is not AC-10), one by one or in a
# range (named_ac). A ticked line (`- [x]`, `- [X]`) and a struck one
# (`- [ ] ~~AC-3：…~~`, moved or dropped by a 決定：) are not open.
AC_OPEN = re.compile(r"^[ \t]*- \[ \] AC-(\d+)(?!\d)", re.M)
# AC-<a>, or a range AC-<a>～<b> / AC-<a>～AC-<b> (`～` or `~`, spaces around it
# allowed): the commitments c434 (#1487, "AC-1～AC-4") and c552 (#1607, "勾 AC-1～3")
# were read as naming their two ends only, and the AC between them were reported as
# promised by nothing (#1675). A bare end (no AC- before it) followed by `/`, `:`, or
# `-` / `.` and a digit is a date or a time, not an AC ("AC-2 ~ 12/24 讀回"): no range.
AC_NAMED = re.compile(
    r"AC-(\d+)(?!\d)"
    r"(?:[ \t]*[~～][ \t]*(?:(AC-)(\d+)(?!\d)|(\d+)(?![\d/:]|[-.]\d)))?"
)
# Every AC line of the body, ticked, not ticked or struck: the highest number is the
# last AC, past which a bare end is no AC ("AC-2 ~30 分鐘", PR #1678 review).
AC_ANY = re.compile(r"^[ \t]*- \[[ xX]\] (?:~~)?AC-(\d+)(?!\d)", re.M)


class Unreadable(Exception):
    """The commitments file cannot be read; the message says why."""


def open_ac(body: str) -> list[int]:
    """The AC numbers of the body's lines not ticked, in order, each once."""
    return list(dict.fromkeys(int(n) for n in AC_OPEN.findall(body)))


def open_adds(logs: str) -> list[dict]:
    """The commitments not kept yet. Read as sweep.sh reads them: logs/ without the file
    is none; no logs/, a file that cannot be read, or a line that cannot be read (it may
    be the one that names the AC) raises Unreadable."""
    path = os.path.join(logs, FILE)
    if not os.path.isdir(logs):
        raise Unreadable(f"沒有 logs/ 目錄：{logs}")
    try:
        records, bad = read(logs)
    except OSError as error:
        raise Unreadable(f"讀不到 {path}：{error}") from None
    if bad:
        lines = "、".join(str(n) for n in bad)
        raise Unreadable(f"{path} 第 {lines} 列讀不懂")
    added, kept = state(records)
    return [c for cid, cs in added.items() if cid not in kept for c in cs]


def _of_issue(commitment: dict, issue: int) -> bool:
    if type(commitment.get("issue")) is int and commitment["issue"] == issue:
        return True
    m = URL_RE.match(commitment.get("url") or "")
    return bool(m) and int(m.group(1)) == issue


def named_ac(text: str, last_ac: int | None = None) -> list[tuple[int, int]]:
    """The AC TEXT names, as (first, last) spans: AC-2 is (2, 2), AC-1～3 and AC-1～AC-3
    are (1, 3). A range whose ends are reversed (AC-3～1) is no range, as it may be a
    slip either way: only what it writes out counts, AC-3 there and AC-3 and AC-1 in
    AC-3～AC-1, so the AC between them are still reported, never taken as promised.
    A bare end past LAST_AC (the body's highest AC) is no AC either: AC-2 ~30 is (2, 2)
    when the body ends at AC-10 (PR #1678 review). An end written AC-<b> is kept."""
    spans = []
    for first, prefix, written, bare in AC_NAMED.findall(text):
        a = int(first)
        b = int(written or bare or first)
        if bare and last_ac is not None and b > last_ac:
            b = a
        if a <= b:
            spans.append((a, b))
        else:
            spans.append((a, a))
            if prefix:
                spans.append((b, b))
    return spans


def uncovered_ac(body: str, issue: int, adds) -> list[int]:
    """The AC lines of BODY not ticked that no commitment in ADDS (not kept yet) of ISSUE
    names. ADDS is a list, or a callable returning one (open_adds of the logs), called
    only when a line is not ticked: an Issue with every AC ticked never needs the file."""
    numbers = open_ac(body)
    if not numbers:
        return []
    if callable(adds):
        adds = adds()
    last_ac = max(int(n) for n in AC_ANY.findall(body))
    spans = [
        span
        for c in adds
        if _of_issue(c, issue)
        for span in named_ac(c.get("text") or "", last_ac)
    ]
    return [n for n in numbers if not any(a <= n <= b for a, b in spans)]


def ac_names(numbers: list[int]) -> str:
    return "、".join(f"AC-{n}" for n in numbers)


# --- AC that wait for days to pass (#1759) ----------------------------------------------
# An AC such as "部署後一週的自然流量" or "部署後第一個交易日讀回" keeps the Issue, its worktree
# and its image for days after the work is done (#1668, #1664, #1677, #1686). dispatch.sh
# stops at one that does not say why nothing done on the day would do (a test, history, a
# backtest, a copy of the production DB, a run by hand after the deploy; decision
# 7958303384). 未滿／不滿 N 個交易日 describes a sample, not a wait, and so does a 第一個交易日
# (下一個, 隔一個) with no deploy, merge or 讀回 in its sentence: a calendar rule of a research
# Issue (PR #1766 review: 25 of the 48 real Issues it stopped).
_COUNT = r"[0-9０-９一二兩三四五六七八九十百半幾NＮ]+"
_DAYS = rf"{_COUNT} ?個?(?:交易日|週|周|天|日|月)"
AC_WAITS = re.compile(
    rf"部署後[^，。；;\n]{{0,8}}?(?:{_DAYS}|第[^，。；;\n]{{1,3}}個?交易日)"
    rf"|自然流量|(?<![未不])滿 ?{_DAYS}"
)
_NEXT_DAY = re.compile(r"第一個交易日|[下隔次]一?個?交易日")
_AFTER_RELEASE = re.compile(r"部署後|上線後|合併後|讀回")
_SENTENCE = re.compile(r"[^。；;\n]+")
# Bold or not; the <哪一種與說明> of the template left as it is gives none.
AC_WAIT_REASON = re.compile(r"等待理由\**[：:](?!\**[ \t]*<哪一種)\**[ \t]*[^\s*]")
# A list item of its own right below the AC still belongs to it when it is the reason.
_AC_END = re.compile(r"[ \t]*$|[-*] (?!\**等待理由)|#|[ \t]*- \[[ xX]\] (?:~~)?AC-\d")


def _waits(text: str) -> str | None:
    """The words of TEXT that wait for days, or None."""
    if m := AC_WAITS.search(text):
        return m.group(0)
    for sentence in _SENTENCE.findall(text):
        if (m := _NEXT_DAY.search(sentence)) and _AFTER_RELEASE.search(sentence):
            return m.group(0)
    return None


def waiting_ac(body: str) -> list[tuple[int, str]]:
    """The AC of BODY not ticked (nor struck) that name a wait for days (_waits) and
    have no 等待理由： with a reason, on the AC's line or the lines that go on from it:
    (number, the words)."""
    out = []
    lines = body.splitlines()
    for i, line in enumerate(lines):
        m = AC_OPEN.match(line)
        if not m:
            continue
        end = i + 1
        while end < len(lines) and not _AC_END.match(lines[end]):
            end += 1
        text = "\n".join(lines[i:end])
        words = _waits(text)
        if words and not AC_WAIT_REASON.search(text):
            out.append((int(m.group(1)), words))
    return out


def _stdin_body() -> str | None:
    try:
        body = json.loads(sys.stdin.read())["body"]
    except (ValueError, KeyError, TypeError):
        return None
    return body if isinstance(body, str) else None


def _wait_ac_command() -> int:
    body = _stdin_body()
    if body is None:
        print("stdin 要是 gh issue view --json body 的回答", file=sys.stderr)
        return 1
    waits = waiting_ac(body)
    if waits:
        print("、".join(f"AC-{number}（「{words}」）" for number, words in waits))
    return 5 if waits else 0


def _ac_command(logs: str, issue: str) -> int:
    body = _stdin_body()
    if body is None or not issue.isdigit():
        print("stdin 要是 gh issue view --json body 的回答", file=sys.stderr)
        return 1
    try:
        left = uncovered_ac(body, int(issue), lambda: open_adds(logs))
    except Unreadable as error:
        print(error, file=sys.stderr)
        return 2
    if left:
        print(ac_names(left))
        return 5
    return 0


def main(argv: list[str]) -> int:
    sys.stdout.reconfigure(newline="\n")
    if len(argv) == 3 and argv[0] == "ac":
        return _ac_command(argv[1], argv[2])
    if argv == ["wait-ac"]:
        return _wait_ac_command()
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 64
    command, logs = argv[0], argv[1]
    try:
        now = int(argv[2])
    except ValueError:
        print("NOW 要是 epoch 秒數", file=sys.stderr)
        return 64
    if command in ("list", "patrol"):
        if command == "list":
            lines = listing(logs, now)
        else:
            lines = patrol(logs, now, sys.stdin.read())
        for line in lines:
            print(line)
        return 0
    if len(argv) < 4:
        print(__doc__, file=sys.stderr)
        return 64
    session, rest = argv[3], argv[4:]
    if command not in ("add", "done"):
        print(f"unknown command: {command}", file=sys.stderr)
        return 64
    try:
        return (add if command == "add" else done)(logs, now, session, rest)
    except TimeoutError as error:
        print(f"承諾檔被鎖住超過 {LOCK_WAIT:.0f} 秒，未寫入：{error}", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"承諾檔寫不進去，內容不變：{error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
