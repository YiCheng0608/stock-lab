"""The weekly process check (#1762; docs/ops/MONITOR.md 流程健檢): an LLM looks for causes.

  process_health_weekly.py LOGS [--dry-run]     through process_health.sh weekly

Three calls of the host's CLI with the user's subscription (STOCK_AGENT_PROVIDER, no tools,
no settings; the prompts are prompts/<PROMPT_VERSION>.md):
  waiting         the Issues of the commitments open longest: could it be done today?
  contradictions  rules in RULE_DOCS and the decisions in the governance Issue that cannot
                  both be followed
  recurrences     closed Issues whose problem came back, and what the user complained of

The model only answers; this program decides. A conclusion whose quote is not, word for word,
in the text it names is dropped and counted, and so is a recurrence shown by a comment older
than the closing. Then:
  - the new contradictions of a run are one new Issue. At most ``weekly_issues`` (workflow.json
    process_health) in 7 days, however often this runs;
  - each has a key (the two texts and the two sentences) in a hidden mark of the Issue's body.
    An open Issue with the key: nothing new. A closed one: it is opened again;
  - a recurrence opens the original Issue again, with the place it was seen, unless an open
    Issue is for it by now;
  - a complaint is followed, and one no Issue is for is printed for the coordinator to judge;
    an Issue that could be done now is only printed.
What goes to GitHub passes the outbound check first (outbound.py); comments go by comment.sh.
Nothing else is changed: no rule, no code, no merge. With --dry-run nothing at all.

A complaint is followed in <LOGS>/process-health-tracked.jsonl: {"type": "add", "id", "text",
"issue", "check", "url", "at"} and {"type": "seen", "id", "url", "at"}. It is solved after
SOLVED_AFTER without a comment, or a daily check, that saw it again. A daily check with no
result over its limit for that long, and a part of this one with no conclusion in as long, is
named for removal: the coordinator removes it.

A run appends to <LOGS>/process-health-weekly.jsonl {"type": "issue", "key", "number",
"action", "at"} for each Issue as it is opened, and {"type": "run", "at", "model",
"prompt_version", "usage", "asked", "found", "dropped"} at its end, after the whole result with
the model's answers is in <LOGS>/process-health-weekly-<date>-<time>.md. One call that fails,
or GitHub not read: nothing is opened, no run is written, exit 2.
gh calls: 10 reads and more only for pages, then at most 3 for each Issue.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

import commitments
import outbound
import workflow_config
from process_health import (
    CHECKS,
    DAY,
    WEEKLY,
    Unread,
    append,
    call,
    epoch,
    history,
    iso,
    now,
    rows_of,
    taipei,
    waited_since,
)

ROOT = Path(__file__).resolve().parents[2]
PROMPT_VERSION = "process_health_v2"
PROMPTS = Path(__file__).with_name("prompts") / f"{PROMPT_VERSION}.md"
ROLE, EFFORT = "opus", "medium"
CALL_SECONDS = 900
TRACKED = "process-health-tracked.jsonl"
SOLVED_AFTER = 28 * DAY
WEEK = 7 * DAY
WAITING = 5  # the Issues asked about
COMMENTS = 12  # the newest of each of them
BODY_CHARS, COMMENT_CHARS = 5000, 1200
PAIR = ("first", "second")  # the two places of a contradiction
QUOTE = 8  # a shorter quote proves nothing
RULE_DOCS = (
    "AGENTS.md",
    "docs/COORDINATOR.md",
    "docs/WORKFLOW.md",
    "docs/ops/WORKFLOW_REFERENCE.md",
    "docs/ops/COORDINATOR_REFERENCE.md",
    "docs/ROADMAP.md",
    "docs/RELEASE.md",
    "docs/ops/AGENT_PROVIDERS.md",
    "docs/ops/LOCAL.md",
    "docs/templates/issue-task.md",
    "docs/templates/task-file.md",
    "docs/templates/review-task.md",
    "docs/templates/pull-request.md",
)
NO_ISSUE = "沒有對應的單，請統籌判斷"
MARK = "<!-- process-health:{} -->"
MARKED = re.compile(r"<!-- process-health:(\S+) -->")


def _object(**properties) -> dict:
    return {
        "type": "object",
        "properties": properties,
        "required": list(properties),
        "additionalProperties": False,
    }


def _list(item: dict) -> dict:
    return {"type": "array", "items": item}


TEXT = {"type": "string"}
NUMBER = {"type": "integer"}
MAYBE = {"type": ["integer", "null"]}
PLACE = _object(source=TEXT, quote=TEXT)
SCHEMAS = {
    "waiting": _object(
        waiting=_list(
            _object(
                issue=NUMBER,
                can_do_now={"type": "boolean"},
                why=TEXT,
                how=TEXT,
                evidence=PLACE,
            )
        )
    ),
    "contradictions": _object(
        contradictions=_list(
            _object(topic=TEXT, first=PLACE, second=PLACE, right=TEXT, fix=TEXT)
        )
    ),
    "recurrences": _object(
        recurrences=_list(
            _object(issue=NUMBER, what=TEXT, handled_by=MAYBE, evidence=PLACE)
        ),
        complaints=_list(
            _object(
                text=TEXT,
                issue=MAYBE,
                check={"type": ["string", "null"], "enum": [*CHECKS, None]},
                evidence=PLACE,
            )
        ),
        seen=_list(_object(id=TEXT, handled_by=MAYBE, evidence=PLACE)),
    ),
}


# --- what the model reads --------------------------------------------------------------


def _code(place: dict) -> str:
    return place["source"].strip().strip("[]")


def _plain(quote: str) -> str:
    return "".join(quote.split())


class Sources:
    """The texts given to the model in one call, by their code ("file:…", "issue:…",
    "comment:…"). Each call has its own: the same comment may be whole in one and cut in
    another."""

    def __init__(self) -> None:
        self.texts: dict[str, str] = {}
        self.at: dict[str, float] = {}  # comments: when written
        self.issues: dict[str, int] = {}  # comments: the Issue they are in

    def add(self, code: str, text: str, note: str = "", at: float | None = None) -> str:
        self.texts[code] = text
        if at is not None:
            self.at[code] = at
        return f"[{code}]{' ' + note if note else ''}\n{text}\n"

    def find(self, place: dict) -> str | None:
        """Where PLACE's quote is ("docs/WORKFLOW.md:42" or a link); None when it is not."""
        code, quote = _code(place), _plain(place["quote"])
        text = self.texts.get(code)
        if text is None or len(quote) < QUOTE or quote not in _plain(text):
            return None
        kind, _, name = code.partition(":")
        if kind == "file":
            before = _before(text, quote)
            return f"{name}:{before.count(chr(10)) + 1}"
        if kind == "issue":
            return f"{workflow_config.repo_url()}/issues/{name}"
        return f"{workflow_config.repo_url()}/issues/{self.issues[code]}#issuecomment-{name}"


