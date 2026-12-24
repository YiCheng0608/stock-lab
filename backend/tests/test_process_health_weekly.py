"""The weekly process check (#1762): tools/ops/process_health_weekly.py. What the model says is
given here, and gh is a fake that keeps its Issues; no Issue is opened anywhere real."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_process_health import AT, OPS, ago

sys.path.insert(0, str(OPS))
import process_health as daily  # noqa: E402
import process_health_weekly as tool  # noqa: E402

DAY = 86400
CALL = daily.call
WAY = "合併之後由統籌部署，不必再問使用者"
ASK = "部署一律先問使用者同意才能動手"
CAME_BACK = "提問：分頁又一次開出五個，舊統籌都回來了"
COMPLAINT = "決定：使用者說 CI 太慢，一次要等十五分鐘"


class GitHub:
    def __init__(self) -> None:
        self.issues: dict[int, dict] = {}
        self.writes: list[tuple] = []
        self.fail = self.comments_fail = False
        self.search_finds = True

    def add(
        self, number: int, state: str, body: str = "", created: str = "", closed=None
    ):
        self.issues[number] = {
            "number": number,
            "title": f"第 {number} 張",
            "state": state,
            "body": body,
            "createdAt": created or ago(24 * 60),
            "closedAt": closed,
            "comments": [],
        }

    def call(self, *args: str, **env: str) -> str:
        if args[0] == "bash":  # comment.sh NUMBER --body-file FILE --python EXE
            assert Path(args[1]).name == "comment.sh" and args[3] == "--body-file"
            if self.comments_fail:
                raise daily.Unread("bash comment.sh 失敗（exit 1）")
            self.writes.append(("comment", args[2]))
            self.issues[int(args[2])]["comments"].append(
                Path(args[4]).read_text("utf-8")
            )
            return "url\n"
        assert args[0] == "gh"
        if self.fail:
            raise daily.Unread("gh issue 失敗（exit 1）")
        if args[1] == "api":
            assert "--slurp" in args
            return json.dumps([self.comments])
        what = args[2]
        if what == "list" and args[args.index("--state") + 1] == "open":
            rows = [i for i in self.issues.values() if i["state"] == "OPEN"]
            return json.dumps(rows)
        if what == "list":
            search = args[args.index("--search") + 1]
            if "closed:>=" in search:
                return json.dumps([i for i in self.issues.values() if i["closedAt"]])
            found = [i for i in self.issues.values() if "process-health:" in i["body"]]
            return json.dumps(found if self.search_finds else [])
        if what == "view":
            return json.dumps(self.issues[int(args[3])])
        self.writes.append(args[2:])
        if what == "reopen":
            self.issues[int(args[3])]["state"] = "OPEN"
            return ""
        assert what == "create"
        body = Path(args[args.index("--body-file") + 1]).read_text("utf-8")
        number = max(self.issues, default=0) + 1
        self.add(number, "OPEN", body, created=ago(0))
        self.issues[number]["title"] = args[args.index("--title") + 1]
        return f"https://github.com/o/r/issues/{number}\n"

    comments = [
        {"id": 11, "body": CAME_BACK, "created_at": ago(3)},
        {"id": 12, "body": COMPLAINT, "created_at": ago(5)},
        {
            "id": 13,
            "body": "回報：統籌 session 更換：很長的承諾清單",
            "created_at": ago(5),
        },
    ]

    def did(self, what: str) -> list[tuple]:
        return [w for w in self.writes if w[0] == what]


class Week:
    def __init__(self, root: Path, monkeypatch, capsys) -> None:
        self.logs = root / "logs"
        self.logs.mkdir()
        self.root, self.monkeypatch, self.capsys = root, monkeypatch, capsys
        self.gh = GitHub()
        self.gh.add(1, "OPEN", f"決策索引：{WAY}")
        self.gh.add(50, "OPEN", "等一週的自然流量再驗收")
        self.gh.add(60, "CLOSED", "分頁不再一次開很多", closed=ago(48))
        for name in tool.RULE_DOCS:
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(f"# {name}\n", encoding="utf-8")
        (root / "AGENTS.md").write_text(f"# 規則\n\n{ASK}。\n", encoding="utf-8")
        (root / "docs" / "WORKFLOW.md").write_text(f"{WAY}。\n", encoding="utf-8")
        self.add(
            "commitments.jsonl",
            type="add",
            id="c1",
            issue=50,
            due=None,
            at=ago(90),
            text="讀流量",
        )
        self.add(
            "events.jsonl",
            id="comment:99",
            ref="#77",
            at=ago(4),
            summary="提問：磁碟又不夠了，副本做不了",
        )
        self.answers = {
            "waiting": {"waiting": []},
            "contradictions": {"contradictions": []},
            "recurrences": {"recurrences": [], "complaints": [], "seen": []},
        }
        monkeypatch.setattr(tool, "ROOT", root)
        for module in (daily, tool):
            monkeypatch.setattr(module, "call", self.gh.call)
        monkeypatch.setattr(tool, "ask", self.ask)
        self.asked: dict[str, str] = {}

    def add(self, name: str, **row) -> None:
        daily.append(self.logs / name, row)

    def ask(self, part: str, material: str):
        self.asked[part] = material
        return self.answers[part], {"opus-x": {"inputTokens": 10}}

    def run(self, *args: str, days: float = 0, code: int = 0) -> str:
        self.monkeypatch.setenv("PROCESS_HEALTH_NOW", str(AT + days * DAY))
        assert tool.main([str(self.logs), *args]) == code
        out = self.capsys.readouterr()
        return out.err if code else out.out

    def rows(self, name: str) -> list[dict]:
        path = self.logs / name
        return daily.json_lines(path.read_text("utf-8")) if path.exists() else []

    def disagree(self, *docs: str) -> None:
        """A contradiction of AGENTS.md and each of DOCS."""
        for doc in docs:
            (self.root / doc).write_text(f"{WAY}。\n", encoding="utf-8")
            self.answers["contradictions"]["contradictions"].append(
                {
                    "topic": f"部署要不要問（{doc}）",
                    "first": {"source": "file:AGENTS.md", "quote": ASK},
                    "second": {"source": f"file:{doc}", "quote": WAY},
                    "right": "不必問",
                    "fix": "改 AGENTS.md",
                }
            )

    def follow(self, issue=60, hours: float = 24 * 27, check=None) -> None:
        """The complaint u1, written down HOURS ago."""
        row = {"id": "u1", "text": "分頁太多", "issue": issue, "check": check}
        self.add(tool.TRACKED, type="add", **row, url="", at=ago(hours))

    def see(self, *ids: str, handled_by=None) -> None:
        place = {"source": "comment:11", "quote": CAME_BACK}
        self.answers["recurrences"]["seen"] = [
            {"id": i, "handled_by": handled_by, "evidence": place} for i in ids
        ]

    def recur(
        self,
        issue: int = 60,
        source: str = "comment:11",
        quote: str = CAME_BACK,
        handled_by=None,
    ):
        self.answers["recurrences"]["recurrences"].append(
            {
                "issue": issue,
                "what": "分頁又開很多",
                "handled_by": handled_by,
                "evidence": {"source": source, "quote": quote},
            }
        )

    def complain(self, issue=None, check=None, quote: str = COMPLAINT) -> None:
        place = {"source": "comment:12", "quote": quote}
        row = {"text": "CI 太慢", "issue": issue, "check": check, "evidence": place}
        self.answers["recurrences"]["complaints"].append(row)


@pytest.fixture
def week(tmp_path: Path, monkeypatch, capsys) -> Week:
    return Week(tmp_path, monkeypatch, capsys)


# --- AC-4: the cap, no second Issue, the original again -----------------------------------


@pytest.mark.parametrize("manual", ["docs/WORKFLOW.md", "docs/RELEASE.md"])
def test_the_reference_the_manuals_link_to_is_read(manual: str) -> None:
    """#1860 AC-1: the rules #1857 moved out of the two manuals are compared too."""
    root = Path(__file__).resolve().parents[2]
    assert "](ops/WORKFLOW_REFERENCE.md" in (root / manual).read_text("utf-8")
    assert {manual, "docs/ops/WORKFLOW_REFERENCE.md"} <= set(tool.RULE_DOCS)


