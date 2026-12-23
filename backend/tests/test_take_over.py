"""tools/ops/take_over.sh with fake gh, orca and wake listener (Issue #534 AC-3).

On the harness of test_coordinator_scripts.py: the scripts run from a sandbox copy, gh and
orca are recording fakes on PATH, HOME and STOCK_DATA_DIR are under tmp_path. The real
#1, Orca terminals and the data directory are never reached. gh here is a fake of its own
that keeps #1's body in <fake>/issue1.json, so the edit and its read-back can be checked
byte for byte; the sandbox's wake_listener_start.sh is replaced by a fake that records
its calls.
"""

from __future__ import annotations

import importlib.util
import json
import subprocess
import time

import pytest

from test_coordinator_scripts import (
    BODY_1043,
    BODY_1043_TICKED,
    C53,
    CLOSE_DROPS_THE_TERMINAL,
    NO_LISTENER_PORT,
    OPS,
    PRECEDENTS,
    Harness,
    _ok,
)

COMMENT_URL = "https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-900"
OLD_ROW = (
    "- terminal `term_old`（Desktop 管理 checkout `C:/x`），session `sess-old`；"
    "2026-11-06T00:10Z 接手（[1](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-1)）。"
)
# #1's body as the web editor leaves it: CRLF, a section after, a last line without an
# ending, and characters str.splitlines would split at (\x0c, \u2028) inside lines.
BODY = (
    "# 治理：現行決策索引\r\n"
    "\r\n"
    "本文只列**仍然有效**的決策\u2028與現任統籌。\r\n"
    "\r\n"
    "## 現任統籌\r\n"
    f"{OLD_ROW}\r\n"
    "\r\n"
    "## 現行決策（2026-10-17）\r\n"
    "- **備份只做手動**\x0c（[6635665869](https://x)）。\r\n"
    "- 尾端空白   \r\n"
    "最後一行沒有換行"
)

FAKE_GH = r"""#!/usr/bin/env bash
d="$FAKE_DIR"
printf '%s\n' "$*" >>"$d/gh_calls.log"
case "$*" in
  "api repos/YiCheng0608/stock-lab/issues/1/comments --method POST --input -")
    [ -f "$d/fail_comment" ] && exit 1
    cat >"$d/posted.json"
    echo '{"id": 900, "html_url": "https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-900"}' ;;
  "api repos/YiCheng0608/stock-lab/issues/1 --method PATCH --input "*)
    [ -f "$d/fail_patch" ] && exit 1
    cp "${*: -1}" "$d/patched.json"
    [ -f "$d/patch_ignored" ] || cp "${*: -1}" "$d/issue1.json"
    echo '{}' ;;
  "api repos/YiCheng0608/stock-lab/issues/1")
    [ -f "$d/fail_get" ] && exit 1
    cat "$d/issue1.json" ;;
  "api graphql "*)
    # Page 1 is <fake>/closed.json, the page after cursor C <fake>/closed-C.json (#787);
    # <fake>/fail_graphql fails every call, <fake>/fail_closed-C that page's.
    page=closed all="$*"
    case "$all" in *" -f after="*) page="closed-${all##* -f after=}" ;; esac
    [ -f "$d/fail_graphql" ] && exit 1
    [ -f "$d/fail_$page" ] && exit 1
    if [ -f "$d/$page.json" ]; then cat "$d/$page.json"
    elif [ "$page" = closed ]; then echo '{"data":{"search":{"issueCount":0,"nodes":[]}}}'
    else echo "no page $page" >&2; exit 1; fi ;;
  *) echo "unexpected gh call: $*" >&2; exit 1 ;;
esac
"""

# A listener answers while <fake>/listener_up exists: --status exits 0 then, else 1; a
# start creates it (exit 0) unless <fake>/listener_start_fails exists (exit 1, none
# started) or <fake>/listener_start_dud exists (exit 0, none started), or <fake>/bind_fails
# says the port cannot be bound yet (exit 1), or <fake>/restart_start_rc holds the exit
# code of a start with no listener up for another reason (1: no token; 2: another
# program on the port).
FAKE_LISTENER = r"""#!/usr/bin/env bash
d="$FAKE_DIR"
printf '%s\n' "${1:-start}" >>"$d/listener_calls.log"
if [ "${1:-}" = --status ]; then [ -f "$d/listener_up" ]; exit; fi
[ -f "$d/listener_start_fails" ] && exit 1
# <fake>/bind_fails holds how many starts more cannot bind the port (TIME_WAIT, #997).
if [ ! -f "$d/listener_up" ] && [ -s "$d/bind_fails" ] && [ "$(cat "$d/bind_fails")" -gt 0 ]; then
  echo "$(($(cat "$d/bind_fails") - 1))" >"$d/bind_fails"
  echo "wake listener：啟動失敗：綁不到（fake）" >&2
  exit 1
fi
if [ ! -f "$d/listener_up" ] && [ -s "$d/restart_start_rc" ]; then
  echo "wake listener：起不來（fake rc $(cat "$d/restart_start_rc")）" >&2
  exit "$(cat "$d/restart_start_rc")"
fi
[ -f "$d/listener_start_dud" ] || touch "$d/listener_up"
echo "wake listener：已啟動（fake）"
exit 0
"""
# On macOS the old listener outlives the terminal (#997): relisten finds the port's owner
# with lsof and ps and stops it with kill, all three fakes (TAKE_OVER_LSOF, _PS, _KILL).
# lsof prints <fake>/lsof_pids; ps prints <fake>/ps_command or <fake>/ps_lstart for
# -o command= or -o lstart=; kill records its argument and ends the listener, freeing the
# port, unless <fake>/kill_ignored exists (it goes on answering) or <fake>/kill_keeps_port
# (/health stops, but the dying process still holds the port, as seen on macOS), or
# <fake>/kill_fails (kill exits 1, nothing stopped).
FAKE_LSOF = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >>"$FAKE_DIR/lsof_calls.log"
[ -f "$FAKE_DIR/lsof_pids" ] && cat "$FAKE_DIR/lsof_pids"
exit 0
"""
FAKE_PS = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >>"$FAKE_DIR/ps_calls.log"
case "$*" in
  *"-o command="*) cat "$FAKE_DIR/ps_command" ;;
  *"-o lstart="*) cat "$FAKE_DIR/ps_lstart" ;;
  *) exit 1 ;;
esac
"""
FAKE_KILL = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >>"$FAKE_DIR/kill_calls.log"
[ -f "$FAKE_DIR/kill_fails" ] && exit 1
[ -f "$FAKE_DIR/kill_ignored" ] && exit 0
rm -f "$FAKE_DIR/listener_up"
[ -f "$FAKE_DIR/kill_keeps_port" ] || rm -f "$FAKE_DIR/lsof_pids"
exit 0
"""
LSTART = "Sun Nov 22 09:37:57 2026"
# Closing the old terminal ends the listener it started (docs/ops/MONITOR.md): the hook of
# orca terminal close, for the tests where one ran before the take-over.
CLOSE_ENDS_LISTENER = 'rm -f "$FAKE_DIR/listener_up"\n' + CLOSE_DROPS_THE_TERMINAL
# The old coordinator terminal sat at its prompt before the take-over (#806): tui-idle is
# satisfied only by the turn of a text sent while the wait runs: a text sent before the
# wait started ended its turn unseen (PR #831 review 1), so the wait forgets it and
# watches up to 10 seconds for one. With <fake>/wait_never it is never satisfied.
IDLE_AFTER_SEND = r"""d="$FAKE_DIR"
rm -f "$d/sent_text.txt"
for _ in $(seq 50); do [ -f "$d/sent_text.txt" ] && break; sleep 0.2; done
if [ -f "$d/sent_text.txt" ] && [ ! -f "$d/wait_never" ]; then
  echo '{"ok": true, "result": {"wait": {"condition": "tui-idle", "satisfied": true}}}'
else
  echo '{"ok": true, "result": {"wait": {"condition": "tui-idle", "satisfied": false}}}'
fi >"$d/orca_terminal_wait.json"
"""
SCREEN = ["● 已回報 #1。", "", "❯ "]
CLOSE_TEXT = "新統籌 term_new 已接手，要關閉這個 terminal。只回覆收到，不要呼叫工具。"
READ = "terminal read --terminal term_old --screen --limit 20 --json"
SEND = f"terminal send --terminal term_old --text {CLOSE_TEXT} --enter --json"
# TAKE_OVER_CLOSE_WAIT is 5 in these runs (default 600, review 2).
WAIT = "terminal wait --terminal term_old --for tui-idle --timeout-ms 5000 --json"
CLOSE = "terminal close --terminal term_old --tab --json"
EXIT = "terminal send --terminal term_old --text /exit --enter --json"
SCREEN_40 = "terminal read --terminal term_old --screen --limit 40 --json"
# The old coordinator's claude (#1761): <fake>/ps_children holds "PID PPID COMMAND" lines of
# what runs under it (4300). It ends once /exit is sent, or with <fake>/exit_asks once that
# file's number is sent too; with <fake>/ps_table_fails its processes cannot be read. After
# /exit, <fake>/ps_later is what runs under it as well, and with <fake>/ps_fails_later no ps
# answers at all.
FAKE_CLAUDE_PS = r"""#!/usr/bin/env bash
d="$FAKE_DIR"
gone=""
grep -q -- '--text /exit' "$d/orca_calls.log" 2>/dev/null && gone=1
[ -f "$d/exit_asks" ] && ! grep -q -- "--text $(cat "$d/exit_asks") --json" "$d/orca_calls.log" && gone=""
[ -f "$d/no_claude" ] && gone=1
asked=""
grep -q -- '--text /exit' "$d/orca_calls.log" 2>/dev/null && asked=1
[ -n "$asked" ] && [ -f "$d/ps_fails_later" ] && exit 1
if [ "$1" = eww ]; then
  [ -n "$gone" ] || echo " 4300 Tue Dec 22 12:15:12 2026 claude A=b ORCA_TERMINAL_HANDLE=term_old"
  exit 0
