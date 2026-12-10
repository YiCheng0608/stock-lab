"""No workflow value written into the workflow tools themselves (Issue #1433 AC-4).

The GitHub repo, the coordinator's comment mark, the data and release directory names,
the wake listener's port and service name and the #1 body limit live in
tools/ops/workflow.json (docs/ops/WORKFLOW_CONFIG.md); the tools read them through
workflow_config.{py,sh,cjs}. This test fails when one is written back into a file of
SCANNED. Not scanned: workflow.json itself, tests and their fixtures, docs/, and the
project's own files (watchdog, deploy, quote_guard, screenshot, copy_db, data_check,
db_revision, research and verify tools). agent_guard.cjs and sweep.sh join SCANNED with
their own sub-issues of #1432 (4 and 5), checks.py's project rules with 7.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
OPS = ROOT / "tools" / "ops"

SCANNED = (
    *(
        OPS / name
        for name in (
            "workflow_config.py",
            "workflow_config.sh",
            "workflow_config.cjs",
            "coordinator_lib.sh",
            "coordinator_json.py",
            "event_queue.py",
            "slots.py",
            "overview.py",
            "commitments.py",
            "session_cost.py",
            "memory_check.py",
            "take_over.sh",
            "patrol.sh",
            "dispatch.sh",
            "close_task.sh",
            "commit.sh",
            "comment.sh",
            "monitor.sh",
            "orca_wake.sh",
            "gh_auth.sh",
            "http_wake.sh",
            "http_orca.sh",
            "wake_listener.py",
            "wake_listener_start.sh",
            "compact_hook.sh",
            "turn_hook.cjs",
            "wake_replay.py",
            "push_pr_assets.sh",
        )
    ),
    ROOT / "tools" / "ci" / "checks.py",
)

# (what, pattern): the values of workflow.json as they were written before #1433.
PATTERNS = (
    ("GitHub owner", re.compile(r"YiCheng0608", re.IGNORECASE)),
    ("統籌留言標記", re.compile(r"<!--\s*stock-lab:coordinator\s*-->")),
    ("資料目錄名", re.compile(r"stock-lab-data")),
    ("發佈 checkout 目錄名", re.compile(r"stock-lab-release")),
    ("wake listener 服務名", re.compile(r"stock-lab-wake")),
    ("wake listener 埠", re.compile(r"(?<!\d)47338(?!\d)")),
    ("#1 本文上限", re.compile(r"(?<!\d)14336(?!\d)")),
    ("看板編號", re.compile(r"projectV2\(number:\s*\d")),
    ("治理單編號", re.compile(r"issue\(number:\s*\d")),
)


def hits(text: str) -> list[str]:
    """'<line>: <what>' for every line of TEXT that writes a workflow value."""
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        for what, pattern in PATTERNS:
            if pattern.search(line):
                out.append(f"{n}: {what}")
    return out


@pytest.mark.parametrize("path", SCANNED, ids=lambda p: p.name)
def test_no_workflow_value_written_in(path: Path) -> None:
    found = hits(path.read_text(encoding="utf-8"))
    assert not found, (
        f"{path.relative_to(ROOT).as_posix()} 寫死了流程設定的值，改讀 tools/ops/workflow.json"
        f"（docs/ops/WORKFLOW_CONFIG.md）：{'；'.join(found)}"
    )


@pytest.mark.parametrize(
    "line",
    [
        'GH_REPO="YiCheng0608/stock-lab"',
        'COORDINATOR_MARK = "<!-- stock-lab:coordinator -->"',
        'data_dir="${STOCK_DATA_DIR:-$HOME/stock-lab-data}"',
        "PORT = 47338",
        'gov_limit="${STOCK_GOVERNANCE_BODY_LIMIT:-14336}"',
        '"user(login:$owner){projectV2(number:1){"',
        'GOVERNANCE_FIELDS = "governance:issue(number:1){body}"',
    ],
)
def test_the_check_sees_each_value(line: str) -> None:
    assert hits(f"x = 1\n{line}\n") and hits(f"x = 1\n{line}\n")[0].startswith("2: ")


def test_the_check_passes_reads_of_the_settings() -> None:
    text = (
        'GH_REPO="$wf_gh_repo"\n'
        'COORDINATOR_MARK = WORKFLOW["coordinator_mark"]\n'
        "issue(number:$n)\n"
        "port 473380 and 1433\n"
    )
    assert hits(text) == []