def test_at_most_two_new_issues_a_week(week: Week) -> None:
    for day, doc in enumerate(("docs/WORKFLOW.md", "docs/RELEASE.md")):
        week.disagree(doc)
        assert "已開 #" in week.run(days=day)
    week.disagree("docs/ROADMAP.md")
    assert "沒開單：7 天內已開 2 張，上限 2" in week.run(days=2)
    assert len(week.gh.did("create")) == 2
    week.run(days=9)
    assert len(week.gh.did("create")) == 3


def test_the_cap_holds_when_the_logs_are_lost(week: Week) -> None:
    for day, doc in enumerate(("docs/WORKFLOW.md", "docs/RELEASE.md")):
        week.disagree(doc)
        week.run(days=day)
    (week.logs / daily.WEEKLY).unlink()
    week.disagree("docs/ROADMAP.md")
    assert "上限 2" in week.run(days=2)
    assert len(week.gh.did("create")) == 2


def test_the_new_contradictions_of_a_run_are_one_issue(week: Week) -> None:
    """Seven of them at two Issues a week would take a month."""
    week.disagree("docs/WORKFLOW.md", "docs/RELEASE.md", "docs/ROADMAP.md")
    week.run()
    number = max(week.gh.issues)
    issue = week.gh.issues[number]
    assert len(week.gh.did("create")) == 1 and "互相矛盾 3 條" in issue["title"]
    assert len(set(tool.MARKED.findall(issue["body"]))) == 3
    assert all(
        f"{n}. 部署要不要問（{doc}）" in issue["body"]
        for n, doc in enumerate(("docs/WORKFLOW.md", "docs/RELEASE.md"), 1)
    )
    issue["state"] = "CLOSED"  # and all three are still there: again once, not thrice
    assert week.run(days=8).count(f"已重開 #{number}") == 3
    assert len(week.gh.did("reopen")) == len(week.gh.did("comment")) == 1
    assert "3. 部署要不要問" in issue["comments"][0]


