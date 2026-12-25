"""patrol.sh's exit 13 (#1582): fewer than 2 open research-loop Issues, a slot free and
no 待辦 task to dispatch, outside the daily window. The research count comes from the
one GraphQL call (slots.QUERY's research alias); slots.py's own cases are in
test_slots.py. The harness is test_coordinator_scripts.py's."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

import pytest
from test_coordinator_scripts import (
    DECISION_1,
    Harness,
    _compacted,
    _patrol,
    _slot_answer,
    _thread,
    h,  # noqa: F401  (fixture)
    patrol,  # noqa: F401  (fixture)
)

TAIPEI = timezone(timedelta(hours=8))
LINE = "研究單 {n}／2 張，名額空 2 個，待辦沒有可派的單：照 research-loop 開研究單"


def _answer(research: int | None, board=()) -> dict:
    answer = _slot_answer(board_numbers=board)
    if research is None:
        del answer["data"]["repository"]["research"]
    else:
        answer["data"]["repository"]["research"] = {"totalCount": research}
    return answer


@pytest.fixture
def vacant(patrol: Harness) -> Harness:  # noqa: F811
    patrol.write(
        "git_worktrees.txt",
        f"worktree {patrol.root.as_posix()}/repo\nHEAD {'0' * 40}\nbranch refs/heads/master\n\n"
        f"worktree {patrol.root.as_posix()}/wt\nHEAD {'a' * 40}\nbranch refs/heads/task/10-x\n",
    )
    return patrol


@pytest.mark.parametrize("n", [0, 1])
def test_patrol_ends_with_the_research_line_and_exit_13(
    vacant: Harness, n: int
) -> None:
    vacant.answer("gh_questions", _answer(n))
    result = _patrol(vacant)
    assert result.returncode == 13, result.stdout + result.stderr
    lines = result.stdout.strip().splitlines()
    assert lines[-1] == LINE.format(n=n) + "（patrol exit 13）"
    assert sum(line.startswith("研究單") for line in lines) == 1
    calls = vacant.calls("gh")
    assert len(calls) == 1 and "research-loop" in calls[0]


def test_patrol_with_two_research_tickets_does_not_fail(vacant: Harness) -> None:
    vacant.answer("gh_questions", _answer(2))
    result = _patrol(vacant)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "研究單" not in result.stdout
    assert "名額空缺 2 個，待辦沒有可派的單" in result.stdout


def test_patrol_in_the_daily_window_prints_no_research_line(vacant: Harness) -> None:
    vacant.answer("gh_questions", _answer(0))
    at = int(datetime(2026, 10, 25, 22, 0, tzinfo=TAIPEI).timestamp())
    result = vacant.run(
        "patrol.sh",
        "--session-id",
        "sess-1",
        "--terminal",
        "term_coord",
        PATROL_NOW=str(at),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "研究單" not in result.stdout


def test_patrol_with_a_task_to_dispatch_keeps_exit_11(vacant: Harness) -> None:
    vacant.answer("gh_questions", _answer(0, board=(33,)))
    result = _patrol(vacant)
    assert result.returncode == 11, result.stdout + result.stderr
    assert (
        result.stdout.strip().splitlines()[-1]
        == "名額空缺 2 個，請派工：#33（patrol exit 11）"
    )


@pytest.mark.parametrize("how", ["no-count", "gh-fails", "max-gh-0"])
def test_patrol_without_the_research_count_is_not_zero(
    vacant: Harness, how: str
) -> None:
    args: tuple[str, ...] = ()
    if how == "no-count":
        vacant.answer("gh_questions", _answer(None))
    elif how == "gh-fails":
        vacant.answer("gh_questions", _answer(0))
        vacant.write("gh_questions_fails", "")
    else:
        vacant.answer("gh_questions", _answer(0))
        args = ("--max-gh", "0")
    result = _patrol(vacant, *args)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "patrol exit 13" not in result.stdout
    if how == "no-count":
        assert "研究單：未查完" in result.stdout


def test_patrol_puts_a_missing_decision_before_exit_13(vacant: Harness) -> None:
    """Exit 13 comes after 12: the research line is printed, the last line is #1's."""
    answer = _answer(0)
    answer["data"]["repository"]["issues"]["nodes"].append(_thread(1, DECISION_1))
    answer["data"]["repository"]["governance"] = {"body": "## 決策索引\n"}
    vacant.answer("gh_questions", answer)
    result = _patrol(vacant)
    assert result.returncode == 12, result.stdout + result.stderr
    lines = result.stdout.strip().splitlines()
    assert lines[-1].endswith("（patrol exit 12）")
    assert LINE.format(n=0) in lines


