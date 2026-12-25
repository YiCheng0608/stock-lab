"""Machine checks for the five main pages (Issue #243).

    python tools/verify/page_checks.py --api <API origin> --web <preview origin> \\
        --db <stock.db> --out <directory> [--fixture] [--pages today,news,...]

Runs every check that ``.claude/skills/verify-stock-lab/features/*.md`` labels
``CI`` against a running API and a vite preview that forwards ``/api`` to it:
fetches the page APIs, takes screenshots with ``tools/ops/screenshot.cjs``
(Chromium/Chrome/Edge; ``--browser`` or ``$SCREENSHOT_BROWSER``) and compares
the page text with the API and with ``db_facts.py`` on ``--db`` (read-only).
The origins also come from ``$VERIFY_API_URL`` and ``$VERIFY_WEB_URL``.

``--fixture`` is for the fixture database of ``tools/verify/fixture_db.py``: each
page also gets an ``API`` check comparing its APIs with
``fixture_data.EXPECTED``, and the stocks checks also run on the no-data stock
``fixture_data.NO_DATA_STOCK``.  It imports ``fixture_data``, so ``backend/``'s
requirements must be installed.

Each page also gets a ``回應`` check (Issue #1824): no ``/api/`` answer of any of its
screenshots, those a retake replaced included, was a 5xx or took over SLOW_API_S.

Each check ends 通過, 失敗 or 無法判定 (Issue #251): 無法判定 when an API was not
200, a screenshot was not ready, or an upstream check (``OWNERS``, ``after``)
did not pass; 無法判定 is never counted as 失敗.  The stocks checks run on E/S
picked from today's #1 group, else candidate #1, else the first listed stock.
The checks that features label ``人工`` get their samples, picked by the rules
written in ``MANUAL``, in ``<out>/manual/<code>.json`` for an agent to judge.

Writes ``<out>/api/*.json``, ``<out>/shots/*.png|txt|jsonl``, ``<out>/manual/``,
``<out>/results.json``, ``<out>/summary.md`` and ``<out>/status.md`` (the same
tables without the evidence, for runs on private data) and prints one line per check.
Exit 0 when no check failed (a matching, unexpired ``KNOWN_FAILURES`` entry may
fail; with ``--fixture`` no check may be 無法判定 either), 1 when one did, 2 when the
features files and ``CHECKS``/``MANUAL`` disagree or ``--g7`` finds the program
is not the committed tip of G7_REF (the release branch).

    python tools/verify/page_checks.py --mask-evidence <out>

is the step before ``tools/ops/push_pr_assets.sh --dir <out>`` (#943): news text such as
「開盤」 and a number reads as a Fugle quote to ``tools/ops/quote_guard.py``, and the hook
refuses the push. It masks only the hit values of the files that would be pushed, keeps
each original under ``<out>/.private/unmasked/`` (hidden: not pushed) and leaves
``results.json``'s states as the run decided them on the original values
(``mask_evidence``).
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Any, Callable

ROOT = Path(__file__).resolve().parents[2]
SKILL = ROOT / ".claude" / "skills" / "verify-stock-lab"
FEATURES = SKILL / "features"
SCREENSHOT = ROOT / "tools" / "ops" / "screenshot.cjs"
PAGES = ("today", "news", "themes", "stocks", "actions")
# The branch the scheduled jobs run during the V1 acceptance window (docs/ops/SCHEDULING.md).
G7_REF = "origin/release/v1"
TAIPEI = timezone(timedelta(hours=8))


@dataclass(frozen=True)
class Known:
    """A known product defect: the Issue, a fragment of the failure message it causes
    and the last Taipei day (ISO date) the entry counts."""

    issue: str
    match: str
    expires: str

    def expired(self, now: datetime) -> bool:
        return now.astimezone(TAIPEI).date() > date.fromisoformat(self.expires)


# A check that fails because of a known product defect: reported, but it does not
# fail the run.  Only a failure whose message contains ``match`` is the known one;
# any other failure of the check fails as usual (#251: T6 failed on U+00A0 while
# listed for #233).  When it passes the run fails, so the entry goes with the fix;
# after ``expires`` the entry no longer counts, so it cannot stay unfixed (#311).
# Registering: .claude/skills/verify-stock-lab/features/README.md (已知失敗).
KNOWN_FAILURES: dict[tuple[str, str], Known] = {}
KNOWN_ISSUE = re.compile(r"https://github\.com/YiCheng0608/stock-lab/issues/[0-9]+")
KNOWN_DAYS = 30  # the longest an entry counts after the day it was added
ISO_DATE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")


def known_problems(
    entries: dict[tuple[str, str], Any], added: Callable[[tuple[str, str]], date]
) -> list[str]:
    """Each entry names a CI check, an Issue URL, a message fragment and an ISO
    ``expires`` at most ``KNOWN_DAYS`` after ``added(key)``, the day it was added."""

    problems = []
    for (page, code), entry in entries.items():
        name = f"KNOWN_FAILURES {page} {code}"
        if code not in CHECKS.get(page, {}):
            problems.append(f"{name}：不是 CHECKS 裡的檢查")
        if not KNOWN_ISSUE.fullmatch(str(getattr(entry, "issue", ""))):
            problems.append(f"{name}：issue 要是 stock-lab 的 Issue 連結")
        if not getattr(entry, "match", ""):
            problems.append(f"{name}：缺 match")
        expires = getattr(entry, "expires", None)
        try:
            if not ISO_DATE.fullmatch(expires):
                raise ValueError(expires)
            last = date.fromisoformat(expires)
        except (TypeError, ValueError):
            problems.append(f"{name}：缺 expires 或不是 YYYY-MM-DD（{expires!r}）")
            continue
        start = added((page, code))
        if not start <= last <= start + timedelta(days=KNOWN_DAYS):
            problems.append(
                f"{name}：expires {last} 要在加入日 {start} 起 {KNOWN_DAYS} 天內"
            )
    return problems


API_ATTEMPTS = 3
API_TIMEOUT_S = 30
SHOT_ATTEMPTS = 2
# A page's /api/ answer over this fails the page's 回應 check (#1824); 10 s itself does not.
SLOW_API_S = 10
SHOT_TIMEOUT_S = 240
# Screenshots taken at once when --jobs is not given (#609): the fixture database answers
# fast, but four browsers on a real-data copy can exhaust the API's connection pool when
# another long container shares the host (#606: 35 pool timeouts, G1/S1/A1 failed).
FIXTURE_JOBS = 4
REAL_JOBS = 1


# ---- features labels ----

CHECK_ROW = re.compile(r"^\| ([A-Z][0-9]+) \| ([^|]*?) \|", re.M)


def feature_checks(features: Path = FEATURES) -> dict[str, dict[str, str]]:
    """Page -> check code -> its 類型 cell (``CI`` or ``人工``) in the 檢查 table."""

    result = {}
    for page in PAGES:
        text = (features / f"{page}.md").read_text(encoding="utf-8")
        section = text.split("\n## 檢查\n", 1)[1].split("\n## ", 1)[0]
        result[page] = dict(CHECK_ROW.findall(section))
    return result


def registry_problems(
    labels: dict[str, dict[str, str]],
    checks: dict[str, dict[str, Any]],
    manual: dict[str, dict[str, Any]] | None = None,
) -> list[str]:
    """Every CI check needs an implementation and every 人工 check a sampler (``MANUAL``), and back."""

    manual = MANUAL if manual is None else manual
    problems = []
    for page in PAGES:
        page_labels = labels.get(page, {})
        for code, kind in page_labels.items():
            if kind not in ("CI", "人工"):
                problems.append(f"{page}.md {code}: 類型 is {kind!r}, not CI or 人工")
            elif kind == "CI" and code not in checks.get(page, {}):
                problems.append(f"{page}.md {code}: labeled CI but not implemented")
            elif kind == "人工" and code not in manual.get(page, {}):
                problems.append(f"{page}.md {code}: labeled 人工 but has no sampler")
        for code in checks.get(page, {}):
            if page_labels.get(code) != "CI":
                problems.append(
                    f"{page} {code}: implemented but {page}.md does not label it CI"
                )
        for code in manual.get(page, {}):
            if page_labels.get(code) != "人工":
                problems.append(
                    f"{page} {code}: sampled but {page}.md does not label it 人工"
                )
    return problems


# ---- page text ----


# Any whitespace but tab: U+3000, U+00A0 (a news title's NBSP shows as a plain
# space in the browser, Issue #249) and the other Unicode spaces.
SPACES = re.compile(r"[^\S\t]+")


def normalize(line: str) -> str:
    """The SKILL's whitespace rule: runs of non-tab whitespace become one space; tabs stay."""

    return SPACES.sub(" ", line).strip(" ")


def slash(day: str) -> str:
    """``YYYY-MM-DD`` (or a timestamp starting with it) -> ``YYYY/MM/DD``."""

    return day[:10].replace("-", "/")


TIME_LINE = re.compile(r"^(發布於|事件於|事件日) |^來源時間(待核實|未提供)$")
DATE_LINE = re.compile(r"^資料日 ([0-9]{4}/[0-9]{2}/[0-9]{2})$")
CANDIDATE_DISCLAIMER = (
    "由 AI 依上方規則數值、理由與關聯新聞撰寫的推論，不是買賣建議；價位以規則數值為準。"
)
AI_ENTRY, AI_ENTRY_NONE = "AI 推論 ▸", "AI 說明 ▸"  # candidateAiEntry (#276)


@dataclass
class Text:
    """One screenshot's page text: the non-blank lines, normalized, with line numbers."""

    name: str
    raw: str
    lines: list[str] = field(default_factory=list)
    numbers: list[int] = field(default_factory=list)

    def __post_init__(self) -> None:
        for number, line in enumerate(self.raw.splitlines(), start=1):
            value = normalize(line)
            if value.strip():
                self.lines.append(value)
                self.numbers.append(number)

    # Expected lines come from API strings, so they get the same whitespace rule.
    def has(self, line: str) -> bool:
        return normalize(line) in self.lines

    def find(self, line: str, start: int = 0) -> int:
        """Index of the first whole line equal to ``line`` at or after ``start``; -1 if none."""

        try:
            return self.lines.index(normalize(line), start)
        except ValueError:
            return -1

    def find_where(self, predicate: Callable[[str], bool], start: int = 0) -> int:
        return next(
            (i for i in range(start, len(self.lines)) if predicate(self.lines[i])), -1
        )

    def after(self, index: int, offset: int = 1) -> str | None:
        """The ``offset``-th non-blank line after ``index``."""

        if index < 0 or index + offset >= len(self.lines):
            return None
        return self.lines[index + offset]

    def count(self, predicate: Callable[[str], bool]) -> int:
        return sum(1 for line in self.lines if predicate(line))

    def at(self, index: int) -> str:
        return f"{self.name} 第 {self.numbers[index]} 行" if index >= 0 else self.name


# ---- results ----


PASS, FAIL, UNDETERMINED = "通過", "失敗", "無法判定"


class CheckError(Exception):
    """A check that did not pass; the message is the evidence."""


class Fail(CheckError):
    """A failed check: expected vs actual."""


class Undetermined(CheckError):
    """A check that could not run: an API was not 200 or a screenshot was not ready."""

    def __str__(self) -> str:
        return f"無法判定：{super().__str__()}"


class Environment(Undetermined):
    """A check that could not run because the API answered 5xx or timed out (#609).

    For a screenshot: the shot still had an ``/api/`` 5xx after one serial retake and
    a direct GET of each such URL then answered 200, so the page was not at fault.
    """

    def __str__(self) -> str:
        return f"無法判定（環境）：{self.args[0]}"


class Upstream(Undetermined):
    """A check that could not run because its upstream check did not pass or has no value."""

    def __init__(self, upstream: str, reason: str) -> None:
        super().__init__(reason)
        self.upstream = upstream

    def __str__(self) -> str:
        return f"無法判定（上游 {self.upstream}）：{self.args[0]}"


def expect(condition: bool, message: str) -> None:
    if not condition:
        raise Fail(message)


@dataclass
class Result:
    page: str
    code: str
    state: str  # PASS, FAIL or UNDETERMINED
    detail: str
    subject: str = ""
    known: str | None = None  # the Issue of the matching KNOWN_FAILURES entry
    upstream: str | None = None  # the upstream check an undetermined result waits on
    environment: bool = False  # undetermined: the API answered 5xx or timed out (#609)

    @property
    def status(self) -> str:
        if self.known:
            return "失敗（已知）" if self.state == FAIL else "失敗（已知失敗卻通過）"
        return self.state

    @property
    def failed(self) -> bool:
        # A known failure that passes fails the run, so KNOWN_FAILURES stays current.
        return self.state == PASS if self.known else self.state == FAIL

    @property
    def undetermined(self) -> bool:
        return self.state == UNDETERMINED

    @property
    def label(self) -> str:
        return f"{self.code}（{self.subject}）" if self.subject else self.code


# ---- the run ----


