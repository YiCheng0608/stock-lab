"""The request for the next research topics (#1963): tools/ops/topic_request.py and what
patrol.sh prints of it. The harness is test_coordinator_scripts.py's, orca is
test_close_notify.py's fake (one message per request id), gh answers from a file. Nothing
real is sent, and the records are in the sandbox's data directory."""

from __future__ import annotations

import json
import os
import shlex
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
WAITS = "找題等接手："
UNREAD = "找題請求：判定不了"
HOUR = 3600
DAY = 24 * HOUR


def _body(*states: str) -> str:
    rows = [f"| {n} | 題目 {n} | 工具 | 依據 | {s} |" for n, s in enumerate(states, 1)]
    head = ["## 候選", "", "| # | 項目 | 類型 | 依據 | 狀態 |", "| --- " * 5 + "|"]
    return "\n".join([*head, *rows]) + "\n"


def _required(args: tuple) -> list[str]:
    """What #1969 made a result say, where a test is not about it."""
    given = " ".join(args)
    more = [] if "--searched" in given else ["--searched-none"]
    more += [] if "--next-" in given or "--no-next" in given else ["--no-next", "測試"]
    return more + ([] if "--data" in args else ["--data", "資料", "--gap", "缺口"])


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
        self,
        *args: str,
        at: int = 0,
        stdin: str = "/dev/null",
        plain: bool = False,
        **env: str,
    ) -> subprocess.CompletedProcess:
        logs = str(self.h.data / "logs")
        if args[0] == "result" and not plain:
            args = (*args, *_required(args))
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

    def ok(self, *args: str, at: int = 0, plain: bool = False) -> str:
        result = self.run(*args, at=at, plain=plain)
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


def _explore(desk: Desk, at: int = 0) -> str:
    [line] = desk.listed(at)
    assert "claim --event explore:" in line and "send" not in line
    return line.split("--event ")[1].split()[0]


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
        _explore(desk)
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
        prefix = (
            "找題中：" if how == "taken" else WAITS if at == 0 else "找題沒有人接："
        )
        assert len(lines) == 1 and lines[0].startswith(prefix)
        assert ("result --none" in lines[0]) is (how == "taken")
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
                assert desk.listed(at)[0].startswith(WAITS)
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
    assert after[0].startswith(f"{WAITS}已請 GPT-assistant（10-25 20:00）")
    assert desk.printed(session="sess-2") == after
    for _ in range(2):
        assert "沒有再送" in desk.ok("send")
    [(to, kind, subject, body, _)] = desk.messages()
    assert (to, kind) == ("bot:GPT-assistant", "handoff")
    assert subject == "stock-lab #1314 請找下一批研究題目"
    assert f"{LIST_URL}700" in body and "進行中的研究單：沒有" in body
    desk.ok("result", "--none", "--text", "沒有合格的題目")
    _explore(desk, 4 * HOUR - 1)
    assert "也有結果了" in desk.ok("send", at=4 * HOUR - 1)
    assert len(desk.messages()) == 1
    assert desk.listed(30 * HOUR) == [ASK]  # another day (#1969)


def test_only_the_three_parts_of_the_state_ask_again(desk: Desk) -> None:
    desk.ok("send")
    desk.ok("result", "--none", "--text", "沒有合格的題目")
    desk.comment("回報：沒有可開的項目：六處都找過")
    desk.comment("沒有可開的項目：六處都找過")
    desk.comment("決定：沒有統籌標記的不算", mark="")
    desk.publish(body=desk.body + "\n補一句說明\n")
    (desk.h.data / "logs" / "no-topic.json").write_text("{}", "utf-8")
    event = _explore(desk)
    desk.publish(research=[30])
    assert desk.listed() == [ASK]
    desk.publish(research=[])
    assert _explore(desk) == event
    desk.comment("決定（補充）：下一題也不開")
    assert desk.listed() == [ASK]


def _decided_while_searching(desk: Desk) -> None:
    """#1314 on 2026-12-29: 8156741172 answered a question of the search itself."""
    desk.ok("send")
    desk.comment("決定：三類都可以查文件")


def test_found_nothing_covers_a_decision_made_while_searching(desk: Desk) -> None:
    _decided_while_searching(desk)
    desk.ok("result", "--none", "--text", "三類都沒有")
    assert _explore(desk) in desk.printed()[0]
    assert desk.listed(30 * HOUR) == [ASK]
    assert "也有結果了" in desk.ok("send") and len(desk.messages()) == 1
    desk.comment("決定：之後另一題也不開")
    assert desk.listed() == [ASK]


def test_a_proposal_refused_after_such_a_decision_asks_once(desk: Desk) -> None:
    _decided_while_searching(desk)
    desk.ok("result", "--proposal", "--text", "提了一題")
    desk.comment("決定：這一題不開")
    assert desk.printed() == [ASK]
    desk.ok("send")
    assert desk.listed()[0].startswith(WAITS) and len(desk.messages()) == 2


@pytest.mark.parametrize("outcome", ["--proposal", "--none"])
def test_nothing_is_listed_until_the_result_is_recorded(
    desk: Desk, outcome: str
) -> None:
    """PR #1964 8158818788: the last 決定 first, then the result."""
    _decided_while_searching(desk)
    assert desk.listed()[0].startswith(WAITS)
    desk.comment("決定：這一題不開；目前沒有可開的項目")
    assert desk.listed()[0].startswith(WAITS)
    desk.ok("result", outcome, "--text", "x")
    if outcome == "--proposal":
        assert desk.listed() == [ASK]
    else:
        _explore(desk)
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
    assert desk.listed(180)[0].startswith(WAITS)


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
    assert desk.printed(then + 60)[0].startswith(WAITS)


# --- #1969: every day, up to six classes, with the next batch ----------------------------

REAL = FIXTURE.with_name("records_20261229_1400.json")
TAKE = "topic_request.py taken --note"


def _stamp(at: int) -> str:
    return datetime.fromtimestamp(NOW + at, timezone.utc).strftime("%Y-%m-%dT%H:%MZ")


def _batch(data: str, at: int, gap: str = "缺每檔每季都會變的資料") -> list[str]:
    names = ("data", data), ("gap", gap), ("owner", "GPT-assistant"), ("at", _stamp(at))
    return [x for k, v in names for x in (f"--next-{k}", v)]


def _classes(*names: str) -> list[str]:
    return [x for n in names for x in ("--searched", n)]


def _round(desk: Desk, at: int, *args: str, outcome: str = "--none") -> str:
    """One the other side began, and its result."""
    desk.ok("taken", "--note", "自己先找", at=at)
    return desk.ok("result", outcome, "--text", "x", *args, at=at)


def _records(desk: Desk) -> list[dict]:
    return [json.loads(x) for x in desk.file.read_text("utf-8").splitlines()]


def _woken(desk: Desk, *times: int) -> list[str]:
    """The topic_due events of the queue after a poll at each of TIMES, without the kind."""
    sys.path.insert(0, str(ROOT / "tools/ops"))
    try:
        import event_queue

        logs = desk.h.data / "logs"
        for at in times:
            event_queue.record(logs, NOW + at, None, None, None)
    finally:
        sys.path.pop(0)
    events = [e for e in event_queue._lines(logs / "events.jsonl") if e.get("id")]
    found = [e for e in events if e["kind"] == "topic_due"]
    assert all(e["tier"] == "now" and not e.get("quiet") for e in found)
    return [e["id"].removeprefix("topic_due:") for e in found]


