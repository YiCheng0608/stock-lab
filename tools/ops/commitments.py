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
      weekend (#1568).
  {"type": "done", "id", "at", "session_id", "url"}
      kept; ``url`` (or null) is the comment that says so.
A line that cannot be read is reported by ``list`` and skipped; it never hides the rest.
add and done hold LOGS/.commitments.lock while they read and append, so two adds never
take the same id; should one id still have two adds (a hand edit), both are listed and
``list`` says so. Times are UTC ISO; NOW is epoch seconds.

Subcommands:
  add LOGS NOW SESSION --due DUE --url URL --text TEXT [--weekend-ok REASON]
      DUE is none or YYYY-MM-DDTHH:MM[:SS] followed by Z or +HH:MM/-HH:MM; URL is
      https://github.com/<owner>/<repo>/(issues|pull)/<n>#issuecomment-<id> (workflow.json's
      github_owner and github_repo, docs/ops/WORKFLOW_CONFIG.md).
      Prints the new id. Exit 64 on a bad argument (nothing written), and when DUE's
      Taipei date is a Saturday or Sunday and TEXT names a job that runs on weekdays only
      (TRADING_DAY_JOBS, #1568) without --weekend-ok.
  done LOGS NOW SESSION ID [--url URL]
      ID and --url in any order. Exit 3 when ID was never added; an ID already kept is
      reported and exits 0.
Exit 2 for add and done when the lock stays held past 5 seconds (nothing written).
  list LOGS NOW
      "未兌現的承諾：N 則（已到期 M 則）", then one line per commitment not kept, the
      ones due first, by due time; those without a time last.
  ac LOGS ISSUE
      The AC rule of a closed Issue (#1275; uncovered_ac below), stdin the Issue as
      `gh issue view --json body` prints it: nothing and exit 0 when every AC line is
      ticked or has a commitment not kept yet that names it (AC-2, or a range such as
      AC-1～3, AC-1～AC-4, AC-1~3 that holds it; named_ac, #1675); else exit 5 and the
      AC not covered on one line ("AC-1、AC-3"). Exit 2 when the commitments file cannot be read
      (the reason on stderr; read only when an AC line is not ticked), 1 when stdin has no
      body. Nothing is written.
"""

from __future__ import annotations

import json
import os
import re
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
    edited by hand: all are kept and listed), and the ids marked done."""
    added: dict[str, list[dict]] = {}
    kept: set[str] = set()
    for record in records:
        if record["type"] == "add":
            added.setdefault(record["id"], []).append(record)
        else:
            kept.add(record["id"])
    return added, kept


LOCK = ".commitments.lock"
LOCK_WAIT = 5.0
# A lock left by a writer that died: no add or done holds it for long.
LOCK_STALE = 60.0


@contextmanager
def locked(logs: str):
    """Hold LOGS/.commitments.lock (a directory: mkdir is atomic on every file system)
    while reading the next id and appending, so two adds never take the same id. Raises
    TimeoutError when another writer holds it past LOCK_WAIT."""
    path = os.path.join(logs, LOCK)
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


def append(logs: str, record: dict) -> None:
    """One write with O_APPEND; a partial last line left by a crash starts a new line."""
    path = os.path.join(logs, FILE)
    line = json.dumps(record, ensure_ascii=False).encode("utf-8") + b"\n"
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
        os.write(fd, line)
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


def listing(logs: str, now: int) -> list[str]:
    records, bad = read(logs)
    added, kept = state(records)
    open_ = [c for cid, cs in added.items() if cid not in kept for c in cs]
    due = [c for c in open_ if c.get("due") and _epoch(c["due"]) <= now]

    def key(c: dict):
        return (c.get("due") is None, c.get("due") or "", _number(c["id"]))

    lines = [f"未兌現的承諾：{len(open_)} 則（已到期 {len(due)} 則）"]
    for c in sorted(open_, key=key):
        if c.get("due") is None:
            when = "無到期時間"
        else:
            when = f"{taipei(c['due'])}（台北）"
            if _epoch(c["due"]) <= now:
                when = f"[已到期] {when}"
        issue = f"#{c['issue']}" if c.get("issue") else "#?"
        lines.append(
            f"  [{c['id']}] {when} {issue} {one_line(c['text'])} {c.get('url') or ''}".rstrip()
        )
    for number in bad:
        lines.append(
            f"  承諾檔第 {number} 列讀不懂，略過（{os.path.join(logs, FILE)}）"
        )
    for cid, cs in added.items():
        if len(cs) > 1:
            lines.append(
                f"  承諾檔的 id {cid} 有 {len(cs)} 筆（都列在上面），done {cid} 會一起標記"
            )
    return lines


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


def weekend_refusal(due: str, text: str) -> str | None:
    """Why DUE (UTC ISO) cannot hold TEXT, or None: its Taipei date is a Saturday or
    Sunday and TEXT names a trading-day job (#1568)."""
    when = datetime.strptime(due, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    local = when.astimezone(TAIPEI)
    if local.weekday() < 5:
        return None
    job = trading_day_job(text)
    if job is None:
        return None
    nxt = local + timedelta(days=7 - local.weekday())
    return (
        f"--due {local:%Y-%m-%d %H:%M}（台北）是星期{WEEKDAYS[local.weekday()]}，"
        f"--text 提到只在交易日跑的「{job}」（docs/ops/SCHEDULING.md 排程表，週一至週五）："
        f"那天沒有這一輪，未寫入。改到下一個週間日 {nxt:%Y-%m-%d}（{WEEKDAYS[nxt.weekday()]}），"
        f"例如 --due {nxt:%Y-%m-%dT%H:%M}+08:00；確定要排在那天，加 --weekend-ok <理由>"
        "（寫進承諾檔）"
    )


def add(logs: str, now: int, session: str, args: list[str]) -> int:
    try:
        opts = _options(args, {"--due", "--url", "--text", "--weekend-ok"})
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
    refusal = weekend_refusal(due, text) if due is not None else None
    if refusal and weekend_ok is None:
        print(refusal, file=sys.stderr)
        return 64
    if weekend_ok is not None and not refusal:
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
        added, _ = state(records)
        cid = f"c{max((_number(i) for i in added), default=0) + 1}"
        record["id"] = cid
        append(logs, record)
    print(cid)
    return 0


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
            print(f"{cid} 已標記兌現")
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


def _ac_command(logs: str, issue: str) -> int:
    try:
        body = json.loads(sys.stdin.read())["body"]
    except (ValueError, KeyError, TypeError):
        body = None
    if not isinstance(body, str) or not issue.isdigit():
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
    if len(argv) < 3:
        print(__doc__, file=sys.stderr)
        return 64
    command, logs = argv[0], argv[1]
    try:
        now = int(argv[2])
    except ValueError:
        print("NOW 要是 epoch 秒數", file=sys.stderr)
        return 64
    if command == "list":
        for line in listing(logs, now):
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


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