def _load(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


db_facts = _load(SKILL / "db_facts.py", "db_facts")


# A failed /api/ response a screenshot saw, as screenshot.cjs reports it:
# "504 http://web:8080/api/dashboard" -> status 504, path "dashboard".
API_5XX = re.compile(r"^(5\d\d) \S*?/api/(\S+)$")


def api_5xx(meta: dict) -> list[tuple[int, str]]:
    """The ``/api/`` 5xx responses of one screenshot width, as (status, path)."""

    hits = []
    for entry in meta.get("httpErrors") or []:
        match = API_5XX.match(entry)
        if match:
            hits.append((int(match[1]), match[2]))
    return hits


API_URL = re.compile(r"^https?://[^/]+/api/(\S+)$")


def bad_answers(meta: dict) -> list[str]:
    """One screenshot width's ``/api/`` answers that were a 5xx or took over SLOW_API_S (#1824).

    ``apiRequests`` has the slowest requests whatever became of them and ``pendingRequests``
    those the wait gave up on; a 5xx past the end of ``apiRequests`` is still in ``httpErrors``."""

    found: list[str] = []
    named: set[str] = set()

    def add(path: str, status: int | None, seconds: float | None) -> None:
        named.add(path)
        found.append(
            f"/api/{path} {status or '沒有回應'}"
            + (f" {seconds:g} 秒" if seconds is not None else "（耗時未列）")
        )

    for request in meta.get("apiRequests") or []:
        match = API_URL.match(request["url"])
        status, seconds = request["status"], request["seconds"]
        if match and ((status or 0) >= 500 or seconds > SLOW_API_S):
            add(match[1], status, seconds)
    for request in meta.get("pendingRequests") or []:
        match = API_URL.match(request["url"])
        if match and match[1] not in named and request["seconds"] > SLOW_API_S:
            add(match[1], None, request["seconds"])
    for status, path in api_5xx(meta):
        if path not in named:
            add(path, status, None)
    return found


def http_complete(meta: dict) -> bool:
    """Whether ``httpErrors`` lists every failed response (screenshot.cjs caps the list
    and reports ``httpErrorCount``); a cut list may hide a 404 or a broken URL."""

    shown = len(meta.get("httpErrors") or [])
    return meta.get("httpErrorCount", shown) <= shown


def other_problems(meta: dict) -> list[str]:
    """A width's problems other than /api/ 5xx and not-ready, for the summary of a retake."""

    problems = []
    other = [e for e in meta.get("httpErrors") or [] if not API_5XX.match(e)]
    if other:
        problems.append(f"httpErrors {other}")
    if not http_complete(meta):
        problems.append(f"httpErrors 共 {meta['httpErrorCount']} 筆，清單截斷")
    if meta.get("consoleErrors"):
        problems.append(f"consoleErrors {meta['consoleErrors']}")
    if meta.get("overflow"):
        problems.append("橫向捲動")
    return problems


def slug(path: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", path).strip("-")


@dataclass
class Shot:
    name: str
    path: str  # under the preview origin, e.g. "/stocks/TWSE/9101"
    widths: tuple[int, ...] = (1280, 390)
    clicks: tuple[str, ...] = ()
    types: tuple[
        str, ...
    ] = ()  # "<css>=<text>", typed after the clicks (screenshot.cjs --type, Issue 1667)


@dataclass
class Stock:
    """The instrument a stocks check runs on, and its screenshot name prefix."""

    exchange: str
    symbol: str
    prefix: str = "stock"

    @property
    def label(self) -> str:
        return f"{self.exchange} {self.symbol}"


class Run:
    def __init__(
        self,
        api: str,
        web: str,
        db: Path,
        out: Path,
        browser: str | None = None,
        now: datetime | None = None,
    ) -> None:
        self.api_base = api.rstrip("/")
        self.web_base = web.rstrip("/")
        self.db = db
        self.out = out
        self.browser = browser
        self.now = now or datetime.now(TAIPEI)
        self.responses: dict[str, tuple[int, Any]] = {}
        self.shots: dict[str, dict[int, dict]] = {}
        self._facts: dict[tuple, dict] = {}
        # (page, code, stock label or "") -> result, as run_page records them
        self.done: dict[tuple[str, str, str], Result] = {}
        self._stock: Stock | CheckError | None = None
        self.picked = ""  # where E/S came from, for the summary
        # #609: the API's 5xx/timeouts seen during the run, the shots retaken for them
        # (name -> no /api/ 5xx left) and the direct GETs of the URLs still 5xx (path -> status).
        self.env_hits: list[dict] = []
        self.retaken: dict[str, bool] = {}
        self.rechecked: dict[str, int] = {}
        # A retaken shot that came back clean: the first take's other problems, for the summary.
        self.replaced: dict[str, list[str]] = {}
        # #1824: every width of every screenshot.cjs call, those a retry or a retake replaced
        # included (shot -> per call, each width's JSON line or None), and the shots of each page.
        self.takes: dict[str, list[dict[int, dict | None]]] = {}
        self.page_shots: dict[str, list[str]] = {}
        # Off with --fixture: no other container competes there, so a 5xx is a signal
        # and fails as before (#609 review).
        self.env_checks = True
        for sub in ("api", "shots"):
            (out / sub).mkdir(parents=True, exist_ok=True)

    # -- API --

    def get(self, path: str, name: str | None = None) -> Any:
        """GET ``/api/<path>`` once per run (saved to api/<name>); Undetermined when not 200."""

        if path not in self.responses:
            self.responses[path] = self._fetch(path)
            status, payload = self.responses[path]
            if self.env_checks and (status >= 500 or status == 0):
                self.env_hits.append(
                    {
                        "source": "api",
                        "where": "run.get",
                        "status": status,
                        "path": path,
                    }
                )
            target = self.out / "api" / (name or f"{slug(path)}.json")
            target.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2)
                if status == 200
                else f"HTTP {status}\n{payload}",
                encoding="utf-8",
            )
        status, payload = self.responses[path]
        if self.env_checks and (status >= 500 or status == 0):
            raise Environment(f"/api/{path} 回 {status}")
        if status != 200:
            raise Undetermined(f"/api/{path} 回 {status}")
        return payload

    def _fetch(self, path: str) -> tuple[int, Any]:
        url = f"{self.api_base}/api/{path}"
        last: tuple[int, Any] = (0, "")
        for attempt in range(1, API_ATTEMPTS + 1):
            try:
                with urllib.request.urlopen(url, timeout=API_TIMEOUT_S) as response:
                    return response.status, json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as error:
                last = (error.code, error.read().decode("utf-8", "replace")[:2000])
                if error.code < 500:
                    return last
            except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
                last = (0, str(error))
            time.sleep(attempt)
        return last

    def facts(self, stock: Stock | None = None) -> dict:
        key = (stock.exchange, stock.symbol) if stock else ()
        if key not in self._facts:
            self._facts[key] = db_facts.facts(self.db, key or None)
            name = f"facts-{stock.prefix}.json" if stock else "facts.json"
            (self.out / name).write_text(
                json.dumps(self._facts[key], ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        return self._facts[key]

    # -- screenshots --

    def shoot(self, shot: Shot, attempts: int = SHOT_ATTEMPTS) -> dict[int, dict]:
        """Run screenshot.cjs once per shot (retried when a width is not ready)."""

        if shot.name in self.shots:
            return self.shots[shot.name]
        shots_dir = self.out / "shots"
        command = [
            "node",
            str(SCREENSHOT),
            "--url",
            f"{self.web_base}{shot.path}",
            "--out",
            str(shots_dir),
            "--name",
            shot.name,
            "--widths",
            ",".join(str(width) for width in shot.widths),
        ]
        for selector in shot.clicks:
            command += ["--click", selector]
        for typed in shot.types:
            command += ["--type", typed]
        if self.browser:
            command += ["--browser", self.browser]
        results: dict[int, dict] = {}
        for attempt in range(1, attempts + 1):
            stdout, stderr = self._screenshot(command)
            with open(shots_dir / f"{shot.name}.jsonl", "a", encoding="utf-8") as log:
                log.write(stdout)
            results = {}
            for line in stdout.splitlines():
                if line.startswith("{"):
                    meta = json.loads(line)
                    results[meta["width"]] = meta
            self.takes.setdefault(shot.name, []).append(
                {width: results.get(width) for width in shot.widths}
            )
            for width in shot.widths:
                results.setdefault(
                    width,
                    {"width": width, "ready": False, "error": stderr.strip()[-500:]},
                )
            if all(meta.get("ready") for meta in results.values()):
                break
            if attempt < attempts:
                print(
                    f"screenshot {shot.name}: not ready, retrying ({stderr.strip()[-200:]})",
                    file=sys.stderr,
                )
        self.shots[shot.name] = results
        return results

    def _screenshot(self, command: list[str]) -> tuple[str, str]:
        """One screenshot.cjs run: its stdout (JSON lines) and stderr."""

        try:
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                timeout=SHOT_TIMEOUT_S,
            )
            return completed.stdout, completed.stderr
        except subprocess.TimeoutExpired as error:
            stdout = error.stdout or ""
            stdout = stdout.decode() if isinstance(stdout, bytes) else stdout
            return stdout, f"screenshot.cjs timed out after {SHOT_TIMEOUT_S} s"

    def retake(self, shots: list[Shot]) -> None:
        """#609: retake, one at a time and once, each shot that saw an ``/api/`` 5xx;
        then GET each URL still 5xx directly, so ``env_reason`` can tell a busy host
        (the GET answers 200) from a broken API (it does not).  Not with --fixture."""

        if not self.env_checks:
            return
        for shot in shots:
            first = self.shoot(shot)
            if not any(api_5xx(meta) for meta in first.values()):
                continue
            self._record(shot, first, "截圖")
            self.shots.pop(shot.name, None)
            again = self.shoot(shot, attempts=1)
            self._record(shot, again, "重截")
            left = {path for meta in again.values() for _, path in api_5xx(meta)}
            self.retaken[shot.name] = not left
            other = [
                f"{shot.name}-{width} {problem}"
                for width, meta in first.items()
                for problem in other_problems(meta)
            ]
            if not left and other:
                self.replaced[shot.name] = other
            for path in sorted(left - set(self.rechecked)):
                self.rechecked[path] = self._fetch(path)[0]

    def _record(self, shot: Shot, metas: dict[int, dict], source: str) -> None:
        for width, meta in metas.items():
            for status, path in api_5xx(meta):
                self.env_hits.append(
                    {
                        "source": source,
                        "where": f"{shot.name}-{width}",
                        "status": status,
                        "path": path,
                    }
                )

    def env_reason(self, meta: dict) -> str | None:
        """The /api/ 5xx of a screenshot width when each answered 200 to a direct GET
        (the host was busy, #609); None when there is none, one is still not 200, the
        httpErrors list was cut (``http_complete``) or the run is on the fixture database."""

        hits = api_5xx(meta)
        if not self.env_checks or not http_complete(meta):
            return None
        if not hits or any(self.rechecked.get(path) != 200 for _, path in hits):
            return None
        seen = dict.fromkeys(f"{status} /api/{path}" for status, path in hits)
        return f"截圖時 API {'、'.join(seen)}，直接 GET 回 200"

    def environment(self, jobs: int, results: list[Result]) -> dict:
        """What summary.md opens with and environment.json holds (#609)."""

        counts: dict[tuple[str, int], int] = {}
        for hit in self.env_hits:
            key = (hit["path"], hit["status"])
            counts[key] = counts.get(key, 0) + 1
        return {
            "jobs": jobs,
            "hits": len(self.env_hits),
            "screenshot_hits": sum(h["source"] != "api" for h in self.env_hits),
            "api_hits": sum(h["source"] == "api" for h in self.env_hits),
            "retaken": sorted(self.retaken),
            "recovered": sorted(name for name, ok in self.retaken.items() if ok),
            "replaced_problems": dict(sorted(self.replaced.items())),
            "rechecked": dict(sorted(self.rechecked.items())),
            "urls": [
                {"path": path, "status": status, "count": count}
                for (path, status), count in sorted(
                    counts.items(), key=lambda item: (-item[1], item[0])
                )
            ],
            "checks": [f"{r.page} {r.label}" for r in results if r.environment],
            "events": self.env_hits,
        }

    def text(self, shot: Shot, width: int = 1280) -> Text:
        meta = self.shoot(shot)[width]
        if not meta.get("ready"):
            reason = self.env_reason(meta)
            if reason:
                raise Environment(
                    f"{shot.name}-{width} 未 ready，{reason}" + pending_note(meta)
                )
            raise Undetermined(
                f"{shot.name}-{width} 未 ready"
                + (f"（{meta['error']}）" if meta.get("error") else "")
                + pending_note(meta)
                + (
                    f"，missingClicks {meta['missingClicks']}"
                    if meta.get("missingClicks")
                    else ""
                )
            )
        path = Path(meta["txt"])
        return Text(f"{shot.name}-{width}.txt", path.read_text(encoding="utf-8"))

    # -- values passed between pages (features/README.md) --

    def dashboard(self) -> dict:
        return self.get("dashboard", "dashboard.json")

    def today_board(self) -> dict:
        return self.get("themes?board=industry&limit=5", "today-board.json")

    def needs(self, value: str, found: Any, missing: str, subject: str = "") -> Any:
        """``found`` for a check that uses ``value``; Upstream when the owner did not pass or it is missing."""

        page, code = OWNERS[value]
        owner = self.done.get((page, code, subject))
        if owner is not None and owner.state != PASS:
            raise Upstream(owner.upstream or code, f"{code} {owner.status}")
        if not found:
            raise Upstream(code, missing)
        return found

    # The owners (T2, T4, T5) read the raw values and judge a missing one themselves.
    def raw_D(self) -> str | None:
        as_of = self.dashboard().get("as_of")
        return as_of[:10] if as_of else None

    def D(self) -> str:
        return self.needs("D", self.raw_D(), "dashboard.json 沒有 as_of（D）")

    def raw_B(self) -> str | None:
        return (self.today_board().get("meta") or {}).get("trading_date")

    def B(self) -> str:
        return self.needs(
            "B", self.raw_B(), "today-board.json 沒有 meta.trading_date（B）"
        )

    def T(self) -> tuple[str, str]:
        items = self.today_board().get("items") or []
        self.needs("T", items, "today-board.json 的 items 為空（T）")
        return items[0]["theme_id"], items[0]["display_name"]

    def theme_members(self) -> dict:
        theme_id, _ = self.T()
        return self.get(
            f"themes/{theme_id}/members?page=1&page_size=30&sort=turnover",
            "theme-members.json",
        )

    def stock(self) -> Stock:
        """E/S, picked once per run from the first source that has one (features/README.md)."""

        if self._stock is None:
            self._stock = self._pick()
        if isinstance(self._stock, CheckError):
            raise self._stock
        return self._stock

    def _pick(self) -> Stock | CheckError:
        skipped = []
        for source, pick in (
            ("今日榜", self._pick_from_board),
            ("今日名單", self._pick_from_candidates),
            ("市場列表", self._pick_from_list),
        ):
            try:
                stock, how = pick()
            except CheckError as error:
                skipped.append(f"{source}：{error.args[0]}")
                continue
            self.picked = how + (f"（略過 {'；'.join(skipped)}）" if skipped else "")
            return stock
        self.picked = "沒有可用的個股：" + "；".join(skipped)
        return Undetermined(self.picked)

    def _pick_from_board(self) -> tuple[Stock, str]:
        _theme_id, name = self.T()
        items = self.theme_members().get("items") or []
        if not items:
            raise Undetermined("theme-members.json 的 items 為空")
        stock = Stock(items[0]["exchange"], items[0]["symbol"])
        return stock, f"今日榜 #1 族群「{name}」的第一個成員"

    def _pick_from_candidates(self) -> tuple[Stock, str]:
        items = self.get("candidates", "candidates.json").get("items") or []
        if not items:
            raise Undetermined("candidates.json 的 items 為空")
        instrument = items[0]["instrument"]
        return Stock(instrument["exchange"], instrument["symbol"]), "今日名單 #1"

    def _pick_from_list(self) -> tuple[Stock, str]:
        items = self.get("stocks?page=1&page_size=30", "stocks.json").get("items") or []
        if not items:
            raise Undetermined("stocks.json 的 items 為空")
        instrument = items[0]["instrument"]
        return Stock(instrument["exchange"], instrument["symbol"]), "市場列表第一筆"


# The check that owns each value passed between checks (features/README.md 跨檔傳遞的值).
# A check using the value is 無法判定（上游 <owner>） when the value is missing or the
# owner did not pass, so one defect is one failure, not one per page (#251).
OWNERS: dict[str, tuple[str, str]] = {
    "D": ("today", "T2"),
    "B": ("today", "T4"),
    "T": ("today", "T5"),
    "I": ("stocks", "S8"),
}


# ---- shots per page ----


def today_shots(run: Run) -> list[Shot]:
    # The market page (/market, Issue 549) was split off the today page and is checked with it (features/today.md);
    # the page's second list, 主流族群前 20, is its own shot (?list=mainstream, Issue 769), and so is its
    # third, 接近年高前 20 (?list=h2, Issue 882), and its fourth, 盈餘殖利率前 20 (?list=x4, #1019).
    # 近 60 日入選過 of the third and fourth (?view=recent, #1021) are two more. The AI list's hold tab
    # (?list=hold, #1232) is one more; the page opens on the short tab.
    return [
        TODAY,
        touch_shot(TODAY),
        TODAY_AI_HOLD,
        TODAY_MAINSTREAM,
        TODAY_H2,
        TODAY_X4,
        TODAY_H2_RECENT,
        TODAY_X4_RECENT,
        MARKET,
        MARKET_TPEX,
        MARKET_TX,
    ]


def news_shots(run: Run) -> list[Shot]:
    shots = [
        Shot("news", "/news"),
        Shot("news-international", "/news?tab=international", (1280,)),
        Shot("news-official", "/news?tab=official", (1280,)),
    ]
    try:
        shots.append(Shot("news-detail", f"/news/{news_detail_id(run)}"))
    except CheckError:
        pass  # N6 reports the missing id
    return shots


def themes_shots(run: Run) -> list[Shot]:
    shots = [
        Shot("themes", "/themes"),
        Shot("themes-theme", "/themes?board=theme", (1280,)),
    ]
    try:
        shots.append(Shot("theme-detail", f"/themes/{run.T()[0]}"))
    except CheckError:
        pass
    return shots


def stock_shots(stock: Stock) -> dict[str, Shot]:
    url = f"/stocks/{stock.exchange}/{stock.symbol}"
    tabs = {
        tab: Shot(f"{stock.prefix}-{tab}", url, (1280,), (f"#stock-tab-{tab}",))
        for tab in ("chips", "financials", "research", "news", "data")
    }
    return {"main": Shot(stock.prefix, url), **tabs}


def stocks_shots(run: Run, stocks: list[Stock]) -> list[Shot]:
    shots = [Shot("stocks", "/stocks"), touch_shot(STOCKS)]
    try:
        shots.append(search_shot(run))
    except CheckError:
        pass  # S18 reports the missing directory row
    for stock in stocks:
        shots += stock_shots(stock).values()
        shots.append(touch_shot(stock_shots(stock)["main"]))
    return shots


def action_detail_shot(stock: Stock) -> Shot:
    """No click: /actions/E/S must land on the stock page's research tab (#278)."""

    return Shot("action-detail", f"/actions/{stock.exchange}/{stock.symbol}", (1280,))


def actions_shots(run: Run) -> list[Shot]:
    shots = [ACTIONS, touch_shot(ACTIONS), ACTIONS_LEGACY]
    try:
        shots.append(action_detail_shot(run.stock()))
    except CheckError:
        pass
    return shots


# ---- touch targets (Issue 1667, DESIGN_SYSTEM §8 觸控區) ----

TOUCH_WIDTHS = (360, 390, 430)
TOUCH_MIN_PX = 44  # TOUCH_MIN_PX in tools/ops/screenshot.cjs, --touch-target in frontend/src/styles/tokens.css


def touch_shot(base: Shot) -> Shot:
    """The page of a 1280/390 shot at the other two phone widths (360, 430)."""

    return Shot(f"{base.name}-touch", base.path, (360, 430), base.clicks, base.types)


SEARCH_ANNOUNCED = "檔符合，按上下鍵選取。"  # SUGGEST_COPY.count in frontend/src/components/NavSearch.tsx


def search_shot(run: Run) -> Shot:
    """The phone menu open with the navbar search's suggestions for the directory's first symbol."""

    payload = run.get("stocks?page=1&page_size=30", "stocks.json")
    items = payload.get("items") or []
    if not items:
        raise Undetermined("stocks.json 沒有列，無法替導覽列搜尋選代號")
    first = items[0].get("instrument") or items[0]
    return Shot(
        "search",
        "/stocks",
        TOUCH_WIDTHS,
        (".navbar-toggle",),
        (f".navbar-search input={first['symbol']}",),
    )


def touch_targets(run: Run, shots: list[Shot]) -> str:
    """Every main control at least 44 x 44 px at 360, 390 and 430 (screenshot.cjs touchTargets).

    A width not ready, or without the measurement (the probe threw: null), is 無法判定; --fixture counts that as a
    failure too. A width where nothing was measured fails (the probe saw no page).
    """

    problems = []
    measured = 0
    count = 0
    for shot in shots:
        for width, meta in sorted(run.shoot(shot).items()):
            if width not in TOUCH_WIDTHS:
                continue
            where = f"{shot.name}-{width}"
            if not meta.get("ready") or meta.get("missingClicks"):
                reason = run.env_reason(meta)
                if reason:
                    raise Environment(
                        f"{where} 未 ready，{reason}" + pending_note(meta)
                    )
                raise Undetermined(
                    f"{where} 未 ready {meta.get('missingClicks') or ''}".strip()
                    + pending_note(meta)
                )
            touch = meta.get("touchTargets")
            if touch is None:
                raise Undetermined(f"{where} 沒有 touchTargets 量測（探針失敗）")
            expect(touch.get("checked", 0) > 0, f"{where} 沒有量到任何觸控區")
            count += 1
            measured += touch["checked"]
            if touch["smallCount"]:
                shown = "、".join(
                    f"{item['tag']}.{item['className']}「{item['text']}」{item['width']}×{item['height']}"
                    for item in touch["small"]
                )
                more = (
                    f"（另 {touch['smallCount'] - len(touch['small'])} 個未列）"
                    if touch["smallCount"] > len(touch["small"])
                    else ""
                )
                problems.append(
                    f"{where} {touch['smallCount']} 個小於 {TOUCH_MIN_PX}×{TOUCH_MIN_PX}：{shown}{more}"
                    + font_note(meta)
                )
    expect(not problems, "；".join(problems))
    return f"{count} 張手機截圖（360／390／430）量 {measured} 個觸控區，全部 ≥ {TOUCH_MIN_PX}×{TOUCH_MIN_PX}"


def font_note(meta: dict) -> str:
    """Said when a width was measured in a fallback font (screenshot.cjs fonts, #1844)."""

    fonts = meta.get("fonts") or {}
    if fonts.get("loaded") is not False:
        return ""
    urls = "、".join([*(fonts.get("pending") or []), *(fonts.get("failed") or [])])
    return "（網頁字型沒載到，量的是替代字型" + (f"：{urls}" if urls else "") + "）"


def pending_note(meta: dict) -> str:
    """The requests a not-ready width still waited for (screenshot.cjs pendingRequests, #1351)."""

    pending = meta.get("pendingRequests") or []
    shown = "、".join(
        f"{p.get('method')} {p.get('url')}（{p.get('seconds')} 秒）" for p in pending
    )
    return f"，仍在等 {len(pending)} 個請求：{shown}" if pending else ""


def usable(run: Run, shots: list[Shot]) -> str:
    """T1/N1/G1/S1/A1: every width ready, no failed /api/, console error or overflow.

    #609: a width whose only problems are /api/ 5xx that answered 200 to a direct GET
    (``Run.env_reason``) and the not-ready / missing clicks they caused is
    無法判定（環境）; any other problem on any width still fails the check.
    """

    problems: list[tuple[str, bool]] = []  # (problem, explained by the environment)
    count = 0
    for shot in shots:
        for width, meta in run.shoot(shot).items():
            count += 1
            where = f"{shot.name}-{width}"
            env = run.env_reason(meta) is not None
            if not meta.get("ready"):
                problem = (
                    f"{where} 未 ready {meta.get('error', '')}".strip()
                    + pending_note(meta)
                )
                problems.append((problem, env))
            if meta.get("missingClicks"):
                problems.append((f"{where} missingClicks {meta['missingClicks']}", env))
            http = meta.get("httpErrors") or []
            busy = [entry for entry in http if env and API_5XX.match(entry)]
            other = [entry for entry in http if entry not in busy]
            if busy:
                problems.append((f"{where} httpErrors {busy}", True))
            if other:
                problems.append((f"{where} httpErrors {other}", False))
            if not http_complete(meta):
                problem = f"{where} httpErrors 共 {meta['httpErrorCount']} 筆，清單只列 {len(http)} 筆（截斷，不認定環境）"
                problems.append((problem, False))
            if meta.get("consoleErrors"):
                problem = f"{where} consoleErrors {meta['consoleErrors']}"
                problems.append((problem, False))
            if meta.get("overflow"):
                problem = f"{where} 橫向捲動 scrollWidth {meta['scrollWidth']} > clientWidth {meta['clientWidth']}"
                problems.append((problem, False))
    message = "；".join(problem for problem, _ in problems)
    expect(all(env for _, env in problems), message)
    if problems:
        raise Environment(f"{message}（這些 /api/ 直接 GET 回 200）")
    return f"{count} 張截圖 ready，無錯誤，無橫向捲動"


# ---- registry ----

CheckFn = Callable[..., str]
CHECKS: dict[str, dict[str, CheckFn]] = {page: {} for page in PAGES}
PER_STOCK: set[str] = set()  # stocks checks that run once per Stock
NEEDS_STOCK: set[str] = set()  # of those, the ones that cannot run without E/S
# (page, code) -> same-page checks that must pass first; a failure is then 無法判定（上游 X）
AFTER: dict[tuple[str, str], tuple[str, ...]] = {}


def check(
    page: str,
    code: str,
    per_stock: bool = False,
    needs_stock: bool | None = None,
    after: tuple[str, ...] = (),
):
    def register(fn: CheckFn) -> CheckFn:
        CHECKS[page][code] = fn
        if per_stock:
            PER_STOCK.add(code)
        if per_stock if needs_stock is None else needs_stock:
            NEEDS_STOCK.add(code)
        if after:
            AFTER[(page, code)] = after
        return fn

    return register


# ---- today ----

TODAY = Shot("today", "/")
MARKET = Shot("market", "/market")
# The shared chart of another row, selected through the URL (Issue 564): 1280 only, like the news tabs.
MARKET_TPEX = Shot("market-tpex", "/market?index=tpex", (1280,))
MARKET_TX = Shot("market-tx", "/market?index=tx", (1280,))
PENDING_DATE = "資料日期未提供"  # DateBadge without a date (#465: was 資料日期待核實)
TODAY_GROUPS = 5  # TODAY_BOARD_LIMIT in frontend/src/themes/themeBoards.ts (#276)
GROUP_RETURNS_NOTE = "1／5／20 日為相對加權指數的報酬"  # HOT_GROUP_RETURNS_NOTE (#510)


@check("today", "T1")
def t1(run: Run) -> str:
    return usable(run, today_shots(run))


@check("today", "T2")
def t2(run: Run) -> str:
    text, d = run.text(TODAY), run.raw_D()
    latest = run.facts()["market_latest_trading_date"]
    if not d:
        # #251: the DB has bars, so a page without a data date is a defect, not 無法判定.
        expect(
            latest is None,
            f"dashboard.as_of 為 null，但 DB market_bars 最新 {latest}",
        )
        expect(text.has(PENDING_DATE), f"as_of 為 null，缺整行 `{PENDING_DATE}`")
        return f"DB 與 dashboard 都沒有資料日，顯示 `{PENDING_DATE}`"
    # #270: every date badge reads YYYY/MM/DD, the navbar included.
    expect(text.has(f"資料 {slash(d)}"), f"缺整行 `資料 {slash(d)}`（{text.name}）")
    expect(d == latest, f"D {d} ≠ facts market_latest_trading_date {latest}")
    # #661 (decision 6835320079 condition 1): the page's one date sits outside the phone menu, so the
    # 390 text has it as its first 資料 line, and the bar does not push the page wider.
    phone = run.text(TODAY, 390)
    first = phone.find_where(lambda line: line.startswith("資料 "))
    expect(
        first >= 0 and phone.lines[first] == f"資料 {slash(d)}",
        f"390 寬第一個資料行是 {phone.lines[first] if first >= 0 else None!r}，預期導覽列 `資料 {slash(d)}`",
    )
    meta = run.shoot(TODAY)[390]
    expect(
        not meta.get("overflow") and meta.get("scrollWidth") == meta.get("clientWidth"),
        f"390 寬頁面溢出：scrollWidth {meta.get('scrollWidth')}、clientWidth {meta.get('clientWidth')}",
    )
    return f"`資料 {slash(d)}` = facts {latest}；390 寬導覽列也有，不溢出"


@check("today", "T3")
def t3(run: Run) -> str:
    """#276: one header line 「<source_label> · <mode>」 instead of the hero card; #661: 「資料截至 D」 only on another day."""

    text, d = run.text(TODAY), run.D()
    # #661: the navbar states D; the line drops 「資料截至 D」 and keeps the source and mode.
    expect(
        text.find_where(lambda line: line.startswith(f"資料截至 {slash(d)}")) < 0,
        f"頁首資料列仍寫與頁面同日的 `資料截至 {slash(d)}`（導覽列已標）",
    )
    title = text.find("今日")
    expect(title >= 0, f"缺頁首標題 `今日`（{text.name}）")
    i = title + 1
    line = text.lines[i] if i < len(text.lines) else ""
    parts = line.split(" · ")
    label = (run.dashboard().get("market") or {}).get("source_label")
    expect(len(parts) >= 2 and all(parts), f"頁首資料列缺來源或模式：{line!r}")
    if label is not None:
        expect(parts[0] == label, f"來源 {parts[0]!r} ≠ market.source_label {label!r}")
    return f"`{line}`（`資料截至` 不重複導覽列的 {slash(d)}）"


def page_day(run: Run) -> str | None:
    """The page date the navbar states once on every page (#661, DESIGN_SYSTEM §7): D.

    None when the dashboard cannot be read: the page then has no date to compare with and
    shows every card's own date (the frontend's PageDateContext is null), so a check expects them.
    """

    try:
        return run.raw_D()
    except Undetermined:
        return None


def card_badge(
    run: Run, text: Text, i: int, day: str | None, title: str, offset: int = 1
) -> str:
    """The date badge on the line after a card title (#661, decision 6835320079).

    A card of the page date has none (the navbar has it), so the line there must not be a
    `資料 ` badge; a card of another day, or without a date, still shows its badge.
    """

    line = text.after(i, offset)
    if day and day[:10] == page_day(run):
        expect(
            not (line or "").startswith("資料 "),
            f"`{title}` 與頁面同日 {slash(day)}，不應再有日期 badge，下一行卻是 {line!r}（{text.at(i)}）",
        )
        return f"`{title}` 與頁面同日 {slash(day)}，不另標"
    want = f"資料 {slash(day)}" if day else PENDING_DATE
    expect(
        line == want,
        f"`{title}` 下一行是 {line!r}，預期 `{want}`（頁面 {page_day(run)}；{text.at(i)}）",
    )
    return f"`{title}` → `{want}`（與頁面 {page_day(run)} 不同）"


def first_data_line_after(text: Text, title: str) -> tuple[int, str | None]:
    i = text.find(title)
    expect(i >= 0, f"缺整行 `{title}`（{text.name}）")
    j = text.find_where(lambda line: line.startswith("資料 "), i + 1)
    return j, text.lines[j] if j >= 0 else None


@check("today", "T4")
def t4(run: Run) -> str:
    text, b = run.text(TODAY), run.raw_B()
    latest = run.facts()["group_scores_latest_trading_date"]
    if not b:
        expect(
            latest is None,
            f"today-board.json meta.trading_date 為 null，但 DB group_daily_scores 最新 {latest}",
        )
        expect(text.has(PENDING_DATE), f"B 為 null，缺整行 `{PENDING_DATE}`")
        return f"DB 與族群榜都沒有資料日，顯示 `{PENDING_DATE}`"
    j, line = first_data_line_after(text, "熱門族群")
    expect(b == latest, f"B {b} ≠ facts group_scores_latest_trading_date {latest}")
    if b == page_day(run):
        # #661: the card of the page date has no badge (the navbar states it).
        expect(
            line is None,
            f"熱門族群與頁面同日 {slash(b)}，不應有日期 badge，卻有 {line!r}（{text.at(j)}）",
        )
        return f"與頁面同日 {slash(b)}，不另標；B = facts {latest}"
    expect(
        line == f"資料 {slash(b)}",
        f"`熱門族群` 後第一個資料行是 {line!r}，預期 `資料 {slash(b)}`（{text.at(j)}）",
    )
    return f"`{line}`；B = facts {latest}"


def board_empty_message(board: dict) -> str:
    return (board.get("meta") or {}).get("empty_message") or "此榜目前沒有族群"


def empty_board(run: Run, board: dict, text: Text, name: str) -> str:
    """An empty board passes only on its empty message and when no other source has scores (#251)."""

    day = (board.get("meta") or {}).get("trading_date")
    latest = run.facts()["group_scores_latest_trading_date"]
    elsewhere = []
    if latest and day in (None, latest):
        elsewhere.append(f"DB group_daily_scores {latest} 有名次")
    # The home page does not read groups; the dashboard ships them on request (#601).
    groups = run.get("dashboard?include=groups", "dashboard-groups.json")
    ranked = [
        group
        for group in groups.get("groups") or []
        if group.get("rank") is not None
        and group.get("trading_date") in {day or latest} - {None}
    ]
    if ranked:
        elsewhere.append(
            f"dashboard.groups 有 {len(ranked)} 個 {ranked[0]['trading_date']} 有名次的族群"
        )
    message = board_empty_message(board)
    expect(
        not elsewhere,
        f"{name} items 空（顯示 `{message}`），但 " + "、".join(elsewhere),
    )
    expect(text.has(message), f"{name} items 空，缺空資料文案 `{message}`")
    return f"items 空，DB 與 dashboard 也沒有名次，顯示 `{message}`"


@check("today", "T5")
def t5(run: Run) -> str:
    text, board = run.text(TODAY), run.today_board()
    items = board.get("items") or []
    if not items:
        run.needs(
            "B", True, ""
        )  # T4 failing on the same missing scores is the one failure
        return empty_board(run, board, text, "today-board.json")
    run.B()  # T4 checks the date line; a missing date is counted there
    # #510: the card says once what the returns are relative to; each row starts with its
    # own `#n` line, then the name line (HotGroupRow in frontend/src/themes/ThemeViews.tsx).
    expect(text.has(GROUP_RETURNS_NOTE), f"缺整行 `{GROUP_RETURNS_NOTE}`")
    # Hot groups is the last card of the page (Issue 625); the footer ends it.
    start = text.find("熱門族群")
    end = text.find(FOOTER_FIRST_LINE, start)
    end = end if end > start else len(text.lines)
    rows = [i for i in range(start + 1, end) if re.fullmatch(r"#[0-9]+", text.lines[i])]
    want = [item["display_name"] for item in items[:TODAY_GROUPS]]
    shown = [text.after(i) for i in rows]
    expect(shown == want, f"`熱門族群` 列 {shown}，預期 items 前 {len(want)} 名 {want}")
    return f"{len(rows)} 列（`#n` 與名稱）= items 前 {len(want)} 名；`{GROUP_RETURNS_NOTE}`"


def usable_ai(ai: Any) -> bool:
    """The frontend's usableAi (features/news.md 陷阱)."""

    return (
        isinstance(ai, dict)
        and ai.get("status") == "done"
        and ai.get("inference") is True
    )


# The first line of the Shell footer: the end of the last card of a page.
FOOTER_FIRST_LINE = (
    "僅使用官方資料"  # Issue 729: the flow note above it left the footer
)


def candidates(run: Run) -> dict:
    return run.get("candidates", "candidates.json")


def source_lines(text: Text) -> list[int]:
    return [i for i, line in enumerate(text.lines) if line.startswith("來源：")]


# An action-list row (我的追蹤, tier 1) starts with its rank cell and a tab (#276): `#1<TAB>…`.
# Cards put `#1` on a line of its own, so the tab tells a table row from a card.
RANK_ROW = re.compile(r"^#([0-9]+)\t")
# A 今日名單 row starts with its title line (#493, #510): `#1 2330 台積電 上市 · 族群` (rank,
# symbol, name on one line). The hot group rows put `#1` on a line of its own, so the symbol
# after the rank tells a candidate row.
CANDIDATE_ROW = re.compile(r"^#([0-9]+) [0-9A-Z]+ ")
# CandidatesSection in frontend/src/candidates/CandidateViews.tsx (#510: no eyebrow): since #1146
# the background rule list, folded under the AI list and titled 規則名單 (the 今日名單 tab and the
# navbar link keep their names), so the title is the last line that reads it.
CANDIDATES_TITLE = "規則名單"


def candidates_title(text: Text) -> int:
    """The 今日名單 section title, not the navbar link; -1 when it is missing."""

    found = [n for n, line in enumerate(text.lines) if line == CANDIDATES_TITLE]
    return found[-1] if found else -1


def candidate_ranks(text: Text) -> list[int]:
    """Rank cells between 今日名單 and 熱門族群 (the group rows have their own `#n`)."""

    start, end = candidates_title(text), text.find("熱門族群")
    end = end if end > start else len(text.lines)
    return [
        int(match.group(1))
        for line in text.lines[start + 1 : end]
        if (match := CANDIDATE_ROW.match(line))
    ]


@check("today", "T7")
def t7(run: Run) -> str:
    text, payload = run.text(TODAY), candidates(run)
    items = payload.get("items") or []
    if payload.get("status") == "not_computed" or not items:
        # #251: an empty list passes only when the DB has no candidates for that day either.
        facts = run.facts()
        latest, count = (
            facts["candidate_run_latest_trading_date"],
            facts["candidate_count_latest"],
        )
        day = payload.get("trading_date")
        expect(
            not (count and day in (None, latest)),
            f"candidates.json {payload.get('status')}、items {len(items)}，"
            f"但 DB candidate_runs {latest} 有 {count} 檔",
        )
    if payload.get("status") == "not_computed":
        expect(text.has("尚無候選清單"), "status not_computed，缺 `尚無候選清單`")
        return "not_computed，DB 也沒有當日候選，顯示 `尚無候選清單`"
    if not items:
        expect(text.has("當日零候選"), "items 空，缺 `當日零候選`")
        return "items 空，DB 也是 0 檔，顯示 `當日零候選`"
    c = payload["trading_date"]
    i = candidates_title(text)
    expect(i >= 0, f"缺整行 `{CANDIDATES_TITLE}`")
    badge = card_badge(run, text, i, c, CANDIDATES_TITLE)
    count_line = f"{payload['candidate_count']} 檔"
    k = 1 if c == page_day(run) else 2
    expect(
        text.after(i, k) == count_line,
        f"`{CANDIDATES_TITLE}` 後第 {k} 行是 {text.after(i, k)!r}，預期 `{count_line}`",
    )
    ranks = candidate_ranks(text)
    want = [item["rank"] for item in items]
    expect(ranks == want, f"`#n` 名次列 {ranks}，預期依 items {want}")
    sources = len(source_lines(text))
    expect(sources == len(items), f"`來源：` 行 {sources}，items {len(items)}")
    latest = run.facts()["candidate_run_latest_trading_date"]
    expect(c == latest, f"C {c} ≠ facts candidate_run_latest_trading_date {latest}")
    return f"{badge}、`{count_line}`；名次列 {len(ranks)}、來源行 {sources} = items；C = facts"


def news_inference(item: dict) -> bool:
    components = item.get("components") or {}
    return bool((components.get("news_sentiment") or {}).get("inference"))


# T8 counts the same 來源 rows as T7, so a T7 failure is not counted twice.
@check("today", "T8", after=("T7",))
def t8(run: Run) -> str:
    text, payload = run.text(TODAY), candidates(run)
    items = payload.get("items") or []
    if payload.get("status") == "not_computed" or not items:
        return "沒有候選，不適用"
    rows = source_lines(text)
    expect(len(rows) == len(items), f"`來源：` 行 {len(rows)}，items {len(items)}")
    # #661 (decision 6835320079 P-a): the 來源 line is a fact, so it carries no 推論.
    problems = [
        f"#{n} {item['instrument']['symbol']} 來源行帶推論字樣（{text.at(row)}）"
        for n, (item, row) in enumerate(zip(items, rows), start=1)
        if "推論" in text.lines[row]
    ]
    expect(not problems, "；".join(problems))
    # One 「AI 推論」 badge per AI note block, none repeated inside it; the AI list's own badge
    # (#1146, its lines from its title to the folded rule list) is T30's.
    start, end = ai_list_section(text)
    notes = sum(
        1
        for n, line in enumerate(text.lines)
        if line == "AI 推論" and not (start >= 0 and start <= n < end)
    )
    expect(
        notes == len(items),
        f"`AI 推論` {notes} 行，預期每個 AI 進出點說明區塊一個（items {len(items)}）",
    )
    # An inferred reason already ends 「（推論）」; a 「推論」 badge line right after it repeats the mark.
    doubled = [
        text.at(n)
        for n, line in enumerate(text.lines)
        if line.endswith("（推論）") and text.after(n) == "推論"
    ]
    expect(not doubled, "推論理由後又有 `推論` badge：" + "、".join(doubled))
    disclaimers = text.count(lambda line: line == CANDIDATE_DISCLAIMER)
    expect(disclaimers == len(items), f"免責句 {disclaimers} 行，items {len(items)}")
    # #276: each row's AI entry says whether a note exists (done or pending) or not.
    with_note = sum(bool(item.get("llm_note")) for item in items)
    entries = sum(line.count(AI_ENTRY) for line in text.lines)
    plain = sum(line.count(AI_ENTRY_NONE) for line in text.lines)
    expect(
        (entries, plain) == (with_note, len(items) - with_note),
        f"`{AI_ENTRY}` {entries} 個、`{AI_ENTRY_NONE}` {plain} 個，"
        f"預期 {with_note}／{len(items) - with_note}（llm_note 存在的檔數）",
    )
    inferred = sum(news_inference(item) for item in items)
    return (
        f"{inferred} 檔新聞情緒推論；來源行沒有推論字樣；`AI 推論` {notes} 行（每區塊一個）；推論理由不重複標；"
        f"免責句 {disclaimers} 行；入口 `{AI_ENTRY}` {entries}、`{AI_ENTRY_NONE}` {plain}"
    )


@check("today", "T9")
def t9(run: Run) -> str:
    """#493: 今日名單 keeps one list; 關注標的 moved to 我的追蹤 and every home link to it is /watch."""

    text = run.text(TODAY)
    for line in ("關注標的", "查看個股詳情 →", "查看行動中心 →", "明日候選"):
        expect(not text.has(line), f"首頁仍有整行 `{line}`")
    alert = text.has("查看我的追蹤 →")
    return "首頁沒有 `關注標的`、`明日候選`；" + (
        "持倉風險提示列連到 `查看我的追蹤 →`" if alert else "沒有持倉風險提示列"
    )


# ---- T11 market overview, on the market page since Issue 549 (#276, UI_COPY_SPEC §11) ----

OVERVIEW_EXCHANGES = (("TWSE", "上市"), ("TPEx", "上櫃"))
OVERVIEW_TITLE = "大盤概況"  # MarketOverviewPanel's h2
# SHORT_SCOPE_LABELS in frontend/src/market/marketOverview.ts; other scopes show scope_label.
SHORT_SCOPES = {"twse_all_securities": "集中市場總計", "tpex_stocks": "上櫃股票"}


def fixed(value: float, digits: int, signed: bool = False) -> str:
    """formatFixed in frontend/src/units.ts: thousands separators, `-` or (signed) `+`.

    It rounds like JS ``toFixed``: the float's exact binary value, a tie away from
    zero (``Decimal(float)`` is exact; ROUND_HALF_UP rounds a tie away from zero).
    Python ``round()`` keeps a tie even and would make T11 fail on a correct page.
    """

    rounded = Decimal(value).quantize(Decimal(1).scaleb(-digits), ROUND_HALF_UP)
    text = f"{abs(rounded):,.{digits}f}"
    if rounded < 0:
        return "-" + text
    return "+" + text if signed and rounded > 0 else text


def dash(value: Any) -> str:
    return "—" if value is None else fixed(value, 0)


def overview_lines(exchange: dict, label: str) -> list[str]:
    """The lines the four widgets show for one available exchange (market/MarketViews.tsx)."""

    index, turnover = exchange.get("index") or {}, exchange.get("turnover") or {}
    breadth = exchange.get("breadth") or {}
    lines = []
    if index.get("close") is not None:
        lines.append(fixed(index["close"], 2))
    if index.get("change") is not None and index.get("change_pct") is not None:
        lines.append(
            f"{fixed(index['change'], 2, True)}（{fixed(index['change_pct'] * 100, 2, True)}%）"
        )
    if turnover.get("value") is not None:
        # The short scope stays next to the amount (#276 review L6, UI_COPY_SPEC §11).
        short = SHORT_SCOPES.get(turnover.get("scope")) or turnover.get("scope_label")
        amount = f"{label} {fixed(turnover['value'] / 1e8, 2)}"
        lines.append(f"{amount} {short}" if short else amount)
    limits = (
        ""
        if breadth.get("limit_up") is None and breadth.get("limit_down") is None
        else f"（{dash(breadth.get('limit_up'))}／{dash(breadth.get('limit_down'))}）"
    )
    lines.append(
        f"{label} 上漲 {dash(breadth.get('advancers'))} · 下跌 {dash(breadth.get('decliners'))}"
        f" · 平盤 {dash(breadth.get('unchanged'))}{limits}"
    )
    return lines


SUMMARY_FIELDS = {
    "index_close": ("index", "close"),
    "index_change": ("index", "change"),
    "turnover": ("turnover", "value"),
    "advancers": ("breadth", "advancers"),
    "decliners": ("breadth", "decliners"),
}


@check("today", "T11")
def t11(run: Run) -> str:
    """Market page overview = dashboard.market_overview and the DB rows; its date badge; scope labels in 資料說明."""

    text, overview = run.text(MARKET), run.dashboard().get("market_overview") or {}
    rows = {item.get("exchange"): item for item in overview.get("exchanges") or []}
    latest = run.facts().get("market_summary_latest") or {}
    day = overview.get("trading_date")
    problems, shown, scopes = [], [], []
    # Issue 549: the block has its own title; #661: its date badge only when it is not the page date.
    i = text.find(OVERVIEW_TITLE)
    if i < 0:
        problems.append(f"缺整行 `{OVERVIEW_TITLE}`")
    else:
        try:
            card_badge(run, text, i, day, OVERVIEW_TITLE)
        except Fail as exc:
            problems.append(str(exc))
    for code, label in OVERVIEW_EXCHANGES:
        exchange, stored = rows.get(code) or {}, latest.get(code)
        if exchange.get("status") != "available":
            # #251: an unavailable exchange passes only when the DB has no row of that day either.
            if stored and day and stored.get("trading_date") == day:
                problems.append(
                    f"{code} 為 unavailable，但 DB market_summaries 有 {day} 的列"
                )
            missing = f"{label}大盤資料未取得"
            if not text.has(missing):
                problems.append(f"{code} unavailable，缺整行 `{missing}`")
            shown.append(f"{code} 未取得")
            continue
        if not stored or stored.get("trading_date") != day:
            problems.append(
                f"{code} available {day}，但 DB 最新列 {stored and stored.get('trading_date')}"
            )
        else:
            for field, (group, key) in SUMMARY_FIELDS.items():
                if stored.get(field) != (exchange.get(group) or {}).get(key):
                    problems.append(
                        f"{code} {group}.{key} {(exchange.get(group) or {}).get(key)!r} ≠ DB {field} {stored.get(field)!r}"
                    )
        for line in overview_lines(exchange, label):
            if not text.has(line):
                problems.append(f"{code} 缺整行 `{line}`")
        scope = (exchange.get("turnover") or {}).get("scope_label")
        if scope:
            scopes.append(f"{label}為{scope}")
        shown.append(
            f"{code} {fixed((exchange.get('index') or {}).get('close') or 0, 2)}"
        )
    if scopes:
        line = "成交金額範圍：" + "；".join(scopes)
        if not text.has(line):
            problems.append(f"資料說明缺整行 `{line}`")
    expect(not problems, "；".join(problems))
    return (
        f"{day}："
        + "、".join(shown)
        + (f"；範圍 `{'；'.join(scopes)}`" if scopes else "")
    )


@check("today", "T12")
def t12(run: Run) -> str:
    """#276: candidates come before the groups; the news card is gone (Issue 625)."""

    text = run.text(TODAY)
    found = {
        CANDIDATES_TITLE: candidates_title(text),
        "熱門族群": text.find("熱門族群"),
    }
    missing = [title for title, i in found.items() if i < 0]
    expect(not missing, "缺整行 " + "、".join(f"`{title}`" for title in missing))
    expect(
        found[CANDIDATES_TITLE] < found["熱門族群"],
        f"區塊順序 `熱門族群` → `{CANDIDATES_TITLE}`，預期 `{CANDIDATES_TITLE}` 在前",
    )
    expect(not text.has("重點新聞"), "首頁仍有整行 `重點新聞`（#625 已移除）")
    return (
        f"`{CANDIDATES_TITLE}`（{{0}}）→ `熱門族群`（{{1}}）；沒有 `重點新聞`".format(
            *(text.at(i) for i in found.values())
        )
    )


ADD_PLAN, TRACKED_PLAN = "加入追蹤", "已在追蹤"  # frontend/src/tracking/tracking.ts


# One button or link per card, counted on the same cards as T7 (#253). The AI list's own buttons
# (#1148) are T30's: the lines from its title to the rule list's summary are not counted.
@check("today", "T13", after=("T7",))
def t13(run: Run) -> str:
    text, payload = run.text(TODAY), candidates(run)
    items = payload.get("items") or []
    start, end = ai_list_section(text)
    outside = [
        line
        for n, line in enumerate(text.lines)
        if not (start >= 0 and start <= n < (end if end > start else len(text.lines)))
    ]
    add = sum(1 for line in outside if line == ADD_PLAN)
    tracked = sum(1 for line in outside if line == TRACKED_PLAN)
    if payload.get("status") == "not_computed" or not items:
        expect(
            add + tracked == 0,
            f"沒有候選，卻有 `{ADD_PLAN}` {add} 行、`{TRACKED_PLAN}` {tracked} 行",
        )
        return "沒有候選，也沒有加入追蹤按鈕"
    expect(
        add + tracked == len(items),
        f"`{ADD_PLAN}` {add} 行＋`{TRACKED_PLAN}` {tracked} 行，items {len(items)}",
    )
    want = sum(item.get("open_plan_id") is not None for item in items)
    expect(
        tracked == want,
        f"`{TRACKED_PLAN}` {tracked} 行，open_plan_id 非 null {want} 筆",
    )
    return f"{len(items)} 張卡：`{ADD_PLAN}` {add}、`{TRACKED_PLAN}` {tracked} = open_plan_id 非 null"


# Issue 608: at 390 the row's close, RR and total sat in a column narrower than they were, ran under the AI
# button and past the list's overflow: hidden, with no page scroll for T1 to see. screenshot.cjs measures each
# shown row (candidateRows, after every <details> is open, so the rest of the list too).
@check("today", "T17")
def t17(run: Run) -> str:
    meta = run.shoot(TODAY)[390]
    if not meta.get("ready"):
        raise Undetermined(
            f"{TODAY.name}-390 未 ready {meta.get('error', '')}".strip()
            + pending_note(meta)
        )
    payload = candidates(run)
    items = (
        [] if payload.get("status") == "not_computed" else payload.get("items") or []
    )
    rows = meta.get("candidateRows")
    expect(rows is not None, f"{TODAY.name}-390 沒有 candidateRows 量測")
    ranks = [row["rank"] for row in rows]
    want = [item["rank"] for item in items]
    expect(ranks == want, f"量到的候選列 {ranks}，預期依 items {want}")
    problems = []
    for row in rows:
        where = f"#{row['rank']}"
        if row["numsScrollWidth"] is None:
            problems.append(f"{where} 沒有 .candidate-row-nums")
        elif row["numsScrollWidth"] > row["numsClientWidth"]:
            problems.append(
                f"{where} 數字區 scrollWidth {row['numsScrollWidth']} > clientWidth {row['numsClientWidth']}"
            )
        if row["covered"]:
            problems.append(f"{where} 被 AI 按鈕蓋住：{'、'.join(row['covered'])}")
        if row["clipped"]:
            problems.append(f"{where} 超出列邊被切：{'、'.join(row['clipped'])}")
    expect(not problems, "；".join(problems))
    if not rows:
        return "沒有候選列"
    return f"390：{len(rows)} 列數字區不溢出、不被 AI 按鈕蓋住、沒有超出列邊"


# Issue 653: each row's sparkline draws items[].recent_closes, the last 30 sessions to the list's date and the stock's
# stored close on each (the K-line's), a missing one null. The drawing itself (tone, label, no text) is locked by the
# frontend tests; this checks the data it is drawn from, so a real copy shows a gap or a close that is not the K-line's.
SPARKLINE_SESSIONS = 30  # RECENT_CLOSE_SESSIONS in backend/app/candidate_view.py


@check("today", "T18")
def t18(run: Run) -> str:
    payload = candidates(run)
    items = (
        [] if payload.get("status") == "not_computed" else payload.get("items") or []
    )
    day = payload.get("trading_date")
    problems, drawn, gaps = [], 0, 0
    for item in items:
        where = f"#{item.get('rank')} {(item.get('instrument') or {}).get('symbol')}"
        recent = item.get("recent_closes")
        if not isinstance(recent, dict):
            problems.append(f"{where} 沒有 recent_closes")
            continue
        dates, closes = recent.get("dates") or [], recent.get("closes") or []
        if len(dates) != len(closes):
            problems.append(f"{where} dates {len(dates)} 筆、closes {len(closes)} 筆")
            continue
        if len(dates) > SPARKLINE_SESSIONS:
            problems.append(f"{where} {len(dates)} 個交易日，超過 {SPARKLINE_SESSIONS}")
        if dates != sorted(set(dates)):
            problems.append(f"{where} 日期不是由舊到新、不重複")
        if dates and day and dates[-1] > day:
            problems.append(f"{where} 最後一日 {dates[-1]} 晚於名單日 {day}")
        bad = [
            c
            for c in closes
            if c is not None and not (isinstance(c, (int, float)) and c > 0)
        ]
        if bad:
            problems.append(f"{where} 收盤不是正數或 null：{bad[:3]}")
        close = (item.get("market") or {}).get("close")
        if dates and dates[-1] == day and closes[-1] != close:
            problems.append(f"{where} 名單日收盤 {closes[-1]} ≠ market.close {close}")
        known = sum(c is not None for c in closes)
        drawn += known >= 2
        gaps += len(closes) - known
    expect(not problems, "；".join(problems))
    if not items:
        return "沒有候選列"
    return (
        f"{len(items)} 列 recent_closes：≤ {SPARKLINE_SESSIONS} 個交易日、由舊到新、止於 {day}、名單日收盤 = market.close；"
        f"{drawn} 列有 2 個以上收盤（畫線），缺日 {gaps} 個（留空）"
    )


# ---- Issue 654 / 675: score bars and return text (DESIGN_SYSTEM §5 分數橫條、漲跌文字) ----
# screenshot.cjs measures every .score-bar and .strength-chip (graphics): the page text keeps the numbers, so only
# this tells whether the fill share matches the API and that the 1／5／20 日 returns draw no background (#675 took
# away #654's tinted block; the probe reads the chip's ::before, where that block was drawn).

CANDIDATE_COMPONENTS = (
    ("technical", "技術"),
    ("chips", "籌碼"),
    ("news_sentiment", "新聞情緒"),
    ("group", "族群"),
)
STRENGTH_TONES = ("up", "down", "flat", "none")  # StrengthTone in ScoreBar.tsx
RETURN_LABELS = (("1d", "1 日"), ("5d", "5 日"), ("20d", "20 日"))
FILL_TOLERANCE = 0.02


def want_bar(label: str, value: float | None) -> dict:
    """ScoreBar for a 0–1 score: data-score, aria-label and the fill share (None: no fill)."""

    if value is None:
        return {"label": f"{label} 無資料", "score": "none", "fill": None}
    score = fixed(value * 100, 0)
    return {
        "label": f"{label} {score}（0–100）",
        "score": score,
        "fill": min(1.0, max(0.0, value)),
    }


def want_chip(label: str, value: float | None) -> dict:
    """strengthOf for a relative return given as a fraction: text and tone (the sign)."""

    window = f"{label}相對加權指數"
    if value is None:
        return {"label": f"{window} 無資料", "strength": "none", "text": "—"}
    percent = value * 100
    # toFixed(2): no thousands separators (fixed() adds them, and 1,050.00 is not a float).
    magnitude = str(Decimal(abs(percent)).quantize(Decimal("0.01"), ROUND_HALF_UP))
    if magnitude == "0.00":
        return {"label": f"{window} 0.00%", "strength": "flat", "text": "0.00%"}
    tone, sign = ("up", "+") if percent > 0 else ("down", "-")
    text = f"{sign}{magnitude}%"
    return {"label": f"{window} {text}", "strength": tone, "text": text}


def is_transparent(color: str | None, opacity: float | None = 1.0) -> bool:
    """A computed colour that paints nothing: `transparent`, alpha 0, or drawn at opacity 0."""

    if opacity is not None and opacity <= 0:
        return True
    if color is None:
        return False
    text = color.strip().lower()
    if text == "transparent":
        return True
    match = re.fullmatch(r"rgba?\(([^)]*)\)", text)
    if not match:
        return False
    parts = [part for part in re.split(r"[\s,/]+", match[1]) if part]
    if len(parts) != 4:
        return False
    alpha = parts[3]
    try:
        return (float(alpha[:-1]) / 100 if alpha.endswith("%") else float(alpha)) == 0
    except ValueError:
        return False


def graphics_of(meta: dict, name: str) -> tuple[dict, list[dict], list[dict]]:
    if not meta.get("ready"):
        raise Undetermined(
            f"{name} 未 ready {meta.get('error', '')}".strip() + pending_note(meta)
        )
    graphics = meta.get("graphics")
    expect(isinstance(graphics, dict), f"{name} 沒有 graphics 量測")
    items = graphics.get("items") or []
    bars = [item for item in items if item.get("kind") == "bar"]
    chips = [item for item in items if item.get("kind") == "chip"]
    return graphics.get("tokens") or {}, bars, chips


def bar_problems(name: str, got: list[dict], want: list[dict]) -> list[str]:
    if len(got) != len(want):
        return [f"{name} 有 {len(got)} 條分數橫條，預期 {len(want)} 條"]
    problems = []
    for index, (bar, expected) in enumerate(zip(got, want), 1):
        where = f"{name} 第 {index} 條（{expected['label']}）"
        if (
            bar.get("label") != expected["label"]
            or bar.get("score") != expected["score"]
        ):
            problems.append(
                f"{where} 是 `{bar.get('label')}` data-score={bar.get('score')}"
            )
        elif expected["fill"] is None:
            if bar.get("hasFill"):
                problems.append(f"{where} 無資料卻畫了填色")
        elif not bar.get("hasFill"):
            problems.append(f"{where} 沒有填色")
        elif not bar.get("visible", True):
            continue  # a row hidden on purpose (today list past its first 10): nothing drawn to measure
        elif not (bar.get("trackWidth") or 0) > 0:
            problems.append(f"{where} 看得到但底軌寬度 0，量不到填色")
        elif (
            bar.get("fill") is None
            or abs(bar["fill"] - expected["fill"]) > FILL_TOLERANCE
        ):
            problems.append(
                f"{where} 填色比例 {bar.get('fill')}，預期 {expected['fill']:.3f}"
            )
    return problems


def chip_problems(
    name: str, tokens: dict, got: list[dict], want: list[dict]
) -> list[str]:
    if len(got) != len(want):
        return [f"{name} 有 {len(got)} 個漲跌文字，預期 {len(want)} 個"]
    problems = []
    for index, (chip, expected) in enumerate(zip(got, want), 1):
        where = f"{name} 第 {index} 個漲跌文字（{expected['label']}）"
        if (
            chip.get("label") != expected["label"]
            or chip.get("strength") != expected["strength"]
            or chip.get("text") != expected["text"]
        ):
            problems.append(
                f"{where} 是 `{chip.get('label')}` {chip.get('strength')} `{chip.get('text')}`"
            )
        # Issue 675: no background at all, whatever the sign and even when the value is off (the text colour is
        # locked by the frontend tests).
        background, opacity = chip.get("background"), chip.get("opacity")
        if not is_transparent(background, opacity):
            named = next(
                (
                    f"（--color-{tone}）"
                    for tone in ("up", "down")
                    if tokens.get(tone) == background
                ),
                "",
            )
            problems.append(
                f"{where} 有底色 {background}{named}、不透明度 {opacity}，預期沒有底色"
            )
    return problems


def board_bars(item: dict | None) -> list[dict]:
    components = (item or {}).get("components") or {}
    return [want_bar(label, components.get(key)) for key, label in BOARD_COMPONENTS]


def return_chips(returns: dict) -> list[dict]:
    return [want_chip(label, returns.get(key)) for key, label in RETURN_LABELS]


@check("today", "T19")
def t19(run: Run) -> str:
    """Issue 654: the detail's four component bars and the hot groups' return text (no background, Issue 675)."""

    tokens, bars, chips = graphics_of(run.shoot(TODAY)[1280], f"{TODAY.name}-1280")
    payload = candidates(run)
    items = (
        [] if payload.get("status") == "not_computed" else payload.get("items") or []
    )
    want_bars = [
        want_bar(label, ((item.get("components") or {}).get(key) or {}).get("score"))
        for item in items
        for key, label in CANDIDATE_COMPONENTS
    ]
    groups = (run.today_board().get("items") or [])[:TODAY_GROUPS]
    want_chips = [
        chip
        for item in groups
        for chip in return_chips(item.get("relative_returns") or {})
    ]
    problems = bar_problems("今日名單明細", bars, want_bars)
    problems += chip_problems("熱門族群", tokens, chips, want_chips)
    expect(not problems, "；".join(problems))
    return f"{len(bars)} 條分項橫條（{len(items)} 檔×4）與 {len(chips)} 個漲跌文字無底色（{len(groups)} 族群×3）= API"


# ---- T14 / T15: the today summary line and the market page's daily chart (Issue 549, UI_COPY_SPEC §11) ----

SUMMARY_NAMES = (
    ("TWSE", "加權"),
    ("TPEx", "櫃買"),
)  # EXCHANGES[].short in market/marketOverview.ts
MARKET_LINK = "看大盤 →"
# MarketPage draws one chart, the selected row's, with the stock page's StockBarsChart and STOCK_BARS_LIMIT (Issue
# 549, decision 6715021190; Issue 552/564): 加權指數 by default (MARKET), the others through ?index= (screenshots of
# their own). (shot, title, bars path, saved name, price decimals).
MARKET_CHARTS = (
    (
        MARKET,
        "加權指數日線",
        "stocks/TWSE/TAIEX/bars?interval=day&limit=250",
        "taiex-bars.json",
        2,
    ),
    (
        MARKET_TPEX,
        "櫃買指數日線",
        "stocks/TPEx/TPEX/bars?interval=day&limit=250",
        "tpex-bars.json",
        2,
    ),
    (
        MARKET_TX,
        "台指期近月日線",
        "stocks/TAIFEX/TX/bars?interval=day&limit=250",
        "tx-bars.json",
        0,
    ),
)
# chartTitle of every INDEX_SPECS row in market/marketOverview.ts: a screenshot shows exactly one of them.
CHART_TITLES = (
    "加權指數日線",
    "櫃買指數日線",
    "台指期近月日線",
    "S&P 500日線",
    "NASDAQ 綜合指數日線",
    "道瓊工業指數日線",
    "費城半導體指數日線",
)
NO_BARS = "來源未提供日線"
# TAIFEX_ATTRIBUTION in market/marketOverview.ts (政府資料開放授權條款第1版 第三條).
TAIFEX_ATTRIBUTION = (
    "資料來源：臺灣期貨交易所（政府資料開放平臺，政府資料開放授權條款第1版）"
)


def drawable(bar: dict) -> bool:
    """isDrawableBar in frontend/src/stock/stockBars.ts: a traded day with positive, self-consistent OHLC."""

    values = [bar.get(key) for key in ("open", "high", "low", "close")]
    if bar.get("is_suspended") or not all(
        isinstance(v, (int, float)) and v > 0 for v in values
    ):
        return False
    open_, high, low, close = values
    return high >= max(open_, close) and low <= min(open_, close)


def summary_line(exchange: dict, name: str) -> str:
    """The summary item for one exchange (summaryItems in market/marketOverview.ts)."""

    index = exchange.get("index") or {}
    if exchange.get("status") != "available" or index.get("close") is None:
        return f"{name} 未取得"
    pct = index.get("change_pct")
    shown = "—" if pct is None else f"{fixed(pct * 100, 2, True)}%"
    return f"{name} {fixed(index['close'], 2)} {shown}"


# ---- T20: below 1280px a row opens its own K-line card (Issue 665, DESIGN_SYSTEM §5 候選列表) ----
# The rank of row 1 is the toggle (aria-expanded) only below 1280px; before Issue 665 it was the aria-pressed picker
# of a hidden chart, so this click finds nothing there and the shot is not ready.
CHART_TOGGLE = '.candidate-row[data-candidate-rank="1"] .candidate-chart-toggle'
TODAY_CHART = Shot("today-chart", "/", (390,), (CHART_TOGGLE,))
CHART_LEVELS_LINE = "規則價位線："  # StockBarsChart levelsNote


@check("today", "T20")
def t20(run: Run) -> str:
    payload = candidates(run)
    items = (
        [] if payload.get("status") == "not_computed" else payload.get("items") or []
    )
    if not items:
        return "沒有候選列，沒有可開的 K 線卡"
    titles = [
        f"{item['instrument']['symbol']} {item['instrument'].get('name', '')}".rstrip()
        for item in items
    ]
    # Closed: no candidate's card title or levels line anywhere in the 390 page (the #665 row card is unmounted).
    closed = run.text(TODAY, 390)
    shown = [title for title in titles if closed.has(title)]
    expect(not shown, f"390 初次載入就有 K 線卡標題 {shown}（窄版應點列才開圖）")
    expect(
        closed.find_where(lambda line: line.startswith(CHART_LEVELS_LINE)) < 0,
        f"390 初次載入就有 `{CHART_LEVELS_LINE}` 行",
    )
    meta = run.shoot(TODAY_CHART)[390]
    where = f"{TODAY_CHART.name}-390"
    expect(
        not meta.get("missingClicks"),
        f"{where} 找不到第 1 列的開圖按鈕 `{CHART_TOGGLE}`",
    )
    if not meta.get("ready"):
        raise Undetermined(
            f"{where} 未 ready {meta.get('error', '')}".strip() + pending_note(meta)
        )
    expect(not meta.get("overflow"), f"{where} 橫向捲動")
    expect(
        not meta.get("consoleErrors"),
        f"{where} consoleErrors {meta.get('consoleErrors')}",
    )
    text = run.text(TODAY_CHART, 390)
    # The card sits under row 1 and before row 2 (or 熱門族群 when there is one row): its title once, then the levels.
    first, title = (
        text.find_where(lambda line: CANDIDATE_ROW.match(line) is not None),
        titles[0],
    )
    expect(
        first >= 0 and text.lines[first].startswith(f"#{items[0]['rank']} {title} "),
        f"找不到第 1 列 `#{items[0]['rank']} {title}`",
    )
    end = text.find_where(lambda line: CANDIDATE_ROW.match(line) is not None, first + 1)
    end = end if end > first else text.find("熱門族群", first + 1)
    end = end if end > first else len(text.lines)
    count = text.count(lambda line: line == title)
    expect(count == 1, f"整行 `{title}`（K 線卡標題）有 {count} 行，預期 1")
    at = text.find(title)
    expect(first < at < end, f"K 線卡標題（{text.at(at)}）不在第 1 列與下一列之間")
    levels = text.find_where(lambda line: line.startswith(CHART_LEVELS_LINE), at)
    expect(
        at < levels < end,
        f"K 線卡（{text.at(at)}）之後、下一列之前沒有 `{CHART_LEVELS_LINE}` 行（規則價位線）",
    )
    others = [other for other in titles[1:] if text.has(other)]
    expect(not others, f"點第 1 列後其他列也有 K 線卡 {others}（一次一檔）")
    return (
        f"390 初次沒有 K 線卡；點 `#{items[0]['rank']}` 後 `{title}` 在第 1 列下方一次，"
        f"含 `{CHART_LEVELS_LINE}`（{text.at(levels)}），其他列沒有"
    )


# ---- T21: from 1280px the open detail in the list column (Issue 668, DESIGN_SYSTEM §5 候選列表) ----
# The list column is about 5/11 of the page there; before Issue 668 the detail kept the note beside the levels, the
# levels took their full width and the note was squeezed to about 30px, with the AI badge over 「目標一／二」. The text
# reads the same however narrow the column is, so screenshot.cjs measures each open detail (candidateDetails).
TODAY_WIDE = Shot("today-wide", "/", (1440,))
NOTE_MIN_CHARS = 20  # the note's text fits at least this many CJK characters a line (text width ÷ font size)


@check("today", "T21")
def t21(run: Run) -> str:
    payload = candidates(run)
    items = (
        [] if payload.get("status") == "not_computed" else payload.get("items") or []
    )
    want = [item["rank"] for item in items]
    problems, seen = [], []
    for shot, width in ((TODAY, 1280), (TODAY_WIDE, 1440)):
        meta = run.shoot(shot)[width]
        where = f"{shot.name}-{width}"
        if not meta.get("ready"):
            raise Undetermined(
                f"{where} 未 ready {meta.get('error', '')}".strip() + pending_note(meta)
            )
        details = meta.get("candidateDetails")
        if details is None:
            raise Undetermined(f"{where} 沒有 candidateDetails 量測")
        ranks = [detail["rank"] for detail in details]
        expect(ranks == want, f"{where} 量到的明細 {ranks}，預期依 items {want}")
        for detail in details:
            at = f"{where} #{detail['rank']}"
            text, size = detail.get("textWidth"), detail.get("fontSize")
            if not text or not size:
                problems.append(f"{at} 沒有 AI 進出點說明的內文")
            elif text / size < NOTE_MIN_CHARS:
                problems.append(
                    f"{at} AI 進出點說明內文寬 {text}px（字級 {size}px，"
                    f"約 {text / size:.1f} 字）< {NOTE_MIN_CHARS} 字"
                )
            if detail.get("badge") is None:
                problems.append(f"{at} 沒有 AI 推論 badge")
            elif detail.get("badgeOverlaps"):
                problems.append(
                    f"{at} AI 推論 badge 與其他元素重疊：{'、'.join(detail['badgeOverlaps'])}"
                )
        seen.append(where)
    expect(not problems, "；".join(problems))
    if not items:
        return "沒有候選列"
    return (
        f"{'、'.join(seen)}：{len(items)} 列明細的 AI 進出點說明每行至少 {NOTE_MIN_CHARS} 字、"
        "AI 推論 badge 不與其他元素重疊"
    )


# Issue 681: the 隔夜美股 line under the list's head and 費半 on the semiconductor rows (overnightUsView and
# candidateOvernightLinks in frontend/src/candidates/candidates.ts mirrored here).
OVERNIGHT_US_TITLE = "隔夜美股"
OVERNIGHT_US_PENDING = "美股尚未更新"
OVERNIGHT_US_CLOSED = "美股休市"
OVERNIGHT_US_LABELS = {"SPX": "S&P 500", "IXIC": "NASDAQ", "DJI": "道瓊", "SOX": "費半"}
OVERNIGHT_FRESH = ("latest", "us_market_closed")


def us_change(index: dict) -> str:
    """overnightUsItem's text: `+0.54%` (JS toFixed: a negative that rounds to 0 keeps its `-`), `—`, `未取得`."""

    if index.get("status") != "available" or index.get("close") is None:
        return "未取得"
    if index.get("change_pct") is None:
        return "—"
    percent = index["change_pct"] * 100
    text = fixed(percent, 2, signed=True)
    return f"-{text}%" if percent < 0 and not text.startswith("-") else f"{text}%"


def overnight_line(us: dict) -> tuple[str, dict[str, str]]:
    """The line's page text, and each index's row text (`費半 +2.04%`, ` 非最新` when not current,
    `（12/24 資料有誤）` for a day whose row was left out, Issue 1888)."""

    indexes = us.get("indexes") or []
    available = [
        i
        for i in indexes
        if i.get("status") == "available" and i.get("close") is not None
    ]
    fresh = [i for i in available if i.get("freshness") in OVERNIGHT_FRESH]
    lead = (
        OVERNIGHT_US_PENDING
        if not fresh
        else OVERNIGHT_US_CLOSED
        if all(i.get("freshness") == "us_market_closed" for i in fresh)
        else None
    )
    parts = [OVERNIGHT_US_TITLE] + ([lead] if lead else [])
    rows: dict[str, str] = {}
    if not available:
        return " ".join(parts), rows
    days = {i.get("trading_date") for i in available}
    common = slash(next(iter(days))) if len(days) == 1 else None
    if common:
        parts.append(f"資料 {common}")
    entries = []
    for index in indexes:
        label = OVERNIGHT_US_LABELS.get(index["symbol"], index.get("name"))
        change, ok = us_change(index), index.get("status") == "available"
        own = f"（{slash(index['trading_date'])}）" if ok and not common else ""
        stale = (
            " 非最新"
            if lead != OVERNIGHT_US_PENDING and ok and index.get("freshness") == "stale"
            else ""
        )
        days = "、".join(slash(day)[5:] for day in index.get("rejected_dates") or [])
        note = f"（{days} 資料有誤）" if days else ""
        entries.append(f"{label} {change}{own}{stale}{note}")
        if change != "未取得":
            current = ok and index.get("freshness") in OVERNIGHT_FRESH
            rows[index["symbol"]] = (
                f"{label} {change}" + ("" if current else " 非最新") + note
            )
    return " ".join(parts) + " " + " · ".join(entries), rows


@check("today", "T22")
def t22(run: Run) -> str:
    """Issue 681: the 隔夜美股 line = candidates.json overnight_us; 費半 on each linked row's title line."""

    text, payload = run.text(TODAY), candidates(run)
    us = payload.get("overnight_us")
    expect(
        isinstance(us, dict) and isinstance(us.get("indexes"), list),
        "candidates.json 沒有 overnight_us（#681：隔夜美股四檔）",
    )
    symbols = [index.get("symbol") for index in us["indexes"]]
    expect(
        symbols == list(OVERNIGHT_US_LABELS),
        f"overnight_us.indexes 是 {symbols}，預期 {list(OVERNIGHT_US_LABELS)}",
    )
    line, row_texts = overnight_line(us)
    found = [
        n for n, shown in enumerate(text.lines) if shown.startswith(OVERNIGHT_US_TITLE)
    ]
    expect(
        [text.lines[n] for n in found] == [line],
        f"`{OVERNIGHT_US_TITLE}` 開頭的行是 {[text.lines[n] for n in found]}，預期恰一行 `{line}`",
    )
    title, groups = candidates_title(text), text.find("熱門族群")
    expect(
        title < found[0] and (groups < 0 or found[0] < groups),
        f"`{line}` 不在標題 `{CANDIDATES_TITLE}` 與 `熱門族群` 之間（{text.at(found[0])}）",
    )
    items = (
        [] if payload.get("status") == "not_computed" else payload.get("items") or []
    )
    problems, marked = [], 0
    for item in items:
        prefix = f"#{item['rank']} {item['instrument']['symbol']} "
        at = text.find_where(lambda shown, p=prefix: shown.startswith(p), title)
        if at < 0:
            problems.append(f"缺以 `{prefix}` 開頭的名次列")
            continue
        links = item.get("overnight_us_links")
        if links is None:
            problems.append(f"{prefix.strip()} 沒有 overnight_us_links")
            continue
        want = [row_texts[s] for s in links if s in row_texts]
        # Right after the name, before the market and group (the line's ellipsis cuts those).
        head = f"{prefix}{item['instrument'].get('name')} " + "".join(
            f"{part} " for part in want
        )
        row = text.lines[at]
        if want and not row.startswith(head):
            problems.append(f"{prefix.strip()} 名次列 {row!r} 開頭不是 `{head}`")
        if not want and any(label in row for label in ("費半 ", "S&P 500 ", "道瓊 ")):
            problems.append(f"{prefix.strip()} 沒有對應指數，名次列卻有美股：{row!r}")
        marked += bool(want)
    expect(not problems, "；".join(problems))
    return f"`{line}` 在 `{CANDIDATES_TITLE}` 之後；{marked}／{len(items)} 列標費半（overnight_us_links）"


# Issue 755: the 開盤前檢查 line under 隔夜美股, each row's 隔夜新聞 mark and the chosen row's news under its chart
# (preopenCheckLine, preopenRowMark and preopenPanelTitle in frontend/src/candidates/candidates.ts mirrored here).
PREOPEN_TITLE = "開盤前檢查"
PREOPEN_NEWS_TITLE = "隔夜新聞"
PREOPEN_DEFINITION = "名單產生之後才收到的新聞"


@check("today", "T25")
def t25(run: Run) -> str:
    """Issue 755: the 開盤前檢查 line = candidates.json preopen_check; each row's 隔夜新聞 mark = its preopen_news."""

    text, payload = run.text(TODAY), candidates(run)
    items = (
        [] if payload.get("status") == "not_computed" else payload.get("items") or []
    )
    found = [n for n, shown in enumerate(text.lines) if shown.startswith(PREOPEN_TITLE)]
    if not items:
        expect(
            not found,
            f"沒有名單卻有 `{PREOPEN_TITLE}` 行：{text.at(found[0]) if found else ''}",
        )
        return f"沒有候選列，沒有 `{PREOPEN_TITLE}` 行"
    check_ = payload.get("preopen_check")
    expect(
        isinstance(check_, dict) and check_.get("definition") == PREOPEN_DEFINITION,
        "candidates.json 沒有 preopen_check（#755：開盤前檢查）",
    )
    at = (
        taipei_minute(check_.get("checked_at"))
        if check_.get("status") == "checked"
        else None
    )
    line = (
        f"{PREOPEN_TITLE} {at} · {PREOPEN_NEWS_TITLE} {check_.get('instruments_with_news')} 檔"
        if at
        else f"{PREOPEN_TITLE} 尚未檢查（每個交易日 08:20）"
    )
    expect(
        [text.lines[n] for n in found] == [line],
        f"`{PREOPEN_TITLE}` 開頭的行是 {[text.lines[n] for n in found]}，預期恰一行 `{line}`",
    )
    us = text.find_where(lambda shown: shown.startswith(OVERNIGHT_US_TITLE))
    expect(
        0 <= us < found[0],
        f"`{line}` 不在 `{OVERNIGHT_US_TITLE}` 那一行之後（{text.at(found[0])}）",
    )
    title = candidates_title(text)
    problems, marked = [], 0
    for item in items:
        prefix = f"#{item['rank']} {item['instrument']['symbol']} "
        row_at = text.find_where(lambda shown, p=prefix: shown.startswith(p), title)
        if row_at < 0:
            problems.append(f"缺以 `{prefix}` 開頭的名次列")
            continue
        news = item.get("preopen_news")
        if at and not isinstance(news, dict):
            problems.append(f"{prefix.strip()} 已檢查卻沒有 preopen_news")
            continue
        # The mark is the line right after the title line (review 6889365957: on the
        # title line the ellipsis cut it off on a phone, which innerText cannot see).
        row = text.lines[row_at]
        after = text.lines[row_at + 1] if row_at + 1 < len(text.lines) else ""
        count = news.get("count", 0) if isinstance(news, dict) else 0
        if f" {PREOPEN_NEWS_TITLE} " in f" {row} ":
            problems.append(
                f"{prefix.strip()} 名次列 {row!r} 帶隔夜新聞標記（要在下一行）"
            )
        if count:
            negative = news.get("negative") or 0
            want = f"{PREOPEN_NEWS_TITLE} {count}" + (
                f"（可能負向 {negative}）" if negative else ""
            )
            if after != want:
                problems.append(
                    f"{prefix.strip()} 名次列下一行是 {after!r}，預期 `{want}`"
                )
            marked += 1
        elif re.match(rf"{PREOPEN_NEWS_TITLE} [0-9]", after):
            problems.append(
                f"{prefix.strip()} 沒有隔夜新聞，名次列下一行卻有標記：{after!r}"
            )
    expect(not problems, "；".join(problems))
    # From 1280px the first row's news sits under its chart: its heading and the definition.
    first = items[0].get("preopen_news")
    if not at:
        heading = f"{PREOPEN_NEWS_TITLE} 尚未檢查"
    elif first and first.get("count"):
        heading = f"{PREOPEN_NEWS_TITLE}（{PREOPEN_TITLE} {at}）"
    else:
        heading = f"{PREOPEN_NEWS_TITLE} 無（{PREOPEN_TITLE} {at}）"
    panel = text.find(heading)
    expect(panel >= 0, f"缺選中個股的隔夜新聞標題 `{heading}`")
    expect(
        text.find(PREOPEN_DEFINITION, panel) == panel + 1,
        f"`{heading}` 下一行不是定義 `{PREOPEN_DEFINITION}`（{text.at(panel)}）",
    )
    return f"`{line}`；{marked}／{len(items)} 列標隔夜新聞；選中個股 `{heading}`"


# Issue 729 (decision 6881593041): copy that left the pages because it explains rather than shows (research status,
# how to read, process notes, words for developers). Mirrors REMOVED_COPY in frontend/src/removedCopy.fixtures.ts;
# verify does not read frontend files. The full original text is in the Issue's AC-1 list.
REMOVED_COPY = (
    "現行規則尚無證據",
    "研究結論",
    "strategy-evidence",
    "前瞻驗證",
    "才可研究進場",
    "評分只用於排序",
    "indicators/v1",
    "提示版本",
    "LLM 判讀",
    "hot_group_v1",
    "不是成交價",
    "缺日不補",
    "原始價為基準",
    "區間與日K／週K 跟著上方 K 線卡",
    "每個研究條件各自判定",
    "價位為參考，成立當天依實際資料重算",
    "越高越好",
    "加入後每日依日線規則模擬",
    "此為研究工具與資料摘要",
    "不納入策略或評分",
    "研究截止日期以可得日篩選",
    "來源稽核原值",
    "（twse_t86）",
    "（twse_margin）",
    "尚未提供整合的券商分點",
    "券商分點是交易通道",
    "決策時間",
    "時間以台灣時間顯示",
    "規則與官方資料詳見",
    "策略判斷資料已齊備",
    "T 日收盤訊號",
    "詳細來源見",
    # Issue 732 (the other pages; decisions 6881593041 and 6883315647).
    "核對規則",
    "候選標的不作為交易理由",
    "原始資料識別碼",
    "事件識別碼",
    "國內、國際財經新聞與官方公告",
    "plan_tracking_v",
    "institutional-flow/",
    "版本、來源與逐日明細",
    "來源稽核原股數",
    "核對庫存原股數",
    "可展開每筆庫存核對",
    "記錄日期不表示交易日",
    "記錄資料時間",
    "可交易用途尚未核對",
    "持倉風險列在",
    "有持倉風險時列在",
    "股數 × 本地收盤",
    "平均成本 × 股數",
    "把有興趣的候選加入追蹤",
    "自選標的一律顯示",
    "計畫價位來自建立當日",
    "價格為當日原始日線",
    "各自成榜",
    "名稱後的兩個分項",
    "檔是當日今日名單中",
    "市場標的目錄",
    "缺資料優先級只來自",
    "每天選股用不到",
    "三檔指數的總表",
    "點一列",
    "季線位置只是背景資訊",
    "個交易日收盤的平均",
    "換月日不計漲跌",
    "換月不做價差調整",
    "每月第三個週三",
    "題材表版本",
    "規則核實 · v",
    "· 規則版本",
    "依前一日收市指數計算",
)
# Issue 732 review 6884044663: a page that shows third-party news (titles, summaries, AI summaries) is matched
# against the news UI's own removed copy only. The full list holds plain Chinese ("越高越好", "每月第三個週三",
# "研究結論") that a real headline can carry; these phrases are the page's own words and no news text writes them.
NEWS_UI_COPY = (
    "提示版本",
    "核對規則",
    "候選標的不作為交易理由",
    "原始資料識別碼",
    "事件識別碼",
    "國內、國際財經新聞與官方公告",
    "規則核實 · v",
    "· 規則版本",
    "題材表版本",
)


def removed_copy(
    text: Text, allowed: tuple[str, ...] = (), phrases: tuple[str, ...] = REMOVED_COPY
) -> list[str]:
    """The removed phrases on a page (REMOVED_COPY unless given), each with the first line that holds it."""

    found = []
    for phrase in phrases:
        if phrase in allowed:
            continue
        n = text.find_where(lambda line, phrase=phrase: phrase in line)
        if n >= 0:
            found.append(f"`{phrase}`（{text.at(n)}）")
    return found


# The three paragraphs of a candidate's AI note (llm_note): model text, which can repeat its prompt's words
# ("越高越好") or a news sentence. T23 and S16 drop these lines before matching (review 6884343680).
LLM_NOTE_FIELDS = ("selection", "levels", "risks")


def llm_note_lines(notes: list[Any]) -> set[str]:
    """The normalized non-blank lines of the given llm_note objects."""

    lines = set()
    for note in notes:
        for key in LLM_NOTE_FIELDS:
            value = note.get(key) if isinstance(note, dict) else None
            if isinstance(value, str):
                lines.update(normalize(line) for line in value.splitlines())
    lines.discard("")
    return lines


def without_lines(text: Text, drop: set[str]) -> Text:
    """``text`` without the whole lines in ``drop``; the kept lines keep their line numbers."""

    kept = Text(text.name, "")
    for line, number in zip(text.lines, text.numbers):
        if line not in drop:
            kept.lines.append(line)
            kept.numbers.append(number)
    return kept


# ---- T26: 主流族群前 20, the today page's second list (Issue 769; UI_COPY_SPEC §10, DESIGN_SYSTEM §5 候選列表) ----
# Mirrors frontend/src/candidates/mainstream.ts (mainstreamDefinition, mainstreamReturnText, todayListMark,
# mainstreamState) and MainstreamViews.tsx's line structure: change them together.
TODAY_MAINSTREAM = Shot("today-mainstream", "/?list=mainstream")
MAINSTREAM_TITLE = "主流族群前 20"
MAINSTREAM_EMPTY = {"missing": "尚無主流族群名單", "zero": "當日沒有主流族群"}
EXCHANGE_LABELS = {"TWSE": "上市", "TPEx": "上櫃"}  # presentation.ts exchangeLabel
# The list has no price levels (decision #1 6891614350): none of these on it, nor the chart's rule level line.
MAINSTREAM_LEVEL_WORDS = ("進場", "停損", "目標", "RR", "總分", "可買")
# 「今日名單 #n」, or 「YYYY/MM/DD 今日名單 #n」 when the today list shown is of another date.
MAINSTREAM_MARK = re.compile(r"^(?:\d{4}/\d{2}/\d{2} )?今日名單 #\d+$")


def mainstream(run: Run) -> dict:
    return run.get("mainstream", "mainstream.json")


def signed_percent(ratio: float | None) -> str:
    """mainstream.ts signedPercent: two decimals, + on a rise, 0.00% flat, — without a value."""

    if ratio is None:
        return "—"
    percent = ratio * 100
    rounded = float(f"{percent:.2f}")
    return f"{'+' if rounded > 0 else ''}{0.0 if rounded == 0 else percent:.2f}%"


def mainstream_definition(payload: dict) -> str:
    groups = sorted(payload.get("groups") or [], key=lambda group: group["rank"])
    window, cap = payload["window"], payload["group_count"]
    count = (
        f"{len(groups)} 個族群（上限 {cap} 個）"
        if len(groups) < cap
        else f"{cap} 個族群"
    )
    names = "、".join(group["name"] for group in groups)
    return (
        f"近 {window} 個交易日相對加權指數最強的 {count}：{names}；"
        f"族群內個股依 {window} 日漲幅取前 20"
    )


def mainstream_row_lines(
    item: dict, window: int, other_day: str | None = None
) -> list[str]:
    """A row's first lines: the title, the strength, then 「今日名單 #n」 when it is on the today list.

    ``other_day``: the mainstream date when the page's today list is of another date; the mark is then
    plain text that starts with it (mainstream.ts todayListMark, review 6893655832)."""

    instrument = item["instrument"]
    groups = (
        "、".join(group["name"] for group in item.get("groups") or [])
        or "無所屬主流族群"
    )
    market = EXCHANGE_LABELS.get(instrument["exchange"], "市場待核實")
    lines = [
        f"#{item['rank']} {instrument['symbol']} {instrument['name']} {market} · {groups}",
        f"近 {window} 日 {signed_percent(item.get('return_w'))}"
        f"（較加權 {signed_percent(item.get('excess_w'))}）",
    ]
    if item.get("today_list"):
        mark = f"今日名單 #{item['today_list']['rank']}"
        lines.append(f"{slash(other_day)} {mark}" if other_day else mark)
    return lines


@dataclass(frozen=True)
class ScreenList:
    """One of the today page's lists without price levels (T26 主流族群前 20, T27 接近年高前 20,
    T28 盈餘殖利率前 20): the shot, its API path, the title, the empty-state titles (``zero``, or
    by the payload's ``zero_reason`` when it has a key here), the definition and a row's lines,
    and the words that must not be on it. ``label`` names it in the messages; ``file`` is the
    saved API file (``<api>.json`` without it); ``head_badge`` is a badge closing the head line,
    after the count (and the only line after the title in an empty state)."""

    shot: Shot
    api: str
    title: str
    empty: dict[str, str]
    definition: Callable[[dict], str]
    row_lines: Callable[[dict, dict, str | None], list[str]]
    words: tuple[str, ...]
    label: str
    file: str | None = None
    head_badge: str | None = None


def screen_list(run: Run, spec: ScreenList) -> tuple[str, int, int] | str:
    """The checks T26, T27 and T28 share (frontend ScreenList.tsx): the head, the definition, each
    row's lines, 「今日名單 #n」, no price-level word or rule level line, and the 390 close column.
    Returns the empty state's summary, or (badge, rows, marks)."""

    payload = run.get(spec.api, spec.file or f"{spec.api}.json")
    text = run.text(spec.shot)
    items = payload.get("items") or []
    found = [n for n, line in enumerate(text.lines) if line == spec.title]
    # The tab reads it too and comes first: the section title is the last one.
    expect(len(found) >= 2, f"缺標題 `{spec.title}`（分頁之外的整行）")
    i = found[-1]
    status = payload.get("status")
    if spec.head_badge:
        head = text.lines[i + 1 : i + 4]
        expect(
            spec.head_badge in head,
            f"`{spec.title}` 標題列沒有 `{spec.head_badge}`：{head}",
        )
    if status != "computed" or not items:
        reason = payload.get("zero_reason")
        universe = payload.get("universe_count")
        if reason is None and isinstance(universe, int) and universe > 0:
            # x4.ts x4State: without a reason, members in the universe mean none passed.
            reason = "none_passed"
        key = (
            "missing"
            if status == "missing"
            else reason
            if isinstance(reason, str) and reason in spec.empty
            else "zero"
        )
        title = spec.empty.get(key, spec.empty["zero"])
        expect(
            text.has(title),
            f"{spec.api}.json {status}、items {len(items)}，缺 `{title}`",
        )
        expect(
            text.find_where(lambda line: CANDIDATE_ROW.match(line) is not None, i) < 0,
            f"{spec.api}.json {status} 卻有名次列",
        )
        return f"{status}：顯示 `{title}`，沒有名次列"
    day = payload.get("trading_date")
    badge = card_badge(run, text, i, day, spec.title)
    k = 1 if day == page_day(run) else 2
    count_line = f"{len(items)} 檔"
    expect(
        text.after(i, k) == count_line,
        f"`{spec.title}` 後第 {k} 行是 {text.after(i, k)!r}，預期 `{count_line}`",
    )
    if spec.head_badge:
        expect(
            text.after(i, k + 1) == spec.head_badge,
            f"`{count_line}` 後是 {text.after(i, k + 1)!r}，預期 `{spec.head_badge}`",
        )
        k += 1
    definition = spec.definition(payload)
    expect(
        text.after(i, k + 1) == definition,
        f"定義行是 {text.after(i, k + 1)!r}，預期 `{definition}`",
    )
    rows = [
        n
        for n, line in enumerate(text.lines)
        if n > i and CANDIDATE_ROW.match(line) is not None
    ]
    expect(len(rows) == len(items), f"名次列 {len(rows)}，items {len(items)}")
    # The marks link to the today list only when it is of the same date (review 6893655832).
    today_day = candidates(run).get("trading_date")
    other_day = None if today_day and day and today_day[:10] == day[:10] else day
    for row, item in zip(rows, items):
        want = spec.row_lines(item, payload, other_day)
        got = text.lines[row : row + len(want)]
        expect(
            got == want, f"第 {item['rank']} 列是 {got}，預期 {want}（{text.at(row)}）"
        )
    marks = text.count(lambda line: MAINSTREAM_MARK.match(line) is not None)
    listed = sum(1 for item in items if item.get("today_list"))
    expect(marks == listed, f"`今日名單 #n` {marks} 行，today_list 非 null {listed} 筆")
    # The list and the chart beside it, up to the hot groups under them.
    end = text.find("熱門族群", i)
    after = text.lines[i : end if end > i else len(text.lines)]
    words = sorted(
        {
            word
            for line in after
            if line != spec.head_badge
            for word in spec.words
            if word in line
        }
    )
    expect(not words, f"{spec.label}出現點位用詞 {words}")
    expect(
        not any(line.startswith(CHART_LEVELS_LINE) for line in after),
        f"右側 K 線卡有 `{CHART_LEVELS_LINE}`（{spec.label}不畫規則價位線）",
    )
    meta = run.shoot(spec.shot)[390]
    if not meta.get("ready"):
        raise Undetermined(
            f"{spec.shot.name}-390 未 ready {meta.get('error', '')}".strip()
            + pending_note(meta)
        )
    measured = meta.get("candidateRows")
    expect(measured is not None, f"{spec.shot.name}-390 沒有 candidateRows 量測")
    expect(
        len(measured) == len(items), f"390 量到 {len(measured)} 列，items {len(items)}"
    )
    problems = [
        f"#{n} 超出列邊被切：{'、'.join(row['clipped'])}"
        for n, row in enumerate(measured, start=1)
        if row["clipped"]
    ] + [
        f"#{n} 收盤欄 scrollWidth {row['numsScrollWidth']} > clientWidth {row['numsClientWidth']}"
        for n, row in enumerate(measured, start=1)
        if row["numsScrollWidth"] is not None
        and row["numsScrollWidth"] > row["numsClientWidth"]
    ]
    expect(not problems, "；".join(problems))
    return badge, len(rows), marks


MAINSTREAM_LIST = ScreenList(
    shot=TODAY_MAINSTREAM,
    api="mainstream",
    title=MAINSTREAM_TITLE,
    empty=MAINSTREAM_EMPTY,
    definition=mainstream_definition,
    row_lines=lambda item, payload, other_day: mainstream_row_lines(
        item, payload["window"], other_day
    ),
    words=MAINSTREAM_LEVEL_WORDS,
    label="第二份名單",
)


@check("today", "T26")
def t26(run: Run) -> str:
    """Issue 769: ?list=mainstream shows mainstream.json: the head, the definition, each row's lines, no price level."""

    result = screen_list(run, MAINSTREAM_LIST)
    if isinstance(result, str):
        return result
    badge, rows, marks = result
    return (
        f"{badge}、`{len(mainstream(run).get('items') or [])} 檔`、定義行；{rows} 列的名次、族群、強弱與 "
        f"`今日名單 #n` {marks} 行 = mainstream.json；沒有點位用詞與規則價位線；390 收盤欄不被切"
    )


# ---- T27: 接近年高前 20, the today page's third list (Issue 882; UI_COPY_SPEC §10, decision 7048604437) ----
# Mirrors frontend/src/candidates/h2.ts (h2Definition, h2GapText, h2State) and H2Views.tsx's line
# structure: change them together.
TODAY_H2 = Shot("today-h2", "/?list=h2")
H2_TITLE = "接近年高前 20"
H2_EMPTY = {"missing": "尚無接近年高名單", "zero": "當日沒有股票進入母體"}
# h2.ts H2_MIN_AVERAGE_LOTS, H2_PERIOD_SESSIONS: not in the API.
H2_MIN_AVERAGE_LOTS = 1000
H2_PERIOD_SESSIONS = 60
# No price levels, research status or t on the list (decision #1 7044998169, 6881314294).
H2_LEVEL_WORDS = MAINSTREAM_LEVEL_WORDS + ("持有", "回測", "t 值", "H2", "X2")


def h2_definition(payload: dict) -> str:
    universe = payload.get("universe_count")
    count = f"母體 {universe:,} 檔，" if isinstance(universe, int) else ""
    return (
        f"收盤最接近一年高點（近 {payload['window']} 個交易日最高價，價格還原除權息）的 20 檔；"
        f"{count}20 日均量 {H2_MIN_AVERAGE_LOTS:,} 張以上的上市櫃股票；"
        f"以入選後 {H2_PERIOD_SESSIONS} 個交易日為觀察期"
    )


def h2_row_lines(item: dict, payload: dict, other_day: str | None = None) -> list[str]:
    """A row's first lines: the title (no group part), 「距一年高點 ±x.xx%」 (— without a value),
    then 「今日名單 #n」 when it is on the today list (dated when the today list is of another day)."""

    instrument = item["instrument"]
    market = EXCHANGE_LABELS.get(instrument["exchange"], "市場待核實")
    lines = [
        f"#{item['rank']} {instrument['symbol']} {instrument['name']} {market}",
        f"距一年高點 {signed_percent(item.get('high_gap_240'))}",
    ]
    if item.get("today_list"):
        mark = f"今日名單 #{item['today_list']['rank']}"
        lines.append(f"{slash(other_day)} {mark}" if other_day else mark)
    return lines


H2_LIST = ScreenList(
    shot=TODAY_H2,
    # The page reads /api/strategy-lists/h2 since #1021 (/api/h2 with recent_picks).
    api="strategy-lists/h2",
    file="h2.json",
    title=H2_TITLE,
    empty=H2_EMPTY,
    definition=h2_definition,
    row_lines=h2_row_lines,
    words=H2_LEVEL_WORDS,
    label="第三份名單",
)


@check("today", "T27")
def t27(run: Run) -> str:
    """Issue 882: ?list=h2 shows h2.json: the head, the definition, each row's lines, no price level or research word."""

    result = screen_list(run, H2_LIST)
    if isinstance(result, str):
        return result
    badge, rows, marks = result
    return (
        f"{badge}、`{len(run.get('strategy-lists/h2', 'h2.json').get('items') or [])} 檔`、定義行；{rows} 列的名次、"
        f"距一年高點與 `今日名單 #n` {marks} 行 = h2.json；沒有點位、研究用詞與規則價位線；390 收盤欄不被切"
    )


# ---- T28: 盈餘殖利率前 20, the today page's fourth list (#1019; UI_COPY_SPEC §10, decisions #1 7106346106, 7114503228) ----
# Mirrors frontend/src/candidates/x4.ts (x4Definition, x4LineParts, x4State, X4_WATCH_BADGE) and X4Views.tsx's
# line structure: change them together.
TODAY_X4 = Shot("today-x4", "/?list=x4")
X4_TITLE = "盈餘殖利率前 20"
X4_WATCH_BADGE = "前瞻觀察（未通過驗證）"
X4_EMPTY = {
    "missing": "尚無盈餘殖利率名單",
    "zero": "當日沒有股票進入母體",
    "none_passed": "當日沒有月營收年增與 EPS 年增都為正的股票",
}
# x4.ts X4_MIN_AVERAGE_LOTS, X4_PERIOD_SESSIONS: not in the API.
X4_MIN_AVERAGE_LOTS = 1000
X4_PERIOD_SESSIONS = 60
# Only the head badge names the research status (decisions #1 7106346106): no research code, numbers or t.
X4_LEVEL_WORDS = MAINSTREAM_LEVEL_WORDS + (
    "持有",
    "回測",
    "t 值",
    "X4",
    "H2",
    "研究",
    "勝率",
    "驗證",
)


def x4_definition(payload: dict) -> str:
    universe = payload.get("universe_count")
    count = f"母體 {universe:,} 檔，" if isinstance(universe, int) else ""
    return (
        "月營收年增與單季 EPS 年增都為正的股票中，盈餘殖利率（最新一季 EPS × 4 ÷ 收盤）"
        f"最高的 {payload['list_size']} 檔（通過的不到 {payload['list_size']} 檔時只放那幾檔）；{count}20 日均量 {X4_MIN_AVERAGE_LOTS:,} 張以上的上市櫃股票；"
        f"以入選後 {X4_PERIOD_SESSIONS} 個交易日為觀察期"
    )


def x4_number(value: float | None, digits: int = 2) -> str:
    """x4.ts x4YieldText / epsText: fixed decimals, no sign on a rise, — without a value."""

    if value is None:
        return "—"
    rounded = round(value, digits)
    return f"{0.0 if rounded == 0 else rounded:.{digits}f}"


def x4_figures(item: dict) -> str:
    """x4.ts x4LineText: 「盈餘殖利率 12.34% · 營收年增（10 月）+25.10% · 2026Q3 EPS 3.21（去年同季 2.10）」."""

    raw = item.get("eps_yield_raw")
    yield_text = "—" if raw is None else f"{x4_number(raw * 100)}%"
    month = item.get("revenue_month")
    revenue = f"營收年增（{int(month[5:7])} 月）" if month else "營收年增 "
    quarter = item.get("quarter_eps")
    eps = (
        f"{quarter['quarter']} EPS {x4_number(quarter.get('eps'))}"
        f"（去年同季 {x4_number(quarter.get('year_before_eps'))}）"
        if quarter
        else "EPS —"
    )
    return f"盈餘殖利率 {yield_text} · {revenue}{signed_percent(item.get('revenue_yoy'))} · {eps}"


def x4_row_lines(item: dict, payload: dict, other_day: str | None = None) -> list[str]:
    """A row's first lines: the title (no group part), the figures line, then 「今日名單 #n」 when
    it is on the today list (dated when the today list is of another day)."""

    instrument = item["instrument"]
    market = EXCHANGE_LABELS.get(instrument["exchange"], "市場待核實")
    lines = [
        f"#{item['rank']} {instrument['symbol']} {instrument['name']} {market}",
        x4_figures(item),
    ]
    if item.get("today_list"):
        mark = f"今日名單 #{item['today_list']['rank']}"
        lines.append(f"{slash(other_day)} {mark}" if other_day else mark)
    return lines


X4_LIST = ScreenList(
    shot=TODAY_X4,
    api="strategy-lists/x4",
    title=X4_TITLE,
    empty=X4_EMPTY,
    definition=x4_definition,
    row_lines=x4_row_lines,
    words=X4_LEVEL_WORDS,
    label="第四份名單",
    file="x4.json",
    head_badge=X4_WATCH_BADGE,
)


@check("today", "T28")
def t28(run: Run) -> str:
    """#1019: ?list=x4 shows x4.json: the head and its warning badge, the definition, each row's lines, no price
    level or research word besides the badge."""

    result = screen_list(run, X4_LIST)
    if isinstance(result, str):
        return result
    badge, rows, marks = result
    return (
        f"{badge}、`{len(run.get('strategy-lists/x4', 'x4.json').get('items') or [])} 檔`、"
        f"`{X4_WATCH_BADGE}`、定義行；{rows} 列的名次、盈餘殖利率、營收年增與 EPS、`今日名單 #n` {marks} 行 = x4.json；"
        "沒有點位、研究用詞與規則價位線；390 收盤欄不被切"
    )


# ---- T29: 近 60 日入選過 of 接近年高前 20 and 盈餘殖利率前 20 (#1021; UI_COPY_SPEC §10, decision #1 7114503228) ----
# Mirrors frontend/src/candidates/recentPicks.ts (recentWindowText, recentPickText, recentPickRows, RECENT_NOT_TODAY)
# and RecentPicksViews.tsx's line structure: change them together.
TODAY_H2_RECENT = Shot("today-h2-recent", "/?list=h2&view=recent")
TODAY_X4_RECENT = Shot("today-x4-recent", "/?list=x4&view=recent")
RECENT_NOT_TODAY = "今日未入選"
RECENT_LINE = re.compile(r"^入選 [0-9,]+ 次 · 首次 ")
# Days listed and how often, nothing of a position or an order (#1021 scope 2).
RECENT_WORDS = ("持有", "買進", "賣出", "該賣", "權重", "部位")


def month_day(day: str | None) -> str:
    return f"{day[5:7]}/{day[8:10]}" if day else "—"


def recent_window_text(picks: dict) -> str:
    if picks["days"] >= picks["sessions"]:
        return f"近 {picks['sessions']} 個交易日"
    return f"近 {picks['days']} 個交易日（名單從 {month_day(picks.get('since'))} 起）"


def recent_row_lines(row: dict) -> list[str]:
    instrument = row["instrument"]
    market = EXCHANGE_LABELS.get(instrument["exchange"], "市場待核實")
    lines = [
        f"{instrument['symbol']} {instrument['name']} {market}",
        f"入選 {row['count']} 次 · 首次 {month_day(row['first_date'])} · 最近 {month_day(row['last_date'])}",
    ]
    if row.get("today_rank") is None:
        lines.append(RECENT_NOT_TODAY)
    return lines


def recent_order(rows: list[dict]) -> list[dict]:
    """recentPickRows: the most often first, then the latest listed, then the symbol."""

    rows = sorted(
        rows,
        key=lambda row: (row["instrument"]["symbol"], row["instrument"]["exchange"]),
    )
    rows.sort(key=lambda row: row["last_date"], reverse=True)
    return sorted(rows, key=lambda row: -row["count"])


def recent_view(run: Run, shot: Shot, api: str, file: str, title: str) -> str:
    payload = run.get(api, file)
    picks = payload.get("recent_picks")
    text = run.text(shot)
    found = [n for n, line in enumerate(text.lines) if line == title]
    expect(len(found) >= 2, f"{shot.name} 缺標題 `{title}`（分頁之外的整行）")
    i = found[-1]
    if payload.get("status") == "missing" or not picks or not picks.get("days"):
        expect(
            text.find_where(lambda line: RECENT_LINE.match(line) is not None, i) < 0,
            f"{api} 沒有近 60 日的名單卻有入選列",
        )
        return f"{shot.name}：沒有近 60 日的名單，沒有膠囊與入選列"
    items = picks.get("items") or []
    chip = f"近 60 日入選過 {len(items):,} 檔"
    expect(text.find(chip, i) > i, f"{shot.name} 缺選中的膠囊 `{chip}`")
    window = recent_window_text(picks)
    w = text.find(window, i)
    expect(w > i, f"{shot.name} 缺 `{window}`")
    rows = [n for n, line in enumerate(text.lines) if n > w and RECENT_LINE.match(line)]
    expect(
        len(rows) == len(items),
        f"{shot.name} 入選列 {len(rows)}，recent_picks.items {len(items)}",
    )
    for row, item in zip(rows, recent_order(items)):
        want = recent_row_lines(item)
        got = text.lines[row - 1 : row - 1 + len(want)]
        expect(got == want, f"{shot.name} 列是 {got}，預期 {want}（{text.at(row)}）")
    marks = text.count(lambda line: line == RECENT_NOT_TODAY)
    off = sum(1 for item in items if item.get("today_rank") is None)
    expect(
        marks == off,
        f"{shot.name} `{RECENT_NOT_TODAY}` {marks} 行，today_rank 為 null {off} 筆",
    )
    expect(
        text.find_where(lambda line: CANDIDATE_ROW.match(line) is not None, i) < 0,
        f"{shot.name} 近 60 日入選過仍有名次列",
    )
    end = text.find("熱門族群", i)
    words = sorted(
        {
            word
            for line in text.lines[i : end if end > i else len(text.lines)]
            for word in RECENT_WORDS
            if word in line
        }
    )
    expect(not words, f"{shot.name} 出現 {'、'.join(words)}")
    return f"{shot.name}：`{chip}`、`{window}`、{len(rows)} 列入選次數與日期 = {file}、`{RECENT_NOT_TODAY}` {marks} 行"


@check("today", "T29")
def t29(run: Run) -> str:
    """#1021: ?list=h2&view=recent and ?list=x4&view=recent show recent_picks: the pressed chip, the window line,
    each stock's 「入選 k 次 · 首次 · 最近」 in recentPickRows' order, 「今日未入選」 off the day's list, no
    position word."""

    return "；".join(
        recent_view(run, shot, api, file, title)
        for shot, api, file, title in (
            (TODAY_H2_RECENT, "strategy-lists/h2", "h2.json", H2_TITLE),
            (TODAY_X4_RECENT, "strategy-lists/x4", "x4.json", X4_TITLE),
        )
    )


# ---- T30: AI 名單 (#1146; UI_COPY_SPEC §10 AI 名單, DESIGN_SYSTEM §7) ----
#
# Mirrors frontend/src/today/aiList.ts (AI_LIST_*, aiListHead, aiListMeta, aiListStaleBadge,
# aiLevelsText, aiNoLevelsText) and AiListSection.tsx: the block opens the 今日名單 tab and
# ends at the folded rule list's summary (RULE_LIST_FOLD).
# Two lists (#1232): the short tab (the page's default, `/`) and the hold tab (`/?list=hold`), each read
# from /ai-list?kind=.
AI_LIST_TITLES = {"short": "AI 短線名單", "hold": "AI 持有名單"}
AI_LIST_MARK = "AI 推論，未經驗證"
AI_SHORT_NOTE = "短線：預期 1～5 個交易日，波動大。AI 推論，未經驗證，不是下單指示"
TODAY_AI_HOLD = Shot("today-ai-hold", "/?list=hold")
AI_LIST_SHOTS = (
    ("short", TODAY, "ai-list?kind=short", "ai-list.json"),
    ("hold", TODAY_AI_HOLD, "ai-list?kind=hold", "ai-list-hold.json"),
)


def ai_list_missing(kind: str) -> str:
    """aiListMissing: 「尚無 AI 短線名單（每個交易日 08:21 開盤前產出）」."""

    return f"尚無 {AI_LIST_TITLES[kind]}（每個交易日 08:21 開盤前產出）"


RULE_LIST_FOLD = "規則名單（背景計算，對答案用的基準）"
# The 同族群 line (#1504, app.ai_list.group_overlap): the overlap, or only the picks without groups.
OVERLAP_HEADS = ("同族群：", "族群無資料：")
# 每筆風險額度 (#1508, app.ai_list.pick_sizing): a pick's lots line opens with one of these.
SIZING_HEADS = ("依每筆風險額度換算", "每筆風險額度不足")
TAIPEI_TZ = timezone(timedelta(hours=8))


def ai_list_section(text: Text) -> tuple[int, int]:
    """(title line, rule-list summary line) of the AI list; (-1, -1) without a title, and
    end -1 when no rule-list summary follows (T30 fails then)."""

    start = next(
        (n for n, line in enumerate(text.lines) if line in AI_LIST_TITLES.values()),
        -1,
    )
    if start < 0:
        return -1, -1
    end = next(
        (
            n
            for n in range(start + 1, len(text.lines))
            if text.lines[n].startswith(RULE_LIST_FOLD)
        ),
        -1,
    )
    return start, end


def _mmdd(iso: str | None) -> str | None:
    return f"{iso[5:7]}/{iso[8:10]}" if iso else None


def ai_list_head(data: dict) -> str | None:
    """aiListHead: the line after the title 「AI 短線名單」, 「2026/10/16 開盤前產出（08:22）」."""

    day = data.get("session_date")
    if not day:
        return None
    at = ""
    if data.get("finished_at"):
        moment = datetime.fromisoformat(data["finished_at"]).astimezone(TAIPEI_TZ)
        at = f"（{moment:%H:%M}）"
    return f"{day.replace('-', '/')} 開盤前產出{at}"


def _ai_price(value: Any) -> str:
    return f"{value:,.2f}"


def ai_levels_text(levels: dict) -> str:
    """aiLevelsText: 「進場 站上 233.00（不追價 236.50）｜停損 226.00｜目標一 243.50／二 254.50｜RR 1.50 倍｜有效至 12/02」."""

    entry = levels["entry"]
    if entry.get("type") == "breakout":
        head = f"進場 站上 {_ai_price(entry['low'])}"
        if entry["high"] > entry["low"]:
            head += f"（不追價 {_ai_price(entry['high'])}）"
    else:
        head = f"進場區 {_ai_price(entry['low'])}～{_ai_price(entry['high'])}"
    target = _ai_price(levels["target_1"])
    if levels.get("target_2") is not None:
        target += f"／二 {_ai_price(levels['target_2'])}"
    parts = [head, f"停損 {_ai_price(levels['stop'])}", f"目標一 {target}"]
    if isinstance(levels.get("risk_reward"), (int, float)):
        parts.append(f"RR {levels['risk_reward']:.2f} 倍")
    if levels.get("valid_until"):
        parts.append(f"有效至 {_mmdd(levels['valid_until'])}")
    return "｜".join(parts)


@check("today", "T30")
def t30(run: Run) -> str:
    """#1146: the AI list (/ai-list) opens the 今日名單 tab in one §7 block before the folded rule
    list: its date and 「AI 推論，未經驗證」 (AC-1), the day's state badge and the
    「舊單，非今日訊號（MM/DD）」 badge on a list of another day (#1603),
    the failure line of a day without its own list (AC-2), each pick's rank, name and method in API
    order, its levels or the sentence in their place (no price on a pick that failed its check), and
    the corporate-action warning. #1232: both lists, the short tab (`/`, the default) and the hold
    tab (`/?list=hold`), each with its title; the short list's line under its title and 「短線到期
    MM/DD」 on each pick; 「也在持有 #n」／「也在短線 #n」 on a pick in both lists. #1504: the
    同族群 line before the picks when the list has one, none when it has none. #1508: the
    每筆風險額度 line, and each pick's lots line when it has one, none when it has none."""

    results = []
    for kind, shot, path, name in AI_LIST_SHOTS:
        try:
            results.append(f"{kind}：{t30_list(run, kind, shot, path, name)}")
        except CheckError as error:
            raise type(error)(f"{shot.name}（{kind}）：{error}") from error
    return "；".join(results)


def t30_list(run: Run, kind: str, shot: Shot, path: str, file: str) -> str:
    """T30 on one list's tab."""

    title = AI_LIST_TITLES[kind]
    data = run.get(path, file)
    expect(data.get("kind") == kind, f"/api/{path} 的 kind 是 {data.get('kind')!r}")
    text = run.text(shot)
    start, end = ai_list_section(text)
    expect(start >= 0, f"缺整行 `{title}`")
    expect(
        text.lines[start] == title,
        f"標題是 `{text.lines[start]}`，預期 `{title}`",
    )
    expect(
        end > start,
        f"`{title}` 之後缺 `{RULE_LIST_FOLD}` 開頭的行（段落沒有終點）",
    )
    lines = text.lines[start:end]
    marks = sum(1 for line in lines if line == AI_LIST_MARK)
    expect(marks == 1, f"段內整行 `{AI_LIST_MARK}` {marks} 行，預期 1（§7 每區塊一個）")
    if kind == "short":
        expect(AI_SHORT_NOTE in lines, f"段內缺整行短線標示 `{AI_SHORT_NOTE}`")
    else:
        expect(AI_SHORT_NOTE not in lines, "持有分頁不該有短線標示")
    failure = data.get("failure")
    if failure:
        expect(failure["text"] in lines, f"缺失敗句 `{failure['text']}`")
    missing = ai_list_missing(kind)
    if data.get("status") != "done":
        if not failure:
            expect(
                missing in lines,
                f"status={data.get('status')}，段內缺 `{missing}`",
            )
        return (
            f"status={data.get('status')}：`{failure['text'] if failure else missing}`"
        )
    head = ai_list_head(data)
    second = lines[1] if len(lines) > 1 else None
    expect(second == head, f"標題 `{title}` 的下一行是 {second!r}，預期 `{head}`")
    meta = f"模型 {data.get('llm_model') or '未記錄'} · 提示 {data.get('prompt_version')} · {AI_LIST_MARK}"
    expect(meta in lines, f"段內缺 `{meta}`")
    # #1603: the day's state badge (briefing.state_text) and the old list's
    # 「舊單，非今日訊號（MM/DD）」 (aiListStaleBadge); an API without briefing keeps
    # 「MM/DD 的名單」 when the list is not today's.
    briefing = data.get("briefing")
    if briefing:
        state = briefing.get("state_text")
        expect(state in lines[:4], f"標題旁缺今日狀態 badge `{state}`")
        badge = (briefing.get("stale") or {}).get("text")
    else:
        badge = (
            None
            if data.get("is_today")
            else f"{_mmdd(data.get('session_date'))} 的名單"
        )
    if badge:
        expect(badge in lines[:6], f"名單日不是今天，標題旁缺 badge `{badge}`")
    # #1504: the 同族群 line (group_overlap.text, AiListSection) is in the block when the API has
    # one, and no such line when it has none.
    overlap = (data.get("group_overlap") or {}).get("text")
    overlap_summary = (data.get("group_overlap") or {}).get("summary")
    overlap_lines = [
        n for n, line in enumerate(lines) if line.startswith(OVERLAP_HEADS)
    ]
    if overlap:
        expect(overlap in lines, f"段內缺同族群整行 `{overlap}`")
        # Folded under its one-line summary (the first screen); the shot opens it.
        expect(
            overlap_summary in lines,
            f"段內缺同族群的收合摘要 `{overlap_summary}`",
        )
        expect(
            len(overlap_lines) == 1,
            f"段內同族群的行 {len(overlap_lines)} 行，預期 1",
        )
    else:
        expect(
            not overlap_lines,
            f"group_overlap.text 是 null，段內卻有 {lines[overlap_lines[0]]!r}"
            if overlap_lines
            else "",
        )
    # #1508: the 每筆風險額度 row's summary (sizing.text, AiListSection) is a whole line of the block.
    sizing_text = (data.get("sizing") or {}).get("text")
    expect(bool(sizing_text), f"/api/{path} 沒有 sizing.text")
    expect(sizing_text in lines, f"段內缺每筆風險額度整行 `{sizing_text}`")
    picks = data.get("picks") or []
    if not picks:
        want = data.get("empty_text") or ""
        expect(want in lines, f"空名單，缺 `{want}`")
        return f"`{head}`；空名單 `{want}`"
    heads = [
        f"{pick['rank']} {pick['symbol']} {pick.get('name') or ''}".strip()
        for pick in picks
    ]
    at = [
        next((n for n, line in enumerate(lines) if line.startswith(name + " ")), -1)
        for name in heads
    ]
    problems = []
    for pick, name, n in zip(picks, heads, at):
        if n < 0:
            problems.append(f"缺以 `{name} ` 開頭的列")
            continue
        # #1232: the 「也在…」 badge and the short list's 「短線到期 MM/DD」 after the method.
        tail = " ".join(
            part
            for part in (
                pick.get("method_text") or "",
                (pick.get("also_in") or {}).get("text"),
                data.get("horizon_text") if kind == "short" else None,
            )
            if part
        )
        if not lines[n].endswith(tail):
            problems.append(
                f"{name} 的判讀方式那一行不是以 `{tail}` 結尾：{lines[n]!r}"
            )
        following = [m for m in at if m > n]
        block = lines[n : min(following) if following else len(lines)]
        if pick.get("levels"):
            want = ai_levels_text(pick["levels"])
            if want not in block:
                problems.append(f"{name} 缺 `{want}`")
        else:
            want = pick.get("expired_text") or pick.get("levels_text")
            if want not in block:
                problems.append(f"{name} 缺 `{want}`")
            priced = [line for line in block if line.startswith(("進場 ", "進場區 "))]
            if priced:
                problems.append(f"{name} 沒有通過核對或已過期卻有價位：{priced[0]!r}")
        if (
            pick.get("corporate_action_text")
            and pick["corporate_action_text"] not in block
        ):
            problems.append(f"{name} 缺除權息警示 `{pick['corporate_action_text']}`")
        # #1148: 今日不適用 after the evening's check, and one 加入追蹤／已在追蹤 per pick with levels.
        check_text = (pick.get("open_check") or {}).get("text")
        if pick.get("levels") and check_text and check_text not in block:
            problems.append(f"{name} 缺 `{check_text}`")
        # Both tabs (#1234): one button per pick with levels, none without.
        buttons = [line for line in block if line in (ADD_PLAN, TRACKED_PLAN)]
        if pick.get("levels"):
            want_button = TRACKED_PLAN if pick.get("open_plan_id") else ADD_PLAN
            if buttons != [want_button]:
                problems.append(
                    f"{name} 的追蹤按鈕是 {buttons}，預期 [`{want_button}`]"
                )
        elif buttons:
            problems.append(f"{name} 沒有價位卻有 {buttons}")
        # #1508: the lots line beside the button when the API has one, none else.
        lots = (pick.get("sizing") or {}).get("text")
        sized = [line for line in block if line.startswith(SIZING_HEADS)]
        if lots:
            if sized != [lots]:
                problems.append(f"{name} 的張數行是 {sized}，預期 [`{lots}`]")
        elif sized:
            problems.append(f"{name} 的 sizing 是 null 卻有 {sized[0]!r}")
    order = [n for n in at if n >= 0]
    expect(order == sorted(order), f"名次順序 {heads} 與 API 不同")
    if overlap and order:
        expect(
            overlap_lines[0] < order[0],
            f"同族群那一行在第 1 檔之後：{overlap!r}",
        )
    expect(not problems, "；".join(problems))
    shown = sum(1 for pick in picks if pick.get("levels"))
    corporate = sum(1 for pick in picks if pick.get("corporate_action_text"))
    tracked = sum(
        1 for pick in picks if pick.get("levels") and pick.get("open_plan_id")
    )
    buttons = f"`{ADD_PLAN}` {shown - tracked}、`{TRACKED_PLAN}` {tracked}"
    sized = sum(1 for pick in picks if pick.get("sizing"))
    return (
        f"`{head}`、`{AI_LIST_MARK}` 1 行{f'、badge `{badge}`' if badge else ''}"
        f"{'、失敗句' if failure else ''}"
        f"{f'、同族群 {len(overlap_lines)} 行' if overlap else '、沒有同族群'}"
        f"；{len(picks)} 檔依名次（{shown} 檔有價位、"
        f"{len(picks) - shown} 檔寫原因；除權息警示 {corporate} 檔；{buttons}；"
        f"張數 {sized} 檔）；`{sizing_text}`"
    )


@check("today", "T23")
def t23(run: Run) -> str:
    """Issue 729: the 今日名單 page, desktop and phone, shows none of the removed copy (Issue 693's line among it).
    The candidates' AI notes are data, so their lines are dropped first (review 6884343680)."""

    try:
        items = candidates(run).get("items") or []
    except CheckError:
        items = []  # no list: nothing to drop; the page's own words are still matched
    notes = llm_note_lines([item.get("llm_note") for item in items])
    problems = []
    for width in (1280, 390):
        found = removed_copy(without_lines(run.text(TODAY, width), notes))
        if found:
            problems.append(f"today-{width}：" + "、".join(found))
    expect(not problems, "出現已拿掉的說明文字：" + "；".join(problems))
    return f"today-1280／390 沒有 {len(REMOVED_COPY)} 句已拿掉的說明文字"


def no_removed_copy(run: Run, shots: list[Shot], news: tuple[str, ...] = ()) -> str:
    """Issue 732: none of the shots, at any of their widths, shows the removed copy. The shots named in ``news``
    carry third-party news text, so they are matched against NEWS_UI_COPY only (review 6884044663)."""

    problems = []
    for shot in shots:
        phrases = NEWS_UI_COPY if shot.name in news else REMOVED_COPY
        for width in shot.widths:
            found = removed_copy(run.text(shot, width), phrases=phrases)
            if found:
                problems.append(f"{shot.name}-{width}：" + "、".join(found))
    expect(not problems, "出現已拿掉的說明文字：" + "；".join(problems))
    names = "、".join(
        f"{shot.name}-{'／'.join(str(width) for width in shot.widths)}"
        for shot in shots
    )
    counted = f"{len(REMOVED_COPY)} 句已拿掉的說明文字"
    if news and all(shot.name in news for shot in shots):
        counted = (
            f"{len(NEWS_UI_COPY)} 句新聞頁自己的已拿掉文字（有新聞內文，不比其他句）"
        )
    elif news:
        counted += f"（有新聞內文的 {'、'.join(news)} 只比 {len(NEWS_UI_COPY)} 句新聞頁自己的字）"
    return f"{names} 沒有 {counted}"


@check("today", "T24")
def t24(run: Run) -> str:
    """Issue 732 (4-8, N-4 to N-6): the market page, each index selected, shows none of the removed copy."""

    return no_removed_copy(run, [MARKET, MARKET_TPEX, MARKET_TX])


@check("news", "N9")
def n9(run: Run) -> str:
    """Issue 732 (3-4 to 3-6, 4-12, N-7): the news tabs and the detail show none of the news UI's removed copy
    (every shot carries news text, so NEWS_UI_COPY only)."""

    shots = news_shots(run)
    return no_removed_copy(run, shots, news=tuple(shot.name for shot in shots))


@check("themes", "G10")
def g10(run: Run) -> str:
    """Issue 732 (4-10, N-8): both boards and the theme detail show none of the removed copy; the detail lists
    related news titles, so it is matched against NEWS_UI_COPY."""

    return no_removed_copy(run, themes_shots(run), news=("theme-detail",))


@check("stocks", "S17")
def s17(run: Run, stock: Stock | None) -> str:
    """Issue 732 (4-11): the stock directory shows none of the removed copy."""

    return no_removed_copy(run, [STOCKS])


@check("actions", "A19")
def a19(run: Run) -> str:
    """Issue 732 (3-7, 3-8, 4-9, N-1 to N-3): 我的追蹤 (and the old URL) shows none of the removed copy."""

    return no_removed_copy(run, [ACTIONS, ACTIONS_LEGACY])


@check("today", "T14")
def t14(run: Run) -> str:
    """The today page keeps one market line (加權, 櫃買, the date when not the page date, 看大盤 →), not the four widgets."""

    text, overview = run.text(TODAY), run.dashboard().get("market_overview") or {}
    rows = {item.get("exchange"): item for item in overview.get("exchanges") or []}
    day = overview.get("trading_date")
    lines = [summary_line(rows.get(code) or {}, name) for code, name in SUMMARY_NAMES]
    # #661: the line has its own date only when it is not the page date (the navbar states that).
    lines += (
        []
        if day and day == page_day(run)
        else [f"資料 {slash(day)}" if day else PENDING_DATE]
    ) + [MARKET_LINK]
    # One line of the page per part, in order (the navbar has its own 資料 badge, so search from the first item).
    start = text.find(lines[0])
    expect(start >= 0, f"缺整行 `{lines[0]}`（{text.name}）")
    got = [text.after(start, k) for k in range(len(lines))]
    expect(
        got == lines,
        "摘要列是 "
        + "、".join(f"`{line}`" for line in got if line is not None)
        + "，預期 "
        + "、".join(f"`{line}`" for line in lines),
    )
    candidates_at = candidates_title(text)
    expect(
        candidates_at < 0 or start < candidates_at,
        f"摘要列在 `{CANDIDATES_TITLE}` 之後",
    )
    # The overview moved to /market: its widgets' own lines are not on the today page.
    old = [line for line in ("漲跌家數（股票）", "括號為漲停／跌停") if text.has(line)]
    expect(
        not old, "今日名單頁仍有大盤概況的 " + "、".join(f"`{line}`" for line in old)
    )
    return "、".join(f"`{line}`" for line in lines) + f"（{text.at(start)}）"


@check("today", "T15")
def t15(run: Run) -> str:
    """The shared daily K chart (the stock page's K-line card) of 加權指數 by default and of the TPEX / TX rows
    selected through ?index=: one chart per page, its badge, count and newest row; TX with its attribution."""

    found = []
    for shot, title, path, name, digits in MARKET_CHARTS:
        text = run.text(shot)
        try:
            payload = run.get(path, name)
        except Undetermined as exc:
            # No instrument yet (TPEX / TX before their first collect): the page
            # shows the chart without daily bars (MarketPage notFound).
            if "回 404" not in str(exc):
                raise
            payload = {"bars": []}
        i = text.find(title)
        expect(i >= 0, f"缺整行 `{title}`（{text.name}）")
        others = [other for other in CHART_TITLES if other != title and text.has(other)]
        expect(
            not others,
            f"{text.name} 只該有 `{title}` 一張圖，另有 "
            + "、".join(f"`{other}`" for other in others),
        )
        expect(
            text.find(INDEX_TABLE_TITLE) < i,
            f"`{title}` 不在 `{INDEX_TABLE_TITLE}` 之後（{text.name}）",
        )
        if digits == 0:
            expect(
                text.find(TAIFEX_ATTRIBUTION, i) >= 0,
                f"台指期之後缺整行 `{TAIFEX_ATTRIBUTION}`（{text.name}）",
            )
        if not payload.get("bars"):
            expect(
                text.find(NO_BARS, i) >= 0,
                f"`{title}`：API 沒有日線，缺整行 `{NO_BARS}`",
            )
            found.append(f"`{title}` `{NO_BARS}`")
            continue
        bars = [bar for bar in payload["bars"] if drawable(bar)]
        expect(bool(bars), f"`{title}`：API 的日線沒有一根可畫的 K 棒")
        as_of = payload.get("data_as_of")
        badge = card_badge(run, text, i, as_of, title)
        count = f"最近 {payload.get('count')} 根日線"
        expect(text.find(count, i) >= 0, f"`{title}`：缺整行 `{count}`")
        # The data table (newest first): date, then 開 高 低 收 in 點, tab separated.
        newest = bars[-1]
        row = f"{slash(newest['date'])}\t" + "\t".join(
            fixed(newest[key], digits) for key in ("open", "high", "low", "close")
        )
        k = text.find_where(lambda line: line.startswith(row), i)
        expect(k >= 0, f"`{title}`：資料表缺最新一根 `{row}`")
        found.append(f"{badge}、`{count}`、最新 `{row}`")
    return "；".join(found)


# ---- T16: the market page's index table (Issue 564; 547's dates, 561's MA60; UI_COPY_SPEC §11) ----

INDEX_TABLE_TITLE = "指數總表"  # INDEX_TABLE_TITLE in market/marketOverview.ts
# INDEX_SOURCE_NOTE in market/marketOverview.ts: once (#661), in the table's 資料說明 (#666).
INDEX_SOURCE_NOTE = "來源：加權指數 臺灣證券交易所；櫃買指數 證券櫃檯買賣中心；台指期近月 臺灣期貨交易所"
OVERVIEW_TITLE = "大盤概況"
# INDEX_SPECS in market/marketOverview.ts: the row key -> (name shown, price decimals), in table order.
# Issue 633: the page lists the Taiwan rows only; the API still returns the four US rows after them.
INDEX_SPECS = {
    "taiex": ("加權指數", 2),
    "tpex": ("櫃買指數", 2),
    "tx": ("台指期近月", 0),
}
# What the US rows and their notes read before Issue 633; none of these is a line of the page now.
US_LINES = ("美股", "美股（前一交易日）", "資料來源：FinMind（個人非商業使用）")
US_NAMES = ("S&P 500", "NASDAQ 綜合指數", "道瓊工業指數", "費城半導體指數")
INDEX_MA60_POSITION = {"above": "之上", "below": "之下", "equal": "持平"}


def index_missing_text(row: dict) -> str:
    """indexMissingText in market/marketOverview.ts."""

    if row.get("reason") == "no_verified_session":
        return "無資料：尚無已驗證的資料日"
    if row.get("reason") == "fetch_failed":
        day = row.get("last_attempt_date")
        return f"無資料：最近一次擷取失敗{f'（{slash(day)}）' if day else ''}"
    return "無資料：尚未收集"


def index_ma60_text(row: dict, digits: int) -> str:
    """indexMa60Cell in market/marketOverview.ts, as the cell's text."""

    item = row.get("ma60") if row.get("status") == "available" else None
    if not item:
        return "—"
    position = INDEX_MA60_POSITION.get(item.get("position") or "")
    if item.get("status") == "available" and item.get("ma60") is not None and position:
        return f"{position} 季線 {fixed(item['ma60'], digits)}"
    if item.get("status") == "insufficient":
        count = item.get("close_count")
        shown = "—" if count is None else fixed(count, 0)
        return f"資料不足（{shown}／{item.get('required_closes')} 日）"
    reasons = {
        "not_collected": "日線未收集",
        "row_date_mismatch": f"日線最新為 {slash(item.get('latest_trading_date') or '—')}",
        "indicator_not_computed": "季線尚未計算",
    }
    reason = reasons.get(item.get("reason") or "")
    return f"無資料：{reason}" if reason else "無資料"


def index_row_line(row: dict, page: str | None = None) -> str:
    """One table row as the page text has it (cells tab-separated; IndexTableView in market/MarketViews.tsx).

    #661 (decision 6835320079 D-c): no 資料日 column. The name cell ends with a line of its own (the
    missing-data reason, or 「資料 YYYY/MM/DD」 plus 非最新 for a row not of the page date): the
    `<div class="market-index-asof">` RowDateLine draws last in the cell.  innerText breaks after
    that block, before the next cell's tab, so such a row is three lines: `name`, `<that line>` and
    `<TAB><cells>` (#861; #858's market-1280.txt lines 45-46).  A row of the page date is one line.
    """

    name, digits = INDEX_SPECS[row["key"]]
    month = row.get("contract_month") if row.get("status") == "available" else None
    if month:
        shown = f"{month[:4]}/{month[4:]}" if re.fullmatch(r"\d{6}", month) else month
        name += f" 合約 {shown}"
    source = (row.get("source") or {}).get("label") or "—"
    if row.get("status") != "available" or not row.get("trading_date"):
        return f"{name}\n{index_missing_text(row)}\n\t" + "\t".join(
            ["—", "—", "—", "—", source]
        )
    close, change, pct = row.get("close"), row.get("change"), row.get("change_pct")
    roll = row.get("change_status") == "contract_roll"
    stale = row.get("freshness") == "stale"
    date = None
    if stale or row["trading_date"][:10] != page:
        date = f"資料 {slash(row['trading_date'])}" + (" 非最新" if stale else "")
    cells = "\t".join(
        [
            "—" if close is None else fixed(close, digits),
            "換月" if roll else "—" if change is None else fixed(change, digits, True),
            "換月" if roll else "—" if pct is None else f"{fixed(pct * 100, 2, True)}%",
            index_ma60_text(row, digits),
            source,
        ]
    )
    return f"{name}\t{cells}" if date is None else f"{name}\n{date}\n\t{cells}"


@check("today", "T16")
def t16(run: Run) -> str:
    """The index table between 大盤概況 and the chart: the three Taiwan rows, no US rows (Issue 633)."""

    text = run.text(MARKET)
    overview = run.dashboard().get("market_overview") or {}
    rows = [
        row for row in overview.get("indexes") or [] if row.get("key") in INDEX_SPECS
    ]
    expect(
        [row.get("key") for row in rows] == list(INDEX_SPECS),
        f"dashboard.market_overview.indexes 的台股列是 {[row.get('key') for row in rows]}，預期 {list(INDEX_SPECS)}",
    )
    start, chart = text.find(INDEX_TABLE_TITLE), text.find(CHART_TITLES[0])
    expect(
        text.find(OVERVIEW_TITLE) < start
        and start >= 0
        and (chart < 0 or start < chart),
        f"缺整行 `{INDEX_TABLE_TITLE}`，或不在 `{OVERVIEW_TITLE}` 與 `{CHART_TITLES[0]}` 之間",
    )
    found, at = [], start
    for row in rows:
        line = index_row_line(row, page_day(run))
        first, *rest = line.split("\n")
        k = text.find(first, at + 1)
        expect(k > at, f"{row['key']}：缺整行 `{first}`，或不在前一列之後")
        for n, part in enumerate(rest, start=1):
            expect(
                text.after(k, n) == part,
                f"{row['key']}：`{first}` 下一行是 {text.after(k, n)!r}，預期 `{part}`（{text.at(k)}）",
            )
        at = k + len(rest)
        found.append(f"`{line.replace(chr(10), ' ⏎ ')}`")
    # #661: no 資料日 column, and the 來源 sentence once; #666 moved it from under the table
    # into the table's 資料說明 (the screenshot opens it), so it comes before the header.
    header = text.find_where(lambda line: line.startswith("指數\t"), start)
    expect(
        header < 0 or "資料日" not in text.lines[header].split("\t"),
        f"指數總表仍有 `資料日` 欄（{text.at(header)}）",
    )
    sources = text.count(lambda line: line == INDEX_SOURCE_NOTE)
    expect(sources == 1, f"`{INDEX_SOURCE_NOTE}` {sources} 行，預期 1 行（資料說明內）")
    source = text.find(INDEX_SOURCE_NOTE, start)
    expect(
        start < source and (header < 0 or source < header),
        f"`{INDEX_SOURCE_NOTE}` 不在 `{INDEX_TABLE_TITLE}` 的資料說明內（表頭之前）：{text.at(source)}",
    )
    expect(
        text.find(TAIFEX_ATTRIBUTION, start) >= 0,
        f"`{INDEX_TABLE_TITLE}` 之後缺整行 `{TAIFEX_ATTRIBUTION}`（資料說明）",
    )
    shown = [line for line in US_LINES if text.has(line)] + [
        name
        for name in US_NAMES
        if text.find_where(lambda line, name=name: line.startswith(name + "\t")) >= 0
    ]
    expect(not shown, "大盤頁仍有美股的 " + "、".join(f"`{line}`" for line in shown))
    return "；".join(found) + "；沒有美股列"


# ---- news ----

NEWS_TABS = {
    "domestic": (
        "news?category=domestic&limit=20",
        "news-domestic.json",
        Shot("news", "/news"),
        "目前沒有符合條件的國內新聞。",
    ),
    "international": (
        "news?category=international&limit=20",
        "news-international.json",
        Shot("news-international", "/news?tab=international", (1280,)),
        "目前沒有符合條件的國際新聞。",
    ),
    "official": (
        "news?source_kind=official_disclosure&limit=20",
        "news-official.json",
        Shot("news-official", "/news?tab=official", (1280,)),
        "目前沒有符合條件的官方公告。",
    ),
}


def news_items(run: Run, tab: str) -> list[dict]:
    path, name, _shot, _empty = NEWS_TABS[tab]
    return run.get(path, name).get("items") or []


def news_text(run: Run, tab: str) -> Text:
    return run.text(NEWS_TABS[tab][2])


def news_source_label(source: str | None) -> str:
    """Same as newsSourceLabel in frontend/src/presentation.ts."""

    if not source:
        return "官方公告資料"
    value = source.strip()
    lowered = value.lower()
    if lowered == "mops" or lowered.startswith("mops_"):
        return "公開資訊觀測站公告"
    if lowered.startswith("tpex"):
        return "櫃買中心官方資料"
    if lowered.startswith("twse"):
        return "證交所官方資料"
    return value if "官方" in value else "官方公告資料"


# Same as cleanNewsLead in frontend/src/news/newsView.ts (#523, NEWS_SPEC §6): the pages
# show a title without its leading marks and byline; the API keeps the source title.
LEAD_MARKS = re.compile(r"^[\s■□▪▫◆◇◈●○◎◉•・‧∙★☆▲△▶►▸▷※]+")
LEAD_BRACKET = re.compile(r"^[\[［【〔(（]([^\]］】〕)）]{1,30})[\]］】〕)）]")
BYLINE_BRACKET = re.compile(r"記者|報導$|電$|新聞網|新聞$")
LEAD_REPORTER = re.compile(
    r"^(?:實習)?記者[^／/╱\s]{1,12}[／/╱][^，。；、\s]{0,10}?報導"
)


def display_title(title: str | None) -> str:
    text = re.sub(r"\s+", " ", title or "").strip()
    if not text:
        return "標題未提供"
    rest = text
    for _ in range(4):
        before = rest
        rest = LEAD_MARKS.sub("", rest)
        bracket = LEAD_BRACKET.match(rest)
        if bracket and BYLINE_BRACKET.search(bracket.group(1).strip()):
            rest = rest[bracket.end() :]
        rest = LEAD_REPORTER.sub("", rest).lstrip()
        if rest == before:
            break
    return rest or text


def news_detail_id(run: Run) -> Any:
    items = news_items(run, "domestic")
    if not items:
        raise Undetermined("news-domestic.json 的 items 為空，沒有詳情 id")
    done = [item for item in items if (item.get("ai") or {}).get("status") == "done"]
    return (done or items)[0]["id"]


@check("news", "N1")
def n1(run: Run) -> str:
    return usable(run, news_shots(run))


def in_order(text: Text, wanted: list[str]) -> str | None:
    """None when every line appears whole and in order, else what is missing."""

    position = 0
    for line in wanted:
        i = text.find(line, position)
        if i < 0:
            return f"缺 `{line}`" + ("（或順序不對）" if text.has(line) else "")
        position = i + 1
    return None


@check("news", "N2")
def n2(run: Run) -> str:
    notes, problems = [], []
    for tab, (_path, _name, _shot, empty) in NEWS_TABS.items():
        items, text = news_items(run, tab), news_text(run, tab)
        if not items:
            if not text.has(empty):
                problems.append(f"{tab}：items 空，缺 `{empty}`")
            notes.append(f"{tab} 空")
            continue
        if tab == "official":
            wanted = []
            for item in items[:3]:
                wanted.append(news_source_label(item.get("source_name")))
                if item.get("event_date"):
                    wanted.append(f"事件日 {slash(item['event_date'])}")
        else:
            wanted = [display_title(item["title"]) for item in items[:3]]
        missing = in_order(text, wanted)
        if missing:
            problems.append(f"{tab}：{missing}（{text.name}）")
        notes.append(f"{tab} 前 {min(3, len(items))} 則")
    expect(not problems, "；".join(problems))
    return "、".join(notes) + "依序出現"


@check("news", "N3")
def n3(run: Run) -> str:
    notes, problems = [], []
    for tab in NEWS_TABS:
        items, text = news_items(run, tab), news_text(run, tab)
        lines = text.count(lambda line: bool(TIME_LINE.match(line)))
        notes.append(f"{tab} {lines}／{len(items)}")
        if lines != len(items):
            problems.append(f"{tab}：時間行 {lines}，items {len(items)}")
    expect(not problems, "；".join(problems))
    return "時間行 " + "、".join(notes)


@check("news", "N4")
def n4(run: Run) -> str:
    notes, problems = [], []
    for tab in NEWS_TABS:
        items, text = news_items(run, tab), news_text(run, tab)
        done = sum(usable_ai(item.get("ai")) for item in items)
        marks = text.count(lambda line: line == "AI 推論")
        notes.append(f"{tab} {marks}／{done}")
        if marks != done:
            problems.append(f"{tab}：`AI 推論` {marks} 行，API 有 AI 判讀 {done} 則")
    expect(not problems, "；".join(problems))
    return "`AI 推論`／AI 判讀 " + "、".join(notes)


@check("news", "N5")
def n5(run: Run) -> str:
    latest = run.facts()["news_latest_published_at"]
    expect(latest is not None, "facts news_latest_published_at 為 null")
    published = datetime.fromisoformat(str(latest)[:19]) + timedelta(hours=8)
    now = run.now.astimezone(TAIPEI).replace(tzinfo=None)
    expect(published <= now, f"最新新聞 {published}（台北）晚於現在 {now:%F %T}")
    text = news_text(run, "domestic")
    i = text.find_where(lambda line: bool(TIME_LINE.match(line)))
    expect(i >= 0, "國內分頁沒有時間行")
    found = re.search(r"([0-9]{4})/([0-9]{2})/([0-9]{2})", text.lines[i])
    if found:
        day = datetime(*map(int, found.groups())).date()
        expect(day <= now.date(), f"國內第一則 {text.lines[i]!r} 晚於今天 {now.date()}")
    return f"最新新聞 {published:%F %H:%M}（台北）≤ 現在；國內第一則 `{text.lines[i]}`"


def taipei_minute(value: Any) -> str | None:
    """Same as formatTaipeiInstant in frontend/src/news/newsView.ts: None without a zone."""

    if not isinstance(value, str) or not re.search(r"(?:Z|[+-]\d\d:\d\d)$", value):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return f"{parsed.astimezone(TAIPEI):%Y/%m/%d %H:%M}"


@check("news", "N6")
def n6(run: Run) -> str:
    news_id = news_detail_id(run)
    detail = run.get(f"news/{news_id}", "news-detail.json")
    text = run.text(Shot("news-detail", f"/news/{news_id}"))
    expect(text.has("來源事實"), "缺整行 `來源事實`")
    i = text.find("AI 摘要與判讀")
    expect(i >= 0, "缺整行 `AI 摘要與判讀`")
    expect(
        text.after(i) == "AI 推論",
        f"`AI 摘要與判讀` 下一行是 {text.after(i)!r}，預期 `AI 推論`",
    )
    # #676: no AI theme candidates, even of a news_v3 result that has them.
    shown = [line for line in text.lines if "候選題材" in line or "題材核對" in line]
    expect(not shown, f"詳情仍顯示 AI 題材候選：{shown!r}")
    ai = detail.get("ai") or {}
    if ai.get("status") == "done":
        generated = taipei_minute(ai.get("generated_at"))
        expect(
            generated is not None,
            f"ai.generated_at {ai.get('generated_at')!r} 沒有時區",
        )
        # Issue 732 (3-5): the line is the time only; the model, prompt version and check rule left the page.
        stamp = f"產生時間 {generated}"
        expect(text.has(stamp), f"缺整行 `{stamp}`")
        return f"id {news_id}：來源事實／AI 摘要與判讀分欄，`{stamp}`"
    expect(text.has("此則尚未產生 AI 摘要與判讀。"), "ai 未完成，缺空狀態文案")
    return f"id {news_id}：AI 未完成，顯示空狀態"


# ---- themes ----

THEMES = Shot("themes", "/themes")
THEMES_THEME = Shot("themes-theme", "/themes?board=theme", (1280,))


def board(run: Run, kind: str) -> dict:
    return run.get(f"themes?board={kind}&limit=100", f"themes-{kind}.json")


def theme_detail(run: Run) -> tuple[dict, Text]:
    theme_id, _ = run.T()
    payload = run.get(f"themes/{theme_id}", "theme-detail.json")
    return payload, run.text(Shot("theme-detail", f"/themes/{theme_id}"))


@check("themes", "G1")
def g1(run: Run) -> str:
    return usable(run, themes_shots(run))


@check("themes", "G2")
def g2(run: Run) -> str:
    latest = run.facts()["group_scores_latest_trading_date"]
    notes, problems = [], []
    for kind, title, shot in (
        ("industry", "產業榜", THEMES),
        ("theme", "題材榜", THEMES_THEME),
    ):
        payload, text = board(run, kind), run.text(shot)
        meta = payload.get("meta") or {}
        b = meta.get("trading_date")
        # #666: the tab names the board, so the board line is 「共 N 個」 (UI_COPY_SPEC §8.5).
        heading = f"共 {meta.get('total')} 個"
        i = text.find(heading)
        if i < 0:
            problems.append(f"{title}：缺整行 `{heading}`（{text.name}）")
            continue
        try:
            notes.append(card_badge(run, text, i, b, heading))
        except Fail as exc:
            problems.append(str(exc))
        if b != latest:
            problems.append(f"{title} B {b} ≠ facts {latest}")
    expect(not problems, "；".join(problems))
    return "、".join(notes) + f"；= facts {latest}"


# G2 failing on a board without a date already counts the missing scores once.
@check("themes", "G3", after=("G2",))
def g3(run: Run) -> str:
    payload = board(run, "industry")
    items = payload.get("items") or []
    wide, narrow = run.text(THEMES), run.text(THEMES, 390)
    if not items:
        return empty_board(run, payload, wide, "themes-industry.json")
    expect(
        wide.find_where(lambda line: line.startswith("排名\t族群")) < 0,
        "1280 仍有 `排名\\t族群` 表頭：族群榜應是兩行清單，不是表格（Issue 522）",
    )
    for text in (wide, narrow):
        for item in (items[0], items[-1]):
            board_row(text, item)
    first, last = items[0]["display_name"], items[-1]["display_name"]
    return f"1280 與 390：`#1` → `{first}`…`#{items[-1]['rank']}` → `{last}`，五分項與成員數同 API"


# BOARD_COMPONENTS in frontend/src/themes/themeBoards.ts, in the page's order.
BOARD_COMPONENTS = (
    ("relative_return", "相對報酬"),
    ("breadth", "廣度"),
    ("volume_strength", "量能"),
    ("institutional_flow", "法人"),
    ("catalyst", "催化劑"),
)


def board_component(value: float | None) -> str:
    """formatComponent: a 0–1 percentile on 0–100, no data 「—」."""
    return "—" if value is None else fixed(value * 100, 0)


def board_count(value: int | None) -> str:
    return "—" if value is None else str(value)


def board_row(text: Text, item: dict) -> None:
    """One board row (Issue 522, BoardRow in ThemeViews.tsx): `#<rank>`, the name, then after the
    `分數 …` line and the 五分項 button the folded components (screenshot.cjs opens every <details>)
    as label and value lines, and 成員（檔） eligible／total."""

    rank, name = item["rank"], item["display_name"]
    i = text.find(f"#{rank}")
    expect(i >= 0, f"{text.name} 缺整行 `#{rank}`")
    expect(
        text.after(i) == name,
        f"{text.name} `#{rank}` 下一行是 {text.after(i)!r}，預期 `{name}`（{text.at(i)}）",
    )
    j = text.find_where(lambda line: line.startswith("分數 "), i)
    expect(j >= 0, f"{text.name} `#{rank}` 之後缺 `分數 …` 行")
    components = item.get("components") or {}
    want = [
        part
        for key, label in BOARD_COMPONENTS
        for part in (label, board_component(components.get(key)))
    ]
    members = f"{board_count(item.get('eligible_members'))}／{board_count(item.get('member_count'))}"
    want += ["成員（檔）", members]
    got = text.lines[j + 2 : j + 2 + len(want)]
    expect(
        got == want,
        f"{text.name} `#{rank}` 的五分項是 {got}，預期 {want}（{text.at(j)}）",
    )


@check("themes", "G4")
def g4(run: Run) -> str:
    """Issue 627: the page no longer lists the news theme suggestions."""

    text = run.text(THEMES)
    gone = ["新聞題材建議", "新聞聚合 · AI 推論", "目前沒有新聞題材建議"]
    shown = [line for line in gone if text.has(line)]
    expect(not shown, "族群頁仍有 " + "、".join(f"`{line}`" for line in shown))
    return "族群頁沒有新聞題材建議區"


def members(run: Run) -> dict:
    return run.theme_members()


@check("themes", "G5")
def g5(run: Run) -> str:
    _payload, text = theme_detail(run)
    b = board(run, "industry")["meta"].get("trading_date") or ""
    badges = []
    for title in ("熱度走勢", "五分項"):
        i = text.find(title)
        expect(i >= 0, f"缺整行 `{title}`")
        badges.append(card_badge(run, text, i, b or None, title))
    m = (members(run).get("meta") or {}).get("data_as_of")
    expect(m is not None, "theme-members.json 沒有 meta.data_as_of（M）")
    # #661 (D-b): 「成員資料截至」 only when the members' day is not the page date.
    line = f"成員資料截至 {slash(m)}"
    shown = text.find_where(lambda value: value.startswith("成員資料截至")) >= 0
    if m[:10] == page_day(run):
        expect(not shown, f"成員資料與頁面同日 {slash(m)}，不應再寫 `成員資料截至`")
        line = f"成員資料與頁面同日 {slash(m)}，不另寫"
    else:
        expect(
            text.find_where(lambda value: value.startswith(line)) >= 0,
            f"缺 `{line}` 這行",
        )
    return "；".join(badges) + f"；`{line}`"


@check("themes", "G6")
def g6(run: Run) -> str:
    _payload, text = theme_detail(run)
    # The theme board appends 證據 (UI_COPY_SPEC §8.5).
    header = "代號\t名稱\t市場\t收盤（元）\t漲跌幅（%）\t成交金額（億元）\t5 日相對（%）\t20 日相對（%）"
    expect(text.find_where(lambda line: line.startswith(header)) >= 0, "缺成員表頭")
    payload = members(run)
    items, total = (
        payload.get("items") or [],
        (payload.get("meta") or {}).get("total") or 0,
    )
    if items:
        symbol, name = items[0]["symbol"], items[0]["name"]
        expect(
            text.find_where(lambda line: symbol in line and name in line) >= 0,
            f"沒有同時含 `{symbol}` 與 `{name}` 的行",
        )
    pages = math.ceil(total / 30)
    # MemberPager (frontend/src/themes/ThemeViews.tsx) drops the page part for one page.
    pager = f"第 1／{pages} 頁 · 共 {total:,} 檔" if pages > 1 else f"共 {total:,} 檔"
    expect(text.has(pager), f"缺整行 `{pager}`")
    first = f"{items[0]['symbol']} {items[0]['name']}" if items else "（無成員）"
    return f"表頭、第一個成員 {first}、`{pager}`"


@check("themes", "G7")
def g7(run: Run) -> str:
    payload, text = theme_detail(run)  # T first: without it there is no path to compare
    today = run.text(TODAY)
    start = today.find("熱門族群")
    i = today.find("#1", max(start, 0))
    expect(i >= 0, "今日頁 `熱門族群` 之後缺 `#1`")
    today_name = today.after(i)
    board_name = (board(run, "industry").get("items") or [{}])[0].get("display_name")
    detail_name = (payload.get("theme") or {}).get("display_name")
    expect(
        today_name == board_name == detail_name,
        f"今日 #1 {today_name!r}、產業榜 #1 {board_name!r}、詳情 {detail_name!r} 不一致",
    )
    back = text.find_where(
        lambda line: line.startswith("← 回到") and line.endswith("榜")
    )
    expect(back >= 0, "詳情缺 `← 回到…榜`")
    stop = text.find_where(lambda line: line.startswith("排名"), back + 1)
    stop = stop if stop >= 0 else len(text.lines)
    expect(
        detail_name in text.lines[back + 1 : stop],
        f"詳情 `{text.lines[back]}` 與 `排名` 之間沒有整行 `{detail_name}`",
    )
    return f"今日 #1 = 產業榜 #1 = 詳情 = `{detail_name}`"


def turnover_order(item: dict) -> tuple:
    """The API's sort=turnover key: largest first, null last, then symbol (#280)."""

    value = item.get("turnover")
    return (value is None, -(value or 0), item["symbol"], item.get("exchange") or "")


@check("themes", "G8")
def g8(run: Run) -> str:
    _payload, text = theme_detail(run)
    items = members(run).get("items") or []
    symbols = [item["symbol"] for item in items]
    expected = [item["symbol"] for item in sorted(items, key=turnover_order)]
    expect(
        symbols == expected,
        f"theme-members.json 不是依成交金額由大到小：{'、'.join(symbols)}，預期 {'、'.join(expected)}",
    )
    # Member rows of the 1280 table start with the symbol cell.
    shown = [
        symbol
        for line in text.lines
        for symbol in symbols
        if line.startswith(f"{symbol}\t")
    ]
    expect(
        shown == symbols,
        f"頁面成員順序 {'、'.join(shown) or '（無）'} ≠ sort=turnover 的 {'、'.join(symbols)}",
    )
    return f"成員依成交金額：{'、'.join(symbols) or '（無成員）'}"


@check("themes", "G9", after=("G2",))
def g9(run: Run) -> str:
    """Issue 654 / 675: each board row's three returns (text, no background) and five component bars, then the
    detail's five bars and three returns (T, upstream today T5), against the board API (graphics, T19 has the helpers)."""

    problems, counted = [], []
    for kind, shot in (("industry", THEMES), ("theme", THEMES_THEME)):
        items = board(run, kind).get("items") or []
        tokens, bars, chips = graphics_of(run.shoot(shot)[1280], f"{shot.name}-1280")
        want_chips = [
            chip
            for item in items
            for chip in return_chips(item.get("relative_returns") or {})
        ]
        problems += bar_problems(
            f"{shot.name}-1280",
            bars,
            [bar for item in items for bar in board_bars(item)],
        )
        problems += chip_problems(f"{shot.name}-1280", tokens, chips, want_chips)
        counted.append(f"{kind} {len(items)} 列")
    theme_id, _ = run.T()
    payload = run.get(f"themes/{theme_id}", "theme-detail.json")
    kind = payload.get("board") or "industry"
    item = next(
        (
            row
            for row in board(run, kind).get("items") or []
            if row.get("theme_id") == theme_id
        ),
        None,
    )
    metrics = (payload.get("theme") or {}).get("metrics") or {}
    returns = (item or {}).get("relative_returns") or {
        key: metrics.get(f"relative_return_{key}") for key, _label in RETURN_LABELS
    }
    detail = Shot("theme-detail", f"/themes/{theme_id}")
    tokens, bars, chips = graphics_of(run.shoot(detail)[1280], f"{detail.name}-1280")
    problems += bar_problems(f"{detail.name}-1280", bars, board_bars(item))
    problems += chip_problems(
        f"{detail.name}-1280", tokens, chips, return_chips(returns)
    )
    expect(not problems, "；".join(problems))
    return f"{'、'.join(counted)}與詳情 `{theme_id}`：五分項橫條與 1／5／20 日漲跌文字（無底色）= API"


# ---- stocks ----


def stock_payload(run: Run, stock: Stock) -> dict:
    suffix = "" if stock.prefix == "stock" else stock.prefix[len("stock") :]
    return run.get(f"stocks/{stock.exchange}/{stock.symbol}", f"stock{suffix}.json")


def stock_bars(run: Run, stock: Stock) -> dict:
    suffix = "" if stock.prefix == "stock" else stock.prefix[len("stock") :]
    return run.get(
        f"stocks/{stock.exchange}/{stock.symbol}/bars?interval=day&limit=250",
        f"stock-bars{suffix}.json",
    )


def stock_news(run: Run, stock: Stock) -> dict:
    suffix = "" if stock.prefix == "stock" else stock.prefix[len("stock") :]
    return run.get(f"news?symbol={stock.symbol}&limit=50", f"stock-news{suffix}.json")


def raw_I(run: Run, stock: Stock) -> str | None:
    return (run.facts(stock).get("instrument") or {}).get("latest_trading_date")


def stock_I(run: Run, stock: Stock) -> str:
    missing = f"facts-{stock.prefix}.json 沒有 latest_trading_date（I）"
    return run.needs("I", raw_I(run, stock), missing, stock.label)


def stock_text(run: Run, stock: Stock, tab: str = "main", width: int = 1280) -> Text:
    return run.text(stock_shots(stock)[tab], width)


STOCKS = Shot("stocks", "/stocks")
# backend/app/api.py STOCK_TYPE_ORDER, mirrored: verify does not import the app.
STOCK_TYPE_RANK = {"stock": 0, "etf": 1, "ipo": 2}


# The directory /stocks needs no E/S (#251); without one only the stock pages go unchecked.
@check("stocks", "S1", per_stock=True, needs_stock=False)
def s1(run: Run, stock: Stock | None) -> str:
    if stock is None:
        detail = usable(run, [STOCKS])
        return f"{detail}（只驗 /stocks；未選到個股：{run.picked}）"
    shots = list(stock_shots(stock).values())
    if stock.prefix == "stock":
        shots.insert(0, STOCKS)
    return usable(run, shots)


@check("stocks", "S2")
def s2(run: Run, stock: Stock | None) -> str:
    payload = run.get("stocks?page=1&page_size=30", "stocks.json")
    text = run.text(STOCKS)
    header = "代號\t名稱\t交易所\t類型\t最近收盤（元）\t目前研究動作"
    expect(text.has(header), "缺目錄表頭整行")
    items = payload.get("items") or []
    total = (payload.get("meta") or {}).get("total") or 0
    if items:
        symbol = items[0]["instrument"]["symbol"]
        expect(
            text.find_where(lambda line: line.startswith(symbol)) >= 0,
            f"缺 `{symbol}` 開頭的列",
        )
        # The default order (#602): stocks, then ETFs, then new listings, each by symbol.
        keys = [
            (
                STOCK_TYPE_RANK.get(
                    item["instrument"]["instrument_type"], len(STOCK_TYPE_RANK)
                ),
                item["instrument"]["symbol"],
            )
            for item in items
        ]
        expect(keys == sorted(keys), f"預設順序不是類型→代號：{keys[:5]}…")
    else:
        expect(text.has("沒有符合條件的標的。"), "items 空，缺空資料文案")
    pager = f"第 1／{max(1, math.ceil(total / 30))} 頁 · 共 {total:,} 筆"
    expect(text.has(pager), f"缺整行 `{pager}`")
    return f"表頭、第一列、類型→代號順序、`{pager}`"


@check("stocks", "S3", per_stock=True)
def s3(run: Run, stock: Stock) -> str:
    text, i = stock_text(run, stock), stock_I(run, stock)
    top = text.find(stock.symbol)
    expect(top >= 0, f"缺整行 `{stock.symbol}`")
    data = [n for n, line in enumerate(text.lines) if line.startswith("資料 ")]
    d = run.D()
    expect(
        bool(data) and text.lines[data[0]] == f"資料 {slash(d)}",
        f"第一個資料行 {text.lines[data[0]] if data else None!r}，預期導覽列 `資料 {slash(d)}`",
    )
    # The header: its quote, then (#661) its own date only when it is not the page date, then 來源.
    s = text.find_where(lambda line: line.startswith("來源 "), top)
    expect(s > top, f"`{stock.symbol}` 之後缺 `來源 ` 開頭的行")
    source = text.lines[s]
    expect(source != "來源 尚無已核對的價格來源", f"頁首來源是 {source!r}")
    header_dates = [n for n in data if top < n < s]
    if i == d:
        expect(
            not header_dates,
            f"頁首與頁面同日 {slash(i)}，不應再有日期 badge：{[text.lines[n] for n in header_dates]}",
        )
        shown = f"與頁面同日 {slash(i)}，不另標"
    else:
        expect(
            [text.lines[n] for n in header_dates] == [f"資料 {slash(i)}"],
            f"頁首日期 {[text.lines[n] for n in header_dates]}，預期 `資料 {slash(i)}`（與頁面 {slash(d)} 不同）",
        )
        shown = f"`資料 {slash(i)}`"
    bars_as_of = stock_bars(run, stock).get("data_as_of")
    expect(i == bars_as_of, f"I {i} ≠ stock-bars data_as_of {bars_as_of}")
    return f"頁首 {shown}、`{source}`；bars data_as_of {bars_as_of}"


@check("stocks", "S4", per_stock=True)
def s4(run: Run, stock: Stock) -> str:
    text, i = stock_text(run, stock), stock_I(run, stock)
    # #656: the K-line card (price and volume) and the 走勢 tab's indicator card each carry the data
    # date; #661: only when it is not the page date.
    badges = []
    for title in (CHART_TITLE, INDICATOR_TITLE):
        k = text.find(title)
        expect(k >= 0, f"缺整行 `{title}`")
        badges.append(card_badge(run, text, k, i, title))
    for prefix in ("來源 ", "日線批次計算於"):
        expect(
            text.find_where(lambda line: line.startswith(prefix)) >= 0,
            f"缺 `{prefix}` 開頭的行",
        )
    # S-a: the K-line card leaves out a 來源 the header already states (one line, not two).
    header = [line for line in text.lines if line.startswith("來源 ")]
    expect(
        len(header) == len(set(header)),
        f"同一個 `來源 ` 行出現 {len(header)} 次：{header}",
    )
    return "；".join(badges) + "；來源與批次時間"


# frontend/src/presentation.ts isVerifiedLevelSemantics and levelSemanticsLabel (Issue 729).
UNVERIFIED_SEMANTICS_LINE = "價位語意：未驗證規則參考價"


def level_semantics_line(text: Text, summary: dict) -> str:
    """The 研究動作 card writes 價位語意 only when the summary's level semantics are not verified."""

    semantics = summary.get("level_semantics") or {}
    verified = (
        semantics.get("version") == "signal-level-semantics/v1"
        and semantics.get("kind") == "rule_reference"
    )
    lines = [line for line in text.lines if line.startswith("價位語意：")]
    if verified:
        expect(not lines, f"價位語意已驗證，不應有 `價位語意：` 行：{lines}")
        return "價位語意已驗證，不寫 `價位語意：`"
    expect(
        lines == [UNVERIFIED_SEMANTICS_LINE],
        f"價位語意未驗證，`價位語意：` 行是 {lines}，預期恰一行 `{UNVERIFIED_SEMANTICS_LINE}`",
    )
    return f"`{UNVERIFIED_SEMANTICS_LINE}`"


@check("stocks", "S5", per_stock=True)
def s5(run: Run, stock: Stock) -> str:
    text, i = stock_text(run, stock, "research"), stock_I(run, stock)
    payload = stock_payload(run, stock)
    expect(text.has("研究動作"), "缺整行 `研究動作`")
    if payload.get("decision_summary") is None:
        expect(text.has("尚無行動摘要。"), "decision_summary null，缺 `尚無行動摘要。`")
        note = "decision_summary null，顯示 `尚無行動摘要。`"
    elif i == page_day(run):
        # #661 (D-b): the risk-and-time fold and the action line drop a date equal to the page date.
        for prefix in (f"資料日期：{slash(i)}", f"資料日：{slash(i)}"):
            expect(
                text.find_where(lambda line: line.startswith(prefix)) < 0,
                f"與頁面同日 {slash(i)}，不應再有 `{prefix}` 開頭的行",
            )
        # Issue 729: no 決策時間 or 價位語意 (verified semantics); the time line starts at 規則最早執行日.
        expect(
            text.find_where(lambda line: line.startswith("規則最早執行日：")) >= 0,
            "缺 `規則最早執行日：` 開頭的行",
        )
        note = f"與頁面同日 {slash(i)}：`規則最早執行日：…` 不另寫日期"
    else:
        for prefix in (f"資料日期：{slash(i)}", f"資料日：{slash(i)}"):
            expect(
                text.find_where(lambda line: line.startswith(prefix)) >= 0,
                f"缺 `{prefix}` 開頭的行",
            )
        note = f"`資料日期：{slash(i)}`、`資料日：{slash(i)}`"
    # Issue 729 review: the 價位語意 line is written only for unverified semantics.
    if payload.get("decision_summary") is not None:
        note += "；" + level_semantics_line(text, payload["decision_summary"])
    # The candidate row of the strategy board (#274): only the board's as-of candidate.
    if (payload.get("strategy_board") or {}).get("candidate") is not None:
        expect(text.has("每日候選"), "策略總表有候選，缺整行 `每日候選`")
        # #661 AC-2: one 「AI 推論」 for the one AI note block; the 來源 line is a fact, without 推論.
        marks = text.count(lambda line: line == "AI 推論")
        expect(
            marks == 1,
            f"策略總表有候選，`AI 推論` {marks} 行，預期 1（AI 進出點說明區塊）",
        )
        rows = source_lines(text)
        expect(rows, "策略總表有候選，缺 `來源：` 行")
        bad = [text.at(row) for row in rows if "推論" in text.lines[row]]
        expect(not bad, f"`來源：` 行帶推論字樣：{'、'.join(bad)}")
        note += f"；候選 #{payload['candidate'].get('rank')}：`每日候選`、`AI 推論` 1 行、來源行無推論"
    return note


# frontend/src/stock/strategyBoard.ts STATUS_LABELS and OBSERVATION_LABEL (#274).
BOARD_STATUS = {
    "conditional": "成立",
    "observation": "觀察",
    "data_incomplete": "資料不足",
    "not_applicable": "不適用",
}
OBSERVATION_LABEL = "條件未成立・觀察價位"


@check("stocks", "S10", per_stock=True)
def s10(run: Run, stock: Stock) -> str:
    text = stock_text(run, stock, "research")
    board = stock_payload(run, stock).get("strategy_board")
    expect(isinstance(board, dict), "stock.json 沒有 strategy_board")
    k = text.find("策略總表")
    expect(k >= 0, "缺整行 `策略總表`")
    as_of = board.get("as_of")
    if as_of:
        card_badge(run, text, k, as_of, "策略總表")
    else:
        expect(
            text.has("此股尚無策略判定資料。"),
            "as_of null，缺 `此股尚無策略判定資料。`",
        )
    rows = board.get("strategies") or []
    expect(bool(rows), "strategy_board.strategies 是空的")
    # The 1280 text is the desktop table (the phone cards are display:none): each
    # strategy's row starts with its label cell, the status badge opens the next line.
    starts = []
    for row in rows:
        i = text.find(f"{row['label']}\t")
        expect(i >= 0, f"缺 `{row['label']}<TAB>` 開頭的表格列")
        status = BOARD_STATUS.get(row["status"], "?")
        line = text.after(i) or ""
        # A passed row puts its earliest execution date under the badge.
        expect(
            line == status or line.startswith(f"{status}\t"),
            f"{row['label']} 的狀態行是 {line!r}，預期是 `{status}` 或以 `{status}<TAB>` 開頭（{text.at(i)}）",
        )
        starts.append(i)
    observed = [
        row for row in rows if (row.get("levels") or {}).get("kind") == "observation"
    ]
    # #519: the summary card above the tabs repeats the closest strategy's observation
    # levels, so only the labels from `策略總表` on are the board's.
    labels = text.lines[k:].count(OBSERVATION_LABEL)
    expect(
        labels == len(observed),
        f"`{OBSERVATION_LABEL}` {labels} 行，API 有 {len(observed)} 列觀察價位",
    )
    # Actionable levels never sit under the observation label.
    for row, start in zip(rows, starts):
        if row["status"] != "conditional":
            continue
        end = min((s for s in starts if s > start), default=len(text.lines))
        segment = text.lines[start:end]
        expect(
            OBSERVATION_LABEL not in segment,
            f"{row['label']} 成立，但它的列有 `{OBSERVATION_LABEL}`",
        )
    candidate = board.get("candidate")
    if candidate:
        line = f"第 {candidate['rank']} 名 · 總分 {round(candidate['total_score'] * 100)} · "
        expect(
            text.find_where(lambda value: value.startswith(line)) >= 0,
            f"候選列缺 `{line}…`",
        )
    else:
        expect(not text.has("每日候選"), "策略總表沒有候選，卻有 `每日候選`")
    statuses = "、".join(
        f"{row['label']} {BOARD_STATUS.get(row['status'])}" for row in rows
    )
    return f"`策略總表` 資料 {as_of}；{statuses}；觀察價位 {len(observed)} 列；" + (
        f"候選第 {candidate['rank']} 名" if candidate else "非候選"
    )


# The summary card under the stock header (#519, UI_COPY_SPEC §8.2 摘要卡): StockSummaryCard
# and stockVerdict in frontend/src/stock/.
SUMMARY_COLUMNS = ("目前判斷", "最接近成立", "規則價位")
SUMMARY_LINK = "完整條件 →"
INCOMPLETE_ACTIONS = ("data_insufficient", "data_incomplete", "insufficient_data")
CANDIDATE_STRATEGY = {
    f"{kind}_v{n}": label
    for kind, label in (("breakout", "突破條件"), ("pullback", "回踩條件"))
    for n in (1, 2, 3)
}  # candidateStrategyLabel


def summary_verdict(payload: dict) -> tuple[str, str | None]:
    """The verdict badge and, where the API alone gives it, the reason sentence."""

    board = payload.get("strategy_board") or {}
    action = payload.get("decision_summary") or {}
    rows = board.get("strategies") or []
    state = action.get("action_state")
    candidate = board.get("candidate")
    if not board and not action:
        return "無資料", "尚無行動摘要。"
    if state == "reduce_exit":
        return "持倉風險", None
    if candidate:
        strategy = CANDIDATE_STRATEGY.get(candidate.get("strategy"), "策略條件")
        score = round(candidate["total_score"] * 100)
        # 條件成立, not 可買: 今日名單 is not a recommendation (#581).
        return (
            "條件成立",
            f"每日候選第 {candidate['rank']} 名 · 總分 {score} · {strategy}",
        )
    if state == "hold_observe":
        return "持倉觀察", None
    if state == "manual_review":
        return "需人工判讀", None
    if rows and all(row.get("status") == "not_applicable" for row in rows):
        return "不適用", None
    if state in INCOMPLETE_ACTIONS:
        gaps = [g["label"] for g in action.get("gap_reasons") or [] if g.get("label")]
        return "資料不足", "；".join(gaps) if gaps else None
    if any(row.get("status") == "conditional" for row in rows):
        return "條件成立", None
    reason = (action.get("primary_reason") or {}).get("label")
    return "觀察", reason


@check("stocks", "S11", per_stock=True)
def s11(run: Run, stock: Stock) -> str:
    text = stock_text(run, stock)
    payload = stock_payload(run, stock)
    verdict, reason = summary_verdict(payload)
    k = text.find(SUMMARY_COLUMNS[0])
    expect(k >= 0, f"缺整行 `{SUMMARY_COLUMNS[0]}`（摘要卡）")
    tabs = text.find("走勢", k)
    expect(tabs > k, "摘要卡之後缺分頁籤 `走勢`")
    card = text.lines[k:tabs]
    expect(
        verdict in card[1:4],
        f"`目前判斷` 後三行 {card[1:4]}，預期判斷 `{verdict}`（{text.at(k)}）",
    )
    v = card.index(verdict)
    if reason is not None:
        shown = card[v + 1] if v + 1 < len(card) else None
        expect(shown == reason, f"判斷 `{verdict}` 下一行是 {shown!r}，預期 `{reason}`")
    rows = (payload.get("strategy_board") or {}).get("strategies") or []
    columns = SUMMARY_COLUMNS if rows else SUMMARY_COLUMNS[:2]
    for label in columns[1:]:
        expect(label in card[v:], f"摘要卡缺整行 `{label}`")
    expect(SUMMARY_LINK in card, f"摘要卡缺整行 `{SUMMARY_LINK}`")
    return (
        f"摘要卡 `{verdict}`"
        + (f"：`{reason}`" if reason else "")
        + f"；{'、'.join(columns)}、`{SUMMARY_LINK}`"
    )


@check("stocks", "S6", per_stock=True)
def s6(run: Run, stock: Stock) -> str:
    text = stock_text(run, stock, "news")
    title = f"{stock.symbol} 相關新聞"
    expect(text.has(title), f"缺整行 `{title}`")
    matched = sum(
        any(
            ref.get("exchange") == stock.exchange and ref.get("symbol") == stock.symbol
            for ref in item.get("instruments") or []
        )
        for item in stock_news(run, stock).get("items") or []
    )
    if matched == 0:
        message = "尚無與此股已核實關聯的新聞或公告。"
        expect(text.has(message), f"0 則相符新聞，缺 `{message}`")
        return f"0 則相符新聞，顯示 `{message}`"
    lines = text.count(lambda line: bool(TIME_LINE.match(line)))
    expect(lines >= 1, f"{matched} 則相符新聞，但沒有時間行")
    return f"{matched} 則相符新聞，時間行 {lines}"


@check("stocks", "S7", per_stock=True)
def s7(run: Run, stock: Stock) -> str:
    text, i = stock_text(run, stock, "data"), stock_I(run, stock)
    k = text.find("K 線資料日期")
    expect(k >= 0, "缺整行 `K 線資料日期`")
    expect(
        text.after(k) == slash(i),
        f"`K 線資料日期` 下一行是 {text.after(k)!r}，預期 `{slash(i)}`",
    )
    s = text.find("行情來源")
    expect(s >= 0, "缺整行 `行情來源`")
    source = text.after(s)
    expect(bool(source) and source != "待核實", f"`行情來源` 下一行是 {source!r}")
    suffix = f"資料日 {slash(i)}"
    expect(
        text.find_where(lambda line: line.endswith(suffix)) >= 0,
        f"缺 `{suffix}` 結尾的行",
    )
    return f"K 線資料日期 {slash(i)}、行情來源 `{source}`、`…{suffix}`"


@check("stocks", "S8", per_stock=True)
def s8(run: Run, stock: Stock) -> str:
    instrument = run.facts(stock).get("instrument") or {}
    i = raw_I(run, stock)
    if not i:
        raise Undetermined(f"facts-{stock.prefix}.json 沒有 latest_trading_date（I）")
    bars_as_of = stock_bars(run, stock).get("data_as_of")
    expect(i == bars_as_of, f"facts I {i} ≠ stock-bars data_as_of {bars_as_of}")
    expect(bool(instrument.get("source")), "facts instrument.source 為空")
    return f"facts I {i} = API；source `{instrument['source']}`"


@check("stocks", "S9", per_stock=True)
def s9(run: Run, stock: Stock) -> str:
    text = stock_text(run, stock, "chips")
    for title in ("法人與融資", "券商／分點"):
        expect(text.has(title), f"缺整行 `{title}`")
    chips = stock_payload(run, stock).get("chips") or []
    if not chips:
        expect(
            text.has("尚無可核實的籌碼資料。"), "chips 空，缺 `尚無可核實的籌碼資料。`"
        )
        return "chips 空，顯示 `尚無可核實的籌碼資料。`"
    latest = f"{slash(chips[-1]['date'])}\t"
    expect(
        text.find_where(lambda line: line.startswith(latest)) >= 0,
        f"缺 `{latest.strip()}\\t` 開頭的行",
    )
    shown = min(30, len(chips))
    counts = []
    # One line per value group (#395); the first of each is the latest row.
    for label, key in (("法人", "institutional"), ("融資", "margin")):
        rows = text.count(lambda line, label=label: line.startswith(f"{label}："))
        expect(rows == shown, f"`{label}：` 開頭 {rows} 行，預期 {shown}")
        group = chips[-1].get(key)
        first = text.lines[
            text.find_where(lambda line, label=label: line.startswith(f"{label}："))
        ]
        if group is None:
            expect(
                first == f"{label}：無資料",
                f"最新一列 `{first}`，預期 `{label}：無資料`",
            )
        else:
            # Issue 729: the line names the source, not its code (twse_t86) in brackets.
            part = f" · 資料截至：{slash(group['data_as_of'])} · 收集："
            expect(part in first, f"最新一列 `{first}` 缺 `{part}`")
            code = f"（{group['source']}）"
            expect(code not in first, f"最新一列 `{first}` 仍有來源代碼 `{code}`")
        counts.append(f"{label} {rows}")
    return (
        f"最新一列 {latest.strip()}；來源行 {'、'.join(counts)} = min(30, {len(chips)})"
    )


# The 財務 tab (#528; UI_COPY_SPEC §8.2 財務分頁), frontend/src/stock/stockFundamentals.ts.
FUNDAMENTALS_TITLE, NOT_PROVIDED = "季報營收與 EPS", "來源未提供"
FUNDAMENTALS_EMPTY = {
    "etf": "ETF 沒有公司財報，不適用。",
    "ipo": "新上市公司尚未有已收集的季報：官方季報快照與彙總報表都還沒有這檔。",
}
FUNDAMENTALS_EMPTY_STOCK = "尚未收集到這檔的季報：官方季報快照與彙總報表都沒有這檔。"
QUARTER = re.compile(r"^(\d{4})-\d{2}-\d{2}$")


def fundamental_row_prefix(row: dict) -> str:
    """The page's first cells of one row: 期別, 累計營收（億元）, 累計 EPS, ROE, 可得日."""

    year = QUARTER.match(row["period_end"] or "")
    period = row["fiscal_period"] or ""
    if year and re.fullmatch(r"Q[1-4]", period):
        label = f"{year.group(1)} 年第 {period[1]} 季"
    elif year and re.fullmatch(r"M(0[1-9]|1[0-2])", period):
        label = f"{year.group(1)} 年 {int(period[1:])} 月"
    else:
        label = slash(row["period_end"])

    def cell(value: Any, scale: float = 1) -> str:
        if isinstance(value, (int, float)) and math.isfinite(value):
            return fixed(value / scale, 2)
        return NOT_PROVIDED

    announced = slash(row["announcement_date"]) if row["announcement_date"] else None
    return "\t".join(
        [
            label,
            cell(row["revenue"], 100_000),
            cell(row["eps"]),
            cell(row["roe"]),
            announced or NOT_PROVIDED,
        ]
    )


@check("stocks", "S12", per_stock=True)
def s12(run: Run, stock: Stock) -> str:
    text = stock_text(run, stock, "financials")
    payload = stock_payload(run, stock)
    rows = payload.get("fundamentals") or []
    title = text.find(FUNDAMENTALS_TITLE)
    expect(title >= 0, f"缺整行 `{FUNDAMENTALS_TITLE}`")
    if not rows:
        kind = ((payload.get("instrument") or {}).get("instrument_type") or "").lower()
        reason = FUNDAMENTALS_EMPTY.get(kind, FUNDAMENTALS_EMPTY_STOCK)
        expect(text.has(reason), f"fundamentals 空，缺 `{reason}`")
        expect(
            text.find_where(lambda line: "年第" in line and "\t" in line) < 0,
            "fundamentals 空卻有期別列",
        )
        return f"fundamentals 空，顯示 `{reason}`"
    latest = max(row["data_as_of"] or row["period_end"] for row in rows)
    badge = f"資料 {slash(latest)}"
    expect(text.find(badge, title) >= 0, f"`{FUNDAMENTALS_TITLE}` 之後缺 `{badge}`")
    found = []
    for row in rows:
        prefix = fundamental_row_prefix(row) + "\t"
        at = text.find_where(lambda line, p=prefix: line.startswith(p), title)
        expect(at >= 0, f"缺 `{prefix.strip()}` 開頭的列")
        found.append(at)
    expect(found == sorted(found), f"列的順序不是 API 的順序：{found}")
    expect(
        text.find_where(lambda line: line.startswith("來源："), title) >= 0,
        "表格下缺 `來源：` 行",
    )
    return f"{len(rows)} 列與 API 相同（第一列 `{fundamental_row_prefix(rows[0])}`）；{badge}"


# The 月營收 card under the quarterly table (#530; UI_COPY_SPEC §8.2 財務分頁),
# frontend/src/stock/stockFundamentals.ts.
MONTHLY_TITLE = "月營收"
MONTHLY_EMPTY = {
    "etf": "ETF 不申報月營收，不適用。",
    "ipo": "新上市公司尚未有已收集的月營收：官方月營收快照與營業收入統計表都還沒有這檔。",
}
MONTHLY_EMPTY_STOCK = (
    "尚未收集到這檔的月營收：官方月營收快照與營業收入統計表都沒有這檔。"
)
REVENUE_MONTH = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])$")


