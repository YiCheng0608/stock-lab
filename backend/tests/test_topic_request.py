"""The request for the next research topics (#1963): tools/ops/topic_request.py and what
patrol.sh prints of it. The harness is test_coordinator_scripts.py's, orca is
test_close_notify.py's fake (one message per request id), gh answers from a file. Nothing
real is sent, and the records are in the sandbox's data directory."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pytest
from test_close_notify import FAKE_ORCA
from test_coordinator_scripts import (
    BASH,
    NOW,
    ROOT,
    Harness,
    _patrol,
    _slot_answer,
    h,  # noqa: F401  (fixture)
    patrol,  # noqa: F401  (fixture)
)

pytestmark = pytest.mark.skipif(
    BASH is None or os.name == "nt", reason="the fakes are bash and shebang scripts"
)

FIXTURE = Path(__file__).parent / "fixtures/topic_request/issue_1314_20261228_1935.json"
MARK = "\n\n<!-- stock-lab:coordinator -->"
LIST_URL = "https://github.com/YiCheng0608/stock-lab/issues/1314#issuecomment-"
ASK = "要請 GPT-assistant 找題（#1314 沒有「候選」）：python3.12 tools/ops/topic_request.py send"
UNREAD = "找題請求：判定不了"
HOUR = 3600


def _body(*states: str) -> str:
    rows = [f"| {n} | 題目 {n} | 工具 | 依據 | {s} |" for n, s in enumerate(states, 1)]
    head = ["## 候選", "", "| # | 項目 | 類型 | 依據 | 狀態 |", "| --- " * 5 + "|"]
    return "\n".join([*head, *rows]) + "\n"


class Desk:
    """The coordinator's desk: #1314 as GitHub has it, patrol.sh and the commands."""

    def __init__(self, harness: Harness) -> None:
        self.h = harness
        index = harness.repo / "tools/research/topic_index.py"
        index.parent.mkdir()
        shutil.copyfile(ROOT / "tools/research/topic_index.py", index)
        self.orca = harness.root / "orca-bin"
        self.orca.mkdir()
        # Where the fake keeps silent until it is killed (modes lost and deaf), here it
        # ends with no answer: the same to the caller, and no short limit to run into.
        silent = FAKE_ORCA.replace("time.sleep(30)", "sys.exit(1)")
        assert silent.count("sys.exit(1)") == 2
        (self.orca / "orca").write_text(silent % sys.executable, encoding="utf-8")
        (self.orca / "orca").chmod(0o755)
        self.file = harness.data / "logs" / "topic-request.jsonl"
        self.body, self.research = _body("完成 #9：好"), []
        self.comments = [{"url": f"{LIST_URL}700", "body": "決定：第 1 項開" + MARK}]
        self.total = None
        self.publish()

    def publish(self, **changes) -> dict:
        for name, value in changes.items():
            setattr(self, name, value)
        answer = _slot_answer(board_numbers=())
        repo = answer["data"]["repository"]
        repo["issues"]["nodes"].append(
            {
                "number": 1314,
                "state": "OPEN",
                "body": self.body,
                "comments": {
                    "totalCount": self.total or len(self.comments),
                    "nodes": self.comments,
                },
            }
        )
        repo["issues"]["totalCount"] = len(repo["issues"]["nodes"])
        repo["research"] = {
            "totalCount": len(self.research),
            "nodes": [{"number": n} for n in self.research],
        }
        self.h.answer("gh_questions", answer)
        return answer

    def comment(self, body: str, mark: str = MARK) -> None:
        number = 701 + len(self.comments)
        new = {"url": f"{LIST_URL}{number}", "body": body + mark}
        self.publish(comments=[*self.comments, new])

    def listed(self, at: int = 0) -> list[str]:
        """What patrol.sh is given to print, without the rest of patrol.sh (seconds)."""
        fake = self.h.fake
        answer = "" if (fake / "gh_questions_fails").exists() else self.answer
        (fake / "stdin.json").write_text(answer, encoding="utf-8")
        result = self.run("patrol", str(NOW + at), stdin=str(fake / "stdin.json"))
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout.splitlines()

    @property
    def answer(self) -> str:
        return (self.h.fake / "gh_questions.json").read_text("utf-8")

    def printed(self, at: int = 0, session: str = "sess-1") -> list[str]:
        """The lines about topics patrol.sh prints."""
        result = self.h.run(
            "patrol.sh",
            "--terminal",
            "term_coord",
            "--take-over",
            "--session-id",
            session,
            PATROL_NOW=str(NOW + at),
        )
        assert result.returncode in (0, 13), result.stdout + result.stderr
        return [ln for ln in result.stdout.splitlines() if "找題" in ln]

    def run(
        self, *args: str, at: int = 0, stdin: str = "/dev/null", **env: str
    ) -> subprocess.CompletedProcess:
        logs = str(self.h.data / "logs")
        return self.h.run_bash(
            f'PATH="{self.orca}:$PATH"; exec "$@" <"{stdin}"',
            sys.executable,
            "-X",
            "utf8",
            str(self.h.ops / "topic_request.py"),
            *args,
            "--logs",
            logs,
            "--session-id",
            "sess-1",
            FAKE=str(self.h.fake),
            **{
                "PATROL_NOW": str(NOW + at),
                "CLOSE_NOTIFY_TIMEOUT": "60",
                **env,
            },
        )

    def ok(self, *args: str, at: int = 0) -> str:
        result = self.run(*args, at=at)
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    def messages(self) -> list:
        path = self.h.fake / "messages.log"
        if not path.exists():
            return []
        return [json.loads(x) for x in path.read_text("utf-8").splitlines()]

    def types(self) -> list[str]:
        if not self.file.exists():
            return []
        return [
            json.loads(x)["type"] for x in self.file.read_text("utf-8").splitlines()
        ]


