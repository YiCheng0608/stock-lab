"""Small, offline CI checks; do not import application configuration or data.

The core of any project on this workflow (#1514, parent #1432): the PR gate's rules a-g,
Markdown links and owns lines, the repository mode's basic checks, the changed paths and
the command line ``checks.py <changes|repository|lint|pr> --base <sha>``. What one project
has (which paths are product or high risk, which jobs a change runs, what lint runs, the
repository mode's own checks) comes from the module tools/ops/workflow.json ci_rules names
(docs/ops/WORKFLOW_CONFIG.md CI 檢查的專案規則). Only the standard library: the changes and
pr jobs have no setup-python; yaml is imported in the repository mode alone.
"""

from __future__ import annotations

import argparse
import ast
import fnmatch
import functools
import importlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import unicodedata
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[2]


def outbound_errors(text: str) -> list[str]:
    """Rule g: the outbound checks of tools/ops/workflow.json outbound_checks (#834, #1465;
    tools/ops/outbound.py) on TEXT, one error per hit (the line and the pattern, never the
    value). A check that cannot run fails the rule; with none set the rule passes and
    stderr says so. Imported here, not at the top: the other modes run where tools/ops is
    not."""
    sys.path.insert(0, str(ROOT / "tools" / "ops"))
    try:
        import outbound
    finally:
        sys.path.remove(str(ROOT / "tools" / "ops"))
    try:
        if not outbound.names():
            print(f"g: {outbound.NONE}", file=sys.stderr)
            return []
        found = outbound.scan(text, "ci")
    except outbound.CheckError as e:
        return [f"g: the outbound checks cannot run, the body is unchecked: {e}"]
    return [
        f"g: line {line} of the body has {check.REFUSAL['ci'].replace('{kind}', kind)}"
        for check, hits in found
        for line, kind in hits
    ]


def git(*args: str, cwd: Path = ROOT) -> bytes:
    return subprocess.check_output(["git", *args], cwd=cwd)


def changed_paths(base: str, cwd: Path = ROOT, worktree: bool = False) -> list[str]:
    """Paths changed from base to HEAD, or to the working tree when worktree is set."""
    if not re.fullmatch(r"[0-9a-f]{40}", base):
        raise ValueError("base must be a full Git SHA")
    if base == "0" * 40:
        result = git("ls-files", "-z", cwd=cwd)
    else:
        tip = () if worktree else ("HEAD",)
        result = git("diff", "--name-only", "--no-renames", "-z", base, *tip, cwd=cwd)
    return [name.decode("utf-8") for name in result.split(b"\0") if name]


# --- the project's CI rules (#1514; docs/ops/WORKFLOW_CONFIG.md CI 檢查的專案規則) ----------
# Which paths are product or high risk, which jobs a change runs, what lint runs and the
# repository mode's own checks are one project's: a module of tools/ci that
# tools/ops/workflow.json ci_rules names gives them (stock-lab's is stock_lab_checks.py).
# A guard: a module that is set but cannot be used stops every mode, never a mode that
# passes or a changes output that skips a job. Without one (ci_rules null) only the core's
# rules run and stderr says so.
HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    # Run as a script this file is __main__: the rules' "import checks" gets it, not a copy.
    sys.modules.setdefault("checks", sys.modules[__name__])

RULE_PARTS = (
    "change_flags",
    "lint_commands",
    "HIGH_RISK_PATHS",
    "product_paths",
    "screenshot_paths",
    "SCREENSHOT_SCOPE",
    "repository_errors",
)
NO_RULES = (
    "沒有設定 CI 專案規則（tools/ops/workflow.json ci_rules 是 null），只跑通用規則"
)
# The outputs a workflow reads from the changes job; all true without project rules.
CHANGES_OUTPUT = re.compile(r"\bneeds\.changes\.outputs\.([A-Za-z_][A-Za-z0-9_-]*)")


class RulesError(Exception):
    """The project's CI rules cannot be used; str() says why."""