def _before(text: str, quote: str) -> str:
    """TEXT up to where QUOTE (no white space in it) starts."""
    places = [i for i, ch in enumerate(text) if not ch.isspace()]
    return text[: places[_plain(text).index(quote)]]


def gh_json(*args: str):
    try:
        return json.loads(call("gh", *args))
    except ValueError:
        raise Unread(f"gh {args[0]} 的輸出讀不懂") from None


def recent_comments(at: float) -> list[dict]:
    """The governance Issue's comments of the last week, oldest first."""
    n = workflow_config.get("governance_issue")
    path = f"repos/{workflow_config.repo()}/issues/{n}/comments"
    pages = gh_json(
        "api", "--paginate", "--slurp", f"{path}?since={iso(at - WEEK)}&per_page=100"
    )
    return [c for page in pages for c in page]


def longest_waits(logs: Path, at: float) -> list[int]:
    """The Issues that wait longest and were not asked about in the last four weeks."""
    records, _ = commitments.read(str(logs))
    book = commitments.Book(records)
    skip = workflow_config.get("governance_issue")
    order = sorted(book.open, key=lambda c: waited_since(c, book.added))
    asked = {
        n
        for r in weekly_rows(logs, "run")
        if at - (epoch(r["at"]) or 0) < SOLVED_AFTER
        for n in r.get("asked") or []
    }
    numbers = dict.fromkeys(c.get("issue") for c in order)
    # The same old ones every week would leave the others unasked.
    return [n for n in numbers if n and n != skip and n not in asked][:WAITING]