def monthly_row_prefix(row: dict) -> str:
    """The page's first cells of one month: 月份, 營收（億元）, 年增率（%）, 可得日."""

    month = REVENUE_MONTH.match(row["revenue_month"] or "")
    label = (
        f"{month.group(1)} 年 {int(month.group(2))} 月"
        if month
        else row["revenue_month"]
    )

    def cell(value: Any, scale: float, digits: int, signed: bool = False) -> str:
        if isinstance(value, (int, float)) and math.isfinite(value):
            return fixed(value / scale, digits, signed)
        return NOT_PROVIDED

    announced = slash(row["announcement_date"]) if row["announcement_date"] else None
    return "\t".join(
        [
            label,
            cell(row["revenue"], 100_000, 2),
            cell(row["yoy"], 1, 1, signed=True),
            announced or NOT_PROVIDED,
        ]
    )


@check("stocks", "S13", per_stock=True)
def s13(run: Run, stock: Stock) -> str:
    text = stock_text(run, stock, "financials")
    payload = stock_payload(run, stock)
    rows = payload.get("monthly_revenues") or []
    title = text.find(MONTHLY_TITLE)
    expect(title >= 0, f"缺整行 `{MONTHLY_TITLE}`")
    if not rows:
        kind = ((payload.get("instrument") or {}).get("instrument_type") or "").lower()
        reason = MONTHLY_EMPTY.get(kind, MONTHLY_EMPTY_STOCK)
        expect(text.find(reason, title) >= 0, f"monthly_revenues 空，缺 `{reason}`")
        expect(
            text.find_where(
                lambda line: re.match(r"^\d{4} 年 \d{1,2} 月\t", line) is not None,
                title,
            )
            < 0,
            "monthly_revenues 空卻有月份列",
        )
        return f"monthly_revenues 空，顯示 `{reason}`"
    latest = max(row["data_as_of"] or row["revenue_month"] for row in rows)
    badge = f"資料 {slash(latest)}"
    expect(text.find(badge, title) >= 0, f"`{MONTHLY_TITLE}` 之後缺 `{badge}`")
    found = []
    for row in rows:
        prefix = monthly_row_prefix(row) + "\t"
        at = text.find_where(lambda line, p=prefix: line.startswith(p), title)
        expect(at >= 0, f"缺 `{prefix.strip()}` 開頭的列")
        found.append(at)
    expect(found == sorted(found), f"列的順序不是 API 的順序：{found}")
    expect(
        text.find_where(lambda line: line.startswith("來源："), title) >= 0,
        f"`{MONTHLY_TITLE}` 表格下缺 `來源：` 行",
    )
    return f"{len(rows)} 個月與 API 相同（第一列 `{monthly_row_prefix(rows[0])}`）；{badge}"


