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
  - a contradiction, or a complaint no Issue is for, is one new Issue. At most ``weekly_issues``
    (workflow.json process_health) in 7 days, however often this runs;
  - each has a key in a hidden mark of the Issue's body. An open Issue with the key: nothing
    new. A closed one: it is opened again;
  - a recurrence opens the original Issue again, with the place it was seen;
  - an Issue that could be done now is only printed.
Nothing else is changed: no rule, no code, no merge. With --dry-run nothing at all.

A complaint is followed in <LOGS>/process-health-tracked.jsonl: {"type": "add", "id", "text",
"issue", "check", "url", "at"} and {"type": "seen", "id", "url", "at"}. It is solved after
SOLVED_AFTER without a comment, or a daily check, that saw it again. A daily check with no
result over its limit for that long, and a part of this one with no conclusion in as long, is
named for removal: the coordinator removes it.

A run appends to <LOGS>/process-health-weekly.jsonl {"type": "issue", "key", "number",
"action", "at"} for each Issue as it is opened, and {"type": "run", "at", "model",
"prompt_version", "usage", "asked", "found", "dropped"} at its end. One call that fails, or GitHub not
read: nothing is opened, no run is written, exit 2.
gh calls: 5 reads and more only for pages, then 2 for each Issue.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import commitments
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
    json_lines,
    now,
    taipei,
    waited_since,
)

ROOT = Path(__file__).resolve().parents[2]
PROMPT_VERSION = "process_health_v1"
PROMPTS = Path(__file__).with_name("prompts") / f"{PROMPT_VERSION}.md"
ROLE, EFFORT = "opus", "medium"
CALL_SECONDS = 900
TRACKED = "process-health-tracked.jsonl"
SOLVED_AFTER = 28 * DAY
WEEK = 7 * DAY
WAITING = 5  # the Issues asked about
COMMENTS = 12  # the newest of each of them
BODY_CHARS, COMMENT_CHARS = 5000, 1200
QUOTE = 8  # a shorter quote proves nothing
RULE_DOCS = (
    "AGENTS.md",
    "docs/COORDINATOR.md",
    "docs/WORKFLOW.md",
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
        recurrences=_list(_object(issue=NUMBER, what=TEXT, evidence=PLACE)),
        complaints=_list(
            _object(
                text=TEXT,
                issue={"type": ["integer", "null"]},
                check={"type": ["string", "null"], "enum": [*CHECKS, None]},
                evidence=PLACE,
            )
        ),
        seen=_list(_object(id=TEXT, evidence=PLACE)),
    ),
}


# --- what the model reads --------------------------------------------------------------


class Sources:
    """The texts given to the model by their code ("file:…", "issue:…", "comment:…")."""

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
        code, quote = (
            place["source"].strip().strip("[]"),
            "".join(place["quote"].split()),
        )
        text = self.texts.get(code)
        if text is None or len(quote) < QUOTE or quote not in "".join(text.split()):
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
    return text[: places["".join(text.split()).index(quote)]]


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
    path = logs / WEEKLY
    rows = json_lines(path.read_text("utf-8")) if path.is_file() else []
    return [r for r in rows if r.get("type") == kind]