fi
[ -f "$d/ps_table_fails" ] && exit 1
echo "    1     0 /sbin/launchd"
echo "  900     1 bash tools/ops/deploy.sh --not-under-it"
[ -n "$gone" ] || { echo " 4300   800 claude --resume"; cat "$d/ps_children" 2>/dev/null; }
[ -n "$gone" ] || [ -z "$asked" ] || cat "$d/ps_later" 2>/dev/null
exit 0
"""
MENU = [
    "● 收到。",
    "  Background work is running",
    "  The following will stop when you exit:",
    "  shell · Run sleep 1500 in background",
    "  ❯ 1. Move to background and exit",
    "    2. Exit and stop tasks",
    "    3. Stay",
    "  enter to confirm · esc to cancel",
]


@pytest.fixture
def to(tmp_path) -> Harness:
    h = Harness(tmp_path)
    for path, body in (
        (h.bin / "gh", FAKE_GH),
        (h.ops / "wake_listener_start.sh", FAKE_LISTENER),
        (h.bin / "fake-lsof", FAKE_LSOF),
        (h.bin / "fake-ps", FAKE_PS),
        (h.bin / "fake-kill", FAKE_KILL),
        (h.bin / "ps", FAKE_CLAUDE_PS),
    ):
        path.write_text(body, encoding="utf-8", newline="\n")
        path.chmod(0o755)
    (h.fake / "issue1.json").write_bytes(
        json.dumps({"number": 1, "title": "治理", "body": BODY}).encode()
    )
    # The old terminal (#806): its screen and an empty draft, a send it accepts; the wait
    # sees an idle only after the send (it sat at its prompt before the take-over).
    h.answer(
        "orca_terminal_read",
        _ok({"terminal": {"handle": "term_old", "tail": SCREEN, "draft": ""}}),
    )
    h.answer("orca_terminal_send", _ok({"send": {"accepted": True}}))
    h.write("orca_terminal_wait.hook", IDLE_AFTER_SEND)
    h.answer("orca_terminal_close", _ok({"closed": True}))
    h.write("orca_terminal_close.hook", CLOSE_DROPS_THE_TERMINAL)
    rows = [{"handle": x, "tabId": f"tab-{x}"} for x in ("term_old", "term_new")]
    h.answer("orca_terminal_list", _ok({"terminals": rows}))
    for name in ("end_session.py", "retired_tabs.py"):
        (h.ops / name).write_bytes((OPS / name).read_bytes())
    sessions = h.home / ".claude" / "sessions"
    sessions.mkdir(parents=True)
    (sessions / "4300.json").write_text(
        '{"sessionId":"sess-old","procStart":"Tue Dec 22 12:15:12 2026"}'
    )
    # The old coordinator's heartbeat, 5 minutes old and without a handoff marker.
    (h.data / "logs" / "coordinator-heartbeat.json").write_text(
        '{"session_id":"sess-old","terminal_handle":"term_old",'
        '"written_at":"2026-10-25T11:55:00Z"}',
        encoding="utf-8",
    )
    (h.data / "logs" / "commitments.jsonl").write_text(
        json.dumps(
            {
                "type": "add",
                "id": "c1",
                "issue": 461,
                "due": "2026-10-25T09:00:00Z",
                "text": "#461 AC-3：seed 20261107",
                "url": "https://github.com/YiCheng0608/stock-lab/issues/461#issuecomment-5",
                "at": "2026-10-24T00:00:00Z",
                "session_id": "sess-old",
            },
            ensure_ascii=False,
        )
        + "\n",
        encoding="utf-8",
    )
    return h


def _take_over(h: Harness, *args: str, **env: str) -> subprocess.CompletedProcess:
    base = {
        "CLAUDE_CODE_SESSION_ID": "sess-new",
        "ORCA_TERMINAL_HANDLE": "term_new",
        "TMPDIR": h.temp.as_posix(),
        "TAKE_OVER_LISTENER_WAIT": "0",
        "TAKE_OVER_CLOSE_WAIT": "5",
        "TAKE_OVER_CLOSE_SETTLE": "1",
        # Never the real lsof, ps or kill (#997).
        "TAKE_OVER_LSOF": "fake-lsof",
        "TAKE_OVER_PS": "fake-ps",
        "TAKE_OVER_KILL": "fake-kill",
        "TAKE_OVER_REBIND_WAIT": "3",
    }
    base.update(env)
    return h.run("take_over.sh", *args, **base)


def _listener_cmdline(h: Harness, script=None, data=None, port=None) -> str:
    """The command line wake_listener_start.sh starts the listener with."""
    script = script or (h.ops / "wake_listener.py").as_posix()
    return (
        f"/usr/bin/python3 -X utf8 {script} --token-file {h.home.as_posix()}/token"
        f" --data-dir {data or h.data.as_posix()} --port {port or NO_LISTENER_PORT}"
    )


def _old_listener_outlives_the_terminal(h: Harness, cmdline: str, pids="4242") -> None:
    """A listener ran before the take-over and still answers after the close (#997)."""
    h.write("listener_up", "")
    h.write("lsof_pids", f"{pids}\n" if pids else "")
    h.write("ps_command", cmdline + "\n")
    h.write("ps_lstart", LSTART + "\n")


def _last(result: subprocess.CompletedProcess) -> dict:
    return json.loads(result.stdout.strip().splitlines()[-1])


def _body(h: Harness) -> str:
    return json.loads((h.fake / "issue1.json").read_bytes())["body"]


def _orca(h: Harness) -> list[str]:
    """The terminal calls but the listings close_tab reads back (#1761)."""
    calls = [c for c in h.calls("orca") if c.startswith("terminal ")]
    return [c for c in calls if c != "terminal list --json"]


def _out(result: subprocess.CompletedProcess) -> list[str]:
    return result.stdout.replace("\r", "").splitlines()


def _log(h: Harness) -> list[str]:
    """The run's log (#1836): what a step that went well said."""
    path = h.data / "logs" / "take-over-sess-new.log"
    return path.read_text(encoding="utf-8").splitlines()


def _listener(h: Harness) -> list[str]:
    path = h.fake / "listener_calls.log"
    return path.read_text(encoding="utf-8").splitlines() if path.exists() else []


def test_take_over_runs_every_step_in_order_and_reads_each_back(to: Harness) -> None:
    result = _take_over(to, "term_old")
    assert result.returncode == 0, result.stdout + result.stderr
    assert _last(result) == {
        "ok": True,
        "done": [
            "heartbeat",
            "listener",
            "comment",
            "row",
            "close",
            "relisten",
            "commitments",
            "closed",
            "memory",
        ],
        "failed": None,
        "reason": None,
        "comment_url": COMMENT_URL,
    }
    # heartbeat: the old one is taken over without its handoff marker.
    heartbeat = json.loads(
        (to.data / "logs" / "coordinator-heartbeat.json").read_text(encoding="utf-8")
    )
    assert heartbeat == {
        "session_id": "sess-new",
        "terminal_handle": "term_new",
        "written_at": "2026-10-25T12:00:00Z",
    }
    # gh: the #1 comment, then the body read, edited and read back, then the one
    # GraphQL call of the closed step (#713).
    assert to.calls("gh")[0] == (
        "api repos/YiCheng0608/stock-lab/issues/1/comments --method POST --input -"
    )
    assert to.calls("gh")[-1].startswith(
        "api graphql -f q=repo:YiCheng0608/stock-lab is:closed "
        "closed:>=2026-10-23T12:00:00Z sort:created-asc -f query="
    )
    gets = to.calls("gh")[1:-1]
    assert len(gets) == 3
    assert gets[0] == gets[2] == "api repos/YiCheng0608/stock-lab/issues/1"
    assert gets[1].startswith(
        "api repos/YiCheng0608/stock-lab/issues/1 --method PATCH --input "
    )
    posted = json.loads((to.fake / "posted.json").read_text(encoding="utf-8"))["body"]
    lines = posted.splitlines()
    assert lines[0] == "回報：統籌 session 更換：term_new／sess-new"
    assert "- 2026-10-25 20:00（台北）接手；前任 terminal `term_old`。" in lines
    assert "- 未兌現的承諾：1 則（已到期 1 則）" in lines
    assert any(ln.startswith("  [c1] [已到期]") for ln in lines)
    assert lines[-1] == "<!-- stock-lab:coordinator -->"
    # #1's body: only the coordinator row changed, every other byte as it was.
    new = _body(to)
    before, after = BODY.split(OLD_ROW)
    assert new.startswith(before) and new.endswith(after)
    row = new[len(before) : len(new) - len(after)]
    assert "\r" not in row and "\n" not in row
    assert row.startswith("- terminal `term_new`（管理 checkout `")
    assert row.endswith(
        f"`），session `sess-new`；2026-10-25T12:00Z 接手（[900]({COMMENT_URL})）。"
    )
    assert new.encode("utf-8").replace(row.encode(), OLD_ROW.encode()) == BODY.encode()
    # The old terminal: read, one short text sent, idle after it (#806), its claude
    # ended (#1761), then closed; the
    # listener started before the comment and again after the close.
    assert _orca(to) == [READ, WAIT, SEND, EXIT, CLOSE]
    assert "  | ● 已回報 #1。" in _out(result)
    assert "舊 terminal term_old 的 draft：（空）" in _out(result)
    assert not [ln for ln in _out(result) if ln.startswith("提示：")]
    # No listener ran before: this run starts one in its own terminal and keeps it.
    assert _listener(to) == ["--status", "start", "--status", "start", "--status"]
    # The commitments, the closed check (#713), then the memory check (#705), are
    # printed last, before the JSON line.
    out = result.stdout.strip().splitlines()
    assert out[-7] == "未兌現的承諾：1 則（已到期 1 則）"
    assert out[-6].startswith("  [c1] [已到期]")
    assert out[-5].startswith("關閉單核對（2026-10-23T12:00:00Z 之後關閉的")
    assert out[-4].startswith("  其餘正常：")
    assert out[-3].startswith("memory_check: 通過（1 則記憶")
    log = to.data / "logs" / "take-over-sess-new.log"
    assert out[-2].startswith("take_over：全部完成：")
    assert out[-2].endswith(f"；完整輸出：{log.as_posix()}")
    # #1836: what went well is in the log only; the log has the printed lines too.
    logged = _log(to)
    for line in ("wake listener：已啟動（fake）", f"#1 留言：{COMMENT_URL}"):
        assert line in logged and line not in out
    row_line = f"#1 本文現任統籌：{row}"
    assert row_line in logged and row_line not in out
    for line in out[:-2]:
        assert line in logged, line
    assert list(to.temp.iterdir()) == []
    # The run's record goes once every step is done.
    assert not (to.data / "logs" / "take-over-sess-new.json").exists()


def test_take_over_prints_everything_when_its_log_cannot_be_written(
    to: Harness,
) -> None:
    (to.data / "logs" / "take-over-sess-new.log").mkdir()
    result = _take_over(to, "term_old")
    assert result.returncode == 0, result.stdout + result.stderr
    out = _out(result)
    assert any(x.startswith("take_over：日誌檔寫不進去") for x in out)
    assert "wake listener：已啟動（fake）" in out and f"#1 留言：{COMMENT_URL}" in out
    assert not any("完整輸出" in x for x in out)


def test_take_over_counts_the_commitments_not_due(to: Harness) -> None:
    """#1836: the ones past due on the screen, all of them in the log."""
    path = to.data / "logs" / "commitments.jsonl"
    first = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    later = first | {"id": "c2", "due": "2026-12-01T00:00:00Z", "text": "之後的事"}
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(later, ensure_ascii=False) + "\n")
    result = _take_over(to, "term_old")
    assert result.returncode == 0, result.stdout + result.stderr
    assert any(x.startswith("  [c1] [已到期]") for x in _out(result))
    assert "之後的事" not in result.stdout
    assert any("之後的事" in x for x in _log(to))


def test_take_over_waits_for_the_old_terminals_listener_to_end(to: Harness) -> None:
    """Review 3: a listener that ran before the take-over ends with the old terminal; a new
    one is started after it stopped answering, and checked."""
    to.write("listener_up", "")
    to.write("orca_terminal_close.hook", CLOSE_ENDS_LISTENER)
    result = _take_over(to, "term_old")
    assert result.returncode == 0, result.stdout + result.stderr
    # listener: it runs, so the start keeps it; relisten: it is gone after the close,
    # then started again and answering.
    assert _listener(to) == [
        "--status",
        "start",
        "--status",
        "--status",
        "start",
        "--status",
    ]
    assert (to.fake / "listener_up").exists()


def test_take_over_stops_when_the_old_listener_still_answers(to: Harness) -> None:
    """Review 3: a listener that ran before and still answers after the close may not be
    the old terminal's, or may end later and leave none: relisten fails, and a run going
    on --from relisten does not wait again."""
    to.write("listener_up", "")
    result = _take_over(to, "term_old")
    assert result.returncode == 1, result.stdout + result.stderr
    line = _last(result)
    assert line["failed"] == "relisten"
    assert line["done"] == ["heartbeat", "listener", "comment", "row", "close"]
    assert "仍在回應" in line["reason"]
    assert (
        f"bash tools/ops/take_over.sh term_old --from relisten --comment-url {COMMENT_URL}"
        in result.stderr
    )
    record = to.data / "logs" / "take-over-sess-new.json"
    assert json.loads(record.read_text(encoding="utf-8"))["listener"] == "running"
    again = _take_over(
        to, "term_old", "--from", "relisten", "--comment-url", COMMENT_URL
    )
    assert again.returncode == 0, again.stdout + again.stderr
    assert _last(again)["done"] == ["relisten", "commitments", "closed", "memory"]
    assert not record.exists()