def test_another_contradiction_of_the_same_two_documents_is_another(week: Week) -> None:
    """12-22: three of the governance Issue and RELEASE.md."""
    week.disagree("docs/WORKFLOW.md")
    week.run()
    number = max(week.gh.issues)
    week.gh.issues[number]["state"] = "CLOSED"
    rules = week.root / "docs/WORKFLOW.md"
    rules.write_text("每週四的晚上才可以做這一件事\n", encoding="utf-8")
    row = week.answers["contradictions"]["contradictions"][0]
    row["second"]["quote"] = "每週四的晚上才可以做這一件事"
    assert f"已開 #{number + 1}" in week.run(days=8)
    assert not week.gh.did("reopen")


def test_two_sentences_of_one_text_can_disagree(week: Week) -> None:
    week.gh.issues[1]["body"] = f"{WAY}\n\n{ASK}"
    week.disagree("docs/WORKFLOW.md")
    row = week.answers["contradictions"]["contradictions"][0]
    row["first"], row["second"] = (
        {"source": "issue:1", "quote": quote} for quote in (WAY, ASK)
    )
    assert "會開新單" in week.run("--dry-run")
    row["second"]["quote"] = WAY[2:]
    assert "兩處是同一句" in week.run("--dry-run")


@pytest.mark.parametrize("search_finds", [True, False])
def test_the_same_problem_with_an_open_issue_is_not_opened(
    week: Week, search_finds
) -> None:
    """Whatever it is called this time; and when GitHub's search does not have it yet."""
    week.disagree("docs/WORKFLOW.md")
    week.run()
    week.gh.search_finds = search_finds
    row = week.answers["contradictions"]["contradictions"][0]
    row["topic"], row["first"], row["second"] = "誰能部署", row["second"], row["first"]
    assert "不重開" in week.run(days=8)
    assert len(week.gh.did("create")) == 1


