"""The notice sent once a research Issue is closed (#1918): tools/ops/close_notify.py on its
own, what close_task.sh records for it and what patrol.sh prints. orca is a fake that keeps
receipts as Orca 1.4.322 does (the answers copied from #1918 comment 8092545172; "pending"
follows its documentation, never seen). Nothing real is sent."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from test_coordinator_scripts import (
    BASH,
    NOW,
    OPS,
    Harness,
    _json_line,
    _patrol,
    close,  # noqa: F401  (fixture)
    h,  # noqa: F401  (fixture)
    patrol,  # noqa: F401  (fixture)
)

pytestmark = pytest.mark.skipif(
    BASH is None or os.name == "nt", reason="the fakes are bash and shebang scripts"
)

CLOSED_AT = "2026-10-25T11:50:00Z"
KEY = f"1916@{CLOSED_AT}"
CONTENT = (
    "結案單：#1916 短線模型\n結果：不登記\n理由寫在第二行\n下一步：無\n卡住的事：無\n"
)
SENT_BODY = (
    CONTENT
    + "\n結案先核對在途與額度，有新方向立即在管理 checkout 跑 python3.12 tools/ops/topic_request.py claim --event issue:1916@2026-10-25T11:50:00Z --owner <對話ID> --note <方向>，只有領取成功才續查。\n"
)

# <fake>/mode: ok (default); refuse: an error and no receipt; lost: the message is taken,
# then no answer; pending, pending-once: the receipt stays pending (until the next send);
# deaf: no answer and nothing taken. <fake>/show_mode: ok, fails, text, not-ok,
# no-id (a receipt without the message), absent-once (absent, then as ok).
# Receipts are one directory per request id, so two sends at once make one message.
FAKE_ORCA = r"""#!%s
import json, os, sys, time
from pathlib import Path
fake, args = Path(os.environ["FAKE"]), sys.argv[1:]
def text(name, default="ok"):
    p = fake / name
    return p.read_text("utf-8").strip() if p.exists() else default
def option(name):
    return args[args.index(name) + 1]
def reply(doc, code=0):
    print(json.dumps(doc, ensure_ascii=False))
    if code:
        print("error: " + doc["error"]["code"], file=sys.stderr)
    sys.exit(code)
with (fake / "calls.log").open("a", encoding="utf-8") as log:
    log.write(json.dumps(args, ensure_ascii=False) + "\n")
assert args[0] == "orchestration" and "--json" in args
if args[1] == "request-show":
    uid, mode = option("--request"), text("show_mode")
    if mode == "fails":
        reply({"ok": False, "error": {"code": "runtime_unavailable"}}, 1)
    if mode == "text":
        print("not json"); sys.exit(0)
    if mode == "absent-once":
        (fake / "show_mode").write_text("ok")
        reply({"ok": True, "result": {"requestId": uid, "state": "absent"}})
    receipt = fake / "receipts" / uid
    state = text(f"receipts/{uid}/state", "completed") if receipt.is_dir() else "absent"
    state = state.replace("pending-once", "pending")
    result = {"requestId": uid, "state": state, "interpretation": "..."}
    if state == "completed" and mode != "no-id":
        result["receipt"] = {"message": {"id": text(f"receipts/{uid}/id")}}
    reply({"ok": mode != "not-ok", "result": result})
assert args[1] == "send"
uid, mode = option("--retry-request"), text("mode")
body = Path(option("--body-file")).read_bytes().decode("utf-8")
payload = json.dumps([option("--to"), option("--type"), option("--subject"), body, text("terminal")])
if mode == "refuse":
    reply({"ok": False, "error": {"code": "bot_paused", "message": "x"}}, 1)
if mode == "deaf":
    time.sleep(30)
receipt = fake / "receipts" / uid
receipt.parent.mkdir(exist_ok=True)
try:
    receipt.mkdir()