def _real(desk: Desk) -> None:
    """#1314 and the records of 2026-12-29 14:00."""
    issue, real = (json.loads(p.read_text("utf-8")) for p in (FIXTURE, REAL))
    comments = [*issue["comments"]["nodes"], *real["comments"]][-100:]
    desk.publish(body=issue["body"], comments=comments, total=104, research=[])
    lines = [json.dumps(r, ensure_ascii=False) + "\n" for r in real["records"]]
    desk.file.write_text("".join(lines), encoding="utf-8")


def _then(day: int, hour: int) -> int:
    """That hour in Taipei, December 2026, as seconds after NOW."""
    return int(datetime(2026, 12, day, hour - 8, tzinfo=timezone.utc).timestamp()) - NOW


def test_the_records_of_2026_12_29_are_asked_again_the_next_day(desk: Desk) -> None:
    """AC-1; the lines have none of the new fields (AC-2)."""
    _real(desk)
    assert desk.listed(_then(29, 14)) == []
    out = desk.ok("send", at=_then(29, 14))
    assert "沒有再送" in out and "今天有 3 輪沒有記實查幾類" in out
    for day in (30, 31):
        at = _then(day, 9)
        assert desk.printed(at) == [ASK]
        desk.ok("send", at=at)
        assert [ASK] not in [desk.listed(at + n) for n in range(5)]
        desk.ok("result", "--none", "--text", "沒有", at=at + HOUR)
        assert len({_explore(desk, at + HOUR + n) for n in range(5)}) == 1
    assert len(desk.messages()) == 2


def test_a_day_without_the_classes_says_so(desk: Desk) -> None:
    """AC-2: a round of before #1969 is not one of 0 classes."""
    _real(desk)
    desk.comment("決定：又一題不開")
    [line] = desk.listed(_then(29, 15))
    assert "今天有 3 輪沒有記實查幾類" in line
    desk.ok("send", at=_then(29, 15))
    assert "今天有 3 輪沒有記實查幾類，要先扣掉" in desk.messages()[0][3]


@pytest.mark.parametrize(
    ("args", "why"),
    [
        ([], "--searched-none"),
        (["--searched", "維基", "--searched-none"], "--searched-none"),
        (["--searched", " "], "不能空白"),
        (["--searched", "維基、夜間燈光"], "寫一類"),
        (_classes("維基", "夜間燈光", "退休金", "PTT"), "最多實查 3 類"),
        ([*_classes("維基"), "--searched-on", "昨天"], "YYYY-MM-DD"),
        ([*_classes("維基"), "--searched-on", "2026-10-24"], "這一輪開始那天"),
        ([*_classes("維基"), "--searched-on", "2026-10-26"], "這一輪開始那天"),
    ],
)
def test_classes_not_said_right_record_nothing(desk: Desk, args, why: str) -> None:
    desk.ok("taken", "--note", "x")
    before = desk.file.read_bytes()
    raw = ["result", "--none", "--text", "x", "--no-next", "沒有", *args]
    result = desk.run(*raw, "--data", "a", "--gap", "b", plain=True)
    assert result.returncode == 64 and why in result.stderr
    assert desk.file.read_bytes() == before


def test_six_classes_a_day(desk: Desk) -> None:
    """AC-2: nothing listed, sent or taken; the next day begins with 0."""
    _round(desk, 0, *_classes("維基", "夜間燈光", "退休金"))
    out = _round(desk, 60, *_classes("PTT", "App", "專利"))
    assert "那天合計 6 類" in out
    desk.comment("決定：都不開")
    [line] = desk.listed(120)
    assert "今天已實查 6 類" in line and "send" not in line
    for command in (
        ["send"],
        ["taken", "--note", "x"],
        [
            "claim",
            "--event",
            "item:68@2026-12-30T13:00",
            "--owner",
            "A",
            "--note",
            "方向",
        ],
    ):
        result = desk.run(*command, at=120)
        assert result.returncode == 1 and "今天已實查 6 類" in result.stderr
    assert desk.messages() == [] and desk.types() == ["taken", "result"] * 2
    assert _woken(desk, 120) == []
    assert desk.listed(4 * HOUR) == [ASK]
    desk.ok("send", at=4 * HOUR)
    assert "今天還能實查 6 類，這一輪最多 3 類" in desk.messages()[0][3]


@pytest.mark.parametrize("outcome", ["--none", "--proposal"])
def test_a_full_day_is_said_when_the_round_ends_as_the_handbook_says(
    desk: Desk, outcome: str
) -> None:
    """The last 決定, then the result: the state is one already asked for (review
    8182022473). In the daily window nothing is said, as before."""
    _round(desk, 0, *_classes("a", "b", "c"))
    desk.ok("taken", "--note", "x", at=60)
    desk.comment("決定：都不開")
    args = ["result", outcome, "--text", "x", *_classes("d", "e", "f")]
    desk.ok(*args, at=120)
    [line] = desk.printed(180)
    assert "今天已實查 6 類" in line and "send" not in line
    assert "今天已實查 6 類" in desk.run("send", at=180).stderr
    assert desk.listed(2 * HOUR) == []  # 22:00
    assert desk.messages() == [] and desk.listed(4 * HOUR) == [ASK]


def test_a_full_day_does_not_hide_an_unknown_outcome(desk: Desk) -> None:
    (desk.h.fake / "mode").write_text("deaf")
    (desk.h.fake / "show_mode").write_text("fails")
    _round(desk, 0, *_classes("a", "b", "c"))
    desk.comment("決定：一")
    assert desk.run("send", at=60).returncode == 4
    old = _records(desk)[0]
    stamp = {"request_id": "old", "at": old["at"]}
    taken = {"type": "taken", "state": old["state"], "note": "x", **stamp}
    ended = {"type": "result", "outcome": "proposal", "text": "x", **stamp}
    ended.update(searched=["d", "e", "f"], searched_on="2026-10-25")
    text = "".join(json.dumps(r) + "\n" for r in (taken, ended))
    desk.file.write_text(text + desk.file.read_text("utf-8"), encoding="utf-8")
    assert "上次結果不明" in desk.listed(300)[0]


def test_old_topics_do_not_count(desk: Desk) -> None:
    for turn in range(7):
        _round(desk, turn * 60)
    desk.ok("taken", "--note", "還能記", at=600)


def test_a_round_past_midnight_counts_for_the_day_it_searched(desk: Desk) -> None:
    _round(desk, 0, *_classes("a", "b", "c"))
    desk.ok("taken", "--note", "跨夜", at=HOUR)
    end = 5 * HOUR  # 01:00
    args = [*_classes("d", "e", "f"), "--searched-on", "2026-10-25"]
    out = desk.ok("result", "--none", "--text", "x", *args, at=end)
    assert "算在 2026-10-25，那天合計 6 類" in out
    out = _round(desk, end + 60, *_classes("g"))
    assert "算在 2026-10-26，那天合計 1 類" in out


def test_more_than_six_is_recorded_as_it_was(desk: Desk) -> None:
    """A result refused would leave the classes uncounted."""
    _round(desk, 0, *_classes("a", "b", "c"))
    _round(desk, 60, *_classes("d", "e"))
    desk.ok("taken", "--note", "x", at=120)
    args = ["result", "--none", "--text", "x", *_classes("f", "g", "h")]
    result = desk.run(*args, at=120)
    assert result.returncode == 0 and "超過每天 6 類" in result.stderr
    assert "今天已實查 8 類" in desk.run("send", at=180).stdout + "".join(
        desk.run("taken", "--note", "x", at=180).stderr
    )


# --- AC-3: the next batch ----------------------------------------------------------------