def test_the_same_problem_after_its_issue_was_closed_opens_that_one(week: Week) -> None:
    week.disagree("docs/WORKFLOW.md")
    week.run()
    number = max(week.gh.issues)
    week.gh.issues[number]["state"] = "CLOSED"
    assert f"已重開 #{number}" in week.run(days=8)
    assert len(week.gh.did("create")) == 1
    assert [w[1] for w in week.gh.did("reopen")] == [str(number)]
    assert WAY in week.gh.issues[number]["comments"][0]


def test_a_recurrence_opens_the_original_issue_again(week: Week) -> None:
    week.recur()
    assert "已重開 #60" in week.run()
    assert week.gh.issues[60]["state"] == "OPEN" and not week.gh.did("create")
    comment = week.gh.issues[60]["comments"][0]
    assert comment.startswith("回報：") and "/issues/1#issuecomment-11" in comment
    assert "還開著，不動" in week.run(days=1)
    assert len(week.gh.did("reopen")) == len(week.gh.did("comment")) == 1


@pytest.mark.parametrize(
    ("kwargs", "why"),
    [
        ({"issue": 50}, "不是最近關閉的單"),
        ({"quote": "分頁又一次開出九個，都回來了"}, "引文對不上"),
        ({"source": "comment:404"}, "引文對不上"),
        ({"source": "issue:1", "quote": WAY}, "引文對不上"),
    ],
)
def test_a_recurrence_without_good_evidence_is_dropped(week: Week, kwargs, why) -> None:
    week.recur(**kwargs)
    assert why in week.run()
    assert week.gh.writes == []


@pytest.mark.parametrize(
    ("other", "did"),
    [
        (50, "由 #50 處理"),
        (999, "已重開 #60"),
        (60, "已重開 #60"),
        (None, "已重開 #60"),
    ],
)
def test_a_recurrence_an_open_issue_is_for_opens_nothing(
    week: Week, other, did
) -> None:
    """#1676, whose follow-up #1761 was open. A number that is not there is none."""
    week.recur(handled_by=other)
    assert did in week.run()
    assert len(week.gh.did("reopen")) == len(week.gh.did("comment"))
    assert len(week.gh.did("reopen")) == (0 if other == 50 else 1)


def test_an_issue_is_not_opened_again_without_its_comment(week: Week) -> None:
    week.recur()
    week.gh.comments_fail = True
    week.run(code=2)
    assert week.gh.issues[60]["state"] == "CLOSED" and not week.gh.did("reopen")


def test_what_goes_out_passes_the_outbound_check(week: Week, monkeypatch) -> None:
    check = SimpleNamespace(REFUSAL={"comment": "有不能送的內容"})
    seen: list[str] = []

    def scan(text: str, way: str) -> list:
        seen.append(text)
        return [(check, [(1, "x")])]

    monkeypatch.setattr(tool.outbound, "scan", scan)
    week.recur()
    week.disagree("docs/WORKFLOW.md")
    out = week.run()
    assert "沒有重開 #60：出站內容檢查擋下，有不能送的內容" in out
    assert "沒開單：出站內容檢查擋下，有不能送的內容" in out
    assert week.gh.writes == []
    assert CAME_BACK not in seen[0] and "分頁又開很多" in seen[0]
    assert "流程健檢：部署要不要問" in seen[1] and WAY in seen[1]


def test_an_outbound_check_that_cannot_run_sends_nothing(
    week: Week, monkeypatch
) -> None:
    def scan(text: str, way: str) -> list:
        raise tool.outbound.CheckError("壞了")

    monkeypatch.setattr(tool.outbound, "scan", scan)
    week.recur()
    assert "出站內容檢查跑不了" in week.run(code=2)
    assert week.gh.writes == [] and daily.weekly_due(week.logs, AT)


