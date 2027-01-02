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
                             a research tool takes out the engine's buys without cash by
                             the shared judgement (#1934);
                             a child a test signals does not wait in one long sleep (#2033);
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


# --- repository mode: a buy the engine recorded without cash is not a buy (#1934) --------

# portfolio_research.simulate and explore_research.simulate_events record a buy also when the
# account's cash is locked in unsold positions: its cost is 0 or a float's residue, and a
# positive one passes for a trade (#1411, #1875). Their source is in frozen definitions, so
# the caller takes those buys out: portfolio_research.with_cash, the one judgement.
CASH_ENGINES = {
    ("portfolio_research", "simulate"),
    ("explore_research", "simulate_events"),
}
# The frozen functions that hand on the engine's positions or its trades' returns as they are.
# A caller asks one of CASH_JUDGEMENTS itself, in the same function.
CASH_WRAPPERS = {
    ("backtest_baseline", "baseline"),
    ("backtest_baseline", "trade_return"),
    ("same_pool_compare", "curves"),
    ("entry_compare", "trade"),
    ("entry_compare", "grid_cell"),
    ("hold_grid", "grid_segment"),
    ("loss_attribution", "split_positions"),
    ("loss_attribution", "attribute_cell"),
    ("momentum_baseline", "trade"),
    ("momentum_gap", "day_trades"),
    ("rank_ablation", "valued"),
    ("rank_ablation", "batch_of"),
    ("simple_baselines", "batch_return"),
    ("simple_baselines", "batch_of"),
    ("pool_gap_concentration", "returns_of"),
    ("round58_research", "trade_hold"),
    ("round59_research", "simulate_segment"),
    ("round60_research", "simulate_segment"),
}
# A registered round's own engines(): the two accounts of its hypothesis.
CASH_ROUND = re.compile(r"(?:round\w*|model)_research")
CASH_JUDGEMENTS = ("with_cash", "no_cash", "paid_return")
CASH_NAMES = re.compile(
    "|".join(sorted({name for _, name in CASH_ENGINES | CASH_WRAPPERS}))
    + r"|\bengines\b|\.proceeds\b"
)
CASH_TOOLS = re.compile(r"tools/research/(?!test_)[^/]*\.py", re.DOTALL)
# The calls there were before the rule, by file. The list only gets shorter (a unittest holds
# it); a call more or one less than its number fails.
CASH_KNOWN = {
    # the source is in a frozen definitions_sha256, of the tool itself or of one that builds on it
    # (same_pool_compare's forward test runs from 2026-12-28); the tables were corrected by the
    # documents (#1934)
    "backtest_baseline": 2,
    "entry_compare": 5,
    "hold_grid": 2,
    "loss_attribution": 3,
    "momentum_baseline": 6,
    "momentum_gap": 4,
    "pool_gap_concentration": 3,
    "rank_ablation": 8,
    "round59_research": 4,
    "round60_research": 2,
    "same_pool_compare": 4,
    "simple_baselines": 3,
    "trade_timing": 3,
    # the studies of #682, #689, #691 and X1 to X8: the win rate and the counts by segment go
    # through no_cash
    "portfolio_research": 4,
    "explore_research": 4,
    # engines(): win_rate goes through no_cash, only the raw counts line does not; and a reference
    # curve of which only the equity is read
    "forward_watch": 2,
    # simulate_with_cash, their own rule, which their definitions hold (NO_CASH_RULE, #1411)
    "round42_research": 2,
    "round43_research": 2,
    # registered hypotheses already run, not run again; the win rate goes through no_cash
    "round5_research": 2,
    "round6_research": 2,
    "round7_research": 2,
    "round8_research": 2,
    "round9_research": 2,
    "round10_research": 2,
    "round11_research": 2,
    "round12_research": 2,
    "round13_research": 2,
    "round14_research": 4,
    "round15_research": 5,
    "round16_research": 5,
    "round17_research": 5,
    "round18_research": 5,
    "round19_research": 4,
    "round20_research": 5,
    "round21_research": 3,
    "round23_research": 2,
    "round24_research": 2,
    "round25_research": 2,
    "round26_research": 2,
    "round28_al1_research": 2,
    "round28_al2_research": 2,
    "round29_research": 2,
    "round30_research": 2,
    "round32_research": 2,
    "round33_research": 2,
    "round34_research": 2,
    "round37_research": 2,
    "round39_research": 2,
    "round40_research": 2,
    "round41_research": 3,
    "round47_research": 2,
    "round50_research": 3,
    "round55_research": 3,
    "round56_research": 4,
    "round57_research": 3,
    "round58_research": 2,
    "round61_research": 1,
    "round64_research": 1,
    "round65_research": 1,
    "round66_research": 1,
    "mainstream_research": 2,
    "model_research": 2,
}


def _cash_modules(
    nodes: list[ast.AST],
) -> tuple[dict[str, str], dict[str, tuple[str, str]]]:
    """{name: the module it stands for} and {name: (module, function)} of a file's imports,
    ``lib._load("x")`` and ``importlib.import_module("x")`` assigned to a name included."""
    modules: dict[str, str] = {}
    functions: dict[str, tuple[str, str]] = {}
    for node in nodes:
        if isinstance(node, ast.Import):
            for item in node.names:
                name = item.name.rpartition(".")[2]
                modules[item.asname or name] = name
        elif isinstance(node, ast.ImportFrom):
            for item in node.names:
                home = (node.module or "").rpartition(".")[2]
                functions[item.asname or item.name] = (home, item.name)
        elif isinstance(node, ast.Assign) and (loaded := _cash_loaded(node.value)):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    modules[target.id] = loaded
    return modules, functions


def _cash_loaded(node: ast.AST) -> str | None:
    if (
        isinstance(node, ast.Call)
        and _called(node) in ("_load", "import_module")
        and node.args
        and isinstance(node.args[0], ast.Constant)
    ):
        return str(node.args[0].value)
    return None


def _called(node: ast.Call) -> str:
    return getattr(node.func, "attr", None) or getattr(node.func, "id", "")


def cash_calls(text: str, module: str) -> list[tuple[int, str]]:
    """(line, what) of the engine's results a tool reads without the shared judgement."""
    if not CASH_NAMES.search(text):
        return []
    tree = ast.parse(text)
    nodes = list(ast.walk(tree))
    modules, functions = _cash_modules(nodes)
    known = CASH_ENGINES | CASH_WRAPPERS
    names = {name for _, name in known}
    top = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.ClassDef))]
    own = {n.name for n in top}
    asked: set[int] = set()  # the nodes of a function that asks a judgement
    wrapped: set[int] = set()  # the calls that are with_cash's own argument
    units = [
        n
        for item in top
        for n in (item.body if isinstance(item, ast.ClassDef) else [item])
    ]
    asks = any(name in text for name in CASH_JUDGEMENTS)
    for unit in units if asks else ():
        calls = [n for n in ast.walk(unit) if isinstance(n, ast.Call)]
        if any(_called(n) in CASH_JUDGEMENTS for n in calls):
            asked.update(id(n) for n in ast.walk(unit))
    for node in nodes:
        if isinstance(node, ast.Call) and _called(node) == "with_cash":
            wrapped.update(id(arg) for arg in node.args)
            wrapped.update(id(item.value) for item in node.keywords)

    def target(call: ast.Call) -> tuple[str, str] | None:
        func = call.func
        if isinstance(func, ast.Name):
            if func.id in functions:
                return functions[func.id]
            return (module, func.id) if func.id in own else None
        if not isinstance(func, ast.Attribute):
            return None
        base = func.value
        home = _cash_loaded(base)
        if home is None and isinstance(base, ast.Name):
            home = modules.get(base.id)
        if home is not None:
            return home, func.attr
        # a module held in a variable or reached through another one (tzp.bb): by its name
        if func.attr in names:
            return next(pair for pair in sorted(known) if pair[1] == func.attr)
        return ("round_research", "engines") if func.attr == "engines" else None

    found = []
    for node in nodes:
        if isinstance(node, ast.BinOp):
            sides = (node.left, node.right)
            if id(node) not in asked and any(
                isinstance(n, ast.Attribute) and n.attr == "proceeds" for n in sides
            ):
                found.append((node.lineno, "a return computed from .proceeds"))
        elif isinstance(node, ast.Call) and (pair := target(node)):
            if pair in CASH_ENGINES:
                if id(node) not in wrapped:
                    found.append((node.lineno, f"{pair[1]}() not inside with_cash()"))
            elif (
                pair[0] != module
                and (
                    pair in CASH_WRAPPERS
                    or (pair[1] == "engines" and CASH_ROUND.fullmatch(pair[0]))
                )
                and id(node) not in asked
                and id(node) not in wrapped
            ):
                found.append((node.lineno, f"{pair[0]}.{pair[1]}()"))
    return sorted(found)