# #648 圖優先 (UI_COPY_SPEC §8.2, DESIGN_SYSTEM §4 個股頁頁首與摘要卡): header → K-line card → summary card → tabs
# on every tab, the chart drawn once, and in the research tab one complete set of levels: the strategy board's.
# #656: the K-line card draws price and volume only; the indicator panels and the chart data table are the 走勢 tab's
# 技術指標 card (DESIGN_SYSTEM §6, UI_COPY_SPEC §8.2).
CHART_TITLE = "K 線"  # App.tsx StockPage
INDICATOR_TITLE = "技術指標"  # StockIndicatorCard
INDICATOR_TABS = ("MACD", "RSI", "KD", "布林")
CHART_DATA_TABLE = "查看圖表資料表（最近 30 根）"


def stock_chart_order(text: Text) -> str:
    charts = text.count(lambda line: line == CHART_TITLE)
    expect(charts == 1, f"整行 `{CHART_TITLE}` 有 {charts} 行，預期 1（日 K 只畫一次）")
    chart, summary = text.find(CHART_TITLE), text.find(SUMMARY_COLUMNS[0])
    s = text.find_where(lambda line: line.startswith("來源 "))
    expect(
        0 <= s < chart, f"`{CHART_TITLE}`（{text.at(chart)}）要在頁首 `來源 ` 行之後"
    )
    expect(
        0 <= chart < summary,
        f"`{CHART_TITLE}` 要在摘要卡 `目前判斷`（{text.at(summary)}）之前",
    )
    card = text.lines[chart:summary]
    extra = [line for line in (*INDICATOR_TABS, CHART_DATA_TABLE) if line in card]
    expect(not extra, f"K 線卡內不該有指標面板或資料表：{extra}")
    tabs = text.find("走勢", summary)
    expect(tabs > summary, "摘要卡之後缺分頁籤 `走勢`")
    return f"頁首 → `{CHART_TITLE}`（{text.at(chart)}）→ `目前判斷` → 分頁籤"