@pytest.fixture
def desk(patrol: Harness) -> Desk:  # noqa: F811
    return Desk(patrol)


# --- AC-1: when a request is listed ------------------------------------------------------


def _dispatched(desk: Desk, research: list[int]) -> None:
    """The last candidate is dispatched, with len(RESEARCH) research Issues open."""
    desk.publish(body=_body("完成 #9：好", "候選"), research=research[:-1])
    assert desk.listed() == []
    desk.publish(
        body=_body("完成 #9：好", f"進行中 #{research[-1]}"), research=research
    )


def _rejected(desk: Desk, edited: bool) -> None:
    """The last candidate is refused; EDITED: its row says so. Not EDITED is 2026-12-28:
    the topic never was a row, and only a 決定 more tells."""
    if edited:
        desk.publish(body=_body("完成 #9：好", "候選"))
        assert desk.listed() == []
        desk.publish(body=_body("完成 #9：好", "不做：重複"))
    else:
        desk.ok("send")
        desk.ok("result", "--proposal", "--text", "提了一題")
        assert desk.listed() == []
    desk.comment("決定：這一題不開")


def _empty(desk: Desk) -> None:
    desk.publish(body=_body("完成 #9：好", "不做：重複", "等 #1746"), research=[])


CASES = {
    "dispatched-1-open": lambda desk: _dispatched(desk, [21]),
    "dispatched-2-open": lambda desk: _dispatched(desk, [20, 21]),
    "rejected-in-the-table": lambda desk: _rejected(desk, True),
    "rejected-in-a-comment-only": lambda desk: _rejected(desk, False),
    "empty-list": _empty,
}


@pytest.mark.parametrize("case", CASES)
def test_no_candidate_left_lists_one_request(desk: Desk, case: str) -> None:
    """AC-1 (a), (b), (c)."""
    CASES[case](desk)
    assert desk.printed() == [ASK]