except FileExistsError:
    while not (receipt / "payload").exists():
        time.sleep(0.01)
    if (receipt / "payload").read_text("utf-8") != payload:
        reply({"ok": False, "error": {"code": "request_mismatch", "message": "x"}}, 1)
    if text(f"receipts/{uid}/state") == "pending-once":
        (receipt / "state").write_text("completed")
    if text(f"receipts/{uid}/state") == "pending":
        reply({"ok": False, "error": {"code": "operation_unknown", "message": "x"}}, 1)
else:
    (receipt / "id").write_text("msg_" + uid[:12])
    (receipt / "state").write_text(mode if mode.startswith("pending") else "completed")
    (receipt / "payload").write_text(payload, "utf-8")
    with (fake / "messages.log").open("a", encoding="utf-8") as log:
        log.write(payload + "\n")
    if mode == "slow":
        time.sleep(1)
    if mode == "lost" or mode.startswith("pending"):
        time.sleep(30)
reply({"ok": True, "result": {"messageId": text(f"receipts/{uid}/id"), "next": "..."}})
"""
FAKE_GH = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >>"$FAKE/gh_calls.log"
cat "$FAKE/issue.json"
"""


class Box:
    """A copy of the script with fakes of orca and gh, and its own logs/."""

    def __init__(self, root: Path) -> None:
        self.ops, self.bin, self.fake = root / "ops", root / "bin", root / "fake"
        self.logs = root / "data" / "logs"
        for directory in (self.ops, self.bin, self.fake, self.logs):
            directory.mkdir(parents=True)
        for path in (*OPS.glob("*.py"), OPS / "workflow.json"):
            shutil.copyfile(path, self.ops / path.name)
        self.tool("orca", FAKE_ORCA % sys.executable)
        self.tool("gh", FAKE_GH)
        self.file = self.logs / "close-notify.jsonl"
        self.content = root / "content.md"
        self.content.write_text(CONTENT, encoding="utf-8")
        self.issue()

    def tool(self, name: str, text: str) -> None:
        (self.bin / name).write_text(text, encoding="utf-8")
        (self.bin / name).chmod(0o755)

    def issue(self, closed_at=CLOSED_AT, state="CLOSED", label="research-loop") -> None:
        labels = [{"name": "x"}, {"name": label}]
        doc = {"state": state, "labels": labels, "closedAt": closed_at}
        self.set("issue.json", json.dumps(doc))

    def set(self, name: str, text: str) -> None:
        (self.fake / name).write_text(text, encoding="utf-8")

    def recipient(self, value) -> None:
        path = self.ops / "workflow.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps({**data, "close_notify_to": value}), "utf-8")

    def run(self, *args, at: int = 0, **env) -> subprocess.CompletedProcess:
        return subprocess.run(
            [sys.executable, "-X", "utf8", str(self.ops / "close_notify.py")]
            + [str(a) for a in args]
            + ["--logs", str(self.logs), "--session-id", "sess-1"],
            env={
                **os.environ,
                "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
                "FAKE": str(self.fake),
                "PATROL_NOW": str(NOW + at),
                "CLOSE_NOTIFY_TIMEOUT": "10",
                **env,
            },
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=60,
        )

    def owed(self) -> None:
        result = self.run("add", 1916)
        assert result.returncode == 0, result.stderr

    def send(self, at: int = 0, **env) -> subprocess.CompletedProcess:
        return self.run("send", 1916, "--file", self.content, at=at, **env)

    def lines(self, name: str) -> list:
        path = self.fake / name
        return (
            [json.loads(x) for x in path.read_text("utf-8").splitlines()]
            if (path.exists())
            else []
        )

    def messages(self) -> list:
        return self.lines("messages.log")

    def calls(self, kind: str) -> list:
        return [c for c in self.lines("calls.log") if c[1] == kind]

    def records(self) -> list[dict]:
        if not self.file.exists():
            return []
        return [json.loads(x) for x in self.file.read_text("utf-8").splitlines()]

    def types(self) -> list[str]:
        return [r["type"] for r in self.records()]

    def listed(self, at: int = 0) -> str:
        result = self.run("patrol", NOW + at)
        assert result.returncode == 0, result.stderr
        return result.stdout