def stock_indicator_tab(text: Text, chart_tab: bool) -> str:
    cards = text.count(lambda line: line == INDICATOR_TITLE)
    if not chart_tab:
        expect(cards == 0, f"整行 `{INDICATOR_TITLE}` 有 {cards} 行，預期只在走勢分頁")
        return "無技術指標卡"
    expect(cards == 1, f"整行 `{INDICATOR_TITLE}` 有 {cards} 行，預期 1")
    tabs = text.find("走勢", text.find(SUMMARY_COLUMNS[0]))
    card = text.find(INDICATOR_TITLE)
    expect(card > tabs, f"`{INDICATOR_TITLE}`（{text.at(card)}）要在分頁籤 `走勢` 之後")
    missing = [
        line
        for line in (*INDICATOR_TABS, CHART_DATA_TABLE)
        if text.find(line, card) < 0
    ]
    expect(not missing, f"走勢分頁的 `{INDICATOR_TITLE}` 卡缺：{missing}")
    return f"`{INDICATOR_TITLE}`（{text.at(card)}）有四個指標面板與資料表"


def price_text(value: float) -> str:
    return f"{value:,.2f}"  # formatPrice: two decimals with thousands separators


@check("stocks", "S14", per_stock=True)
def s14(run: Run, stock: Stock) -> str:
    main, research = stock_text(run, stock), stock_text(run, stock, "research")
    note = "走勢 " + stock_chart_order(main) + "、" + stock_indicator_tab(main, True)
    note += (
        "；進出場 "
        + stock_chart_order(research)
        + "、"
        + stock_indicator_tab(research, False)
    )
    board = stock_payload(run, stock).get("strategy_board") or {}
    sets = [
        row["levels"]
        for row in board.get("strategies") or []
        if row.get("status") == "conditional"
        and (row.get("levels") or {}).get("kind") == "actionable"
        and isinstance(row["levels"].get("invalid_price"), (int, float))
        and isinstance(row["levels"].get("target_1"), (int, float))
    ]
    if not sets:
        return note + "；無成立價位，不計次"
    start = research.find("策略總表")
    expect(start >= 0, "缺整行 `策略總表`")
    tab = research.lines[start:]
    counts = []
    for levels in sets:
        for key in ("invalid_price", "target_1"):
            needle = price_text(levels[key])
            seen = sum(line.count(needle) for line in tab)
            expect(
                seen == 1,
                f"進出場分頁 `{needle}`（{key}）出現 {seen} 次，預期只在策略總表 1 次",
            )
            counts.append(f"`{needle}` 1 次")
    return note + "；進出場分頁 " + "、".join(counts)