@pytest.mark.parametrize("how", ["sent", "taken"])
@pytest.mark.parametrize("case", CASES)
def test_nothing_is_listed_while_somebody_searches(
    desk: Desk, case: str, how: str
) -> None:
    """AC-1 (d); a search nobody ended stops holding after 24 hours."""
    CASES[case](desk)
    before = len(desk.messages())
    if how == "sent":
        desk.ok("send")
    else:
        desk.ok("taken", "--note", "對方說要查維基百科瀏覽量")
    assert len(desk.messages()) - before == (how == "sent")
    for at in (0, 24 * HOUR - 1):
        lines = desk.printed() if at == 0 else desk.listed(at)
        assert len(lines) == 1 and lines[0].startswith("找題中：")
        assert "result --none" in lines[0]
    assert desk.listed(24 * HOUR) == [ASK]


def test_a_candidate_in_the_table_asks_for_nothing(desk: Desk) -> None:
    desk.publish(body=_body("完成 #9：好", "候選（先補資料）"))
    assert desk.listed() == []
    assert "還有候選（第 2 項）" in desk.ok("send")
    assert desk.messages() == [] and desk.types() == []


# --- AC-2: never twice, never by itself --------------------------------------------------


@pytest.mark.parametrize("decided_first", [True, False])
def test_ten_rejected_proposals_in_a_day_send_two_requests(
    desk: Desk, decided_first: bool
) -> None:
    """DECIDED_FIRST is the handbook's order: the 決定, then the result."""
    for turn in range(10):
        at = turn * 60
        listed = desk.listed(at)
        assert listed == ([ASK] if turn < 2 else [listed[0]])
        result = desk.run("send", at=at)
        if turn < 2:
            assert result.returncode == 0, result.stderr
            if decided_first:
                desk.comment(f"決定：第 {turn} 題不開")
                assert desk.listed(at)[0].startswith("找題中：")
            desk.ok("result", "--proposal", "--text", "提了一題", at=at)
        else:
            assert "今天已請 2 次" in listed[0] and "send" not in listed[0]
            assert result.returncode == 1 and "今天已請 2 次" in result.stderr
        if turn >= 2 or not decided_first:
            desk.comment(f"決定：第 {turn} 題不開")
    assert len(desk.messages()) == 2
    # NOW is 20:00 in Taipei: the next day begins 4 hours later.
    assert "今天已請 2 次" in desk.listed(4 * HOUR - 1)[0]
    assert desk.listed(4 * HOUR) == [ASK]


def test_one_state_is_asked_for_once(desk: Desk) -> None:
    """Five patrols list one request; once sent, the next one, the next coordinator's
    and the same command again make no other."""
    assert [desk.printed() for _ in range(5)] == [[ASK]] * 5
    desk.ok("send")
    after = desk.printed()
    assert after[0].startswith("找題中：已請 GPT-assistant（10-25 20:00）")
    assert desk.printed(session="sess-2") == after
    for _ in range(2):
        assert "沒有再送" in desk.ok("send")
    [(to, kind, subject, body, _)] = desk.messages()
    assert (to, kind) == ("bot:GPT-assistant", "handoff")
    assert subject == "stock-lab #1314 請找下一批研究題目"
    assert f"{LIST_URL}700" in body and "進行中的研究單：沒有" in body
    desk.ok("result", "--none", "--text", "沒有合格的題目")
    assert desk.listed(30 * HOUR) == []
    assert "也有結果了" in desk.ok("send", at=30 * HOUR)
    assert len(desk.messages()) == 1


def test_only_the_three_parts_of_the_state_ask_again(desk: Desk) -> None:
    desk.ok("send")
    desk.ok("result", "--none", "--text", "沒有合格的題目")
    desk.comment("回報：沒有可開的項目：六處都找過")
    desk.comment("沒有可開的項目：六處都找過")
    desk.comment("決定：沒有統籌標記的不算", mark="")
    desk.publish(body=desk.body + "\n補一句說明\n")
    (desk.h.data / "logs" / "no-topic.json").write_text("{}", "utf-8")
    assert desk.listed() == []
    desk.publish(research=[30])
    assert desk.listed() == [ASK]
    desk.publish(research=[])
    assert desk.listed() == []
    desk.comment("決定（補充）：下一題也不開")
    assert desk.listed() == [ASK]