def settings():
    """tools/ops/workflow_config.py, imported when first needed (#1433)."""
    sys.path.insert(0, str(ROOT / "tools" / "ops"))
    try:
        import workflow_config
    finally:
        sys.path.remove(str(ROOT / "tools" / "ops"))
    return workflow_config


def _reason(error: BaseException) -> str:
    return " ".join(f"{type(error).__name__}: {error}".split())[:300]


def _strings(value) -> bool:
    return isinstance(value, (list, tuple)) and all(isinstance(v, str) for v in value)


def _commands(value) -> bool:
    return isinstance(value, (list, tuple)) and all(
        _strings(command) and command for command in value
    )


def _flags(value) -> bool:
    return (
        isinstance(value, dict)
        and bool(value)
        and all(
            isinstance(k, str) and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", k)
            for k in value
        )
        and all(isinstance(v, bool) for v in value.values())
    )


# part: (check, what a good value is) of the parts that are values, checked on load.
RULE_VALUES = {
    "HIGH_RISK_PATHS": (_strings, "路徑樣式的字串陣列"),
    "SCREENSHOT_SCOPE": (lambda v: isinstance(v, str) and bool(v.strip()), "非空字串"),
}


@functools.cache
def project_rules():
    """The module workflow.json ci_rules names, or None when it is null; RulesError when
    the settings cannot be read or the module cannot be used."""
    wc = settings()
    try:
        name = wc.load()["ci_rules"]
    except wc.ConfigError as e:
        raise RulesError(f"流程設定讀不到：{e}") from None
    if name is None:
        print(NO_RULES, file=sys.stderr)
        return None
    if not (HERE / f"{name}.py").is_file():
        raise RulesError(f"{HERE.name}/{name}.py 不存在")
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    try:
        module = importlib.import_module(name)
    except (Exception, SystemExit) as e:  # any error of the project's module
        raise RulesError(f"{name} 載入失敗：{_reason(e)}") from None
    file = getattr(module, "__file__", None)
    if not file or Path(file).resolve().parent != HERE:
        raise RulesError(f"{name} 不是 {HERE.name} 底下的模組（{file}）")
    missing = [part for part in RULE_PARTS if not hasattr(module, part)]
    if missing:
        raise RulesError(f"{name} 缺少 {'、'.join(missing)}")
    for part, (check, want) in RULE_VALUES.items():
        if not check(getattr(module, part)):
            raise RulesError(f"{name}.{part} 要是{want}")
    for part in sorted(set(RULE_PARTS) - set(RULE_VALUES)):
        if not callable(getattr(module, part)):
            raise RulesError(f"{name}.{part} 要是函式")
    return module


def ask(part: str, *args, check, want: str):
    """The project's rules' PART called with ARGS; RulesError when it raises or its
    answer fails CHECK."""
    rules = project_rules()
    try:
        value = getattr(rules, part)(*args)
    except (Exception, SystemExit) as e:  # any error of the project's module
        raise RulesError(f"{rules.__name__}.{part} 拋出 {_reason(e)}") from None
    if not check(value):
        raise RulesError(
            f"{rules.__name__}.{part} 回傳的格式不對（要是{want}）：{value!r:.200}"
        )
    return value


def workflow_flags() -> dict[str, bool]:
    """Without project rules: every output a workflow reads from the changes job, true."""
    names: set[str] = set()
    for path in sorted((ROOT / ".github" / "workflows").glob("*.y*ml")):
        names.update(CHANGES_OUTPUT.findall(path.read_text(encoding="utf-8")))
    return {name: True for name in sorted(names)}


def change_flags(paths: list[str]) -> dict[str, bool]:
    """The changes job's outputs: which product jobs the paths run."""
    if project_rules() is None:
        return workflow_flags()
    return ask("change_flags", paths, check=_flags, want="旗標名對 true／false 的物件")


def lint_commands() -> tuple[tuple[str, ...], ...]:
    """What the lint mode runs, each with ``python -m``; none without project rules."""
    if project_rules() is None:
        return ()
    commands = ask(
        "lint_commands", check=_commands, want="命令的陣列，每個命令是非空的字串陣列"
    )
    return tuple(tuple(command) for command in commands)


