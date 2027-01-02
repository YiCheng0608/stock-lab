"""Is the new MOPS site's list of today's filings enough to leave the old site (Issue #1882)?

``POST https://mops.twse.com.tw/mops/api/home_page/t51sb10`` with
``{"count":"0","marketKind":"sii"|"otc"|""}`` answers today's filings
(``result.data[]``: ``companyId``, ``companyAbbreviation``, ``time``, ``subject``,
``url``) and has no date parameter: what is not asked today is gone tomorrow.
Two commands:

``collect`` asks it at ``SLOTS`` of every day from ``--start`` to ``--end``, three
requests a slot, and keeps every body under ``--out``: ``raw/<day>/<HHMM>-<market>.json``,
or ``failed/...`` for one that does not read, with each request in ``requests.jsonl``
(a ``sending`` line before it goes, an ``answer`` line after).  One start runs the whole
period; a rerun with the same ``--out`` goes on, and a slot and market with a line is
never asked again.  Requests are ``MIN_INTERVAL_SECONDS`` apart, never retried, and none
starts in ``quiet_until``'s hours or after its slot has closed.  The source refusing us
stops the run at once, ``FAILURES_TO_STOP`` failed answers in a row stop it too; both
leave ``stopped.json``, and while that file is there a rerun asks nothing.  Exit 0 when
every slot answered, 1 when the period ended with a failed or missed one, 2 when stopped
or refused, 3 when interrupted (SIGTERM, Ctrl-C).

``compare`` reads the old site's ``t21sc03`` pages the daily stored (``raw_payloads``,
``mode=ro``; no request) and gives each night's new companies of ``--month``; with
``--list`` it looks for each in the collected lists and gives the verdict of ``judge``.
``--subject-rules`` (a JSON object, ``{"revenue": [words], "statement": [words]}``) reads
every row again with other words than ``SUBJECT_RULES``, and the output then has both
verdicts and the subjects read differently.  ``--compact-month`` (Issue #2021) does the
same for the month of a revenue row whose subject starts like ``11512-`` (ROC year 115,
December), and gives the subjects whose month differs; without it such a row names no
month and counts for any.  With both, the second verdict has both applied.
A night is one evening whose four pages are all there, with the recorded sha256.  A
company first seen on night N filed between the captures of the night before and of
night N, page by page; ``PAGE_LAG`` widens the start, since the old page is a static file
made some time after the filing.  The month's first night has none before it: it
starts at 00:00 of the 1st, and rows of earlier days are not read.  A company that is also new on the *previous* month's page
that night was listed or moved, not late: it is left out.  Prints one JSON object; exit 0
when it could compare, 2 when refused.

    python tools/audit/filing_list.py collect --out /out --start 2026-12-31 --end 2027-01-12
    python tools/audit/filing_list.py compare --db /data/stock.db --month 2026-12 \\
        [--list /out [--subject-rules rules.json] [--compact-month]]
"""

from __future__ import annotations

import argparse
import fcntl
import hashlib
import json
import os
import re
import signal
import sys
import time as time_module
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

HERE = Path(__file__).resolve().parent
TAIPEI = timezone(timedelta(hours=8))

URL = "https://mops.twse.com.tw/mops/api/home_page/t51sb10"
USER_AGENT = "taiwan-stock-research/0.1"
# File name: ``marketKind``.  ``all`` is asked to see whether a list has a row limit.
LISTS = {"sii": "sii", "otc": "otc", "all": ""}
# Taipei.  The last two both cover the day: one failed request does not lose it.
SLOTS = (time(15, 30), time(21, 5), time(23, 32), time(23, 47))
# An answer from this time on covers its day.
COVERS_FROM = time(23, 30)
DAILY_QUIET = (time(21, 15), time(23, 30))
NEWS_QUIET_MINUTES = 10  # either side of an even hour
MIN_INTERVAL_SECONDS = 5.0
TIMEOUT_SECONDS = 30.0
# Two whole slots.
FAILURES_TO_STOP = 6
SLEEP_SECONDS = 30.0
ROW_FIELDS = ("companyId", "companyAbbreviation", "time", "subject", "url")
NO_DATA_CODE = 406
BLOCKED_STATUSES = (403, 429)
BLOCKED_MARKERS = (
    "FOR SECURITY REASONS",
    "查詢過於頻繁",
    "THE PAGE CANNOT BE ACCESSED",
)
REQUESTS_NAME = "requests.jsonl"
STOPPED_NAME = "stopped.json"
DONE, INCOMPLETE, STOPPED, INTERRUPTED = 0, 1, 2, 3

