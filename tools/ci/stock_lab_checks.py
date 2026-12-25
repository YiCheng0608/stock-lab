"""stock-lab's CI rules (#1514, parent #1432; docs/ops/WORKFLOW_CONFIG.md CI 檢查的專案規則).

tools/ops/workflow.json ``ci_rules`` names this module; tools/ci/checks.py, the core, loads
it and asks it what only stock-lab has:

  change_flags(paths)        the changes job's outputs: which product jobs of ci.yml run
  lint_commands()            what the lint mode runs: LINT_COMMANDS, ruff on backend/
                             and tools/
  HIGH_RISK_PATHS            the paths that need an independent review (PR gate rule d,
                             and rule a); the one list, the handbook links here
  product_paths(paths)       the product sources that need an Issue (rules a, b, f)
  screenshot_paths(paths)    the paths that need a screenshot (rule c), and
  SCREENSHOT_SCOPE           what the rule c message calls them
  repository_errors()        the repository mode's own checks: no Windows execution layer;
                             the research DB on a :ro mount is read with read_db.py (#1865),
                             and so by every tool of tools/research (#1881);
                             the index of research topics is what its sources give (#1876)

Moved out of checks.py unchanged (#1514): what each rule passes and refuses is what it was.
Only the standard library: the changes and pr jobs have no setup-python.
"""

from __future__ import annotations

import ast
import importlib.util
import io
import re
import tokenize
from pathlib import Path

from checks import ROOT, git, path_matches

# --- the changes job: which product jobs of .github/workflows/ci.yml run ----------------

# Working-tree paths outside backend/ and tools/ that the backend job reads; a change must run it.
# Keep in step with backend/tests. test_database_readiness reads the Alembic head stated in
# docs/ops/SETUP.md; test_condition_copy_source reads the frontend condition table (#279);
# test_event_monitor reads 統籌 session and 無人值守運作 of docs/COORDINATOR.md (#316);
# test_coordinator_scripts reads the resume command in 本機檢查 of docs/WORKFLOW.md (#315);
# test_turn_hook reads the hooks of .claude/settings.json (#595);
# test_coordinator_doc reads 無人值守運作、記憶 of docs/COORDINATOR.md and 留言類型 of
# docs/WORKFLOW.md (#828); it and test_take_over read the handover text (接手文) in 開啟命令 of
# docs/ops/COORDINATOR_REFERENCE.md (#850);
# test_workflow_doc reads 任務流程 and Review 與合併 of docs/WORKFLOW.md, 部署 of docs/RELEASE.md
# and docs/ops/WORKFLOW_REFERENCE.md, and test_coordinator_scripts reads 派工 of the last (#1857).
BACKEND_READ_DIRS: tuple[str, ...] = ()
BACKEND_READ_FILES: frozenset[str] = frozenset(
    {
        ".claude/settings.json",
        ".codex/hooks.json",
        "docs/COORDINATOR.md",
        "docs/RELEASE.md",
        "docs/WORKFLOW.md",
        "docs/ops/COORDINATOR_REFERENCE.md",
        "docs/ops/SETUP.md",
        "docs/ops/WORKFLOW_REFERENCE.md",
        # backend/tests/test_coordinator_scripts.py compares the weekday jobs of the schedule table (#1568).
        "docs/ops/SCHEDULING.md",
        # backend/tests/test_round8_research.py and test_round9_research.py compare the
        # round8_research (#918) and round9_research (#926) sections;
        # test_round58_research.py the 第五十八輪 numbers (#1606).
        "docs/spec/evidence.md",
        # backend/tests/test_round65_definitions.py compares the US patent tables' rows (#1810).
        "docs/ops/RESEARCH_DB.md",
        # backend/tests/test_backtest_baseline.py checks the inventory items and sources (#1604).
        "docs/spec/backtest_data.md",
        # backend/tests/test_sample_use.py looks up the sentences sample_use.json quotes (#1897).
        "docs/spec/perf_panel.md",
        # backend/tests/test_ai_list_score.py pins the 對答案 section (#1147).
        "docs/spec/ai_list.md",
        # backend/tests/test_ai_short_score.py pins the 對答案 section (#1233).
        "docs/spec/ai_short.md",
        # backend/tests/test_premarket_score.py pins the 對答案 section (#1043).
        "docs/spec/premarket_ai.md",
        # backend/tests/test_theme_heat.py compares the weights table (#1017).
        "docs/spec/theme_heat.md",
        # backend/tests/test_verify_checks.py runs page_checks.display_title on these (#523).
        "frontend/src/news/newsLead.cases.json",
        "frontend/src/stock/strategyBoard.ts",
        # backend/tests/test_verify_checks.py mirrors the strength steps and opacities (PR 658).
        "frontend/src/components/ui/ScoreBar.tsx",
        "frontend/src/styles.css",
        "frontend/src/removedCopy.fixtures.ts",  # REMOVED_COPY mirror test (#732)
    }
)
# Outside backend/ but part of the backend image build (backend/Dockerfile, #333): the docker
# job runs with the python flag, so a change to what the build context leaves out runs it.
BACKEND_IMAGE_FILES: frozenset[str] = frozenset({".dockerignore"})
# The compose files at the root (#335): the compose job runs with the python or the frontend
# flag, so a change to them alone sets python.
COMPOSE_FILES: frozenset[str] = frozenset(
    {"docker-compose.yml", "docker-compose.dev.yml", "docker-compose.codex.yml"}
)
# Markdown inside backend/ that the worker reads at run time: the LLM prompts, each pinned by
# SHA-256 in a backend test (test_premarket_ai, test_ai_list, …). Editing a prompt without a
# new version must fail CI, not the next scheduled call (PR #1151 review), so a change to
# one alone sets python even though it is markdown.
BACKEND_MARKDOWN_DIRS: tuple[str, ...] = (
    "backend/worker/prompts/",
    "tools/ops/prompts/",
)