def weekly_rows(logs: Path, kind: str) -> list[dict]:
    return [r for r in rows_of(logs / WEEKLY) if r.get("type") == kind]


class Material:
    def __init__(self, logs: Path, at: float) -> None:
        self.logs, self.at = logs, at
        self.sources = {part: Sources() for part in SCHEMAS}
        self.waits = longest_waits(logs, at)
        self.governance = workflow_config.get("governance_issue")
        since = f"{taipei(at - SOLVED_AFTER):%Y-%m-%d}"
        repo = ("--repo", workflow_config.repo())
        self.open = {
            i["number"]: i["title"]
            for i in gh_json(
                *("issue", "list", *repo, "--state", "open", "--limit", "500"),
                *("--json", "number,title"),
            )
        }
        self.closed = {
            i["number"]: i
            for i in gh_json(
                *("issue", "list", *repo, "--state", "closed"),
                *("--search", f"closed:>={since}", "--limit", "500"),
                *("--json", "number,title,closedAt"),
            )
        }
        self.tracked = tracked(logs, at)

    def comment(self, part: str, c: dict, issue: int) -> str:
        code = f"comment:{c['id']}"
        self.sources[part].issues[code] = issue
        return self.sources[part].add(
            code,
            (c.get("body") or "")[:COMMENT_CHARS],
            f"#{issue} {c['created_at']}",
            epoch(c["created_at"]),
        )

    def waiting(self) -> str:
        repo = workflow_config.repo()
        out = []
        for n in self.waits:
            doc = gh_json(
                "issue", "view", str(n), "--repo", repo, "--json", "title,body,comments"
            )
            body = (doc.get("body") or "")[:BODY_CHARS]
            add = self.sources["waiting"].add
            out.append(add(f"issue:{n}", f"{doc['title']}\n{body}"))
            for c in doc["comments"][-COMMENTS:]:
                id_ = c["url"].rpartition("-")[2]
                row = {"id": id_, "body": c["body"], "created_at": c["createdAt"]}
                out.append(self.comment("waiting", row, n))
        records, _ = commitments.read(str(self.logs))
        for c in commitments.Book(records).open:
            if c.get("issue") in self.waits:
                reason = c.get("wait_reason") or "沒寫"
                note = f"承諾 {c['id']}（{c['at']} 寫，到期 {c.get('due') or '無'}，等待理由 {reason}）"
                out.append(f"#{c['issue']} {note}：{c['text']}\n")
        return "\n".join(out)

    def contradictions(self) -> str:
        n = self.governance
        body = gh_json(
            "issue", "view", str(n), "--repo", workflow_config.repo(), "--json", "body"
        )
        add = self.sources["contradictions"].add
        out = [add(f"issue:{n}", body["body"], "使用者決策的索引")]
        for name in RULE_DOCS:
            out.append(add(f"file:{name}", (ROOT / name).read_text("utf-8")))
        return "\n".join(out)

    def recurrences(self) -> str:
        out = ["## closed"]
        out += [f"#{n} {i['closedAt']} {i['title']}" for n, i in self.closed.items()]
        out.append("## open")
        out += [f"#{n} {title}" for n, title in self.open.items()]
        out.append("## tracked")
        out += [
            f"{t['id']} {_issue(t)} {t['text']}"
            for t in self.tracked
            if not t["solved"]
        ]
        out.append(f"## 治理單 #{self.governance} 最近一週")
        for c in recent_comments(self.at):
            # A handover's comment is the list of commitments.
            if not (c.get("body") or "").startswith("回報：統籌 session 更換"):
                out.append(self.comment("recurrences", c, self.governance))
        out.append("## 其他單最近一週的提問與決定（只有開頭）")
        for e in rows_of(self.logs / "events.jsonl"):
            m = re.fullmatch(r"comment:(\d+)", str(e.get("id")))
            ref = str(e.get("ref"))[1:]
            told = str(e.get("summary")).startswith(("提問：", "決定："))
            if (
                m
                and told
                and ref.isdigit()
                and int(ref) != self.governance
                and e.get("at")
            ):
                if self.at - WEEK <= (epoch(e["at"]) or 0) <= self.at:
                    c = {"id": m[1], "body": e["summary"], "created_at": e["at"]}
                    out.append(self.comment("recurrences", c, int(ref)))
        return "\n".join(out)