def _decided_while_searching(desk: Desk) -> None:
    """#1314 on 2026-12-29: 8156741172 answered a question of the search itself."""
    desk.ok("send")
    desk.comment("決定：三類都可以查文件")


def test_found_nothing_covers_a_decision_made_while_searching(desk: Desk) -> None:
    _decided_while_searching(desk)
    desk.ok("result", "--none", "--text", "三類都沒有")
    assert [desk.printed(), desk.listed(), desk.listed(30 * HOUR)] == [[], [], []]
    assert "也有結果了" in desk.ok("send") and len(desk.messages()) == 1
    desk.comment("決定：之後另一題也不開")
    assert desk.listed() == [ASK]


def test_a_proposal_refused_after_such_a_decision_asks_once(desk: Desk) -> None:
    _decided_while_searching(desk)
    desk.ok("result", "--proposal", "--text", "提了一題")
    desk.comment("決定：這一題不開")
    assert desk.printed() == [ASK]
    desk.ok("send")
    assert desk.listed()[0].startswith("找題中：") and len(desk.messages()) == 2


@pytest.mark.parametrize("outcome", ["--proposal", "--none"])
def test_nothing_is_listed_until_the_result_is_recorded(
    desk: Desk, outcome: str
) -> None:
    """PR #1964 8158818788: the last 決定 first, then the result."""
    _decided_while_searching(desk)
    assert desk.listed()[0].startswith("找題中：")
    desk.comment("決定：這一題不開；目前沒有可開的項目")
    assert desk.listed()[0].startswith("找題中：")
    desk.ok("result", outcome, "--text", "x")
    assert desk.listed() == ([ASK] if outcome == "--proposal" else [])
    assert len(desk.messages()) == 1


def test_a_result_goes_to_the_search_of_the_last_day(desk: Desk) -> None:
    desk.ok("taken", "--note", "舊的")
    later = 40 * HOUR  # 12:00 in Taipei, two days on
    desk.ok("send", at=later)
    out = desk.ok("result", "--proposal", "--text", "x", at=later)
    assert "記到 2026-10-27 12:00 送給 bot:GPT-assistant 的那一次" in out
    out = desk.ok("result", "--proposal", "--text", "x", at=later)
    assert "記到 2026-10-25 20:00 記下有人在找的那一次" in out


def test_found_nothing_is_not_recorded_without_github(desk: Desk) -> None:
    desk.ok("send")
    desk.h.write("gh_questions_fails", "")
    result = desk.run("result", "--none", "--text", "沒有")
    assert result.returncode == 1 and "GitHub 沒讀到" in result.stderr
    assert desk.types() == ["sending", "sent"]


def test_two_sends_at_the_same_time_make_one_message(desk: Desk) -> None:
    (desk.h.fake / "mode").write_text("slow")
    with ThreadPoolExecutor(2) as pool:
        codes = [r.returncode for r in pool.map(lambda _: desk.run("send"), range(2))]
    assert sorted(codes) in ([0, 0], [0, 4]) and len(desk.messages()) == 1


def test_nothing_is_listed_or_sent_in_the_daily_window(desk: Desk) -> None:
    at = 2 * HOUR  # 22:00 in Taipei
    assert desk.listed(at) == []
    result = desk.run("send", at=at)
    assert result.returncode == 1 and "daily 時段" in result.stderr
    assert desk.messages() == [] and desk.types() == []


# --- AC-3: not read is not none ----------------------------------------------------------


def _without_list(answer: dict) -> None:
    answer["data"]["repository"]["issues"]["nodes"].pop()


def _without_numbers(answer: dict) -> None:
    answer["data"]["repository"]["research"] = {"totalCount": 1}


def _without_comments(answer: dict) -> None:
    answer["data"]["repository"]["issues"]["nodes"][-1]["comments"] = None