@pytest.fixture
def box(tmp_path: Path) -> Box:
    return Box(tmp_path)


# --- the seven cases of AC-2 -------------------------------------------------------------


def test_the_same_notice_run_twice_is_sent_once(box: Box) -> None:
    box.owed()
    first, second = box.send(), box.send()
    assert (first.returncode, second.returncode) == (0, 0), first.stderr
    assert box.messages() == [
        ["bot:GPT-assistant", "handoff", "stock-lab #1916 研究單結案", SENT_BODY, "ok"]
    ]
    pending, sending, sent = box.records()
    assert pending == {
        "type": "pending",
        "key": KEY,
        "issue": 1916,
        "closed_at": CLOSED_AT,
        "at": "2026-10-25T12:00:00Z",
        "session_id": "sess-1",
    }
    assert sent["type"] == "sent" and sent["request_id"] == sending["request_id"]
    assert sent["message_id"].startswith("msg_")
    assert sent["message_id"] in first.stdout and sent["message_id"] in second.stdout
    assert "沒有再送" in second.stdout and len(box.calls("send")) == 1
    # Closing again (close_task.sh rerun) owes nothing new.
    assert "close_notify_already" in box.run("add", 1916).stdout
    assert len(box.records()) == 3 and box.listed() == ""


def test_a_failed_send_goes_out_when_sent_again(box: Box) -> None:
    box.owed()
    box.set("mode", "refuse")
    result = box.send()
    assert result.returncode == 1 and "bot_paused" in result.stderr
    assert box.types() == ["pending", "sending", "failed"] and box.messages() == []
    assert "沒有送到" in box.listed()
    box.set("mode", "ok")
    # At once, and without the file: the recorded text goes out under the same id.
    result = box.run("send", 1916)
    assert result.returncode == 0, result.stderr
    assert [m[3] for m in box.messages()] == [SENT_BODY]
    assert len({r["request_id"] for r in box.records()[1:]}) == 1


def test_an_issue_reopened_and_closed_again_owes_another_notice(box: Box) -> None:
    box.owed()
    assert box.send().returncode == 0
    box.issue(state="OPEN", closed_at=None)
    assert "issue_open" in box.run("add", 1916).stdout
    box.issue(closed_at="2026-10-26T01:00:00Z")
    box.owed()
    assert box.types() == ["pending", "sending", "sent", "pending"]
    assert "#1916 待送（10-26 09:00 結案）" in box.listed()
    assert box.send().returncode == 0 and len(box.messages()) == 2
    assert f"issue:{KEY}" in box.messages()[0][3]
    assert "issue:1916@2026-10-26T01:00:00Z" in box.messages()[1][3]
    ids = {r["request_id"] for r in box.records() if r["type"] == "sending"}
    assert len(ids) == 2


def test_two_runs_at_the_same_time_send_once(box: Box) -> None:
    box.owed()
    box.set("mode", "slow")
    with ThreadPoolExecutor(2) as pool:
        codes = sorted(r.returncode for r in pool.map(lambda _: box.send(), range(2)))
    assert codes in ([0, 4], [0, 0])  # the other one saw it going out, or already sent
    assert len(box.messages()) == 1 and len(box.calls("send")) == 1
    assert box.types() == ["pending", "sending", "sent"]