def test_nobody_is_notified(week: Week) -> None:
    week.disagree("docs/WORKFLOW.md")
    week.answers["contradictions"]["contradictions"][0]["topic"] = "@someone 決定"
    week.recur()
    week.answers["recurrences"]["recurrences"][0]["what"] = "@someone 說的"
    week.run()
    new = week.gh.issues[max(week.gh.issues)]
    sent = new["title"] + new["body"] + week.gh.issues[60]["comments"][0]
    assert "@someone" not in sent and sent.count("@ someone") == 3


@pytest.mark.skipif(os.name == "nt", reason="the fake is a POSIX script")
def test_the_comment_goes_by_comment_sh(week: Week, monkeypatch) -> None:
    """The real comment.sh, with a gh that keeps what it is sent."""
    sent = week.root / "sent.json"
    gh = week.root / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text(f"#!/bin/sh\ncat > '{sent}'\necho '{{\"html_url\": \"u\"}}'\n")
    gh.chmod(0o755)
    monkeypatch.setenv("PATH", f"{gh.parent}{os.pathsep}{os.environ['PATH']}")

    def call(*args: str, **env: str) -> str:
        return CALL(*args, **env) if args[0] == "bash" else week.gh.call(*args)

    monkeypatch.setattr(tool, "call", call)
    week.recur()
    assert "已重開 #60" in week.run()
    body = json.loads(sent.read_text("utf-8"))["body"]
    assert body.startswith("回報：流程健檢重開本單") and "stock-lab:coordinator" in body


def test_a_comment_older_than_the_closing_shows_nothing(week: Week) -> None:
    week.gh.issues[60]["closedAt"] = ago(2)
    week.recur()
    assert "證據不是關閉之後的留言" in week.run()
    assert week.gh.writes == []


def test_a_dry_run_changes_nothing(week: Week) -> None:
    week.disagree("docs/WORKFLOW.md")
    week.recur()
    week.complain()
    before = {p.name: p.read_bytes() for p in week.logs.iterdir()}
    out = week.run("--dry-run")
    assert "會開新單" in out and "會重開 #60" in out
    assert week.gh.writes == []
    assert {p.name: p.read_bytes() for p in week.logs.iterdir()} == before


# --- complaints ---------------------------------------------------------------------------


def test_a_complaint_no_issue_is_for_is_only_told(week: Week) -> None:
    """Every week until it is solved; it never takes the place of a contradiction."""
    week.complain()
    week.complain(issue=999)  # no such Issue
    assert week.run().count(tool.NO_ISSUE) == 2
    assert week.gh.writes == []
    assert [r["issue"] for r in week.rows(tool.TRACKED)] == [None, None]
    week.answers["recurrences"]["complaints"] = []
    out = week.run(days=27)
    assert f"u1 CI 太慢（{tool.NO_ISSUE}）：27 天沒再發生" in out and "None" not in out
    assert "u1 " in week.asked["recurrences"]
    assert "已解決" in week.run(days=28)
    assert "u1 " not in week.asked["recurrences"]


def test_a_complaint_seen_again_starts_over_and_opens_its_issue(week: Week) -> None:
    week.follow()
    week.see("u1", "u9")
    out = week.run()
    assert "又發生" in out and "已重開 #60" in out and "沒有這個 id" in out
    week.see()
    assert "10 天沒再發生" in week.run(days=10)


def test_a_complaint_without_an_issue_seen_again_is_told(week: Week) -> None:
    week.follow(issue=None)
    week.see("u1")
    out = week.run()
    assert "又發生" in out and tool.NO_ISSUE in out and week.gh.writes == []


def test_a_complaint_is_not_seen_again_in_an_old_comment(week: Week) -> None:
    week.follow(hours=2)  # after the comment
    week.see("u1")
    assert "證據不是上次之後的留言" in week.run()
    assert week.gh.writes == [] and len(week.rows(tool.TRACKED)) == 1


def test_an_issue_closed_after_the_comment_stays_closed(week: Week) -> None:
    week.follow()
    week.gh.issues[60]["closedAt"] = ago(2)
    week.see("u1")
    assert "#60 是在那之後才關的，不重開" in week.run()
    assert week.gh.writes == []