@check("stocks", "S15", per_stock=True)
def s15(run: Run, stock: Stock) -> str:
    """Issue 654: the score details' component titles are bars equal to stock.json's candidate; a component
    without sub-items has no title row (ScoreDetails groupTitle), and a non-candidate draws none."""

    shot = stock_shots(stock)["research"]
    tokens, bars, chips = graphics_of(run.shoot(shot)[1280], f"{shot.name}-1280")
    candidate = stock_payload(run, stock).get("candidate")
    components = (candidate or {}).get("components") or {}
    want = [
        want_bar(label, (components.get(key) or {}).get("score"))
        for key, label in CANDIDATE_COMPONENTS
        if (components.get(key) or {}).get("items")
    ]
    problems = bar_problems(f"{shot.name}-1280", bars, want)
    problems += chip_problems(f"{shot.name}-1280", tokens, chips, [])
    expect(not problems, "；".join(problems))
    if candidate is None:
        return "不是每日候選：研究條件分頁沒有分數橫條"
    return f"評分細節 {len(bars)} 個分項橫條 = stock.json candidate"


@check("stocks", "S16", per_stock=True)
def s16(run: Run, stock: Stock) -> str:
    """Issue 729: no tab of the stock page shows the removed copy. 資料來源 lists sources and versions, so its
    indicator formula version stays there. The 新聞與公告 tab is checked again since Issue 732 took 模型 … · 提示版本 …
    off its AI candidate row; it shows news titles and summaries, so it is matched against NEWS_UI_COPY only
    (review 6884044663). The candidate row's AI note is data, so its lines are dropped first (review 6884343680)."""

    try:
        candidate = stock_payload(run, stock).get("candidate") or {}
    except CheckError:
        candidate = {}
    notes = llm_note_lines([candidate.get("llm_note")])
    problems = []
    for tab, shot in stock_shots(stock).items():
        allowed = ("indicators/v1",) if tab == "data" else ()
        phrases = NEWS_UI_COPY if tab == "news" else REMOVED_COPY
        for width in shot.widths:
            text = without_lines(run.text(shot, width), notes)
            found = removed_copy(text, allowed, phrases)
            if found:
                problems.append(f"{shot.name}-{width}：" + "、".join(found))
    expect(not problems, "出現已拿掉的說明文字：" + "；".join(problems))
    return f"{stock.label}：六個分頁沒有已拿掉的說明文字（資料來源分頁留指標公式版本；新聞與公告分頁只比新聞頁自己的字）"