@pytest.mark.parametrize("cut", ["data", "gap", "owner", "at"])
@pytest.mark.parametrize("how", ["missing", "blank"])
def test_a_next_batch_not_whole_records_nothing(desk: Desk, cut: str, how: str) -> None:
    args = _batch("保固負債", HOUR)
    at = args.index(f"--next-{cut}")
    args[at : at + 2] = [] if how == "missing" else [args[at], "  "]
    _not_recorded(desk, args, f"--next-{cut}")


def _not_recorded(desk: Desk, args: list[str], why: str) -> None:
    desk.ok("taken", "--note", "x")
    before = desk.file.read_bytes()
    raw = ["result", "--none", "--text", "x", "--searched-none", "--data", "a"]
    result = desk.run(*raw, "--gap", "b", *args, plain=True)
    assert result.returncode == 64 and why in result.stderr
    assert desk.file.read_bytes() == before


@pytest.mark.parametrize(
    ("args", "why"),
    [
        ([], "下一批缺"),
        (["--no-next", " "], "--no-next 不能是空的"),
        ([*_batch("c", HOUR), "--no-next", "沒有"], "不能和"),
        (_batch("c", 0), "已經過了"),
        (_batch("c", -HOUR), "已經過了"),
        (_batch("c", 61 * 24 * HOUR), "60 天"),
        ([*_batch("c", HOUR)[:-1], "9999-12-31T20:00Z"], "60 天"),
        ([*_batch("c", HOUR)[:-1], "明天"], "--next-at 要寫成"),
        (_batch("a", HOUR, gap="b"), "以前查過"),
        (_batch("Ａ", HOUR, gap=" B"), "以前查過"),
        ([*_batch("a", HOUR, gap="b"), "--next-basis", " "], "--next-basis"),
    ],
)
def test_a_next_batch_that_cannot_be_records_nothing(desk: Desk, args, why) -> None:
    _not_recorded(desk, args, why)


def test_a_then_b_then_a_needs_a_new_basis(desk: Desk) -> None:
    """The round's own data and gap come from the batch the request named."""
    _round(desk, 0, *_batch("乙", 60), "--data", "甲、丙", "--gap", "缺 X")
    desk.ok("send", at=60)
    again = ["result", "--none", "--text", "x", "--searched", "乙"]
    a = _batch("甲", 180, gap="缺X")
    result = desk.run(*again, *a, at=120, plain=True)
    assert result.returncode == 64 and "以前查過" in result.stderr
    assert desk.types()[-1] == "sent"
    desk.ok(*again, *a, "--next-basis", "2026Q3 財報", at=120, plain=True)
    [*_, last] = _records(desk)
    assert last["data"] == "乙" and last["next"]["basis"] == "2026Q3 財報"
    desk.ok("send", at=180)
    assert "- 新依據：2026Q3 財報" in desk.messages()[-1][3]
    # Used up by this round: the same words are no new basis.
    b = [*_batch("甲", 300, gap="缺 X"), "--next-basis", "2026Q3 財報"]
    result = desk.run(
        "result", "--none", "--text", "x", "--searched-none", *b, at=240, plain=True
    )
    assert result.returncode == 64 and "用過的" in result.stderr


def test_a_round_about_nothing_known_must_say_it(desk: Desk) -> None:
    desk.ok("taken", "--note", "x")
    args = ["result", "--none", "--text", "x", "--searched-none", "--no-next", "無"]
    result = desk.run(*args, plain=True)
    assert result.returncode == 64 and "--data、--gap" in result.stderr


def test_a_full_day_names_a_batch_of_another(desk: Desk) -> None:
    _round(desk, 0, *_classes("a", "b", "c"))
    desk.ok("taken", "--note", "x", at=60)
    args = ["result", "--none", "--text", "x", *_classes("d", "e", "f")]
    result = desk.run(*args, *_batch("丁", HOUR), at=60)
    assert result.returncode == 64 and "明天以後" in result.stderr
    desk.ok(*args, *_batch("丁", 5 * HOUR), at=60)


def test_a_batch_whose_time_has_come_is_asked_for(desk: Desk) -> None:
    """In the same state, on the same day, once, with the four fields."""
    _round(desk, 0, *_batch("保固負債", HOUR), *_classes("a", "b"))
    assert desk.listed(HOUR - 60) == [] and _woken(desk, HOUR - 60) == []
    [line] = desk.printed(HOUR)
    assert line.endswith("topic_request.py send") and "下一批：保固負債" in line
    desk.ok("send", at=HOUR)
    body = desk.messages()[0][3]
    assert "今天還能實查 4 類" in body
    for text in ("- 資料：保固負債", "- 缺口：缺每檔", "- 負責人：GPT-assistant"):
        assert text in body
    assert "- 接手時間：2026-10-25 21:00（台北）" in body
    assert desk.listed(HOUR)[0].startswith("找題等接手：")


@pytest.mark.parametrize("taken_at", [60, HOUR])
def test_a_batch_somebody_took_up_is_not_listed(desk: Desk, taken_at: int) -> None:
    _round(desk, 0, *_batch("保固負債", HOUR))
    assert "指定的下一批：保固負債" in desk.ok("taken", "--note", "x", at=taken_at)
    assert desk.listed(HOUR)[0].startswith("找題中：") and _woken(desk, HOUR) == []


def test_a_batch_nobody_finished_is_named_again(desk: Desk) -> None:
    """Taken up, no result for a day: as if never made."""
    _round(desk, 0, *_batch("保固負債", 60))
    desk.ok("taken", "--note", "x", at=60)
    [line] = desk.listed(60 + 24 * HOUR)
    assert "下一批：保固負債" in line


# --- accepted, or not --------------------------------------------------------------------


def test_a_request_is_a_search_once_accepted(desk: Desk) -> None:
    desk.ok("send")
    sent = _records(desk)[0]["request_id"]
    [line] = desk.listed(2 * HOUR - 1)
    assert line.startswith("找題等接手：") and "accept" in line
    desk.ok("accept", "--note", "接手", at=HOUR)
    assert desk.types() == ["sending", "sent", "accepted"]
    assert desk.listed(HOUR + 60)[0].startswith("找題中：GPT-assistant 已接手")
    assert desk.run("accept", at=HOUR + 60).returncode == 3
    assert _woken(desk, HOUR, 20 * HOUR) == []
    # The 24 hours count from there.
    assert desk.listed(25 * HOUR - 1)[0].startswith("找題中：")
    assert desk.listed(25 * HOUR) == [ASK]
    assert _records(desk)[-1]["request_id"] == sent


def test_nobody_accepts_and_the_coordinator_takes_it_up(desk: Desk) -> None:
    """An acceptance that comes later is refused, with who searches (8180890127)."""
    _round(desk, -10 * HOUR, *_batch("保固負債", -9 * HOUR))
    at = -9 * HOUR  # 11:00
    desk.ok("send", at=at)
    late = at + 2 * HOUR
    [line] = desk.listed(late)
    assert line.startswith("找題沒有人接：") and TAKE in line
    assert "沒有人接" in desk.ok("send", at=late) and len(desk.messages()) == 1
    assert "指定的下一批：保固負債" in desk.ok("taken", "--note", "統籌補位", at=late)
    before = desk.file.read_bytes()
    result = desk.run("accept", at=late + 60)
    assert result.returncode == 3 and "統籌補位" in result.stderr
    assert desk.file.read_bytes() == before
    desk.ok("result", "--none", "--text", "沒有", at=late + 120)
    assert desk.run("accept", at=late + 180).returncode == 3
    _explore(desk, late + 180)  # local work, no second message
    # A result recorded twice has nothing to end, and counts no class again.
    again = ["result", "--none", "--text", "x", *_classes("a", "b", "c")]
    before = desk.file.read_bytes()
    assert desk.run(*again, at=late + 240).returncode == 3
    assert desk.file.read_bytes() == before