def test_take_over_restarts_this_checkouts_listener_that_outlived_the_terminal(
    to: Harness,
) -> None:
    """#997 AC-1: on macOS the old listener outlives the closed terminal; when the one
    process on the port runs this checkout's wake_listener.py with this data directory
    and port, it is killed, waited for, and a new one started and checked."""
    cmdline = _listener_cmdline(to)
    _old_listener_outlives_the_terminal(to, cmdline)
    result = _take_over(to, "term_old")
    assert result.returncode == 0, result.stdout + result.stderr
    assert _last(result)["done"] == [
        "heartbeat",
        "listener",
        "comment",
        "row",
        "close",
        "relisten",
        "commitments",
        "closed",
        "memory",
    ]
    # Once to find the owner, once more to see the port free after the kill.
    assert to.calls("lsof") == [f"-t -nP -iTCP:{NO_LISTENER_PORT} -sTCP:LISTEN"] * 2
    assert to.calls("kill") == ["4242"]
    # The kill comes after the wait for the old one and before the start of the new one.
    assert _listener(to) == [
        "--status",
        "start",
        "--status",
        "--status",
        "--status",
        "start",
        "--status",
    ]
    out = _log(to)
    old = next(i for i, x in enumerate(out) if x.startswith("舊 wake listener："))
    assert out[old] == (
        f"舊 wake listener：PID 4242（啟動於 {LSTART}；{cmdline}），停止後重啟"
    )
    assert "wake listener：已啟動（fake）" in out[old + 1 :]
    assert (to.fake / "listener_up").exists()


@pytest.mark.parametrize("fails", [2, 9], ids=["binds", "never"])
def test_take_over_tries_the_start_again_while_the_port_is_in_time_wait(
    to: Harness, fails: int
) -> None:
    """#997 AC-1 (what the Mac run of AC-3 found): after the kill the port sits in
    TIME_WAIT and the new listener cannot bind it yet: the start is tried again each second up to TAKE_OVER_REBIND_WAIT (3
    here) seconds, then the step fails with the last start's output."""
    _old_listener_outlives_the_terminal(to, _listener_cmdline(to))
    to.write("bind_fails", f"{fails}\n")
    result = _take_over(to, "term_old")
    assert any(x.startswith("新 wake listener 還綁不到埠") for x in _log(to))
    starts = [c for c in _listener(to) if c == "start"]
    if fails == 2:
        assert result.returncode == 0, result.stdout + result.stderr
        assert "relisten" in _last(result)["done"]
        assert len(starts) == 1 + 3  # the listener step's, then two failed and one
        assert "wake listener：已啟動（fake）" in _log(to)
    else:
        assert result.returncode == 1, result.stdout + result.stderr
        line = _last(result)
        assert line["failed"] == "relisten"
        assert "起不來" in line["reason"] and "綁不到（fake）" in line["reason"]
        assert len(starts) == 1 + 4  # the first try and three more
        # A failed step prints what its restart said (#1836).
        assert "舊 wake listener：PID 4242" in result.stderr
        assert "新 wake listener 還綁不到埠" in result.stderr
        assert not (to.fake / "listener_up").exists()


@pytest.mark.parametrize("rc", ["1", "2"], ids=["no-token", "taken"])
def test_take_over_does_not_wait_for_a_start_that_fails_for_another_reason(
    to: Harness, rc: str
) -> None:
    """PR #999 review: only a start that cannot bind the port yet is tried again; one
    without a token (exit 1) or with another program on the port (exit 2) fails at once,
    with that start's output, and says the old listener was stopped."""
    _old_listener_outlives_the_terminal(to, _listener_cmdline(to))
    to.write("restart_start_rc", rc)
    result = _take_over(to, "term_old", TAKE_OVER_REBIND_WAIT="60")
    assert result.returncode == 1, result.stdout + result.stderr
    line = _last(result)
    assert line["failed"] == "relisten"
    assert f"起不來（fake rc {rc}）" in line["reason"]
    assert "每秒重試" not in result.stdout + "\n".join(_log(to))
    assert to.calls("kill") == ["4242"]
    # The listener step's start, then one try after the kill.
    assert [c for c in _listener(to) if c == "start"] == ["start", "start"]


def test_take_over_stops_at_relisten_when_the_kill_fails(to: Harness) -> None:
    """PR #999 review: a kill that fails stops the step; nothing is started."""
    cmdline = _listener_cmdline(to)
    _old_listener_outlives_the_terminal(to, cmdline)
    to.write("kill_fails", "")
    reason = _stops_at_relisten(to, _take_over(to, "term_old"))
    assert "kill 4242 失敗" in reason and cmdline in reason
    assert to.calls("kill") == ["4242"]


@pytest.mark.parametrize("env", ["TAKE_OVER_LISTENER_WAIT", "TAKE_OVER_REBIND_WAIT"])
@pytest.mark.parametrize("value", ["1.5", "x"])
def test_take_over_refuses_a_wait_that_is_not_whole_seconds(
    to: Harness, env: str, value: str
) -> None:
    """PR #999 review: a wait that is not a whole number would leave the wait after the
    kill running for ever ([ -ge ] fails as "not yet"): refused before any step."""
    before = (to.data / "logs" / "coordinator-heartbeat.json").read_bytes()
    result = _take_over(to, "term_old", **{env: value})
    assert result.returncode == 64, result.stdout + result.stderr
    assert env in result.stderr
    assert (to.data / "logs" / "coordinator-heartbeat.json").read_bytes() == before
    assert to.calls("gh") == [] and _orca(to) == [] and _listener(to) == []


def _stops_at_relisten(h: Harness, result: subprocess.CompletedProcess) -> str:
    assert result.returncode == 1, result.stdout + result.stderr
    line = _last(result)
    assert line["failed"] == "relisten"
    assert line["done"] == ["heartbeat", "listener", "comment", "row", "close"]
    assert "仍在回應" in line["reason"]
    # The listener is left as it was: no new one started after the close.
    assert _listener(h) == ["--status", "start", "--status", "--status"]
    return line["reason"]


def test_take_over_stops_at_relisten_without_lsof(to: Harness) -> None:
    """#997 AC-2: no lsof (Git Bash on Windows): nothing is stopped."""
    _old_listener_outlives_the_terminal(to, _listener_cmdline(to))
    reason = _stops_at_relisten(
        to, _take_over(to, "term_old", TAKE_OVER_LSOF="no-such-lsof-997")
    )
    assert "找不到 lsof" in reason
    assert to.calls("kill") == [] and to.calls("ps") == []


@pytest.mark.parametrize("pids", ["", "4242\n4243"], ids=["none", "two"])
def test_take_over_stops_at_relisten_unless_one_process_listens(
    to: Harness, pids: str
) -> None:
    """#997 AC-2: no process on the port, or more than one: nothing is stopped."""
    _old_listener_outlives_the_terminal(to, _listener_cmdline(to), pids=pids)
    reason = _stops_at_relisten(to, _take_over(to, "term_old"))
    if pids:
        assert "不只一個" in reason and "4242" in reason and "4243" in reason
    else:
        assert f"埠 {NO_LISTENER_PORT} 上找不到 LISTEN 的程序" in reason
    assert to.calls("kill") == []


@pytest.mark.parametrize(
    "which",
    ["program", "checkout", "data-dir", "port"],
)
def test_take_over_stops_at_relisten_for_a_listener_not_this_checkouts(
    to: Harness, which: str
) -> None:
    """#997 AC-2: another program, another checkout's wake_listener.py, or another data
    directory or port: the PID and command line are named, nothing is stopped."""
    cmdline = {
        "program": f"/usr/bin/python3 -m http.server {NO_LISTENER_PORT}",
        "checkout": _listener_cmdline(to, script="/other/tools/ops/wake_listener.py"),
        "data-dir": _listener_cmdline(to, data="/other/stock-lab-data"),
        "port": _listener_cmdline(to, port=1),
    }[which]
    _old_listener_outlives_the_terminal(to, cmdline)
    reason = _stops_at_relisten(to, _take_over(to, "term_old"))
    assert "PID 4242" in reason and cmdline in reason
    assert to.calls("kill") == []


@pytest.mark.parametrize("left", ["kill_ignored", "kill_keeps_port"])
def test_take_over_stops_at_relisten_when_the_killed_listener_still_answers(
    to: Harness, left: str
) -> None:
    """#997 AC-2: the kill leaves it answering, or holding the port (a start could not
    bind it, as the Mac run of AC-3 found), after the wait: no new one is started."""
    cmdline = _listener_cmdline(to)
    _old_listener_outlives_the_terminal(to, cmdline)
    to.write(left, "")
    result = _take_over(to, "term_old")
    assert result.returncode == 1, result.stdout + result.stderr
    line = _last(result)
    assert line["failed"] == "relisten"
    assert "kill 4242 後" in line["reason"] and cmdline in line["reason"]
    assert to.calls("kill") == ["4242"]
    assert _listener(to) == ["--status", "start", "--status", "--status", "--status"]


def test_take_over_does_not_restart_on_from_relisten(to: Harness) -> None:
    """#997 AC-2: a run going on --from relisten neither waits nor stops the listener."""
    _old_listener_outlives_the_terminal(to, _listener_cmdline(to), pids="")
    assert _take_over(to, "term_old").returncode == 1
    to.write("lsof_pids", "4242\n")
    again = _take_over(
        to, "term_old", "--from", "relisten", "--comment-url", COMMENT_URL
    )
    assert again.returncode == 0, again.stdout + again.stderr
    assert _last(again)["done"] == ["relisten", "commitments", "closed", "memory"]
    assert to.calls("kill") == []


def test_take_over_checks_the_listener_it_started(to: Harness) -> None:
    """A start that exits 0 but leaves no listener answering is a failure."""
    to.write("listener_start_dud", "")
    result = _take_over(to, "term_old")
    assert result.returncode == 1, result.stdout + result.stderr
    assert _last(result)["failed"] == "listener"
    assert to.calls("gh") == [] and _orca(to) == []


@pytest.mark.parametrize(
    ("step", "setup", "gh_calls", "orca_calls"),
    [
        ("listener", lambda h: h.write("listener_start_fails", ""), 0, 0),
        ("comment", lambda h: h.write("fail_comment", ""), 1, 0),
        ("row", lambda h: h.write("fail_get", ""), 2, 0),
        ("row", lambda h: h.write("fail_patch", ""), 3, 0),
        # The fake drops the edit: the read-back differs.
        ("row", lambda h: h.write("patch_ignored", ""), 4, 0),
        ("close", lambda h: h.write("wait_never", ""), 4, 3),
        (
            "close",
            lambda h: h.answer("orca_terminal_close", {"ok": False, "error": "x"}),
            4,
            5,
        ),
    ],
    ids=["listener", "comment", "get", "patch", "readback", "busy", "close"],
)
def test_take_over_stops_at_the_failed_step_and_says_what_was_done(
    to: Harness, step: str, setup, gh_calls: int, orca_calls: int
) -> None:
    setup(to)
    result = _take_over(to, "term_old")
    assert result.returncode == 1, result.stdout + result.stderr
    line = _last(result)
    order = [
        "heartbeat",
        "listener",
        "comment",
        "row",
        "close",
        "relisten",
        "commitments",
        "closed",
        "memory",
    ]
    assert line["ok"] is False
    assert line["failed"] == step
    assert line["done"] == order[: order.index(step)]
    assert line["reason"]
    assert len(to.calls("gh")) == gh_calls
    assert len(_orca(to)) == orca_calls
    # Nothing after the failed step: the body is as it was until the row step succeeds
    # (the fake's PATCH failed or was dropped in the row cases).
    assert (_body(to) == BODY) is (step != "close")
    again = f"bash tools/ops/take_over.sh term_old --from {step}"
    if order.index(step) > order.index("comment"):
        again += f" --comment-url {COMMENT_URL}"
    assert again in result.stderr
    assert (
        f"已完成：{' '.join(line['done']) or '（無）'}；失敗：{step}" in result.stderr
    )


