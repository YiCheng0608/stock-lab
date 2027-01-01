"""JSON helper for the coordinator scripts dispatch.sh, close_task.sh, patrol.sh and monitor.sh (#282, #316).

Git Bash has no jq, so the scripts pipe orca and gh JSON through this file; event_queue.py
imports the PR helpers (GATE, run_id, newest_ci_run, pr_line) and the coordinator's comment
mark (coordinator_comment, without_mark; #440). Every
subcommand reads one JSON document on stdin and prints plain text; it exits 1 when the
value is missing or the condition is false, so a script can test the exit code.

  get PATH            value at a dotted path (a.b.0.c); objects and lists print as JSON
  ok                  exit 0 when the orca envelope has "ok": true
  satisfied           exit 0 when ok and a "satisfied": true sits anywhere under result
  stages              the send receipt's prompt stages, space separated
  repo-id KEY         id of the orca repo whose remote canonicalKey is KEY
  other-tasks REPO [PATH]...
                      "issue<TAB>path" per Issue number a worktree of another project
                      names in `orca worktree list` (other_tasks, #1948); REPO is this
                      project's Orca repo id, PATHs its git worktrees; exit 1 with the
                      reason on stderr when the list cannot be relied on
  task-file ISSUE REPO DIR
                      whose DIR (~/t<n>) is by the links in its task file: "ours" (REPO's
                      Issue or PR ISSUE), or why it stays (task_file, #1973; no stdin);
                      exit 1 when a file there cannot be read
  contents DIR        the first level of DIR, names and bytes, as one JSON line (contents,
                      #1973; no stdin); exit 1 when DIR cannot be listed
  terminals PATH      "handle agent lastOutputAt" per terminal of the worktree at PATH
  worktrees PREFIX [ISSUE]
                      "path<TAB>branch<TAB>folder<TAB>id" per orca worktree on branch
                      refs/heads/PREFIX*, and with ISSUE also per one whose folder (the
                      path's last part) is task-ISSUE-* (dispatch.sh's name, #1219: the
                      worktree may be on another branch); branch "-" when detached
  task-worktrees [--any]
                      "issue<TAB>branch<TAB>HEAD<TAB>path" per task worktree (task_issue)
                      of `git worktree list --porcelain` on stdin; branch "-" when
                      detached. --any (what deletes: sweep.sh, docker_task_issues) gives
                      a worktree whose folder and branch name two Issues a line for each,
                      and takes a branch task/<n> with no slug
  ci-state SHA        CI state of the target branch: "<state of SHA> <state of the newest run>"
  commit-ci SHA       state of SHA's latest CI run: the highest databaseId, since runs
                      created together (a cancelled duplicate) list in any order (#314)
  board               "itemId projectId fieldId optionId=name,..." of project 1 from the
                      issue query (item "-" and the issue node id last when the issue is
                      not on the board)
  questions NOW       one line per unanswered question (#401) in the open Issues and PRs
                      of the QUESTIONS_QUERY answer, oldest first; NOW is epoch seconds.
                      Lines start with "#"; a line starting with "未查完" says what was
                      not read (more than a page of threads or comments); exit 1 when
                      the answer has no data.repository (a GraphQL error)
  governance LIMIT    #1's body against its comments in the same answer (governance_check,
                      #807): the header lines (the body's size when above LIMIT bytes,
                      "#1 漏同步：N 則" or 未查完), then one indented line per comment
                      missing from the body ("<createdAt> <id> <first line>"); exit 12
                      when one is, 1 when the answer has no data.repository
  questions-query     the GraphQL query whose answer questions reads (no stdin)
  closed-query        the GraphQL query whose answer closed-check reads (no stdin); its
                      $after is the cursor closed-next printed (none for page 1)
  closed-next PAGE    the cursor to read the page after page PAGE of the closed-query
                      answer on stdin with; nothing when there is no next page or PAGE
                      is the last one read (CLOSED_PAGES, #787); exit 3 when the answer
                      has no data.search, 4 when it has a next page but no cursor
  closed-check SINCE WORKTREES BRANCHES [LOGS]
                      the take_over.sh report on the Issues and PRs closed since SINCE
                      (closed_check, #713); stdin is the closed-query answers of the
                      pages read, one JSON document after another (#787); WORKTREES is
                      a file with `git worktree list --porcelain`, BRANCHES one with
                      the local branch names, "" for either when git could not list
                      it; LOGS the data directory's logs/ whose commitments file the
                      AC lines are checked against (#1275; "" or none: not read); exit 3
                      when an answer has no data.search (a GraphQL error), so a Python
                      error (exit 1) is told apart
  utf8 FILE           exit 0 when FILE is non-empty valid UTF-8 (no stdin)
  comment-body FILE   {"body": FILE's text with COORDINATOR_MARK as its last line}, the
                      request comment.sh posts (#440; no stdin); exit 1 when the text is
                      empty without the mark
  start-sessions      the session ids (UUIDs) the 回報：開工 comments of the owner, members
                      and collaborators (author_association) name, one per line,
                      first seen first (#472); stdin is `gh api --paginate` of an Issue's
                      comments (pages of JSON arrays one after another); exit 1 when it
                      is not that
  evidence-sums DIR   exit 0 when DIR/SHA256SUMS has a line and every line's file is in
                      DIR with that sha256 (#1545, no stdin); else exit 1, why on stdout
  evidence-refs ISSUE PR HOME DIR...
                      one "<where><TAB><DIR>/<name>" line per place that names something
                      under a DIR (close_task.sh, #1545; evidence_refs); stdin is
                      NUL-separated name, text pairs: git (git grep -n of the target
                      branch), issue, pr, issue-comments, pr-comments; exit 1, why on
                      stdout, when one cannot be read
  coordinator-row ROW {"body": ...} of the Issue on stdin (gh api repos/<repo>/issues/1)
                      with the one list line under "## 現任統籌" replaced by ROW and
                      every other character as it was (take_over.sh, #534); exit 1 with
                      the reason on stderr when there is no such section, or it holds no
                      list line or more than one
  same-body FILE      exit 0 when the Issue on stdin has the body of FILE ({"body": ...},
                      what coordinator-row printed): the read-back of the edit
  condense MODE SEEN COUNT
                      patrol.sh's parts on stdin (NAME, a unit separator, the text and a
                      record separator each: head, questions, slots, events,
                      commitments), shortened (condense, #1836); MODE full, auto, index
                      or card; SEEN is this session's file of the lines printed before,
                      COUNT its compactions
  due-commitments MORE
                      take_over.sh's commitments (commitments.py list on stdin) without
                      the ones not due yet, which are counted; MORE says where the whole
                      list is (#1836)
  within A B          "yes" when A is B or under B, else "no" (no stdin)
  plain PATH          "yes" when PATH as written is PATH as resolved: no junction, symlink
                      or 8.3 short name on the way (no stdin)
  guard PATH [--residual] [--home H] [--data D]... [--root R]...
                      why close_task.sh must not delete PATH, or nothing (no stdin)
  extra-repos DIR REPO MERGE
                      every .git under DIR (an --extra-dir guard refuses only for having
                      one, #2008): one line each when nothing in them would be lost
                      (extra_repos), "clone<TAB>path<TAB>HEAD" or, of a pytest run that was
                      killed, "pytest_repo<TAB>path"; else exit 1, why on stdout. REPO is
                      the management checkout, MERGE the PR's merge commit (no stdin)
  cbm-result          the answer of one codebase-memory CLI call (stdin: its whole output,
                      log lines and all) as JSON: structuredContent, else the text; exit 1
                      with the reason on stderr when there is no JSON or isError (#704)
  cbm-chunks PROJECT  check_index_coverage arguments, 128 paths a line (stdin: paths)
  cbm-verdict ROOT PROJECT
                      the index verdict of each path (index_verdict) under ROOT, one
                      "verdict<TAB>reason<TAB>freshness<TAB>path" line each; stdin is
                      NUL-terminated parts: the paths, query_graph's File list, then each
                      check_index_coverage answer (cbm-result output). Exit 0 none stale,
                      1 some stale, 2 an answer could not be read (reason on stderr)

Paths given to within and guard are native (on Windows, `cygpath -m` of what bash has).
Each is compared in two forms: as written (absolute, normalised) and as the file system
resolves it (os.path.realpath: junctions and symlinks followed, 8.3 short names
expanded), so neither a link in the middle of a path nor a short name hides a
protected directory (#283 review B1, B2).
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import PurePosixPath


_COMMITMENTS = None


def _workflow_config():
    """workflow_config.py beside this file (the workflow settings, #1433), loaded by path
    as commitments.py is below, and shared through sys.modules with the tools that import
    it by name."""
    module = sys.modules.get("workflow_config")
    if module is None:
        path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "workflow_config.py"
        )
        spec = importlib.util.spec_from_file_location("workflow_config", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        sys.modules["workflow_config"] = module
    return module


WORKFLOW = _workflow_config().require()


def _commitments():
    """commitments.py beside this file (the AC rule of a closed Issue and the commitments
    file, #1275), loaded by path when first needed: the tests load this file by path too,
    sys.path is left as it is, and a sandbox that copies only this file (test_deploy.py,
    test_worker_serve.py) never needs it."""
    global _COMMITMENTS
    if _COMMITMENTS is None:
        path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)), "commitments.py"
        )
        spec = importlib.util.spec_from_file_location("_stock_lab_commitments", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _COMMITMENTS = module
    return _COMMITMENTS


def _load():
    try:
        return json.load(sys.stdin)
    except ValueError:
        return None


def _walk(node, key):
    if isinstance(node, dict):
        for k, v in node.items():
            if k == key:
                yield v
            yield from _walk(v, key)
    elif isinstance(node, list):
        for item in node:
            yield from _walk(item, key)


def _norm(path: str) -> str:
    """Compare Windows and MSYS spellings of one path: c:\\a\\b, C:/a/b and /c/a/b."""
    p = path.replace("\\", "/").rstrip("/")
    if len(p) > 2 and p[0] == "/" and p[2:3] in ("/", "") and p[1].isalpha():
        p = p[1] + ":" + p[2:]
    return str(PurePosixPath(p)).lower()


def _forms(path: str) -> tuple[str, str]:
    """(as written, as resolved), both case-normalised."""
    written = os.path.normcase(os.path.abspath(path))
    return written, os.path.normcase(os.path.realpath(path))


def _inside(a: str, b: str) -> bool:
    """a is b or under b; both from _forms."""
    a, b = (p if p.endswith(os.sep) else p + os.sep for p in (a, b))
    return a.startswith(b)


def _overlaps(a: str, b: str) -> bool:
    return any(_inside(x, y) or _inside(y, x) for x in _forms(a) for y in _forms(b))


def _git_inside(top: str) -> str:
    """The first .git under top, without entering a junction or symlink, or ""."""
    stack = [top]
    while stack:
        try:
            entries = list(os.scandir(stack.pop()))
        except OSError:
            continue
        for entry in entries:
            if entry.name == ".git":
                return entry.path
            if entry.is_junction() or entry.is_symlink():
                continue
            if entry.is_dir(follow_symlinks=False):
                stack.append(entry.path)
    return ""


def guard(
    path: str, residual: bool, home: list[str], data: list[str], roots: list[str]
):
    # Local and absolute only: no UNC or device path (\\server\share, //server/share,
    # \\?\…, \\.\…), nothing drive- or directory-relative (#283 review M1).
    local = (
        re.match(r"[A-Za-z]:[\\/]", path) if os.name == "nt" else path.startswith("/")
    )
    if not local or path.startswith(("\\", "//")):
        return "不是本機的絕對路徑（UNC、裝置路徑或相對路徑），請改用 C:/… 或 /… 的實際路徑"
    written, real = _forms(path)
    if written != real:
        return f"經過 junction／symlink 或用了短檔名（實際位置 {real}），請改用實際路徑"
    if WORKFLOW["data_dir_name"] in written.replace("\\", "/").split("/"):
        return f"在 {WORKFLOW['data_dir_name']} 之下"
    for d in data:
        if _overlaps(path, d):
            return f"是資料目錄或與它重疊（{d}）"
    if os.path.dirname(written) == written:
        return "是根目錄或磁碟根目錄"
    for h in home:
        if any(_inside(x, y) for x in _forms(h) for y in _forms(path)):
            return "是 $HOME 或它的上層"
    for r in roots:
        if _overlaps(path, r):
            return f"是 git checkout 或與它重疊（{r}）"
    if residual:
        return ""
    d = real
    while True:
        if os.path.lexists(os.path.join(d, ".git")):
            return f"位於 git repo 之內（{d}）"
        parent = os.path.dirname(d)
        if parent == d:
            break
        d = parent
    # The path names the repo to look at: a fake one a failed pytest run left in its
    # basetemp is cleared by the next green run on that basetemp (#290).
    found = _git_inside(real) if os.path.isdir(real) else ""
    if found:
        return f"裡面有 .git（{found}）"
    return ""


class RepoKept(Exception):
    """A repository under an --extra-dir stays; str() names it and the check (#2008)."""


def _repo_git(path: str, what: str, *args: str, ok=(0,), quiet=False):
    """Run git for the checks below; a run that cannot be relied on is RepoKept. With
    QUIET anything on stderr counts too: for-each-ref exits 0 past a broken ref."""
    # GIT_DIR and the like of the caller would point git at another repository.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(LC_ALL="C", GIT_NO_REPLACE_OBJECTS="1")
    try:
        run = subprocess.run(
            ["git", "--no-optional-locks", "-c", "core.fsmonitor=false", *args],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise RepoKept(f"{path}：讀不到{what}（{error}）") from None
    if run.returncode not in ok or (quiet and run.stderr.strip()):
        why = one_line(run.stderr, 200) or f"git exit {run.returncode}"
        raise RepoKept(f"{path}：讀不到{what}（{why}）")
    return run


def _git_dirs(top: str):
    """Every .git under TOP (DirEntry), not entering them, a junction or a symlink. Unlike
    _git_inside, a directory that cannot be read is an error: it may hide one."""
    stack = [top]
    while stack:
        here = stack.pop()
        try:
            entries = sorted(os.scandir(here), key=lambda e: e.name, reverse=True)
        except OSError as error:
            raise RepoKept(f"{here}：讀不到目錄（{error.strerror}）") from None
        for entry in entries:
            if entry.name == ".git":
                yield entry
            elif entry.is_dir(follow_symlinks=False) and not entry.is_junction():
                stack.append(entry.path)


def clone_head(entry: os.DirEntry, repo: str, merge: str) -> str:
    """The HEAD of the clone whose .git is ENTRY when deleting it loses nothing: no
    uncommitted, untracked or ignored file, no stash, HEAD and every ref but
    refs/remotes in origin/master of REPO or in MERGE. A tag REPO has
    too, the same object, passes as it is: v1.0 is not in master. Else RepoKept."""
    path = entry.path
    if entry.is_symlink() or entry.is_junction():
        raise RepoKept(f"{path}：.git 是連結，不是 clone")
    if not entry.is_dir(follow_symlinks=False):
        raise RepoKept(f"{path}：.git 是檔案（worktree 或 submodule），不是 clone")
    # Another worktree's commits, or a submodule's, live in this .git.
    for name, what in (("worktrees", "別的 worktree"), ("modules", "submodule")):
        inner = os.path.join(path, name)
        try:
            used = os.path.lexists(inner) and bool(os.listdir(inner))
        except OSError as error:
            raise RepoKept(f"{path}：讀不到 {name}（{error.strerror}）") from None
        if used:
            raise RepoKept(f"{path}：有{what}（{inner}）")
    # Both given: a core.worktree in its config would have git look at another directory.
    # Run from the top: ls-files lists only what is under the current directory.
    top = os.path.dirname(path)
    at = ("-C", top, "--git-dir", path, "--work-tree", top)
    head = _repo_git(
        path, " HEAD", *at, "rev-parse", "--verify", "HEAD^{commit}"
    ).stdout.strip()
    status = _repo_git(
        path,
        "工作樹狀態",
        *at,
        *("-c", "core.fileMode=true", "-c", "core.ignoreStat=false"),
        *("status", "--porcelain=v1", "-z", "--untracked-files=all"),
        *("--ignored=traditional", "--ignore-submodules=none"),
    ).stdout.split("\0")
    for mark, what in (
        ("", "未 commit 的改動"),
        ("??", "未追蹤的檔"),
        ("!!", "被忽略的檔"),
    ):
        found = [
            line[3:]
            for line in status
            if line and (line[:2] == mark if mark else line[:2] not in ("??", "!!"))
        ]
        if found:
            raise RepoKept(f"{path}：有{what}（{one_line(found[0])}）")
    # status says nothing of a file marked assume-unchanged or skip-worktree.
    for line in _repo_git(path, " index", *at, "ls-files", "-v", "-z").stdout.split(
        "\0"
    ):
        if line and line[0] != "H":
            raise RepoKept(
                f"{path}：有 git status 不看的檔（assume-unchanged 或 skip-worktree："
                f"{one_line(line[2:])}）"
            )
    refs = _repo_git(
        path,
        " refs",
        *at,
        *("for-each-ref", "--format=%(objectname) %(*objectname) %(refname)"),
        quiet=True,
    ).stdout
    tags = _repo_git(
        path,
        "管理 checkout 的 tag",
        *("-C", repo, "for-each-ref", "--format=%(objectname) %(refname)", "refs/tags"),
        quiet=True,
    ).stdout.splitlines()
    tips = [(head, "HEAD")]
    for line in refs.splitlines():
        sha, peeled, name = line.split(" ", 2)
        if name == "refs/stash":
            raise RepoKept(f"{path}：有 stash")
        if name.startswith("refs/remotes/") or (
            name.startswith("refs/tags/") and f"{sha} {name}" in tags
        ):
            continue
        # An annotated tag as the commit it names: REPO does not have the tag object.
        tips.append((peeled or sha, name))
    for sha, name in tips:
        # 1: not an ancestor; 128: REPO does not have the commit at all. Neither passes.
        if not any(
            _repo_git(
                path,
                f" {name} 在不在 master",
                *("-C", repo, "merge-base", "--is-ancestor", sha, target),
                ok=(0, 1, 128),
            ).returncode
            == 0
            for target in ("refs/remotes/origin/master", merge)
        ):
            raise RepoKept(
                f"{path}：{name}（{sha[:9]}）不在 origin/master，也不在 PR 的 merge commit"
            )
    return head


# The marker backend/tests/conftest.py keeps in the basetemp of a running session (_MARKER
# and a uuid4 hex, #422); only a run that was killed leaves it, with the repository of the
# test it was in. test_close_task.py fails when the two no longer agree.
PYTEST_MARKER = re.compile(r"\.pytest-run-[0-9a-f]{32}")
# What pytest names a tmp_path: the test's name, other characters as _, and a number.
PYTEST_TMP_PATH = re.compile(r"test\w*\d")


def _lock_free(path: str) -> bool:
    """Nobody holds the marker at PATH, locked as conftest.py's _hold does. A session in a
    container may hold one this host does not see."""
    fd = os.open(path, os.O_RDWR)
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl

            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return False
    finally:
        os.close(fd)
    return True


def _pytest_basetemp(path: str, top: str) -> tuple[str, list[str]]:
    """The nearest basetemp, TOP or under it, in whose test directory the .git at PATH is,
    and the markers of every one (a test may run pytest itself); "" when there is none."""
    nearest, markers = "", []
    child = os.path.dirname(path)
    while _inside(os.path.dirname(child), top):
        here, name = os.path.split(child)
        if PYTEST_TMP_PATH.fullmatch(name):
            found = [
                entry.path
                for entry in os.scandir(here)
                if PYTEST_MARKER.fullmatch(entry.name)
                and entry.is_file(follow_symlinks=False)
                and entry.stat().st_size == 0
            ]
            if found:
                nearest, markers = nearest or here, markers + found
        child = here
    return nearest, markers


def _network_remote(path: str) -> bool:
    """The .git directory PATH has a remote that is not a local path: somebody's clone."""
    config = os.path.join(path, "config")
    if not os.path.lexists(config):
        return False
    urls = _repo_git(
        path,
        " config",
        *("config", "--file", config, "--includes", "-z"),
        *("--get-regexp", r"^remote\..*\.(url|pushurl)$"),
        ok=(0, 1),
    ).stdout
    local = re.compile(r"file://|[A-Za-z]:[\\/]|[^:]*$|[./]")
    return any(
        not local.match(item.partition("\n")[2]) for item in urls.split("\0") if item
    )


def pytest_repo(entry: os.DirEntry, top: str) -> bool:
    """ENTRY, a .git, is of a test whose pytest run was killed (decision 8274357725, its
    five conditions). False sends it to the clone's checks; RepoKept stops the close."""
    path = entry.path
    try:
        basetemp, markers = _pytest_basetemp(path, top)
        if not basetemp:
            return False
        for marker in markers:
            if not _lock_free(marker):
                raise RepoKept(f"{path}：pytest 還在跑（{marker} 鎖著）")
        if entry.is_symlink() or entry.is_junction():
            raise RepoKept(f"{path}：.git 是連結")
        if entry.is_dir(follow_symlinks=False):
            return not _network_remote(path)
        with open(path, encoding="utf-8") as stream:
            found = re.fullmatch(r"gitdir: ([^\n]+)\n?", stream.read(4096))
        if not found:
            raise RepoKept(f"{path}：讀不懂 .git 檔")
        target = os.path.join(os.path.dirname(path), found[1])
        try:
            os.stat(target)
        except (FileNotFoundError, NotADirectoryError):
            return True
        if not _inside(os.path.realpath(target), os.path.realpath(basetemp)):
            raise RepoKept(f"{path}：.git 檔指到 pytest 暫存以外（{target}）")
        return True
    except (OSError, ValueError) as error:
        raise RepoKept(f"{path}：讀不到 pytest 暫存的狀態（{error}）") from None


def extra_repos(top: str, repo: str, merge: str) -> list[str]:
    """One line per .git under TOP, all of them fit to go; else RepoKept (#2008)."""
    lines = []
    for entry in _git_dirs(top):
        where = os.path.dirname(entry.path)
        if pytest_repo(entry, top):
            lines.append(f"pytest_repo\t{where}")
        else:
            lines.append(f"clone\t{where}\t{clone_head(entry, repo, merge)}")
    return lines


def _guard_args(args: list[str]) -> int:
    path, residual, lists = args[0], False, {"--home": [], "--data": [], "--root": []}
    rest = iter(args[1:])
    for flag in rest:
        if flag == "--residual":
            residual = True
        else:
            lists[flag].append(next(rest))
    print(guard(path, residual, lists["--home"], lists["--data"], lists["--root"]))
    return 0


def get(doc, path: str):
    node = doc
    for part in path.split("."):
        if isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        elif isinstance(node, dict) and part in node:
            node = node[part]
        else:
            return None
    return node


def _print_value(value) -> int:
    if value is None:
        return 1
    if isinstance(value, bool):
        print("true" if value else "false")
    elif isinstance(value, (dict, list)):
        print(json.dumps(value, ensure_ascii=False))
    else:
        print(value)
    return 0


def one_line(text: str, width: int = 80) -> str:
    line = " ".join((text or "").split())
    return line if len(line) <= width else line[: width - 1] + "…"


# The last line of every comment the coordinator posts (comment.sh, #440): an HTML comment,
# so GitHub does not show it. The event monitor queues such a comment without waking the
# coordinator. Every session uses the same GitHub account, so the author tells nothing; a
# comment without this line (an engineer's, the user's) wakes as before. It goes last
# because the comment type (提問：, 決定：, ...) is read from the first line.
COORDINATOR_MARK = WORKFLOW["coordinator_mark"]


def coordinator_comment(body) -> bool:
    lines = (body or "").rstrip().splitlines()
    return bool(lines) and lines[-1].strip() == COORDINATOR_MARK


def without_mark(body) -> str:
    """The body as the reader sees it: the mark line taken off."""
    if not coordinator_comment(body):
        return body or ""
    return body.rstrip().rsplit(COORDINATOR_MARK, 1)[0].rstrip()


def marked_body(text: str) -> str:
    text = text.lstrip("\ufeff").rstrip()
    return text if coordinator_comment(text) else f"{text}\n\n{COORDINATOR_MARK}"


# The section of the governance Issue #1 that names the coordinator (docs/COORDINATOR.md):
# its heading and one list line under it, which take_over.sh replaces (#534).
COORDINATOR_HEADING = "## 現任統籌"


def replace_coordinator_row(body: str, row: str) -> str:
    """BODY with the one list line under COORDINATOR_HEADING replaced by ROW.

    Lines are split with their endings kept (CRLF, LF or none on the last one), so every
    other byte, the replaced line's own ending included, stays as it was. Raises
    ValueError with the reason when the section is missing, holds no list line or more
    than one (nothing is guessed).
    """
    if "\n" in row or "\r" in row or not row.startswith("- "):
        raise ValueError("新的一列要以 '- ' 開頭、只有一行")
    # Not str.splitlines: it also splits at form feed, NEL, LINE SEPARATOR (U+2028) and the like, which a
    # list line may hold.
    lines = re.findall(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+\Z", body)
    if "".join(lines) != body:
        raise ValueError("#1 本文分行後接不回原文")
    heads = [i for i, ln in enumerate(lines) if ln.rstrip() == COORDINATOR_HEADING]
    if len(heads) != 1:
        raise ValueError(
            f"#1 本文的「{COORDINATOR_HEADING}」標題有 {len(heads)} 個，要剛好 1 個"
        )
    rows = []
    for i in range(heads[0] + 1, len(lines)):
        if lines[i].startswith("#"):
            break
        if lines[i].startswith("- "):
            rows.append(i)
    if len(rows) != 1:
        raise ValueError(
            f"「{COORDINATOR_HEADING}」底下有 {len(rows)} 列清單，要剛好 1 列"
        )
    line = lines[rows[0]]
    content = line.rstrip("\r\n")
    lines[rows[0]] = row + line[len(content) :]
    return "".join(lines)


# A check's workflow run (detailsUrl) and the merge gate: CI's required check
# (docs/WORKFLOW.md, 欄位與唯一來源); event_queue imports both.
RUN_ID = re.compile(r"/actions/runs/(\d+)/")
GATE = "required"


def latest_checks(rollup) -> list[dict]:
    """The newest run of each check in a statusCheckRollup."""
    # A newer run of the same check replaces the older one (a cancelled run or an
    # earlier failure of a re-run job must not decide the state, #286). A check
    # with no time yet is queued, so it counts as the newest; gh --json prints a
    # missing time as the zero time 0001-01-01T00:00:00Z, not null.
    latest: dict = {}
    for i, c in enumerate(rollup or []):
        key = (c.get("workflowName"), c.get("name") or c.get("context") or i)
        times = [c.get(k) for k in ("startedAt", "completedAt", "createdAt")]
        when = next((t for t in times if t and not t.startswith("0001-")), "~")
        if key not in latest or when >= latest[key][0]:
            latest[key] = (when, c)
    return [c for _, c in latest.values()]


def run_id(check: dict) -> int | None:
    """The workflow run id in a check's detailsUrl, or None (a status context)."""
    m = RUN_ID.search(check.get("detailsUrl") or "")
    return int(m.group(1)) if m else None


def run_gate(rollup, run: int) -> dict | None:
    """The GATE check of run `run`, the newest by latest_checks (a re-run of GATE in the
    same run replaces the earlier one), or None while the run lists none. ci_result,
    check_state and slots.ci_red read the same one (#843 review 7010099051)."""
    gates = [c for c in rollup or [] if run_id(c) == run and c.get("name") == GATE]
    return next(iter(latest_checks(gates)), None)


def cancelled_run(rollup, run: int) -> bool:
    """A job of run `run` ended CANCELLED (its newest check by latest_checks, so a
    re-run job replaces its cancelled attempt). That is the run concurrency cancelled:
    its GATE still runs (always()) and passes, handing the result to the run kept
    (ci.yml `required`, #421), so its GATE=SUCCESS is no CI result (PR #842,
    2026-11-19, #843); cancelled once only GATE was left, GATE itself is CANCELLED. The
    rollup has no workflow-run conclusion, and every job of a run cancelled early but
    GATE ends CANCELLED, so the jobs tell. A job past its timeout-minutes is CANCELLED
    too (run 40374422949's verify, 2026-10-26), so a timed-out run looks cancelled."""
    return any(
        (c.get("conclusion") or "").upper() == "CANCELLED"
        for c in latest_checks([c for c in rollup or [] if run_id(c) == run])
    )


def _failed_gate(rollup, run: int) -> bool:
    """Run `run`'s GATE ended other than SUCCESS or CANCELLED (FAILURE, TIMED_OUT…)."""
    gate = run_gate(rollup, run) or {}
    return (gate.get("conclusion") or "").upper() not in ("", "SUCCESS", "CANCELLED")


def newest_ci_run(rollup) -> tuple[str, int] | None:
    """(workflow name, run id) of the newest run of the gate's workflow, or None.

    The gate's workflow is the one of the newest GATE check; its newest run is the
    highest run id among that workflow's runs that are not cancelled (cancelled_run),
    whether or not that run lists GATE yet. Ids do not order runs created the same
    second: on PR #432 and PR #842 the higher id was the one concurrency cancelled, the
    lower one went on (#843). With every run cancelled (a timed-out job is CANCELLED as
    well), the highest id of those whose GATE failed, so the CI event names the run that
    failed rather than the one cancelled for it; with none failed, the highest id. A run
    cancelled by a newer one leaves failed jobs behind, and the newer run lists a job
    only once it is queued (PR #328, 2026-10-28; PR #735 and #737, 2026-11-15).
    event_queue.ci_result, check_state and slots.ci_red all read the run from here
    (#740, #817)."""
    runs = [(r, c) for c in rollup or [] if (r := run_id(c)) is not None]
    gates = [(r, c) for r, c in runs if c.get("name") == GATE]
    if not gates:
        return None
    workflow = max(gates, key=lambda g: g[0])[1].get("workflowName")
    ids = {r for r, c in runs if c.get("workflowName") == workflow}
    kept = {r for r in ids if not cancelled_run(rollup, r)}
    failed = {r for r in ids if _failed_gate(rollup, r)}
    return workflow, max(kept or failed or ids)


def check_state(rollup) -> str:
    """ci= of the PR line: only the newest run of the gate's workflow (newest_ci_run)
    counts for that workflow's checks; other checks by latest_checks (#740)."""
    newest = newest_ci_run(rollup)
    if newest is not None:
        workflow, run = newest
        rollup = [
            c for c in rollup if c.get("workflowName") != workflow or run_id(c) == run
        ]
    states = [
        (c.get("conclusion") or c.get("state") or c.get("status") or "").upper()
        for c in latest_checks(rollup)
    ]
    if not states:
        return "none"
    if any(s in ("FAILURE", "ERROR", "CANCELLED", "TIMED_OUT") for s in states):
        return "failure"
    if any(s in ("", "PENDING", "QUEUED", "IN_PROGRESS", "EXPECTED") for s in states):
        return "pending"
    return "success"


def pr_line(pr: dict) -> str:
    """One line per open PR: CI state of the newest runs, mergeStateStatus, labels."""
    labels = ",".join(lb["name"] for lb in pr.get("labels") or [])
    draft = " draft" if pr.get("isDraft") else ""
    return (
        f"PR #{pr['number']} ci={check_state(pr.get('statusCheckRollup'))}"
        f" merge={pr.get('mergeStateStatus') or '?'}{draft}"
        f" labels={labels or '-'} {one_line(pr.get('title', ''), 50)}"
    )


def _run_state(run) -> str:
    if run is None:
        return "missing"
    if run.get("status") != "completed":
        return "pending"
    return run.get("conclusion") or "unknown"


# The fields unanswered_questions reads of each thread; slots.py (#727) builds its query
# from this too, so a field added here reaches the query patrol.sh sends. The title, body
# and milestone are for overview.py (patrol.sh --overview, #804), read in the same call.
THREAD_FIELDS = (
    "number state comments(last:{n}){{totalCount nodes{{url createdAt body}}}}"
    " title body milestone{{title}}"
)
_THREAD = "nodes{{" + THREAD_FIELDS + "}}"
# One gh call reads every open Issue and PR with its latest comments (patrol.sh). Issues
# and PRs share the number space, so "#<number>" names either.
PAGE = 100
# The governance Issue's body, for governance_check (#807): an alias read once, so the
# body of no other thread is asked for. Its comments are the ones in the issues list.
GOVERNANCE_ISSUE = WORKFLOW["governance_issue"]
GOVERNANCE_FIELDS = f"governance:issue(number:{GOVERNANCE_ISSUE}){{body}}"
QUESTIONS_QUERY = (
    "query OpenQuestions($owner:String!,$name:String!){"
    "repository(owner:$owner,name:$name){"
    f"{GOVERNANCE_FIELDS} "
    f"issues(states:OPEN,first:{PAGE}){{totalCount {_THREAD.format(n=PAGE)}}}"
    f"pullRequests(states:OPEN,first:{PAGE}){{totalCount {_THREAD.format(n=PAGE)}}}"
    "}}"
)
# docs/WORKFLOW.md 留言類型: the type is how the first line starts (blank lines,
# spaces and a BOM before it are fine; bold or a quote is not the type). A comment is
# known by the id in its url, the same #issuecomment-<id> a 決定 links to, so no
# GraphQL database id is read (GitHub deprecates databaseId for fullDatabaseId).
_QUESTION = re.compile(r"\s*提問[：:]")
_DECISION = re.compile(r"\s*決定[：:]")
_COMMENT_LINK = re.compile(r"issuecomment-(\d+)")
# The governance Issue keeps its own comment style (待使用者, decision records) and has
# more than a page of comments, so it is neither read nor reported as not read
# (GOVERNANCE_ISSUE, above).


def _type(body: str, pattern: re.Pattern) -> bool:
    return bool(pattern.match((body or "").lstrip("\ufeff")))


def _epoch(stamp: str) -> int | None:
    try:
        when = datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        return None
    return int(when.replace(tzinfo=timezone.utc).timestamp())


def _elapsed(seconds: int) -> str:
    minutes = max(seconds, 0) // 60
    days, minutes = divmod(minutes, 24 * 60)
    hours, minutes = divmod(minutes, 60)
    if days:
        return f"{days} 天 {hours} 小時"
    if hours:
        return f"{hours} 小時 {minutes} 分"
    return f"{minutes} 分"


def unanswered_questions(doc, now: int) -> list[str]:
    """Each 提問 comment with no 決定 comment linking to it (its #issuecomment-<id>).

    A 決定 on any open Issue or PR counts, so a question in the Issue may be answered in
    its PR. Closed Issues, closed or merged PRs and the governance Issue are left out.
    """
    repo = get(doc, "data.repository") or {}
    lines, notes, questions, answered = [], [], [], set()
    for kind, label in (("issues", "Issue"), ("pullRequests", "PR")):
        connection = repo.get(kind) or {}
        threads = connection.get("nodes") or []
        if (connection.get("totalCount") or 0) > len(threads):
            notes.append(
                f"未查完：open {label} {connection['totalCount']} 個，只讀了 {len(threads)} 個"
            )
        for thread in threads:
            if thread.get("state") != "OPEN" or (
                kind == "issues" and thread.get("number") == GOVERNANCE_ISSUE
            ):
                continue
            comments = thread.get("comments") or {}
            nodes = comments.get("nodes") or []
            if (comments.get("totalCount") or 0) > len(nodes):
                notes.append(
                    f"未查完：#{thread['number']} 有 {comments['totalCount']} 則留言，"
                    f"只讀了最新 {len(nodes)} 則"
                )
            for c in nodes:
                body = c.get("body") or ""
                if _type(body, _DECISION):
                    answered.update(_COMMENT_LINK.findall(body))
                elif _type(body, _QUESTION):
                    questions.append((thread["number"], c))
    for number, c in sorted(questions, key=lambda q: q[1].get("createdAt") or ""):
        if set(_COMMENT_LINK.findall(c.get("url") or "")) & answered:
            continue
        created = _epoch(c.get("createdAt"))
        age = _elapsed(now - created) if created is not None else "時間不明"
        lines.append(f"#{number} 經過 {age} {c.get('url', '')}")
    return lines + notes


# --- #1's body against its comments (patrol.sh, #807; COORDINATOR_REFERENCE.md 決策落地的比對)
# The body indexes the decisions still in force, each with the id of its comment
# (…issuecomment-<id> or the bare id). A comment that should be there: its first line is
# a 決定 (also 決定（補充…）) or a 統籌承諾, or it has no coordinator mark (the user, a
# cloud session relaying the user). Left out, unmarked as they are: the scripts' own
# comments (monitor's 請開統籌 and 統籌停在確認框, the watchdog's, deploy.sh's: each says
# "`tools/ops/<script>` 自動留言") and the types that are no decision (部署：, 回報：統籌
# session 更換, 回報：開工, 回報：收到).
_SYNCED = re.compile(r"\s*(?:決定[：:（(]|統籌承諾[：:])")
_NOT_DECISIONS = re.compile(
    r"\s*(?:部署[：:]|回報[：:]\s*(?:統籌 ?session 更換|開工|收到))"
)
_SCRIPT_COMMENT = re.compile(r"`tools/ops/[\w.]+` 自動留言")
# An id in the body: in a comment link, or bare ([6911025182]) when 6 digits or more, so a
# date or a PR number is not taken for one.
_BODY_ID = re.compile(r"(?<!\d)(\d{6,})(?!\d)")
# The archive line (#794 AC-1, PR #810 review 6912088904): the one line of the body that
# starts with 歸檔：, holding one link to a #1 comment, the earlier body. Every comment up
# to it is covered; comment ids grow with time, so "up to" is an id at most the archive's
# (true as well of a comment not among those read).
_ARCHIVE_LINE = re.compile(r"\s*歸檔[：:]")
_ARCHIVE_LINK = re.compile(rf"/issues/{GOVERNANCE_ISSUE}#issuecomment-(\d+)")
# A one-off 決定 or 統籌承諾 of the coordinator (a merge agreed, a check done) says so on a
# line of its own: 本文：不同步（<why>）. A comment such a covered one names (回覆 [id]) is
# covered too, one level down: the user's 同意 it answers.
_NOT_SYNCED = re.compile(r"^\s*本文[：:]\s*不同步", re.MULTILINE)
# patrol.sh's exit when a comment is missing (after the handoff's 10 and the slots' 11).
GOVERNANCE_EXIT = 12


def _ids(text: str) -> set[str]:
    return set(_BODY_ID.findall(text)) | set(_COMMENT_LINK.findall(text))


def _archive(body: str) -> tuple[int | None, str | None]:
    """(the archive comment's id or None, why it cannot be told or None)."""
    lines = [ln for ln in body.splitlines() if _ARCHIVE_LINE.match(ln)]
    if not lines:
        return None, None
    if len(lines) > 1:
        return None, f"歸檔：開頭的行有 {len(lines)} 行"
    links = _ARCHIVE_LINK.findall(lines[0])
    if len(set(links)) != 1:
        return None, (
            f"歸檔行有 {len(set(links))} 個 #1 留言連結"
            if links
            else "歸檔行沒有 #1 留言連結"
        )
    return int(links[0]), None


def governance_check(doc, limit: int) -> tuple[list[str], list[str]]:
    """(header lines, one line per comment missing from #1's body).

    The header says the body's size when above LIMIT bytes, and how many comments are
    missing, or 未查完 with why when the body, #1's comments or the archive line could not
    be read: then no comment is listed, never 0 taken for an answer.
    """
    repo = get(doc, "data.repository") or {}
    body = (repo.get("governance") or {}).get("body")
    thread = next(
        (
            t
            for t in (repo.get("issues") or {}).get("nodes") or []
            if t.get("number") == GOVERNANCE_ISSUE
        ),
        None,
    )
    if not isinstance(body, str):
        return ["#1 漏同步：未查完（沒讀到 #1 本文）"], []
    header = []
    size = len(body.encode("utf-8"))
    if size > limit:
        header.append(
            f"#1 本文 {size:,} 位元組（{size / 1024:.1f} KB），超過上限 {limit:,}"
        )
    comments = (thread or {}).get("comments")
    nodes = comments.get("nodes") if isinstance(comments, dict) else None
    if not isinstance(nodes, list):
        return header + ["#1 漏同步：未查完（沒讀到 #1 的留言）"], []
    archive, why = _archive(body)
    if why:
        return header + [f"#1 漏同步：未查完（{why}）"], []
    in_body = _ids(body)

    def comment_id(c: dict) -> str:
        return (_COMMENT_LINK.findall(c.get("url") or "") or [""])[0]

    def covered(cid: str) -> bool:
        return cid in in_body or (archive is not None and int(cid) <= archive)

    candidates, covering = [], set()
    for c in nodes:
        if not isinstance(c, dict):
            continue
        text = (c.get("body") or "").lstrip("\ufeff")
        cid = comment_id(c)
        if not cid:
            continue
        marked = coordinator_comment(text)
        if marked and (covered(cid) or _NOT_SYNCED.search(text)):
            covering |= _ids(without_mark(text)) - {cid}
        if not marked:
            if _SCRIPT_COMMENT.search(text) or _NOT_DECISIONS.match(text):
                continue
        elif not _SYNCED.match(text) or _NOT_SYNCED.search(text):
            continue
        candidates.append((c, cid, text))
    missing = []
    for c, cid, text in candidates:
        if covered(cid) or cid in covering:
            continue
        first = next((ln for ln in without_mark(text).splitlines() if ln.strip()), "")
        missing.append((c.get("createdAt") or "", cid, one_line(first, 60)))
    missing.sort()
    header.append(
        f"#1 漏同步：{len(missing)} 則（最近 {len(nodes)} 則留言裡，id 不在本文"
        f"{f'、也不早於歸檔留言 {archive}' if archive is not None else ''}）"
    )
    return header, [f"{at} {cid} {first}" for at, cid, first in missing]


# --- closed Issues and merged PRs of the last 48 hours (take_over.sh closed, #713) -----
# One search reads both (a merged PR is closed too); an Issue's PRs come with it, so a PR
# merged before the window is checked as well. The search is read CLOSED_PAGES pages
# deep, page after page by its cursor (#787); nested lists one page deep. A longer one is
# reported as not read, never taken as complete.
CLOSED_PAGE = 100
CLOSED_PAGES = 3
_CLOSED_LINKS = 10
_PR_FIELDS = (
    "number state merged headRefName baseRefName mergeCommit{oid "
    "checkSuites(first:20){totalCount nodes{status conclusion "
    "workflowRun{databaseId event workflow{name}}}}}"
)
CLOSED_QUERY = (
    "query ClosedRecently($q:String!,$after:String){"
    f"search(query:$q,type:ISSUE,first:{CLOSED_PAGE},after:$after){{issueCount "
    "pageInfo{hasNextPage endCursor} nodes{__typename "
    "... on Issue{number stateReason body "
    f"closedByPullRequestsReferences(first:{_CLOSED_LINKS},includeClosedPrs:true)"
    f"{{totalCount nodes{{{_PR_FIELDS}}}}}}}"
    f"... on PullRequest{{{_PR_FIELDS}}}"
    "}}}"
)
# The CI close_task.sh waits for: the CI workflow's push run on the merge commit.
CI_WORKFLOW = "CI"
# Not planned or a duplicate: the PRs linked to it may all be closed unmerged.
_DROPPED = frozenset({"NOT_PLANNED", "DUPLICATE"})


def merge_ci(pr: dict) -> str:
    """The merge commit's newest push run of the CI workflow (highest databaseId), in the
    words of commit-ci (_run_state): success, failure (or another conclusion), pending,
    missing; or unread when it is not among the suites read and there are more."""
    suites = get(pr, "mergeCommit.checkSuites") or {}
    nodes = [s for s in suites.get("nodes") or [] if isinstance(s, dict)]
    runs = [
        {
            "status": (s.get("status") or "").lower(),
            "conclusion": (s.get("conclusion") or "").lower() or None,
            "databaseId": get(s, "workflowRun.databaseId") or 0,
        }
        for s in nodes
        if get(s, "workflowRun.event") == "push"
        and get(s, "workflowRun.workflow.name") == CI_WORKFLOW
    ]
    if not runs and (suites.get("totalCount") or 0) > len(nodes):
        return "unread"
    return _run_state(max(runs, key=lambda r: r["databaseId"], default=None))


def closed_next(doc, page: int) -> str | None:
    """The cursor take_over.sh reads page PAGE + 1 with: "" when there is no next page or
    PAGE is the last one read (CLOSED_PAGES), None when there is one without a cursor."""
    info = get(doc, "data.search.pageInfo") or {}
    if not info.get("hasNextPage") or page >= CLOSED_PAGES:
        return ""
    return info.get("endCursor") or None


def closed_pages(docs: list) -> dict:
    """The closed-query answers of the pages read as one answer: their nodes in order,
    each Issue or PR once (one closed while the pages were read moves the others along),
    the largest issueCount, and the last page's pageInfo."""
    nodes, seen, total, info = [], set(), 0, {}
    for doc in docs:
        search = get(doc, "data.search") or {}
        total = max(total, search.get("issueCount") or 0)
        info = search.get("pageInfo") or {}
        for node in search.get("nodes") or []:
            if isinstance(node, dict):
                key = (node.get("__typename"), node.get("number"))
                if key in seen:
                    continue
                seen.add(key)
            nodes.append(node)
    return {"data": {"search": {"issueCount": total, "pageInfo": info, "nodes": nodes}}}


# Any case: Orca on Windows may list a path in another case than it was made in.
_TASK_FOLDER = re.compile(r"task-(\d+)-", re.IGNORECASE)
_TASK_BRANCH = re.compile(r"(?:refs/heads/)?task/(\d+)-")
# A branch with no slug too: only for what deletes (task_issues), which may only keep more.
_TASK_BRANCH_BARE = re.compile(r"(?:refs/heads/)?task/(\d+)(?:-|$)")


def folder_name(path: str | None) -> str:
    """The last part of a worktree's path, either slash."""
    return (path or "").replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]


def task_issue(path: str | None, branch: str | None) -> int | None:
    """The Issue a worktree belongs to, or None: the one rule for the slots, the overview,
    the monitor's events and the engineer terminals (#1799; turn_hook.cjs taskOf is its
    copy in JavaScript). Its folder is task-<n>-*
    (dispatch.sh's name, whatever branch it is on now, detached too; close_task.sh reads
    it as well, #1219), else its branch is task/<n>-*. When the two name different Issues
    the folder decides."""
    match = _TASK_FOLDER.match(folder_name(path)) or _TASK_BRANCH.match(branch or "")
    return int(match.group(1)) if match else None


# As a folder of another project may be named, no slug needed: other_tasks alone, which may
# only keep more (#1948).
_TASK_FOLDER_BARE = re.compile(r"task-(\d+)(?:-|$)", re.IGNORECASE)


def task_issues(path: str | None, branch: str | None) -> list[int]:
    """Every Issue the folder, then the branch (task/<n> with no slug too), names: what
    deletes a task's things keeps them while a worktree names it either way."""
    found = (
        _TASK_FOLDER.match(folder_name(path)),
        _TASK_BRANCH_BARE.match(branch or ""),
    )
    return list(dict.fromkeys(int(m.group(1)) for m in found if m))


def orca_repo_id(doc, key: str) -> str | None:
    """The id of the repo whose remote canonicalKey is KEY in `orca repo list`."""
    for repo in get(doc, "result.repos") or []:
        if (repo.get("gitRemoteIdentity") or {}).get("canonicalKey") == key:
            return repo["id"]
    return None


def row_repo(row: dict) -> str:
    """The Orca repo id of a worktree or terminal row, "" when it names none: repoId, else
    what comes before "::" in worktreeId (a terminal) or id (a worktree)."""
    if isinstance(row.get("repoId"), str) and row["repoId"]:
        return row["repoId"]
    for key in ("worktreeId", "id"):
        repo, sep, _ = str(row.get(key) or "").partition("::")
        if sep:
            return repo
    return ""


def own_rows(rows: list, repo: str) -> list[dict]:
    """The worktree or terminal ROWS of the Orca repo REPO (#1948): Orca lists every
    project's, and another one may name its worktrees task-<n>-* too. A row that names no
    repo stays, as before #1948: to lose an engineer's event is worse than one too many."""
    return [r for r in rows if isinstance(r, dict) and row_repo(r) in ("", repo)]


def other_tasks(doc, repo: str, own_paths: list[str]) -> dict[int, str]:
    """{Issue number: path} the worktrees of other projects name (task_issues, and a folder task-<n> with no slug) in an
    `orca worktree list` answer: what is named t<n> or task-<n> may be theirs, and stays
    (#1948). A row that names no repo is this project's only when its path is one of
    OWN_PATHS (`git worktree list`). ValueError when the list is not whole (not ok, cut
    short, this host left out) or has no worktree of this project: Orca always has one."""
    rows = get(doc, "result.worktrees")
    if get(doc, "ok") is not True or not isinstance(rows, list):
        raise ValueError("orca worktree list 失敗")
    if get(doc, "result.truncated") is True:
        raise ValueError("orca worktree list 沒有列完（truncated）")
    if "local" in (get(doc, "result.hostScope.omittedHostIds") or []):
        raise ValueError("orca worktree list 沒有列本機")
    own = {_norm(p) for p in own_paths}
    seen, out = False, {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("orca worktree list 有讀不懂的列")
        path = str(row.get("path") or "")
        theirs = row_repo(row)
        if theirs == repo or (not theirs and path and _norm(path) in own):
            seen = True
            continue
        named = task_issues(path, str(row.get("branch") or ""))
        bare = _TASK_FOLDER_BARE.match(folder_name(path))
        for n in [*named, *([int(bare.group(1))] if bare else [])]:
            out.setdefault(n, path)
    if not seen:
        raise ValueError("orca worktree list 沒有本專案的 worktree")
    return out


def task_file(issue: int, repo: str, directory: str) -> str:
    """Whose DIRECTORY (~/t<n>) is, by the Issue or PR ISSUE its task/*.md link (#1948,
    #1973): "ours" when they link REPO's and no other project's; else why it stays:
    other_project:<owner/name>, both_projects:<owner/name>, no_task_link (a task file that
    links neither) or no_task_file. OSError when it is there and cannot be read."""
    folder = os.path.join(directory, "task")
    try:
        os.lstat(folder)
    except (FileNotFoundError, NotADirectoryError):
        return "no_task_file"  # any other error: no permission, a link loop
    link = re.compile(
        rf"github\.com/([\w.-]+/[\w.-]+)/(?:issues|pull)/{issue}(?!\d)", re.I
    )
    names = [x for x in sorted(os.listdir(folder)) if x.endswith(".md")]
    ours, other = False, ""
    for name in names:
        with open(
            os.path.join(folder, name), encoding="utf-8", errors="replace"
        ) as handle:
            text = handle.read()
        for found in link.findall(text):
            if found.lower() == repo.lower():
                ours = True
            else:
                other = other or found
    if other:
        return f"{'both_projects' if ours else 'other_project'}:{other}"
    if ours:
        return "ours"
    return "no_task_link" if names else "no_task_file"


def contents(directory: str) -> list[dict]:
    """The first level of DIRECTORY, for the record of what a delete took (#1973): name and
    bytes, a directory's with what is under it (None when that cannot be read); links are
    not followed. OSError when DIRECTORY cannot be listed."""

    def size(entry: os.DirEntry) -> int:
        if not entry.is_dir(follow_symlinks=False) or entry.is_junction():
            return entry.stat(follow_symlinks=False).st_size
        with os.scandir(entry.path) as rows:
            return sum(size(row) for row in rows)

    out = []
    with os.scandir(directory) as entries:
        for entry in sorted(entries, key=lambda e: e.name):
            folder = entry.is_dir(follow_symlinks=False) and not entry.is_junction()
            try:
                n = size(entry)
            except OSError:
                n = None
            # A name that is no UTF-8 would stop the print.
            name = entry.name.encode("utf-8", "replace").decode("utf-8")
            out.append({"name": name + ("/" if folder else ""), "bytes": n})
    return out


def on_task_branch(issue: int, branch: str | None) -> bool:
    """BRANCH is one of ISSUE's own task/<n>-* branches."""
    match = _TASK_BRANCH.match(branch or "")
    return match is not None and int(match.group(1)) == issue


def task_worktree_rows(
    porcelain: str, any_issue: bool = False
) -> list[tuple[int, str, str, str]]:
    """(issue, branch or "" when detached, HEAD, path) per task worktree of
    `git worktree list --porcelain`; ANY_ISSUE: one per Issue it names (task_issues)."""
    rows = []
    for path, branch, _, head in _worktrees(porcelain):
        issues = task_issues(path, branch) if any_issue else [task_issue(path, branch)]
        rows += [(n, branch or "", head, path) for n in issues if n is not None]
    return rows


def _worktrees(text: str) -> list[tuple[str, str | None, str, str]]:
    """(path, branch or None, its detached/prunable/locked notes, HEAD) per entry of
    `git worktree list --porcelain`."""
    out = []
    for block in text.replace("\r", "").split("\n\n"):
        path, branch, notes, head = "", None, [], ""
        for line in block.splitlines():
            word = line.split(" ", 1)[0]
            if word == "worktree":
                path = line[len("worktree ") :]
            elif word == "HEAD":
                head = line[len("HEAD ") :]
            elif line.startswith("branch refs/heads/"):
                branch = line[len("branch refs/heads/") :]
            elif word in ("detached", "prunable", "locked"):
                notes.append(word)
        if path:
            out.append((path, branch, "、".join(notes), head))
    return out


def closed_check(
    doc,
    worktrees: str | None,
    branches: str | None,
    since: str,
    adds: list[dict] | str | None = None,
) -> list[str]:
    """The take_over.sh report: one line per Issue or PR closed since SINCE with something
    wrong or not read (an Issue's PR not merged or still open, CI on the merge commit not
    green, the worktree or local branch still there), one line for the rest, then what
    was not read at all.

    An Issue is checked through the PRs linked to it: a merged one must have green CI;
    when none merged and one is closed, that is reported (not for one not planned or a
    duplicate); one still open too. No linked PR's head branch and no task/<n>-* branch
    may be left, nor a worktree on one, nor one whose directory is task-<n>-* (Orca's
    name for the task's worktree: a detached or prunable one has no branch). An Issue
    with no PR (a research task, one closed by hand, not planned) is fine once nothing is
    left; the summary names them. A PR no closed Issue links is checked on its own;
    closed without merging is reported. worktrees and branches are None when git could
    not list them: nothing is said about them then but that they were not read.

    An Issue not dropped (not planned, duplicate) is checked by its AC lines too (#1275,
    commitments.uncovered_ac): ADDS is the commitments not kept yet (open_adds), or why
    they could not be read (None: not given). An AC line not ticked that none of them
    names (one by one or in a range such as AC-1～3, #1675) is a problem; an Issue whose
    body was not read, or one with an AC line not ticked while ADDS was not read, is
    listed as "AC 未查完", never counted as fine.
    """
    search = get(doc, "data.search") or {}
    nodes = [n for n in search.get("nodes") or [] if isinstance(n, dict)]
    notes = []
    total = search.get("issueCount") or 0
    if get(search, "pageInfo.hasNextPage"):
        notes.append(
            f"未查完（超過 {CLOSED_PAGE * CLOSED_PAGES} 張）：關閉的 Issue／PR 共 "
            f"{total} 張，只讀了 {len(nodes)} 張"
        )
    elif total > len(nodes):
        notes.append(f"未查完：關閉的 Issue／PR 共 {total} 張，只讀了 {len(nodes)} 張")
    trees = _worktrees(worktrees) if worktrees is not None else None
    local = set(branches.split()) if branches is not None else None
    if trees is None:
        notes.append("未查完：讀不到 git worktree list，worktree 沒有核對")
    if local is None:
        notes.append("未查完：讀不到本地 branch，branch 沒有核對")

    def leftovers(heads: set[str], issue: int | None = None) -> list[str]:
        names = set(heads)
        if issue is not None:
            prefix = f"task/{issue}-"
            names |= {b for b in local or () if b.startswith(prefix)}
        found = []
        for path, branch, flags, _ in trees or ():
            folder = folder_name(path)
            ours = issue is not None and folder.startswith(f"task-{issue}-")
            if (
                branch and (branch in names or branch.startswith(f"task/{issue}-"))
            ) or ours:
                found.append(
                    f"worktree 還在（{branch or flags or '沒有 branch'}：{path}）"
                )
        found += [f"branch {name} 還在" for name in sorted(names & (local or set()))]
        return found

    def ac_problem(issue: dict) -> list[str]:
        number = issue.get("number")
        if issue.get("stateReason") in _DROPPED:
            return []
        body = issue.get("body")
        if not isinstance(body, str):
            return ["AC 未查完（讀不到本文）"]
        if not isinstance(adds, list):
            numbers = _commitments().open_ac(body)
            if not numbers:
                return []
            why = adds if isinstance(adds, str) else "沒有給承諾檔"
            names = _commitments().ac_names(numbers)
            return [f"AC 未查完（{names} 未勾，讀不到承諾檔：{why}）"]
        left = _commitments().uncovered_ac(body, number, adds)
        if not left:
            return []
        them = "它們" if len(left) > 1 else "它"
        return [f"{_commitments().ac_names(left)} 未勾，也沒有提到{them}的未兌現承諾"]

    def ci_problem(pr: dict) -> list[str]:
        state = merge_ci(pr)
        if state == "success":
            return []
        oid = (get(pr, "mergeCommit.oid") or "")[:9]
        base = pr.get("baseRefName") or "?"
        suites = get(pr, "mergeCommit.checkSuites") or {}
        if state == "unread":
            what = (
                f"CI 未查完（check suite 共 {suites.get('totalCount')} 個，"
                f"只讀了 {len(suites.get('nodes') or [])} 個）"
            )
        elif state == "missing" and base != "master":
            what = f"沒有 CI 結果（目標分支 {base} 不是 master）"
        else:
            what = {"missing": "沒有 CI 結果", "pending": "CI 還沒跑完"}.get(
                state, f"CI 是 {state}"
            )
        return [f"PR #{pr.get('number')} 的 merge commit {oid}（{base}）{what}"]

    issues = [n for n in nodes if n.get("__typename") == "Issue"]
    prs = [n for n in nodes if n.get("__typename") == "PullRequest"]
    covered: set = set()
    bad, fine_issues, fine_prs, no_pr, dropped = [], 0, 0, [], []
    for issue in issues:
        number = issue.get("number")
        refs = issue.get("closedByPullRequestsReferences") or {}
        linked = [p for p in refs.get("nodes") or [] if isinstance(p, dict)]
        if (refs.get("totalCount") or 0) > len(linked):
            notes.append(
                f"未查完：#{number} 連到 {refs['totalCount']} 個 PR，只讀了 {len(linked)} 個"
            )
        covered |= {p.get("number") for p in linked}
        merged = [p for p in linked if p.get("merged")]
        problems = [
            f"PR #{p.get('number')} 還是 open"
            for p in linked
            if p.get("state") == "OPEN"
        ]
        unmerged_ok = issue.get("stateReason") in _DROPPED
        if linked and not merged and not problems and not unmerged_ok:
            numbers = "、".join(f"#{p.get('number')}" for p in linked)
            problems.append(f"PR {numbers} 關閉未合併")
        for p in merged:
            problems += ci_problem(p)
        heads = {p.get("headRefName") for p in linked if p.get("headRefName")}
        problems += leftovers(heads, number)
        problems += ac_problem(issue)
        if problems:
            bad.append((number, "Issue", problems))
            continue
        fine_issues += 1
        if not linked:
            no_pr.append(number)
        elif not merged:
            dropped.append(number)
    for pr in prs:
        if pr.get("number") in covered:
            continue
        problems = ci_problem(pr) if pr.get("merged") else ["關閉未合併"]
        head = pr.get("headRefName")
        problems += leftovers({head} if head else set())
        if problems:
            bad.append((pr.get("number"), "PR", problems))
        else:
            fine_prs += 1
    lines = [
        f"關閉單核對（{since} 之後關閉的 Issue {len(issues)} 張、PR {len(prs)} 個）："
        f"異常或未查完 {len(bad)} 張"
    ]
    for number, kind, problems in sorted(bad, key=lambda b: -(b[0] or 0)):
        lines.append(f"  #{number} {kind}：{'；'.join(problems)}")
    rest = (
        f"  其餘正常：Issue {fine_issues} 張（連同它們的 PR）、"
        f"沒有連到 Issue 的 PR {fine_prs} 個"
    )
    if no_pr:
        rest += "；沒有 PR 的 Issue：" + "、".join(f"#{n}" for n in no_pr)
    if dropped:
        rest += "；不做（PR 都沒合併）的 Issue：" + "、".join(f"#{n}" for n in dropped)
    lines.append(rest)
    return lines + [f"  {n}" for n in notes]


# An engineer's 回報：開工 (docs/WORKFLOW.md 任務流程第 2 步) names the session on a line
# "- session：`<uuid>`", at times with the model after it ("`<uuid>`（claude-opus-5-5）");
# close_task.sh deletes that session's Claude Code scratchpad (#472). Only a whole UUID is
# taken: it becomes a directory name, so nothing else may reach a path.
_START = re.compile(r"\s*回報[：:]\s*開工")
_SESSION_LINE = re.compile(
    r"^\s*[-*]\s*session\s*[：:]\s*`?"
    r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})"
    r"(?![0-9A-Za-z-])",
    re.M,
)


def _documents(text: str) -> list | None:
    """The JSON documents in TEXT, back to back; None when one is not JSON."""
    decoder, docs, at = json.JSONDecoder(), [], 0
    while True:
        while at < len(text) and text[at].isspace():
            at += 1
        if at == len(text):
            return docs
        try:
            doc, at = decoder.raw_decode(text, at)
        except ValueError:
            return None
        docs.append(doc)


def _pages(text: str) -> list | None:
    """The comments of `gh api --paginate`: one JSON array per page, back to back."""
    pages = _documents(text)
    if pages is None or not all(isinstance(page, list) for page in pages):
        return None
    return [comment for page in pages for comment in page]


# The repo is public: anyone can post a 回報：開工 naming another task's live session (the
# ids are public on every Issue). Every session posts as the repo owner, so only comments
# whose author is the owner or a member or collaborator count (PR #485 review).
_TRUSTED_AUTHORS = frozenset({"OWNER", "MEMBER", "COLLABORATOR"})


def start_sessions(comments: list) -> list[str]:
    seen: list[str] = []
    for c in comments:
        if (
            not isinstance(c, dict)
            or c.get("author_association") not in _TRUSTED_AUTHORS
        ):
            continue
        body = c.get("body") or ""
        if not _type(body, _START) or coordinator_comment(body):
            continue
        for sid in _SESSION_LINE.findall(body):
            if sid.lower() not in seen:
                seen.append(sid.lower())
    return seen


# --- evidence a closed task's files are kept (#1545; close_task.sh) -------------------
# close_task.sh deletes --extra-dir (and its host sweep ~/t<issue>): a file under one that
# the docs on origin/<target> or the Issue's or PR's text names was lost twice (#813, #1541).
_SUMS_LINE = re.compile(r"([0-9a-fA-F]{64}) [ *](.+)")


def evidence_sums(directory: str) -> str | None:
    """Why <directory>/SHA256SUMS does not check out, or None when every line does.

    Each line is `sha256sum`'s (`<hex>  <path>`, `*` for binary mode), the path relative
    and inside the directory; at least one line.
    """
    root = os.path.realpath(directory)
    try:
        with open(os.path.join(directory, "SHA256SUMS"), encoding="utf-8") as handle:
            lines = [x for x in handle.read().splitlines() if x.strip()]
    except (OSError, UnicodeDecodeError) as error:
        return f"SHA256SUMS 讀不到（{error.__class__.__name__}）"
    if not lines:
        return "SHA256SUMS 是空的"
    for line in lines:
        match = _SUMS_LINE.fullmatch(line.rstrip("\r"))
        if not match:
            return f"SHA256SUMS 有讀不懂的列：{line[:80]}"
        digest, name = match.group(1).lower(), match.group(2)
        path = os.path.realpath(os.path.join(directory, name))
        if os.path.isabs(name) or os.path.commonpath([root, path]) != root:
            return f"SHA256SUMS 的路徑不在目錄裡：{name}"
        sha = hashlib.sha256()
        try:
            with open(path, "rb") as handle:
                for chunk in iter(lambda: handle.read(1 << 20), b""):
                    sha.update(chunk)
        except OSError:
            return f"SHA256SUMS 列的檔不在：{name}"
        if sha.hexdigest() != digest:
            return f"SHA256SUMS 對不上：{name}"
    return None


_NAME = "[A-Za-z0-9_.-]"


def _ref_pattern(directory: str, home: str) -> re.Pattern:
    """A path under DIRECTORY as text names it: the part after HOME (t1541/q for
    ~/t1541/q; the last part when it is not under HOME), either separator, then the name
    of what is under it, captured. ~/t1541, /Users/me/t1541 and t1541 all match."""
    norm = os.path.normpath(directory).replace("\\", "/").rstrip("/")
    base = os.path.normpath(home).replace("\\", "/").rstrip("/")
    fold = os.name == "nt"
    a, b = (norm.lower(), base.lower()) if fold else (norm, base)
    if base and a.startswith(b + "/"):
        parts = norm[len(base) + 1 :].split("/")
    else:
        parts = [norm.rsplit("/", 1)[-1]]
    body = r"[/\\]".join(re.escape(p) for p in parts if p)
    return re.compile(
        rf"(?<!{_NAME}){body}[/\\]({_NAME}+)", re.IGNORECASE if fold else 0
    )


def _ref_hits(text: str, directory: str, pattern: re.Pattern) -> list[str]:
    """What TEXT names under DIRECTORY: only what is there now, and not task/ (the task
    file dispatch.sh sent; every 回報：開工 names it, and the Issue holds its text)."""
    hits: list[str] = []
    for match in pattern.finditer(text):
        name = match.group(1).rstrip(".")
        if not name or name == "task" or name in (".", ".."):
            continue
        if os.path.lexists(os.path.join(directory, name)) and name not in hits:
            hits.append(name)
    return hits


def evidence_refs(
    parts: dict[str, str], issue: str, pr: str, home: str, directories: list[str]
) -> list[str]:
    """One "<where>\t<directory>/<name>" line per place that names a path under one of
    DIRECTORIES. PARTS: "git" (git grep -n output, <ref>:<path>:<line>:<text>), "issue"
    ({"body": ...}), "pr" (gh pr view/list: an object or a list of one), "issue-comments"
    and "pr-comments" (gh api --paginate pages; only the owner's, members' and
    collaborators' count: anyone can comment on a public repo). ValueError when a part
    cannot be read."""
    texts: list[tuple[str, str]] = []
    for line in (parts.get("git") or "").splitlines():
        cells = line.rstrip("\r").split(":", 3)
        if len(cells) == 4:
            texts.append((f"{cells[1]}:{cells[2]}", cells[3]))
    for key, where in (("issue", f"#{issue} 本文"), ("pr", f"PR #{pr} 本文")):
        docs = _documents(parts.get(key) or "")
        if docs is None or len(docs) != 1:
            raise ValueError(f"{where}讀不懂")
        doc = docs[0]
        if isinstance(doc, list):
            doc = doc[0] if len(doc) == 1 else None
        if not isinstance(doc, dict):
            raise ValueError(f"{where}讀不懂")
        texts.append((where, str(doc.get("body") or "")))
    for key, number in (("issue-comments", f"#{issue}"), ("pr-comments", f"PR #{pr}")):
        comments = _pages(parts.get(key) or "")
        if comments is None:
            raise ValueError(f"{number} 的留言讀不懂")
        for c in comments:
            if isinstance(c, dict) and c.get("author_association") in _TRUSTED_AUTHORS:
                texts.append((f"{number} 留言 {c.get('id')}", str(c.get("body") or "")))
    out: list[str] = []
    for directory in dict.fromkeys(directories):
        pattern = _ref_pattern(directory, home)
        for where, text in texts:
            for name in _ref_hits(text, directory, pattern):
                line = f"{where}\t{directory.rstrip('/')}/{name}"
                if line not in out:
                    out.append(line)
    return out


def _options(field) -> str:
    return ",".join(
        f"{o['id']}={o['name']}" for o in (field or {}).get("options") or []
    )


# --- codebase-memory master index (#704; coordinator_lib.sh cbm_*) -------------------
# The same-engine CLI prints the daemon's log lines (level=..., hint: ...) and then one
# JSON envelope {"content": [{"type": "text", "text": ...}], "structuredContent": ...,
# "isError": ...}; query_graph has no structuredContent, its text is a table.
CBM_CHUNK = 128  # check_index_coverage takes at most 128 paths a call


def cbm_envelope(raw: str) -> dict:
    """The CLI's JSON envelope in RAW; ValueError with the reason when there is none."""
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue  # level=..., hint: ..., launcher messages
        try:
            doc = json.loads(line)
        except ValueError:
            continue
        if isinstance(doc, dict) and "content" in doc:
            return doc
    tail = " ".join(
        x for x in raw.splitlines()[-3:] if x.strip() and not x.startswith("level=")
    )
    raise ValueError(f"輸出裡沒有 JSON：{tail[:300]}")


def cbm_result(raw: str):
    """One CLI call's answer: structuredContent, else the text (JSON when it parses)."""
    doc = cbm_envelope(raw)
    texts = [
        c.get("text", "")
        for c in doc.get("content") or []
        if isinstance(c, dict) and c.get("type") == "text"
    ]
    if doc.get("isError") is True:
        raise ValueError(f"isError：{' '.join(texts)[:500]}")
    if isinstance(doc.get("structuredContent"), dict):
        return doc["structuredContent"]
    if not texts:
        raise ValueError("回答沒有內容")
    try:
        return json.loads(texts[0])
    except ValueError:
        return texts[0]


def cbm_table(text) -> list[str]:
    """The one column of a query_graph table ("rows: N  (cols: c)", "  value" lines,
    "total: N"); ValueError when the counts disagree or the table is empty."""
    if not isinstance(text, str):
        raise ValueError("query_graph 的回答不是表格文字")
    lines = text.splitlines()
    head = re.match(r"rows: (\d+)\b", lines[0]) if lines else None
    total = re.fullmatch(r"total: (\d+)", lines[-1].strip()) if lines else None
    if not head or not total:
        raise ValueError(f"query_graph 的表格讀不懂：{text[:200]}")
    values = [x[2:] if x.startswith("  ") else x for x in lines[1:-1] if x.strip()]
    values = [json.loads(v) if v.startswith('"') else v for v in values]
    if not values or not (len(values) == int(head.group(1)) == int(total.group(1))):
        raise ValueError(
            f"query_graph 的列數不一致或是空的：rows {head.group(1)}、"
            f"total {total.group(1)}、讀到 {len(values)}"
        )
    return values


def _suffix_key(path: str) -> str:
    """A file type as the engine takes it: the extension, or the whole name of a file
    without one (Dockerfile, .gitignore)."""
    name = PurePosixPath(path).name
    suffix = PurePosixPath(name).suffix
    return suffix.lower() if suffix else name


def _utc_epoch(stamp) -> int:
    if not isinstance(stamp, str) or not stamp:
        raise ValueError("回答沒有 indexed_at")
    try:
        moment = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError:
        raise ValueError(f"indexed_at 解析不出時間：{stamp}") from None
    if moment.tzinfo is None:
        raise ValueError(f"indexed_at 沒有時區：{stamp}")
    return int(moment.timestamp())


def index_verdict(
    path: str,
    entry: dict | None,
    tracked: set[str],
    tracked_types: set[str],
    indexed_at: int,
    root: str,
) -> tuple[str, str]:
    """(verdict, reason) of one path: stale, ok, or skip (left out). The rules (#704,
    decisions 6875002208, 6875031116; docs/WORKFLOW.md 程式索引):

    1. not a file in the checkout (deleted) -> skip deleted
    2. status "excluded" (.gitignore, .cbmignore, an ignored suffix) -> skip excluded
    3. freshness "missing" for a file that is there -> stale missing
    4. a file the engine records (a File node): mtime later than indexed_at -> stale
       mtime, else ok
    5. not recorded, and the engine records another file of its type -> stale not_tracked
    6. not recorded, and the engine records no file of its type -> skip unsupported

    freshness "metadata_changed" decides nothing: engine 0.10.8 on Windows answers it for
    unchanged files too. A path the answer leaves out is a ValueError, never "ok".
    """
    full = os.path.join(root, path)
    if not os.path.isfile(full):
        return "skip", "deleted"
    if not isinstance(entry, dict):
        raise ValueError(f"check_index_coverage 沒有回 {path}")
    if entry.get("status") == "excluded":
        return "skip", "excluded"
    if entry.get("freshness") == "missing":
        return "stale", "missing"
    if path in tracked:
        if int(os.stat(full).st_mtime) > indexed_at:
            return "stale", "mtime"
        return "ok", "tracked"
    if _suffix_key(path) in tracked_types:
        return "stale", "not_tracked"
    return "skip", "unsupported"


def cbm_verdict(parts: list[str], root: str, project: str) -> tuple[list[str], bool]:
    """PARTS: the paths (one per line), query_graph's File list, then each
    check_index_coverage answer (all cbm_result JSON but the first). The report lines
    ("verdict<TAB>reason<TAB>freshness<TAB>path") and whether a path is stale;
    ValueError when an answer cannot be read."""
    if len(parts) < 3:
        raise ValueError(
            "cbm-verdict 要路徑、File 清單與至少一個 check_index_coverage 回答"
        )
    paths = [p for p in parts[0].splitlines() if p]
    tracked = set(cbm_table(json.loads(parts[1])))
    tracked_types = {_suffix_key(p) for p in tracked}
    entries: dict[str, dict] = {}
    stamps = []
    for text in parts[2:]:
        answer = json.loads(text)
        if not isinstance(answer, dict) or answer.get("project") != project:
            raise ValueError(f"check_index_coverage 回的 project 不是 {project}")
        stamps.append(_utc_epoch(answer.get("indexed_at")))
        for entry in answer.get("paths") or []:
            if isinstance(entry, dict) and isinstance(entry.get("requested_path"), str):
                entries[entry["requested_path"]] = entry
    indexed_at = min(stamps)
    lines, stale = [], False
    for path in paths:
        entry = entries.get(path)
        verdict, reason = index_verdict(
            path, entry, tracked, tracked_types, indexed_at, root
        )
        stale = stale or verdict == "stale"
        freshness = (entry or {}).get("freshness") or "-"
        lines.append(f"{verdict}\t{reason}\t{freshness}\t{path}")
    return lines, stale


# --- patrol.sh and take_over.sh, shortened (#1836) -----------------------------------
# Only a line known to be fine, or one this session was shown before, is shortened; every
# other line is printed as it is, so a new kind of line or a new problem is never hidden.

TAIPEI = timezone(timedelta(hours=8))
_STAMP = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|[+-]\d\d:\d\d)")
_SOURCE_LINE = re.compile(
    r"(?P<label>[^（：]+)（monitor (?P<at>[^）]*)）：(?P<text>.*)"
)
_EXITS = re.compile(r"\b\w*exit=\S*")
_ALL_OK = re.compile(r"\b[a-z]+_ok\b")
_GB = r"[\d.]+ GB（門檻 [\d.]+）"
# (what a fine line looks like from end to end, what is left of it).
_FINE = (
    (r"心跳 \S+T(\S+Z) session=.*", r"心跳 \1"),
    (r"(壓縮 [01] 次)", r"\1"),
    (r"(壓縮 [01] 次（hook 記 \d+ 次(?:，含子代理)?）)", r"\1"),
    (r"context：(\d+)（(門檻 \d+，\d+%)）（[^）]*）", r"context：\1（\2）"),
    (r"換手標記：無", r"換手標記無"),
    (r"monitor：\S+（(\d+) 秒前，mode=wake(?:，[^）]*)?）", r"monitor \1 秒前"),
    (r"open PR（monitor [^）]*）：0 個", r"open PR 0 個"),
    (r"wake listener：執行中（[^）]*）", r"wake listener 執行中"),
    (
        r"CLI 版本：(?:\S+ 容器 ([\d.]+)／主機 \1)(?:；\S+ 容器 ([\d.]+)／主機 \2)?",
        r"CLI 版本一致",
    ),
    (
        rf"磁碟：(主機)可用 ({_GB})；(Docker) 可用 ({_GB})；(上次清理) 台北 ([^，；]*)，刪 \d+ 項",
        r"磁碟\1 \2、\3 \4、\5 \6",
    ),
    (r"(gh 呼叫：\d+／上限 \d+)", r"\1"),
    (r"#1 漏同步：0 則（.*）", r"#1 漏同步 0 則"),
)
# The watchdog runs every half hour: a last line this much older than the monitor's reading
# of it is not in order (event_queue.STALE_AFTER, which imports this file; a test keeps
# the two the same).
WATCHDOG_STALE = 3600
_FINE = tuple((re.compile(pattern), short) for pattern, short in _FINE)
_SLOT_DETAIL = re.compile(r"  #(\d+) (?:算|不算)：")
_SLOT_PROBLEM = re.compile(r"判定不了|失效|過預計時點|確認框")
_BOARD_DETAIL = re.compile(
    r"待辦（看板順序，前 \d+ 張）：|  #\d+ (?:可派|有依賴，等 .*)［.*|  （沒有可派的 \[任務\]）"
)
_EVENT = re.compile(
    r"  (?:(?P<tier>\S+) )?\[(?P<seq>[^\]]+)\] (?P<kind>\S+) (?P<ref>.*?)"
    r" (?P<at>\d{4}-\S+Z) (?P<text>.*)"
)
_COMMITMENT = re.compile(
    r"  \[(?P<id>c\d+)\] (?P<ready>\[條件成立\] )?(?P<due>\[已到期\] )?"
    r"(?:無到期時間|\d{4}-(?P<when>\d\d-\d\d \d\d:\d\d)（台北）) (?P<issue>#\S+) .*"
)
_KIND_WORD = re.compile(r"[^\s：:（(]{1,8}(?=[：:（(])")


def _source_ok(line: str) -> str | None:
    """A schedule job's line that ended well, with when; None when it is not known to:
    every exit in it is 0, or without one (the watchdog's) a word ending in _ok and not
    WATCHDOG_STALE older than the monitor's reading."""
    m = _SOURCE_LINE.fullmatch(line)
    if not m:
        return None
    exits = _EXITS.findall(m["text"])
    good = _ALL_OK.search(m["text"])
    if exits and all(x.endswith("exit=0") for x in exits):
        says = " ".join(exits)
    elif not exits and good:
        says = good.group(0)
    else:
        return None
    stamp = _STAMP.search(m["text"])
    if not stamp:
        return None
    at = datetime.fromisoformat(stamp.group(0)).astimezone(TAIPEI)
    if not exits:
        try:
            read = datetime.fromisoformat(m["at"])
            if (read - at).total_seconds() > WATCHDOG_STALE:
                return None
        except (TypeError, ValueError):
            return None
    return f"{m['label']} {at:%m-%d %H:%M} {says}"


def _condense_head(lines: list[str]) -> list[str]:
    fine, rest = [], []
    for line in lines:
        for pattern, short in _FINE:
            m = pattern.fullmatch(line)
            if m:
                fine.append(m.expand(short))
                break
        else:
            ok = _source_ok(line)
            if ok:
                fine.append(ok)
            else:
                rest.append(line)
    return (["正常：" + "；".join(fine)] if fine else []) + rest


def _condense_slots(lines: list[str], mode: str, seen: set[str]) -> list[str]:
    """The first line has every task with its verdict; the lines under it add the reason
    and the link, which the index has on each task's own lines (mode index)."""
    out, same = [], 0
    for line in lines:
        detail = _SLOT_DETAIL.match(line)
        if detail and _SLOT_PROBLEM.search(line):
            out.append(line)
        elif detail and (mode == "index" or _digest(line) in seen):
            same += mode != "index"
        elif _BOARD_DETAIL.fullmatch(line) and _digest(line) in seen:
            same += 1
        else:
            out.append(line)
    if same:
        out.append(f"  明細與待辦 {same} 列沒有變動（全部：--full）")
    return out


def _condense_events(lines: list[str], mode: str, seen: set[str]) -> list[str]:
    """The events not handled whole, but on a thread's page (mode card) the ones printed
    before by seq, kind and ref; the quiet ones (nothing to do) by seq, kind, ref and word."""
    out: list[str] = []
    old: list[str] = []
    quiet: list[str] | None = None
    skip = False
    for line in lines:
        if line.startswith("不喚醒的事件："):
            quiet, skip = [], False
            out.append(re.sub(r"；統籌自己的留言.*?--done", "；不用處理，--done", line))
            continue
        m = _EVENT.fullmatch(line)
        if m and quiet is not None:
            word = _KIND_WORD.match(m["text"])
            what = f" {word.group(0)}" if word and m["kind"] == "comment" else ""
            quiet.append(f"  [{m['seq']}] {m['kind']} {m['ref']}{what}")
            skip = True
        elif m and mode == "card" and _digest(line) in seen:
            old.append(f"{m['tier'] or ''}[{m['seq']}] {m['kind']} {m['ref']}")
            skip = True
        elif m or not line.startswith("      "):
            skip = False
            out.append(line)
        elif not skip:
            out.append(line)
    if old:
        out.insert(1, "  沒有變動：" + "、".join(old))
    return out + (quiet or [])


def _condense_commitments(lines: list[str], seen: set[str]) -> list[str]:
    """A commitment past due or with what it waited for over always whole (決定
    8003792063); another printed before by id, time and Issue."""
    out, same = [], []
    for line in lines:
        m = _COMMITMENT.fullmatch(line)
        if m and not m["due"] and not m["ready"] and _digest(line) in seen:
            when = m["when"] or "無到期時間"
            same.append(f"[{m['id']}] {when} {m['issue']}")
        else:
            out.append(line)
    if same:
        out.insert(1, f"  沒有變動 {len(same)} 則：{'、'.join(same)}（全文：--full）")
    return out


def _digest(line: str) -> str:
    return hashlib.sha256(line.encode("utf-8")).hexdigest()[:16]


def _read_seen(path: str, count: int) -> dict[str, list[str]] | None:
    """The lines SEEN has by section; None when it cannot be read, is not what condense
    writes, or is another compaction's: what was printed before a compaction may be gone
    from the context."""
    try:
        with open(path, encoding="utf-8") as handle:
            doc = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(doc, dict) or doc.get("compactions") != count:
        return None
    seen = doc.get("seen")
    if not isinstance(seen, dict) or not all(
        isinstance(lines, list) and all(isinstance(x, str) for x in lines)
        for lines in seen.values()
    ):
        return None
    return seen


def condense(parts: list[tuple[str, str]], mode: str, path: str, count: int):
    """The lines of patrol.sh's PARTS to print; what they hold now is kept in PATH for the
    next patrol. MODE auto is full when PATH has nothing of this compaction, else short. A
    file that cannot be read counts as nothing printed before; one that cannot be written,
    too, and all is printed. Written through a file of this process and a rename: a
    session runs several --overview <n> at once."""
    whole = [line for _, text in parts for line in text.splitlines()]
    kept = _read_seen(path, count)
    before = {name: set(lines) for name, lines in (kept or {}).items()}
    seen = {
        name: [_digest(line) for line in text.splitlines()]
        for name, text in parts
        if name in ("slots", "events", "commitments")
    }
    if mode == "index":  # it leaves the slots' details out: not printed yet
        seen["slots"] = [
            _digest(line)
            for name, text in parts
            if name == "slots"
            for line in text.splitlines()
            if not _SLOT_DETAIL.match(line)
            or _SLOT_PROBLEM.search(line)
            or _digest(line) in before.get("slots", ())
        ]
    temporary = f"{path}.tmp.{os.getpid()}"
    try:
        with open(temporary, "w", encoding="utf-8") as handle:
            json.dump({"compactions": count, "seen": seen}, handle)
        os.replace(temporary, path)
    except OSError:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        return whole
    if mode == "full" or (mode == "auto" and kept is None):
        return whole
    out = _condense_head(
        [line for name, text in parts if name == "head" for line in text.splitlines()]
    )
    for name, text in parts:
        lines, old = text.splitlines(), before.get(name, set())
        if name == "slots":
            out += _condense_slots(lines, mode, old)
        elif name == "events":
            out += _condense_events(lines, mode, old)
        elif name == "commitments":
            out += _condense_commitments(lines, old)
        elif name != "head":
            out += lines
    return out


def due_commitments(text: str, more: str) -> list[str]:
    """commitments.py list without the commitments known not to be due (counted)."""
    out, later = [], 0
    for line in text.splitlines():
        m = _COMMITMENT.fullmatch(line)
        if m and not m["due"]:
            later += 1
        else:
            out.append(line)
    if later:
        out.append(f"  其餘 {later} 則還沒到期，不列（完整清單：{more}）")
    return out


def main(argv: list[str]) -> int:
    # Bash reads the output with $(...): no CRLF from a Windows Python.
    sys.stdout.reconfigure(newline="\n")
    if not argv:
        print(__doc__, file=sys.stderr)
        return 64
    command, args = argv[0], argv[1:]
    if command == "utf8":
        try:
            with open(args[0], "rb") as handle:
                text = handle.read().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            return 1
        return 0 if text.strip() else 1
    if command == "comment-body":
        with open(args[0], encoding="utf-8") as handle:
            text = handle.read()
        if not without_mark(text.lstrip("\ufeff")).strip():
            print("本文除了統籌標記之外是空的", file=sys.stderr)
            return 1
        # ASCII JSON: nothing on the way to gh depends on the console's code page.
        print(json.dumps({"body": marked_body(text)}))
        return 0
    if command == "condense":
        mode, path, count = args
        records = [p for p in sys.stdin.read().split("\x1e") if "\x1f" in p]
        parts = [(p.partition("\x1f")[0], p.partition("\x1f")[2]) for p in records]
        for line in condense(parts, mode, path, int(count)):
            print(line)
        return 0
    if command == "due-commitments":
        for line in due_commitments(sys.stdin.read(), args[0]):
            print(line)
        return 0
    if command == "within":
        print(
            "yes"
            if any(_inside(a, b) for a in _forms(args[0]) for b in _forms(args[1]))
            else "no"
        )
        return 0
    if command == "plain":
        written, real = _forms(args[0])
        print("yes" if written == real else "no")
        return 0
    if command == "guard":
        return _guard_args(args)
    if command == "extra-repos":
        try:
            for line in extra_repos(args[0], args[1], args[2]):
                print(line)
        except RepoKept as why:
            print(why)
            return 1
        return 0
    if command in ("task-file", "contents"):
        try:
            if command == "task-file":
                print(task_file(int(args[0]), args[1], args[2]))
            else:
                print(json.dumps(contents(args[0]), ensure_ascii=False))
        except OSError as error:
            print(error, file=sys.stderr)
            return 1
        return 0
    if command == "start-sessions":
        comments = _pages(sys.stdin.read())
        if comments is None:
            return 1
        for sid in start_sessions(comments):
            print(sid)
        return 0
    if command == "evidence-sums":
        why = evidence_sums(args[0])
        if why:
            print(why)
            return 1
        return 0
    if command == "evidence-refs":
        chunks = sys.stdin.read().split("\0")
        parts = dict(zip(chunks[0::2], chunks[1::2]))
        try:
            lines = evidence_refs(parts, args[0], args[1], args[2], args[3:])
        except ValueError as error:
            print(error)
            return 1
        for line in lines:
            print(line)
        return 0
    if command == "cbm-result":
        try:
            print(json.dumps(cbm_result(sys.stdin.read()), ensure_ascii=False))
        except ValueError as error:
            print(error, file=sys.stderr)
            return 1
        return 0
    if command == "cbm-chunks":
        paths = [p for p in sys.stdin.read().splitlines() if p]
        for i in range(0, len(paths), CBM_CHUNK):
            chunk = {"project": args[0], "paths": paths[i : i + CBM_CHUNK]}
            print(json.dumps(chunk))
        return 0
    if command == "cbm-verdict":
        try:
            lines, stale = cbm_verdict(sys.stdin.read().split("\0")[:-1], *args[:2])
        except (ValueError, OSError) as error:
            print(error, file=sys.stderr)
            return 2
        for line in lines:
            print(line)
        return 1 if stale else 0
    if command == "questions-query":
        print(QUESTIONS_QUERY)
        return 0
    if command == "closed-query":
        print(CLOSED_QUERY)
        return 0
    if command == "closed-check":
        docs = _documents(sys.stdin.read())
        if not docs:
            return 1
        if any(get(doc, "data.search") is None for doc in docs):
            return 3
        local = []
        for path in args[1:3]:
            if not path:
                local.append(None)
                continue
            with open(path, encoding="utf-8") as handle:
                local.append(handle.read())
        adds = None
        if len(args) > 3:
            rule = _commitments()
            try:
                adds = rule.open_adds(args[3]) if args[3] else "沒有資料目錄"
            except rule.Unreadable as error:
                adds = str(error)
        for line in closed_check(closed_pages(docs), *local, args[0], adds):
            print(line)
        return 0
    if command == "task-worktrees":
        rows = task_worktree_rows(sys.stdin.read(), args[:1] == ["--any"])
        for issue, branch, head, path in rows:
            print(f"{issue}\t{branch or '-'}\t{head or '-'}\t{path}")
        return 0
    doc = _load()
    if doc is None:
        return 1
    if command == "coordinator-row":
        body = doc.get("body") if isinstance(doc, dict) else None
        if not isinstance(body, str):
            print("Issue 的回答沒有 body", file=sys.stderr)
            return 1
        try:
            new = replace_coordinator_row(body, args[0])
        except ValueError as error:
            print(error, file=sys.stderr)
            return 1
        # ASCII JSON: nothing on the way to gh depends on the console's code page.
        print(json.dumps({"body": new}))
        return 0
    if command == "same-body":
        with open(args[0], encoding="utf-8") as handle:
            want = json.load(handle).get("body")
        body = doc.get("body") if isinstance(doc, dict) else None
        return 0 if isinstance(want, str) and body == want else 1
    if command == "get":
        return _print_value(get(doc, args[0]))
    if command == "ok":
        return 0 if isinstance(doc, dict) and doc.get("ok") is True else 1
    if command == "satisfied":
        if not (isinstance(doc, dict) and doc.get("ok") is True):
            return 1
        return 0 if any(v is True for v in _walk(doc.get("result"), "satisfied")) else 1
    if command == "stages":
        stages = get(doc, "result.send.prompt.stages") or []
        print(" ".join(str(s) for s in stages))
        return 0
    if command == "repo-id":
        found = orca_repo_id(doc, args[0])
        if found is None:
            return 1
        print(found)
        return 0
    if command == "other-tasks":
        try:
            tasks = other_tasks(doc, args[0], args[1:])
        except ValueError as error:
            print(error, file=sys.stderr)
            return 1
        for issue, path in sorted(tasks.items()):
            print(f"{issue}\t{path}")
        return 0
    if command == "terminals":
        want = _norm(args[0])
        for t in get(doc, "result.terminals") or []:
            if _norm(t.get("worktreePath") or "") == want:
                agent = t.get("agentIdentity") or "-"
                print(f"{t['handle']} {agent} {t.get('lastOutputAt') or 0}")
        return 0
    if command == "worktrees":
        prefix = "refs/heads/" + args[0]
        folder_prefix = f"task-{args[1]}-" if len(args) > 1 else None
        for w in get(doc, "result.worktrees") or []:
            ref = w.get("branch") or ""
            folder = folder_name(str(w.get("path") or ""))
            if ref.startswith(prefix) or (
                folder_prefix and folder.startswith(folder_prefix)
            ):
                branch = (
                    ref[len("refs/heads/") :] if ref.startswith("refs/heads/") else ""
                )
                print(f"{w['path']}\t{branch or '-'}\t{folder}\t{w.get('id', '')}")
        return 0
    if command == "ci-state":
        runs = [r for r in doc if isinstance(r, dict)] if isinstance(doc, list) else []
        mine = next((r for r in runs if r.get("headSha") == args[0]), None)
        newest = runs[0] if runs else None
        print(_run_state(mine), _run_state(newest))
        return 0
    if command == "commit-ci":
        runs = [
            r
            for r in (doc if isinstance(doc, list) else [])
            if isinstance(r, dict) and r.get("headSha") == args[0]
        ]
        print(
            _run_state(max(runs, key=lambda r: r.get("databaseId") or 0, default=None))
        )
        return 0
    if command == "board":
        issue = get(doc, "data.repository.issue") or {}
        for item in get(issue, "projectItems.nodes") or []:
            project = item.get("project") or {}
            if project.get("number") != WORKFLOW["project_number"]:
                continue
            field = project.get("field") or {}
            print(item["id"], project["id"], field.get("id", ""), _options(field))
            return 0
        project = get(doc, "data.user.projectV2") or {}
        field = project.get("field") or {}
        print(
            "-",
            project.get("id", ""),
            field.get("id", ""),
            _options(field),
            issue.get("id", ""),
        )
        return 0
    if command == "closed-next":
        if get(doc, "data.search") is None:
            return 3
        cursor = closed_next(doc, int(args[0]))
        if cursor is None:
            return 4
        print(cursor)
        return 0
    if command == "questions":
        if get(doc, "data.repository") is None:
            return 1
        for line in unanswered_questions(doc, int(args[0])):
            print(line)
        return 0
    if command == "governance":
        if get(doc, "data.repository") is None:
            return 1
        header, missing = governance_check(doc, int(args[0]))
        for line in header:
            print(line)
        for line in missing:
            print(f"  {line}")
        return GOVERNANCE_EXIT if missing else 0
    print(f"unknown command: {command}", file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