# --- the verdict's numbers (docs/DATA_SOURCES.md「MOPS 舊站與電子書的搬移」) ------------

REPLACES, FAILS, UNDECIDED = "可以取代", "不行", "判不了"
PAGE_LAG = timedelta(minutes=30)
MAX_MISSING = 10
MAX_MISSING_NIGHT = 3
MAX_LIST_ONLY = 10
MIN_NIGHTS = 5
MIN_COMPANIES = 1500

REVENUE, STATEMENT, UNKNOWN = "revenue", "statement", "unknown"
# Words of a subject, the first kind that matches.  No real subject had been seen when
# these were written; only the reading of subjects may change after one is, not the
# numbers above.
SUBJECT_RULES: dict[str, tuple[str, ...]] = {
    REVENUE: ("營收", "營業收入"),
    STATEMENT: ("財務報", "財報", "季報", "年報"),
}
_SUBJECT_MONTH = re.compile(r"(\d{2,4})\s*年\s*(\d{1,2})\s*月")
# ``11512-營業收入資訊``.  In a statement's subject the two digits are a quarter.
_COMPACT_MONTH = re.compile(r"([0-9]{3})(0[1-9]|1[0-2])-")
_TIME = re.compile(r"(?<!\d)(\d{1,2}):(\d{2})(?::(\d{2}))?(?!\d)")
_DATE = re.compile(r"(\d{2,4})[/-](\d{1,2})[/-](\d{1,2})")


# --- one answer -------------------------------------------------------------------------


class AnswerError(ValueError):
    """An answer that does not read."""


class Blocked(AnswerError):
    """The source refused us: nothing more is asked."""


@dataclass(frozen=True)
class Fetched:
    status: int
    content: bytes


def http_post(market_kind: str) -> Fetched:  # pragma: no cover - network
    import httpx

    try:
        response = httpx.post(
            URL,
            json={"count": "0", "marketKind": market_kind},
            headers={"User-Agent": USER_AGENT},
            timeout=TIMEOUT_SECONDS,
        )
    except httpx.TransportError as exc:
        # A name that does not resolve is our network; a refused or reset
        # connection may be the source.
        if re.search(r"refused|reset", str(exc), re.IGNORECASE):
            raise Blocked(f"connection refused: {exc}") from exc
        raise
    return Fetched(response.status_code, response.content)


def _year(text: str) -> int:
    return int(text) + (1911 if int(text) < 1911 else 0)