def test_a_complaint_seen_again_that_an_open_issue_is_for(week: Week) -> None:
    week.follow()
    week.see("u1", handled_by=50)
    assert "由 #50 處理" in week.run()
    assert week.gh.writes == []


def test_a_daily_check_over_its_limit_counts_as_seen(week: Week) -> None:
    week.follow(hours=24 * 40, check="ci_minutes")
    for hours, state in ((24 * 9, "over"), (24, "ok")):
        week.add(
            daily.HISTORY,
            at=ago(hours),
            results=[{"check": "ci_minutes", "state": state}],
        )
    assert "u1 分頁太多（#60）：9 天沒再發生" in week.run()


def test_a_complaint_some_issue_is_for_opens_none(week: Week) -> None:
    week.complain(issue=50, check="ci_minutes")
    assert "由 #50 處理" in week.run()
    assert week.gh.writes == []
    assert week.rows(tool.TRACKED)[0]["check"] == "ci_minutes"


# --- what is read, and what fails ------------------------------------------------------------


def test_what_the_model_is_given(week: Week) -> None:
    week.run()
    assert "[issue:50]" in week.asked["waiting"] and "讀流量" in week.asked["waiting"]
    assert "[file:AGENTS.md]" in week.asked["contradictions"]
    assert WAY in week.asked["contradictions"]
    text = week.asked["recurrences"]
    assert "#60 " in text and "[comment:11]" in text and "[comment:99] #77" in text
    assert "很長的承諾清單" not in text
    assert "## open" in text and "#50 第 50 張" in text


def test_a_comment_cut_short_in_one_call_is_whole_in_another(week: Week) -> None:
    """The first line of events.jsonl once took the place of the comment asked about."""
    whole = "提問：要等一週\n這裡寫等下一次的自然流量才驗收"
    url = "https://github.com/o/r/issues/50#issuecomment-99"
    week.gh.issues[50]["comments"] = [{"url": url, "body": whole, "createdAt": ago(4)}]
    place = {"source": "comment:99", "quote": "等下一次的自然流量才驗收"}
    row = {"issue": 50, "can_do_now": True, "why": "有", "how": "跑", "evidence": place}
    week.answers["waiting"]["waiting"] = [row]
    assert "#50 **現在就能做**" in week.run()


def test_a_dropped_wait_is_asked_about_again(week: Week) -> None:
    place = {"source": "issue:50", "quote": "原文裡沒有的一句話"}
    row = {"issue": 50, "can_do_now": True, "why": "", "how": "", "evidence": place}
    week.answers["waiting"]["waiting"] = [row]
    assert "引文對不上" in week.run()
    week.run(days=7)
    assert "[issue:50]" in week.asked["waiting"]


@pytest.mark.parametrize(
    "name", [daily.WEEKLY, tool.TRACKED, daily.HISTORY, "events.jsonl"]
)
def test_a_line_cut_inside_a_character_is_left_out(week: Week, name: str) -> None:
    with open(week.logs / name, "ab") as f:
        f.write('{"type": "add", "text": "磁碟'.encode()[:-1])
    week.complain()
    week.run()
    assert daily.rows_of(week.logs / daily.WEEKLY)[-1]["type"] == "run"
    assert daily.rows_of(week.logs / tool.TRACKED)[-1]["text"] == "CI 太慢"


def test_a_wait_is_only_printed_and_not_asked_again_for_four_weeks(week: Week) -> None:
    place = {"source": "issue:50", "quote": "等一週的自然流量再驗收"}
    week.answers["waiting"]["waiting"] = [
        {
            "issue": 50,
            "can_do_now": True,
            "why": "有副本",
            "how": "跑副本",
            "evidence": place,
        },
        {"issue": 51, "can_do_now": True, "why": "", "how": "", "evidence": place},
    ]
    out = week.run()
    assert "#50 **現在就能做**" in out and "不在問的單裡" in out
    assert week.gh.writes == []
    week.answers["waiting"]["waiting"] = []
    assert week.rows(daily.WEEKLY)[-1]["asked"] == [50]
    week.run(days=7)
    assert "[issue:50]" not in week.asked["waiting"]
    week.run(days=28)
    assert "[issue:50]" in week.asked["waiting"]