@pytest.mark.parametrize(
    "body",
    [
        BODY.replace("## 現任統籌\r\n", "## 統籌\r\n"),
        BODY.replace(f"{OLD_ROW}\r\n", f"{OLD_ROW}\r\n- 第二列\r\n"),
        BODY.replace(f"{OLD_ROW}\r\n", ""),
        BODY + "\r\n## 現任統籌\r\n- x\r\n",
    ],
    ids=["no-heading", "two-rows", "no-row", "two-headings"],
)
def test_take_over_leaves_a_body_it_cannot_read_as_it_was(
    to: Harness, body: str
) -> None:
    (to.fake / "issue1.json").write_bytes(json.dumps({"body": body}).encode())
    result = _take_over(to, "term_old")
    assert result.returncode == 1, result.stdout + result.stderr
    assert _last(result)["failed"] == "row"
    assert "#1 本文未修改" in result.stderr
    assert not [c for c in to.calls("gh") if "PATCH" in c]
    assert _body(to) == body
    assert _orca(to) == []


def test_take_over_goes_on_from_the_failed_step(to: Harness) -> None:
    to.write("fail_patch", "")
    assert _take_over(to, "term_old").returncode == 1
    (to.fake / "fail_patch").unlink()
    calls = len(to.calls("gh"))
    result = _take_over(to, "term_old", "--from", "row", "--comment-url", COMMENT_URL)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _last(result)["done"] == [
        "row",
        "close",
        "relisten",
        "commitments",
        "closed",
        "memory",
    ]
    # No second comment on #1.
    assert not [c for c in to.calls("gh")[calls:] if "comments" in c]
    assert f"（[900]({COMMENT_URL})）。" in _body(to)


def test_take_over_without_an_old_terminal_touches_no_terminal(to: Harness) -> None:
    result = _take_over(to, "--no-old-terminal")
    assert result.returncode == 0, result.stdout + result.stderr
    assert _last(result)["done"] == [
        "heartbeat",
        "listener",
        "comment",
        "row",
        "close:skipped",
        "relisten:skipped",
        "commitments",
        "closed",
        "memory",
    ]
    assert _orca(to) == []
    assert _listener(to) == ["--status", "start", "--status"]
    posted = json.loads((to.fake / "posted.json").read_text(encoding="utf-8"))["body"]
    assert "前任 terminal 已不存在。" in posted


@pytest.mark.parametrize(
    "args",
    [
        (),
        ("",),
        ("term_new",),
        ("term_old", "term_other"),
        ("-x",),
        ("term_old", "--from", "row"),
        ("term_old", "--from", "nope"),
        ("term_old", "--comment-url", COMMENT_URL),
        ("term_old", "--from", "close", "--comment-url", "https://example.com/1"),
        # Review 2: a handle the heartbeat does not name (an engineer's terminal).
        ("term_engineer",),
        # Going on without the record of an earlier run: what the heartbeat named is gone.
        ("term_old", "--from", "close", "--comment-url", COMMENT_URL),
    ],
    ids=[
        "none",
        "empty",
        "own",
        "two",
        "flag",
        "no-url",
        "step",
        "url-early",
        "bad-url",
        "not-the-heartbeats",
        "no-record",
    ],
)
def test_take_over_refuses_bad_arguments_before_any_step(
    to: Harness, args: tuple
) -> None:
    before = (to.data / "logs" / "coordinator-heartbeat.json").read_bytes()
    result = _take_over(to, *args)
    assert result.returncode == 64, result.stdout + result.stderr
    assert (to.data / "logs" / "coordinator-heartbeat.json").read_bytes() == before
    assert to.calls("gh") == [] and _orca(to) == [] and _listener(to) == []
    assert not (to.data / "logs" / "take-over-sess-new.json").exists()


@pytest.mark.parametrize("heartbeat", ["mine", "none", "unreadable"])
def test_take_over_refuses_a_handle_without_a_heartbeat_naming_it(
    to: Harness, heartbeat: str
) -> None:
    """Review 2: with no other session's heartbeat there is nothing to check the handle
    against, so it is refused; --no-old-terminal still works."""
    path = to.data / "logs" / "coordinator-heartbeat.json"
    if heartbeat == "mine":
        path.write_text(
            '{"session_id":"sess-new","terminal_handle":"term_old",'
            '"written_at":"2026-10-25T11:55:00Z"}',
            encoding="utf-8",
        )
    elif heartbeat == "none":
        path.unlink()
    else:
        path.write_text("{", encoding="utf-8")
    result = _take_over(to, "term_old")
    assert result.returncode == 64, result.stdout + result.stderr
    assert "不是心跳記的舊統籌 terminal" in result.stderr
    assert to.calls("gh") == [] and _orca(to) == []
    assert _take_over(to, "--no-old-terminal").returncode == 0


def test_take_over_going_on_checks_the_handle_against_its_record(to: Harness) -> None:
    """Review 2: after the heartbeat step the heartbeat names this session; a run going on
    with --from checks the handle against what the first run recorded."""
    to.write("wait_never", "")
    assert _take_over(to, "term_old").returncode == 1
    record = json.loads(
        (to.data / "logs" / "take-over-sess-new.json").read_text(encoding="utf-8")
    )
    assert record["old_handle"] == "term_old"
    (to.fake / "wait_never").unlink()
    resume = ("--from", "close", "--comment-url", COMMENT_URL)
    wrong = _take_over(to, "term_engineer", *resume)
    assert wrong.returncode == 64, wrong.stdout + wrong.stderr
    assert "terminal close" not in " ".join(_orca(to))
    result = _take_over(to, "term_old", *resume)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _orca(to)[-1] == CLOSE


# --- the close step on an old terminal already at its prompt (#806) --------------------


def test_close_sends_one_text_so_an_idle_terminal_closes(to: Harness) -> None:
    """AC-1: the old terminal sat at its prompt before the take-over, so no idle comes
    until something ends a turn (2026-11-14, 2026-11-16). The close step sends one short
    text while a wait already runs (PR #831 review 1: the fake's wait does not see a
    turn that ended before it started); the wait sees the idle and the terminal is
    closed, with no step by hand. Red on the script before #806 (it waited without
    sending) and on one that sends first and waits after it."""
    result = _take_over(to, "term_old")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "close" in _last(result)["done"]
    assert _orca(to) == [READ, WAIT, SEND, EXIT, CLOSE]
    assert "已關舊 terminal：term_old" in _out(result)


@pytest.mark.parametrize(
    "env",
    [
        ("TAKE_OVER_CLOSE_WAIT", "0"),
        ("TAKE_OVER_CLOSE_WAIT", "1m"),
        ("TAKE_OVER_CLOSE_SETTLE", "x"),
    ],
)
def test_take_over_refuses_a_close_wait_that_is_no_seconds(
    to: Harness, env: tuple
) -> None:
    result = to.run(
        "take_over.sh",
        "term_old",
        CLAUDE_CODE_SESSION_ID="sess-new",
        ORCA_TERMINAL_HANDLE="term_new",
        TMPDIR=to.temp.as_posix(),
        **{env[0]: env[1]},
    )
    assert result.returncode == 64, result.stdout + result.stderr
    assert to.calls("gh") == [] and _orca(to) == [] and _listener(to) == []


@pytest.mark.parametrize(
    ("setup", "calls", "words"),
    [
        # Gone (stale handle after a reboot, or closed by hand): read fails, so does all.
        (
            lambda h: [
                h.answer(f"orca_terminal_{sub}", {"ok": False, "error": "stale"})
                for sub in ("read", "send", "wait")
            ],
            [READ],
            # The command for a terminal that is gone (review suggestion 1).
            "--no-old-terminal --from close --comment-url " + COMMENT_URL,
        ),
        (
            lambda h: h.answer("orca_terminal_send", {"ok": False, "error": "x"}),
            [READ, WAIT, SEND],
            "送短訊失敗",
        ),
        (
            lambda h: h.answer(
                "orca_terminal_send", _ok({"send": {"accepted": False}})
            ),
            [READ, WAIT, SEND],
            "送短訊失敗",
        ),
    ],
    ids=["gone", "send-fails", "send-not-accepted"],
)
def test_close_fails_and_closes_nothing_when_the_old_terminal_cannot_take_the_text(
    to: Harness, setup, calls: list[str], words: str
) -> None:
    """AC-1: a terminal that is not there, or a text it does not take, fails close as
    before: nothing waited for after it, nothing closed, and --from close goes on."""
    setup(to)
    result = _take_over(to, "term_old")
    assert result.returncode == 1, result.stdout + result.stderr
    line = _last(result)
    assert line["failed"] == "close"
    assert line["done"] == ["heartbeat", "listener", "comment", "row"]
    assert words in line["reason"] and "未關" in line["reason"]
    assert _orca(to) == calls
    assert (
        f"bash tools/ops/take_over.sh term_old --from close --comment-url {COMMENT_URL}"
        in result.stderr
    )


# --- the old claude ends before its tab is closed (#1761) --------------------------------


def _close_refused(h: Harness, *words: str, **env: str) -> list[str]:
    """The run stops at close: nothing closed, nobody retired. Returns the terminal calls."""
    result = _take_over(h, "term_old", TAKE_OVER_EXIT_WAIT="2", **env)
    assert result.returncode == 1, result.stdout + result.stderr
    line = _last(result)
    assert line["failed"] == "close" and "未關" in line["reason"], line
    for word in words:
        assert word in line["reason"], line["reason"]
    again = f"take_over.sh term_old --from close --comment-url {COMMENT_URL}"
    assert again in result.stderr
    assert CLOSE not in _orca(h) and _retired(h) == []
    return _orca(h)


def _after_exit(h: Harness, tail: list[str]) -> None:
    """The old terminal shows this once /exit is sent."""
    h.answer("after_exit", _ok({"terminal": {"tail": tail, "draft": ""}}))
    h.write(
        "orca_terminal_send.hook",
        """tail -n 1 "$FAKE_DIR/orca_calls.log" | grep -q -- '--text /exit' \\
  && cp "$FAKE_DIR/after_exit.json" "$FAKE_DIR/orca_terminal_read.json"
exit 0
""",
    )


@pytest.mark.parametrize("script", ["deploy.sh", "close_task.sh", "dispatch.sh"])
def test_close_does_not_cut_off_a_deploy_of_the_old_coordinator(
    to: Harness, script: str
) -> None:
    shell = f"/bin/zsh -c source snapshot && eval 'bash tools/ops/{script} 1'"
    to.write(
        "ps_children",
        f" 4301 4300 {shell}\n 4302 4301 bash tools/ops/{script} 1\n 4303 4300 sleep 9\n",
    )
    calls = _close_refused(to, f"：bash tools/ops/{script} 1，未關")
    assert calls == [READ, WAIT, SEND], "/exit is not sent"


