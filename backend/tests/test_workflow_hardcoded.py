"""No workflow value written into the workflow tools themselves (Issue #1433 AC-4).

The GitHub repo, the coordinator's comment mark, the data and release directory names,
the wake listener's port and service name and the #1 body limit live in
tools/ops/workflow.json (docs/ops/WORKFLOW_CONFIG.md); the tools read them through
workflow_config.{py,sh,cjs}. Since #1460 the scheduler's job logs and the watchdog's log
(their file names, end line, news_llm_exit, gh_auth_failed and patrol's labels) are read
by stock-lab's event source, tools/ops/stock_lab_events.py, which workflow.json
event_sources names. Since #1465 the Fugle quote guard (its module names, quote_guard and
quote_patterns, and 富果 or Fugle) is stock-lab's outbound check, quote_guard.py and
quote_guard.cjs, which workflow.json outbound_checks names; the core (outbound.py,
comment.sh, checks.py rule g, agent_guard.cjs's outbound section) writes none of it. Since
#1499 the hook agent_guard.cjs is a core too: the data directory's name comes from
workflow.json data_dir_name, and stock-lab's compose rules (the production project name,
the stock-data volume, the test project rule of test_project.sh and the messages naming
them) from stock_lab_guard.cjs, which workflow.json guard_rules names. This test fails
when one is written back into a file of SCANNED. Not scanned: workflow.json itself, tests
and their fixtures, docs/, and the project's own files (stock_lab_events.py, watchdog,
deploy, quote_guard.py and .cjs, stock_lab_guard.cjs, screenshot, copy_db, data_check,
db_revision, research and verify tools). Since #1503 (#1432's fifth) the Docker cleanup is a
core: coordinator_lib.sh and sweep.sh read the production compose project
(compose_project), the task resources' prefixes (task_prefixes) and the release checkout
(release_dir_name) from workflow.json, and the task name rule is written once, as
task_name_re in coordinator_lib.sh; sweep.sh is scanned. Since #1509 (#1432's sixth) the
monitor runs on the host too: monitor_runner.sh (scanned) names its launchd agent after
github_repo, and neither it nor monitor.sh writes where stock-lab's scheduler container
keeps the queue (/coordination), its tools (/app/tools/ops) or serve's monitor settings;
stock_lab_events.py reads the job logs in that container. wake_replay.py asks the event
sources for the tiers of their events, so ALLOWED is empty. checks.py's project rules join
with #1432's seventh.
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
            "outbound.py",
            "agent_guard.cjs",
            "sweep.sh",
            "monitor_runner.sh",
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
    # stock-lab's job logs and watchdog log (#1460): stock_lab_events.py reads them.
    ("排程日誌檔名", re.compile(r"\b(?:daily|news)-(?:\d|\*|\{|\$|YYYY)|-\*\.log\b")),
    ("看門狗日誌檔名", re.compile(r"watchdog\.log")),
    ("排程結束列", re.compile(r"={5}")),
    ("news-llm 結束碼", re.compile(r"news_llm_exit")),
    ("看門狗的 gh 被拒列", re.compile(r"gh_auth_failed")),
    ("排程與看門狗的標籤", re.compile(r"排程 (?:daily|news)|看門狗")),
)
# stock-lab's outbound check (#1465): quote_guard.py and .cjs, named in outbound_checks.
OUTBOUND = (
    ("富果守門模組", re.compile(r"quote_guard")),
    ("富果樣式檔", re.compile(r"quote_patterns")),
    ("富果", re.compile(r"富果|fugle", re.IGNORECASE)),
)
# stock-lab's compose rules for the hook (#1499): stock_lab_guard.cjs, named in guard_rules.
# The production project as a value ('stock-lab', -p stock-lab, a stock-lab_ volume), not
# the word in prose or a path (/Users/me/stock-lab, a stock-lab URL).
GUARD = (
    (
        "正式 compose project 名",
        re.compile(
            r"(?:['\"`]|-p[\s=]+|--project-name[\s=]+)stock-lab(?![\w.:/-])|stock-lab_"
        ),
    ),
    ("正式 DB 的 volume 名", re.compile(r"stock-data")),
    ("測試 project 的規則檔", re.compile(r"test_project\.sh")),
)
# The Docker cleanup (#1503): the production project as a default value
# (${STOCK_COMPOSE_PROJECT:-stock-lab}, which GUARD's quote or -p before it misses) and the
# task name rule written out (t|task- as a regex or pattern: (t|task-), (?:t|task-,
# t\d+|task-\d+, t[0-9]*|task-[0-9]*), not t<n>/task-<n> in prose.
DOCKER = (
    ("正式 compose project 名（預設值）", re.compile(r":-[\"']?stock-lab[\"']?\}")),
    ("任務資源的命名規則", re.compile(r"(?<![A-Za-z0-9])t[^|\s<]{0,8}\|\^?task-")),
    # The same written the other way round, (task-|t), or as (t|task)- (PR #1506 review).
    (
        "任務資源的命名規則",
        re.compile(r"(?<![A-Za-z0-9])task-[^|\s<]{0,8}\|\^?t(?![A-Za-z])"),
    ),
    ("任務資源的命名規則", re.compile(r"(?<![A-Za-z0-9])t\|task\)-")),
)
# Where stock-lab's scheduler container runs the monitor (#1509): the queue's mount point,
# the image's tools path, serve's monitor settings, and a launchd label written as
# cbm_lock_touch.sh writes its own (the host runner's comes from github_repo).
MONITOR = (
    ("容器的佇列掛載點", re.compile(r"/coordination\b")),
    ("image 裡的工具路徑", re.compile(r"/app/tools/ops\b")),
    ("launchd label", re.compile(r"com\.stock-lab\b")),
    ("serve 的 monitor 設定", re.compile(r"\bSTOCK_(?:MONITOR|COORDINATION_DIR)\b")),
)
PATTERNS = (*PATTERNS, *OUTBOUND, *GUARD, *DOCKER, *MONITOR)
# (file name, what) -> (why, the issue that clears it): a pattern one file of SCANNED may
# still write (#1460 決定 7587276959). File and pattern together: another pattern in the
# file, or the pattern in another file, is still found; an entry whose pattern is no
# longer in its file fails test_no_stale_allowance. Empty since #1509: a new entry is
# asked for on its Issue first.
ALLOWED: dict = {}


def hits(text: str, name: str = "", patterns=None, allowed=None) -> list[str]:
    """'<line>: <what>' for every line of TEXT that writes a workflow value (but the
    allowed ones of file NAME, ALLOWED when not given); PATTERNS when not given."""
    allowed = ALLOWED if allowed is None else allowed
    out = []
    for n, line in enumerate(text.splitlines(), 1):
        for what, pattern in patterns or PATTERNS:
            if (name, what) in allowed:
                continue
            if pattern.search(line):
                out.append(f"{n}: {what}")
    return out


@pytest.mark.parametrize("path", SCANNED, ids=lambda p: p.name)
def test_no_workflow_value_written_in(path: Path) -> None:
    found = hits(path.read_text(encoding="utf-8"), path.name)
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
        # #1460: what event_queue.py read before stock_lab_events.py
        'files = [*logs.glob(f"{job}-*.log"), *logs.glob(f"{job}-*.log.gz")]',
        "name = 'daily-20261025.log'",
        'text = (job_logs / "watchdog.log").read_text(encoding="utf-8")',
        'END_LINE = re.compile(r"^===== (\\S+) end (.*)$")',
        'failed = fields.get("news_llm_exit") in ("1", "wrapper_error")',
        'GH_AUTH_LINE = re.compile(r"^(\\S+) gh_auth_failed .*")',
        '("daily", "排程 daily"),',
        '("watchdog", "看門狗"),',
        # #1465: what comment.sh, agent_guard.cjs and checks.py wrote before outbound.py
        '"$python" -X utf8 "$script_dir/quote_guard.py" check "$body_file"',
        "const data = JSON.parse(fs.readFileSync(path.join(__dirname, 'quote_patterns.json')));",
        "const QUOTE_REASON = '本文有沒遮的富果報價，不得送上 GitHub';",
        'f"g: line {number} of the body has an unmasked Fugle quote ({kind}); "',
        # #1499: what agent_guard.cjs wrote before stock_lab_guard.cjs
        "const DATA_DIR = /stock-lab-data|STOCK_DATA_DIR/i;",
        "return name !== 'stock-lab' && name !== production && TEST_PROJECT.test(name);",
        "if (name.startsWith('stock-lab_') || (production && name.startsWith(`${production}_`))) return false;",
        "'正式 project 要寫明 -p stock-lab'",
        "'docker compose down -v／--volumes 會刪掉 project 的 named volume（正式 project 的 stock-data 就是正式 DB）；' +",
        "'project 要以 t<n>、task-<n> 開頭或含 smoke 一詞（tools/compose/test_project.sh），否則 close_task.sh 與 sweep.sh 清不掉、' +",
        # #1503: what coordinator_lib.sh and sweep.sh wrote before task_name_re and the settings
        'docker_prod_project="${STOCK_COMPOSE_PROJECT:-stock-lab}"',
        'if within "$script_dir" "${STOCK_RELEASE_DIR:-$HOME/stock-lab-release}"; then',
        'owned_name() { [[ "$2" =~ ^(t|task-)$1([-_.]|$) ]]; }',
        "        if (match(names[i], /^(t|task-)[0-9]+([-_.]|$)/)) {",
        'name = re.compile(r"(?<![A-Za-z0-9])(?:t|task-|evidence/)0*([0-9]+)(?![0-9])")',
        '  task_tag() { [[ "$1" =~ ^(t|task-)[0-9]+([-_.]|$) ]] || [ "$1" = \'<none>\' ]; }',
        "const TEST_PROJECT = /^(?:t\\d+|task-\\d+)(?:[-_][a-z0-9_-]*)?$/;",
        '  [[ "$name" =~ ^(t[0-9]+|task-[0-9]+)([-_][a-z0-9_-]*)?$ ]] && return',
        "    t[0-9]*|task-[0-9]*) ;;",
        # PR #1506 review: the order reversed, the dash outside, an anchor in the middle
        "x=(task-|t)",
        'owned_name() { [[ "$2" =~ ^(t|task)-?$1([-_.]|$) ]]; }',
        "re='^t[0-9]+|^task-[0-9]+'",
        # #1509: what monitor.sh, event_queue.py and a launchd agent wrote for the container
        "# the container the queue is the host directory bind mounted at /coordination, so",
        '"""Files, all in the queue directory LOGS (or in the scheduler container /coordination)',
        "**介面**：模組放在 `tools/ops`（容器裡是 `/app/tools/ops`）",
        "label=com.stock-lab.monitor",
        'if [ "${STOCK_MONITOR:-off}" != off ]; then',
        "queue=${STOCK_COORDINATION_DIR:-./.coordination}",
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
        # #1499: the word in prose or a path, and a value read from the settings
        "/Users/me/stock-lab → Users-me-stock-lab\n"
        '"""A stock-lab URL as the header writes it"""\n'
        'docker_prod_project="${STOCK_COMPOSE_PROJECT:-$wf_github_repo}"\n'
        "rules.production().includes(name)\n"
        # #1503: the rule read from the settings, and t<n>/task-<n> in prose
        'docker_prod_project="${STOCK_COMPOSE_PROJECT:-${wf_compose_project:-}}"\n'
        'task_name_re="^($task_prefix_alt)([0-9]+)([-_.]|\\$)"\n'
        "# the Docker resources named t<n>/task-<n> and t<issue>|task-<issue> notes\n"
        "the stock-lab-research volume, a ttask-1 name, at|task- and t-x | task-y\n"
    )
    assert hits(text) == []