def change_flags(paths: list[str]) -> dict[str, bool]:
    """ci.yml's changes outputs: python (backend, docker, suite, compose) and frontend
    (frontend, frontend-image, compose)."""
    shared = any(p.startswith((".github/workflows/", "tools/ci/")) for p in paths)
    # Markdown never reaches the product jobs unless a backend test reads it; the repository job checks it.
    product = [p for p in paths if not p.lower().endswith(".md")]
    return {
        "python": shared
        or any(
            p in BACKEND_READ_FILES
            or p in BACKEND_IMAGE_FILES
            or p in COMPOSE_FILES
            or p.startswith(BACKEND_MARKDOWN_DIRS)
            for p in paths
        )
        or any(
            p.startswith(("backend/", "tools/") + BACKEND_READ_DIRS)
            or p.endswith(".py")
            for p in product
        ),
        "frontend": shared
        or any(p.startswith(("frontend/", "tools/", "backend/")) for p in product),
    }


# --- the lint mode ----------------------------------------------------------------------

# Every Python file under backend/ and tools/, not only the changed ones, with the root ruff.toml.
LINT_COMMANDS: tuple[tuple[str, ...], ...] = (
    ("ruff", "check", "--no-cache", "backend", "tools"),
    ("ruff", "format", "--check", "--no-cache", "backend", "tools"),
)


def lint_commands() -> tuple[tuple[str, ...], ...]:
    return LINT_COMMANDS


# --- the PR gate's paths (docs/WORKFLOW.md, 分流 and Review 與合併) ------------------------

# HIGH_RISK_PATHS is the one list of paths that need an independent review; the handbook
# links here instead of repeating it. An entry ending in "/" is a directory prefix; one with
# "*" matches within a single directory (checks.path_matches).
HIGH_RISK_PATHS: tuple[str, ...] = (
    "backend/alembic/",
    "backend/app/migrations.py",
    "backend/app/migration_revisions.py",
    "backend/app/indicators.py",  # indicator formulas
    "backend/worker/",  # schedules, collectors, strategy formulas
    "tools/ops/",
    "tools/*.ps1",
)
PRODUCT_PATHS: tuple[str, ...] = (
    "backend/app/",
    "backend/worker/",
    "backend/alembic/",
    "backend/data/",
    "frontend/src/",
)
SCREENSHOT_SCOPE = "frontend/src"


def frontend_source(paths: list[str]) -> list[str]:
    return [
        p
        for p in paths
        if p.startswith("frontend/src/") and not re.search(r"\.test\.[^/]+$", p)
    ]


def screenshot_paths(paths: list[str]) -> list[str]:
    """Rule c: frontend/src without tests."""
    return frontend_source(paths)


def product_paths(paths: list[str]) -> list[str]:
    """Rule a's product sources: PRODUCT_PATHS, and of frontend/src only what is not a test."""
    product = [
        p
        for p in paths
        if p.startswith(PRODUCT_PATHS) and not p.startswith("frontend/src/")
    ]
    return product + frontend_source(paths)