@pytest.mark.parametrize(
    ("text", "why"),
    [
        (CONTENT.replace("結案單：", "單："), "沒有「結案單：」"),
        (CONTENT.replace("結果：不登記\n理由寫在第二行\n", ""), "沒有「結果：」"),
        (CONTENT.replace("下一步：無\n", ""), "沒有「下一步：」"),
        (CONTENT.replace("卡住的事：無\n", ""), "沒有「卡住的事：」"),
        (CONTENT.replace("下一步：無", "下一步： "), "「下一步：」是空的"),
        (CONTENT + "結果：又一次\n", "「結果：」寫了 2 次"),
        (CONTENT.replace("#1916", "#19160"), "沒有寫到 #1916"),
        (CONTENT.replace("#1916", "1916"), "沒有寫到 #1916"),
        ("前言\n" + CONTENT, "第一行要是四個標題之一"),
        ("", "沒有「結果：」"),
    ],
)
def test_a_field_missing_sends_and_writes_nothing(box: Box, text, why) -> None:
    box.owed()
    box.content.write_text(text, encoding="utf-8")
    result = box.send()
    assert result.returncode == 64 and why in result.stderr
    assert box.types() == ["pending"] and box.lines("calls.log") == []


def test_the_issue_may_be_named_by_its_link(box: Box) -> None:
    box.owed()
    link = "https://github.com/YiCheng0608/stock-lab/issues/1916"
    box.content.write_text(CONTENT.replace("#1916", link), encoding="utf-8")
    assert box.send().returncode == 0


def test_without_a_recipient_nothing_happens(box: Box) -> None:
    box.owed()
    before = box.file.read_bytes()
    box.recipient(None)
    (box.fake / "gh_calls.log").unlink()
    assert box.run("add", 1917).stdout == "" and box.listed() == ""
    result = box.send()
    assert result.returncode == 0 and "沒有設定" in result.stdout
    assert box.file.read_bytes() == before and box.lines("calls.log") == []
    assert not (box.fake / "gh_calls.log").exists()


# --- an outcome that is not known --------------------------------------------------------


def test_a_message_that_arrived_without_an_answer_is_sent(box: Box) -> None:
    """The time-out of a send that was taken: request-show has its message id."""
    box.owed()
    box.set("mode", "lost")
    result = box.send(CLOSE_NOTIFY_TIMEOUT="1.5")
    assert result.returncode == 0, result.stderr
    assert (
        box.types()[-1] == "sent" and box.records()[-1]["message_id"] in result.stdout
    )
    assert len(box.messages()) == 1


@pytest.mark.parametrize("show", ["fails", "text", "not-ok"])
def test_no_readable_answer_is_not_absent(box: Box, show: str) -> None:
    """Decision 8092545172 point 2: only ok and absent is absent; the rest stays unknown."""
    box.owed()
    box.set("mode", "refuse")
    box.set("show_mode", show)
    result = box.send()
    assert result.returncode == 4 and "結果不明" in result.stderr
    assert box.types() == ["pending", "sending"]
    assert "結果不明（10-25 20:00 送出）" in box.listed()
    # Within two minutes it may be another run's; after them the answer is asked first.
    assert box.run("send", 1916, at=119).returncode == 4
    assert len(box.calls("send")) == 1
    assert box.run("send", 1916, at=120).returncode == 4  # still no answer: not sent
    assert len(box.calls("send")) == 1
    box.set("mode", "ok")
    box.set("show_mode", "ok")
    assert box.run("send", 1916, at=300).returncode == 0
    assert len(box.messages()) == 1
    ids = {r["request_id"] for r in box.records() if "request_id" in r}
    assert len(ids) == 1


@pytest.mark.parametrize("mode", ["pending-once", "pending"])
def test_a_pending_request_is_sent_again_once_after_two_minutes(
    box: Box, mode: str
) -> None:
    """Decision 8092545172 point 1: Orca restarted before it wrote the outcome down."""
    box.owed()
    box.set("mode", mode)
    assert box.send(CLOSE_NOTIFY_TIMEOUT="1.5").returncode == 4
    assert box.run("send", 1916, at=60).returncode == 4
    assert len(box.calls("send")) == 1
    result = box.run("send", 1916, at=200)
    assert len(box.calls("send")) == 2 and len(box.messages()) == 1
    if mode == "pending-once":
        assert result.returncode == 0 and box.types()[-1] == "sent"
        return
    assert result.returncode == 4 and "結果不明" in result.stderr
    assert "drop 1916 --reason" in result.stderr
    assert box.run("drop", 1916, "--reason", " ", at=400).returncode == 64
    assert box.run("drop", 1916, "--reason", "對方收到了", at=400).returncode == 0
    assert box.types()[-1] == "dropped" and box.listed() == ""
    assert box.run("send", 1916, at=900).returncode == 0
    assert len(box.calls("send")) == 2