def test_patrol_puts_the_handoff_after_the_research_line(vacant: Harness) -> None:
    _compacted(vacant, 2)
    vacant.answer("gh_questions", _answer(0))
    result = _patrol(vacant)
    assert result.returncode == 10, result.stdout + result.stderr
    lines = result.stdout.strip().splitlines()
    assert lines[-1].startswith("已達換手條件")
    assert lines[-2] == LINE.format(n=0) + "（換手條件成立，不開單，交給新統籌）"


def test_patrol_with_a_handoff_marker_prints_the_research_line_only(
    vacant: Harness,
) -> None:
    (vacant.data / "logs" / "handoff-sess-1.json").write_text("{}", encoding="utf-8")
    vacant.answer("gh_questions", _answer(0))
    result = _patrol(vacant)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (
        result.stdout.strip().splitlines()[-1]
        == LINE.format(n=0) + "（換手中，不開單，只印出）"
    )


# --- the verdict the monitor reminds from (#1582 decision 7683476286) -----------------


def _verdict(harness: Harness) -> dict:
    return json.loads((harness.data / "logs" / "slots-verdict.json").read_text("utf-8"))


def test_patrol_writes_the_verdict_with_its_exit(vacant: Harness) -> None:
    vacant.answer("gh_questions", _answer(1))
    result = _patrol(vacant)
    assert result.returncode == 13, result.stdout + result.stderr
    doc = _verdict(vacant)
    assert doc["exit"] == doc["slots_exit"] == 13
    assert (doc["free"], doc["research_open"], doc["dispatchable"]) == (2, 1, [])
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", doc["at"])
    left = [p.name for p in (vacant.data / "logs").iterdir() if ".tmp." in p.name]
    assert left == []  # through a temporary file and rename


@pytest.mark.parametrize("args", [(), ("--done", "3"), ("--overview",)])
def test_every_kind_of_patrol_writes_the_verdict(vacant: Harness, args) -> None:
    vacant.answer("gh_questions", _answer(0, board=(33,)))
    result = _patrol(vacant, *args)
    assert result.returncode == 11, result.stdout + result.stderr
    doc = _verdict(vacant)
    assert (doc["exit"], doc["slots_exit"], doc["dispatchable"]) == (11, 11, [33])


def test_the_handoff_writes_10_not_13(vacant: Harness) -> None:
    _compacted(vacant, 2)
    vacant.answer("gh_questions", _answer(0))
    assert _patrol(vacant).returncode == 10
    doc = _verdict(vacant)
    assert (doc["exit"], doc["slots_exit"]) == (10, 13)


def test_github_not_read_keeps_the_last_verdict(vacant: Harness) -> None:
    """PR #1590 review 7685559250 must-fix 2: not read is never a verdict of 0."""
    vacant.answer("gh_questions", _answer(0))
    assert _patrol(vacant).returncode == 13
    judged = _verdict(vacant)
    assert _patrol(vacant, "--max-gh", "0").returncode == 0
    doc = _verdict(vacant)
    assert {k: doc[k] for k in judged} == judged
    assert doc["unread_exit"] == 0 and doc["unread_at"]