# --- the repository mode: the Windows execution layer is not to come back ---------------

# The Windows execution layer left with Task Scheduler (#331, #333) and is not to come back
# (#341). RUNTIME_PATHS is what runs in the api and scheduler containers: the backend, the image
# and compose files, and the tools/ops scripts worker.serve runs. Agent tools that run on the
# Windows host keep their 8.3 name and junction handling (#331 審查結論 3) and are not scanned:
# close_task.sh, agent_guard.cjs, conftest.py, and on purpose also coordinator_lib.sh and
# coordinator_json.py, which run in the scheduler container too (monitor.sh, http_wake.sh and
# http_orca.sh source the first) but are shared with the host tools; there a Windows candidate
# such as .venv/Scripts/python.exe fails and the next one is tried (PR #370 review).
RUNTIME_PATHS: tuple[str, ...] = (
    "backend/app/",
    "backend/worker/",
    "backend/docker/",
    "backend/Dockerfile",
    "frontend/Dockerfile",
    "frontend/docker/nginx.conf.template",
    "docker-compose.yml",
    "docker-compose.dev.yml",
    "docker-compose.codex.yml",
    "tools/ops/watchdog.sh",
    "tools/ops/watchdog_helper.py",
    # watchdog_helper.py imports it for the daily data check (#390).
    "tools/ops/data_check.py",
    "tools/ops/monitor.sh",
    "tools/ops/event_queue.py",
    # The event source of workflow.json event_sources: the monitor in the scheduler container
    # loads it, and the host runner runs its read there with docker exec (#1460, #1509).
    "tools/ops/stock_lab_events.py",
    "tools/ops/gh_auth.sh",
    "tools/ops/http_wake.sh",
    "tools/ops/http_orca.sh",
)
# Windows scripts, anywhere in the repository: none. The last four, the Task Scheduler
# registration, went with the removed tasks (#342, #677, #683).
WINDOWS_SCRIPT = re.compile(r"\.(?:ps1|psm1|psd1|bat|cmd|vbs)$", re.I)
# Windows APIs, WMI, Task Scheduler, windowless or native-.exe processes, PowerShell, cmd and a
# branch that names Windows (== / != against win32, nt or Windows; any `in` test of sys.platform,
# os.name or platform.system()), in code (comments and docstrings are left out: they tell the
# history). A refusal off POSIX or Linux (`os.name != "posix"`, `sys.platform.startswith("linux")`)
# names no Windows and is allowed: schedule_runs._pid_alive and worker.job.platform_problem.
# `cmd` counts with a switch written right after the slash (`cmd /c`, `cmd /d`, `cmd /E:ON`,
# `cmd /?`); `cmd / "x"`, a Path named cmd divided, does not (#372, PR #370 review). The pattern
# does not see the list form `["cmd", "/c"]`.
WINDOWS_RUNTIME = re.compile(
    r"""windll|msvcrt|winreg|_winapi|\bwin32(?:api|con|process|job)\b|pywintypes|GlobalMemoryStatus
    |\bWin32_\w+|Get-CimInstance|Get-WmiObject|\bwmic?\b
    |schtasks|ScheduledTask|taskkill
    |pythonw|python\.exe|claude\.exe
    |CREATE_NEW_PROCESS_GROUP|CREATE_NO_WINDOW|DETACHED_PROCESS|creationflags|STARTUPINFO
    |CTRL_BREAK_EVENT|WINFUNCTYPE|os\.startfile
    |\bpowershell\b|\bpwsh\b|\.ps1\b|\bcmd\.exe\b|\bcmd\s+/[a-z?](?!\w)
    |sys\.platform\s*[!=]=\s*["']win|sys\.platform\.startswith\(\s*["']win
    |os\.name\s*[!=]=\s*["']nt|platform\.system\(\)\s*[!=]=\s*["']Windows
    |(?:sys\.platform|os\.name|platform\.system\(\))\s+(?:not\s+)?in\b""",
    re.I | re.X,
)


def runtime_code(name: str, text: str) -> list[str]:
    """The lines of a file with comments (and Python docstrings) blanked, numbered as before."""
    lines = text.splitlines()
    if not name.endswith(".py"):
        # Shell, Dockerfile, YAML, nginx: `#` at the start of a line or after a space.
        return [re.sub(r"(^|\s)#.*", r"\1", line) for line in lines]
    skip: set[int] = set()
    for node in ast.walk(ast.parse(text, filename=name)):
        body = getattr(node, "body", None)
        if (
            isinstance(
                node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
            )
            and body
        ):
            first = body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                if isinstance(first.value.value, str):
                    skip.update(range(first.lineno, first.end_lineno + 1))
    for token in tokenize.generate_tokens(io.StringIO(text).readline):
        if token.type == tokenize.COMMENT:
            row, col = token.start
            lines[row - 1] = lines[row - 1][:col]
    return ["" if number in skip else line for number, line in enumerate(lines, 1)]