def test_another_coordinator_sending_again_makes_no_second_message(box: Box) -> None:
    """After a handover the terminal is another one: Orca refuses the same id
    (request_mismatch), and the message id comes from the receipt."""
    box.owed()
    box.set("mode", "lost")
    box.set("show_mode", "fails")
    assert box.send(CLOSE_NOTIFY_TIMEOUT="1.5").returncode == 4
    box.set("terminal", "term_new")
    box.set("mode", "ok")
    (uid,) = [p.name for p in (box.fake / "receipts").iterdir()]
    # The first look says absent, so it is sent again; that send finds the receipt.
    box.set("show_mode", "absent-once")
    result = box.run("send", 1916, at=300)
    assert result.returncode == 0, result.stderr
    assert len(box.calls("send")) == 2 and len(box.messages()) == 1
    assert len(box.calls("request-show")) == 3  # after the first send, before, after
    assert box.types() == ["pending", "sending", "sending", "sending", "sent"]
    assert box.records()[-1]["message_id"] == f"msg_{uid[:12]}"


def test_a_receipt_without_the_message_id_is_said(box: Box) -> None:
    box.owed()
    box.set("mode", "lost")
    box.set("show_mode", "no-id")
    result = box.send(CLOSE_NOTIFY_TIMEOUT="1.5")
    assert result.returncode == 0 and "讀不到 messageId" in result.stderr
    assert box.records()[-1]["message_id"] is None and "None" not in result.stdout
    assert "None" not in box.run("send", 1916).stdout


def test_a_call_that_ended_as_it_was_killed_is_a_time_out(box: Box) -> None:
    """macOS answers killpg of a process that just ended with PermissionError."""
    code = (
        "import os, close_notify as c\n"
        "def refused(*_): raise PermissionError(1, 'x')\n"
        "os.killpg = refused\n"
        "print(c.call('sleep', ['30'], 1)[1])\n"
    )
    result = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", code],
        cwd=box.ops,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=20,
    )
    assert result.stdout == "sleep 超過 1 秒沒有回應\n", result.stderr


def test_a_receipt_past_thirty_days_is_never_sent_again(box: Box) -> None:
    box.owed()
    box.set("mode", "refuse")
    box.set("show_mode", "fails")
    assert box.send().returncode == 4
    box.set("mode", "ok")
    box.set("show_mode", "ok")
    late = 31 * 86400
    result = box.run("send", 1916, at=late)
    assert result.returncode == 4 and "30 天" in result.stderr
    assert box.messages() == []
    assert "drop 1916 --reason" in box.listed(at=late)


def test_without_orca_the_notice_stays_owed(box: Box) -> None:
    box.owed()
    (box.bin / "orca").unlink()
    path = os.pathsep.join([str(box.bin), "/usr/bin", "/bin"])
    result = box.send(PATH=path)
    assert result.returncode == 1 and "找不到 orca" in result.stderr
    assert box.types() == ["pending", "sending", "failed"]
    assert "找不到 orca" in box.listed()
    # Still missing: it stays failed, not unknown; back again, it goes out at once.
    again = box.run("send", 1916, PATH=path)
    assert again.returncode == 1 and "drop" not in again.stderr
    assert box.types()[-1] == "failed"
    box.tool("orca", FAKE_ORCA % sys.executable)
    assert box.run("send", 1916).returncode == 0 and len(box.messages()) == 1


def test_a_line_that_cannot_be_read_stops_the_sends(box: Box) -> None:
    """It may hold the request id of a send that went out."""
    box.owed()
    with box.file.open("a", encoding="utf-8") as out:
        out.write('{"type": "sending", "key"\n')
    result = box.send()
    assert result.returncode == 2 and "第 2 列讀不懂" in result.stderr
    assert box.lines("calls.log") == []
    listed = box.listed()
    assert "#1916 待送" in listed and "第 2 列讀不懂" in listed