def project_repository_errors() -> list[str]:
    """The repository mode's project checks (stock-lab: no Windows execution layer)."""
    if project_rules() is None:
        return []
    return list(ask("repository_errors", check=_strings, want="字串陣列"))


def markdown_prose(text: str) -> str:
    """Text without fenced code examples, which hold neither links nor headings."""
    return re.sub(
        r"^[ \t]*(`{3,}|~{3,})[^\n]*\n.*?^[ \t]*\1[^\n]*$", "", text, flags=re.M | re.S
    )


def heading_slug(heading: str) -> str:
    """The anchor GitHub gives a heading: downcase, drop all but word characters, `-` and
    spaces, then spaces to `-`. Word characters are letters, marks, digits and `_`, so CJK
    stays and full-width punctuation such as 「」（）／ goes."""
    text = re.sub(r"<[^>]*>", "", heading)  # inline HTML renders no text
    text = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", text).replace("`", "")
    return "".join(
        c
        for c in text.strip().lower()
        if c in "- "
        or unicodedata.category(c)[0] in "LM"
        or unicodedata.category(c) in {"Nd", "Pc"}
    ).replace(" ", "-")


def anchors(text: str) -> set[str]:
    """Heading anchors (a repeated one gets -1, -2, ...) and HTML id/name attributes."""
    prose = markdown_prose(text)
    found: set[str] = set(re.findall(r"<a\s[^>]*\b(?:id|name)=\"([^\"]+)\"", prose))
    counts: dict[str, int] = {}
    for heading in re.findall(
        r"^ {0,3}#{1,6}[ \t]+(.*?)(?:[ \t]+#+)?[ \t]*$", prose, flags=re.M
    ):
        slug = heading_slug(heading)
        found.add(f"{slug}-{counts[slug]}" if slug in counts else slug)
        counts[slug] = counts.get(slug, 0) + 1
    return found


@functools.cache
def repo_link() -> re.Pattern:
    """Absolute links into this repository's master, checked like relative ones. The
    repository is tools/ops/workflow.json's (#1433), read through its loader when first
    needed (settings)."""
    return re.compile(re.escape(settings().repo_url()) + r"/(?:blob|tree)/master/")


def markdown_errors(path: str, text: str) -> list[str]:
    """Links whose file is missing, or whose anchor no heading of a Markdown file makes.

    Covers relative links and absolute links into master; other URLs are not fetched.
    Fenced code examples are ignored.
    """
    prose = markdown_prose(text)
    errors = []
    targets = re.findall(
        r"\]\(\s*(<[^>]+>|[^\s)]+)(?:\s+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?\s*\)", prose
    )
    targets += re.findall(
        r"^ {0,3}\[(?!\^)[^\]]+\]:\s*(<[^>]+>|\S+)", prose, flags=re.M
    )
    for raw in targets:
        link = raw.strip("<>")
        repo = repo_link().match(link)
        parsed = urlsplit(link[repo.end() :] if repo else link)
        if not repo and (parsed.scheme or parsed.netloc or link.startswith("/")):
            continue
        if repo:
            target = ROOT / unquote(parsed.path)
        elif parsed.path:
            target = (ROOT / path).parent / unquote(parsed.path)
        else:
            target = ROOT / path
        if not target.exists():
            errors.append(f"{path}: missing relative link {link}")
        elif parsed.fragment and target.suffix.lower() == ".md":
            same = target.resolve() == (ROOT / path).resolve()
            made = anchors(text if same else target.read_text(encoding="utf-8"))
            if unquote(parsed.fragment) not in made:
                errors.append(f"{path}: no heading makes the anchor of {link}")
    return errors


# Each doc's first line names the concepts it is the one source for (#312).
OWNS = re.compile(r"<!-- owns: (.*) -->")


def owns_errors(docs: dict[str, str]) -> list[str]:
    """docs maps docs/**/*.md and AGENTS.md to their text; no concept is owned twice."""
    errors = []
    owner: dict[str, str] = {}
    for name, text in sorted(docs.items()):
        line = OWNS.fullmatch(text.split("\n", 1)[0].rstrip("\r"))
        if not line:
            errors.append(f"{name}: the first line is not <!-- owns: <concepts> -->")
            continue
        for concept in re.split(r"[、,，]", line.group(1)):
            key = concept.strip().casefold()
            if not key:
                errors.append(f"{name}: empty concept in the owns line")
            elif key in owner:
                errors.append(
                    f"{name}: concept '{concept.strip()}' already owned by {owner[key]}"
                )
            else:
                owner[key] = name
    return errors


def documentation_errors() -> list[str]:
    """Links and anchors of every Markdown file, and the owns lines, in the working tree.

    Every file, not only changed ones: moving a heading breaks links in files left alone.
    """
    listed = git("ls-files", "-z", "--cached", "--others", "--exclude-standard", "*.md")
    texts = {
        name: (ROOT / name).read_text(encoding="utf-8")
        for name in sorted({n.decode("utf-8") for n in listed.split(b"\0") if n})
        if (ROOT / name).is_file()
    }
    errors = [
        error for name, text in texts.items() for error in markdown_errors(name, text)
    ]
    docs = {
        name: text
        for name, text in texts.items()
        if name == "AGENTS.md" or (name.startswith("docs/") and name.endswith(".md"))
    }
    return errors + owns_errors(docs)


def repository_checks(paths: list[str], base: str) -> None:
    """Check the working tree against base, the same files the checks below read.

    In CI the working tree is HEAD. Locally it includes staged and unstaged edits, so an
    uncommitted `git merge --no-commit` result is what gets checked, not the pre-merge HEAD.
    """
    errors = []
    if base != "0" * 40:
        subprocess.run(["git", "diff", "--check", base], cwd=ROOT, check=True)
    for name in paths:
        path = ROOT / name
        if not path.is_file() or path.suffix.lower() not in {
            ".md",
            ".py",
            ".json",
            ".yaml",
            ".yml",
        }:
            continue
        try:
            text = path.read_text(encoding="utf-8")
            if "\ufffd" in text:
                errors.append(f"{name}: Unicode replacement character")
            if path.suffix == ".py":
                ast.parse(text, filename=name)
            elif path.suffix == ".json":
                json.loads(text)
            elif path.suffix in {".yaml", ".yml"}:
                import yaml

                yaml.load(text, Loader=yaml.BaseLoader)
        except (ValueError, SyntaxError, UnicodeError) as exc:
            errors.append(f"{name}: {exc}")
    errors.extend(documentation_errors())
    errors.extend(project_repository_errors())
    if errors:
        raise ValueError("\n".join(errors))
    print(
        f"Repository checks passed for {len(paths)} changed paths and the links of every "
        "Markdown file (external links not checked)."
    )


# PR gate (docs/WORKFLOW.md, 分流 and Review 與合併). Which paths are high risk (the one list,
# HIGH_RISK_PATHS), product or need a screenshot is the project's rules'.
INDEPENDENT_REVIEW_LABEL = "independent-review"
CLOSES = re.compile(r"\bcloses\s+#\d+\b", re.I)
# What GitHub reads as closing an Issue; a commit carrying one closes it before the PR merges.
CLOSING_KEYWORD = re.compile(
    r"\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?):?[ \t]+#\d+", re.I
)
# The section label starts its line (after a list or checkbox marker), unlike prose naming it.
AC_SECTION = re.compile(
    r"^\s*(?:[-*+]\s+(?:\[[ xX]\]\s+)?)?(?:#{1,6}\s+)?(?:\*\*)?AC 逐條結果"
)
AC_ITEM = re.compile(
    r"^(\s*)(?:[-*+]\s+(?:\[[ xX]\]\s+)?|\d+[.)]\s+)?(?:\*\*|__)?AC-?(\d+)\b(.*)$"
)
# Punctuation that can follow an AC label without being a result.
AC_FILLER = re.compile(r"[\s*_~`:：/／|、,，.。()（）\-–—]+")
IMAGE = re.compile(r"!\[[^\]]*\]\([^)]+\)|<img\b|pr-assets", re.I)
# Rule f (#705): the 欄位 line naming the Claude Code memories the PR makes stale.
STALE_MEMORY = re.compile(r"^(\s*)[-*+]\s+(?:\*\*)?會過期的記憶(?:\*\*)?\s*[:：](.*)$")
STALE_MEMORY_LINE = "- 會過期的記憶：無"