def windows_runtime_errors(
    names: list[str] | None = None, root: Path = ROOT
) -> list[str]:
    """Windows scripts anywhere and Windows logic in RUNTIME_PATHS.

    Every file of the working tree, not only changed ones, like documentation_errors.
    """
    if names is None:
        listed = git(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard", cwd=root
        )
        names = sorted({n.decode("utf-8") for n in listed.split(b"\0") if n})
    names = [name for name in names if (root / name).is_file()]
    errors = [
        f"{name}: a Windows script; the schedule runs in the Linux containers (#331, #341)"
        for name in names
        if WINDOWS_SCRIPT.search(name)
    ]
    for name in names:
        if not any(path_matches(name, pattern) for pattern in RUNTIME_PATHS):
            continue
        try:
            code = runtime_code(name, (root / name).read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeError, tokenize.TokenError) as exc:
            errors.append(f"{name}: not read for Windows logic: {exc}")
            continue
        for number, line in enumerate(code, 1):
            match = WINDOWS_RUNTIME.search(line)
            if match:
                errors.append(
                    f"{name}:{number}: Windows execution layer ({match.group(0)}); "
                    "what runs in the containers is Linux only (#331, #341)"
                )
    return errors


# --- the repository mode: how the research DB is read on a read-only mount ---------------

# The research volume mounted read-only, and a connection that opens a database read-only by
# its URI. Together they fail with "unable to open database file" once the last writer closed
# and took the -shm along (eight times, #486 to #1862), and immutable=1 written by hand skips
# the rows still in a -wal without an error. tools/research/read_db.py decides (#1865).
RESEARCH_READ_ONLY = re.compile(
    r"stock-lab-research\S*?(?::ro\b|,(?:ro|readonly)\b)", re.I
)
READ_ONLY_URI = re.compile(r"[?&](?:mode=ro|immutable=1)\b")
FENCE = re.compile(r"\s*(?:>\s*)*(```+|~~~+)")
# Files whose commands people copy or run. Not read: evidence.md, whose commands are the record
# of runs already made, the unit tests, which hold the bad examples, and the entry itself.
RESEARCH_READ_FILES = re.compile(r"(?:docs/|tools/|\.claude/|[^/]+\.md$).*", re.DOTALL)
RESEARCH_READ_SUFFIXES = (".md", ".sh", ".py", ".cjs")
RESEARCH_READ_SKIPPED = re.compile(
    r"docs/spec/evidence\.md|(?:.*/)?test_[^/]*\.py|tools/research/read_db\.py"
)
# A research tool gets the path by --db and the mount is in the command that starts it, so the
# URI alone is the mistake there (#1881, after #1875). The tools that had one before the rule,
# with how many and why it stays. The list only gets shorter (a unittest holds it): another one
# in them fails, and one taken away is taken off here.
RESEARCH_TOOLS = re.compile(r"tools/research/.*\.py", re.DOTALL)
RESEARCH_OWN_URIS = {
    # orm_session: its source is in the frozen definitions_sha256 of three_zone_preview; it
    # goes when that tool gets a new version for another reason (docs/ops/RESEARCH_DB.md)
    "tools/research/backtest_baseline.py": 1,
    # the backfill checks its own database, on the writable mount it writes
    "tools/research/history_backfill.py": 1,
    # build --research-db: a table built once; it fails with an error, never a wrong table
    "tools/research/industry_members.py": 1,
    # these three read a copy of the production DB
    "tools/research/news_full_name_aliases.py": 1,
    "tools/research/news_relation_diff.py": 2,
    "tools/research/news_two_char_hits.py": 1,
    # held: the production DB's copy, and the research DB on the writable mount it repairs
    "tools/research/restore_instruments.py": 1,
    # ATTACH of a copy of the production DB, by a connection that writes another file
    "tools/research/synthetic_history.py": 1,
}