# ---- actions ----

# The page is 我的追蹤 at /watch since #493; the old /actions redirects there (A18).
ACTIONS = Shot("actions", "/watch")
# The old URL with a query and a plan anchor; both must survive the redirect (#493 review).
LEGACY_QUERY, LEGACY_ANCHOR = "from=legacy", "plan-0"
ACTIONS_LEGACY = Shot(
    "actions-legacy", f"/actions?{LEGACY_QUERY}#{LEGACY_ANCHOR}", (1280,)
)
WATCH_TITLE, WATCH_EYEBROW = (
    "我的追蹤",
    "追蹤與提醒",
)  # ActionsPage in frontend/src/App.tsx


def actions_payload(run: Run) -> dict:
    return run.get("actions?limit=20", "actions.json")


@check("actions", "A1")
def a1(run: Run) -> str:
    return usable(run, actions_shots(run))


@check("actions", "A2")
def a2(run: Run) -> str:
    text = run.text(ACTIONS)
    items = (
        run.get("portfolio?page=1&page_size=20", "portfolio.json").get("items") or []
    )
    expect(text.has("我的庫存"), "缺整行 `我的庫存`")
    if not items:
        expect(text.has("尚未建立庫存。"), "items 空，缺 `尚未建立庫存。`")
        return "沒有庫存，顯示 `尚未建立庫存。`"
    rows = text.count(lambda line: line.startswith("記錄來源 "))
    expect(rows == len(items), f"`記錄來源 ` {rows} 行，items {len(items)}")
    return f"{rows} 筆庫存各有 `記錄來源`"


# Each tier section opens with `第 N 級`, its label and `顯示 k／N 檔` (UI_COPY_SPEC §5, #278).
TIER_HEAD = re.compile(r"^第 ([0-5]) 級$")
# A table row of the action list ends with its link cell; a tier 3 row's link says
# 價位見策略總表 → (UI_COPY_SPEC §6, #277-B). #661 (decision 6835320079 D-c): no 資料日
# column; a row not of the page date has a 「資料 YYYY/MM/DD」 line in its stock cell.
NEAR_ROW_LINK = "價位見策略總表 →"
ACTION_ROW = re.compile(r"\t(?:價位見)?策略總表 →$")
ROW_DATE = re.compile(r"^資料 ([0-9]{4}/[0-9]{2}/[0-9]{2}|待核實)$")
# The table header's last cell (an sr-only 策略總表) opens a tier's rows.
ROWS_START = "策略總表"


def action_row_dates(text: Text) -> list[str | None]:
    """Each action-list row's own 「資料 …」 line (None for a row of the page date), in page order."""

    dates: list[str | None] = []
    start = 0
    for n, line in enumerate(text.lines):
        if line == ROWS_START:
            start = n + 1
        elif ACTION_ROW.search(line):
            found = [
                m.group(1) for row in text.lines[start:n] if (m := ROW_DATE.match(row))
            ]
            dates.append(found[0] if found else None)
            start = n + 1
    return dates


def action_day(item: dict) -> str | None:
    """actionDataDay in actions/actionTiers.ts, as YYYY-MM-DD."""

    day = item.get("data_cutoff") or item.get("price_as_of")
    return day[:10] if day else None


ACTIONS_EMPTY = "目前沒有符合篩選的標的。"


def tier_block(text: Text, tier: dict) -> tuple[int, int]:
    """(label line, end) of a tier section; (-1, -1) when the page has none."""

    for i, line in enumerate(text.lines[:-1]):
        if line == f"第 {tier['tier']} 級" and text.lines[i + 1] == tier["label"]:
            end = text.find_where(lambda line: bool(TIER_HEAD.match(line)), i + 1)
            return i + 1, end if end > 0 else len(text.lines)
    return -1, -1


def listed_tiers(payload: dict) -> list[dict]:
    return [
        tier
        for tier in (payload.get("summary") or {}).get("tiers") or []
        if tier.get("shown")
    ]


# A tier with rows but none on the first page loads its first rows on its own
# (ACTION_TIER_PREVIEW in frontend/src/actions/actionTiers.ts, UI_COPY_SPEC §5).
ACTION_TIER_PREVIEW = 5
MAX_ACTION_PAGE = 100  # backend/app/api.py MAX_PAGE_SIZE


def loaded_actions(run: Run) -> list[dict]:
    """The rows the actions page shows on load, in page order of their tiers."""

    payload = actions_payload(run)
    items = list(payload.get("items") or [])
    for tier in listed_tiers(payload):
        if not any(item.get("tier") == tier["tier"] for item in items):
            preview = run.get(
                f"actions?tier={tier['tier']}&limit={ACTION_TIER_PREVIEW}",
                f"actions-tier{tier['tier']}.json",
            )
            items += preview.get("items") or []
    return items


def instrument_key(item: dict) -> tuple:
    instrument = item.get("instrument") or {}
    return (instrument.get("exchange"), instrument.get("symbol"))


@check("actions", "A3")
def a3(run: Run) -> str:
    payload, text = actions_payload(run), run.text(ACTIONS)
    items = loaded_actions(run)
    tiers = listed_tiers(payload)
    if not tiers:
        expect(text.has(ACTIONS_EMPTY), f"summary 沒有列出的級別，缺 `{ACTIONS_EMPTY}`")
        return f"沒有列出的級別，顯示 `{ACTIONS_EMPTY}`"
    shown = []
    for tier in tiers:
        start, end = tier_block(text, tier)
        expect(start >= 0, f"缺 `第 {tier['tier']} 級`／`{tier['label']}` 區塊")
        k = sum(item.get("tier") == tier["tier"] for item in items)
        line = f"顯示 {k:,}／{tier['shown']:,} 檔"
        expect(
            text.after(start) == line,
            f"`{tier['label']}` 下一行是 {text.after(start)!r}，預期 `{line}`（{text.at(start)}）",
        )
        rest = tier["shown"] - k
        if rest > 0:
            more = f"顯示更多（還有 {rest:,} 檔）"
            expect(more in text.lines[start:end], f"`{tier['label']}` 缺 `{more}`")
        shown.append(f"{tier['label']} `{line}`")
    hidden = [
        tier["label"]
        for tier in (payload.get("summary") or {}).get("tiers") or []
        if not tier.get("shown") and tier_block(text, tier)[0] >= 0
    ]
    expect(not hidden, f"shown 為 0 的級別仍有區塊：{'、'.join(hidden)}")
    return "；".join(shown)


@check("actions", "A4")
def a4(run: Run) -> str:
    payload, text = actions_payload(run), run.text(ACTIONS)
    dates = action_row_dates(text)
    k = len(dates)
    items = loaded_actions(run)
    # #251: zero rows against a non-empty API is a page that lost its rows, not a pass.
    expect(k > 0 or not items, f"actions.json items {len(items)}，頁面沒有任何行動列")
    expect(
        k == len(items),
        f"以 `策略總表 →` 結尾的列 {k}，actions.json 與各級首批 items {len(items)}",
    )
    as_of = ((payload.get("meta") or {}).get("data_as_of") or "")[:10]
    expect(bool(as_of), "actions.json 沒有 meta.data_as_of")
    shown = [day for day in dates if day and day != "待核實"]
    late = sorted({day for day in shown if day > slash(as_of)})
    expect(not late, f"列的資料日 {late} 晚於 data_as_of {slash(as_of)}")
    # #661 (D-c): a row of the page date says no date; another day (or none) is stated on the row.
    page = page_day(run)
    same = [day for day in shown if page and day == slash(page)]
    expect(
        not same,
        f"{len(same)} 列與頁面同日 {slash(page or '')} 仍寫 `資料 …`（導覽列已標）",
    )
    want = sorted(
        slash(day) if day else "待核實"
        for item in items
        if (day := action_day(item)) != page
    )
    got = sorted(day for day in dates if day)
    expect(got == want, f"列上的 `資料 …` {got}，預期與頁面不同日的列 {want}")
    latest = run.facts()["market_latest_trading_date"]
    expect(
        as_of == latest,
        f"data_as_of {as_of} ≠ facts market_latest_trading_date {latest}",
    )
    return f"{k} 列；與頁面不同日的 {len(got)} 列寫 `資料 …`、同日不寫；≤ {slash(as_of)}；data_as_of = facts"


@check("actions", "A5")
def a5(run: Run) -> str:
    text = run.text(ACTIONS)
    hits = [
        text.at(i)
        for i, line in enumerate(text.lines)
        if "AI 推論" in line or "（推論）" in line
    ]
    expect(not hits, f"出現 LLM 推論標記：{'、'.join(hits)}")
    # #251: a check for what must be absent proves nothing on a page without rows.
    k = text.count(lambda line: bool(ACTION_ROW.search(line)))
    if k == 0:
        raise Undetermined("頁面沒有行動列，沒有可查的內容")
    return f"{k} 列，沒有 `AI 推論` 與 `（推論）`"


def action_detail(run: Run) -> tuple[Stock, dict, Text]:
    stock = run.stock()
    payload = run.get(f"actions/{stock.exchange}/{stock.symbol}", "action-detail.json")
    return stock, payload, run.text(action_detail_shot(stock))


@check("actions", "A6")
def a6(run: Run) -> str:
    stock, payload, text = action_detail(run)
    # The shot clicks nothing: 研究動作 shows only on the research tab, so it proves
    # /actions/E/S landed on /stocks/E/S?tab=research (#278).
    for line in (stock.symbol, "研究動作"):
        expect(text.has(line), f"缺整行 `{line}`")
    summary = payload.get("decision_summary")
    if summary is None:
        expect(text.has("尚無行動摘要。"), "decision_summary null，缺 `尚無行動摘要。`")
        return f"{stock.label}：顯示 `尚無行動摘要。`"
    i = text.find_where(lambda line: line.startswith("資料日："))
    cutoff = (summary.get("data_cutoff") or "")[:10]
    if cutoff and cutoff == page_day(run):
        # #661 (D-b): the navbar states that day. Issue 729: no 決策時間 and no 價位語意 for verified
        # semantics; the time line still starts at 規則最早執行日, so the panel itself is checked.
        expect(
            i < 0,
            f"data_cutoff 與頁面同日 {slash(cutoff)}，不應再有 `資料日：`（{text.at(i)}）",
        )
        expect(
            text.find_where(lambda line: line.startswith("規則最早執行日：")) >= 0,
            "缺 `規則最早執行日：` 開頭的行",
        )
        return (
            f"{stock.label}：data_cutoff 與頁面同日 {slash(cutoff)}，不另寫 `資料日：`；"
            "有 `規則最早執行日：…`"
        )
    expect(i >= 0, "缺 `資料日：` 開頭的行")
    want = slash(summary.get("data_cutoff") or "")
    got = text.lines[i][len("資料日：") :][:10]
    expect(got == want, f"`資料日：` 為 {got}，預期 data_cutoff {want}（{text.at(i)}）")
    return f"{stock.label}：`資料日：{got}` = data_cutoff"


@check("actions", "A7")
def a7(run: Run) -> str:
    stock, _payload, text = action_detail(run)
    instrument = stock_payload(run, stock).get("instrument") or {}
    symbol, name = instrument.get("symbol"), instrument.get("name")
    i = text.find(symbol or "")
    expect(i >= 0, f"缺整行 `{symbol}`")
    expect(
        text.after(i) == name,
        f"頁首 `{symbol}` 下一行是 {text.after(i)!r}，預期個股名稱 `{name}`（{text.at(i)}）",
    )
    return f"頁首 `{symbol}`／`{name}` = stock.json"


def tier_of(payload: dict, number: int) -> dict:
    tiers = (payload.get("summary") or {}).get("tiers") or []
    return next((tier for tier in tiers if tier.get("tier") == number), {})


@check("actions", "A8")
def a8(run: Run) -> str:
    payload, text = actions_payload(run), run.text(ACTIONS)
    listed = candidates(run)
    tier = tier_of(payload, 1)
    expect(bool(tier), "actions.json summary.tiers 沒有第 1 級")
    rows = [item for item in loaded_actions(run) if item.get("tier") == 1]
    start, end = tier_block(text, tier)
    ranks = [
        int(match.group(1))
        for line in text.lines[max(start, 0) : end if start >= 0 else 0]
        if (match := RANK_ROW.match(line))
    ]
    loaded = [(item.get("candidate") or {}).get("rank") for item in rows]
    expect(
        ranks == loaded, f"今日候選區的 `#n` 列 {ranks}，actions.json 第 1 級 {loaded}"
    )
    as_of = ((payload.get("meta") or {}).get("data_as_of") or "")[:10]
    # A held candidate is listed in tier 0 (持倉風險), not in 今日候選.
    held = {
        instrument_key(item)
        for item in run.get(
            f"actions?tier=0&limit={MAX_ACTION_PAGE}", "actions-holdings.json"
        ).get("items")
        or []
    }
    want = [
        item["rank"]
        for item in listed.get("items") or []
        if instrument_key(item) not in held
    ]
    if listed.get("trading_date") != as_of:
        # Candidates of another day are not today's tier 1.
        expect(
            not ranks,
            f"candidates.json 是 {listed.get('trading_date')}，資料日 {as_of} 卻有今日候選列",
        )
        return f"candidates.json {listed.get('trading_date')} ≠ 資料日 {as_of}，沒有今日候選列"
    if tier.get("shown") == len(rows):
        count = (listed.get("candidate_count") or 0) - (
            len(listed.get("items") or []) - len(want)
        )
        expect(
            ranks == want and len(ranks) == count,
            f"今日候選區 {ranks}，預期 candidates.json 去掉持倉後的 {want}"
            f"（candidate_count {listed.get('candidate_count')}，持倉中的候選 "
            f"{len(listed.get('items') or []) - len(want)} 檔）",
        )
        return f"今日候選 {len(ranks)} 列 = candidates.json 去掉持倉，依名次 {ranks}"
    # Holdings took the first page: the loaded rows are the top of the list.
    expect(
        ranks == want[: len(ranks)],
        f"今日候選區 {ranks} 不是 candidates.json {want} 的前段",
    )
    return f"今日候選已載入 {len(ranks)}／{tier.get('shown')} 列，依名次 = candidates.json 前段"


# An action row's market line: `上市 · ETF` and the next cells (UI_COPY_SPEC §5).
ETF_ROW = re.compile(r"^(上市|上櫃|市場待核實) · ETF(\t|$)")


@check("actions", "A9")
def a9(run: Run) -> str:
    payload, text = actions_payload(run), run.text(ACTIONS)
    summary = payload.get("summary") or {}
    etfs = [
        item
        for item in loaded_actions(run)
        if (item.get("instrument") or {}).get("instrument_type") == "etf"
    ]
    # Holdings and the watchlist are listed in every view.
    listed = [
        (item.get("instrument") or {}).get("symbol")
        for item in etfs
        if item.get("tier") != 0 and not item.get("watchlisted")
    ]
    expect(not listed, f"預設清單列出 ETF：{'、'.join(map(str, listed))}")
    expect(
        (summary.get("view"), summary.get("include_etf")) == ("focus", False),
        f"actions.json 不是預設篩選：view {summary.get('view')}、include_etf {summary.get('include_etf')}",
    )
    rows = text.count(lambda line: bool(ETF_ROW.match(line)))
    expect(
        rows == len(etfs),
        f"頁面 `· ETF` 列 {rows}，actions.json 的持倉／自選 ETF {len(etfs)}",
    )
    hidden = (summary.get("hidden") or {}).get("etf")
    return f"預設清單沒有 ETF（持倉／自選 ETF {len(etfs)} 列）；隱藏 ETF {hidden} 檔"


def hidden_line(summary: dict) -> str | None:
    """The hidden-counts line of UI_COPY_SPEC §5 for the default filter (on the chip row)."""

    hidden = summary.get("hidden") or {}
    parts = [
        f"{label} {hidden.get(key) or 0:,} 檔"
        for label, key in (
            ("ETF", "etf"),
            ("其他觀察", "observation"),
            ("資料不足", "data_insufficient"),
        )
        if hidden.get(key)
    ]
    if not parts:
        return None
    return f"預設隱藏：{'、'.join(parts)}"


@check("actions", "A10")
def a10(run: Run) -> str:
    payload, text = actions_payload(run), run.text(ACTIONS)
    summary = payload.get("summary") or {}
    expect(
        isinstance(summary.get("hidden"), dict),
        "actions.json 沒有 summary.hidden（頁首隱藏數的來源）",
    )
    line = hidden_line(summary)
    if line is None:
        found = text.find_where(lambda value: value.startswith("預設隱藏："))
        expect(
            found < 0,
            f"summary.hidden 都是 0，頁面仍有 `預設隱藏：`（{text.at(found)}）",
        )
        return "summary.hidden 都是 0，沒有隱藏句"
    expect(text.has(line), f"缺整行 `{line}`")
    return f"`{line}`"


# ---- tier 3 接近成立 (#277-B) ----

# A near card's numbers that are not prices: ratios (「1.20 倍」「0.60～1.20 倍」)
# and percents (the price gap, the day's change).
NOT_PRICE = re.compile(r"[0-9][0-9.,]*(?:～[0-9][0-9.,]*)? 倍|[+-]?[0-9][0-9.,]*%")
PRICE_NUMBER = re.compile(r"(?<![0-9.,])[0-9][0-9,]*\.[0-9]{2}(?![0-9])")
NEAR_LINE = re.compile(r"(?:^|\t)差：")


def near_rows(run: Run) -> tuple[list[list[str]], list[dict]]:
    """The tier 3 block's table rows (their lines) and the loaded tier 3 items."""

    payload, text = actions_payload(run), run.text(ACTIONS)
    tier = tier_of(payload, 3)
    expect(bool(tier), "actions.json summary.tiers 沒有第 3 級")
    items = [item for item in loaded_actions(run) if item.get("tier") == 3]
    if not tier.get("shown"):
        # A check of what near cards show proves nothing without one (#251).
        raise Undetermined("第 3 級（接近成立）沒有標的，沒有可查的接近卡")
    start, end = tier_block(text, tier)
    expect(start >= 0, f"缺 `第 3 級`／`{tier.get('label')}` 區塊")
    rows, current = [], []
    for line in text.lines[start + 2 : end]:
        current.append(line)
        if ACTION_ROW.search(line):
            rows.append(current)
            current = []
    return rows, items


@check("actions", "A11")
def a11(run: Run) -> str:
    rows, items = near_rows(run)
    expect(
        len(rows) == len(items),
        f"接近成立區 {len(rows)} 列，actions.json 第 3 級 {len(items)} 列",
    )
    links = [row[-1] for row in rows if not row[-1].endswith(NEAR_ROW_LINK)]
    expect(not links, f"接近成立列的連結不是 `{NEAR_ROW_LINK}`：{'；'.join(links)}")
    flat = [
        (item.get("instrument") or {}).get("symbol")
        for item in items
        if not (item.get("nearness") or {}).get("near")
    ]
    expect(not flat, f"第 3 級的列沒有 nearness.near：{'、'.join(map(str, flat))}")
    return f"接近成立 {len(rows)} 列 = actions.json 第 3 級，連結 `{NEAR_ROW_LINK}`"


@check("actions", "A12", after=("A11",))
def a12(run: Run) -> str:
    rows, _items = near_rows(run)
    bare = [row[0] for row in rows if not any(NEAR_LINE.search(line) for line in row)]
    expect(not bare, f"接近成立列沒有 `差：` 行：{'；'.join(bare)}")
    lines = sum(len(NEAR_LINE.findall(line)) for row in rows for line in row)
    return f"{len(rows)} 列各有 `差：`，共 {lines} 行"


@check("actions", "A13", after=("A11",))
def a13(run: Run) -> str:
    rows, items = near_rows(run)
    # The row's own close is the only price a near row shows (DESIGN_SYSTEM §7).
    closes = {
        f"{item['current_price']:,.2f}"
        for item in items
        if isinstance(item.get("current_price"), (int, float))
    }
    found = []
    for row in rows:
        for line in row:
            for number in PRICE_NUMBER.findall(NOT_PRICE.sub("", line)):
                if number not in closes:
                    found.append(f"{number}（{line}）")
    expect(not found, f"接近成立列有收盤以外的價格：{'；'.join(found)}")
    return f"{len(rows)} 列除了最近收盤沒有價格（收盤 {'、'.join(sorted(closes))}）"


# User tracking plans (#253): copy of frontend/src/tracking/tracking.ts.
TRACKING_TITLE, HISTORY_TITLE = "追蹤計畫", "追蹤回看"
EMPTY_OPEN_PLANS = "尚未建立追蹤計畫。可從今日候選或個股研究條件加入。"
EMPTY_CLOSED_PLANS = "尚無已結束的計畫。"
CONFLICT_NOTE = "行情有更正，狀態待核對"
HISTORY_SUMMARY = "來源與逐日明細"
PLAN_STATUS_LABELS = {
    "pending": "待觸發",
    "triggered": "已觸發",
    "target_hit": "達標",
    "invalidated": "失效",
    "incomparable": "無法比較",
    "expired": "到期",
    "closed": "期滿結算",
    "not_entered": "未進場",
    "cancelled": "已取消",
}
SESSION_STATUS_LABELS = {
    "not_triggered": "未觸發",
    "active": "已模擬成交",
    "target_1_hit": "達標",
    "invalidated": "失效",
    "ambiguous": "順序不明",
    "suspended": "停牌",
    "not_entered": "未進場",
}
PLAN_DATE_LINE = re.compile(r"^計畫資料日 (\S+) · 建立 (\S+)$")
BADGE_DATE_LINE = re.compile(r"^資料 [0-9]{4}/[0-9]{2}/[0-9]{2}$")
HISTORY_ROW = re.compile(r"^([0-9]{4}/[0-9]{2}/[0-9]{2})\t第 ([0-9]+) 日\t([^\t]+)")


def plans(run: Run) -> tuple[list[dict], list[dict]]:
    """The first page of open and of ended plans, as the actions page reads them."""

    opened = run.get("tracking?status=open&page=1&page_size=20", "tracking-open.json")
    closed = run.get(
        "tracking?status=closed&page=1&page_size=20", "tracking-closed.json"
    )
    return opened.get("items") or [], closed.get("items") or []


def signed_return(value: float) -> str:
    """``formatSignedReturn``: 0.0123 -> ``+1.23%``, no negative zero."""

    percent = f"{value * 100:.2f}"
    return (
        ("+" if value > 0 else "") + ("0.00" if percent == "-0.00" else percent) + "%"
    )


def plan_cards(text: Text) -> list[int]:
    """The `計畫資料日` line of every plan card, in page order."""

    return [i for i, line in enumerate(text.lines) if PLAN_DATE_LINE.match(line)]


def card_body(text: Text, card: int) -> list[str]:
    """A card's lines after its `計畫資料日` line, up to its details summary."""

    end = text.find(HISTORY_SUMMARY, card)
    return text.lines[card + 1 : end if end >= 0 else len(text.lines)]


@check("actions", "A14")
def a14(run: Run) -> str:
    text, (opened, closed) = run.text(ACTIONS), plans(run)
    for line in (TRACKING_TITLE, HISTORY_TITLE):
        expect(text.has(line), f"缺整行 `{line}`")
    facts = run.facts()
    for items, fact, empty in (
        (opened, "tracking_plans_open", EMPTY_OPEN_PLANS),
        (closed, "tracking_plans_closed", EMPTY_CLOSED_PLANS),
    ):
        if not items:
            # #251: an empty section passes only when the DB has no such plan either.
            expect(
                not facts.get(fact),
                f"API 沒有計畫，但 DB {fact} 有 {facts.get(fact)} 筆",
            )
            expect(text.has(empty), f"API 沒有計畫，缺 `{empty}`")
    items, cards = opened + closed, plan_cards(text)
    expect(
        len(cards) == len(items),
        f"`計畫資料日` {len(cards)} 行，進行中 {len(opened)}＋已結束 {len(closed)} 筆",
    )
    problems = []
    for item, card in zip(items, cards):
        got = PLAN_DATE_LINE.match(text.lines[card]).groups()
        want = (
            slash(item.get("plan_date") or ""),
            slash(taipei_day(item.get("created_at")) or "待核實"),
        )
        if got != want:
            problems.append(
                f"計畫 {item.get('id')} 為 {got}，預期 {want}（{text.at(card)}）"
            )
    expect(not problems, "；".join(problems))
    return f"進行中 {len(opened)}＋已結束 {len(closed)} 張卡，計畫資料日與建立日 = API"


@check("actions", "A15", after=("A14",))
def a15(run: Run) -> str:
    text, (opened, closed) = run.text(ACTIONS), plans(run)
    items, cards = opened + closed, plan_cards(text)
    expect(
        len(cards) == len(items), f"`計畫資料日` {len(cards)} 行，計畫 {len(items)} 筆"
    )
    problems = []
    for item, card in zip(items, cards):
        name = f"計畫 {item.get('id')}"
        want = PLAN_STATUS_LABELS.get(item.get("status"), "狀態待核實")
        # The status badge, then (#661) the date badge only when the card's day is not the page date.
        labels = set(PLAN_STATUS_LABELS.values()) | {"狀態待核實"}
        head = next(
            (
                i
                for i in range(card - 1, max(card - 16, 0), -1)
                if text.lines[i] in labels
            ),
            -1,
        )
        status = text.lines[head] if head > 0 else None
        if status != want:
            problems.append(
                f"{name} 狀態標籤 {status!r}，預期 `{want}`（{text.at(card)}）"
            )
        day = (item.get("last_session_date") or item.get("plan_date") or "")[
            :10
        ] or None
        badge = (
            head + 1
            if head > 0 and BADGE_DATE_LINE.match(text.lines[head + 1] or "")
            else head
        )
        shown = text.lines[badge] if badge != head else None
        if day and day == page_day(run):
            if shown is not None:
                problems.append(
                    f"{name} 與頁面同日 {slash(day)}，卻有日期 badge {shown!r}（{text.at(badge)}）"
                )
        elif shown != (f"資料 {slash(day)}" if day else None):
            problems.append(
                f"{name} 日期 badge {shown!r}，預期 `資料 {slash(day or '')}`（與頁面 {page_day(run)} 不同；{text.at(card)}）"
            )
        conflict = CONFLICT_NOTE in text.lines[badge + 1 : card]
        if conflict != (item.get("data_quality") == "transition_conflict"):
            problems.append(
                f"{name} data_quality {item.get('data_quality')}，`{CONFLICT_NOTE}` {'有' if conflict else '沒有'}"
            )
        body = card_body(text, card)
        results = [line for line in body if line.startswith("模擬報酬")]
        if item.get("open"):
            if results:
                problems.append(f"{name} 進行中卻有 {results}")
        elif (
            item.get("result_comparable") is True
            and item.get("result_return") is not None
        ):
            line = f"模擬報酬 {signed_return(item['result_return'])}"
            if line not in body:
                problems.append(f"{name} 缺整行 `{line}`，實際 {results}")
        elif not any(line.startswith("模擬報酬：無法比較") for line in results):
            problems.append(
                f"{name} 已結束不可比較，缺 `模擬報酬：無法比較`，實際 {results}"
            )
    rate = [text.at(i) for i, line in enumerate(text.lines) if "勝率" in line]
    if rate:
        problems.append(f"出現 `勝率`：{'、'.join(rate)}")
    expect(not problems, "；".join(problems))
    return f"{len(opened) + len(closed)} 張卡的狀態、日期 badge（與頁面不同日才標）、更正標示與模擬報酬 = API；沒有 `勝率`"