def path_matches(path: str, pattern: str) -> bool:
    """An entry ending in "/" is a directory prefix; one with "*" matches within a single
    directory; any other is the path itself."""
    if pattern.endswith("/"):
        return path.startswith(pattern)
    if "*" in pattern:
        return path.count("/") == pattern.count("/") and fnmatch.fnmatchcase(
            path, pattern
        )
    return path == pattern


def high_risk(paths: list[str]) -> list[str]:
    rules = project_rules()
    patterns = () if rules is None else rules.HIGH_RISK_PATHS
    return [p for p in paths if any(path_matches(p, h) for h in patterns)]


def screenshot_paths(paths: list[str]) -> list[str]:
    """Rule c: the paths that need a screenshot."""
    if project_rules() is None:
        return []
    return list(ask("screenshot_paths", paths, check=_strings, want="字串陣列"))


def needs_issue(paths: list[str]) -> list[str]:
    """Rule a paths: the project's product sources and high-risk paths."""
    product = []
    if project_rules() is not None:
        product = ask("product_paths", paths, check=_strings, want="字串陣列")
    return sorted(set(product) | set(high_risk(paths)))


def ac_results(body: str) -> dict[str, str] | None:
    """AC number -> result text in the 「AC 逐條結果」 section, or None without one."""
    lines = body.splitlines()
    start = next((i for i, line in enumerate(lines) if AC_SECTION.match(line)), None)
    if start is None:
        return None
    end = next(
        (
            i
            for i in range(start + 1, len(lines))
            if re.match(r" {0,3}#{1,6}\s", lines[i])
        ),
        len(lines),
    )
    results: dict[str, str] = {}
    section = lines[start + 1 : end]
    for i, line in enumerate(section):
        item = AC_ITEM.match(line)
        if not item:
            continue
        indent = len(item.group(1))
        text = [item.group(3)]
        # A result can continue on lines indented under the item (nested lists, code).
        for follow in section[i + 1 :]:
            if follow.strip() and (
                len(follow) - len(follow.lstrip()) <= indent or AC_ITEM.match(follow)
            ):
                break
            text.append(follow)
        results[f"AC-{item.group(2)}"] = AC_FILLER.sub("", "\n".join(text))
    return results