def test_the_notice_and_the_commitments_have_a_lock_each(box: Box) -> None:
    (box.logs / ".commitments.lock").mkdir()
    box.owed()
    assert box.types() == ["pending"]
    (box.logs / ".close-notify.lock").mkdir()
    box.issue(closed_at="2026-10-26T01:00:00Z")
    result = box.run("add", 1916)
    assert result.returncode == 2 and box.types() == ["pending"]


def test_only_a_research_issue_is_owed(box: Box) -> None:
    box.issue(label="research")
    result = box.run("add", 1916)
    assert result.stdout == "close_notify_skipped:not_research\n"
    assert box.run("send", 1916, "--file", box.content).returncode == 3
    assert box.records() == []


# --- close_task.sh -----------------------------------------------------------------------


def _closed(close: Harness, label="research-loop") -> None:  # noqa: F811
    labels = [{"name": label}]
    close.answer(
        "gh_issue_view",
        {"state": "CLOSED", "labels": labels, "closedAt": CLOSED_AT},
    )


def _notices(h: Harness) -> list[dict]:  # noqa: F811
    path = h.data / "logs" / "close-notify.jsonl"
    return (
        [json.loads(x) for x in path.read_text("utf-8").splitlines()]
        if (path.exists())
        else []
    )


def _reads(h: Harness) -> list[str]:  # noqa: F811
    return [c for c in h.calls("gh") if "closedAt" in c]


@pytest.mark.parametrize("orca", ["fails", "none-of-it"])
def test_close_task_records_the_notice_and_sends_nothing(
    close: Harness,  # noqa: F811
    orca: str,
) -> None:
    """The close does not depend on Orca taking a message: it never asks it to."""
    _closed(close)
    if orca == "fails":
        close.write("orca_orchestration_send.json", '{"ok": false}')
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert line["board"] == "完成"
    assert line["steps"][-1] == f"close_notify_pending:282@{CLOSED_AT}"
    (record,) = _notices(close)
    assert record["type"] == "pending" and record["issue"] == 282
    assert len(_reads(close)) == 1
    assert not [c for c in close.calls("orca") if c.startswith("orchestration")]


def test_close_task_owes_nothing_when_the_close_did_not_finish(
    close: Harness,  # noqa: F811
) -> None:
    """Exit 1 (a check) and exit 3 (the index, after the deletes): no line, and the rerun
    that ends the close writes it."""
    _closed(close)
    close.write("git_status.txt", " M file.txt\n")
    assert close.close_task(close.extra).returncode == 1
    close.write("git_status.txt", "")
    close.write("cbm_index_fails", "")
    assert close.close_task(close.extra).returncode == 3
    assert _notices(close) == [] and _reads(close) == []
    (close.fake / "cbm_index_fails").unlink()
    pr = json.loads((close.fake / "gh_pr_list.json").read_text(encoding="utf-8"))[0]
    close.answer("gh_pr_view", pr)
    result = close.run("close_task.sh", "282", "--pr", "290")
    assert result.returncode == 0, result.stdout + result.stderr
    assert [n["type"] for n in _notices(close)] == ["pending"]


def test_close_task_records_the_notice_when_only_the_board_failed(
    close: Harness,  # noqa: F811
) -> None:
    _closed(close)
    close.answer("gh_board", {})
    result = close.close_task(close.extra)
    assert result.returncode == 4, result.stdout + result.stderr
    assert [n["type"] for n in _notices(close)] == ["pending"]