@check("actions", "A16")
def a16(run: Run) -> str:
    text = run.text(ACTIONS)
    heads = {
        line: text.find(line) for line in ("我的庫存", TRACKING_TITLE, HISTORY_TITLE)
    }
    missing = [line for line, i in heads.items() if i < 0]
    expect(not missing, f"缺整行 {missing}")
    stock, plan, history = heads.values()
    expect(
        stock < plan < history,
        f"行序 我的庫存 {stock}、追蹤計畫 {plan}、追蹤回看 {history}",
    )
    # The action list starts at its first tier heading (A3) and sits between the plans in
    # progress and the ended ones (#637); without a tier heading there is no list to place.
    first_action = text.find_where(lambda line: re.fullmatch(r"第 \d 級", line))
    end = first_action if first_action >= 0 else history
    expect(
        plan < end <= history,
        f"行動列表（{text.at(first_action)}）不在 `追蹤計畫` 與 `追蹤回看` 之間",
    )
    problems = [
        f"`記錄來源` 在庫存區外（{text.at(i)}）"
        for i, line in enumerate(text.lines)
        if line.startswith("記錄來源 ") and not stock < i < plan
    ] + [
        f"`{line[:4]}` 在追蹤區外（{text.at(i)}）"
        for i, line in enumerate(text.lines)
        if line.startswith(("模擬成交", "模擬出場", "模擬報酬"))
        and not (plan < i < end or i > history)
    ]
    expect(not problems, "；".join(problems))
    return "我的庫存 < 追蹤計畫 < 行動列表 < 追蹤回看；庫存與模擬的行各在自己的區塊"


@check("actions", "A17", after=("A14",))
def a17(run: Run) -> str:
    text, (opened, closed) = run.text(ACTIONS), plans(run)
    items, cards = opened + closed, plan_cards(text)
    expect(
        len(cards) == len(items), f"`計畫資料日` {len(cards)} 行，計畫 {len(items)} 筆"
    )
    rows_of: list[list[tuple[str, str, str]]] = []
    for n, card in enumerate(cards):
        end = cards[n + 1] if n + 1 < len(cards) else len(text.lines)
        rows_of.append(
            [
                m.groups()
                for line in text.lines[card:end]
                if (m := HISTORY_ROW.match(line))
            ]
        )
    problems = [
        f"計畫 {item.get('id')} 明細 {len(rows)} 列，sessions_observed {item.get('sessions_observed')}"
        for item, rows in zip(items, rows_of)
        if len(rows) != item.get("sessions_observed")
    ]
    expect(not problems, "；".join(problems))
    total = sum(len(rows) for rows in rows_of)
    if not closed:
        return f"{total} 列明細 = 各卡 sessions_observed；沒有已結束的計畫，不取 tracking-plan.json"
    plan_id = closed[0].get("id")
    detail = run.get(f"tracking/plans/{plan_id}", "tracking-plan.json")
    sessions = detail.get("sessions") or []
    want = [
        (
            slash(session["session_date"]),
            str(session["session_no"]),
            SESSION_STATUS_LABELS.get(session["status"], "狀態待核實"),
        )
        for session in sessions
    ]
    got = rows_of[len(opened)]
    expect(got == want, f"計畫 {plan_id} 明細 {got}，預期 {want}")
    last = (detail.get("plan") or {}).get("last_session_date")
    expect(
        not sessions or sessions[-1]["session_date"] == last,
        f"最後一列 {sessions[-1]['session_date'] if sessions else None}，last_session_date {last}",
    )
    return f"{total} 列明細 = 各卡 sessions_observed；計畫 {plan_id} 的 {len(want)} 列 = tracking-plan.json"


def watch_title(text: Text) -> int:
    """The page title line: 我的追蹤 right after its eyebrow (the navbar also has a 我的追蹤 link)."""

    i = text.find(WATCH_EYEBROW)
    return i + 1 if i >= 0 and text.after(i) == WATCH_TITLE else -1


@check("actions", "A18")
def a18(run: Run) -> str:
    """#493: /watch is 我的追蹤, and the old /actions redirects there with its query and anchor.

    The page text alone cannot tell a redirect from /actions rendering the page in place, so
    the URL the browser ended on (screenshot.cjs `finalUrl`) must be /watch.
    """

    pages = (("`/watch`", run.text(ACTIONS)), ("`/actions`", run.text(ACTIONS_LEGACY)))
    for where, text in pages:
        expect(not text.has("找不到此頁。"), f"{where} 是找不到此頁")
        i = watch_title(text)
        expect(i >= 0, f"{where} 缺 `{WATCH_EYEBROW}` 之後整行 `{WATCH_TITLE}`")
    final = (run.shoot(ACTIONS_LEGACY).get(1280) or {}).get("finalUrl")
    expect(bool(final), f"`{ACTIONS_LEGACY.path}` 的截圖結果沒有 finalUrl")
    landed = urllib.parse.urlsplit(final)
    want = f"/watch?{LEGACY_QUERY}#{LEGACY_ANCHOR}"
    got = (
        landed.path
        + (f"?{landed.query}" if landed.query else "")
        + (f"#{landed.fragment}" if landed.fragment else "")
    )
    expect(got == want, f"`{ACTIONS_LEGACY.path}` 落在 `{got}`，預期 `{want}`")
    return f"`/watch` 是 `{WATCH_TITLE}`；`{ACTIONS_LEGACY.path}` 轉到 `{got}`"


# ---- manual checks: samples picked by fixed rules, judged by an agent ----
#
# Each features check labeled 人工 has a sampler here (registry_problems enforces
# it), so the sample is fixed by code before anyone looks at the pages (#251).

Sampler = Callable[[Run], dict]
MANUAL: dict[str, dict[str, Sampler]] = {page: {} for page in PAGES}
NEWS_SAMPLE = 5
# Safety cap on the pages of 100 news paged back to D (#1351): /news has no publish-date filter, and a Monday
# run already passes 500 domestic news (12-05..12-07) before Friday's.
NEWS_MAX_PAGES = 40
CANDIDATE_SAMPLE = 3


def manual(page: str, *codes: str):
    def register(fn: Sampler) -> Sampler:
        for code in codes:
            MANUAL[page][code] = fn
        return fn

    return register


def taipei_day(value: Any) -> str | None:
    """The Taipei date of an API instant; one without a zone is UTC (features/news.md 陷阱)."""

    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(TAIPEI).date().isoformat()


@manual("news", "N7", "N8")
def news_sample(run: Run) -> dict:
    d = run.D()
    picked, cursor = [], ""
    # Newest first: page back until D's news are passed (a run days after D starts later).
    for page in range(1, NEWS_MAX_PAGES + 1):
        path = "news?category=domestic&limit=100" + (
            f"&cursor={urllib.parse.quote(cursor)}" if cursor else ""
        )
        listed = run.get(path, f"news-domestic-100-{page}.json")
        rows = listed.get("items") or []
        picked += [
            item
            for item in rows
            if usable_ai(item.get("ai")) and taipei_day(item.get("published_at")) == d
        ]
        meta = listed.get("meta") or {}
        older = any((taipei_day(item.get("published_at")) or d) < d for item in rows)
        if len(picked) >= NEWS_SAMPLE or older or not meta.get("has_more"):
            break
        following = meta.get("next_cursor") or ""
        if not following or following == cursor:
            raise Undetermined(
                f"第 {page} 頁 has_more 為 true，next_cursor 卻是"
                f"{'空的' if not following else '與本頁相同的 ' + following}，翻不到 D（{d}）；"
                f"已取得 {len(picked)} 則（不足 {NEWS_SAMPLE} 則）"
            )
        cursor = following
    else:
        newest = [taipei_day(item.get("published_at")) for item in rows]
        reached = min((day for day in newest if day), default="無發布日")
        raise Undetermined(
            f"往後翻到上限 {NEWS_MAX_PAGES} 頁（每頁 100 則）仍沒翻過 D（{d}）："
            f"第 {NEWS_MAX_PAGES} 頁最舊的台北發布日 {reached}，已取得 {len(picked)} 則"
            f"（不足 {NEWS_SAMPLE} 則）；樣本不完整"
        )
    picked = picked[:NEWS_SAMPLE]
    items = []
    for item in picked:
        detail = run.get(f"news/{item['id']}", f"news-{item['id']}.json")
        items.append(
            {
                key: detail.get(key)
                for key in (
                    "id",
                    "title",
                    "source",
                    "published_at",
                    "summary",
                    "description",
                    "instruments",
                    "themes",
                    "ai",
                )
            }
        )
    return {
        "rule": f"/news?category=domestic&limit=100（依 next_cursor 往後翻到 D 之前為止，最多 {NEWS_MAX_PAGES} 頁）中台北發布日 = D（{d}）且有 AI 判讀的前 {NEWS_SAMPLE} 則，API 順序",
        "items": items,
    }


@manual("today", "T10")
def candidate_sample(run: Run) -> dict:
    payload = candidates(run)
    return {
        "rule": f"candidates.json 依名次前 {CANDIDATE_SAMPLE} 檔",
        "trading_date": payload.get("trading_date"),
        "items": [
            {
                key: item.get(key)
                for key in ("rank", "instrument", "strategy", "levels", "llm_note")
            }
            for item in (payload.get("items") or [])[:CANDIDATE_SAMPLE]
        ],
    }


def write_samples(run: Run, pages: list[str]) -> list[tuple[str, str, str]]:
    """(page, code, note) per manual check; the samples go to <out>/manual/<code>.json."""

    folder = run.out / "manual"
    folder.mkdir(parents=True, exist_ok=True)
    rows, taken = [], {}
    for page in pages:
        for code, sampler in MANUAL[page].items():
            if sampler not in taken:
                try:
                    taken[sampler] = sampler(run)
                except CheckError as error:
                    taken[sampler] = {"error": str(error), "items": []}
            sample = taken[sampler]
            (folder / f"{code}.json").write_text(
                json.dumps(sample, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            count = len(sample["items"])
            note = sample.get("error") or (
                f"{count} 筆，`manual/{code}.json`" if count else "樣本 0 筆：無法判定"
            )
            rows.append((page, code, note))
    return rows


# ---- fixture expectations ----


def fixture_module():
    sys.path.insert(0, str(ROOT / "backend"))
    return _load(ROOT / "tools" / "verify" / "fixture_data.py", "fixture_data")


def expected_check(run: Run, fixture, page: str) -> str:
    """The page's APIs return fixture_data.EXPECTED (the fixture database only)."""

    problems = []
    for path, json_path, want in fixture.EXPECTED[page]:
        try:
            payload = run.get(path)
        except CheckError as error:
            problems.append(str(error))
            continue
        got = fixture.actual_for(payload, json_path, want)
        if got != want:
            problems.append(f"/api/{path} {json_path}：預期 {want!r}，實際 {got!r}")
    expect(not problems, "；".join(problems))
    return f"{len(fixture.EXPECTED[page])} 項 = fixture_data.EXPECTED"


# ---- driver ----


def run_order(page: str) -> list[str]:
    """The page's codes with its owners and ``after`` targets first, so their results exist when used."""

    codes = list(CHECKS[page])
    first = {code for owner_page, code in OWNERS.values() if owner_page == page}
    first |= {up for (p, _), ups in AFTER.items() if p == page for up in ups}
    return sorted(codes, key=lambda code: (code not in first, codes.index(code)))


def judge(run: Run, page: str, code: str, stock: Stock | None, label: str) -> Result:
    """Run one check; a failure after an upstream that did not pass is 無法判定（上游 X）."""

    fn, upstream, environment = CHECKS[page][code], None, False
    try:
        if stock is None and code in NEEDS_STOCK:
            run.stock()  # raises why no E/S was picked
        detail = fn(run, stock) if page == "stocks" else fn(run)
        state = PASS
    except Fail as error:
        detail, state = str(error), FAIL
    except Undetermined as error:
        detail, state = str(error), UNDETERMINED
        upstream = getattr(error, "upstream", None)
        environment = isinstance(error, Environment)
    subject = stock.label if stock else ""
    for up in AFTER.get((page, code), ()) if state == FAIL else ():
        owner = run.done.get((page, up, subject)) or run.done.get((page, up, ""))
        if owner is not None and owner.state != PASS:
            upstream = owner.upstream or up
            detail, state = str(Upstream(upstream, detail)), UNDETERMINED
            break
    known, issue = KNOWN_FAILURES.get((page, code)), None
    if known and known.expired(run.now):
        if state == FAIL:
            detail += f"（已知失敗 {known.issue} 已於 {known.expires} 到期）"
        else:
            detail += f"；KNOWN_FAILURES 的 {page} {code} 已到期，移除"
        known = None
    if known and state == FAIL and known.match in detail:
        issue = known.issue
    elif known and state == PASS:
        issue = known.issue
        detail += f"；修好了就從 KNOWN_FAILURES 移除 {page} {code}"
    elif known and state == FAIL:
        detail += f"（不是已知失敗 {known.issue}：訊息沒有 `{known.match}`）"
    result = Result(page, code, state, detail, label, issue, upstream, environment)
    run.done[(page, code, subject)] = result
    return result


def run_page(run: Run, page: str, stocks: list[Stock]) -> list[Result]:
    results = []
    for code in run_order(page):
        subjects: list[Stock | None] = [None]
        if page == "stocks":
            subjects = (list(stocks) if code in PER_STOCK else list(stocks[:1])) or [
                None
            ]
        for stock in subjects:
            label = (
                stock.label if stock and code in PER_STOCK and len(stocks) > 1 else ""
            )
            results.append(judge(run, page, code, stock, label))
    order = list(CHECKS[page])
    return sorted(results, key=lambda r: order.index(r.code))


# ---- Issue 1667: touch targets on phones (DESIGN_SYSTEM §8 觸控區) ----


@check("today", "T31")
def t31(run: Run) -> str:
    return touch_targets(run, [TODAY, touch_shot(TODAY)])


@check("stocks", "S18", per_stock=True, needs_stock=False)
def s18(run: Run, stock: Stock | None) -> str:
    """The directory and the navbar search with its suggestions; with E/S also the stock page."""

    shots: list[Shot] = []
    if stock is None or stock.prefix == "stock":
        shots += [STOCKS, touch_shot(STOCKS), search_shot(run)]
        text = run.text(shots[-1], 390)
        expect(
            any(line.endswith(SEARCH_ANNOUNCED) for line in text.lines),
            f"search-390 沒有搜尋建議（找不到「{SEARCH_ANNOUNCED}」）",
        )
    if stock is not None:
        main = stock_shots(stock)["main"]
        shots += [main, touch_shot(main)]
    return touch_targets(run, shots)


@check("actions", "A20")
def a20(run: Run) -> str:
    return touch_targets(run, [ACTIONS, touch_shot(ACTIONS)])


def stocks_for(run: Run, fixture) -> list[Stock]:
    try:
        stocks = [run.stock()]
    except CheckError:
        return []  # judge reports why on every stocks check that needs E/S
    if fixture is not None:
        exchange, symbol = fixture.NO_DATA_STOCK
        stocks.append(Stock(exchange, symbol, f"stock-{exchange}-{symbol}"))
    return stocks


PAGE_SHOTS: dict[str, Callable[[Run, list[Stock]], list[Shot]]] = {
    "today": lambda run, stocks: today_shots(run),
    "news": lambda run, stocks: news_shots(run),
    "themes": lambda run, stocks: themes_shots(run),
    "stocks": stocks_shots,
    "actions": lambda run, stocks: actions_shots(run),
}


def prefetch(run: Run, pages: list[str], stocks: list[Stock], jobs: int) -> None:
    """Take every screenshot the pages need, ``jobs`` browsers at a time."""

    shots = {}
    for page in pages:
        page_shots = PAGE_SHOTS[page](run, stocks)
        run.page_shots[page] = [shot.name for shot in page_shots]
        shots.update({shot.name: shot for shot in page_shots})
    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        list(pool.map(run.shoot, shots.values()))
    run.retake(list(shots.values()))


def answers_check(run: Run, page: str) -> Result:
    """The page's 回應 check (#1824): 失敗 for an ``/api/`` 5xx or an answer over SLOW_API_S in any take.

    Apart from #609 on purpose: a clean retake or a direct GET that answers 200 excuses the checks
    that read the page, not the wait or the error a reader had.  A shot outside every page's list was
    taken by a check of the page just run: it joins that page's shots, so no later page counts it.
    A width the last take still lacks is 無法判定; one a later take brought is only named."""

    listed = {name for names in run.page_shots.values() for name in names}
    own = run.page_shots.setdefault(page, [])
    own += sorted(set(run.takes) - listed)
    names = list(dict.fromkeys(own))
    problems: list[str] = []
    unmeasured = [name for name in names if not run.takes.get(name)]
    late: list[str] = []
    metas: list[dict] = []
    for name in names:
        takes = run.takes.get(name, [])
        for number, take in enumerate(takes, start=1):
            for width, meta in take.items():
                where = f"{name}-{width} 第 {number} 次截圖"
                if meta is None and number < len(takes):
                    late.append(where)
                elif meta is None or meta.get("apiRequests") is None:
                    unmeasured.append(where)
                else:
                    metas.append(meta)
                if meta and (found := bad_answers(meta)):
                    problems.append(f"{where}：{'、'.join(found)}")
    note = f"；重試前沒有量到：{'、'.join(late)}" if late else ""
    if problems:
        return Result(page, "回應", FAIL, "；".join(problems) + note)
    if unmeasured or not names:
        missing = "、".join(unmeasured) or "這一頁沒有截圖"
        detail = f"沒有 apiRequests 量測：{missing}{note}"
        return Result(page, "回應", UNDETERMINED, detail)
    slowest = max(
        (request["seconds"] for meta in metas for request in meta["apiRequests"]),
        default=0,
    )
    total = sum(meta.get("apiRequestCount", 0) for meta in metas)
    return Result(
        page,
        "回應",
        PASS,
        f"{len(metas)} 張截圖的 {total} 個 /api/ 回應沒有 5xx，最慢 {slowest:g} 秒（上限 {SLOW_API_S} 秒）{note}",
    )


def default_jobs(jobs: int | None, fixture: bool) -> int:
    """``--jobs`` as given, else FIXTURE_JOBS on the fixture database and REAL_JOBS on real data (#609)."""

    return jobs or (FIXTURE_JOBS if fixture else REAL_JOBS)


def blocking(results: list[Result], fixture: bool) -> list[Result]:
    """The results that fail the run; on the fixture database every value exists, so 無法判定 too."""

    return [r for r in results if r.failed or (fixture and r.undetermined)]


def verdict(rows: list[Result]) -> str:
    """A page: 失敗 when a check failed, else 無法判定 when one was, else 通過."""

    if any(r.failed for r in rows):
        return FAIL
    if any(r.undetermined for r in rows):
        return UNDETERMINED
    return "失敗（已知）" if any(r.known for r in rows) else PASS


ENV_URL_ROWS = 20


def environment_markdown(env: dict) -> list[str]:
    """The summary's environment section (#609); nothing when the API never answered 5xx."""

    if not env or not env.get("hits"):
        return []
    rechecked = env["rechecked"]
    ok = [path for path, status in rechecked.items() if status == 200]
    recovered = env["recovered"]
    lines = [
        f"### 環境：API 5xx／逾時 {env['hits']} 次"
        f"（截圖 {env['screenshot_hits']}、API 呼叫 {env['api_hits']}；截圖並行 {env['jobs']}）",
        "",
        f"- 重截 {len(env['retaken'])} 張（串列、各一次），恢復 {len(recovered)} 張"
        + (f"：{'、'.join(recovered)}" if recovered else ""),
        f"- 重截後仍 5xx 的 URL {len(rechecked)} 個：直接 GET 回 200 的 {len(ok)} 個"
        f"（記無法判定（環境）），仍非 200 的 {len(rechecked) - len(ok)} 個（照舊判失敗）",
        "- 無法判定（環境）的檢查："
        + ("、".join(f"`{check}`" for check in env["checks"]) or "無"),
        *(
            f"- 重截後恢復的 `{name}` 第一次截圖另有：{'；'.join(problems)}"
            for name, problems in env.get("replaced_problems", {}).items()
        ),
        "",
        "| URL | 狀態 | 次數 |",
        "| --- | --- | --- |",
    ]
    for row in env["urls"][:ENV_URL_ROWS]:
        status = row["status"] or "逾時／連線失敗"
        path = row["path"].replace("|", "%7C")
        lines.append(f"| `/api/{path}` | {status} | {row['count']} |")
    if len(env["urls"]) > ENV_URL_ROWS:
        lines.append(f"| 另 {len(env['urls']) - ENV_URL_ROWS} 個 | | |")
    return lines + [""]


def summary_markdown(
    results: list[Result],
    pages: list[str],
    head: str,
    evidence: bool = True,
    samples: list[tuple[str, str, str]] = (),
    environment: dict | None = None,
) -> str:
    """Per page tables; without ``evidence`` only each check's result (no page text)."""

    lines = [head, "", *environment_markdown(environment or {})]
    names = {
        "today": "今日名單 `/`",
        "news": "新聞 `/news`",
        "themes": "族群 `/themes`",
        "stocks": "個股 `/stocks`",
        "actions": "我的追蹤 `/watch`",
    }
    if samples:
        lines += [
            "### 人工檢查樣本（依 features 規則抽樣，判讀見 SKILL 真資料模式第 3 步）",
            "",
            "| 檢查 | 樣本 |",
            "| --- | --- |",
        ]
        lines += [f"| {code} | {note.replace('|', '/')} |" for _, code, note in samples]
        lines.append("")
    for page in pages:
        rows = [r for r in results if r.page == page]
        lines += [f"### {names[page]}：{verdict(rows)}", ""]
        if not evidence:
            lines += ["| 檢查 | 結果 |", "| --- | --- |"]
            lines += [f"| {r.label} | {r.status} |" for r in rows] + [""]
            continue
        lines += ["| 檢查 | 結果 | 證據 |", "| --- | --- | --- |"]
        for r in rows:
            detail = r.detail.replace("|", "\\|").replace("\t", "\\t")
            if r.known:
                detail += f"（已知：{r.known}）"
            lines.append(f"| {r.label} | {r.status} | {detail} |")
        lines.append("")
    return "\n".join(lines)


# ---- masking the evidence before it is pushed (#943) ----

QUOTE_GUARD = ROOT / "tools" / "ops" / "quote_guard.py"
# Where --mask-evidence keeps the original of each file it masks: hidden, so neither
# push_pr_assets.sh nor the hook's reading of its --dir takes it.
UNMASKED = Path(".private") / "unmasked"
# The files push_pr_assets.sh pushes that the hook does not read (agent_guard.cjs QUOTE_IMAGE).
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp")
# The ways a JSON line is written here: json.dumps (page_checks, quote_guard) and
# JSON.stringify (screenshot.cjs), with or without escaping.
JSON_STYLES = (
    {"ensure_ascii": False, "separators": (",", ":")},
    {"ensure_ascii": False},
    {"ensure_ascii": True, "separators": (",", ":")},
    {"ensure_ascii": True},
)


def _quote_guard():
    if "quote_guard" not in sys.modules:
        _load(QUOTE_GUARD, "quote_guard")
    return sys.modules["quote_guard"]


def pushed_evidence(out: Path) -> list[Path]:
    """The files of OUT that push_pr_assets.sh --dir OUT pushes and the hook reads: every
    file outside a hidden entry, images left out."""

    return sorted(
        path
        for path in out.rglob("*")
        if path.is_file()
        and not any(part.startswith(".") for part in path.relative_to(out).parts)
        and not path.name.lower().endswith(IMAGE_SUFFIXES)
    )


def _same_style(before: str, after: str, guard) -> str:
    """AFTER, quote_guard's masking of the line BEFORE: a JSON line quote_guard re-dumped is
    put back in BEFORE's own spacing and escaping (unchanged when nothing in it was masked)."""

    record = guard.patterns()["record"]
    old, new = record.match(before), record.match(after)
    if before == after or not old or not new:
        return after
    try:
        old_value, new_value = json.loads(old.group(1)), json.loads(new.group(1))
    except ValueError:
        return after
    if old_value == new_value:
        return before
    for style in JSON_STYLES:
        if json.dumps(old_value, **style) == old.group(1):
            body = json.dumps(new_value, **style)
            return before[: old.start(1)] + body + before[old.end(1) :]
    return after


def mask_text(text: str, guard=None) -> str:
    """TEXT with only the values of its quote_guard hits masked: quote_guard.mask, but a JSON
    line keeps its own spacing and escaping."""

    guard = guard or _quote_guard()
    masked = guard.mask(text)
    before, after = text.split("\n"), masked.split("\n")
    if len(before) != len(after):
        return masked
    kept = "\n".join(_same_style(b, a, guard) for b, a in zip(before, after))
    return kept if not guard.hits(kept) else masked


def _json_problem(rel: str, text: str) -> str | None:
    try:
        if rel.endswith(".jsonl"):
            for line in text.split("\n"):
                if line.strip():
                    json.loads(line)
        elif rel.endswith(".json"):
            json.loads(text)
    except ValueError:
        return "遮罩後不是合法的 JSON"
    return None


def _free(path: Path) -> Path:
    """PATH, or PATH.2, PATH.3, ... when it exists: an earlier original is never overwritten."""

    if not path.exists():
        return path
    n = 2
    while path.with_name(f"{path.name}.{n}").exists():
        n += 1
    return path.with_name(f"{path.name}.{n}")


def mask_evidence(out: Path) -> int:
    """Mask every Fugle-quote hit in the files push_pr_assets.sh would push from OUT (#943).

    Only the hit values change (quote_guard.mask: <價>, <時間>, <值>); a file without a hit
    is not touched. The original of each masked file goes to OUT/.private/unmasked/<path>
    first (never overwritten: a later one is <path>.2, ...). When any file cannot be read as
    UTF-8, still hits once masked, or is JSON no longer parsing, nothing is changed and the
    files are named (line and pattern, never the quote). Exit 0 done, 1 refused, 2 no OUT.
    """

    if not out.is_dir():
        print(f"--mask-evidence: not a directory: {out}", file=sys.stderr)
        return 2
    guard = _quote_guard()
    planned: list[tuple[Path, str, int]] = []
    problems: list[str] = []
    for path in pushed_evidence(out):
        rel = path.relative_to(out).as_posix()
        try:
            text = path.read_bytes().decode("utf-8")
        except UnicodeDecodeError:
            problems.append(f"{rel}: 不是 UTF-8，hook 讀不了")
            continue
        found = guard.hits(text)
        if not found:
            continue
        masked = mask_text(text, guard)
        left = guard.hits(masked)
        if left:
            problems += guard.describe(f"{rel}（遮罩後仍命中）", left)
            continue
        problem = _json_problem(rel, masked)
        if problem:
            problems.append(f"{rel}: {problem}（{len(found)} 處命中）")
            continue
        planned.append((path, masked, len(found)))
    if problems:
        print(
            "--mask-evidence：下列檔沒辦法自動遮罩，全部未改；先手動處理再推送"
            "（docs/DATA_SOURCES.md 盤中報價）：\n" + "\n".join(problems),
            file=sys.stderr,
        )
        return 1
    for path, masked, count in planned:
        rel = path.relative_to(out)
        keep = _free(out / UNMASKED / rel)
        keep.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, keep)
        path.write_bytes(masked.encode("utf-8"))
        print(
            f"masked {rel.as_posix()}: {count} 處（原檔 {keep.relative_to(out).as_posix()}）"
        )
    print(f"--mask-evidence: {len(planned)} 個檔已遮罩，推送的檔沒有富果報價樣式")
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--mask-evidence"]:
        if len(argv) != 2:
            print("usage: page_checks.py --mask-evidence <out>", file=sys.stderr)
            return 2
        return mask_evidence(Path(argv[1]))
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--api", default=os.environ.get("VERIFY_API_URL"), help="API origin"
    )
    parser.add_argument(
        "--web", default=os.environ.get("VERIFY_WEB_URL"), help="preview origin"
    )
    parser.add_argument(
        "--db", required=True, type=Path, help="the database the API reads"
    )
    parser.add_argument("--out", required=True, type=Path, help="output directory")
    parser.add_argument(
        "--fixture", action="store_true", help="also compare with fixture_data.EXPECTED"
    )
    parser.add_argument(
        "--pages", default=",".join(PAGES), help="comma separated pages"
    )
    parser.add_argument("--browser", help="browser executable for screenshot.cjs")
    parser.add_argument(
        "--jobs",
        type=int,
        help=f"screenshots taken at once; default {FIXTURE_JOBS} with --fixture, else {REAL_JOBS}",
    )
    parser.add_argument(
        "--g7",
        action="store_true",
        help="refuse unless HEAD is the committed tip of G7_REF (G7 evidence)",
    )
    args = parser.parse_args(argv)
    if not args.api or not args.web:
        parser.error(
            "--api and --web (or $VERIFY_API_URL and $VERIFY_WEB_URL) are required"
        )
    pages = [page for page in args.pages.split(",") if page]
    unknown = sorted(set(pages) - set(PAGES))
    if unknown:
        parser.error(f"unknown pages: {unknown}")

    problems = registry_problems(feature_checks(), CHECKS)
    if problems:
        print("features 與 CHECKS 不一致：\n" + "\n".join(problems), file=sys.stderr)
        return 2
    problems = g7_problems() if args.g7 else []
    if problems:
        print("--g7：" + "；".join(problems), file=sys.stderr)
        return 2

    started = time.monotonic()
    run = Run(args.api, args.web, args.db, args.out, args.browser)
    run.env_checks = not args.fixture
    fixture = fixture_module() if args.fixture else None
    stocks = stocks_for(run, fixture)
    jobs = default_jobs(args.jobs, args.fixture)
    prefetch(run, pages, stocks, jobs)
    print(f"screenshots: {time.monotonic() - started:.1f} s", file=sys.stderr)
    results: list[Result] = []
    for page in pages:
        page_started = time.monotonic()
        if fixture is not None:
            try:
                detail, state = expected_check(run, fixture, page), PASS
            except Fail as error:
                detail, state = str(error), FAIL
            results.append(Result(page, "API", state, detail))
        results += run_page(run, page, stocks)
        results.append(answers_check(run, page))
        for r in (r for r in results if r.page == page):
            print(
                f"{page} {r.label} {r.status} {r.detail}"
                + (f"（已知：{r.known}）" if r.known else "")
            )
        print(f"{page}: {time.monotonic() - page_started:.1f} s", file=sys.stderr)
    samples = write_samples(run, pages)

    failed = blocking(results, fixture is not None)
    undetermined = sum(r.undetermined for r in results)
    picked = f"{stocks[0].label}，{run.picked}" if stocks else run.picked or "未選"
    head = (
        f"## verify 檢查結果（{run.now:%Y-%m-%d %H:%M} 台北）\n\n"
        f"- 程式：{program()}\n"
        f"- API `{args.api}`、前端 `{args.web}`、DB `{args.db.name}`"
        f"{'（假資料庫）' if fixture else ''}\n"
        f"- 個股 E／S：{picked}\n"
        f"- 截圖並行 {jobs}{'' if args.jobs else '（預設）'}\n"
        f"- {len(results)} 項：通過 {sum(r.state == PASS and not r.known for r in results)}、"
        f"失敗 {sum(r.failed for r in results)}、無法判定 {undetermined}、"
        f"已知失敗 {sum(r.state == FAIL and bool(r.known) for r in results)}；"
        f"耗時 {time.monotonic() - started:.0f} 秒"
    )
    env = run.environment(jobs, results)
    (args.out / "environment.json").write_text(
        json.dumps(env, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (args.out / "summary.md").write_text(
        summary_markdown(results, pages, head, samples=samples, environment=env),
        encoding="utf-8",
    )
    (args.out / "status.md").write_text(
        summary_markdown(
            results, pages, head, evidence=False, samples=samples, environment=env
        ),
        encoding="utf-8",
    )
    (args.out / "results.json").write_text(
        json.dumps(
            [
                {
                    "page": r.page,
                    "code": r.code,
                    "subject": r.subject,
                    "state": r.state,
                    "status": r.status,
                    "failed": r.failed,
                    "detail": r.detail,
                    "known": r.known,
                    "upstream": r.upstream,
                    "environment": r.environment,
                }
                for r in results
            ],
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(
        f"{len(results)} checks, {len(failed)} failed"
        + (": " + ", ".join(f"{r.page} {r.label}" for r in failed) if failed else "")
        + f", {undetermined} undetermined"
        + (
            f", {env['hits']} API 5xx/timeouts (environment.json)"
            if env["hits"]
            else ""
        ),
    )
    return 1 if failed else 0


def git(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args], cwd=ROOT, capture_output=True, text=True, check=check
    )


def dirty_files() -> list[str]:
    return [line[3:] for line in git("status", "--porcelain").stdout.splitlines()]


def program() -> str:
    """The branch and commit that ran, and the uncommitted files if any."""

    try:
        branch = git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
        head = git("rev-parse", "--short", "HEAD").stdout.strip()
        dirty = dirty_files()
    except (OSError, subprocess.CalledProcessError):
        return "未知（git 不可用）"
    state = f"未 commit：{'、'.join(dirty)}" if dirty else "工作樹乾淨"
    return f"`{branch}` @ `{head}`（{state}）"


def g7_problems() -> list[str]:
    """Why this checkout cannot give G7 evidence: it must be the committed program the
    schedule runs, the tip of the release branch (#251, #288)."""

    try:
        dirty = dirty_files()
        head = git("rev-parse", "HEAD").stdout.strip()
        release = git("rev-parse", "--verify", "--quiet", G7_REF, check=False)
    except (OSError, subprocess.CalledProcessError) as error:
        return [f"git 不可用：{error}"]
    problems = []
    if dirty:
        problems.append(f"工作樹有未 commit 的檔：{'、'.join(dirty)}")
    tip = release.stdout.strip()
    if head != tip:
        problems.append(
            f"HEAD {head[:7]} 不是 {G7_REF}（{tip[:7] or '不存在'}）："
            f"先 git fetch origin {G7_REF.removeprefix('origin/')}，從它建 worktree"
        )
    return problems


if __name__ == "__main__":
    sys.exit(main())