@pytest.mark.parametrize("cut", [_without_list, _without_numbers, _without_comments])
def test_an_answer_not_whole_sends_nothing(desk: Desk, cut) -> None:
    answer = desk.publish()
    cut(answer)
    desk.h.answer("gh_questions", answer)
    _refused(desk)


def _refused(desk: Desk) -> str:
    [line] = desk.listed()
    assert line.startswith(UNREAD) and "topic_request.py send" not in line
    result = desk.run("send")
    assert result.returncode in (1, 2) and result.stderr.strip()
    assert desk.messages() == []
    return line


def test_github_not_read_sends_nothing(desk: Desk) -> None:
    desk.h.write("gh_questions_fails", "")
    assert "GitHub 沒讀到" in _refused(desk)
    assert desk.types() == []


@pytest.mark.parametrize(
    ("body", "why"),
    [
        ("說明，沒有表\n", "讀不到候選表"),
        (_body("完成").replace("狀態", "進度"), "表頭不認得"),
        (_body("完成", "候選").replace("| 2 |", "| 新 |"), "只讀懂 1 列"),
        (_body("完成", "候選").replace("| 2 |", "|  |"), "只讀懂 1 列"),
        (_body("完成", "待派"), "第 2 項的狀態不認得"),
        (_body("完成").replace("依據 |", "依據 | 多一欄 |"), "欄"),
    ],
    ids=["no-table", "header", "row-name", "row-blank", "state", "columns"],
)
def test_a_table_not_understood_sends_nothing(desk: Desk, body: str, why: str) -> None:
    desk.publish(body=body)
    _refused(desk)
    assert why in desk.listed()[0] and desk.types() == []


def test_a_decision_older_than_the_comments_read_is_not_none(desk: Desk) -> None:
    desk.publish(comments=[{"url": f"{LIST_URL}900", "body": "回報：x"}], total=101)
    assert "更早的沒讀到" in _refused(desk)
    desk.publish(total=1)
    assert desk.listed() == [ASK]


def test_a_line_that_cannot_be_read_stops_the_sends(desk: Desk) -> None:
    unknown = {"type": "sent", "request_id": "x", "at": "2026-10-25T11:00:00Z"}
    for line in ("{half", json.dumps(unknown)):
        desk.file.write_text(line + "\n", encoding="utf-8")
        assert "第 1 列讀不懂" in _refused(desk)
        assert desk.file.read_text("utf-8") == line + "\n"


def test_an_unknown_outcome_is_not_sent_and_keeps_its_id(desk: Desk) -> None:
    """The message was taken, the answer lost, and request-show cannot be read."""
    (desk.h.fake / "mode").write_text("lost")
    (desk.h.fake / "show_mode").write_text("fails")
    result = desk.run("send")
    assert result.returncode == 4 and "結果不明" in result.stderr
    assert "runtime_unavailable" in result.stderr and desk.types() == ["sending"]
    assert "上次結果不明" in desk.listed()[0]
    assert desk.run("send", at=60).returncode == 4  # may still be waiting for orca
    (desk.h.fake / "mode").write_text("ok")
    (desk.h.fake / "show_mode").write_text("ok")
    desk.ok("send", at=180)
    assert desk.types() == ["sending", "sending", "sent"]
    ids = {json.loads(x)["request_id"] for x in desk.file.read_text().splitlines()}
    assert len(ids) == 1 and len(desk.messages()) == 1
    assert desk.listed(180)[0].startswith("找題中：")


def test_an_unknown_outcome_holds_back_every_new_request(desk: Desk) -> None:
    """Another state and another day make no new id (8156916500)."""
    (desk.h.fake / "mode").write_text("deaf")
    (desk.h.fake / "show_mode").write_text("fails")
    assert desk.run("send").returncode == 4
    desk.comment("決定：又一題不開")
    desk.publish(research=[30])
    for at in (300, 20 * HOUR):  # 16:00 in Taipei the next day
        assert "上次結果不明" in desk.listed(at)[0]
        assert desk.run("send", at=at).returncode == 4
    lines = [json.loads(x) for x in desk.file.read_text("utf-8").splitlines()]
    assert len({r["request_id"] for r in lines}) == 1 and desk.messages() == []