def test_close_prints_the_other_background_work_and_ends_it(to: Harness) -> None:
    to.write(
        "ps_children",
        " 4301 4300 /bin/zsh -c eval 'tail -f my-deploy.sh.log'\n"
        " 4302 4301 tail -f my-deploy.sh.log\n 4303 4300 sleep 9\n",
    )
    result = _take_over(to, "term_old")
    assert result.returncode == 0, result.stdout + result.stderr
    out = _out(result)
    start = out.index("舊統籌的 claude 底下的程序（跟著它結束）：")
    assert sorted(out[start + 1 : start + 3]) == [
        "  | sleep 9",
        "  | tail -f my-deploy.sh.log",
    ]
    assert out[start + 3 : start + 5] == [
        "舊統籌的 claude 已結束",
        "已關舊 terminal：term_old",
    ]


def test_close_stops_when_the_old_claudes_processes_cannot_be_read(to: Harness) -> None:
    to.write("ps_table_fails", "")
    assert _close_refused(to, "讀不到舊 claude 的子程序") == [READ, WAIT, SEND]


def test_close_picks_exit_and_stop_tasks_by_its_name(to: Harness) -> None:
    """The option's own number, not the one the cursor is on, and without an Enter."""
    to.write("exit_asks", "2")
    _after_exit(to, MENU)
    result = _take_over(to, "term_old")
    assert result.returncode == 0, result.stdout + result.stderr
    pick = "terminal send --terminal term_old --text 2 --json"
    assert _orca(to) == [READ, WAIT, SEND, EXIT, SCREEN_40, pick, CLOSE]


@pytest.mark.parametrize(
    "tail",
    [
        [row.replace("Exit and stop tasks", "Exit and end tasks") for row in MENU],
        [row.replace("Background work is running", "Leave?") for row in MENU],
        [row.replace("❯", " ") for row in MENU],
        [*MENU, "    4. Exit and stop tasks"],
        [*MENU, *(f"後來的第 {n} 行" for n in range(15))],
        ["Do you want to proceed?", "❯ 1. Yes", "  2. No"],
    ],
    ids=["option", "title", "no-cursor", "twice", "scrolled-by", "permission"],
)
def test_close_answers_no_menu_it_does_not_know(to: Harness, tail: list) -> None:
    to.write("exit_asks", "2")
    _after_exit(to, tail)
    calls = _close_refused(to, "沒有選")
    assert calls[:4] == [READ, WAIT, SEND, EXIT] and set(calls[4:]) == {SCREEN_40}


def test_close_stops_when_the_old_claude_does_not_end(to: Harness) -> None:
    to.write("exit_asks", "never")
    _after_exit(to, MENU)
    calls = _close_refused(to, "claude 還沒結束")
    assert len([c for c in calls if c.endswith("--text 2 --json")]) == 1, "picked once"


def test_a_session_file_that_is_empty_is_not_the_end(to: Harness) -> None:
    """The process says whether the claude has ended, not its session file."""
    to.write("exit_asks", "never")
    file = to.home / ".claude" / "sessions" / "4300.json"
    to.write(
        "orca_terminal_send.hook",
        f"""grep -q -- '--text /exit' \\
  "$FAKE_DIR/orca_calls.log" && : >'{file}'
exit 0
""",
    )
    _close_refused(to, "claude 還沒結束")
    assert file.read_text() == ""


def test_a_ps_that_says_nothing_is_not_the_end(to: Harness) -> None:
    to.write("ps_fails_later", "")
    _close_refused(to, "claude 還沒結束")


def test_a_deploy_that_starts_after_exit_stops_the_pick(to: Harness) -> None:
    to.write("exit_asks", "2")
    to.write("ps_later", " 4301 4300 bash tools/ops/deploy.sh\n")
    _after_exit(to, MENU)
    calls = _close_refused(to, "：bash tools/ops/deploy.sh，未關")
    assert calls == [READ, WAIT, SEND, EXIT, SCREEN_40], "no option is sent"


def test_going_on_with_the_menu_open_sends_nothing(to: Harness) -> None:
    """The Enter after the short text would pick the option the cursor is on."""
    to.write("exit_asks", "2")
    _after_exit(to, [row.replace("Exit and stop", "Exit and end") for row in MENU])
    before = _close_refused(to, "沒有選")
    again = ("--from", "close", "--comment-url", COMMENT_URL)
    result = _take_over(to, "term_old", *again, TAKE_OVER_EXIT_WAIT="2")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "選單還開著，要先處理" in _last(result)["reason"]
    assert _orca(to)[len(before) :] == [READ] and _retired(to) == []


@pytest.mark.parametrize(
    "tail",
    [
        ["Do you want to proceed?", "│ ❯ 1. Yes │", "│   2. No │"],
        ["Trust?", "Esc to cancel"],
    ],
    ids=["cursor", "footer"],
)
def test_close_sends_no_text_into_an_open_menu(to: Harness, tail: list) -> None:
    to.answer("orca_terminal_read", _ok({"terminal": {"tail": tail, "draft": ""}}))
    assert _close_refused(to, "選單還開著，要先處理") == [READ]


def test_close_stops_at_another_sessions_claude(to: Harness) -> None:
    file = to.home / ".claude" / "sessions" / "4300.json"
    file.write_text(file.read_text().replace("sess-old", "sess-user"))
    assert _close_refused(to, "另一個 session（sess-user）") == [READ]


def _agent(h: Harness, agent: str | None) -> None:
    h.write("no_claude", "")
    row = {"handle": "term_old"} | ({"agentIdentity": agent} if agent else {})
    h.answer("orca_terminal_show", _ok({"terminal": row}))


SHOW = "terminal show --terminal term_old --json"


def test_a_codex_coordinator_is_closed_as_before(to: Harness) -> None:
    _agent(to, "codex")
    assert _take_over(to, "term_old").returncode == 0
    assert _orca(to) == [READ, SHOW, WAIT, SEND, CLOSE]


def test_a_claude_that_has_ended_already_gets_no_text(to: Harness) -> None:
    """Going on after a run that stopped between the end and the close: no text would bring
    an idle from a shell."""
    _agent(to, None)
    assert _take_over(to, "term_old").returncode == 0
    assert _orca(to) == [READ, SHOW, CLOSE]


def test_close_stops_when_the_old_claude_is_not_found(to: Harness) -> None:
    _agent(to, "claude")
    assert _close_refused(to, "找不到它的程序") == [READ, SHOW]


def test_a_tab_still_listed_after_the_close_fails_close(to: Harness) -> None:
    to.write("close_ignored", "")
    result = _take_over(to, "term_old")
    assert result.returncode == 1, result.stdout + result.stderr
    assert "orca terminal list 還有它" in _last(result)["reason"]
    assert _retired(to) == []


def test_close_prints_the_old_screen_and_a_draft_with_a_hint(to: Harness) -> None:
    """AC-2: before the send takes it away, the old terminal's last screen and its draft
    (text in Orca's input box nobody sent) are printed, and a draft with text gets one
    line more pointing at 自動換手機制 4."""
    to.answer(
        "orca_terminal_read",
        _ok(
            {
                "terminal": {
                    "handle": "term_old",
                    "tail": SCREEN,
                    "draft": "明天記得停 daily\n第二行",
                }
            }
        ),
    )
    result = _take_over(to, "term_old")
    assert result.returncode == 0, result.stdout + result.stderr
    out = _out(result)
    start = out.index("舊 terminal term_old 的最後畫面：")
    assert out[start : start + 8] == [
        "舊 terminal term_old 的最後畫面：",
        "  | ● 已回報 #1。",
        "  | ",
        "  | ❯ ",
        "舊 terminal term_old 的 draft：",
        "  | 明天記得停 daily",
        "  | 第二行",
        "提示：舊 terminal 的輸入框有還沒送出的字（上面的 draft），可能是使用者留給舊統籌的話；"
        "關掉後讀不到，照 docs/COORDINATOR.md「自動換手機制」第 4 點處理",
    ]
    # Printed before the text is sent and the terminal closed.
    assert out.index("已關舊 terminal：term_old") > start + 7


# --- the closed step (#713) ------------------------------------------------------------


def _suite(
    conclusion, *, status="COMPLETED", event="push", workflow="CI", run=2
) -> dict:
    return {
        "status": status,
        "conclusion": conclusion,
        "workflowRun": {
            "databaseId": run,
            "event": event,
            "workflow": {"name": workflow},
        },
    }


# A GitHub app's suite with no workflow run sits beside the CI one on every merge commit.
APP_SUITE = {"status": "QUEUED", "conclusion": None, "workflowRun": None}


def _pr(
    number: int,
    head: str,
    *,
    merged=True,
    state=None,
    suites=None,
    base="master",
    total=None,
) -> dict:
    nodes = [APP_SUITE, _suite("SUCCESS")] if suites is None else suites
    return {
        "__typename": "PullRequest",
        "number": number,
        "state": state or ("MERGED" if merged else "CLOSED"),
        "merged": merged,
        "headRefName": head,
        "baseRefName": base,
        "mergeCommit": {
            "oid": f"{number:0>9}" + "f" * 31,
            "checkSuites": {
                "totalCount": len(nodes) if total is None else total,
                "nodes": nodes,
            },
        }
        if merged
        else None,
    }


def _issue(
    number: int, *prs: dict, reason: str = "COMPLETED", body: str | None = ""
) -> dict:
    links = [{k: v for k, v in p.items() if k != "__typename"} for p in prs]
    return {
        "__typename": "Issue",
        "number": number,
        "stateReason": reason,
        "body": body,
        "closedByPullRequestsReferences": {"totalCount": len(links), "nodes": links},
    }


def _closed(
    h: Harness,
    *nodes: dict,
    total: int | None = None,
    page: str = "closed",
    next_cursor: str | None = None,
) -> None:
    """The search page PAGE (closed for page 1, closed-<cursor> for the next ones, #787);
    NEXT_CURSOR set says there is a page after it."""
    count = len(nodes) if total is None else total
    info = {"hasNextPage": next_cursor is not None, "endCursor": next_cursor or "end"}
    search = {"issueCount": count, "pageInfo": info, "nodes": list(nodes)}
    h.answer(page, {"data": {"search": search}})


def _all_fine() -> list[dict]:
    """A task Issue with its merged PR, a research Issue with none, one not planned, a
    docs PR no Issue links, an Issue whose second PR replaced a closed one, and one not
    planned whose PR was closed unmerged (review 4)."""
    return [
        _pr(901, "task/900-a"),
        _issue(900, _pr(901, "task/900-a")),
        _issue(899),
        _issue(898, reason="NOT_PLANNED"),
        _pr(897, "docs/x"),
        _issue(896, _pr(894, "task/896-old", merged=False), _pr(895, "task/896-b")),
        _issue(893, _pr(892, "task/893-a", merged=False), reason="NOT_PLANNED"),
    ]


MASTER_WORKTREE = "worktree /repo\nHEAD " + "a" * 40 + "\nbranch refs/heads/master\n"


def _closed_only(h: Harness, *args: str) -> subprocess.CompletedProcess:
    return h.run("take_over.sh", "--closed-only", *args, TMPDIR=h.temp.as_posix())


def _report(result: subprocess.CompletedProcess) -> list[str]:
    return [ln for ln in result.stdout.splitlines() if ln.strip()]