def test_no_stale_allowance() -> None:
    """An allowance whose pattern its file no longer writes is to be removed. A loop, not
    a parametrize: with ALLOWED empty (#1509) that would be a skipped test, which CI's
    suite check refuses."""
    stale = []
    for name, what in sorted(ALLOWED):
        pattern = dict(PATTERNS)[what]
        text = (OPS / name).read_text(encoding="utf-8")
        if not any(pattern.search(line) for line in text.splitlines()):
            stale.append(f"ALLOWED 的 {name}「{what}」已不在檔裡，刪掉這條豁免")
    assert not stale, "；".join(stale)


def test_allowed_is_one_file_and_one_value() -> None:
    """The allowance mechanism, on an entry of the test's own (ALLOWED is empty)."""
    allowed = {("some_tool.py", "news-llm 結束碼"): ("why", "#0")}
    line = 'how = fields.get("news_llm_exit")\n'
    assert hits(line, "some_tool.py", allowed=allowed) == []
    assert hits(line, "event_queue.py", allowed=allowed) == ["1: news-llm 結束碼"]
    assert hits('x = "watchdog.log"\n', "some_tool.py", allowed=allowed) == [
        "1: 看門狗日誌檔名"
    ]
    assert hits(line, "some_tool.py") == ["1: news-llm 結束碼"]