def _refused_once(desk: Desk) -> None:
    (desk.h.fake / "mode").write_text("refuse")
    result = desk.run("send")
    assert result.returncode == 1 and "bot_paused" in result.stderr
    assert "上次沒有送到" in desk.listed()[0]
    (desk.h.fake / "mode").write_text("ok")


@pytest.mark.parametrize("changed", [False, True])
def test_a_refused_send_goes_out_again(desk: Desk, changed: bool) -> None:
    """With its own id while the state is the same, as a new request once it is not."""
    _refused_once(desk)
    if changed:
        desk.comment("決定：又一題不開")
        assert desk.listed() == [ASK]
    desk.ok("send")
    lines = [json.loads(x) for x in desk.file.read_text("utf-8").splitlines()]
    assert len({r["request_id"] for r in lines}) == 1 + changed
    [message] = desk.messages()
    assert (f"{LIST_URL}700" in message[3]) is not changed


def test_a_request_that_never_arrived_can_be_dropped(desk: Desk) -> None:
    """After 30 days patrol.sh says drop, not send."""
    _refused_once(desk)
    at = 31 * 24 * HOUR
    assert "topic_request.py drop --reason" in desk.listed(at)[0]
    desk.ok("drop", "--reason", "太久了", at=at)
    assert desk.listed(at) == [ASK]


def test_a_dropped_request_is_as_if_never_made(desk: Desk) -> None:
    assert desk.run("drop", "--reason", "x").returncode == 3
    assert desk.run("result", "--proposal", "--text", "x").returncode == 3
    (desk.h.fake / "mode").write_text("deaf")
    (desk.h.fake / "show_mode").write_text("fails")
    assert desk.run("send").returncode == 4
    assert desk.run("drop", "--reason", "x").returncode == 4
    result = desk.run("taken", "--note", "對方說在找", at=180)
    assert result.returncode == 4 and "結果不明" in result.stderr
    assert desk.types() == ["sending"]
    desk.ok("drop", "--reason", "對方說沒收到", at=180)
    assert desk.listed(180) == [ASK]


def test_without_a_recipient_nothing_happens(desk: Desk) -> None:
    path = desk.h.ops / "workflow.json"
    path.write_text(
        json.dumps({**json.loads(path.read_text("utf-8")), "close_notify_to": None}),
        "utf-8",
    )
    assert desk.listed() == []
    assert "沒有送" in desk.ok("send")
    assert "沒有記" in desk.ok("taken", "--note", "x")
    assert desk.types() == [] and desk.messages() == []


# --- AC-4, AC-5 --------------------------------------------------------------------------


def test_patrol_asks_github_once(desk: Desk) -> None:
    assert desk.printed() == [ASK]
    assert len(desk.h.calls("gh")) == 1
    result = _patrol(desk.h, "--max-gh", "0")
    assert UNREAD in result.stdout and len(desk.h.calls("gh")) == 1


def test_the_state_of_2026_12_28_19_35_lists_one_request(desk: Desk) -> None:
    """AC-5: #1314 when 8148912476 refused the last topic, no research Issue open."""
    real = json.loads(FIXTURE.read_text("utf-8"))
    desk.publish(
        body=real["body"],
        comments=real["comments"]["nodes"],
        total=real["comments"]["totalCount"],
        research=[],
    )
    then = int(datetime(2026, 12, 28, 11, 36, tzinfo=timezone.utc).timestamp()) - NOW
    assert desk.printed(then) == [ASK]
    desk.ok("send", at=then)
    assert f"{LIST_URL}8148912476" in desk.messages()[0][3]
    assert desk.printed(then + 60)[0].startswith("找題中：")