def fenced_blocks(text: str) -> list[list[tuple[int, str]]]:
    """The fenced code blocks of a Markdown text, as (line number, line)."""
    blocks: list[list[tuple[int, str]]] = []
    fence = ""
    for number, line in enumerate(text.splitlines(), 1):
        match = FENCE.match(line)
        if fence:
            if (
                match
                and match[1].startswith(fence)
                and not line.strip("> \t").strip(fence[0])
            ):
                fence = ""
            else:
                blocks[-1].append((number, line))
        elif match:
            fence = match[1]
            blocks.append([])
    return blocks


def research_read_errors(
    names: list[str] | None = None, root: Path = ROOT
) -> list[str]:
    """A fenced block of a document, or a whole tool, that mounts the research volume :ro and
    opens a database by a mode=ro or immutable=1 URI itself.

    Not seen: the mount and the connection in two different blocks or files, a volume name
    held in a variable, and commands written inline in prose.
    """
    if names is None:
        listed = git(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard", cwd=root
        )
        names = sorted({n.decode("utf-8") for n in listed.split(b"\0") if n})
    errors = []
    for name in names:
        if (
            not name.endswith(RESEARCH_READ_SUFFIXES)
            or not RESEARCH_READ_FILES.fullmatch(name)
            or RESEARCH_READ_SKIPPED.fullmatch(name)
            or not (root / name).is_file()
        ):
            continue
        text = (root / name).read_text(encoding="utf-8")
        if name.endswith(".md"):
            units = fenced_blocks(text)
        else:
            units = [list(enumerate(text.splitlines(), 1))]
        for unit in units:
            if not any(RESEARCH_READ_ONLY.search(line) for _, line in unit):
                continue
            errors.extend(
                f"{name}:{number}: opens the research DB itself ({match[0][1:]}) on a "
                ":ro mount, which fails when no -shm is next to it; use "
                "tools/research/read_db.py --sql or --py (docs/ops/RESEARCH_DB.md, #1865)"
                for number, line in unit
                if (match := READ_ONLY_URI.search(line))
            )
    return errors


def research_tool_errors(
    names: list[str] | None = None,
    root: Path = ROOT,
    known: dict[str, int] = RESEARCH_OWN_URIS,
) -> list[str]:
    """A tool of tools/research that opens a database by a mode=ro or immutable=1 URI itself,
    beyond the ``known`` ones (#1881).

    Not seen: a URI put together from parts the pattern does not match one by one.
    """
    if names is None:
        listed = git(
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
            "--",
            "tools/research",
            cwd=root,
        )
        names = sorted({n.decode("utf-8") for n in listed.split(b"\0") if n})
    errors = []
    for name in names:
        if (
            not RESEARCH_TOOLS.fullmatch(name)
            or RESEARCH_READ_SKIPPED.fullmatch(name)
            or not (root / name).is_file()
        ):
            continue
        lines = (root / name).read_text(encoding="utf-8").splitlines()
        found = [n for n, line in enumerate(lines, 1) if READ_ONLY_URI.search(line)]
        allowed = known.get(name, 0)
        if len(found) > allowed:
            errors.append(
                f"{name}:{','.join(map(str, found))}: {len(found)} mode=ro or immutable=1 "
                f"URI(s), {allowed} known; on the :ro research volume that fails when no "
                "-shm is next to the DB. Use evidence_lib.connect_read_only or "
                "read_db.connect (docs/ops/RESEARCH_DB.md, #1881)"
            )
        elif len(found) < allowed:
            errors.append(
                f"{name}: {len(found)} mode=ro or immutable=1 URI(s), {allowed} known: "
                "lower its number in RESEARCH_OWN_URIS (tools/ci/stock_lab_checks.py, #1881)"
            )
    return errors


def topic_index_errors(root: Path = ROOT) -> list[str]:
    """tools/research/topic_index.json against evidence.md, DATA_SOURCES.md and its other
    sources (#1876): a round or a refused topic the index lacks would be opened again."""
    tool = root / "tools/research/topic_index.py"
    if not tool.is_file():
        if not (root / "docs/spec/evidence.md").is_file():
            return []  # a repository with no research (the small ones of test_checks.py)
        return ["tools/research/topic_index.py is gone, docs/spec/evidence.md is not"]
    spec = importlib.util.spec_from_file_location("topic_index", tool)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.index_errors(root)


def repository_errors() -> list[str]:
    """The repository mode's project checks: no Windows execution layer, the research DB
    read through its one entry, and the index of research topics up to date."""
    return (
        windows_runtime_errors()
        + research_read_errors()
        + research_tool_errors()
        + topic_index_errors()
    )