def test_a_quote_is_found_across_line_breaks_with_its_line(week: Week) -> None:
    s = tool.Sources()
    s.add("file:docs/A.md", "# 甲\n\n第一行 有字\n接著第二行\n")
    assert (
        s.find({"source": "[file:docs/A.md]", "quote": "第一行有字接著第二行"})
        == "docs/A.md:3"
    )
    assert s.find({"source": "file:docs/A.md", "quote": "第一行"}) is None  # too short


@pytest.mark.parametrize("how", ["gh", "model"])
def test_a_failure_opens_nothing_and_leaves_it_due(
    week: Week, monkeypatch, how
) -> None:
    week.disagree("docs/WORKFLOW.md")
    if how == "gh":
        week.gh.fail = True
    else:

        def ask(part, material):
            if part == "recurrences":
                raise daily.Unread("recurrences 的模型呼叫失敗")
            return week.ask(part, material)

        monkeypatch.setattr(tool, "ask", ask)
    assert "沒做完" in week.run(code=2)
    assert week.gh.writes == [] and week.rows(daily.WEEKLY) == []
    assert daily.weekly_due(week.logs, AT)


def test_only_a_whole_run_counts_as_the_last_one(week: Week, monkeypatch) -> None:
    """決定 7966003622: not a dry run, not a used-up quota, not one cut off half way."""
    week.disagree("docs/WORKFLOW.md", "docs/RELEASE.md")
    week.run("--dry-run")
    assert daily.weekly_due(week.logs, AT)

    def used_up(part, material):
        raise daily.Unread(f"{part} 的模型呼叫失敗：usage limit")

    with monkeypatch.context() as m:
        m.setattr(tool, "ask", used_up)
        week.run(code=2)
    assert daily.weekly_due(week.logs, AT)

    week.recur()

    def one_issue_then_down(*args, **env):
        if args[2] == "create":
            raise daily.Unread("gh issue 失敗（exit 1）")
        return week.gh.call(*args, **env)

    with monkeypatch.context() as m:
        m.setattr(tool, "call", one_issue_then_down)
        week.run(code=2)
    assert len(week.gh.did("reopen")) == 1 and daily.weekly_due(week.logs, AT)
    week.run()  # the rest, and the first is not opened twice
    assert len(week.gh.did("reopen")) == len(week.gh.did("create")) == 1
    assert not daily.weekly_due(week.logs, AT)


def test_a_run_is_written_down(week: Week) -> None:
    out = week.run()
    assert "丟掉的結論：0 件" in out
    (whole,) = week.logs.glob("process-health-weekly-*.md")
    text = whole.read_text("utf-8")
    assert text.startswith(out.strip()) and '"contradictions": []' in text
    (row,) = week.rows(daily.WEEKLY)
    assert row["prompt_version"] == tool.PROMPT_VERSION and row["model"] == ["opus-x"]
    assert row["usage"] == {"opus-x": {"inputTokens": 30}} and row["asked"] == []
    assert not daily.weekly_due(week.logs, AT)


def test_checks_idle_for_four_weeks_are_named(week: Week) -> None:
    def day(days: float, **states: str) -> None:
        results = [{"check": c, "state": s} for c, s in states.items()]
        week.add(daily.HISTORY, at=ago(24 * days), results=results)

    day(28, handoffs="over", disk="ok", ci_minutes="ok", waiting="ok")
    day(5, handoffs="ok", disk="ok", ci_minutes="unread", waiting="over")
    title = "可以拿掉的檢查"
    part = week.run().split(title)[1]
    assert "- disk" in part and "- handoffs" in part
    assert "- ci_minutes" not in part and "- waiting" not in part
    assert "- 每週的" not in part  # one run so far
    for days in (7, 14, 21):
        week.run(days=days)
    assert "- 每週的 contradictions" in week.run(days=28)