def stale_memories(body: str) -> str | None:
    """The 「會過期的記憶」 text (lines indented under it included), or None without one."""
    lines = body.splitlines()
    for i, line in enumerate(lines):
        found = STALE_MEMORY.match(line)
        if not found:
            continue
        indent = len(found.group(1))
        text = [found.group(2)]
        for follow in lines[i + 1 :]:
            if follow.strip() and len(follow) - len(follow.lstrip()) <= indent:
                break
            text.append(follow)
        return AC_FILLER.sub("", "\n".join(text))
    return None


def pr_errors(
    body: str, paths: list[str], labels: list[str], commits: dict[str, str]
) -> list[str]:
    """Rules a-g of the PR gate; commits maps each non-merge commit to its message."""
    # g: no text an outbound check refuses (#834, #1465), in the body as GitHub keeps it,
    # comments included.
    errors = outbound_errors(body)
    body = re.sub(r"<!--.*?-->", "", body, flags=re.S)  # template guidance
    product = needs_issue(paths)
    if product and not CLOSES.search(body):
        errors.append(
            f"a: product or high-risk paths changed ({', '.join(product[:3])}...); "
            "the body needs 'Closes #<issue>'"
        )
    results = ac_results(body)
    if results is None:
        if product:
            errors.append("b: the body has no 「AC 逐條結果」 section")
    else:
        if product and not results:
            errors.append("b: the 「AC 逐條結果」 section lists no AC-<n>")
        errors.extend(
            f"b: {name} has no result (command and output, query, or link)"
            for name, text in results.items()
            if not text
        )
    front = screenshot_paths(paths)
    if front and not IMAGE.search(body):
        errors.append(
            f"c: {project_rules().SCREENSHOT_SCOPE} changed ({front[0]}...); the body "
            "needs a screenshot or a pr-assets link"
        )
    risky = high_risk(paths)
    if risky and INDEPENDENT_REVIEW_LABEL not in labels:
        errors.append(
            f"d: high-risk paths changed ({', '.join(risky[:3])}...); "
            f"the PR needs the '{INDEPENDENT_REVIEW_LABEL}' label"
        )
    for sha, message in commits.items():
        found = CLOSING_KEYWORD.search(message)
        if found:
            errors.append(
                f"e: commit {sha[:12]} message has closing keyword '{found.group()}'"
            )
    if product:
        memories = stale_memories(body)
        fix = (
            f"add the line '{STALE_MEMORY_LINE}' under 欄位, or name each memory the PR "
            "makes stale and how to change it (docs/templates/pull-request.md)"
        )
        if memories is None:
            errors.append(f"f: the body has no 「會過期的記憶」 line; {fix}")
        elif not memories:
            errors.append(f"f: 「會過期的記憶」 is empty; {fix}")
    return errors