def test_the_monitor_runner_is_scanned_without_allowances() -> None:
    """#1509: the host runner and the monitor are cores; wake_replay.py has no allowance
    left and writes none of stock-lab's job_end rules."""
    assert OPS / "monitor_runner.sh" in SCANNED and OPS / "monitor.sh" in SCANNED
    assert ALLOWED == {}
    text = (OPS / "wake_replay.py").read_text(encoding="utf-8")
    for word in ("news_llm_exit", "NEWS_EVERY", 'ref == "daily"'):
        assert word not in text


def test_the_project_outbound_checks_are_not_scanned() -> None:
    """#1465: the modules workflow.json outbound_checks names are the project's own
    files, where its patterns are; none of them is scanned."""
    import json

    names = json.loads((OPS / "workflow.json").read_text(encoding="utf-8"))[
        "outbound_checks"
    ]
    assert names, "workflow.json names no outbound check"
    for name in names:
        for suffix in (".py", ".cjs"):
            assert (OPS / f"{name}{suffix}").is_file()
            assert OPS / f"{name}{suffix}" not in SCANNED


def test_the_project_event_sources_are_not_scanned() -> None:
    """#1460: the modules workflow.json event_sources names are the project's own files,
    where its job logs are read; none of them is a file of SCANNED."""
    import json

    names = json.loads((OPS / "workflow.json").read_text(encoding="utf-8"))[
        "event_sources"
    ]
    assert names, "workflow.json names no event source"
    for name in names:
        assert (OPS / f"{name}.py").is_file()
        assert OPS / f"{name}.py" not in SCANNED