def test_closed_step_all_fine_is_one_line(to: Harness) -> None:
    """AC-1: nothing wrong prints the header and one line for the rest. One page (#787
    AC-1): one gh call, the report as it was before paging."""
    _closed(to, *_all_fine())
    to.write("git_worktrees.txt", MASTER_WORKTREE)
    to.write("branches.txt", "master\ntask/7130-other\n")
    result = _closed_only(to)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _report(result) == [
        "關閉單核對（2026-10-23T12:00:00Z 之後關閉的 Issue 5 張、PR 2 個）："
        "異常或未查完 0 張",
        "  其餘正常：Issue 5 張（連同它們的 PR）、沒有連到 Issue 的 PR 1 個；"
        "沒有 PR 的 Issue：#899、#898；不做（PR 都沒合併）的 Issue：#893",
    ]
    # One gh call, read only: no heartbeat, record, terminal or listener touched.
    assert len(to.calls("gh")) == 1
    assert _orca(to) == [] and _listener(to) == []
    heartbeat = (to.data / "logs" / "coordinator-heartbeat.json").read_text(
        encoding="utf-8"
    )
    assert "sess-old" in heartbeat
    assert not list((to.data / "logs").glob("take-over-*"))
    assert list(to.temp.iterdir()) == []


WT_900 = "worktree /wt/900\nHEAD " + "b" * 40 + "\nbranch refs/heads/task/900-a\n"
CI_LINE = "  #900 Issue：PR #901 的 merge commit 000000901（master）"


@pytest.mark.parametrize(
    ("nodes", "worktrees", "branches", "want"),
    [
        (
            [_issue(900, _pr(901, "task/900-a", merged=False))],
            "",
            "",
            "  #900 Issue：PR #901 關閉未合併",
        ),
        (
            [_issue(900, _pr(901, "task/900-a", merged=False, state="OPEN"))],
            "",
            "",
            "  #900 Issue：PR #901 還是 open",
        ),
        (
            [_issue(900, _pr(901, "task/900-a", suites=[_suite("FAILURE")]))],
            "",
            "",
            CI_LINE + "CI 是 failure",
        ),
        (
            # The newest run decides: a red one after a green one is not fine.
            [
                _issue(
                    900,
                    _pr(
                        901,
                        "task/900-a",
                        suites=[_suite("SUCCESS", run=1), _suite("CANCELLED", run=3)],
                    ),
                )
            ],
            "",
            "",
            CI_LINE + "CI 是 cancelled",
        ),
        (
            [
                _issue(
                    900,
                    _pr(901, "task/900-a", suites=[_suite(None, status="IN_PROGRESS")]),
                )
            ],
            "",
            "",
            CI_LINE + "CI 還沒跑完",
        ),
        (
            # Only the CI workflow's push run counts: a schedule run or another
            # workflow is no result.
            [
                _issue(
                    900,
                    _pr(
                        901,
                        "task/900-a",
                        suites=[
                            APP_SUITE,
                            _suite("SUCCESS", event="schedule"),
                            _suite("SUCCESS", workflow="Other"),
                        ],
                    ),
                )
            ],
            "",
            "",
            CI_LINE + "沒有 CI 結果",
        ),
        (
            [_issue(900, _pr(901, "task/900-a"))],
            WT_900,
            "",
            "  #900 Issue：worktree 還在（task/900-a：/wt/900）",
        ),
        (
            [_issue(900, _pr(901, "task/900-a"))],
            "",
            "task/900-a",
            "  #900 Issue：branch task/900-a 還在",
        ),
        (
            # No PR: only task/<n>-* is checked.
            [_issue(900)],
            "",
            "task/900-research",
            "  #900 Issue：branch task/900-research 還在",
        ),
        (
            # A PR no closed Issue links: merged, CI and branch on its own.
            [_pr(897, "docs/x", merged=False)],
            "",
            "docs/x",
            "  #897 PR：關閉未合併；branch docs/x 還在",
        ),
        (
            [_pr(897, "docs/x", suites=[_suite("FAILURE")])],
            "",
            "",
            "  #897 PR：PR #897 的 merge commit 000000897（master）CI 是 failure",
        ),
        (
            # Review 1: the CI run is not among the 20 suites read: not read, not
            # "no result".
            [
                _issue(
                    900,
                    _pr(901, "task/900-a", suites=[APP_SUITE] * 20, total=21),
                )
            ],
            "",
            "",
            CI_LINE + "CI 未查完（check suite 共 21 個，只讀了 20 個）",
        ),
        (
            # Review 5: a PR into another branch than master.
            [_issue(900, _pr(901, "task/900-a", suites=[APP_SUITE], base="feat/x"))],
            "",
            "",
            "  #900 Issue：PR #901 的 merge commit 000000901（feat/x）"
            "沒有 CI 結果（目標分支 feat/x 不是 master）",
        ),
        (
            # Review 2: a detached worktree has no branch line; its directory is the
            # task's (Orca names it task-<n>-<slug>).
            [_issue(900, _pr(901, "task/900-a"))],
            "worktree C:/w/task-900-a\nHEAD " + "c" * 40 + "\ndetached\n",
            "",
            "  #900 Issue：worktree 還在（detached：C:/w/task-900-a）",
        ),
        (
            [_issue(900)],
            "worktree /w/task-900-x\nHEAD "
            + "c" * 40
            + "\ndetached\nprunable gitdir file points to non-existent location\n",
            "",
            "  #900 Issue：worktree 還在（detached、prunable：/w/task-900-x）",
        ),
        (
            # Review 3: the head branch of a linked PR closed unmerged is checked too.
            [
                _issue(
                    900,
                    _pr(899, "task/900-old", merged=False),
                    _pr(901, "feature-x"),
                )
            ],
            "",
            "feature-x",
            "  #900 Issue：branch feature-x 還在",
        ),
    ],
    ids=[
        "not-merged",
        "pr-open",
        "ci-red",
        "ci-newest-red",
        "ci-pending",
        "ci-missing",
        "worktree-left",
        "branch-left",
        "no-pr-branch-left",
        "lone-pr-not-merged",
        "lone-pr-red",
        "ci-unread",
        "ci-not-master",
        "worktree-detached",
        "worktree-prunable",
        "unmerged-pr-branch-left",
    ],
)
def test_closed_step_prints_each_kind_of_problem(
    to: Harness, nodes: list, worktrees: str, branches: str, want: str
) -> None:
    """AC-1: each problem gets its own line, the fine ones are counted on one line."""
    fine = [n for n in _all_fine() if n.get("number") not in (900, 901, 897)]
    _closed(to, *fine, *nodes)
    to.write("git_worktrees.txt", MASTER_WORKTREE + "\n" + worktrees)
    to.write("branches.txt", "master\n" + branches + "\n")
    result = _closed_only(to)
    assert result.returncode == 0, result.stdout + result.stderr
    lines = _report(result)
    assert lines[0].endswith("：異常或未查完 1 張"), lines
    assert lines[1:] == [want, lines[2]]
    assert lines[2].startswith("  其餘正常：Issue ")


def test_closed_step_says_what_it_could_not_read(to: Harness) -> None:
    """A failed gh call, an answer with no data, or more than a page: 未查完, and the
    take-over still goes on (the step never fails the run)."""
    to.write("fail_graphql", "")
    assert _report(_closed_only(to)) == [
        "關閉單核對：未查完（gh api graphql 失敗；gh 呼叫 1 次）"
    ]
    (to.fake / "fail_graphql").unlink()
    to.answer("closed", {"errors": [{"message": "x"}]})
    assert _report(_closed_only(to)) == [
        "關閉單核對：未查完（GraphQL 的回答沒有 data.search；gh 呼叫 1 次）"
    ]
    _closed(to, *_all_fine(), total=150)
    assert _report(_closed_only(to))[-1] == (
        "  未查完：關閉的 Issue／PR 共 150 張，只讀了 7 張"
    )
    # Review 6: closed-check failing otherwise (a Python error) says so, the traceback
    # on stderr.
    to.answer("closed", {"data": {"search": {"issueCount": "x", "nodes": []}}})
    broken = _closed_only(to)
    assert _report(broken) == [
        "關閉單核對：未查完（closed-check 失敗，exit 1；gh 呼叫 1 次）"
    ]
    assert "Traceback" in broken.stderr
    to.write("fail_graphql", "")
    result = _take_over(to, "term_old")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "closed" in _last(result)["done"]
    assert "關閉單核對：未查完（gh api graphql 失敗；gh 呼叫 1 次）" in result.stdout


ALL_FINE_REPORT = [
    "關閉單核對（2026-10-23T12:00:00Z 之後關閉的 Issue 5 張、PR 2 個）：異常或未查完 0 張",
    "  其餘正常：Issue 5 張（連同它們的 PR）、沒有連到 Issue 的 PR 1 個；"
    "沒有 PR 的 Issue：#899、#898；不做（PR 都沒合併）的 Issue：#893",
]


def _graphql_calls(h: Harness) -> list[str]:
    return [c for c in h.calls("gh") if c.startswith("api graphql ")]


# Every page asks the same search, sorted by creation time (PR #788 review): best match
# leaves ties in any order from one call to the next.
SORTED_SEARCH = (
    "api graphql -f q=repo:YiCheng0608/stock-lab is:closed "
    "closed:>=2026-10-23T12:00:00Z sort:created-asc -f query="
)


def _searches(calls: list[str]) -> list[str]:
    return [c.split(" -f query=", 1)[0] + " -f query=" for c in calls]


def test_closed_step_reads_the_next_page_by_its_cursor(to: Harness) -> None:
    """#787 AC-1: two pages read are one report, counted over both; an Issue the second
    page repeats (one closed in between moves the others along) is counted once. Red
    before paging: only the first page was read, and its issueCount said 未查完."""
    fine = _all_fine()
    _closed(to, *fine[:4], total=len(fine), next_cursor="c2")
    _closed(to, fine[3], *fine[4:], total=len(fine), page="closed-c2")
    to.write("git_worktrees.txt", MASTER_WORKTREE)
    to.write("branches.txt", "master\n")
    result = _closed_only(to)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _report(result) == ALL_FINE_REPORT
    calls = _graphql_calls(to)
    assert len(calls) == 2
    assert _searches(calls) == [SORTED_SEARCH] * 2
    assert " -f after=" not in calls[0]
    assert calls[1].endswith(" -f after=c2")
    assert list(to.temp.iterdir()) == []


def test_closed_step_stops_after_three_pages(to: Harness) -> None:
    """#787 AC-1: a third page that has a next one is 未查完（超過 300 張）; no fourth
    page is read."""
    fine = _all_fine()
    _closed(to, *fine[:2], total=350, next_cursor="c2")
    _closed(to, *fine[2:4], total=350, page="closed-c2", next_cursor="c3")
    _closed(to, *fine[4:], total=350, page="closed-c3", next_cursor="c4")
    to.write("git_worktrees.txt", MASTER_WORKTREE)
    to.write("branches.txt", "master\n")
    result = _closed_only(to)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _report(result) == ALL_FINE_REPORT + [
        "  未查完（超過 300 張）：關閉的 Issue／PR 共 350 張，只讀了 7 張"
    ]
    calls = _graphql_calls(to)
    assert [c.rsplit(" -f after=", 1)[-1] for c in calls[1:]] == ["c2", "c3"]
    assert _searches(calls) == [SORTED_SEARCH] * 3