def test_accepting_nothing_records_nothing(desk: Desk) -> None:
    assert desk.run("accept").returncode == 3 and desk.types() == []


def test_a_request_of_unknown_outcome_can_be_accepted(desk: Desk) -> None:
    (desk.h.fake / "mode").write_text("deaf")
    (desk.h.fake / "show_mode").write_text("fails")
    assert desk.run("send").returncode == 4
    desk.ok("accept", at=300)
    assert desk.listed(300)[0].startswith("找題中：")


# --- AC-4: the monitor wakes the coordinator ---------------------------------------------


def test_a_new_day_wakes_once(desk: Desk) -> None:
    _round(desk, 0)
    local = _explore(desk)
    assert _woken(desk, 60, 4 * HOUR - 60) == [local, f"unclaimed:{local}"]
    first = "day:2026-10-26"
    assert _woken(desk, 4 * HOUR, 4 * HOUR + 60, 13 * HOUR) == [
        local,
        f"unclaimed:{local}",
        first,
    ]
    # Not acted on: the day after is another request.
    assert _woken(desk, 28 * HOUR, 29 * HOUR) == [
        local,
        f"unclaimed:{local}",
        first,
        "day:2026-10-27",
    ]


def test_a_batch_whose_time_has_come_wakes_once(desk: Desk) -> None:
    _round(desk, 0, *_batch("保固負債", HOUR))
    desk.listed()
    key = f"next:{_records(desk)[0]['request_id']}"
    assert _woken(desk, HOUR - 60) == []
    assert _woken(desk, HOUR, HOUR + 60) == [key]


def test_a_batch_of_midnight_is_one_event(desk: Desk) -> None:
    _round(desk, 0, *_batch("保固負債", 4 * HOUR))
    desk.listed()
    key = f"next:{_records(desk)[0]['request_id']}"
    assert _woken(desk, 4 * HOUR, 5 * HOUR) == [key]


@pytest.mark.parametrize("second", [False, True])
def test_a_request_not_accepted_wakes_once(desk: Desk, second: bool) -> None:
    """SECOND: the day's requests are used up, which does not hold this back (8180890127)."""
    start = -10 * HOUR
    if second:
        desk.ok("send", at=start - 60)
        desk.ok("result", "--proposal", "--text", "x", at=start - 60)
        desk.comment("決定：不開")
    desk.ok("send", at=start)
    key = f"accept:{_records(desk)[-1]['request_id']}"
    late = start + 2 * HOUR
    assert _woken(desk, late - 1) == []
    assert _woken(desk, late, late + 60, late + HOUR) == [key]


def test_an_accepted_request_wakes_nobody(desk: Desk) -> None:
    desk.ok("send", at=-10 * HOUR)
    desk.ok("accept", at=-9 * HOUR)
    assert _woken(desk, -8 * HOUR, -5 * HOUR) == []


def _due_now(desk: Desk, kind: str) -> int:
    """All but the thing that holds it back is there for an event of KIND; when. The next
    batch and the request are of 20:00, the new day begins at 0:00."""
    if kind == "accept":
        desk.ok("send", at=-2 * HOUR)
        return 0
    _round(desk, -HOUR, *(_batch("保固負債", 0) if kind == "next" else []))
    desk.listed(-HOUR)
    return 0 if kind == "next" else 5 * HOUR


KINDS = ["day", "next", "accept"]


@pytest.mark.parametrize("kind", KINDS)
def test_nobody_is_woken_while_github_is_not_read(desk: Desk, kind: str) -> None:
    at = _due_now(desk, kind)
    desk.h.write("gh_questions_fails", "")
    desk.listed(at)
    assert _woken(desk, at) == []
    (desk.h.fake / "gh_questions_fails").unlink()
    desk.listed(at)
    assert [k.split(":")[0] for k in _woken(desk, at)] == [kind]


@pytest.mark.parametrize("kind", KINDS)
def test_nobody_is_woken_for_a_list_with_candidates(desk: Desk, kind: str) -> None:
    at = _due_now(desk, kind)
    desk.publish(body=_body("候選"))
    desk.listed(at)
    assert _woken(desk, at) == []


@pytest.mark.parametrize("kind", KINDS)
def test_nobody_is_woken_with_the_classes_used_up(desk: Desk, kind: str) -> None:
    at = _due_now(desk, kind)
    day = "2026-10-26" if kind == "day" else "2026-10-25"
    for n in (1, 2):  # recorded before, as if by hand
        old = _records(desk)[0]
        stamp = {"request_id": f"old{n}", "at": "2026-10-20T00:00:00Z"}
        taken = {"type": "taken", "state": old["state"], "note": "x", **stamp}
        ended = {"type": "result", "outcome": "proposal", "text": "x", **stamp}
        ended.update(searched=["a", "b", "c"], searched_on=day)
        text = "".join(json.dumps(r) + "\n" for r in (taken, ended))
        desk.file.write_text(text + desk.file.read_text("utf-8"), encoding="utf-8")
    assert _woken(desk, at) == []


@pytest.mark.parametrize("kind", ["next", "accept"])
def test_the_daily_window_holds_it_to_its_end(desk: Desk, kind: str) -> None:
    window = 90 * 60  # 21:30
    if kind == "accept":
        desk.ok("send", at=window - 2 * HOUR)
    else:
        _round(desk, 0, *_batch("保固負債", window))
        desk.listed()
    assert _woken(desk, window, 2 * HOUR) == []
    assert [k.split(":")[0] for k in _woken(desk, 3 * HOUR + 1800)] == [kind]


def test_requests_used_up_allow_only_local_exploration(desk: Desk) -> None:
    for n in range(2):
        desk.comment(f"決定：{n}")
        desk.ok("send", at=n * 60)
        desk.ok("result", "--none", "--text", "x", *_batch("丁", 600), at=n * 60)
    desk.listed(600)
    assert "今天已請 2 次" in desk.listed(600)[0]
    assert _woken(desk, 600) == [_explore(desk, 600)]
    assert desk.run("send", at=600).returncode == 1


def test_what_the_monitor_cannot_read_costs_no_other_event(desk: Desk) -> None:
    """Said by patrol.sh; no state yet is nothing to say."""
    assert _woken(desk, 0) == []
    assert "找題叫醒" not in " ".join(desk.printed())
    desk.file.write_text("{half\n", encoding="utf-8")
    assert _woken(desk, 4 * HOUR) == []
    assert any("找題叫醒：判定不了" in line for line in desk.printed())
    desk.file.unlink()
    (desk.h.data / "logs/topic-state.json").write_text("[]", "utf-8")
    assert _woken(desk, 5 * HOUR) == []


# --- AC-5 --------------------------------------------------------------------------------


def test_ten_rounds_in_a_day_look_up_six_classes(desk: Desk) -> None:
    """Asked for, proposed, refused: whoever begins a round, the tool stops at 2 requests
    and 6 classes."""
    done = 0
    for turn in range(10):
        at = -10 * HOUR + turn * 600
        if desk.run("send", at=at).returncode == 0:
            desk.ok("accept", at=at)
        elif desk.run("taken", "--note", "x", at=at).returncode:
            assert done == 6
            continue
        new = [f"第 {turn} 輪 {n}" for n in range(min(2, 6 - done))]
        done += len(new)
        desk.comment(f"決定：第 {turn} 題不開")
        args = ["result", "--proposal", "--text", "提了一題", *_classes(*new)]
        desk.ok(*args, at=at)
    assert done == 6 and len(desk.messages()) == 2
    assert desk.types().count("result") == 3