def no_cash_errors(
    names: list[str] | None = None,
    root: Path = ROOT,
    known: dict[str, int] = CASH_KNOWN,
) -> list[str]:
    """A tool of tools/research that counts the engine's buys or their returns without
    ``portfolio_research.with_cash``, ``no_cash`` or ``paid_return``, beyond the ``known``
    ones (#1934, the second time after #1411).

    Red: a call of an engine that is not itself an argument of ``with_cash(...)``; in a
    function that asks none of the three, a call of a frozen wrapper (``CASH_WRAPPERS``, a
    round's ``engines``) or a return computed from ``.proceeds``. A function only named (a
    definition's list of sources) passes.

    Not seen: an engine or a wrapper called under another name (``run = pr.simulate``,
    ``map(bb.trade_return, ...)``, ``getattr``), a new function that hands on a known tool's
    positions and is not in ``CASH_WRAPPERS``, positions read back from a file, a function
    that asks for one result and reads another, and ``.proceeds`` put in a variable first.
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
        if not CASH_TOOLS.fullmatch(name) or not (root / name).is_file():
            continue
        stem = Path(name).stem
        found = cash_calls((root / name).read_text(encoding="utf-8"), stem)
        allowed = known.get(stem, 0)
        if len(found) > allowed:
            where = "; ".join(f"line {line}: {what}" for line, what in found)
            errors.append(
                f"{name}: {len(found)} read(s) of the engine's buys without the shared "
                f"judgement, {allowed} known ({where}). A buy the account had no cash for "
                "is not a buy: use portfolio_research.with_cash(simulate(...), quote, last), "
                "or no_cash / paid_return on the positions (#1934)"
            )
        elif len(found) < allowed:
            errors.append(
                f"{name}: {len(found)} read(s) of the engine's buys without the shared "
                f"judgement, {allowed} known: lower its number in CASH_KNOWN "
                "(tools/ci/stock_lab_checks.py, #1934)"
            )
    return errors


# --- repository mode: a child that a test signals waits in short sleeps (#2033) ----------

# Python runs a signal handler between two bytecodes of the main thread. A signal that lands
# after the last check before time.sleep(120) is handled when the sleep ends, past the test's
# timeout: 15 of 2,480 runs, and two red CI runs (#805, #2032). signal.pause() never ends.
SIGNAL_TESTS = re.compile(
    r"backend/tests/.*\.py|tools/(?:.*/)?test_[^/]*\.py", re.DOTALL
)
CHILD_WAIT = re.compile(
    r"\b(?:time\.)?sleep\(\s*(\d[\d_]*(?:\.\d*)?)\s*\)|\bsignal\.pause\(\s*\)"
)
# A shorter sleep only delays the handler: the tests wait 10 s or more.
CHILD_SLEEP_SECONDS = 5
# No handler of the child's own runs: KILL cannot have one, ABRT is faulthandler's (C).
UNHANDLED_SIGNALS = ("SIGKILL", "SIGABRT")


def sends_signal(tree: ast.AST) -> bool:
    """Whether the code sends a process a signal that it may handle itself."""
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        name = node.func.attr
        if name == "terminate":
            return True
        if name not in ("send_signal", "kill", "killpg", "pthread_kill", "tgkill"):
            continue
        if not node.args:  # Popen.kill()
            continue
        sent = node.args[-1]
        if isinstance(sent, ast.Constant) and sent.value in (0, 9):
            continue
        if getattr(sent, "attr", getattr(sent, "id", "")) not in UNHANDLED_SIGNALS:
            return True
    return False


def signal_wait_errors(names: list[str] | None = None, root: Path = ROOT) -> list[str]:
    """A test file that signals a process and holds, in a string, Python code that waits in
    one sleep of CHILD_SLEEP_SECONDS or more, or in signal.pause() (#2033).

    A file whose only signals are SIGKILL and SIGABRT passes, and so do the test's own sleeps
    (code, not a string) and docstrings.

    Not seen: a length held in a variable, other waits that do not end (Event().wait(),
    a read, subprocess), a child in a file of its own, a signal sent from another file or by
    a command (docker stop, kill).
    """
    if names is None:
        listed = git(
            "ls-files", "-z", "--cached", "--others", "--exclude-standard", "--",
            "backend/tests", "tools", cwd=root,
        )  # fmt: skip
        names = sorted({n.decode("utf-8") for n in listed.split(b"\0") if n})
    errors = []
    for name in names:
        if not SIGNAL_TESTS.fullmatch(name) or not (root / name).is_file():
            continue
        text = (root / name).read_text(encoding="utf-8")
        if not CHILD_WAIT.search(text):
            continue
        tree = ast.parse(text, name)
        if not sends_signal(tree):
            continue
        docstrings = {
            id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)
        }
        lines = text.splitlines()
        found = {}
        for node in ast.walk(tree):
            if (
                not isinstance(node, ast.Constant)
                or not isinstance(node.value, str)
                or id(node) in docstrings
            ):
                continue
            for number in range(node.lineno, node.end_lineno + 1):
                for wait in CHILD_WAIT.finditer(lines[number - 1]):
                    if (
                        wait[0] in node.value
                        and float(wait[1] or "inf") >= CHILD_SLEEP_SECONDS
                    ):
                        found[number] = wait[0]
        errors.extend(
            f"{name}:{number}: a child process waits in {what} in a file that signals one: "
            "a signal that lands just before it is handled only when it ends. Wait in "
            "short sleeps, as WAIT of backend/tests/test_maintenance_cli.py (#2033)"
            for number, what in sorted(found.items())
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
    read through its one entry, no buy without cash counted, no signalled child of a test in one
    long sleep, and the index of research topics up to date."""
    return (
        windows_runtime_errors()
        + research_read_errors()
        + research_tool_errors()
        + no_cash_errors()
        + signal_wait_errors()
        + topic_index_errors()
    )