def test_the_docker_cleanup_is_scanned_without_allowances() -> None:
    """#1503: sweep.sh and coordinator_lib.sh are cores with no allowance; the rule lives
    in workflow.json (task_prefixes, compose_project) and task_name_re."""
    assert OPS / "sweep.sh" in SCANNED and OPS / "coordinator_lib.sh" in SCANNED
    assert not [e for e in ALLOWED if e[0] in ("sweep.sh", "coordinator_lib.sh")]
    lib = (OPS / "coordinator_lib.sh").read_text(encoding="utf-8")
    assert lib.count("task_name_re=") == 2  # empty, then built from the prefixes


def test_the_project_guard_rules_are_not_scanned() -> None:
    """#1499: the module workflow.json guard_rules names is the project's own file, where
    its compose rules are; it is not scanned, and the hook's core is."""
    import json

    name = json.loads((OPS / "workflow.json").read_text(encoding="utf-8"))[
        "guard_rules"
    ]
    assert name, "workflow.json names no guard rules"
    assert (OPS / f"{name}.cjs").is_file()
    assert OPS / f"{name}.cjs" not in SCANNED
    assert OPS / "agent_guard.cjs" in SCANNED
    assert not [entry for entry in ALLOWED if entry[0] == "agent_guard.cjs"]