def test_a_send_and_a_taken_at_the_same_time_make_one_search(desk: Desk) -> None:
    (desk.h.fake / "mode").write_text("slow")
    commands = [["send"], ["taken", "--note", "自己先找"]]
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda c: desk.run(*c), commands))
    assert results[0].returncode == 0 and results[1].returncode in (0, 3, 4)
    begun = [t for t in desk.types() if t in ("sending", "taken")]
    assert len(begun) == 1 and len(desk.messages()) == (begun == ["sending"])


def test_item61_single_claim(desk: Desk) -> None:
    desk.ok("send")
    rid = _records(desk)[-1]["request_id"]
    assert f"claim --event request:{rid}" in desk.messages()[0][3]
    args = ["claim", "--event", f"request:{rid}", "--note", "方向", "--owner"]
    with ThreadPoolExecutor(2) as pool:
        results = list(
            pool.map(lambda owner: desk.run(*args, owner), ("371c06d4", "e7ed6168"))
        )
    assert sorted(r.returncode for r in results) == [0, 3]
    assert sum("領取成功" in r.stdout for r in results) == 1
    assert desk.run("accept").returncode == 3
    assert desk.run("taken", "--note", "補位").returncode == 3
    assert desk.types().count("accepted") == 1
    stop = "無新方向，隔日起有新證據再重開"
    assert stop in desk.ok(
        "result", "--none", "--text", "未通過", "--request-id", rid, "--no-next", stop
    )
    assert _records(desk)[-1]["no_next"] == stop
    assert desk.run(*args, "B").returncode == 3


def test_item68_continue_once(desk: Desk) -> None:
    desk.ok("send")
    desk.ok("result", "--none", "--text", "第一批", *_classes("一", "二"))
    desk.comment("決定：第二批")
    desk.ok("send")
    desk.ok("result", "--none", "--text", "第二批", *_classes("三"))
    desk.ok(
        "claim",
        "--owner",
        "GPT-assistant",
        "--event",
        "item:68@2026-12-30T13:00",
        "--note",
        "同產業",
    )
    rid = _records(desk)[-1]["request_id"]
    args = [
        "result",
        "--none",
        "--text",
        "否決",
        "--request-id",
        rid,
        *_batch("集合競價", 60)[:-1],
        "now",
    ]
    assert desk.run(*args, at=2 * HOUR).returncode == 1
    assert (
        desk.run(*["別人" if v == "GPT-assistant" else v for v in args]).returncode == 3
    )
    old = desk.body
    desk.publish(body=_body("候選"))
    assert desk.run(*args).returncode == 1
    desk.publish(body=old)
    output = desk.ok(*args)
    assert "最多實查 3 類" in output and _records(desk)[-1]["request_id"] in output
    assert desk.run(*args).returncode == 3
    assert (
        desk.run(
            "claim",
            "--owner",
            "GPT-assistant",
            "--event",
            "item:69@2026-12-30T13:00",
            "--note",
            "重送",
        ).returncode
        == 3
    )
    assert len(desk.messages()) == 2
    assert _records(desk)[-1]["batch"]["data"] == "集合競價"
    finish = [
        "result",
        "--none",
        "--text",
        "額滿",
        "--request-id",
        _records(desk)[-1]["request_id"],
        *_classes("四", "五", "六"),
    ]
    assert desk.run(*finish, *_batch("不同", 60)[:-1], "now").returncode == 64
    desk.ok(*finish, "--no-next", "六類已滿，明日有新資料重開")
    assert desk.types()[-1] == "result" and _woken(desk, 60) == []


def test_claim_failure_wakes_once_and_fences_late_result(desk: Desk) -> None:
    desk.ok(
        "claim",
        "--owner",
        "GPT-assistant",
        "--event",
        "item:61@2026-12-30T13:00",
        "--note",
        "A",
        at=-10 * HOUR,
    )
    rid = _records(desk)[-1]["request_id"]
    assert _woken(desk, -9 * HOUR) == []
    assert _woken(desk, -8 * HOUR, -7 * HOUR) == [f"check:{rid}"]
    desk.ok(
        "result",
        "--none",
        "--request-id",
        rid,
        "--text",
        "中斷",
        "--no-next",
        "查明中斷後由統籌接手",
    )
    desk.ok("taken", "--note", "統籌補位")
    assert (
        desk.run("result", "--none", "--request-id", rid, "--text", "遲到").returncode
        == 3
    )


def test_claim_expiry_and_daily(desk: Desk) -> None:
    args = [
        "claim",
        "--owner",
        "A",
        "--event",
        "issue:1916@2026-10-25T11:50:00Z",
        "--note",
        "方向",
    ]
    assert desk.run(*args, at=2 * HOUR).returncode == 1
    desk.ok(*args)
    rid = _records(desk)[-1]["request_id"]
    assert desk.run(*args, at=DAY).returncode == 3
    desk.ok("taken", "--note", "統籌補位", at=DAY)
    desk.ok("result", "--none", "--text", "結束", at=DAY)
    assert (
        desk.run(
            "result", "--none", "--request-id", rid, "--text", "遲到", at=DAY
        ).returncode
        == 3
    )


@pytest.mark.parametrize(
    "first,second",
    [
        ("item:68@2026-12-30T13:00", "item:68@2026-12-30T19:00"),
        ("issue:1916@2026-10-25T11:50:00Z", "issue:1916@2026-10-26T01:00:00Z"),
    ],
)
def test_claim_once_per_trigger(desk: Desk, first: str, second: str) -> None:
    args = ["claim", "--owner", "A", "--note", "方向", "--event"]
    assert desk.run(*args, first.split("@")[0]).returncode == 64
    desk.ok(*args, first)
    rid = _records(desk)[-1]["request_id"]
    desk.ok("result", "--none", "--text", "完", "--request-id", rid)
    assert desk.run(*args, first).returncode == 3
    desk.ok(*args, second, at=6 * HOUR)
    assert _records(desk)[-1]["request_id"] != rid


def test_claim_carries_basis(desk: Desk) -> None:
    batch = [*_batch("來源甲", HOUR), "--next-basis", "新增季報"]
    _round(desk, 0, *batch)
    out = desk.ok(
        "claim", "--owner", "A", "--note", "查重", "--event", "item:68@2026-12-30T13:00"
    )
    assert "接的是上一輪指定的下一批：來源甲" in out
    rid = _records(desk)[-1]["request_id"]
    result = desk.run(
        "result",
        "--none",
        "--text",
        "不開",
        "--request-id",
        rid,
        "--searched-none",
        *batch,
        at=60,
        plain=True,
    )
    assert result.returncode == 64 and "用過的" in result.stderr


def test_claim_candidates_daily_and_note(desk: Desk) -> None:
    args = [
        "claim",
        "--owner",
        "A",
        "--note",
        "字" * 500,
        "--event",
        "item:68@2026-12-30T13:00",
    ]
    old = desk.body
    desk.publish(body=_body("候選"))
    assert desk.run(*args).returncode == 1 and desk.types() == []
    desk.publish(body=old)
    desk.ok(*args)
    rid = _records(desk)[-1]["request_id"]
    line = desk.listed()[0]
    assert "字" * 61 not in line and f"--request-id {rid}" in line
    assert _woken(desk, 2 * HOUR) == []
    assert _woken(desk, 4 * HOUR) == [f"check:{rid}"]