@pytest.mark.parametrize(
    ("setup", "want"),
    [
        (
            lambda h: h.write("fail_closed-c2", ""),
            "關閉單核對：未查完（第 2 頁 gh api graphql 失敗；gh 呼叫 2 次）",
        ),
        (
            lambda h: h.answer("closed-c2", {"errors": [{"message": "x"}]}),
            "關閉單核對：未查完（第 2 頁 GraphQL 的回答沒有 data.search；gh 呼叫 2 次）",
        ),
        (
            lambda h: h.answer(
                "closed-c2",
                {
                    "data": {
                        "search": {
                            "issueCount": 7,
                            "pageInfo": {"hasNextPage": True, "endCursor": None},
                            "nodes": [],
                        }
                    }
                },
            ),
            "關閉單核對：未查完（第 2 頁 說有下一頁卻沒有游標；gh 呼叫 2 次）",
        ),
    ],
    ids=["gh-fails", "no-data", "no-cursor"],
)
def test_closed_step_a_page_it_cannot_read_leaves_all_unread(
    to: Harness, setup, want: str
) -> None:
    """#787 AC-1: a later page that cannot be read is 未查完 with its page and the gh
    calls made; the pages read before it are not reported as if complete."""
    fine = _all_fine()
    _closed(to, *fine[:4], total=len(fine), next_cursor="c2")
    setup(to)
    result = _closed_only(to)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _report(result) == [want]
    assert len(_graphql_calls(to)) == 2
    assert list(to.temp.iterdir()) == []


# --- #1275: the AC lines of an Issue closed as completed ------------------------------
AC_LINE_1043 = "  #1043 Issue：AC-1、AC-2、AC-3 未勾，也沒有提到它們的未兌現承諾"


def _commitment(h: Harness, record: dict) -> None:
    with (h.data / "logs" / "commitments.jsonl").open("a", encoding="utf-8") as out:
        out.write(json.dumps(record, ensure_ascii=False) + "\n")


@pytest.mark.parametrize("case", list(PRECEDENTS))
def test_closed_step_reports_ac_lines_left_without_a_commitment(
    to: Harness, case: str
) -> None:
    """AC-2, AC-3 (#1275): #1043 and #1147 as their PRs closed them are reported with
    the AC no commitment names (c53 and c128 name AC-4 only); ticked by hand on 12/05
    they are fine. The query reads the body, and the run writes nothing."""
    number, body, records, left = PRECEDENTS[case]
    for record in records:
        _commitment(to, record)
    head = f"task/{number}-a"
    _closed(to, _pr(9000, head), _issue(number, _pr(9000, head), body=body))
    before = (to.data / "logs" / "commitments.jsonl").read_bytes()
    result = _closed_only(to)
    assert result.returncode == 0, result.stdout + result.stderr
    names = "、".join(f"AC-{n}" for n in left)
    assert _report(result) == [
        "關閉單核對（2026-10-23T12:00:00Z 之後關閉的 Issue 1 張、PR 1 個）："
        f"異常或未查完 {1 if left else 0} 張",
        *(
            [f"  #{number} Issue：{names} 未勾，也沒有提到它們的未兌現承諾"]
            if left
            else []
        ),
        f"  其餘正常：Issue {0 if left else 1} 張（連同它們的 PR）、沒有連到 Issue 的 PR 0 個",
    ]
    assert " body " in _cj().CLOSED_QUERY
    assert (to.data / "logs" / "commitments.jsonl").read_bytes() == before


@pytest.mark.parametrize(
    ("body", "extra", "reason"),
    [
        (BODY_1043_TICKED, [], "COMPLETED"),
        # Each AC left has its own commitment, one of them without a time.
        (
            BODY_1043,
            [
                {**C53, "id": "c60", "text": "#1043 AC-1、AC-2：讀回"},
                {**C53, "id": "c61", "due": None, "text": "AC-3 部署後"},
            ],
            "COMPLETED",
        ),
        (BODY_1043, [], "NOT_PLANNED"),
        (BODY_1043, [], "DUPLICATE"),
    ],
    ids=["all-ticked", "each-promised", "not-planned", "duplicate"],
)
def test_closed_step_takes_ac_lines_ticked_promised_or_dropped(
    to: Harness, body: str, extra: list, reason: str
) -> None:
    """AC-2: every AC ticked, or each one left named by a commitment not kept yet, is
    fine; an Issue not planned or a duplicate is not checked."""
    for record in [C53, *extra]:
        _commitment(to, record)
    _closed(to, _issue(1043, _pr(1055, "task/1043-a"), body=body, reason=reason))
    result = _closed_only(to)
    assert result.returncode == 0, result.stdout + result.stderr
    lines = _report(result)
    assert lines[0].endswith("：異常或未查完 0 張"), lines
    assert len(lines) == 2


