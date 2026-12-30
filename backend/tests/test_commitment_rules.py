"""What commit.sh add refuses, what patrol.sh lists and the AC dispatch.sh stops at (#1759).

The cases marked 12-22 are the conflicts found by hand on 2026-12-22 and 23: #1440's quiet
Docker on a morning of research DB writes, #1736 put both first and last, #1744's copy left
waiting after what held it was done. The harness is test_coordinator_scripts.py's."""

from __future__ import annotations

import json
import os
import shlex
import sys
from datetime import datetime, timedelta, timezone

import pytest
from test_coordinator_scripts import (
    OPS,
    Harness,
    _dispatch,
    _json_line,
    _patrol,
    _slot_answer,
    dispatch,  # noqa: F401  (fixture)
    h,  # noqa: F401  (fixture)
    patrol,  # noqa: F401  (fixture)
)

TAIPEI = timezone(timedelta(hours=8))
# 2026-12-22 20:00 Taipei, the evening the conflicts were written.
EVENING = int(datetime(2026, 12, 22, 20, 0, tzinfo=TAIPEI).timestamp())
REPO = "https://github.com/YiCheng0608/stock-lab"


def _url(issue: int, comment: int = 7) -> str:
    return f"{REPO}/issues/{issue}#issuecomment-{comment}"


def _run(h: Harness, *args: str, now: int = EVENING):  # noqa: F811
    return h.run("commit.sh", *args, PATROL_NOW=str(now), CLAUDE_CODE_SESSION_ID="s")


def _add(h: Harness, issue: int, due: str, text: str, *more: str, now: int = EVENING):  # noqa: F811
    args = ("--due", due, "--url", _url(issue), "--text", text, *more)
    return _run(h, "add", *args, now=now)


def _added(h: Harness, *args, **kwargs) -> str:  # noqa: F811
    result = _add(h, *args, **kwargs)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.strip()


def _file(h: Harness):  # noqa: F811
    return h.data / "logs" / "commitments.jsonl"


def _lines(h: Harness) -> list[dict]:  # noqa: F811
    if not _file(h).exists():
        return []
    return [json.loads(line) for line in _file(h).read_text("utf-8").splitlines()]


def _open(h: Harness, now: int = EVENING) -> list[str]:  # noqa: F811
    """The ids `commit.sh list` prints, all that is not kept yet."""
    out = _run(h, "list", now=now).stdout.splitlines()[1:]
    return [line.split("]")[0].strip(" [") for line in out]


def _refused(h: Harness, result) -> str:  # noqa: F811
    """RESULT was refused, nothing written; the message."""
    assert result.returncode == 64, result.stdout + result.stderr
    assert result.stdout == ""
    assert result.stderr.startswith("未寫入："), result.stderr
    return result.stderr


def _suggested(message: str) -> list[list[str]]:
    """The commands the refusal prints, as commit.sh's arguments."""
    lines = [ln.strip() for ln in message.splitlines()]
    found = [shlex.split(ln) for ln in lines if ln.startswith("bash tools/ops/commit")]
    assert found, message
    return [words[2:] for words in found]


def _take_suggestion(h: Harness, message: str, **left: str) -> list[dict]:  # noqa: F811
    """Every printed command passes, once what is left of each replaced one is filled in
    (LEFT: c1="…"); the lines they wrote."""
    before = len(_lines(h))
    for args in _suggested(message):
        for cid, text in left.items():
            blank = f"<{cid} 還沒做的事>"
            assert any(blank in a for a in args), args
            args = [a.replace(blank, text) for a in args]
        result = _run(h, *args)
        assert result.returncode == 0, (args, result.stderr)
    return _lines(h)[before:]


# --- AC-1: one open commitment per Issue, --replaces ------------------------------------