def test_taken_owner_can_continue(desk: Desk) -> None:
    assert "只有舊版" in desk.ok("send")
    assert "只有舊版" in desk.listed()[0]
    out = desk.ok("taken", "--owner", "GPT-assistant", "--note", "補位", at=4 * HOUR)
    rid = _records(desk)[-1]["request_id"]
    assert f"--request-id {rid}" in out
    args = ["result", "--none", "--text", "回報"]
    assert desk.run(*args, at=4 * HOUR).returncode == 3
    desk.ok(
        *args, "--request-id", rid, *_batch("乙", 6 * HOUR)[:-1], "now", at=4 * HOUR
    )


def test_dec31_stall_unique_exploration_and_restart(desk: Desk) -> None:
    """08:44 Taipei, #1314 8239658193 / 8239664175. No real GitHub or Orca."""
    at = _then(31, 8) + 44 * 60
    restart = at + 5 * DAY + 8 * HOUR + 16 * 60
    for i in range(2):
        desk.comment(f"決定：第 {i} 批")
        desk.ok("send", at=at - 600 + i)
        desk.ok(
            "result",
            "--none",
            "--text",
            "不開",
            *_classes(*(["甲", "乙"] if i == 0 else ["丙"])),
            at=at - 600 + i,
        )
    desk.publish(
        comments=[
            {"url": f"{LIST_URL}8239658193", "body": "決定：兩題不開" + MARK},
            {"url": f"{LIST_URL}8239664175", "body": "回報：六處沒變" + MARK},
        ]
    )
    monthly = _batch("#699 月檢", restart, "月檢新量測")
    _round(desk, at - 1, *monthly)
    event = _explore(desk, at)
    [line] = desk.printed(at)
    assert event in line and "還能實查 3 類" in line and "#699 月檢" in line
    assert _woken(desk, at, at + 60, at + 2 * HOUR, at + 3 * HOUR) == [
        event,
        f"unclaimed:{event}",
    ]
    assert desk.run("send", at=at).returncode == 1

    def claim(owner):
        return desk.run(
            "claim",
            "--event",
            event,
            "--owner",
            owner,
            "--note",
            "比對未覆蓋缺口",
            at=at + 3 * HOUR,
        ).returncode

    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(claim, ["A", "B"])) == [0, 3]
    active = _records(desk)[-1]
    assert "batch" not in active and len(desk.messages()) == 2
    assert "找題中" in desk.listed(at + 3 * HOUR)[0]
    finish = [
        "result",
        "--request-id",
        active["request_id"],
        "--none",
        "--text",
        "無新證據",
    ]
    end = at + 3 * HOUR + 60
    assert desk.run(*finish, at=end).returncode == 64
    desk.ok(*finish, "--blocked", "新來源缺歷史日期", *monthly, at=end)
    blocked = _records(desk)[-1]
    assert claim("C") == 3
    assert "新來源缺歷史日期" in desk.listed(end + DAY)[0]
    assert "沒有再送" in desk.ok("send", at=end + DAY)
    assert len(_woken(desk, *range(end, end + DAY + 1, HOUR))) == 2
    assert _woken(desk, restart, restart + 60, restart + HOUR) == [
        event,
        f"unclaimed:{event}",
        f"next:{blocked['request_id']}",
    ]
    assert len(desk.messages()) == 2


def test_blocked_autonomous_claim_needs_new_decision(desk: Desk) -> None:
    _round(desk, 0, "--blocked", "新來源缺歷史日期", *_batch("新版日曆", 2 * DAY))
    args = [
        "claim",
        "--event",
        "item:80@2026-10-25T20:00",
        "--owner",
        "A",
        "--note",
        "方向",
    ]
    assert desk.run(*args).returncode == 3
    assert desk.run("taken", "--note", "自主").returncode == 3
    desk.comment("回報：六處沒變")
    assert "找題阻塞" in desk.listed()[0]
    assert _woken(desk, 0, DAY) == []
    desk.comment("決定：新來源已補歷史日期")
    assert "要請" in desk.listed()[0]
    [event] = _woken(desk, 0, 60)
    assert event.startswith("empty:")
    desk.ok(*args)


def test_exploration_rechecks_slots_and_daily(desk: Desk) -> None:
    _round(desk, 0)
    event = _explore(desk)
    args = ["claim", "--event", event, "--owner", "A", "--note", "方向"]
    assert desk.run(*args, at=2 * HOUR).returncode == 1
    assert _woken(desk, 2 * HOUR) == []
    desk.publish(research=[20, 21])
    assert desk.run(*args).returncode == 3
    assert _woken(desk, 0) == []
    desk.publish(body=_body("候選"), research=[])
    assert desk.run(*args).returncode == 1
    assert _woken(desk, 0) == []


def test_blocked_monthly_batch_can_be_postponed_only_unchanged(desk: Desk) -> None:
    data, gap = "#699 2026-12 月檢", "月檢新量測"
    blocked = ["--blocked", "月檢尚未公布"]
    _round(desk, 0, *blocked, *_batch(data, HOUR, gap))
    desk.ok("taken", "--note", "核對月檢", at=HOUR)
    assert _records(desk)[-1]["batch"]["data"] == data
    result = ["result", "--none", "--text", "尚未公布"]
    same = _batch(data, DAY, gap)
    for args in (
        ["--searched-none", *same],
        [*blocked, "--searched", "月檢文獻", *same],
        [*blocked, "--searched-none", *_batch("資料", DAY, "缺口")],
    ):
        refused = desk.run(*result, *args, at=HOUR, plain=True)
        assert refused.returncode == 64 and "以前查過" in refused.stderr
    desk.ok(*result, *blocked, "--searched-none", *same, at=HOUR, plain=True)
    ended = _records(desk)[-1]
    assert ended["data"] == data and ended["gap"] == gap
    assert ended["searched"] == [] and "basis" not in ended["next"]
    assert _woken(desk, HOUR, DAY - 60) == []
    assert _woken(desk, DAY, DAY + 60) == [f"next:{ended['request_id']}"]


# --- #1991: what the messages say to write is taken, and the batch planned is kept --------

MONTHLY = "#699 2026-12 月檢", "月檢新量測"


def _planned(desk: Desk, at: int) -> list[str]:
    """MONTHLY is the next batch, due at AT, and the day's request is answered."""
    monthly = _batch(MONTHLY[0], at, MONTHLY[1])
    _round(desk, 0, *monthly)
    return monthly


def _claimed(desk: Desk, at: int = 0) -> tuple[str, list[str]]:
    """What claim printed for the exploration that is due, and the start of its result."""
    event = _explore(desk, at)
    out = desk.ok("claim", "--event", event, "--owner", "A", "--note", "方向", at=at)
    rid = _records(desk)[-1]["request_id"]
    return out, ["result", "--request-id", rid, "--text", "x", "--searched-none"]


def test_an_exploration_whose_topic_is_a_candidate_ends_as_the_messages_say(
    desk: Desk,
) -> None:
    """AC-1: every refusal names a way that is taken."""
    _round(desk, 0)
    _, end = _claimed(desk)
    desk.publish(body=_body("候選"))
    about = ["--data", "新資料", "--gap", "新缺口"]
    later = _batch("乙", 60)
    for args, code in (
        (["--none", "--no-next", "已寫成候選"], 64),
        (["--proposal", *later[:-1], "now"], 1),
        (["--proposal", "--blocked", "等開單", *later], 64),
    ):
        refused = desk.run(*end, *about, *args, plain=True)
        assert refused.returncode == code
        assert "--proposal --no-next <理由>" in refused.stderr
    desk.ok(*end, *about, "--proposal", "--no-next", "已寫成候選", plain=True)
    last = _records(desk)[-1]
    assert (last["outcome"], last["no_next"]) == ("proposal", "已寫成候選")
    assert desk.listed() == []