@pytest.mark.parametrize("how", ["other-label", "no-board", "no-recipient"])
def test_close_task_records_no_notice(close: Harness, how: str) -> None:  # noqa: F811
    _closed(close, "bug" if how == "other-label" else "research-loop")
    args = ["282", "--extra-dir", close.extra.as_posix()]
    if how == "no-board":
        args.append("--no-board")
    elif how == "no-recipient":
        path = close.ops / "workflow.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        del data["close_notify_to"]
        path.write_text(json.dumps(data), encoding="utf-8")
    result = close.run("close_task.sh", *args)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _notices(close) == []
    assert len(_reads(close)) == (1 if how == "other-label" else 0)
    notes = [s for s in _json_line(result)["steps"] if s.startswith("close_notify")]
    assert notes == (
        ["close_notify_skipped:not_research"] if how == "other-label" else []
    )


@pytest.mark.parametrize("how", ["gh-fails", "gh-hangs", "locked"])
def test_close_task_ends_when_the_notice_cannot_be_recorded(
    close: Harness,  # noqa: F811
    how: str,
) -> None:
    _closed(close)
    if how == "gh-fails":
        close.write("gh_issue_view_fails", "")
    elif how == "gh-hangs":
        close.write("gh_issue_view.sleep", "30")
    else:
        (close.data / "logs" / ".close-notify.lock").mkdir()
    result = close.close_task(close.extra, CLOSE_NOTIFY_TIMEOUT="2")
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert line["board"] == "完成" and line["error"] is None
    assert line["steps"][-1].startswith("close_notify_failed:")
    assert "close_notify.py add 282" in result.stderr
    assert _notices(close) == []


# --- patrol.sh ---------------------------------------------------------------------------


def _owe(h: Harness, *records: dict) -> None:  # noqa: F811
    path = h.data / "logs" / "close-notify.jsonl"
    path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), "utf-8"
    )


def _unsent() -> list[dict]:
    def stamp(minutes: int) -> str:
        at = datetime.fromtimestamp(NOW, timezone.utc) - timedelta(minutes=minutes)
        return at.strftime("%Y-%m-%dT%H:%M:%SZ")

    def pending(issue: int) -> dict:
        key = f"{issue}@{CLOSED_AT}"
        return {"type": "pending", "key": key, "closed_at": CLOSED_AT, "at": CLOSED_AT}

    text = {"to": "bot:x", "subject": "s", "body": "b", "request_id": "u"}
    key = f"1917@{CLOSED_AT}"
    return [
        pending(1916),
        pending(1917),
        {"type": "sending", "key": key, "at": stamp(5), **text},
        pending(1915),
        {"type": "sent", "key": f"1915@{CLOSED_AT}", "at": stamp(4), "request_id": "v"},
    ]


def test_patrol_lists_the_notices_owed_to_any_session(
    patrol: Harness,  # noqa: F811
) -> None:
    """AC-3: the numbers with their commands, the same gh calls and exit code; the next
    coordinator's first patrol prints the same lines, as does the second one of each."""
    clean = _patrol(patrol)
    calls = len(patrol.calls("gh"))
    assert "結案通知" not in clean.stdout
    _owe(patrol, *_unsent())
    want = [
        "待送的結案通知：2 則",
        "  #1916 待送（10-25 19:50 結案）：python3.12 tools/ops/close_notify.py send 1916 --file <內容檔>",
        "  #1917 結果不明（10-25 19:55 送出）：python3.12 tools/ops/close_notify.py send 1917",
    ]
    for args in (("sess-1",), ("sess-1",), ("sess-2", "--take-over"), ("sess-2",)):
        before = len(patrol.calls("gh"))
        result = patrol.run(
            "patrol.sh", "--terminal", "term_coord", "--session-id", *args
        )
        assert result.returncode == clean.returncode, result.stdout + result.stderr
        lines = result.stdout.splitlines()
        at = lines.index(want[0])
        assert lines[at : at + 3] == want
        assert len(patrol.calls("gh")) - before == calls


def test_patrol_adds_no_line_when_all_are_sent(patrol: Harness) -> None:  # noqa: F811
    clean = _patrol(patrol, "--full").stdout
    _owe(patrol, *_unsent()[3:])
    assert _patrol(patrol, "--full").stdout == clean