def test_a_second_commitment_of_one_issue_is_refused(patrol: Harness) -> None:  # noqa: F811
    first = _added(patrol, 1736, "2026-12-23T08:50+08:00", "放行備份與轉換")
    before = _file(patrol).read_bytes()
    message = _refused(
        patrol, _add(patrol, 1736, "2026-12-23T09:30+08:00", "轉換後結案")
    )
    assert "#1736 已有未兌現的承諾" in message
    assert "[c1] 2026-12-23 08:50（台北） #1736 放行備份與轉換" in message
    assert "--replaces c1" in message
    assert _file(patrol).read_bytes() == before
    # Another Issue's is taken.
    assert _added(patrol, 1747, "2026-12-23T09:30+08:00", "看摘要") == "c2"
    # Taken as it is printed, it would drop what c1 was for: refused, nothing written.
    [command] = _suggested(message)
    assert "<c1 還沒做的事>；轉換後結案" in command
    before = _file(patrol).read_bytes()
    blank = _run(patrol, *command)
    assert blank.returncode == 64 and "沒填的空格：<c1 還沒做的事>" in blank.stderr
    assert _file(patrol).read_bytes() == before
    [line] = _take_suggestion(patrol, message, c1="放行備份")
    assert line["text"] == "放行備份；轉換後結案"
    assert line["id"] == "c3" and line["replaces"] == [first]
    assert _open(patrol) == ["c2", "c3"]
    # The replaced one is not kept a second time.
    again = _run(patrol, "done", "c1")
    assert again.returncode == 0 and "c1 已被 c3 取代" in again.stdout
    assert len(_lines(patrol)) == 3


def test_an_add_says_what_it_replaced(patrol: Harness) -> None:  # noqa: F811
    """A mistyped id takes out another Issue's commitment; only this shows it."""
    due = "2026-12-23T09:00+08:00"
    _added(patrol, 1736, due, "放行備份")
    _added(patrol, 1747, due, "看摘要")
    result = _add(patrol, 1736, due, "結案", "--replaces", "c1,c2")
    assert result.returncode == 0 and result.stdout.strip() == "c3"
    mine, other = result.stderr.splitlines()
    assert mine == "已取代：[c1] 2026-12-23 09:00（台北） #1736 放行備份"
    assert other.startswith("已取代（別張單的，確認號碼沒打錯）：[c2]")
    assert other.endswith("#1747 看摘要")


def test_replaces_merges_the_old_ones_of_an_issue(patrol: Harness) -> None:  # noqa: F811
    """#1759 範圍 8: lines written before, two open ones of #1736, become one."""
    old = [
        {
            "type": "add",
            "id": f"c{n}",
            "issue": 1736,
            "due": None,
            "text": f"舊的 {n}",
            "url": _url(1736, n),
            "at": "2026-12-22T12:15:43Z",
            "session_id": "s",
        }
        for n in (712, 713)
    ]
    text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in old)
    _file(patrol).write_text(text, encoding="utf-8")
    due = "2026-12-23T09:00+08:00"
    message = _refused(patrol, _add(patrol, 1736, due, "合併", "--replaces", "c712"))
    assert "舊的 713" in message and "舊的 712" not in message
    assert _added(patrol, 1736, due, "合併", "--replaces", "c712,c713") == "c714"
    assert _open(patrol) == ["c714"]
    # The old lines are as they were.
    assert _file(patrol).read_text("utf-8").startswith(text)
    for gone, why in (("c712", "已經不是未兌現的"), ("c900", "沒有這則承諾")):
        message = _refused(patrol, _add(patrol, 1, due, "x", "--replaces", gone))
        assert f"--replaces {gone}：{why}" in message