def test_a_batch_not_due_yet_is_not_put_off(desk: Desk) -> None:
    """AC-2: taken up early, it cannot be moved on; once its time has come, it can."""
    _planned(desk, HOUR)
    desk.ok("taken", "--note", "核對月檢", at=60)
    args = ["result", "--none", "--text", "x", "--searched-none", "--blocked", "未公布"]
    args += _batch(MONTHLY[0], DAY, MONTHLY[1])
    refused = desk.run(*args, at=HOUR - 60, plain=True)
    assert refused.returncode == 64 and "以前查過" in refused.stderr
    desk.ok(*args, at=HOUR, plain=True)


def test_a_batch_looked_at_too_early_is_put_back(desk: Desk) -> None:
    same = _planned(desk, HOUR)
    desk.ok("taken", "--note", "核對月檢", at=60)
    args = ["result", "--none", "--text", "x", "--searched-none", *same]
    refused = desk.run(*args, at=120, plain=True)
    assert refused.returncode == 64 and "以前查過" in refused.stderr
    desk.ok(*args, "--blocked", "未公布", at=120, plain=True)


def test_a_batch_put_off_once_is_kept_by_another_round(desk: Desk) -> None:
    """AC-2: as it was only; another time, or looked up by this round, needs a basis."""
    blocked = ["--blocked", "未公布"]
    _round(desk, 0, *blocked, *_batch(MONTHLY[0], HOUR, MONTHLY[1]))
    desk.ok("taken", "--note", "核對月檢", at=HOUR)
    same = _batch(MONTHLY[0], DAY, MONTHLY[1])
    args = ["result", "--none", "--text", "x"]
    desk.ok(*args, "--searched-none", *blocked, *same, at=HOUR, plain=True)
    desk.comment("決定：先查別的")
    desk.ok("taken", "--note", "別的方向", at=HOUR + 60)
    other = ["--data", "別的資料", "--gap", "別的缺口"]
    moved = _batch(MONTHLY[0], DAY + 60, MONTHLY[1])
    for more in (
        [*other, "--searched-none", *moved],
        ["--searched", "月檢文獻", *same],  # about the batch itself
        ["--searched-none", *same],
    ):
        refused = desk.run(*args, *more, at=HOUR + 60, plain=True)
        assert refused.returncode == 64 and "以前查過" in refused.stderr
    desk.ok(*args, *other, "--searched", "別的", *same, at=HOUR + 60, plain=True)
    assert _records(desk)[-1]["next"]["data"] == MONTHLY[0]


def test_a_claim_prints_the_batch_to_copy(desk: Desk) -> None:
    """AC-3: pasted as printed, basis and all, it is the same batch."""
    _round(desk, 0, *_batch("甲'乙", DAY, "缺 口"), "--next-basis", "2026Q3 財報")
    before = _records(desk)[-1]["next"]
    out, end = _claimed(desk)
    [line] = [x for x in out.splitlines() if "記結果時照抄" in x]
    copied = shlex.split(line.split("照抄：")[1])
    assert copied[::2] == [
        f"--next-{n}" for n in ("data", "gap", "owner", "at", "basis")
    ]
    about = ["--data", "別的", "--gap", "別的缺口"]
    desk.ok(*end, *about, "--proposal", *copied, plain=True)
    assert _records(desk)[-1]["next"] == before


def test_a_claim_with_no_batch_to_come_prints_none(desk: Desk) -> None:
    _round(desk, 0)
    assert "照抄" not in _claimed(desk)[0]


def test_a_batch_left_out_is_said(desk: Desk) -> None:
    _planned(desk, DAY)
    _, end = _claimed(desk)
    about = ["--data", "別的", "--gap", "別的缺口"]
    done = desk.run(*end, *about, "--proposal", "--no-next", "有題目", plain=True)
    assert done.returncode == 0 and "沒有帶下去" in done.stderr
    assert MONTHLY[0] in done.stderr


@pytest.mark.parametrize("at", [HOUR, 5 * HOUR])
def test_a_restart_is_checked_before_anything_is_sent(desk: Desk, at: int) -> None:
    """AC-3: the day it is due, and the day after (the reminder of a new day)."""
    batch = _batch("資料" * 60, HOUR, "缺口" * 60)
    _round(desk, 0, "--blocked", "月檢尚未公布" + "等" * 200, *batch)
    desk.listed(at)
    assert len(_woken(desk, at)) == 1
    lines = (desk.h.data / "logs/events.jsonl").read_text("utf-8").splitlines()
    [event] = [e for e in map(json.loads, lines) if e.get("kind") == "topic_due"]
    for text in (event["summary"], desk.listed(at)[0]):
        assert "月檢尚未公布" in text and "send" not in text and "再請" not in text
        assert text.index(TAKE.split(" --")[0]) < text.index("順延")
        assert text.endswith("才查重提案")


def test_decisions_of_a_day_wake_once_for_an_empty_list(desk: Desk) -> None:
    """AC-4: again only after candidates came and went, or other research Issues; a read
    that failed in between is neither."""

    def poll(at: int) -> int:
        desk.listed(at)
        return len(_woken(desk, at))

    assert poll(0) == 1
    [event] = _woken(desk, 0)
    assert event.startswith("empty:2026-10-25:")
    for n in range(1, 4):
        desk.comment(f"決定：第 {n} 題不開")
        assert poll(n * 60) == 1
    desk.h.write("gh_questions_fails", "")
    assert poll(300) == 1
    (desk.h.fake / "gh_questions_fails").unlink()
    assert poll(360) == 1
    old = desk.body
    desk.publish(body=_body("候選"))
    assert poll(420) == 1
    desk.publish(body=old)
    assert poll(480) == 2 and poll(540) == 2
    desk.publish(research=[21])
    assert poll(600) == 3
    desk.publish(research=[])
    assert poll(660) == 4 and poll(720) == 4


def test_a_state_kept_before_1991_wakes_no_second_time(desk: Desk) -> None:
    desk.listed()
    path = desk.h.data / "logs/topic-state.json"
    doc = json.loads(path.read_text("utf-8"))
    doc.pop("seen", None)
    path.write_text(json.dumps(doc), encoding="utf-8")
    first = _woken(desk, 0)
    desk.listed(60)
    assert _woken(desk, 60) == first and len(first) == 1


def test_a_request_not_seen_to_arrive_can_be_claimed(desk: Desk) -> None:
    """PR #1992 review 8244140941: recorded, and exit 0."""
    (desk.h.fake / "mode").write_text("deaf")
    (desk.h.fake / "show_mode").write_text("fails")
    assert desk.run("send").returncode == 4
    rid = _records(desk)[-1]["request_id"]
    args = ["claim", "--event", f"request:{rid}", "--owner", "A", "--note", "方向"]
    out = desk.ok(*args, at=300)
    assert f"領取成功 --request-id {rid}" in out and "照抄" not in out
    assert desk.types() == ["sending", "accepted"]