# --- the call itself --------------------------------------------------------------------------


def test_the_prompt_is_the_version_it_says() -> None:
    """A changed prompt is a new version: the runs written down say which one they used."""
    digest = hashlib.sha256(tool.PROMPTS.read_bytes()).hexdigest()
    assert (tool.PROMPT_VERSION, digest[:16]) == (
        "process_health_v2",
        "de0e6f42cc2fac5c",
    )
    for part in tool.SCHEMAS:
        text = tool.prompt(part, "資料在這")
        assert text.count("<資料>\n資料在這\n</資料>") == 1 and "逐字複製" in text


FAKE_CLI = """#!{python}
import json, os, sys
keys = [k for k in os.environ if k.startswith(("CLAUDE_CODE_", "ANTHROPIC_"))]
json.dump([sys.argv[1:], sys.stdin.read(), keys, os.getcwd()], open({out!r}, "w"))
print(open({answer!r}).read())
sys.exit({code})
"""


def _cli(root: Path, monkeypatch, name: str, answer: str, code: int = 0) -> Path:
    out, text = root / "called.json", root / "answer"
    text.write_text(answer, encoding="utf-8")
    program = root / name
    program.write_text(
        FAKE_CLI.format(
            python=sys.executable, out=str(out), answer=str(text), code=code
        )
    )
    program.chmod(0o755)
    monkeypatch.setenv("STOCK_AGENT_PROVIDER", name)
    monkeypatch.setenv(f"STOCK_{name.upper()}_CLI", str(program))
    return out


@pytest.mark.skipif(os.name == "nt", reason="the fake is a POSIX script")
def test_claude_gets_no_tools_no_settings_and_no_key(
    tmp_path: Path, monkeypatch
) -> None:
    answer = {
        "structured_output": {"waiting": []},
        "modelUsage": {"m": {"inputTokens": 5, "costUSD": 1, "maxOutputTokens": 9}},
    }
    out = _cli(tmp_path, monkeypatch, "claude", json.dumps(answer))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "x")
    assert tool.ask("waiting", "資料") == ({"waiting": []}, {"m": {"inputTokens": 5}})
    args, text, keys, cwd = json.loads(out.read_text())
    assert (
        args[args.index("--tools") + 1] == ""
        and args[args.index("--setting-sources") + 1] == ""
    )
    assert args[args.index("--model") + 1] == "opus" and "--strict-mcp-config" in args
    assert "資料" in text and keys == [] and cwd != os.getcwd()


@pytest.mark.skipif(os.name == "nt", reason="the fake is a POSIX script")
def test_codex_answers_too(tmp_path: Path, monkeypatch) -> None:
    rows = [
        {
            "type": "item.completed",
            "item": {"type": "agent_message", "text": '{"waiting": []}'},
        },
        {"type": "turn.completed", "usage": {"input_tokens": 5, "output_tokens": 1}},
    ]
    out = _cli(tmp_path, monkeypatch, "codex", "\n".join(json.dumps(r) for r in rows))
    assert tool.ask("waiting", "資料")[0] == {"waiting": []}
    args = json.loads(out.read_text())[0]
    assert args[0] == "exec" and args[args.index("--output-schema") + 1].endswith(
        "schema.json"
    )


@pytest.mark.skipif(os.name == "nt", reason="the fake is a POSIX script")
@pytest.mark.parametrize(
    ("answer", "code"),
    [
        ("not json", 0),
        (json.dumps({"is_error": True, "result": "limit"}), 1),
        (json.dumps({"structured_output": {}}), 0),
        (json.dumps({"result": "text only"}), 0),
    ],
)
def test_no_answer_is_said_to_be_none(
    tmp_path: Path, monkeypatch, answer, code
) -> None:
    _cli(tmp_path, monkeypatch, "claude", answer, code)
    with pytest.raises(daily.Unread, match="waiting 的模型呼叫失敗"):
        tool.ask("waiting", "資料")