@pytest.mark.parametrize("how", ["half", "error"])
def test_a_write_that_fails_half_way_changes_nothing(
    patrol: Harness,  # noqa: F811
    monkeypatch,
    capsys,
    how: str,
) -> None:
    """The old one stays open and the new one is not there, with no partial line left
    (one would stop close_task.sh and sweep.sh)."""
    _added(patrol, 1736, "2026-12-23T08:50+08:00", "放行備份與轉換")
    before = _file(patrol).read_bytes()
    monkeypatch.syspath_prepend(str(OPS))
    import commitments

    write = os.write

    def broken(fd: int, data: bytes) -> int:
        done = write(fd, data[: len(data) // 2])
        if how == "error":
            raise OSError(28, "No space left on device")
        return done

    monkeypatch.setattr(commitments.os, "write", broken)
    args = ["--due", "2026-12-23T09:30+08:00", "--url", _url(1736), "--text", "x"]
    logs = str(patrol.data / "logs")
    argv = ["add", logs, str(EVENING), "s", *args, "--replaces", "c1"]
    monkeypatch.setattr(sys.stdout, "reconfigure", lambda **_: None, raising=False)
    assert commitments.main(argv) == 2
    with pytest.raises(OSError):
        commitments.append(
            logs, {"type": "result"}, commitments.FILE, {"type": "taken"}
        )
    monkeypatch.undo()
    assert "承諾檔寫不進去，內容不變" in capsys.readouterr().err
    assert _file(patrol).read_bytes() == before
    assert _open(patrol) == ["c1"]


# --- AC-2: the conflicts of 12-22 ---------------------------------------------------------


def test_quiet_docker_on_a_morning_of_research_db_writes(patrol: Harness) -> None:  # noqa: F811
    """12-22, first: #1440 wanted no other container at 10:00; #1736's conversion and
    #1747's write were due at 08:50."""
    due = "2026-12-23T08:50+08:00"
    _added(patrol, 1736, due, "備份與轉換", "--needs", "research-db,disk:8")
    _added(
        patrol, 1747, due, "apply", "--needs", "research-db", "--after", "1736"
    )  # In order, so the same slot is no conflict.
    message = _refused(
        patrol,
        _add(
            patrol,
            1440,
            "2026-12-23T10:00+08:00",
            "手動跑 sweep.sh",
            "--needs",
            "quiet-docker",
        ),
    )
    assert "同一時段" in message
    assert "[c1]" in message and "[c2]" in message
    assert "安靜的 Docker" in message and "研究 DB 寫入" in message
    [line] = _take_suggestion(patrol, message)
    assert line["after"] == ["c1", "c2"] and line["needs"] == ["quiet-docker"]


@pytest.mark.parametrize(
    "mine, other, due, clash",
    [
        ("research-db", "research-db", "2026-12-23T11:00+08:00", True),
        ("prod-copy", "quiet-docker", "2026-12-23T11:00+08:00", True),
        ("research-db", "prod-copy", "2026-12-23T11:00+08:00", False),
        # Four hours later is another slot.
        ("research-db", "research-db", "2026-12-23T12:50+08:00", False),
    ],
)
def test_the_same_slot_and_the_same_thing(
    patrol: Harness,  # noqa: F811
    mine: str,
    other: str,
    due: str,
    clash: bool,
) -> None:
    _added(patrol, 1736, "2026-12-23T08:50+08:00", "一", "--needs", other)
    result = _add(patrol, 1747, due, "二", "--needs", mine)
    if clash:
        [line] = _take_suggestion(patrol, _refused(patrol, result))
        assert line["after"] == ["c1"]
    else:
        assert result.returncode == 0, result.stderr


def test_disk_in_the_same_slot_is_a_notice(patrol: Harness) -> None:  # noqa: F811
    day = "2026-12-23T"
    _added(patrol, 1, f"{day}09:00+08:00", "一", "--needs", "disk:20")
    result = _add(patrol, 2, f"{day}11:00+08:00", "二", "--needs", "disk:9")
    assert result.returncode == 0 and result.stdout.strip() == "c2"
    assert "本則 disk:9；它 disk:20" in result.stderr and "[c1]" in result.stderr
    # Another slot, or one after the other: nothing to say.
    for issue, more in ((3, ("16:00", "disk:9")), (4, ("11:30", "disk:9"))):
        after = ("--after", "c1,c2") if issue == 4 else ()
        due = f"{day}{more[0]}+08:00"
        result = _add(patrol, issue, due, "x", "--needs", more[1], *after)
        assert result.returncode == 0 and result.stderr == "", result.stderr


def test_one_past_due_still_takes_its_thing(patrol: Harness) -> None:  # noqa: F811
    _added(patrol, 1736, "2026-12-23T08:50+08:00", "一", "--needs", "research-db")
    later = EVENING + 20 * 3600  # 2026-12-23 16:00
    result = _add(
        patrol,
        1747,
        "2026-12-23T17:00+08:00",
        "二",
        "--needs",
        "research-db",
        now=later,
    )
    assert "[c1]" in _refused(patrol, result)


def test_an_order_against_the_one_there_is_refused(patrol: Harness) -> None:  # noqa: F811
    """12-22, second: one text put #1736 after #1747 and #1748, the next put it first."""
    _added(patrol, 1736, "none", "轉換排最後", "--after", "#1747,1748")
    message = _refused(patrol, _add(patrol, 1748, "none", "apply", "--after", "1736"))
    assert "先後順序相反" in message
    assert "本則 等 #1736 等 c1 等 #1748 等 本則" in message
    assert "轉換排最後" in message
    # Through a third one, and through a commitment's id.
    _added(patrol, 1747, "none", "init-db", "--after", "1752")
    for ref in ("1736", "c1", "c2"):
        result = _add(patrol, 1752, "none", "收尾", "--after", ref)
        assert "繞成一圈" in _refused(patrol, result), ref
    # An Issue closed first, its own monthly runs later (#1608 c617) is no circle.
    _added(patrol, 1608, "none", "每月累積", "--after", "1608")


def test_a_wait_follows_the_commitment_that_took_the_place(patrol: Harness) -> None:  # noqa: F811
    _added(patrol, 1736, "none", "轉換", "--after", "1741")
    _added(patrol, 1744, "none", "副本", "--after", "c1")
    message = _refused(
        patrol,
        _add(patrol, 1736, "none", "x", "--replaces", "c1", "--after", "c2,1741"),
    )
    assert "--after c2：等待關係繞成一圈" in message
    _added(patrol, 1736, "none", "轉換", "--replaces", "c1", "--after", "1741")
    listed = _run(patrol, "list").stdout
    assert "〔等 c1〕副本" in listed
    assert _run(patrol, "done", "c3").returncode == 0
    assert "〔等 c1（已成立）〕副本" in _run(patrol, "list").stdout


def test_a_wait_for_a_replaced_id_is_a_circle_too(patrol: Harness) -> None:  # noqa: F811
    """PR #1766 review: c2 took c1's place and waits for #1747; --after c1 is c2."""
    _added(patrol, 1736, "none", "轉換", "--after", "1741")
    _added(patrol, 1736, "none", "轉換", "--replaces", "c1", "--after", "1747")
    for ref in ("c1", "c2"):
        message = _refused(patrol, _add(patrol, 1747, "none", "x", "--after", ref))
        assert f"--after {ref}：等待關係繞成一圈" in message
        assert "本則 等 c2 等 #1747 等 本則" in message


def test_due_before_what_it_waits_for(patrol: Harness) -> None:  # noqa: F811
    _added(patrol, 1736, "2026-12-23T14:00+08:00", "轉換")
    message = _refused(
        patrol,
        _add(patrol, 1747, "2026-12-23T09:00+08:00", "apply", "--after", "1736"),
    )
    assert "比它要等的還早" in message
    [line] = _take_suggestion(patrol, message)
    assert line["due"] == "2026-12-23T06:00:00Z"
    # The other way: #1736 put off past what waits for it.
    message = _refused(
        patrol,
        _add(patrol, 1736, "2026-12-23T16:00+08:00", "轉換", "--replaces", "c1"),
    )
    assert "比等它的承諾還晚" in message
    assert len(_suggested(message)) == 2
    first, second = _take_suggestion(patrol, message)
    assert first["issue"] == 1747 and first["replaces"] == ["c2"]
    assert second["issue"] == 1736 and second["due"] == "2026-12-23T08:00:00Z"


@pytest.mark.parametrize(
    "due, moved",
    [
        ("08:15", "08:50"),
        ("08:49", "08:50"),
        ("21:15", "23:30"),
        ("23:29", "23:30"),
        ("08:14", None),
        ("08:50", None),
        ("21:14", None),
        ("23:30", None),
    ],
)
def test_due_in_a_window_to_avoid(patrol: Harness, due: str, moved) -> None:  # noqa: F811
    day = "2026-12-22" if due > "20" else "2026-12-23"
    result = _add(patrol, 1754, f"{day}T{due}+08:00", "讀回報")
    if moved is None:
        assert result.returncode == 0, result.stderr
        return
    message = _refused(patrol, result)
    assert "要避開的時段" in message
    [line] = _take_suggestion(patrol, message)
    want = datetime.fromisoformat(f"{day}T{moved}:00+08:00").astimezone(timezone.utc)
    assert line["due"] == f"{want:%Y-%m-%dT%H:%M:%SZ}"


def test_every_fault_is_said_at_once_and_the_command_passes(patrol: Harness) -> None:  # noqa: F811
    _added(patrol, 1736, "2026-12-23T08:50+08:00", "it's $HOME", "--needs", "prod-copy")
    _added(patrol, 1754, "2026-12-23T09:00+08:00", "舊的")
    result = _add(
        patrol,
        1754,
        "2026-12-23T08:20+08:00",
        "引號 ' \" 和 $HOME、`id`",
        "--needs",
        "quiet-docker",
        "--after",
        "c9",
    )
    message = _refused(patrol, result)
    for part in ("最多一則", "--after c9：沒有這則承諾", "要避開的時段", "同一時段"):
        assert part in message, message
    [line] = _take_suggestion(patrol, message, c2="c2 已做完")
    assert line["text"] == "c2 已做完；引號 ' \" 和 $HOME、`id`"
    assert line["replaces"] == ["c2"] and line["after"] == ["c1"]


# --- AC-3: why not now --------------------------------------------------------------------


@pytest.mark.parametrize(
    "due", ["none", "2026-12-23T20:01+08:00", "2026-12-30T10:00+08:00"]
)
def test_a_long_wait_needs_one_of_the_three_reasons(patrol: Harness, due: str) -> None:  # noqa: F811
    message = _refused(patrol, _add(patrol, 1668, due, "讀一週的流量"))
    assert "為什麼不能現在做" in message
    for reason in ("hardware", "source", "forward"):
        assert reason in message
    [command] = _suggested(message)
    blank = command.index("<hardware|source|forward>")
    # The blank left as it is, or any other reason, is refused.
    for reason in ("<hardware|source|forward>", "busy", ""):
        command[blank] = reason
        bad = _run(patrol, *command)
        assert bad.returncode == 64 and "--wait-reason 只收" in bad.stderr
    assert _lines(patrol) == []
    command[blank] = "source"
    assert _run(patrol, *command).returncode == 0
    assert _lines(patrol)[0]["wait_reason"] == "source"


def test_within_a_day_or_waiting_for_something_needs_no_reason(patrol: Harness) -> None:  # noqa: F811
    _added(patrol, 1668, "2026-12-23T20:00+08:00", "讀回")
    _added(patrol, 1664, "none", "收尾", "--after", "1668")
    assert all("wait_reason" not in line for line in _lines(patrol))


@pytest.mark.parametrize(
    "flag, value",
    [("--after", "PR1736"), ("--after", ""), ("--needs", "gpu"), ("--needs", "disk:0")],
)
def test_a_field_not_understood_is_refused(patrol: Harness, flag: str, value) -> None:  # noqa: F811
    result = _add(patrol, 1, "2026-12-23T09:00+08:00", "x", flag, value)
    assert result.returncode == 64 and result.stderr.startswith(flag), result.stderr
    assert _lines(patrol) == []


@pytest.mark.parametrize(
    "ac, words",
    [
        # #1668, #1677, #1695, #1664 as they were written.
        (
            "AC-4：PR CI 綠；部署後一週的自然流量趨勢貼本單（由統籌讀回）。",
            "部署後一週",
        ),
        (
            "AC-4：部署後第一個交易日 09:30 之後，正式站讀回 precomputed。",
            "部署後第一個交易日",
        ),
        ("AC-4：期 4 向前紀錄滿 60 個交易日後，照決策條件提案。", "滿 60 個交易日"),
        ("AC-4：部署後自然流量的目錄請求彙總貼本單。", "自然流量"),
    ],
)
def test_dispatch_stops_at_an_ac_that_waits_for_days(
    dispatch: Harness,  # noqa: F811
    ac: str,
    words: str,
) -> None:
    dispatch.answer("gh_issue_body", {"body": f"- [ ] AC-1：測試\r\n- [ ] {ac}\r\n"})
    result = _dispatch(dispatch)
    assert result.returncode == 1, result.stdout + result.stderr
    error = _json_line(result)["error"]
    assert f"AC-4（「{words}」）" in error and "AC-1" not in error
    assert "等待理由：" in error and "未建 worktree" in error
    assert not [c for c in dispatch.calls("orca") if c.startswith("worktree create")]


@pytest.mark.parametrize(
    "body",
    [
        "- [ ] AC-4：部署後一週的自然流量。等待理由：來源，要量的就是自然流量",
        "- [ ] AC-4：部署後第一個交易日讀回\n  等待理由：前瞻紀錄\n- [ ] AC-5：測試",
        "- [x] AC-4：部署後一週的自然流量",
        "- [ ] ~~AC-4：部署後一週的自然流量~~",
        "範圍：部署後一週看自然流量\n\n- [ ] AC-1：未滿 60 個交易日標「樣本不足」",
        "- [ ] AC-1：不滿 20 日的不算；部署後手動跑一次",
        # Calendar rules of research Issues, #1134 and #1538.
        "- [ ] AC-3：每年 7 月第一個交易日的名單；正式 DB 副本讀回列數",
        "- [ ] AC-2：手算 fixture（非交易日取之後第一個交易日、下一個交易日開盤進場）",
        "- [ ] AC-4：部署後一週的自然流量。**等待理由**：來源還沒公布",
        "- [ ] AC-4：部署後一週的自然流量\n- **等待理由：** 前瞻紀錄\n- [ ] AC-5：測試",
        "- [ ] AC-4：部署後一週的自然流量\n  - 等待理由：前瞻紀錄",
    ],
    ids=[
        "same-line",
        "next-line",
        "ticked",
        "struck",
        "not-a-wait",
        "under-n-days",
        "calendar-rule",
        "calendar-rule-fixture",
        "bold",
        "own-item-bold",
        "own-item-indented",
    ],
)
def test_dispatch_goes_on(dispatch: Harness, body: str) -> None:  # noqa: F811
    dispatch.answer("gh_issue_body", {"body": body})
    result = _dispatch(dispatch)
    assert result.returncode == 0, result.stdout + result.stderr


def test_a_reason_covers_its_own_ac_only(dispatch: Harness) -> None:  # noqa: F811
    body = "- [ ] AC-1：自然流量\n- [ ] AC-2：自然流量\n  等待理由：來源\n- [ ] AC-3：滿 5 個交易日，等待理由："
    dispatch.answer("gh_issue_body", {"body": body})
    error = _json_line(_dispatch(dispatch))["error"]
    assert "AC-1（「自然流量」）、AC-3（「滿 5 個交易日」）" in error


def test_the_templates_reason_left_as_it_is_is_none(dispatch: Harness) -> None:  # noqa: F811
    body = (
        "- [ ] AC-1：自然流量。等待理由：<哪一種與說明>\n"
        "- [ ] AC-2：自然流量\n- **等待理由：** <哪一種與說明>\n"
        "- [ ] AC-3：自然流量\n- **等待理由：**\n"
        "- [ ] AC-4：合併後，下一個交易日看一次\n- 等別的：來源"
    )
    dispatch.answer("gh_issue_body", {"body": body})
    error = _json_line(_dispatch(dispatch))["error"]
    for number in (1, 2, 3, 4):
        assert f"AC-{number}（" in error, error


def test_dispatch_stops_when_the_body_cannot_be_read(dispatch: Harness) -> None:  # noqa: F811
    dispatch.write("gh_issue_body_fails", "")
    result = _dispatch(dispatch)
    assert result.returncode == 1
    assert "讀不到 #282 的本文" in _json_line(result)["error"]
    assert not [c for c in dispatch.calls("orca") if c.startswith("worktree create")]


# --- 範圍 5: patrol.sh lists what is to be handled ------------------------------------------


def _patrol_at(h: Harness, open_issues=(), now: int = EVENING, **answer) -> list[str]:  # noqa: F811
    """The commitments part of patrol.sh's output, the open Issues being OPEN_ISSUES."""
    doc = _slot_answer()
    nodes = [
        {"number": n, "title": "t", "url": _url(n), "comments": {"nodes": []}}
        for n in open_issues
    ]
    doc["data"]["repository"]["issues"] = {
        "totalCount": answer.get("total", len(nodes)),
        "nodes": nodes,
    }
    h.answer("gh_questions", doc)
    result = h.run(
        "patrol.sh",
        "--session-id",
        "sess-1",
        "--terminal",
        "term_coord",
        PATROL_NOW=str(now),
    )
    lines = result.stdout.splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("未兌現的承諾："))
    end = next(i for i, ln in enumerate(lines) if ln.startswith("其餘依手冊："))
    return lines[start:end]


def test_patrol_lists_the_copy_once_what_held_it_is_closed(patrol: Harness) -> None:  # noqa: F811
    """12-22, third: #1744's copy waited for #1741, done at 23:46, and nothing said so."""
    _added(patrol, 1744, "none", "放行副本", "--after", "1741", "--needs", "prod-copy")
    waiting = _patrol_at(patrol, open_issues=(1741, 1744))
    assert waiting[0] == "未兌現的承諾：1 則（已到期 0 則）"
    assert len(waiting) == 2 and waiting[1].startswith("  其餘 1 則")
    ready = _patrol_at(patrol, open_issues=(1744,))
    assert ready == [
        "未兌現的承諾：1 則（已到期 0 則）",
        "  [c1] [條件成立] 無到期時間 #1744 〔等 #1741（已成立）；要 prod-copy〕放行副本 "
        + _url(1744),
    ]


def test_patrol_lists_due_and_soon_and_counts_the_rest(patrol: Harness) -> None:  # noqa: F811
    _added(patrol, 1, "2026-12-22T20:30+08:00", "已到期的")
    _added(patrol, 2, "2026-12-23T20:00+08:00", "明天的")
    reason = ("--wait-reason", "source")
    _added(patrol, 3, "2026-12-30T10:00+08:00", "下週的", *reason)
    _added(patrol, 4, "none", "等兩件", "--after", "c1,c2")
    old = {**_lines(patrol)[0], "id": "c5", "issue": 5, "due": None, "text": "舊格式"}
    with _file(patrol).open("a", encoding="utf-8") as out:
        out.write(json.dumps(old, ensure_ascii=False) + "\n")
    later = EVENING + 3600
    lines = _patrol_at(patrol, now=later)
    assert lines[0] == "未兌現的承諾：5 則（已到期 1 則）"
    assert [ln.split("]")[0] for ln in lines[1:3]] == ["  [c1", "  [c2"]
    assert "[已到期]" in lines[1]
    assert lines[3].startswith("  其餘 3 則") and "commit.sh list" in lines[3]
    assert "其中 1 則沒寫到期也沒有 --after" in lines[3]
    assert len(lines) == 4
    # Everything is in the full list, which take_over.sh prints.
    assert _open(patrol, later) == ["c1", "c2", "c3", "c4", "c5"]
    # One of the two kept is not enough; both are.
    _run(patrol, "done", "c1")
    assert "等兩件" not in "\n".join(_patrol_at(patrol, now=later))
    _run(patrol, "done", "c2")
    assert "[c4] [條件成立]" in "\n".join(_patrol_at(patrol, now=later))


def test_what_is_left_after_a_dispatch_waits_for_its_own_issue(patrol: Harness) -> None:  # noqa: F811
    """PR #1766 review: 77 of 346 commitments in 14 days are "answer, review, merge, close
    task" with no due. They wait for their own Issue to close, which is no circle."""
    text = "提問以決定回覆、review、合併、close_task"
    message = _refused(patrol, _add(patrol, 1759, "none", text))
    assert "--after 1759" in message
    _added(patrol, 1759, "none", text, "--after", "1759")
    # Nor with another Issue's commitment that waits for this Issue.
    _added(patrol, 1766, "none", "接著做", "--after", "1759")
    assert text not in "\n".join(_patrol_at(patrol, open_issues=(1759, 1766)))
    closed = "\n".join(_patrol_at(patrol, open_issues=(1766,)))
    assert f"〔等 #1759（已成立）〕{text}" in closed


def test_a_reason_alone_is_never_listed_and_counted_so(patrol: Harness) -> None:  # noqa: F811
    _added(patrol, 1, "none", "x", "--wait-reason", "source")
    assert "其中 1 則沒寫到期也沒有 --after" in _patrol_at(patrol)[1]


@pytest.mark.parametrize("how", ["no-gh", "more-than-read"])
def test_a_wait_github_did_not_answer_is_not_taken_as_over(
    patrol: Harness,  # noqa: F811
    how: str,
) -> None:
    _added(patrol, 1744, "none", "放行副本", "--after", "1741")
    if how == "no-gh":
        out = _patrol(patrol, "--max-gh", "0").stdout
    else:
        out = "\n".join(_patrol_at(patrol, open_issues=(1744,), total=2))
    assert "放行副本" not in out
    assert "其中 1 則的 --after 沒查到" in out