def server_day(text: Any) -> date:
    """The Taipei date of an answer's ``datetime`` (``115/12/22 16:11:32``)."""

    match = _DATE.match(str(text or ""))
    try:
        if match:
            return date(_year(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        pass
    raise AnswerError(f"no date in datetime {text!r}")


def read_answer(content: bytes, day: date) -> list[dict[str, str]]:
    """The rows of one answer given on DAY; raise when it is not one."""

    text = content.decode("utf-8", errors="replace")
    if any(marker in text.upper() for marker in BLOCKED_MARKERS):
        raise Blocked("a blocked page")
    try:
        payload = json.loads(text)
    except ValueError:
        raise AnswerError("not JSON") from None
    if not isinstance(payload, dict):
        raise AnswerError("not an object")
    answered = server_day(payload.get("datetime"))
    if answered != day:
        raise AnswerError(f"answered on {answered}, asked for {day}")
    code, message = payload.get("code"), str(payload.get("message") or "")
    if code == NO_DATA_CODE and "查無" in message:
        return []
    result = payload.get("result")
    if code != 200 or not isinstance(result, dict):
        raise AnswerError(f"code {code!r}: {message!r}")
    rows = result.get("data")
    if not isinstance(rows, list):
        raise AnswerError("no result.data")
    for row in rows:
        missing = (
            list(ROW_FIELDS)
            if not isinstance(row, dict)
            else [name for name in ROW_FIELDS if name not in row]
        )
        if missing:
            raise AnswerError(f"a row without {missing}")
        if not str(row["companyId"] or "").strip():
            raise AnswerError("a row with an empty companyId")
    return rows


# --- when -------------------------------------------------------------------------------


def quiet_until(moment: datetime) -> datetime | None:
    """When the quiet time MOMENT is in ends; None outside one."""

    local = moment.astimezone(TAIPEI)
    if DAILY_QUIET[0] <= local.time() < DAILY_QUIET[1]:
        return datetime.combine(local.date(), DAILY_QUIET[1], TAIPEI)
    hour = local.replace(minute=0, second=0, microsecond=0)
    if local.hour % 2:
        hour += timedelta(hours=1)
    margin = timedelta(minutes=NEWS_QUIET_MINUTES)
    return hour + margin if hour - margin <= local < hour + margin else None


@dataclass(frozen=True)
class Slot:
    start: datetime
    end: datetime  # no request starts from here on

    @property
    def day(self) -> date:
        return self.start.date()

    @property
    def label(self) -> str:
        return self.start.strftime("%H%M")


def slots(first: date, last: date, times: tuple[time, ...] = SLOTS) -> list[Slot]:
    """Every slot of the period; each closes at the next one or the next quiet time."""

    found = []
    for offset in range((last - first).days + 1):
        starts = [
            datetime.combine(first + timedelta(days=offset), at, TAIPEI)
            for at in sorted(set(times))
        ]
        for index, start in enumerate(starts):
            if quiet_until(start):
                raise ValueError(f"{start:%H:%M} is in a quiet time")
            end = start
            limit = starts[index + 1] if index + 1 < len(starts) else None
            while quiet_until(end) is None and (limit is None or end < limit):
                end += timedelta(minutes=1)
            found.append(Slot(start, end))
    return found


# --- collect ----------------------------------------------------------------------------


class Interrupted(Exception):
    """SIGTERM: ``docker stop``."""


def _write(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".part")
    partial.write_bytes(content)
    os.replace(partial, path)


def read_log(out: Path) -> list[dict[str, Any]]:
    """The lines of ``requests.jsonl``; a last line cut by an interruption is skipped."""

    path = out / REQUESTS_NAME
    entries = []
    if path.is_file():
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                entries.append(json.loads(line))
            except ValueError:
                continue
    return entries


@dataclass
class Collector:
    out: Path
    post: Callable[[str], Fetched] = http_post
    now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
    sleep: Callable[[float], None] = time_module.sleep
    asked: set[tuple[str, str, str]] = field(default_factory=set)
    failures: int = 0
    last: datetime | None = None

    def log(self, entry: dict[str, Any]) -> None:
        entry = {"at": self.now().astimezone(TAIPEI).isoformat(), **entry}
        line = json.dumps(entry, ensure_ascii=False)
        path = self.out / REQUESTS_NAME
        # A line cut by an interruption is closed first.
        cut = path.is_file() and not path.read_bytes().endswith((b"\n",))
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(("\n" if cut and path.stat().st_size else "") + line + "\n")
        print(line, flush=True)

    def resume(self) -> None:
        for entry in read_log(self.out):
            if entry.get("event") == "sending":
                self.asked.add((entry["day"], entry["slot"], entry["list"]))
                self.last = datetime.fromisoformat(entry["at"])
            elif entry.get("event") == "answer":
                self.failures = 0 if entry["ok"] else self.failures + 1

    def wait_until(self, moment: datetime) -> None:
        # In short sleeps: the wall clock decides, also after the host slept.
        while (left := (moment - self.now()).total_seconds()) > 0:
            self.sleep(min(left, SLEEP_SECONDS))

    def stop(self, reason: str) -> int:
        self.log({"event": "stopped", "reason": reason})
        body = {"at": self.now().astimezone(TAIPEI).isoformat(), "reason": reason}
        _write(self.out / STOPPED_NAME, json.dumps(body, ensure_ascii=False).encode())
        return STOPPED

    def ask(self, slot: Slot, name: str) -> str | None:
        """One request; the reason to stop, or None."""

        key = {"day": slot.day.isoformat(), "slot": slot.label, "list": name}
        relative = f"{slot.day.isoformat()}/{slot.label}-{name}.json"
        self.log({"event": "sending", **key})
        self.asked.add((key["day"], key["slot"], name))
        entry: dict[str, Any] = {"event": "answer", **key, "ok": False}
        stop = None
        content = b""
        try:
            fetched = self.post(LISTS[name])
            content = fetched.content
            entry.update(status=fetched.status, bytes=len(content))
            if fetched.status in BLOCKED_STATUSES:
                raise Blocked(f"HTTP {fetched.status}")
            if fetched.status != 200:
                raise AnswerError(f"HTTP {fetched.status}")
            entry.update(rows=len(read_answer(content, slot.day)), ok=True)
        except Interrupted:
            raise
        except Exception as exc:  # any failure counts; nothing is retried
            entry["error"] = f"{type(exc).__name__}: {exc}"[:300]
            if isinstance(exc, Blocked):
                stop = f"blocked: {exc}"
        if content:
            path = f"{'raw' if entry['ok'] else 'failed'}/{relative}"
            _write(self.out / path, content)
            entry.update(file=path, sha256=hashlib.sha256(content).hexdigest())
        self.failures = 0 if entry["ok"] else self.failures + 1
        self.last = self.now()
        self.log(entry)
        if stop is None and self.failures >= FAILURES_TO_STOP:
            stop = f"{self.failures} failed answers in a row"
        return stop

    def run(self, plan: list[Slot]) -> int:
        self.resume()
        for slot in plan:
            day = slot.day.isoformat()
            for name in LISTS:
                if (day, slot.label, name) in self.asked:
                    continue
                self.wait_until(slot.start)
                if self.last is not None:
                    self.wait_until(
                        min(self.last, self.now())
                        + timedelta(seconds=MIN_INTERVAL_SECONDS)
                    )
                if self.now() + timedelta(seconds=TIMEOUT_SECONDS) > slot.end:
                    self.log(
                        {
                            "event": "missed",
                            "day": day,
                            "slot": slot.label,
                            "list": name,
                        }
                    )
                    continue
                reason = self.ask(slot, name)
                if reason:
                    return self.stop(reason)
        answered = {
            (entry["day"], entry["slot"], entry["list"])
            for entry in read_log(self.out)
            if entry.get("event") == "answer" and entry["ok"]
        }
        wanted = {
            (slot.day.isoformat(), slot.label, name) for slot in plan for name in LISTS
        }
        lost = len(wanted - answered)
        self.log({"event": "finished", "wanted": len(wanted), "without_answer": lost})
        return INCOMPLETE if lost else DONE


def collect(out: Path, plan: list[Slot], **options: Any) -> int:
    out.mkdir(parents=True, exist_ok=True)
    with open(out / ".lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            print(json.dumps({"refused": [f"another collect runs on {out}"]}))
            return STOPPED
        stopped = out / STOPPED_NAME
        if stopped.is_file():
            reason = f"{stopped} is there: {stopped.read_text(encoding='utf-8')}"
            print(json.dumps({"refused": [reason]}, ensure_ascii=False))
            return STOPPED
        collector = Collector(out, **options)
        try:
            return collector.run(plan)
        except (Interrupted, KeyboardInterrupt):
            collector.log({"event": "interrupted"})
            return INTERRUPTED


# --- the collected lists ----------------------------------------------------------------


@dataclass(frozen=True)
class Filing:
    symbol: str
    at: datetime | None  # None: the time does not read
    subject: str
    kind: str
    month: tuple[int, int] | None  # the month its subject names


Rules = dict[str, tuple[str, ...]]


def subject_kind(subject: str, rules: Rules = SUBJECT_RULES) -> str:
    for kind in (REVENUE, STATEMENT):
        if any(word in subject for word in rules[kind]):
            return kind
    return UNKNOWN


def read_rules(path: Path) -> Rules:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) != {REVENUE, STATEMENT}:
        raise ValueError(f"{path} needs exactly {REVENUE} and {STATEMENT}")
    for words in data.values():
        if not isinstance(words, list) or not all(
            isinstance(word, str) and word for word in words
        ):
            raise ValueError(f"{path}: a kind is a list of words")
    return {kind: tuple(words) for kind, words in data.items()}


def subject_month(subject: str) -> tuple[int, int] | None:
    match = _SUBJECT_MONTH.search(subject)
    return (_year(match[1]), int(match[2])) if match else None


def compact_month(subject: str) -> tuple[int, int] | None:
    """The month of a revenue subject that starts with ROC year and month, ``11512-``."""

    match = _COMPACT_MONTH.match(subject)
    return (_year(match[1]), int(match[2])) if match else None


def filed_at(text: str, day: date) -> datetime | None:
    """The Taipei time of a row of DAY's list; None when unread or of another day."""

    named = _DATE.search(text)
    clock = _TIME.search(text)
    try:
        if named and date(_year(named[1]), int(named[2]), int(named[3])) != day:
            return None
        if clock is None:
            return None
        at = time(int(clock[1]), int(clock[2]), int(clock[3] or 0))
    except ValueError:
        return None
    return datetime.combine(day, at, TAIPEI)


def filing(
    row: dict[str, Any],
    day: date,
    rules: Rules = SUBJECT_RULES,
    compact: bool = False,
) -> Filing:
    subject = " ".join(str(row["subject"] or "").split())
    kind = subject_kind(subject, rules)
    month = subject_month(subject)
    if month is None and compact and kind == REVENUE:
        month = compact_month(subject)
    return Filing(
        symbol=str(row["companyId"]).strip(),
        at=filed_at(str(row["time"] or ""), day),
        subject=subject,
        kind=kind,
        month=month,
    )


@dataclass
class Lists:
    """Every row collected, by list, and the days a late answer covers."""

    rows: dict[str, set[Filing]]
    covered: set[date]
    vanished: int  # rows of an earlier slot that the day's last answer lacks
    not_in_all: int  # listed or OTC rows that the same slot's ``all`` lacks

    def every(self) -> set[Filing]:
        return set().union(*self.rows.values())


def read_lists(
    out: Path, since: date, rules: Rules = SUBJECT_RULES, compact: bool = False
) -> Lists:
    """The answers of the days from SINCE, each checked against its line's sha256."""

    answers: dict[tuple[date, str], dict[str, set[Filing]]] = {}
    times: dict[tuple[date, str, str], datetime] = {}
    for entry in read_log(out):
        if entry.get("event") != "answer" or not entry["ok"]:
            continue
        day = date.fromisoformat(entry["day"])
        if day < since:
            continue
        content = (out / entry["file"]).read_bytes()
        if hashlib.sha256(content).hexdigest() != entry["sha256"]:
            raise ValueError(f"{entry['file']} is not the answer that was logged")
        rows = {filing(row, day, rules, compact) for row in read_answer(content, day)}
        answers.setdefault((day, entry["slot"]), {})[entry["list"]] = rows
        times[day, entry["slot"], entry["list"]] = datetime.fromisoformat(entry["at"])
    result = Lists({name: set() for name in LISTS}, set(), 0, 0)
    last: dict[tuple[date, str], set[Filing]] = {}
    late: dict[date, set[str]] = {}
    for (day, slot), found in sorted(answers.items()):
        for name, rows in found.items():
            result.rows[name] |= rows
            result.vanished += len(last.get((day, name), set()) - rows)
            last[day, name] = rows
            if times[day, slot, name].astimezone(TAIPEI).time() >= COVERS_FROM:
                late.setdefault(day, set()).add(name)
        if "all" in found:
            # ``all`` is asked last, so it has every row the other two had.
            for name in ("sii", "otc"):
                result.not_in_all += len(found.get(name, set()) - found["all"])
    result.covered = {day for day, names in late.items() if {"sii", "otc"} <= names}
    return result


# --- the old site's stored pages --------------------------------------------------------


@dataclass
class Night:
    """One evening's four pages: each company's page, and when each page was stored."""

    day: date
    captured: dict[tuple[str, int], datetime]
    companies: dict[tuple[str, str], int]  # (market, symbol): page
    values: dict[tuple[str, str], tuple[Any, Any]]


def read_nights(
    con: Any, month: Any, last_day: date | None
) -> tuple[list[Night], list[str]]:
    """The complete nights of MONTH's pages, oldest first, and what was left out."""

    from app.raw_paths import payload_file, read_raw_file
    from worker import monthly_revenue as revenue

    pages = {
        revenue.page_url(market, month, page): (market, page)
        for market in revenue.MARKETS
        for page in revenue.PAGES
    }
    marks = ",".join("?" * len(pages))
    evenings: dict[date, dict[tuple[str, int], tuple[Any, ...]]] = {}
    for endpoint, path, sha256, collected in con.execute(
        "SELECT endpoint, payload_path, sha256, collected_at FROM raw_payloads "
        f"WHERE source = 'mops' AND endpoint IN ({marks}) ORDER BY collected_at, id",
        list(pages),
    ):
        at = datetime.fromisoformat(collected)
        at = (at if at.tzinfo else at.replace(tzinfo=timezone.utc)).astimezone(TAIPEI)
        if last_day is None or at.date() <= last_day:
            # The evening's last capture of a page.
            evenings.setdefault(at.date(), {})[pages[endpoint]] = (at, path, sha256)
    nights, left_out = [], []
    for day, found in sorted(evenings.items()):
        night = Night(day, {}, {}, {})
        problem = None if len(found) == len(pages) else f"{len(found)} pages"
        for (market, page), (at, path, sha256) in sorted(found.items()):
            try:
                content = read_raw_file(payload_file(path))
                if hashlib.sha256(content).hexdigest() != sha256:
                    raise ValueError("sha256 differs")
                html = json.loads(content)["html"]
                rows = revenue.parse_page(html, market, month, page)
            except revenue.NoDataPage:
                rows = []
            except (OSError, ValueError, KeyError, revenue.OfficialDataError) as exc:
                problem = f"{market} _{page}: {type(exc).__name__}: {exc}"
                continue
            night.captured[market, page] = at
            for row in rows:
                night.companies[market, row.symbol] = page
                night.values[market, row.symbol] = (
                    row.revenue,
                    row.cumulative_revenue,
                )
        if problem:
            left_out.append(f"{month.label} {day}: {problem}")
        else:
            nights.append(night)
    return nights, left_out


def newly_listed(previous_month: list[Night], day: date) -> set[tuple[str, str]]:
    """Companies new on the previous month's page on DAY against its night before."""

    for before, night in zip(previous_month, previous_month[1:]):
        if night.day == day:
            return set(night.companies) - set(before.companies)
    return set()


# --- compare ----------------------------------------------------------------------------


def days_between(first: date, last: date) -> list[date]:
    return [first + timedelta(days=n) for n in range((last - first).days + 1)]


def match(
    symbol: str,
    after: datetime,
    until: datetime,
    rows: list[Filing],
    month: tuple[int, int],
    lag: timedelta = PAGE_LAG,
) -> str:
    """How the list has one company that the old site first showed at UNTIL.

    ``listed``; ``listed_lag`` (only in the LAG before AFTER);
    ``listed_earlier``; ``unread`` (a row whose subject or time does not read);
    ``listed_later``, ``other_month`` or ``absent``: missing.
    """

    own = [row for row in rows if row.kind == REVENUE and row.month in (None, month)]
    times = [row.at for row in own if row.at is not None]
    if any(after < at <= until or (not lag and at == after) for at in times):
        return "listed"
    if any(after - lag <= at <= after for at in times):
        return "listed_lag"
    if any(at < after for at in times):
        return "listed_earlier"
    if any(row.at is None for row in own) or any(
        row.kind == UNKNOWN and (row.at is None or after - lag <= row.at <= until)
        for row in rows
    ):
        return "unread"
    if times:
        return "listed_later"
    return "other_month" if any(row.kind == REVENUE for row in rows) else "absent"


MISSING = ("listed_later", "other_month", "absent")


def judge(
    nights: list[dict[str, Any]], list_only: int, deadline_passed: bool
) -> tuple[str, list[str]]:
    """The verdict and its reasons; NIGHTS have ``covered``, ``expected``,
    ``missing`` and ``unread`` (counts).

    In this order: 不行 (only what is surely missing on covered nights counts, so what
    the other nights lack cannot change it), then 判不了, then 可以取代.
    """

    covered = [night for night in nights if night["covered"]]
    missing = sum(night["missing"] for night in covered)
    worst = max((night["missing"] for night in covered), default=0)
    if missing > MAX_MISSING or worst > MAX_MISSING_NIGHT:
        return FAILS, [
            f"缺 {missing} 家（上限 {MAX_MISSING}），單晚最多 {worst} 家（上限 {MAX_MISSING_NIGHT}）"
        ]
    reasons = []
    if not deadline_passed:
        reasons.append("舊站的頁還沒收到申報期限之後")
    if len(covered) < MIN_NIGHTS:
        reasons.append(f"有涵蓋的只有 {len(covered)} 晚（至少 {MIN_NIGHTS}）")
    peak = max(nights, key=lambda night: night["expected"], default=None)
    if peak is not None and not peak["covered"]:
        reasons.append(f"新增最多的 {peak['day']} 沒有涵蓋")
    compared = sum(night["expected"] for night in covered)
    if compared < MIN_COMPANIES:
        reasons.append(f"只比到 {compared} 家（至少 {MIN_COMPANIES}）")
    unread = sum(night["unread"] for night in covered)
    worst = max((night["missing"] + night["unread"] for night in covered), default=0)
    if missing + unread > MAX_MISSING or worst > MAX_MISSING_NIGHT:
        reasons.append(f"缺 {missing} 家，另有 {unread} 家的列認不得，合計超過上限")
    if list_only > MAX_LIST_ONLY:
        reasons.append(f"只有清單有的 {list_only} 家（上限 {MAX_LIST_ONLY}）")
    if reasons:
        return UNDECIDED, reasons
    return REPLACES, [f"{len(covered)} 晚、{compared} 家，缺 {missing} 家"]


def compare(
    nights: list[Night], previous_month: list[Night], month: Any, lists: Lists | None
) -> dict[str, Any]:
    from worker.monthly_revenue import MARKETS, nominal_deadline

    by_symbol: dict[str, list[Filing]] = {}
    for row in lists.every() if lists else ():
        by_symbol.setdefault(row.symbol, []).append(row)
    target = (month.year, month.month)
    opened = datetime.combine(month.next().first_day, time(0), TAIPEI)
    report: list[dict[str, Any]] = []
    before: Night | None = None
    for night in nights:
        known = before.companies if before else {}
        new = sorted(set(night.companies) - set(known))
        gone = sorted(set(known) - set(night.companies))
        listed = newly_listed(previous_month, night.day) & set(new)
        expected = [key for key in new if key not in listed]
        item: dict[str, Any] = {
            "day": night.day.isoformat(),
            "captured": min(night.captured.values()).strftime("%H:%M:%S"),
            "total": {m: sum(k[0] == m for k in night.companies) for m in MARKETS},
            "new": {m: sum(k[0] == m for k in new) for m in MARKETS},
            "newly_listed": [symbol for _, symbol in sorted(listed)],
            "gone": [symbol for _, symbol in gone],
            "corrected": [
                symbol
                for market, symbol in sorted(set(known) & set(night.companies))
                if before
                and before.values[market, symbol] != night.values[market, symbol]
            ],
            "expected": len(expected),
        }
        if lists is not None:
            needed = days_between(before.day if before else opened.date(), night.day)
            uncovered = [d.isoformat() for d in needed if d not in lists.covered]
            outcomes: Counter[str] = Counter()
            companies: list[dict[str, Any]] = []
            for market, symbol in expected:
                page = (market, night.companies[market, symbol])
                outcome = match(
                    symbol,
                    before.captured[page] if before else opened,
                    night.captured[page],
                    by_symbol.get(symbol, []),
                    target,
                    PAGE_LAG if before else timedelta(0),
                )
                outcomes[outcome] += 1
                if outcome not in ("listed", "listed_lag"):
                    times = [r.at for r in by_symbol.get(symbol, []) if r.at]
                    companies.append(
                        {
                            "symbol": symbol,
                            "market": market,
                            "night": night.day.isoformat(),
                            "outcome": outcome,
                            "first_in_list": (
                                min(times).isoformat() if times else None
                            ),
                        }
                    )
            item.update(
                covered=not uncovered,
                days_without_list=uncovered,
                missing=sum(outcomes[name] for name in MISSING),
                unread=outcomes["unread"],
                outcomes=dict(outcomes),
                not_listed_that_night=companies,
            )
        report.append(item)
        before = night
    result: dict[str, Any] = {"month": month.label, "nights": report}
    if before is not None:
        result["sum_of_new_equals_last_total"] = {
            m: sum(item["new"][m] for item in report) == report[-1]["total"][m]
            for m in MARKETS
        }
    if lists is None:
        return result
    on_page = {symbol for _, symbol in before.companies} if before else set()
    end = min(before.captured.values()) - PAGE_LAG if before else opened
    only = sorted(
        {
            row.symbol
            for name in ("sii", "otc")  # ``all`` also has 興櫃 and 公開發行
            for row in lists.rows[name]
            if row.kind == REVENUE
            and row.month in (None, target)
            and row.at is not None
            and opened <= row.at <= end
            and row.symbol not in on_page
        }
    )
    passed = before is not None and before.day >= nominal_deadline(month)
    verdict, reasons = judge(report, len(only), passed)
    subjects = Counter((row.kind, row.subject) for row in lists.every())
    result.update(
        verdict=verdict,
        reasons=reasons,
        only_in_list=only,
        list_rows={name: len(rows) for name, rows in lists.rows.items()},
        rows_vanished_during_a_day=lists.vanished,
        rows_not_in_all=lists.not_in_all,
        rows_without_time=sum(row.at is None for row in lists.every()),
        subjects=[
            {"kind": kind, "subject": subject, "rows": count}
            for (kind, subject), count in subjects.most_common(40)
        ],
    )
    return result


def differently(lists: Lists, rules: Rules) -> list[dict[str, Any]]:
    """The subjects RULES read as another kind than LISTS did, with their rows."""

    rows = Counter((row.subject, row.kind) for row in lists.every())
    return [
        {"subject": subject, "before": kind, "after": after, "rows": count}
        for (subject, kind), count in rows.most_common()
        if (after := subject_kind(subject, rules)) != kind
    ]


def months_differently(before: Lists, after: Lists) -> list[dict[str, Any]]:
    """The subjects whose month differs between two readings of the same rows."""

    def label(month: tuple[int, int] | None) -> str | None:
        return f"{month[0]}-{month[1]:02d}" if month else None

    # A reading gives one subject one month.
    months = {row.subject: row.month for row in after.every()}
    rows = Counter((row.subject, row.month) for row in before.every())
    ranked = sorted(rows.items(), key=lambda item: (-item[1], item[0][0]))
    return [
        {
            "subject": subject,
            "before": label(month),
            "after": label(months[subject]),
            "rows": count,
        }
        for (subject, month), count in ranked
        if months[subject] != month
    ]


# --- command line -----------------------------------------------------------------------


def _times(text: str) -> tuple[time, ...]:
    return tuple(time.fromisoformat(part) for part in text.split(","))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    ask = commands.add_parser("collect", help="ask today's list every day of a period")
    ask.add_argument("--out", required=True, type=Path)
    ask.add_argument("--start", required=True, type=date.fromisoformat)
    ask.add_argument("--end", required=True, type=date.fromisoformat)
    ask.add_argument(
        "--times", type=_times, default=SLOTS, help="Taipei HH:MM,HH:MM (for a trial)"
    )
    look = commands.add_parser(
        "compare", help="the old site's new companies, night by night"
    )
    look.add_argument("--db", required=True, type=Path)
    look.add_argument("--month", required=True, help="the revenue month, YYYY-MM")
    look.add_argument("--list", type=Path, help="a collect's --out")
    look.add_argument(
        "--subject-rules", type=Path, help="other subject words, a JSON file"
    )
    look.add_argument(
        "--compact-month",
        action="store_true",
        help="read the month of revenue subjects like 11512-",
    )
    look.add_argument("--end", type=date.fromisoformat, help="the last night read")
    return parser


def _refuse(problem: str) -> int:
    print(json.dumps({"refused": [problem]}, ensure_ascii=False))
    return STOPPED


def _interrupt(*_: Any) -> None:
    raise Interrupted


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "collect":
        if args.end < args.start:
            return _refuse("--end is before --start")
        try:
            plan = slots(args.start, args.end, args.times)
        except ValueError as exc:
            return _refuse(str(exc))
        # PID 1 of a container has no default SIGTERM action.
        signal.signal(signal.SIGTERM, _interrupt)
        return collect(args.out, plan)
    sys.path.insert(0, str(HERE))
    from audit_lib import connect
    from worker.monthly_revenue import Month

    if not args.db.is_file():
        return _refuse(f"{args.db} is not a file")
    if args.list and not (args.list / REQUESTS_NAME).is_file():
        return _refuse(f"{args.list} has no {REQUESTS_NAME}")
    if args.subject_rules and not args.list:
        return _refuse("--subject-rules needs --list")
    if args.compact_month and not args.list:
        return _refuse("--compact-month needs --list")
    try:
        rules = read_rules(args.subject_rules) if args.subject_rules else None
    except (OSError, ValueError) as exc:
        return _refuse(str(exc))
    month = Month.parse(args.month)
    con = connect(args.db)
    try:
        nights, left_out = read_nights(con, month, args.end)
        previous, previous_left_out = read_nights(con, month.previous(), args.end)
    finally:
        con.close()
    since = month.next().first_day
    lists = read_lists(args.list, since) if args.list else None
    result = compare(nights, previous, month, lists)
    if rules is not None or args.compact_month:
        again = read_lists(args.list, since, rules or SUBJECT_RULES, args.compact_month)
        after = compare(nights, previous, month, again)
        changed: dict[str, Any] = {}
        if rules is not None:
            changed["subjects_read_differently"] = differently(lists, rules)
        if args.compact_month:
            changed["months_read_differently"] = months_differently(lists, again)
        result = {
            "verdict_before": result["verdict"],
            "verdict_after": after["verdict"],
            **changed,
            "before": result,
            "after": after,
        }
    result["left_out"] = left_out + previous_left_out
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return DONE


if __name__ == "__main__":
    raise SystemExit(main())