class Material:
    def __init__(self, logs: Path, at: float) -> None:
        self.logs, self.at = logs, at
        self.sources = Sources()
        self.waits = longest_waits(logs, at)
        self.governance = workflow_config.get("governance_issue")
        since = f"{taipei(at - SOLVED_AFTER):%Y-%m-%d}"
        self.closed = {
            i["number"]: i
            for i in gh_json(
                *(
                    "issue",
                    "list",
                    "--repo",
                    workflow_config.repo(),
                    "--state",
                    "closed",
                ),
                *("--search", f"closed:>={since}", "--limit", "500"),
                *("--json", "number,title,closedAt"),
            )
        }
        self.tracked = tracked(logs, at)

    def comment(self, c: dict, issue: int) -> str:
        code = f"comment:{c['id']}"
        self.sources.issues[code] = issue
        return self.sources.add(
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
            out.append(self.sources.add(f"issue:{n}", f"{doc['title']}\n{body}"))
            for c in doc["comments"][-COMMENTS:]:
                id_ = c["url"].rpartition("-")[2]
                out.append(
                    self.comment(
                        {"id": id_, "body": c["body"], "created_at": c["createdAt"]}, n
                    )
                )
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
        out = [self.sources.add(f"issue:{n}", body["body"], "使用者決策的索引")]
        for name in RULE_DOCS:
            out.append(
                self.sources.add(f"file:{name}", (ROOT / name).read_text("utf-8"))
            )
        return "\n".join(out)

    def recurrences(self) -> str:
        out = ["## closed"]
        out += [f"#{n} {i['closedAt']} {i['title']}" for n, i in self.closed.items()]
        out.append("## tracked")
        out += [
            f"{t['id']} #{t['issue']} {t['text']}"
            for t in self.tracked
            if not t["solved"]
        ]
        out.append(f"## 治理單 #{self.governance} 最近一週")
        for c in recent_comments(self.at):
            # A handover's comment is the list of commitments.
            if not (c.get("body") or "").startswith("回報：統籌 session 更換"):
                out.append(self.comment(c, self.governance))
        out.append("## 其他單最近一週的提問與決定（只有開頭）")
        events = self.logs / "events.jsonl"
        for e in json_lines(events.read_text("utf-8")):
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
                    out.append(self.comment(c, int(ref)))
        return "\n".join(out)


def tracked(logs: Path, at: float) -> list[dict]:
    """The complaints, each with ``last`` (when last seen) and ``solved``."""
    path = logs / TRACKED
    rows = json_lines(path.read_text("utf-8")) if path.is_file() else []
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
    find, dropped = m.sources.find, []
    good: dict[str, list[dict]] = {}

    def keep(part: str, row: dict, name: str, why: str = "") -> None:
        if why:
            dropped.append(f"{part}：{name}（{why}）")
        else:
            good.setdefault(part, []).append(row)

    lost = "引文對不上"
    for r in answers["waiting"]["waiting"]:
        r["where"] = find(r["evidence"])
        why = (
            "不在問的單裡" if r["issue"] not in m.waits else "" if r["where"] else lost
        )
        keep("waiting", r, f"#{r['issue']}", why)
    for r in answers["contradictions"]["contradictions"]:
        r["where"], r["and"] = find(r["first"]), find(r["second"])
        same = r["where"] == r["and"]
        why = lost if not (r["where"] and r["and"]) else "兩處是同一句" if same else ""
        keep("contradictions", r, r["topic"], why)
    rec = answers["recurrences"]
    for r in rec["recurrences"]:
        r["where"] = find(r["evidence"])
        closed = m.closed.get(r["issue"])
        seen = m.sources.at.get(r["evidence"]["source"].strip().strip("[]"))
        why = "" if r["where"] else lost
        if closed is None:
            why = "不是最近關閉的單"
        elif not why and (seen is None or seen <= (epoch(closed["closedAt"]) or 0)):
            why = "證據不是關閉之後的留言"
        keep("recurrences", r, f"#{r['issue']}", why)
    for r in rec["complaints"]:
        r["where"] = find(r["evidence"])
        keep("complaints", r, r["text"], "" if r["where"] else lost)
    known = {t["id"] for t in m.tracked}
    for r in rec["seen"]:
        r["where"] = find(r["evidence"])
        why = "沒有這個 id" if r["id"] not in known else "" if r["where"] else lost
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
        return gh_json(
            "issue", "view", str(number), "--repo", self.repo, "--json", "state"
        )["state"]

    def write(self, key: str, number: int, action: str) -> None:
        row = {
            "type": "issue",
            "key": key,
            "number": number,
            "action": action,
            "at": iso(self.at),
        }
        append(self.logs / WEEKLY, row)

    def body(self, *args: str, body: str) -> str:
        with tempfile.NamedTemporaryFile(
            "w", suffix=".md", encoding="utf-8", delete=False
        ) as f:
            f.write(body)
        try:
            return call("gh", *args, "--repo", self.repo, "--body-file", f.name)
        finally:
            os.unlink(f.name)

    def reopen(self, number: int, key: str, text: str) -> str:
        if self.state(number) == "OPEN":
            return f"#{number} 還開著，不動"
        if self.dry_run:
            return f"會重開 #{number}"
        call("gh", "issue", "reopen", str(number), "--repo", self.repo)
        self.write(key, number, "reopened")
        self.body(
            "issue", "comment", str(number), body=f"回報：流程健檢重開本單\n\n{text}\n"
        )
        return f"已重開 #{number}"

    def open(self, key: str, title: str, text: str) -> str:
        numbers = self.known.get(key, {})
        still = [n for n, state in numbers.items() if state == "OPEN"]
        if still:
            return f"已有 #{still[0]}，不重開"
        if numbers:
            return self.reopen(max(numbers), key, text)
        if self.opened >= self.cap:
            return f"沒開單：7 天內已開 {self.opened} 張，上限 {self.cap}"
        self.opened += 1
        if self.dry_run:
            self.known[key] = {0: "OPEN"}
            return "會開新單"
        url = self.body(
            *("issue", "create", "--title", f"[候選] 流程健檢：{title}"),
            body=f"{text}\n\n由每週流程健檢自動開（#1762），結論由模型判斷，動工前先核對。\n\n{MARK.format(key)}\n",
        ).strip()
        number = int(url.rpartition("/")[2])
        self.known[key] = {number: "OPEN"}
        self.write(key, number, "opened")
        return f"已開 #{number}"


def docs_key(row: dict) -> str:
    """The same two texts are the same problem, whatever the model calls it."""
    names = sorted({row[k]["source"].strip().strip("[]") for k in ("first", "second")})
    return "docs:" + "+".join(names)


def act(m: Material, good: dict, issues: Issues) -> None:
    """Sets ``did`` of the conclusions; complaints before contradictions, as the cap is
    for both."""
    path = m.logs / TRACKED
    for r in good.get("recurrences", []):
        key = f"issue:{r['issue']}"
        r["did"] = issues.reopen(
            r["issue"], key, f"問題又發生：{r['what']}\n\n看這裡：{r['where']}"
        )
    ids = [int(t["id"][1:]) for t in m.tracked]
    for r in good.get("complaints", []):
        ids.append(max(ids, default=0) + 1)
        r["id"] = f"u{ids[-1]}"
        if r["issue"] is None:
            # The comment it was made in: one Issue for it, whatever words a rerun uses.
            key = (
                "complaint:"
                + r["evidence"]["source"].strip().strip("[]").partition(":")[2]
            )
            r["did"] = issues.open(
                key, r["text"][:60], f"使用者指出：{r['text']}\n\n出處：{r['where']}"
            )
            if found := re.search(r"#(\d+)", r["did"]):
                r["issue"] = int(found[1])
        else:
            r["did"] = f"由 #{r['issue']} 處理"
        if not issues.dry_run:
            row = {k: r[k] for k in ("id", "text", "issue", "check")}
            append(path, {"type": "add", **row, "url": r["where"], "at": iso(m.at)})
    for r in good.get("seen", []):
        t = next(t for t in m.tracked if t["id"] == r["id"])
        r["did"] = "記一次又發生"
        if isinstance(t["issue"], int):
            key = f"issue:{t['issue']}"
            r["did"] += "；" + issues.reopen(
                t["issue"], key, f"又發生：{t['text']}\n\n看這裡：{r['where']}"
            )
        if not issues.dry_run:
            append(
                path,
                {"type": "seen", "id": r["id"], "url": r["where"], "at": iso(m.at)},
            )
    for r in good.get("contradictions", []):
        text = (
            f"兩處規則不能同時遵守：\n\n- `{r['where']}`：「{r['first']['quote']}」\n"
            f"- `{r['and']}`：「{r['second']['quote']}」\n\n哪句對：{r['right']}\n\n怎麼改：{r['fix']}"
        )
        r["did"] = issues.open(docs_key(r), r["topic"][:60], text)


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
        rows.append(f"- {t['id']} {t['text']}（#{t['issue']}）：{state}")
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
        good, dropped = judge(m, answers)
        cap = workflow_config.get("process_health")["weekly_issues"]
        issues = Issues(args.logs, at, cap, args.dry_run)
        act(m, good, issues)
        if not args.dry_run:
            found = {
                "waiting": sum(r["can_do_now"] for r in good.get("waiting", [])),
                "contradictions": len(good.get("contradictions", [])),
                "recurrences": sum(
                    len(good.get(p, [])) for p in ("recurrences", "complaints", "seen")
                ),
            }
            row = {"type": "run", "at": iso(at), "model": sorted(usage)}
            row |= {"prompt_version": PROMPT_VERSION, "usage": usage, "asked": m.waits}
            append(args.logs / WEEKLY, {**row, "found": found, "dropped": len(dropped)})
        print(report(m, good, dropped, usage))
    except (Unread, OSError, KeyError, TypeError, ValueError) as e:
        print(f"每週流程健檢沒做完：{type(e).__name__}：{e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