def pr_changes(base: str, cwd: Path = ROOT) -> tuple[str, list[str], dict[str, str]]:
    """The merge-base with the base branch tip, and the paths and commits since it.

    Pass the base branch tip as it is now: a pull_request.base.sha recorded before master
    moved is an ancestor of the merge ref, so it would count master's newer commits as the
    PR's. The merge-base leaves out master commits the branch lacks or already merged.
    """
    if not re.fullmatch(r"[0-9a-f]{40}", base):
        raise ValueError("base must be a full Git SHA")
    fork = git("merge-base", base, "HEAD", cwd=cwd).decode("ascii").strip()
    return fork, changed_paths(fork, cwd), commit_messages(fork, cwd)


def commit_messages(base: str, cwd: Path = ROOT) -> dict[str, str]:
    out = git("log", "--no-merges", "-z", "--format=%H%n%B", f"{base}..HEAD", cwd=cwd)
    commits = {}
    for entry in out.decode("utf-8").split("\0"):
        if entry.strip():
            sha, _, message = entry.strip("\n").partition("\n")
            commits[sha] = message
    return commits


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("changes", "repository", "lint", "pr"))
    parser.add_argument("--base", required=True)
    args = parser.parse_args()
    try:
        run(args.mode, args.base)
    except RulesError as e:
        raise SystemExit(
            f"checks.py {args.mode}: CI 專案規則不能用（tools/ops/workflow.json ci_rules），"
            f"擋下：{e}"
        ) from None


def run(mode: str, base: str) -> None:
    # Every mode first: rules that cannot be used stop it before it reads or writes a thing.
    project_rules()
    if mode == "pr":
        fork, paths, commits = pr_changes(base)
        # CI passes the event fields through env: (never interpolated into run:).
        errors = pr_errors(
            os.environ["PR_BODY"], paths, json.loads(os.environ["PR_LABELS"]), commits
        )
        if errors:
            raise SystemExit("PR gate failed:\n" + "\n".join(errors))
        print(f"PR gate passed for {len(paths)} changed paths since {fork}.")
        return
    paths = changed_paths(base, worktree=mode == "repository")
    if mode == "changes":
        flags = change_flags(paths)
        print(json.dumps({"paths": paths, "required": flags}))
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            for name, value in flags.items():
                print(f"{name}={str(value).lower()}", file=output)
    elif mode == "repository":
        repository_checks(paths, base)
    else:
        commands = lint_commands()
        if not commands:
            print("lint: 沒有 lint 命令（CI 專案規則沒有給）")
        # Run both so one CI log shows lint and format failures together.
        failed = [
            command
            for command in commands
            if subprocess.run([sys.executable, "-m", *command], cwd=ROOT).returncode
        ]
        if failed:
            raise SystemExit(
                "Failed: " + "; ".join(" ".join(command) for command in failed)
            )


if __name__ == "__main__":
    main()