def test_closed_step_says_when_the_ac_lines_were_not_read(to: Harness) -> None:
    """AC-2: a body not in the answer, or a commitments file that cannot be read while an
    AC is not ticked, is listed as AC 未查完: never counted as fine, never a false
    problem (review 7431989443 suggestion 1)."""
    _closed(
        to,
        _issue(1043, body=BODY_1043),
        _issue(1050, body=None),
        _issue(1051, body=BODY_1043_TICKED.replace("- [ ] AC-4", "- [x] AC-4")),
    )
    result = to.run(
        "take_over.sh",
        "--closed-only",
        TMPDIR=to.temp.as_posix(),
        STOCK_DATA_DIR=(to.root / "no-such-data").as_posix(),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    lines = _report(result)
    no_logs = (to.root / "no-such-data" / "logs").as_posix()
    assert lines[:3] == [
        "關閉單核對（2026-10-23T12:00:00Z 之後關閉的 Issue 3 張、PR 0 個）："
        "異常或未查完 2 張",
        "  #1050 Issue：AC 未查完（讀不到本文）",
        "  #1043 Issue：AC 未查完（AC-1、AC-2、AC-3、AC-4 未勾，"
        f"讀不到承諾檔：沒有 logs/ 目錄：{no_logs}）",
    ]
    assert lines[3].startswith("  其餘正常：Issue 1 張")
    assert not [ln for ln in lines if "未勾，也沒有" in ln]
    # A line of the file that cannot be read: the same, with the line named.
    (to.data / "logs" / "commitments.jsonl").write_text("{not json\n", encoding="utf-8")
    lines = _report(_closed_only(to))
    assert any(
        ln.startswith("  #1043 Issue：AC 未查完（") and "第 1 列讀不懂" in ln
        for ln in lines
    ), lines


def test_closed_check_ac_rule_in_process() -> None:
    """AC-2: closed_check with the commitments as a list, the reason they were not read,
    and none given (the callers of before #1275)."""
    doc = {
        "data": {"search": {"issueCount": 1, "nodes": [_issue(1043, body=BODY_1043)]}}
    }
    assert AC_LINE_1043 in _cj().closed_check(doc, "", "", "T", [C53])
    assert "  #1043 Issue：AC-1、AC-2、AC-3、AC-4 未勾，也沒有提到它們的未兌現承諾" in (
        _cj().closed_check(doc, "", "", "T", [{**C53, "issue": 1044, "url": None}])
    )
    lines = _cj().closed_check(doc, "", "", "T")
    assert lines[1] == (
        "  #1043 Issue：AC 未查完（AC-1、AC-2、AC-3、AC-4 未勾，讀不到承諾檔：沒有給承諾檔）"
    )


# #1675 AC-2: what a commitment's text names. Open: AC-1 to AC-4 and AC-10.
RANGE_BODY = "".join(f"- [ ] AC-{n}：留著。\n" for n in (1, 2, 3, 4, 10))


@pytest.mark.parametrize(
    ("text", "left"),
    [
        ("勾 AC-1～3", [4, 10]),
        ("勾 AC-1～AC-4", [10]),
        ("勾 AC-1～4", [10]),
        ("勾 AC-1~3", [4, 10]),
        ("勾 AC-1 ～ AC-3", [4, 10]),
        ("勾 AC-2～2", [1, 3, 4, 10]),
        # AC-1 is not AC-10, nor is a range to 4 one to 10.
        ("勾 AC-1", [2, 3, 4, 10]),
        ("勾 AC-1～4、AC-10", []),
        ("勾 AC-10", [1, 2, 3, 4]),
        ("勾 AC-100～AC-102", [1, 2, 3, 4, 10]),
        # Reversed ends are no range: only what is written out counts.
        ("勾 AC-3～1", [1, 2, 4, 10]),
        ("勾 AC-3～AC-1", [2, 4, 10]),
        # `~~` is no range sign: a struck AC-1 still names AC-1 (as before #1675), and
        # AC-1~~3 names AC-1 only.
        ("~~AC-1~~ AC-3", [2, 4, 10]),
        ("AC-1~~3", [2, 3, 4, 10]),
        # PR #1678 review: a date, a time or an amount after `~` is no end of a range;
        # a bare end past the body's last AC (10) is none either, one written AC-<b> is.
        ("勾 AC-2 ~ 12/24", [1, 3, 4, 10]),
        ("勾 AC-2 ~30 分鐘", [1, 3, 4, 10]),
        ("AC-4 ~ 2026-12-25 前", [1, 2, 3, 10]),
        ("勾 AC-2～3:00 讀回", [1, 3, 4, 10]),
        ("勾 AC-1～AC-12", []),
    ],
)
def test_uncovered_ac_takes_a_range(text: str, left: list[int]) -> None:
    """#1675 AC-1, AC-2: a range (～ or ~, AC-<b> or <b> at its end) names every AC
    between its ends; AC-1 never covers AC-10; reversed ends name only what they write."""
    commitments = _cj()._commitments()
    adds = [{**C53, "text": text}]
    assert commitments.uncovered_ac(RANGE_BODY, 1043, adds) == left
    # A range in a commitment of another Issue names nothing here.
    other = [{**C53, "issue": 1044, "url": None, "text": text}]
    assert commitments.uncovered_ac(RANGE_BODY, 1043, other) == [1, 2, 3, 4, 10]


def test_closed_check_without_git_listings_says_so() -> None:
    doc = {"data": {"search": {"issueCount": 1, "nodes": [_issue(900)]}}}
    lines = _cj().closed_check(doc, None, None, "T")
    assert lines[-2:] == [
        "  未查完：讀不到 git worktree list，worktree 沒有核對",
        "  未查完：讀不到本地 branch，branch 沒有核對",
    ]
    links = _issue(900, *[_pr(n, f"task/900-{n}") for n in range(901, 911)])
    links["closedByPullRequestsReferences"]["totalCount"] = 12
    doc = {"data": {"search": {"issueCount": 1, "nodes": [links]}}}
    assert "  未查完：#900 連到 12 個 PR，只讀了 10 個" in _cj().closed_check(
        doc, "", "", "T"
    )


@pytest.mark.parametrize(
    "args",
    [
        ("term_old",),
        ("--no-old-terminal",),
        ("--from", "closed"),
        ("--from", "heartbeat"),
        ("--session-id", "sess-new"),
        ("--terminal", "term_new"),
        ("--data-dir", "/x"),
    ],
    ids=["handle", "no-old", "from", "from-default", "session", "terminal", "data"],
)
def test_closed_only_takes_no_take_over_arguments(to: Harness, args: tuple) -> None:
    result = _closed_only(to, *args)
    assert result.returncode == 64, result.stdout + result.stderr
    assert to.calls("gh") == []


def test_take_over_goes_on_from_the_closed_step(to: Harness) -> None:
    to.write("fail_patch", "")
    assert _take_over(to, "term_old").returncode == 1
    (to.fake / "fail_patch").unlink()
    result = _take_over(
        to, "term_old", "--from", "closed", "--comment-url", COMMENT_URL
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert _last(result)["done"] == ["closed", "memory"]


def test_the_handover_text_runs_take_over() -> None:
    """AC-4: the handover text hands the mechanical steps to take_over.sh instead of
    listing them, and 統籌承諾 writes the commitments file as well as the comment. The
    handover text is in 開啟命令 of the reference since #850 (決定 7016472613)."""
    docs = OPS.parents[1] / "docs"
    text = (docs / "COORDINATOR.md").read_text(encoding="utf-8")
    reference = (docs / "ops" / "COORDINATOR_REFERENCE.md").read_text(encoding="utf-8")
    handover = (
        reference.split("接手文固定如下", 1)[1]
        .split("```text\n", 1)[1]
        .split("\n```", 1)[0]
    )
    assert "bash tools/ops/take_over.sh <舊 handle>" in handover
    assert "bash tools/ops/patrol.sh" in handover
    # The steps take_over.sh does are not left in the text to be done by hand.
    for manual in (
        "wake_listener_start.sh",
        "orca terminal close",
        "orca terminal wait",
    ):
        assert manual not in handover, manual
    # #713: the closed Issues and PRs are checked by take_over.sh; only what it lists as
    # wrong or not read has its last comment read.
    assert "合併的 PR 的最後一則留言" not in handover
    assert "核對最近 48 小時內關閉的 Issue 與合併的 PR" in handover
    assert "列為異常或未查完的那幾張的最後一則留言" in handover
    promise = next(ln for ln in text.splitlines() if ln.startswith("- **統籌承諾**"))
    assert "commit.sh add" in promise and "commitments.jsonl" in promise


# --- coordinator_json.replace_coordinator_row ---------------------------------------


def _cj():
    spec = importlib.util.spec_from_file_location(
        "coordinator_json", OPS / "coordinator_json.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("body", "want"),
    [
        ("## 現任統籌\n- old\n", "## 現任統籌\n- NEW\n"),
        ("## 現任統籌\r\n- old", "## 現任統籌\r\n- NEW"),
        (
            "a\r\r## 現任統籌  \r- old\r\r## b\r- c",
            "a\r\r## 現任統籌  \r- NEW\r\r## b\r- c",
        ),
        (
            "## 現任統籌\n說明\n\n- old\u2028x\n## 下一節\n- y\n",
            "## 現任統籌\n說明\n\n- NEW\n## 下一節\n- y\n",
        ),
    ],
    ids=["lf", "crlf-last", "cr", "ls-in-row"],
)
def test_replace_coordinator_row_keeps_every_other_character(
    body: str, want: str
) -> None:
    assert _cj().replace_coordinator_row(body, "- NEW") == want


def test_replace_coordinator_row_takes_one_line_only() -> None:
    with pytest.raises(ValueError):
        _cj().replace_coordinator_row("## 現任統籌\n- old\n", "- a\n- b")
    with pytest.raises(ValueError):
        _cj().replace_coordinator_row("## 現任統籌\n- old\n", "no dash")


# --- retired coordinators (#1676) ------------------------------------------------------
# Orca restores coordinator terminals take_over.sh closed (2026-12-19 18:36, 9 of them;
# 2026-12-20 01:54, 2): each `claude --resume`s the old session. The close step appends
# the old session to <data>/logs/retired-coordinators.jsonl, which agent_guard.cjs and
# coordinator_agent.sh read.

RETIRED = "retired-coordinators.jsonl"


def _retired(h: Harness) -> list[dict]:
    path = h.data / "logs" / RETIRED
    if not path.exists():
        return []
    return [json.loads(ln) for ln in path.read_text(encoding="utf-8").splitlines()]


def _row(old="sess-old", handle="term_old") -> dict:
    return {
        "session_id": old,
        "terminal_handle": handle,
        "successor_session_id": "sess-new",
        "successor_terminal_handle": "term_new",
        "retired_at": "2026-10-25T12:00:00Z",
    }


def test_close_retires_the_old_session(to: Harness) -> None:
    """AC-1: a close that closed the old terminal appends one row, and the record keeps
    the old session id for a run going on with --from."""
    (to.data / "logs" / RETIRED).write_text(
        json.dumps({"session_id": "sess-older"}) + "\n", encoding="utf-8"
    )
    result = _take_over(to, "term_old")
    assert result.returncode == 0, result.stdout + result.stderr
    assert _retired(to) == [{"session_id": "sess-older"}, _row()]
    assert (
        f"退役清單：sess-old（term_old）由 term_new 接手（{to.data.as_posix()}/logs/{RETIRED}）"
        in _out(result)
    )


@pytest.mark.parametrize(
    "setup",
    [
        lambda h: h.write("wait_never", ""),
        lambda h: h.answer("orca_terminal_send", {"ok": False, "error": "x"}),
        lambda h: h.answer("orca_terminal_close", {"ok": False, "error": "x"}),
        lambda h: h.answer("orca_terminal_read", {"ok": False, "error": "gone"}),
        lambda h: h.write("fail_patch", ""),
    ],
    ids=["never-idle", "send-fails", "close-fails", "gone", "before-close"],
)
def test_a_close_that_fails_retires_nothing(to: Harness, setup) -> None:
    setup(to)
    result = _take_over(to, "term_old")
    assert result.returncode == 1, result.stdout + result.stderr
    assert not (to.data / "logs" / RETIRED).exists()


def test_going_on_from_close_retires_the_old_session(to: Harness) -> None:
    to.write("wait_never", "")
    assert _take_over(to, "term_old").returncode == 1
    assert _retired(to) == []
    (to.fake / "wait_never").unlink()
    result = _take_over(to, "term_old", "--from", "close", "--comment-url", COMMENT_URL)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _retired(to) == [_row()]


def test_going_on_without_the_old_terminal_retires_the_old_session(to: Harness) -> None:
    """The old terminal went away after a failed close: --no-old-terminal --from close
    (the command the failure prints) still retires the session the heartbeat named."""
    to.answer("orca_terminal_read", {"ok": False, "error": "gone"})
    assert _take_over(to, "term_old").returncode == 1
    result = _take_over(
        to, "--no-old-terminal", "--from", "close", "--comment-url", COMMENT_URL
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert _retired(to) == [_row()]


def test_no_old_terminal_retires_the_heartbeats_session(to: Harness) -> None:
    result = _take_over(to, "--no-old-terminal")
    assert result.returncode == 0, result.stdout + result.stderr
    assert _retired(to) == [_row()]


def test_no_old_session_retires_nothing_and_says_so(to: Harness) -> None:
    (to.data / "logs" / "coordinator-heartbeat.json").unlink()
    result = _take_over(to, "--no-old-terminal")
    assert result.returncode == 0, result.stdout + result.stderr
    assert _retired(to) == []
    assert any(ln.startswith("退役清單：未寫") for ln in _out(result))


def test_a_session_already_retired_is_not_written_twice(to: Harness) -> None:
    (to.data / "logs" / RETIRED).write_text(json.dumps(_row()) + "\n", encoding="utf-8")
    result = _take_over(to, "term_old")
    assert result.returncode == 0, result.stdout + result.stderr
    assert _retired(to) == [_row()]


def test_a_list_that_cannot_be_written_fails_close(to: Harness) -> None:
    (to.data / "logs" / RETIRED).mkdir()
    result = _take_over(to, "term_old")
    assert result.returncode == 1, result.stdout + result.stderr
    line = _last(result)
    assert line["failed"] == "close"
    assert "退役清單" in line["reason"]
    assert "--no-old-terminal --from close" in line["reason"]
    # The old terminal is closed: relisten is skipped on going on, so the listener is
    # started by hand after it (PR #1681 review 2).
    assert "bash tools/ops/wake_listener_start.sh" in line["reason"]


def test_a_row_without_a_newline_before_it_gets_one(to: Harness) -> None:
    """PR #1681 review 3: a row added by hand without its newline; the new row goes on a
    line of its own, and each line is one JSON object agent_guard.cjs can read."""
    (to.data / "logs" / RETIRED).write_text(
        json.dumps({"session_id": "sess-older"}), encoding="utf-8"
    )
    result = _take_over(to, "term_old")
    assert result.returncode == 0, result.stdout + result.stderr
    assert _retired(to) == [{"session_id": "sess-older"}, _row()]


# --- coordinator_agent.sh (#1676) -------------------------------------------------------

FAKE_CLAUDE = (
    '#!/usr/bin/env bash\nprintf \'%s\\n\' "$*" >>"$FAKE_DIR/claude_calls.log"\n'
)
FLAGS = "--model opus --effort xhigh --autocompact 400k"


@pytest.fixture
def agent(tmp_path) -> Harness:
    h = Harness(tmp_path)
    path = h.bin / "claude"
    path.write_text(FAKE_CLAUDE, encoding="utf-8", newline="\n")
    path.chmod(0o755)
    return h


def _heartbeat(h: Harness, session="sess-now", minutes=5) -> None:
    from test_coordinator_scripts import NOW

    at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - minutes * 60))
    (h.data / "logs" / "coordinator-heartbeat.json").write_text(
        json.dumps(
            {"session_id": session, "terminal_handle": "term_now", "written_at": at},
            separators=(",", ":"),
        ),
        encoding="utf-8",
    )


def _start(h: Harness, *args: str) -> subprocess.CompletedProcess:
    return h.run("coordinator_agent.sh", *args, STOCK_AGENT_PROVIDER="claude")


def test_agent_refuses_to_resume_a_retired_session(agent: Harness) -> None:
    """AC-1: the restored old coordinator's resume (2026-12-19, 2026-12-20)."""
    (agent.data / "logs" / RETIRED).write_text(
        json.dumps(_row("e1761e70-aaaa", "term_old")) + "\n", encoding="utf-8"
    )
    result = _start(agent, "e1761e70-aaaa")
    assert result.returncode == 3, result.stdout + result.stderr
    assert "已換手退役" in result.stderr and "term_new" in result.stderr
    assert "請關掉這個分頁" in result.stderr
    assert agent.calls("claude") == []


def test_agent_refuses_a_second_coordinator_while_the_heartbeat_is_fresh(
    agent: Harness,
) -> None:
    """AC-1: a heartbeat of another session under 60 minutes old without its handoff
    marker: neither a new session nor the resume of another one starts."""
    _heartbeat(agent, minutes=59)
    for args in ((), ("sess-other",)):
        result = _start(agent, *args)
        assert result.returncode == 3, result.stdout + result.stderr
        assert "term_now" in result.stderr and "sess-now" in result.stderr
    assert agent.calls("claude") == []


@pytest.mark.parametrize(
    ("setup", "args"),
    [
        # The current coordinator opens its successor: its handoff marker is there.
        (
            lambda h: (
                _heartbeat(h),
                (h.data / "logs" / "handoff-sess-now.json").write_text(
                    "{}", encoding="utf-8"
                ),
            ),
            (),
        ),
        # The current coordinator itself is resumed (after a reboot).
        (lambda h: _heartbeat(h), ("sess-now",)),
        # The heartbeat is an hour old, or there is none.
        (lambda h: _heartbeat(h, minutes=60), ()),
        (lambda h: None, ()),
        # A heartbeat that cannot be read is no live coordinator: a line, then the start.
        (
            lambda h: (h.data / "logs" / "coordinator-heartbeat.json").write_text(
                "{", encoding="utf-8"
            ),
            (),
        ),
        # The list does not exist (no take-over yet), or cannot be read.
        (lambda h: None, ("sess-any",)),
        (lambda h: (h.data / "logs" / RETIRED).mkdir(), ("sess-any",)),
    ],
    ids=[
        "handoff",
        "resume-current",
        "stale",
        "no-heartbeat",
        "bad-heartbeat",
        "no-list",
        "list-unreadable",
    ],
)
def test_agent_starts_otherwise(agent: Harness, setup, args: tuple) -> None:
    """AC-2: the hand-over itself, the current coordinator's resume and a start with no
    live coordinator go on as before."""
    setup(agent)
    result = _start(agent, *args)
    assert result.returncode == 0, result.stdout + result.stderr
    want = FLAGS + (f" --resume {args[0]}" if args else "")
    assert agent.calls("claude") == [want]