def _issue(t: dict) -> str:
    return f"#{t['issue']}" if t["issue"] else NO_ISSUE


def tracked(logs: Path, at: float) -> list[dict]:
    """The complaints, each with ``last`` (when last seen) and ``solved``."""
    rows = rows_of(logs / TRACKED)
    over: dict[str, float] = {}
    for h in history(logs):
        for r in h.get("results") or []:
            if r.get("state") == "over":
                over[r["check"]] = max(over.get(r["check"], 0), epoch(h["at"]) or 0)
    out = {}
    for r in rows:
        if r.get("type") == "add":
            out[r["id"]] = {
                **r,
                "last": max(epoch(r["at"]) or 0, over.get(r["check"], 0)),
            }
        elif r.get("type") == "seen" and r.get("id") in out:
            out[r["id"]]["last"] = max(out[r["id"]]["last"], epoch(r["at"]) or 0)
    for t in out.values():
        t["solved"] = at - t["last"] >= SOLVED_AFTER
    return list(out.values())


# --- the model ---------------------------------------------------------------------------


# What a call used, of the CLI's modelUsage (it also has limits, prices and breakdowns).
USED = (
    "inputTokens",
    "cacheReadInputTokens",
    "cacheCreationInputTokens",
    "outputTokens",
)


def _agent():
    """The provider module of the worker, by its path (its package wants its deps)."""
    path = ROOT / "backend" / "worker" / "agent_provider.py"
    spec = importlib.util.spec_from_file_location("agent_provider", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _environment() -> dict[str, str]:
    """As worker.news_llm.child_env: no variable of a parent session, no API key."""
    keep = "CLAUDE_CODE_OAUTH_TOKEN"
    drop = (
        "CLAUDECODE",
        "CLAUDE_PID",
        "CLAUDE_EFFORT",
        "OPENAI_API_KEY",
        "CODEX_API_KEY",
    )
    return {
        k: v
        for k, v in os.environ.items()
        if k == keep or not (k in drop or k.startswith(("CLAUDE_CODE_", "ANTHROPIC_")))
    }


def prompt(part: str, material: str) -> str:
    sections = re.split(r"^# (\w+)\n", PROMPTS.read_text("utf-8"), flags=re.M)
    texts = dict(zip(sections[1::2], sections[2::2]))
    return f"{texts['common']}\n{texts[part]}\n<資料>\n{material}\n</資料>\n"


def ask(part: str, material: str) -> tuple[dict, dict]:
    """(the answer, {model: tokens}); Unread when there is none."""
    agent = _agent()
    codex = agent.PROVIDER == "codex"
    program = shutil.which(os.environ.get(agent.cli_env()) or agent.PROVIDER)
    if program is None:
        raise Unread(f"PATH 上找不到 {agent.PROVIDER}")
    schema = SCHEMAS[part]
    with tempfile.TemporaryDirectory(prefix="process-health-") as cwd:
        if codex:
            args = agent.codex_args(ROLE, schema)
            file = Path(cwd) / "schema.json"
            index = args.index("--output-schema") + 1
            file.write_text(args[index], encoding="utf-8")
            args[index] = str(file)
        else:
            args = [
                "-p",
                "--no-session-persistence",
                "--model",
                ROLE,
                "--effort",
                EFFORT,
            ]
            args += ["--output-format", "json", "--json-schema", json.dumps(schema)]
            args += ["--tools", "", "--setting-sources", "", "--strict-mcp-config"]
        try:
            done = subprocess.run(
                [program, *args],
                input=prompt(part, material).encode("utf-8"),
                capture_output=True,
                cwd=cwd,
                env=_environment(),
                timeout=CALL_SECONDS,
            )
        except subprocess.TimeoutExpired:
            raise Unread(f"{part} 的模型呼叫逾時（{CALL_SECONDS} 秒）") from None
    out = done.stdout.decode("utf-8", "replace")
    try:
        if codex and done.returncode == 0:
            model = args[args.index("--model") + 1] if "--model" in args else None
            out = agent.codex_output(out, model)
        doc = json.loads(out)
        if done.returncode or doc.get("is_error"):
            raise ValueError(str(doc.get("result"))[:200])
        answer = doc["structured_output"]
        usage = {
            name: {k: v for k, v in u.items() if k in USED}
            for name, u in (doc.get("modelUsage") or {}).items()
        }
        if set(answer) != set(schema["properties"]):
            raise ValueError("缺欄位")
    except (ValueError, KeyError, TypeError, AttributeError) as e:
        tail = done.stderr.decode("utf-8", "replace").strip()[-200:]
        raise Unread(
            f"{part} 的模型呼叫失敗（exit {done.returncode}）：{e} {tail}"
        ) from None
    return answer, usage


# --- what stands of the answers --------------------------------------------------------


def judge(m: Material, answers: dict) -> tuple[dict, list[str]]:
    """The conclusions whose evidence is there, each place as ``where``; and the dropped."""
    dropped: list[str] = []
    good: dict[str, list[dict]] = {}

    def keep(part: str, row: dict, name: str, why: str) -> None:
        if why:
            dropped.append(f"{part}：{name}（{why}）")
        else:
            good.setdefault(part, []).append(row)

    lost = "引文對不上"
    find = m.sources["waiting"].find
    for r in answers["waiting"]["waiting"]:
        r["where"] = find(r["evidence"])
        why = "" if r["where"] else lost
        if r["issue"] not in m.waits:
            why = "不在問的單裡"
        keep("waiting", r, f"#{r['issue']}", why)
    find = m.sources["contradictions"].find
    for r in answers["contradictions"]["contradictions"]:
        r["where"], r["and"] = find(r["first"]), find(r["second"])
        (a, x), (b, y) = ((_code(r[k]), _plain(r[k]["quote"])) for k in PAIR)
        why = "" if r["where"] and r["and"] else lost
        if not why and a == b and (x in y or y in x):
            why = "兩處是同一句"
        keep("contradictions", r, r["topic"], why)
    s, rec = m.sources["recurrences"], answers["recurrences"]
    for part in ("recurrences", "complaints", "seen"):
        for r in rec[part]:
            r["where"], r["at"] = s.find(r["evidence"]), s.at.get(_code(r["evidence"]))
    for r in rec["recurrences"]:
        closed = m.closed.get(r["issue"])
        why = "" if r["where"] else lost
        if closed is None:
            why = "不是最近關閉的單"
        elif not why and (r["at"] or 0) <= (epoch(closed["closedAt"]) or 0):
            why = "證據不是關閉之後的留言"
        keep("recurrences", r, f"#{r['issue']}", why)
    for r in rec["complaints"]:
        if r["issue"] not in m.open and r["issue"] not in m.closed:
            r["issue"] = None  # a number the model made up, or of long ago
        keep("complaints", r, r["text"], "" if r["where"] else lost)
    last = {t["id"]: t["last"] for t in m.tracked}
    for r in rec["seen"]:
        why = "" if r["where"] else lost
        if r["id"] not in last:
            why = "沒有這個 id"
        elif not why and (r["at"] or 0) <= last[r["id"]]:
            why = "證據不是上次之後的留言"
        keep("seen", r, r["id"], why)
    return good, dropped


# --- Issues ------------------------------------------------------------------------------


class Issues:
    """Opens and reopens, within the cap; with DRY_RUN says what it would do."""

    def __init__(self, logs: Path, at: float, cap: int, dry_run: bool) -> None:
        self.logs, self.at, self.cap, self.dry_run = logs, at, cap, dry_run
        self.repo = workflow_config.repo()
        rows = weekly_rows(logs, "issue")
        # key -> {number: state}. The search finds a new Issue only after a while, so those
        # written down here are asked for one by one.
        self.known: dict[str, dict[int, str]] = {}
        new = {
            r["number"]
            for r in rows
            if r["action"] == "opened" and at - (epoch(r["at"]) or 0) < WEEK
        }
        listed = gh_json(
            *("issue", "list", "--repo", self.repo, "--state", "all", "--limit", "500"),
            *(
                "--search",
                '"process-health" in:body',
                "--json",
                "number,state,body,createdAt",
            ),
        )
        for i in listed:
            for key in MARKED.findall(i["body"] or ""):
                self.known.setdefault(key, {})[i["number"]] = i["state"]
                if at - (epoch(i["createdAt"]) or 0) < WEEK:
                    new.add(i["number"])
        seen = {n for numbers in self.known.values() for n in numbers}
        for r in rows:
            if r["action"] == "opened" and r["number"] not in seen:
                self.known.setdefault(r["key"], {})[r["number"]] = self.state(
                    r["number"]
                )
        self.opened = len(new)

    def state(self, number: int) -> str:
        return self.view(number)["state"]

    def view(self, number: int) -> dict:
        fields = ("--json", "state,closedAt")
        return gh_json("issue", "view", str(number), "--repo", self.repo, *fields)

    def write(self, key: str, number: int, action: str) -> None:
        row = {"type": "issue", "key": key, "number": number, "action": action}
        append(self.logs / WEEKLY, {**row, "at": iso(self.at)})

    def reopen(
        self, number: int, key: str, text: str, seen: float | None = None
    ) -> str:
        """SEEN: when the problem was seen; not after the closing, it shows nothing."""
        now_ = self.view(number)
        if now_["state"] == "OPEN":
            return f"#{number} 還開著，不動"
        if seen is not None and seen <= (epoch(now_["closedAt"]) or 0):
            return f"#{number} 是在那之後才關的，不重開"
        body = quiet(f"回報：流程健檢重開本單\n\n{text}\n")
        if why := refused(body):
            return f"沒有重開 #{number}：{why}"
        if self.dry_run:
            return f"會重開 #{number}"
        # The comment first: an Issue opened again without a word says nothing.
        script = Path(__file__).with_name("comment.sh")
        with written(body) as file:
            args = (str(number), "--body-file", file, "--python", sys.executable)
            call("bash", script.as_posix(), *args)
        call("gh", "issue", "reopen", str(number), "--repo", self.repo)
        self.write(key, number, "reopened")
        return f"已重開 #{number}"

    def open(self, keys: list[str], title: str, text: str) -> str:
        """One new Issue for KEYS, none of which has one."""
        if self.opened >= self.cap:
            return f"沒開單：7 天內已開 {self.opened} 張，上限 {self.cap}"
        title = quiet(f"[候選] 流程健檢：{title}")
        marks = "\n".join(MARK.format(k) for k in keys)
        note = "由每週流程健檢自動開（#1762），結論由模型判斷，動工前先核對。"
        body = quiet(f"{text}\n\n{note}\n\n{marks}\n")
        if why := refused(f"{title}\n{body}"):
            return f"沒開單：{why}"
        self.opened += 1
        if self.dry_run:
            return "會開新單"
        with written(body) as file:
            args = ("--repo", self.repo, "--title", title, "--body-file", file)
            url = call("gh", "issue", "create", *args).strip()
        number = int(url.rpartition("/")[2])
        for key in keys:
            self.write(key, number, "opened")
        return f"已開 #{number}"


def quiet(text: str) -> str:
    """TEXT with every @name apart, so that nobody is notified."""
    return re.sub(r"@(?=\w)", "@ ", text)


def refused(text: str) -> str:
    """Why TEXT may not go to GitHub, by the check comment.sh runs; "" when it may."""
    try:
        found = outbound.scan(text, "comment")
    except outbound.CheckError as e:
        raise Unread(f"出站內容檢查跑不了：{e}") from None
    return (
        "出站內容檢查擋下，" + "；".join(c.REFUSAL["comment"] for c, _ in found)
        if found
        else ""
    )


@contextmanager
def written(text: str):
    with tempfile.TemporaryDirectory(prefix="process-health-") as folder:
        path = Path(folder) / "body.md"
        path.write_text(text, encoding="utf-8", newline="\n")
        yield str(path)


def pair_key(row: dict) -> str:
    """The same two sentences are the same problem, whatever the model calls it."""
    places = sorted((_code(row[k]), _plain(row[k]["quote"])) for k in PAIR)
    digest = hashlib.sha256("\n".join(q for _, q in places).encode("utf-8"))
    return f"docs:{'+'.join(code for code, _ in places)}:{digest.hexdigest()[:12]}"


def act(m: Material, good: dict, issues: Issues) -> None:
    """Sets ``did`` of the conclusions."""

    def again(r: dict, number: int, text: str) -> str:
        other = r["handled_by"]
        if other in m.open and other != number:
            return f"由 #{other} 處理"
        text += f"\n\n看這裡：{r['where']}"
        return issues.reopen(number, f"issue:{number}", text, r["at"])

    for r in good.get("recurrences", []):
        r["did"] = again(r, r["issue"], f"問題又發生：{r['what']}")
    ids = [int(t["id"][1:]) for t in m.tracked]
    for r in good.get("complaints", []):
        ids.append(max(ids, default=0) + 1)
        r["id"] = f"u{ids[-1]}"
        r["did"] = f"由 #{r['issue']} 處理" if r["issue"] else NO_ISSUE
        if not issues.dry_run:
            row = {k: r[k] for k in ("id", "text", "issue", "check")}
            row = {"type": "add", **row, "url": r["where"], "at": iso(m.at)}
            append(m.logs / TRACKED, row)
    for r in good.get("seen", []):
        t = next(t for t in m.tracked if t["id"] == r["id"])
        text = f"又發生：{t['text']}"
        r["did"] = again(r, t["issue"], text) if t["issue"] else NO_ISSUE
        if not issues.dry_run:
            row = {"type": "seen", "id": r["id"], "url": r["where"], "at": iso(m.at)}
            append(m.logs / TRACKED, row)
    disagree(good.get("contradictions", []), issues)


def disagree(rows: list[dict], issues: Issues) -> None:
    """The contradictions no Issue is for go into one; an Issue closed with some of them
    still there is opened again, once."""
    new: dict[str, list[dict]] = {}
    closed: dict[int, list[dict]] = {}
    for r in rows:
        key = pair_key(r)
        numbers = issues.known.get(key, {})
        still = [n for n, state in numbers.items() if state == "OPEN"]
        if still:
            r["did"] = f"已有 #{still[0]}，不重開"
        elif numbers:
            closed.setdefault(max(numbers), []).append(r)
        else:
            new.setdefault(key, []).append(r)
    for number, again in closed.items():
        did = issues.reopen(number, pair_key(again[0]), _pairs(again))
        for r in again:
            r["did"] = did
    if new:
        found = [r for same in new.values() for r in same]
        title = (
            f"規則互相矛盾 {len(new)} 條" if len(new) > 1 else found[0]["topic"][:60]
        )
        did = issues.open(list(new), title, _pairs(found))
        for r in found:
            r["did"] = did


def _pairs(rows: list[dict]) -> str:
    return "以下的規則不能同時遵守：\n\n" + "\n\n".join(
        f"{n}. {r['topic']}\n   - {r['where']}：「{r['first']['quote']}」\n"
        f"   - {r['and']}：「{r['second']['quote']}」\n"
        f"   - 哪句對：{r['right']}\n   - 怎麼改：{r['fix']}"
        for n, r in enumerate(rows, 1)
    )


# --- the report --------------------------------------------------------------------------


def idle(logs: Path, at: float) -> list[str]:
    """What found nothing for SOLVED_AFTER: daily checks, and parts of this one."""
    rows = [(epoch(h.get("at")) or at, h) for h in history(logs)]
    out = []
    if rows and at - rows[0][0] >= SOLVED_AFTER:
        recent = [h for t, h in rows if at - t < SOLVED_AFTER]
        results = [r for h in recent for r in h.get("results") or []]
        ran = {r["check"] for r in results}
        # Unread is not idle: whether it would have found something is not known.
        out = [
            c
            for c in CHECKS
            if c in ran - {r["check"] for r in results if r["state"] != "ok"}
        ]
    runs = weekly_rows(logs, "run")
    if runs and at - (epoch(runs[0]["at"]) or at) >= SOLVED_AFTER - DAY:
        recent = [r for r in runs if at - (epoch(r["at"]) or 0) <= SOLVED_AFTER]
        out += [
            f"每週的 {p}" for p in SCHEMAS if not any(r["found"].get(p) for r in recent)
        ]
    return out


def report(m: Material, good: dict, dropped: list[str], usage: dict) -> str:
    out = [f"# 每週流程健檢 {taipei(m.at):%Y-%m-%d}"]

    def section(title: str, rows: list[str]) -> None:
        out.append(f"\n## {title}\n")
        out.extend(rows or ["沒有"])

    section(
        "等最久的單",
        [
            f"- #{r['issue']} {'**現在就能做**' if r['can_do_now'] else '要等'}："
            f"{r['why'].rstrip('。')}。{r['how'].rstrip('。')}（{r['where']}）"
            for r in good.get("waiting", [])
        ],
    )
    section(
        "互相矛盾的規則",
        [
            f"- {r['topic']}：「{r['first']['quote']}」（{r['where']}）和"
            f"「{r['second']['quote']}」（{r['and']}）。{r['right'].rstrip('。')}。"
            f"改法：{r['fix'].rstrip('。')}（{r['did']}）"
            for r in good.get("contradictions", [])
        ],
    )
    section(
        "修好又復發",
        [
            f"- #{r['issue']}：{r['what']}（{r['where']}；{r['did']}）"
            for r in good.get("recurrences", [])
        ],
    )
    rows = [
        f"- 新：{r['text']}（{r['where']}；{r['did']}）"
        for r in good.get("complaints", [])
    ]
    seen = {r["id"]: r for r in good.get("seen", [])}
    for t in m.tracked:
        days = int((m.at - t["last"]) // DAY)
        state = "已解決" if t["solved"] else f"{days} 天沒再發生"
        if t["id"] in seen:
            state = f"又發生：{seen[t['id']]['where']}；{seen[t['id']]['did']}"
        rows.append(f"- {t['id']} {t['text']}（{_issue(t)}）：{state}")
    section("使用者抱怨過的事", rows)
    section(
        "連續 4 週沒抓到東西，可以拿掉的檢查", [f"- {x}" for x in idle(m.logs, m.at)]
    )
    section(f"丟掉的結論：{len(dropped)} 件", [f"- {x}" for x in dropped])
    tokens = "；".join(
        f"{name} " + "、".join(f"{k} {v}" for k, v in u.items())
        for name, u in usage.items()
    )
    out.append(f"\n模型：{tokens}；提示版本 {PROMPT_VERSION}")
    return "\n".join(out)


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", newline="\n")
    parser = argparse.ArgumentParser(prog="process_health_weekly.py")
    parser.add_argument("logs", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    at = now()
    try:
        m = Material(args.logs, at)
        materials = {part: getattr(m, part)() for part in SCHEMAS}
        with ThreadPoolExecutor(len(SCHEMAS)) as pool:
            jobs = {p: pool.submit(ask, p, text) for p, text in materials.items()}
        answers, usage = {}, {}
        for part, job in jobs.items():
            answers[part], used = job.result()
            for name, tokens in used.items():
                total = usage.setdefault(name, {})
                for k, v in tokens.items():
                    total[k] = total.get(k, 0) + v
        said = json.dumps(answers, ensure_ascii=False, indent=1)
        good, dropped = judge(m, answers)
        cap = workflow_config.get("process_health")["weekly_issues"]
        issues = Issues(args.logs, at, cap, args.dry_run)
        act(m, good, issues)
        text = report(m, good, dropped, usage)
        if not args.dry_run:
            # The answers too: what was made of them can be done again without the model.
            name = f"process-health-weekly-{taipei(at):%Y-%m-%d-%H%M}.md"
            whole = f"{text}\n\n## 模型的回答\n\n```json\n{said}\n```\n"
            (args.logs / name).write_text(whole, encoding="utf-8")
            found = {
                "waiting": sum(r["can_do_now"] for r in good.get("waiting", [])),
                "contradictions": len(good.get("contradictions", [])),
                "recurrences": sum(
                    len(good.get(p, [])) for p in ("recurrences", "complaints", "seen")
                ),
            }
            asked = [r["issue"] for r in good.get("waiting", [])]
            row = {"type": "run", "at": iso(at), "model": sorted(usage)}
            row |= {"prompt_version": PROMPT_VERSION, "usage": usage, "asked": asked}
            append(args.logs / WEEKLY, {**row, "found": found, "dropped": len(dropped)})
        print(text)
    except (Unread, OSError, KeyError, TypeError, ValueError) as e:
        print(f"每週流程健檢沒做完：{type(e).__name__}：{e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