def test_the_research_count_not_read_keeps_the_last_verdict(vacant: Harness) -> None:
    vacant.answer("gh_questions", _answer(0))
    assert _patrol(vacant).returncode == 13
    vacant.answer("gh_questions", _answer(None))
    assert _patrol(vacant).returncode == 0
    doc = _verdict(vacant)
    assert (doc["slots_exit"], doc["research_open"], doc["unread_exit"]) == (13, 0, 0)


def test_patrol_in_the_daily_window_holds_13_in_the_verdict(vacant: Harness) -> None:
    vacant.answer("gh_questions", _answer(0))
    at = int(datetime(2026, 10, 25, 22, 0, tzinfo=TAIPEI).timestamp())
    result = vacant.run(
        "patrol.sh",
        "--session-id",
        "sess-1",
        "--terminal",
        "term_coord",
        PATROL_NOW=str(at),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    doc = _verdict(vacant)
    assert (doc["exit"], doc["slots_exit"], doc["held"], doc["marker"]) == (
        0,
        13,
        "daily",
        False,
    )


def test_patrol_with_a_handoff_marker_says_so_in_the_verdict(vacant: Harness) -> None:
    (vacant.data / "logs" / "handoff-sess-1.json").write_text("{}", encoding="utf-8")
    vacant.answer("gh_questions", _answer(0))
    assert _patrol(vacant).returncode == 0
    doc = _verdict(vacant)
    assert (doc["exit"], doc["slots_exit"], doc["marker"]) == (0, 13, True)


# --- patrol.sh --no-topic (#1892) -----------------------------------------------------

MARK = "<!-- stock-lab:coordinator -->"
TOPICS_URL = "https://github.com/YiCheng0608/stock-lab/issues/1314#issuecomment-900"
FOUND_NOTHING = "回報：沒有可開的項目：五處都找過"


def _topic_comment(first: str = FOUND_NOTHING, mark: str = MARK, **fields) -> dict:
    return {
        "html_url": TOPICS_URL,
        "issue_url": "https://api.github.com/repos/YiCheng0608/stock-lab/issues/1314",
        "created_at": "2026-10-25T11:50:00Z",
        "body": f"{first}\n\n說明\n\n{mark}",
        **fields,
    }


def _record(harness: Harness):
    return harness.data / "logs" / "no-topic.json"


def test_no_topic_records_the_comment_with_one_gh_call(vacant: Harness) -> None:
    vacant.answer("gh_comments", _topic_comment())
    result = _patrol(vacant, "--no-topic", TOPICS_URL)
    assert result.returncode == 0, result.stdout + result.stderr
    doc = json.loads(_record(vacant).read_text("utf-8"))
    assert (doc["url"], doc["comment_at"]) == (TOPICS_URL, "2026-10-25T11:50:00Z")
    assert doc["at"] == "2026-10-25T12:00:00Z" and len(doc["inputs"]) == 5
    assert vacant.calls("gh") == ["api repos/YiCheng0608/stock-lab/issues/comments/900"]
    assert not (vacant.data / "logs" / "coordinator-heartbeat.json").exists()


@pytest.mark.parametrize("before", [None, "kept as it was"])
@pytest.mark.parametrize(
    ("comment", "code"),
    [
        (
            _topic_comment(
                issue_url="https://api.github.com/repos/YiCheng0608/stock-lab/issues/1"
            ),
            65,
        ),
        (_topic_comment(html_url=TOPICS_URL.replace("1314", "1")), 65),
        (_topic_comment(mark=""), 65),
        (_topic_comment(first="回報：開了 #1900"), 65),
        (_topic_comment(first=f"回報：開了 #1900\n{FOUND_NOTHING}"), 65),
        (_topic_comment(created_at="2026-10-18T12:00:00Z"), 65),
        ([], 65),
        (None, 1),  # GitHub not read
    ],
)
def test_no_topic_refused_writes_nothing(
    vacant: Harness, comment, code: int, before
) -> None:
    if comment is None:
        vacant.write("gh_comments.fail", "HTTP 502")
    else:
        vacant.answer("gh_comments", comment)
    if before:
        _record(vacant).write_text(before, "utf-8")
    result = _patrol(vacant, "--no-topic", TOPICS_URL)
    assert result.returncode == code, result.stdout + result.stderr
    assert "沒有記下" in result.stderr
    left = _record(vacant).read_text("utf-8") if _record(vacant).exists() else None
    assert left == before


@pytest.mark.parametrize("url", ["900", TOPICS_URL.split("#")[0], TOPICS_URL + "x"])
def test_no_topic_wants_a_comment_link(vacant: Harness, url: str) -> None:
    result = _patrol(vacant, "--no-topic", url)
    assert result.returncode == 64 and vacant.calls("gh") == []


def _listed(edited: str | None) -> dict:
    """_answer(0) with the research list's body last edited at EDITED."""
    answer = _answer(0)
    answer["data"]["repository"]["researchList"] = {"lastEditedAt": edited}
    return answer


def test_no_topic_without_the_git_inputs_writes_nothing(vacant: Harness) -> None:
    vacant.answer("gh_comments", _topic_comment())
    vacant.write("refs.txt", "origin/master:docs/DATA_SOURCES.md not-a-blob\n")
    result = _patrol(vacant, "--no-topic", TOPICS_URL)
    assert result.returncode == 2, result.stdout + result.stderr
    assert "沒有記下" in result.stderr and not _record(vacant).exists()


def test_the_list_edited_after_the_comment_ends_the_search(vacant: Harness) -> None:
    """The comment is of 11:50 (#1892 decision 8057583976); GitHub not read keeps it."""
    vacant.answer("gh_comments", _topic_comment())
    assert _patrol(vacant, "--no-topic", TOPICS_URL).returncode == 0
    for edited, valid in (("11:40", True), ("11:55", False)):
        vacant.answer("gh_questions", _listed(f"2026-10-25T{edited}:00Z"))
        result = _patrol(vacant)
        assert result.returncode == 13, result.stdout + result.stderr
        assert ("已查過" in result.stdout.strip().splitlines()[-1]) is valid
        assert _patrol(vacant, "--max-gh", "0").returncode == 0
        doc = _verdict(vacant)
        assert (doc["slots_exit"], doc["no_topic"]["valid"]) == (13, valid)


def test_patrol_says_the_search_holds_until_an_input_changes(vacant: Harness) -> None:
    vacant.answer("gh_comments", _topic_comment())
    assert _patrol(vacant, "--no-topic", TOPICS_URL).returncode == 0
    vacant.answer("gh_questions", _listed(None))
    result = _patrol(vacant)
    assert result.returncode == 13, result.stdout + result.stderr
    plain = LINE.format(n=0) + "（patrol exit 13）"
    assert (
        result.stdout.strip().splitlines()[-1]
        == f"{plain}；已查過，下次每日提醒：{TOPICS_URL}"
    )
    doc = _verdict(vacant)
    assert doc["exit"] == doc["slots_exit"] == 13
    assert (doc["no_topic"]["valid"], doc["no_topic"]["url"]) == (True, TOPICS_URL)
    assert len(vacant.calls("gh")) == 2  # --no-topic's and this patrol's

    vacant.write("refs.txt", f"origin/master:docs/spec/evidence.md {'e' * 40}\n")
    result = _patrol(vacant)
    assert result.returncode == 13
    assert result.stdout.strip().splitlines()[-1] == plain
    assert _verdict(vacant)["no_topic"]["valid"] is False


def test_a_task_to_dispatch_is_not_touched_by_the_search(vacant: Harness) -> None:
    vacant.answer("gh_comments", _topic_comment())
    assert _patrol(vacant, "--no-topic", TOPICS_URL).returncode == 0
    vacant.answer("gh_questions", _answer(0, board=(33,)))
    result = _patrol(vacant)
    assert result.returncode == 11
    assert result.stdout.strip().splitlines()[-1].endswith("（patrol exit 11）")