@pytest.mark.parametrize("basis", [[], ["--next-basis", "2026Q3 財報"]])
def test_a_batch_taken_up_is_put_off_as_printed(desk: Desk, basis: list[str]) -> None:
    """Longer than the reminder shows; only the time is changed."""
    data, gap = "月檢資料" * 20, "月檢缺口" * 20
    _round(desk, 0, "--blocked", "未公布", *_batch(data, HOUR, gap), *basis)
    out = desk.ok("taken", "--note", "核對月檢", "--owner", "A", at=HOUR)
    [line] = [x for x in out.splitlines() if "照抄" in x]
    copied = shlex.split(line.split("）：")[1])
    copied[copied.index("--next-at") + 1] = _stamp(DAY)
    rid = _records(desk)[-1]["request_id"]
    args = ["result", "--none", "--text", "x", "--searched-none", "--request-id", rid]
    desk.ok(*args, "--blocked", "未公布", *copied, at=HOUR, plain=True)
    batch = _records(desk)[-1]["next"]
    assert (batch["data"], batch["gap"]) == (data, gap)
    assert batch.get("basis") == (basis[1] if basis else None)


def test_a_refused_proposal_wakes_once_more(desk: Desk) -> None:
    """The round is over and a request can be made again; a 決定 more is nothing new."""
    desk.listed()
    assert len(_woken(desk, 0)) == 1
    desk.ok("send", at=60)
    desk.comment("決定：這一題不開")
    desk.ok("result", "--proposal", "--text", "提了一題", at=120)
    desk.listed(180)
    [_, second] = _woken(desk, 180)
    assert second.startswith("empty:")
    desk.comment("決定：補充")
    desk.listed(240)
    assert len(_woken(desk, 240)) == 2


def _frozen(*states):
    return _body("完成 #1985", *states).replace(
        "題目 1", "已凍結的五個策略（H2、X4、F2、P2、A1）等權並列"
    )


def _offer(desk, at=0):
    line = desk.listed(at)[0]
    assert (
        "初篩" in line
        and "H2" in line
        and ("研究等待中" in line or "有研究單在途" in line)
    )
    return line.split("--event ")[1].split()[0]


def _screen_claim(desk, key, owner, at=0):
    return desk.run(
        "claim", "--event", key, "--owner", owner, "--note", "先數共同日", at=at
    ).returncode


def test_screen_replay_empty_rejections_no_paper_no_new_data(desk):
    # #1985 and #1989: 0/2, the 1/5 checkpoint is for the old mechanism only.
    desk.publish(body=_frozen())
    _round(desk, 0, "--blocked", "月檢未公布", *_batch("月檢", 5 * DAY))
    original = _records(desk)[-1]["request_id"]
    keys = set()
    for n in range(11):
        key = _offer(desk, n)
        assert key not in keys
        keys.add(key)
        assert _screen_claim(desk, key, "A", n) == 0
        rid = _records(desk)[-1]["request_id"]
        args = [
            "result",
            "--request-id",
            rid,
            "--none",
            "--text",
            "沒有可區別的機制，缺文獻",
        ]
        assert desk.run(*args, "--searched", "公告", at=n).returncode == 64
        desk.ok(*args, at=n)
    assert "月檢未公布" in desk.listed(DAY)[0]
    assert _woken(desk, DAY, 5 * DAY) == ["exhausted:2026-10-26", f"next:{original}"]
    assert not desk.messages()


def test_screen_one_left_unclaimed_cross_chat_expiry(desk):
    desk.publish(body=_frozen("候選"), research=[2004])
    key = _offer(desk)
    assert _woken(desk, 0, 1)[0].startswith(key + ":")
    assert _screen_claim(desk, key, "A") == 0
    assert _screen_claim(desk, key, "B") == 3
    old = _records(desk)[-1]["request_id"]
    late = 2 * HOUR
    args = ["result", "--request-id", old, "--none", "--text", "舊回報"]
    assert desk.run(*args, at=late).returncode == 3
    assert not desk.listed(late)  # daily
    late = 4 * HOUR
    retry = _offer(desk, late)
    assert retry == key + ":retry"
    assert _screen_claim(desk, retry, "B", late) == 0
    assert desk.run(*args, at=late).returncode == 3
    assert _offer(desk, 2 * late) != key
    desk.publish(body=_frozen("候選", "候選"))
    assert not desk.listed(2 * late)
    desk.publish(body=_frozen("候選"), research=[2004, 2005])
    assert not desk.listed(2 * late)


def test_screen_no_owner_and_exhausted_external_budget(desk):
    desk.publish(body=_frozen())
    for n in range(2):
        _round(desk, n - 4 * HOUR, *_classes("a", "b", "c"))
    key = _offer(desk, -4 * HOUR + 2)
    first, late = _woken(desk, -4 * HOUR + 2, 0, 1)
    assert first.startswith(key + ":") and late == "unclaimed:" + first
    assert _screen_claim(desk, key, "owner") == 0
    assert not desk.messages()


def test_screen_one_candidate_does_not_mask_refill_when_another_batch_is_due(desk):
    _round(desk, 0, "--blocked", "待月檢", *_batch("月檢", HOUR))
    desk.publish(body=_frozen("候選"))
    assert _offer(desk, HOUR).startswith("screen:")


def test_screen_daily_and_refilled(desk):
    desk.publish(body=_frozen("候選"))
    key = _offer(desk)
    assert len(_woken(desk, *[i * DAY for i in range(5)])) == 5
    desk.publish(body=_frozen("候選", "候選"))
    desk.listed(4 * DAY + 1)
    desk.publish(body=_frozen())
    assert _offer(desk, 4 * DAY + 2) == key
    assert len(_woken(desk, 4 * DAY + 2)) == 6
    assert _screen_claim(desk, key, "A", at=4 * DAY + 2) == 0
    retry = _offer(desk, 4 * DAY + 4 * HOUR)
    assert _woken(desk, 4 * DAY + 6 * HOUR + 3)[-1].startswith(
        "unclaimed:" + retry + ":"
    )


@pytest.mark.parametrize(
    "cmd",
    [
        ["taken"],
        ["claim", "--owner", "B", "--event", "item:80@2026-10-25T20:00"],
        ["claim", "--owner", "C", "--event", "issue:1916@2026-10-25T11:50:00Z"],
    ],
)
def test_separate_direction_keeps_blocked_restart(desk, cmd):
    _round(desk, 0, "--blocked", "缺日期", *_batch("舊表", DAY, "日期"))
    original = _records(desk)[-1]["request_id"]
    assert (
        desk.run(*cmd, "--note", "另查", "--data", "舊表", "--gap", "日期").returncode
        == 3
    )
    desk.ok(*cmd, "--note", "另查", "--data", "新表", "--gap", "覆蓋")
    rid = _records(desk)[-1]["request_id"]
    done = desk.run(
        "result",
        "--request-id",
        rid,
        "--none",
        "--text",
        "不足",
        "--data",
        "新表",
        "--gap",
        "覆蓋",
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "沒有帶下去" not in done.stderr
    assert "原定的下一批照舊" in done.stdout
    assert _woken(desk, DAY) == [f"next:{original}"]


def test_screen_exhaustion_with_one_candidate(desk):
    desk.publish(body=_body("候選").replace("工具", "初篩"))
    assert "缺可區別" in desk.listed()[0]
    assert _woken(desk, 0, 60, DAY) == ["exhausted:2026-10-25", "exhausted:2026-10-26"]


@pytest.mark.parametrize(
    "cmd", [["taken"], ["claim", "--owner", "B", "--event", "item:80@2026-10-25T20:00"]]
)
def test_no_blocker_explains_unused_direction(desk, cmd):
    output = desk.ok(*cmd, "--note", "盤點", "--data", "新表", "--gap", "覆蓋")
    assert "未採用 --data、--gap" in output
    assert "separate" not in _records(desk)[-1]
