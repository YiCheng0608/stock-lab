"""tools/ops/dispatch.sh, close_task.sh and patrol.sh with fake orca, gh and git (Issue #282).

The event monitor (monitor.sh, event_queue.py, #316) has its own tests in
test_event_monitor.py on the same harness.

Each test copies the scripts into a sandbox repository under tmp_path, puts a bin
directory holding fake ``orca``, ``gh`` and ``git`` scripts in front of PATH, points HOME
and STOCK_DATA_DIR into tmp_path and runs the copy through bash. The fakes record every
call in ``<fake>/<name>_calls.log`` and answer from JSON files the test writes into the
fake directory (a missing answer is an empty success). Nothing touches Orca, GitHub, the
repository's git state or the real data directory.

A fake ``docker`` is always first on PATH as well (#360): close_task.sh lists and deletes
Docker resources, and no test may reach the real daemon, its images or its volumes.

Every path a test hands to close_task.sh lies under tmp_path, including the "repository
root" and "home" it must refuse: with the refusal broken (a mutation run, or a bug) the
script can only delete sandbox files. A first version passed the real checkout as the
repo-root case and a mutation run deleted the worktree (#282).

The junction test creates a real NTFS junction on Windows (``_winapi.CreateJunction``)
and a symlink elsewhere, so close_task's unlink-before-delete is exercised on both.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import stat
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
OPS = ROOT / "tools" / "ops"
SCRIPTS = (
    # #1433: the workflow settings and their bash and Python loaders
    "workflow.json",
    "workflow_config.sh",
    "workflow_config.py",
    "coordinator_lib.sh",
    "coordinator_json.py",
    "dispatch.sh",
    "close_task.sh",
    "patrol.sh",
    "event_queue.py",
    # #1460: stock-lab's event source, workflow.json event_sources
    "stock_lab_events.py",
    # #1740: the CLI versions line of patrol.sh
    "cli_versions.py",
    "monitor.sh",
    "orca_wake.sh",
    "http_wake.sh",
    "http_orca.sh",
    "wake_listener.py",
    "wake_listener_start.sh",
    "gh_auth.sh",
    "compact_hook.sh",
    # #534: the commitments file, and the take-over run (test_take_over.py)
    "commitments.py",
    "commit.sh",
    "comment.sh",
    "take_over.sh",
    # #1676: the coordinator's start, refused for a retired or a second coordinator
    "coordinator_agent.sh",
    # #710: the context of the coordinator's last call, and the cost report
    "session_cost.py",
    # #705: the Claude Code memory directory, checked by take_over.sh and close_task.sh
    "memory_check.py",
    # #727: the slots patrol.sh prints
    "slots.py",
    # #804: the overview page of patrol.sh --overview
    "overview.py",
    # #834, #1465: comment.sh runs the outbound checks (outbound.py) on the body first
    "outbound.py",
    "quote_guard.py",
    "quote_patterns.json",
    # #941: the host sweep close_task.sh runs after its cleanup
    "sweep.sh",
    # #1440: sweep.sh packs closed tasks' evidence with it
    "evidence_pack.py",
)
# The sandbox memory directory every run gets (STOCK_MEMORY_DIR, #705): one memory, indexed,
# no backticked path, so memory_check.py passes without asking git.
MEMORY_INDEX = "- [Sandbox](sandbox-memory.md) — the one memory of the sandbox\n"
MEMORY_FILE = (
    "---\nname: sandbox-memory\ndescription: x\nmetadata:\n  type: project\n---\n\n"
    "The sandbox memory. Related: [[sandbox-memory]].\n"
)
REPO_ID = "repo-1"


def _unused_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


NO_LISTENER_PORT = _unused_port()
SHA = "a" * 40
MERGE_SHA = "b" * 40
# The codebase-memory project the fake CLI answers for (STOCK_CBM_PROJECT in Harness.run).
CBM_PROJECT = "C-Users-me-Desktop-stock-lab"
# dispatch.sh pins the engineer terminal to Git Bash on Windows only (macOS refuses --shell).
ORCA_SHELL = "--shell git-bash " if os.name == "nt" else ""
# A long-lived integration branch the tests name themselves (#332, #428): close_task.sh in
# the sandbox gets it through Harness.integration_branches, so no test depends on the
# repository's own list (empty since feat/docker reached master, #331).
INTEGRATION = "feat/umbrella"
# The answer of gh run list --branch INTEGRATION (see FAKE_GH).
INTEGRATION_RUNS = "gh_run_list_" + INTEGRATION.replace("/", "_")
# The tip of origin/<INTEGRATION>.
INTEGRATION_SHA = "d" * 40
# 2026-10-25 12:00:00 UTC
NOW = int(datetime(2026, 10, 25, 12, 0, tzinfo=timezone.utc).timestamp())


def _bash() -> str | None:
    if os.name == "nt":
        git_bash = (
            Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
            / "Git"
            / "bin"
            / "bash.exe"
        )
        return str(git_bash) if git_bash.exists() else None
    return shutil.which("bash")


def _bash_path(path: Path) -> str:
    """PATH entry form inside bash: /c/x/y for C:\\x\\y on Windows."""
    if os.name == "nt" and path.drive:
        return "/" + path.drive[0].lower() + path.as_posix()[2:]
    return path.as_posix()


BASH = _bash()
pytestmark = pytest.mark.skipif(BASH is None, reason="bash is required")

# Answers come from <fake>/<name>_<sub1>_<sub2>.json (orca, gh) and the exit code is 1
# when the answer says "ok": false. Send texts are kept for asserts; worktree rm deletes
# the directory it names, as Orca does. worktree create starts the new worktree at its
# --base-branch (origin/master without one) as <fake>/refs.txt names it, unless a test
# wrote <fake>/worktree_head.txt first; git rev-parse HEAD answers from that file.
# A <fake>/orca_<sub1>_<sub2>.hook file is run (bash) before that call answers.
FAKE_ORCA = r"""#!/usr/bin/env bash
d="$FAKE_DIR"
printf '%s\n' "$*" >>"$d/orca_calls.log"
key="orca_$1_$2"
[ -f "$d/$key.hook" ] && bash "$d/$key.hook"
if [ "$1 $2" = "worktree create" ] && [ ! -f "$d/worktree_head.txt" ]; then
  ref=origin/master prev=""
  for a in "$@"; do [ "$prev" = --base-branch ] && ref="$a"; prev="$a"; done
  sha="$(awk -v r="$ref" '$1 == r { print $2 }' "$d/refs.txt" 2>/dev/null)"
  echo "${sha:-$FAKE_SHA}" >"$d/worktree_head.txt"
fi
# With <fake>/run_terminal_command, terminal create runs its --command in bash, as Orca types
# it into the terminal's Git Bash; the fake bin directory (a test's fake claude) comes first.
# The terminal's shell does not inherit dispatch.sh's environment, so neither does this one's
# COMPOSE_PROJECT_NAME (#339 review S2).
if [ "$1 $2" = "terminal create" ] && [ -f "$d/run_terminal_command" ]; then
  prev=""
  for a in "$@"; do
    [ "$prev" = --command ] && env -u COMPOSE_PROJECT_NAME PATH="$FAKE_BIN:$PATH" bash -c "$a"
    prev="$a"
  done
fi
if [ "$1 $2" = "terminal send" ]; then
  while [ $# -gt 0 ]; do [ "$1" = --text ] && printf '%s' "$2" >"$d/sent_text.txt"; shift; done
fi
if [ "$1 $2" = "worktree rm" ]; then
  while [ $# -gt 0 ]; do
    if [ "$1" = --worktree ]; then
      case "${2#*::}" in "$SANDBOX"/*) rm -rf -- "${2#*::}" ;; esac
    fi
    shift
  done
fi
if [ -f "$d/$key.json" ]; then cat "$d/$key.json"; else echo '{"ok": true, "result": {}}'; fi
grep -q '"ok": *false' "$d/$key.json" 2>/dev/null && exit 1
exit 0
"""

# A <fake>/<key>.fail file makes that call exit 1 with the file's text on stderr (key
# gh_comments for the comments listing, else gh_<sub1>_<sub2>). <key>.sleep holding N
# makes it hang N seconds, <key>.stderr is written to stderr, <key>.hook is run (bash)
# first.
FAKE_GH = r"""#!/usr/bin/env bash
d="$FAKE_DIR"
printf '%s\n' "$*" >>"$d/gh_calls.log"
# With <fake>/gh_issue_close_sets_closed, issue close closes the Issue (issue view then
# answers CLOSED) even when the call itself fails.
if [ "$1 $2" = "issue close" ] && [ -f "$d/gh_issue_close_sets_closed" ]; then
  echo '{"state": "CLOSED"}' >"$d/gh_issue_view.json"
fi
# sweep.sh's Issue state (#941): api repos/<owner>/<repo>/issues/<n> answers
# <fake>/gh_issue_<n>.json and fails without one.
if [ "$1" = api ] && [[ "${2:-}" =~ ^repos/[^/]+/[^/]+/issues/([0-9]+)$ ]]; then
  f="$d/gh_issue_${BASH_REMATCH[1]}.json"
  [ -f "$f" ] && { cat "$f"; exit 0; }
  echo "HTTP 404: Not Found" >&2; exit 1
fi
# close_task.sh's AC check (#1275): issue view --json body answers <fake>/gh_issue_body.json,
# an empty body without one; <fake>/gh_issue_body_fails makes it exit 1.
if [ "$1 $2" = "issue view" ] && [[ " $* " == *" --json body "* ]]; then
  [ -f "$d/gh_issue_body_fails" ] && exit 1
  if [ -f "$d/gh_issue_body.json" ]; then cat "$d/gh_issue_body.json"; else echo '{"body": ""}'; fi
  exit 0
fi
# close_task.sh's evidence check (#1545): the comments of Issue or PR n answer
# <fake>/gh_comments_<n>.json when the test wrote one; <fake>/gh_comments_<n>.fail makes
# that one listing exit 1.
if [ "$1" = api ] && [[ "${2:-}" =~ ^repos/[^/]+/[^/]+/issues/([0-9]+)/comments ]]; then
  n="${BASH_REMATCH[1]}"
  [ -f "$d/gh_comments_$n.fail" ] && { cat "$d/gh_comments_$n.fail" >&2; exit 1; }
  if [ -f "$d/gh_comments_$n.json" ] && [ ! -f "$d/gh_comments.fail" ]; then
    cat "$d/gh_comments_$n.json"; exit 0
  fi
fi
case "$1 $2" in "api repos/"*) k=gh_comments ;; *) k="gh_$1_$2" ;; esac
[ -f "$d/$k.hook" ] && bash "$d/$k.hook"
[ -f "$d/$k.sleep" ] && sleep "$(cat "$d/$k.sleep")"
[ -f "$d/$k.stderr" ] && cat "$d/$k.stderr" >&2
[ -f "$d/$k.fail" ] && { cat "$d/$k.fail" >&2; exit 1; }
case "$1 $2" in
  "api graphql")
    case "$*" in
      *addProjectV2ItemById*) echo "ITEM-NEW" ;;
      *updateProjectV2ItemFieldValue*) cat "$d/board_item.txt" 2>/dev/null || echo "ITEM-1" ;;
      # patrol.sh's open Issues and PRs with their comments (#401); with
      # gh_questions_partial the answer is printed and the exit is 1, as gh does for a
      # partial answer (data and errors, #727)
      # patrol.sh --overview's backfill of the threads over a page (#804)
      *OverviewBackfill*) [ -f "$d/gh_backfill_fails" ] && exit 1
        cat "$d/gh_backfill.json" 2>/dev/null || echo '{}' ;;
      *OpenQuestions*) [ -f "$d/gh_questions_fails" ] && exit 1
        cat "$d/gh_questions.json" 2>/dev/null || echo '{}'
        if [ -f "$d/gh_questions_partial" ]; then exit 1; fi ;;
      *) cat "$d/gh_board.json" ;;
    esac ;;
  "api repos/"*) cat "$d/gh_comments.json" 2>/dev/null || echo '[]' ;;
  # run list --branch B answers from gh_run_list_<B, / as _>.json when the test wrote
  # one, else from gh_run_list.json; with --commit, from gh_run_list_commit.json first
  # (#542), and gh_run_list_commit_fails makes that call exit 1.
  "run list")
    b="" c="" prev=""
    for a in "$@"; do
      [ "$prev" = --branch ] && b="$a"; [ "$prev" = --commit ] && c="$a"; prev="$a"
    done
    [ -n "$c" ] && [ -f "$d/gh_run_list_commit_fails" ] && exit 1
    f="$d/gh_run_list_commit.json"
    [ -n "$c" ] && [ -f "$f" ] || f="$d/gh_run_list_$(printf '%s' "$b" | tr / _).json"
    [ -f "$f" ] || f="$d/gh_run_list.json"
    if [ -f "$f" ]; then cat "$f"; else echo '[]'; fi ;;
  # <fake>/gh_<sub1>_<sub2>_fails makes that call exit 1.
  *) key="gh_$1_$2"; [ -f "$d/${key}_fails" ] && exit 1
     [ -f "$d/$key.json" ] && cat "$d/$key.json" || echo '[]' ;;
esac
"""

# git -C <dir> <subcommand> ...: branches live in <fake>/branches.txt, one per line, and
# rev-parse answers from <fake>/refs.txt ("<ref> <sha>" lines; $FAKE_SHA when unlisted).
# branch -D fails when <fake>/git_branch_in_use exists (the branch stays), and when
# <fake>/git_branch_gone_at_delete exists it fails with the branch already gone: orca
# worktree rm deleted it after close_task's show-ref had seen it (#290). With
# <fake>/git_unreadable_after_delete, show-ref answers 128 (git could not read the repo)
# once branch -D has run. The master index (#704): symbolic-ref HEAD answers
# <fake>/git_head_branch.txt (default master); merge (the management checkout's
# fast-forward) fails when <fake>/git_merge_fails exists, else runs <fake>/git_merge.hook (bash); diff --name-only prints
# <fake>/git_diff.txt (default tools/ops/close_task.sh); rev-list --merges prints
# <fake>/git_merges.txt (default MERGE_SHA).
FAKE_GIT = r"""#!/usr/bin/env bash
d="$FAKE_DIR"
printf '%s\n' "$*" >>"$d/git_calls.log"
[ "$1" = -C ] && shift 2
[ "$1" = -c ] && shift 2
touch "$d/branches.txt"
case "$1" in
  fetch) exit 0 ;;
  symbolic-ref) if [ -f "$d/git_head_branch.txt" ]; then cat "$d/git_head_branch.txt"; else echo master; fi ;;
  merge)
    [ -f "$d/git_merge_fails" ] && { echo "fatal: Not possible to fast-forward" >&2; exit 128; }
    [ -f "$d/git_merge.hook" ] && bash "$d/git_merge.hook"
    exit 0 ;;
  diff) if [ -f "$d/git_diff.txt" ]; then cat "$d/git_diff.txt"; else echo tools/ops/close_task.sh; fi ;;
  rev-parse)
    if [ "$2" = HEAD ] && [ -f "$d/worktree_head.txt" ]; then cat "$d/worktree_head.txt"; exit 0; fi
    sha="$(awk -v r="$2" '$1 == r { print $2 }' "$d/refs.txt" 2>/dev/null)"
    echo "${sha:-$FAKE_SHA}" ;;
  show-ref)
    [ -f "$d/git_unreadable_after_delete" ] && [ -f "$d/git_branch_D_ran" ] && exit 128
    grep -qxF "${4#refs/heads/}" "$d/branches.txt"; exit ;;
  for-each-ref) pat="${*: -1}"; pat="${pat#refs/heads/}"; grep -x "${pat%\*}.*" "$d/branches.txt" || true ;;
  branch)
    if [ "$2" = -m ]; then
      grep -vxF "$3" "$d/branches.txt" >"$d/b.tmp"; echo "$4" >>"$d/b.tmp"; mv "$d/b.tmp" "$d/branches.txt"
    elif [ "$2" = -D ]; then
      touch "$d/git_branch_D_ran"
      if [ -f "$d/git_branch_in_use" ]; then
        echo "error: cannot delete branch '$3' used by worktree at '$d'" >&2; exit 1
      fi
      grep -vxF "$3" "$d/branches.txt" >"$d/b.tmp"; mv "$d/b.tmp" "$d/branches.txt"
      if [ -f "$d/git_branch_gone_at_delete" ]; then
        echo "error: branch '$3' not found." >&2; exit 1
      fi
    fi ;;
  # merge-base --is-ancestor A B: exit code from <fake>/git_ancestor_exit_<A> when the test
  # wrote one (A a sha, or a branch: refs/heads/ dropped, / as _), else from
  # <fake>/git_ancestor_exit (default 0).
  merge-base)
    a="${3#refs/heads/}"; a="${a//\//_}"
    [ -f "$d/git_ancestor_exit_$a" ] && exit "$(cat "$d/git_ancestor_exit_$a")"
    exit "$(cat "$d/git_ancestor_exit" 2>/dev/null || echo 0)" ;;
  rev-list)
    case " $* " in
      *" --merges "*) if [ -f "$d/git_merges.txt" ]; then cat "$d/git_merges.txt"; else echo "$FAKE_MERGE_SHA"; fi ;;
      *) cat "$d/git_rev_list.txt" 2>/dev/null ;;
    esac
    exit 0 ;;
  status) cat "$d/git_status.txt" 2>/dev/null ;;
  # grep (close_task.sh's evidence check, #1545): <fake>/git_grep.txt, as git grep -n of a
  # tree prints it; none is no match (exit 1); git_grep_fails is exit 128.
  grep)
    [ -f "$d/git_grep_fails" ] && { echo "fatal: bad revision" >&2; exit 128; }
    [ -f "$d/git_grep.txt" ] || exit 1
    cat "$d/git_grep.txt"; exit 0 ;;
  # worktree list: <fake>/git_worktrees.txt, else this checkout alone (real git always
  # lists it); git_worktree_fails makes it fail.
  worktree)
    [ "$2" = list ] || exit 0
    [ -f "$d/git_worktree_fails" ] && { echo "fatal: not a git repository" >&2; exit 128; }
    if [ -f "$d/git_worktrees.txt" ]; then
      cat "$d/git_worktrees.txt"
    else
      printf 'worktree %s\nHEAD %s\nbranch refs/heads/master\n\n' "$SANDBOX/repo" "$FAKE_SHA"
    fi
    exit 0 ;;
esac
exit 0
"""


# docker: containers, images, volumes and networks live in <fake>/docker_<kind>.tsv
# ("NAME STATE IMAGE MOUNTS NETWORKS [PROJECT]", "REPOSITORY TAG", "NAME", "NAME";
# tab-separated; PROJECT is the compose project label, #941), and
# the listings print them with the kind in front, as docker_listing's --format asks. rm, rmi,
# volume rm and network rm delete the line, and fail for a resource that is not there or is
# listed in <fake>/docker_fails.txt. <fake>/docker_missing answers 127 (no docker command),
# <fake>/docker_down 1 (no daemon), <fake>/docker_hangs never answers.
FAKE_DOCKER = r"""#!/usr/bin/env bash
d="$FAKE_DIR"
printf '%s\n' "$*" >>"$d/docker_calls.log"
[ -f "$d/docker_missing" ] && exit 127
[ -f "$d/docker_hangs" ] && exec sleep 60
if [ -f "$d/docker_down" ]; then echo "Cannot connect to the Docker daemon" >&2; exit 1; fi
list() { [ ! -f "$d/docker_$2.tsv" ] || sed "s/^/$1\t/" "$d/docker_$2.tsv"; }
drop() {
  f="$d/docker_$1.tsv"
  if grep -qxF -- "$2" "$d/docker_fails.txt" 2>/dev/null; then echo "Error: $2 is in use" >&2; exit 1; fi
  awk -F '\t' -v k="$2" -v image="${3:-}" '(image ? $1 ":" $2 : $1) == k { found = 1; next } { print }
    END { exit !found }' "$f" >"$f.tmp" 2>/dev/null || { rm -f "$f.tmp"; echo "Error: no such $1: $2" >&2; exit 1; }
  mv "$f.tmp" "$f"
}
case "$*" in
  # #1740: the running scheduler's id, and what the exec in it prints
  "ps "*"label=com.docker.compose.service=scheduler"*) cat "$d/docker_scheduler.txt" 2>/dev/null ;;
  "exec "*) cat "$d/docker_exec.txt" 2>/dev/null || exit 1 ;;
esac
case "$1 ${2:-}" in
  "ps "*) list container containers ;;
  "images "*) list image images ;;
  "volume ls") list volume volumes ;;
  "network ls") list network networks ;;
  "rm "*) drop containers "$2" ;;
  "rmi "*) drop images "$2" 1 ;;
  "volume rm") drop volumes "$3" ;;
  "network rm") drop networks "$3" ;;
esac
exit 0
"""


# claude and codex on the host (#1740): --version prints <fake>/<name>_version.txt and fails
# without it, so no test runs the machine's own; any other call fails.
FAKE_CLI = r"""#!/usr/bin/env bash
[ "$*" = --version ] && cat "$FAKE_DIR/$(basename "$0")_version.txt" 2>/dev/null
"""


# The codebase-memory same-engine CLI (#704), `cbm cli --json TOOL` with the arguments on
# stdin, as coordinator_lib.sh's cbm_call runs it: every run of dispatch.sh and close_task.sh
# gets this fake (STOCK_CBM_CLI), never the real engine or its cache. It logs each call as
# a JSON line in <fake>/cbm_calls.log, prints the daemon's level=/hint: lines and then the
# envelope, as the real one does. State and answers, all in <fake>:
#   cbm_indexed_at.txt     the index's indexed_at (default 2099-01-01T00:00:00Z)
#   cbm_not_tracked.txt    repo paths the index has no record of (index_repository records
#                          them, unless cbm_not_tracked_stays exists)
#   cbm_unsupported.txt    suffixes the engine never records (.txt and the like)
#   cbm_excluded.txt       paths answered with status "excluded"
#   cbm_index_no_bump      index_repository leaves indexed_at as it was (only mtimes
#                          changed), unless delete_project ran first
#   cbm_index_fails        index_repository answers isError
#   cbm_index_busy.txt     the next N index_repository calls answer the engine's "another
#                          index operation ... active" isError (N counts down; #766);
#                          index_status says ready all the while
#   cbm_busy_after_delete  cbm_index_busy.txt counts only once delete_project ran
#   cbm_root.txt           index_status's root_path (default the sandbox repo)
#   cbm_no_project         index_status answers "project not found" (also after
#                          delete_project, until index_repository builds it again)
#   cbm_<tool>.raw / .rc   the whole output and exit code of that tool, as written
#   cbm_<tool>.sleep       seconds that tool hangs first
# A path that is not a file in the sandbox repo answers freshness "missing"; one the index
# records answers "metadata_changed", as engine 0.10.8 does for unchanged files.
FAKE_CBM_PY = r"""
import json, os, sys, time
d = os.environ["FAKE_DIR"]
repo = os.environ["FAKE_REPO"]
tool = sys.argv[3] if len(sys.argv) > 3 else ""
args = json.loads(sys.stdin.read() or "{}")
with open(os.path.join(d, "cbm_calls.log"), "a", encoding="utf-8") as log:
    log.write(json.dumps({"tool": tool, "args": args}) + "\n")
def at(name):
    return os.path.join(d, name)
def lines(name):
    try:
        with open(at(name), encoding="utf-8") as f:
            return [x.strip() for x in f if x.strip()]
    except FileNotFoundError:
        return []
def text(name, default):
    v = lines(name)
    return v[0] if v else default
if os.path.exists(at(f"cbm_{tool}.sleep")):
    time.sleep(float(text(f"cbm_{tool}.sleep", "0")))
sys.stderr.write("level=info msg=mem.init budget_mb=1\nhint: fake daemon\n")
if os.path.exists(at(f"cbm_{tool}.raw")):
    with open(at(f"cbm_{tool}.raw"), encoding="utf-8") as f:
        sys.stdout.write(f.read())
    sys.exit(int(text(f"cbm_{tool}.rc", "0")))
def answer(obj=None, error=None, table=None):
    if error:
        body = {"error": error}
        out = {"content": [{"type": "text", "text": json.dumps(body)}],
               "structuredContent": body, "isError": True}
    elif table is not None:
        t = f"rows: {len(table)}  (cols: f.file_path)\n" + "".join(f"  {v}\n" for v in table) + f"total: {len(table)}\n"
        out = {"content": [{"type": "text", "text": t}], "isError": False}
    else:
        out = {"content": [{"type": "text", "text": json.dumps(obj)}],
               "structuredContent": obj, "isError": False}
    print(json.dumps(out))
    sys.exit(0)
def unsupported(p):
    name = p.rsplit("/", 1)[-1]
    suffix = "." + name.rsplit(".", 1)[1] if "." in name.lstrip(".") else name
    return suffix in lines("cbm_unsupported.txt")
def tracked():
    out = []
    missing = set(lines("cbm_not_tracked.txt"))
    for top, dirs, files in os.walk(repo):
        dirs[:] = [x for x in dirs if x != ".git"]
        for f in files:
            p = os.path.relpath(os.path.join(top, f), repo).replace(os.sep, "/")
            if p not in missing and not unsupported(p):
                out.append(p)
    return sorted(out)
project = "C-Users-me-Desktop-stock-lab"
if tool == "index_status":
    if os.path.exists(at("cbm_no_project")) or os.path.exists(at("cbm_deleted")):
        answer(error="project not found or not indexed")
    answer({"project": project, "status": "ready", "root_path": text("cbm_root.txt", repo)})
if tool == "delete_project":
    open(at("cbm_deleted"), "w").close()
    answer({"project": project, "status": "deleted"})
if tool == "index_repository":
    if os.path.exists(at("cbm_index_fails")):
        answer(error="index failed: disk full")
    busy = int(text("cbm_index_busy.txt", "0"))
    if busy > 0 and (os.path.exists(at("cbm_deleted")) or not os.path.exists(at("cbm_busy_after_delete"))):
        with open(at("cbm_index_busy.txt"), "w", encoding="utf-8") as f:
            f.write(f"{busy - 1}\n")
        answer(error="another index operation for this project is active with different options")
    if os.path.exists(at("cbm_deleted")) or not os.path.exists(at("cbm_index_no_bump")):
        with open(at("cbm_indexed_at.txt"), "w", encoding="utf-8") as f:
            f.write(text("cbm_indexed_at_new.txt", "2099-01-01T00:00:00Z"))
    if os.path.exists(at("cbm_deleted")):
        os.remove(at("cbm_deleted"))
    if not os.path.exists(at("cbm_not_tracked_stays")) and os.path.exists(at("cbm_not_tracked.txt")):
        os.remove(at("cbm_not_tracked.txt"))
    answer({"project": args.get("name"), "status": "indexed", "nodes": 1})
if tool == "query_graph":
    answer(table=tracked())
if tool == "check_index_coverage":
    known = set(tracked())
    excluded = set(lines("cbm_excluded.txt"))
    paths = []
    for p in args.get("paths") or []:
        if p in excluded:
            status, fresh = "excluded", "not_tracked"
        elif not os.path.isfile(os.path.join(repo, p)):
            status, fresh = "no_recorded_issue", "missing"
        elif p in known:
            status, fresh = "no_recorded_issue", "metadata_changed"
        else:
            status, fresh = "no_recorded_issue", "not_tracked"
        paths.append({"requested_path": p, "path": p, "status": status, "freshness": fresh})
    answer({"project": args.get("project"), "signal": "best_effort",
            "indexed_at": text("cbm_indexed_at.txt", "2099-01-01T00:00:00Z"), "paths": paths})
answer(error=f"unknown tool {tool}")
"""
FAKE_CBM = r"""#!/usr/bin/env bash
exec "$STOCK_PYTHON" -X utf8 "$FAKE_DIR/fake_cbm.py" "$@"
"""


def _ok(result: dict) -> dict:
    return {"ok": True, "result": result}


class Harness:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.bin = root / "bin"
        self.fake = root / "fake"
        self.data = root / "data"
        self.home = root / "home"
        # TEMP and TMP of every script run (#472): close_task.sh deletes Claude Code
        # scratchpads under $TEMP/claude, so no run may see the real Temp.
        self.temp = root / "temp"
        # The Claude Code memory directory the runs check (#705), never the real one.
        self.memory = root / "memory"
        # The scripts run from a copy, so repo_root is this sandbox, not the checkout.
        self.repo = root / "repo"
        self.ops = self.repo / "tools" / "ops"
        for directory in (
            self.bin,
            self.fake,
            self.data / "logs" / "compactions",
            self.home,
            self.temp,
            self.memory,
            self.ops,
            self.repo / ".git",
        ):
            directory.mkdir(parents=True, exist_ok=True)
        (self.memory / "MEMORY.md").write_text(MEMORY_INDEX, encoding="utf-8")
        (self.memory / "sandbox-memory.md").write_text(MEMORY_FILE, encoding="utf-8")
        for name in SCRIPTS:
            shutil.copyfile(OPS / name, self.ops / name)
        for name, body in (
            ("orca", FAKE_ORCA),
            ("gh", FAKE_GH),
            ("git", FAKE_GIT),
            ("docker", FAKE_DOCKER),
            ("cbm", FAKE_CBM),
            ("claude", FAKE_CLI),
            ("codex", FAKE_CLI),
        ):
            path = self.bin / name
            path.write_text(body, encoding="utf-8", newline="\n")
            path.chmod(0o755)
        self.answer(
            "orca_repo_list",
            _ok(
                {
                    "repos": [
                        {
                            "id": REPO_ID,
                            "gitRemoteIdentity": {
                                "canonicalKey": "github.com/YiCheng0608/stock-lab"
                            },
                        }
                    ]
                }
            ),
        )
        self.answer("gh_board", _board(item="ITEM-1"))
        (self.fake / "fake_cbm.py").write_text(
            FAKE_CBM_PY, encoding="utf-8", newline="\n"
        )

    def integration_branches(self, *names: str) -> None:
        """Set integration_branches in the sandbox copy of close_task.sh (#428)."""
        path = self.ops / "close_task.sh"
        text, count = re.subn(
            r"^integration_branches=\(.*\)$",
            f"integration_branches=({' '.join(names)})",
            path.read_text(encoding="utf-8"),
            flags=re.M,
        )
        assert count == 1, "close_task.sh has no integration_branches=(...) line"
        path.write_text(text, encoding="utf-8", newline="\n")

    def answer(self, key: str, value) -> None:
        (self.fake / f"{key}.json").write_text(
            json.dumps(value, ensure_ascii=False), encoding="utf-8"
        )

    def write(self, name: str, text: str) -> None:
        (self.fake / name).write_text(text, encoding="utf-8", newline="\n")

    def calls(self, name: str) -> list[str]:
        path = self.fake / f"{name}_calls.log"
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def branches(self) -> list[str]:
        path = self.fake / "branches.txt"
        return path.read_text(encoding="utf-8").split() if path.exists() else []

    def run(self, script: str, *args: str, **env: str) -> subprocess.CompletedProcess:
        return self.run_bash(
            'exec bash "$@"', (self.ops / script).as_posix(), *args, **env
        )

    def run_bash(
        self, code: str, *args: str, **env: str
    ) -> subprocess.CompletedProcess:
        base = {
            k: v
            for k, v in os.environ.items()
            # CLAUDE_CONFIG_DIR (#710): patrol.sh finds the transcript under it, and only
            # a sandbox one may be read.
            if not k.startswith(
                ("STOCK_", "ORCA_", "CODEX_", "CLAUDE_CODE_", "CLAUDE_CONFIG_DIR")
            )
        }
        base.update(
            PATH=str(self.bin) + os.pathsep + base.get("PATH", ""),
            FAKE_DIR=self.fake.as_posix(),
            FAKE_BIN=_bash_path(self.bin),
            FAKE_SHA=SHA,
            SANDBOX=self.root.as_posix(),
            HOME=self.home.as_posix(),
            TEMP=self.temp.as_posix(),
            # Where close_task.sh looks on macOS when TEMP is unset: never the real one.
            STOCK_CLAUDE_TMP_ROOT=(self.temp / "no-claude-tmp").as_posix(),
            TMP=self.temp.as_posix(),
            # mktemp and Python's tempfile read TMPDIR (#1440 review): the sandbox's too.
            TMPDIR=self.temp.as_posix(),
            STOCK_DATA_DIR=self.data.as_posix(),
            STOCK_MEMORY_DIR=self.memory.as_posix(),
            STOCK_PYTHON=Path(sys.executable).as_posix(),
            PATROL_NOW=str(NOW),
            # A port nothing listens on: patrol.sh reports no wake listener, whatever
            # runs on this machine (test_wake_listener starts its own).
            WAKE_LISTENER_PORT=str(NO_LISTENER_PORT),
            # A listener started here talks to the fake orca, never to a real one.
            STOCK_WAKE_TEST="1",
            WAKE_LISTENER_ORCA=(self.bin / "orca").as_posix(),
            # The codebase-memory CLI (#704): the fake, over the sandbox repository.
            STOCK_CBM_CLI=(self.bin / "cbm").as_posix(),
            # The default is named after the management checkout's path (cbm_default_project);
            # the fake answers for this one name.
            STOCK_CBM_PROJECT=CBM_PROJECT,
            FAKE_REPO=self.repo.as_posix(),
            FAKE_MERGE_SHA=MERGE_SHA,
            # close_task.sh's host sweep (#941) has its own tests, which turn it on.
            STOCK_SWEEP="off",
        )
        base.update(env)
        # Git for Windows' bin/bash.exe puts /mingw64/bin (the real git) in front of PATH,
        # so the fake bin directory is put first again inside bash.
        return subprocess.run(
            [BASH, "-c", f'PATH="$FAKE_BIN:$PATH"; {code}', "bash", *args],
            env=base,
            cwd=self.root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
        )

    def close_task(self, *dirs: Path, **env: str) -> subprocess.CompletedProcess:
        args: list[str] = []
        for path in dirs:
            # Only sandbox paths ever reach close_task.sh (see the module docstring).
            assert path.resolve().is_relative_to(self.root.resolve()), path
            args += ["--extra-dir", path.as_posix()]
        return self.run("close_task.sh", "282", *args, **env)


def _board(item: str | None) -> dict:
    field = {
        "id": "FIELD-1",
        "options": [
            {"id": "OPT-TODO", "name": "待辦"},
            {"id": "OPT-DEV", "name": "開發中"},
            {"id": "OPT-DONE", "name": "完成"},
        ],
    }
    project = {"id": "PROJ-1", "number": 1, "field": field}
    nodes = [{"id": item, "project": project}] if item else []
    return {
        "data": {
            "repository": {
                "issue": {"id": "ISSUE-NODE", "projectItems": {"nodes": nodes}}
            },
            "user": {"projectV2": {"id": "PROJ-1", "field": field}},
        }
    }


def _json_line(result: subprocess.CompletedProcess) -> dict:
    return json.loads(result.stdout.strip().splitlines()[-1])


@pytest.fixture
def h(tmp_path) -> Harness:
    return Harness(tmp_path)


# --- dispatch.sh -------------------------------------------------------------------


@pytest.fixture
def dispatch(h: Harness) -> Harness:
    wt = h.root / "wt" / "task-282-dryrun"
    wt.mkdir(parents=True)
    h.answer(
        "orca_worktree_create",
        _ok(
            {
                "worktree": {
                    "path": wt.as_posix(),
                    "branch": "refs/heads/YiCheng0608/task-282-dryrun",
                }
            }
        ),
    )
    h.answer("orca_terminal_create", _ok({"terminal": {"handle": "term_new"}}))
    h.answer(
        "orca_terminal_wait",
        _ok(
            {"wait": {"handle": "term_new", "condition": "tui-idle", "satisfied": True}}
        ),
    )
    h.answer(
        "orca_terminal_send",
        _ok(
            {
                "send": {
                    "accepted": True,
                    "prompt": {"stages": ["input_accepted", "turn_started"]},
                }
            }
        ),
    )
    h.answer(
        "orca_terminal_read",
        _ok({"terminal": {"tail": ["❯ 你好"], "source": "screen"}}),
    )
    task = h.root / "task.md"
    # Over the old 30,000-byte limit, with quotes, $, backticks and CRLF line ends: none of
    # it reaches the terminal, only the path does (#315).
    task.write_bytes(
        (
            "你是 #282 的工程師。\r\n"
            + 'AC-1：引號 " 錢號 $HOME $(id) 反引號 `id` 不得展開。\r\n' * 600
            + "最後一行：只回覆「收到」。\r\n"
        ).encode()
    )
    assert task.stat().st_size > 30000
    h.task = task
    return h


def _dispatch(h: Harness, task: str | None = None) -> subprocess.CompletedProcess:
    return h.run(
        "dispatch.sh", "282", "dryrun", "--task-file", task or h.task.as_posix()
    )


def _settings(folder: str) -> str:
    """claude's --settings for the task directory (#835), as dispatch.sh writes it."""
    return json.dumps(
        {"permissions": {"additionalDirectories": [folder]}}, separators=(",", ":")
    )


def _notice(path: str) -> str:
    return (
        f"請用 Read 工具讀取任務檔 {path}（UTF-8），依其內容開工；"
        "開工留言回貼任務檔裡的 Issue 連結與 AC 數。"
    )


def test_dispatch_sends_only_after_tui_idle_is_satisfied(dispatch: Harness) -> None:
    result = _dispatch(dispatch)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert line["sent"] is True and line["turn_started"] is True
    assert line["branch"] == "task/282-dryrun" and line["head"] == SHA
    assert line["terminal"] == "term_new" and line["board"] == "開發中"
    orca = dispatch.calls("orca")
    create = next(c for c in orca if c.startswith("worktree create"))
    assert "--no-parent" in create and "--setup skip" in create
    assert f"--repo id:{REPO_ID}" in create
    wait = next(i for i, c in enumerate(orca) if c.startswith("terminal wait"))
    send = next(i for i, c in enumerate(orca) if c.startswith("terminal send"))
    assert wait < send
    assert "--for tui-idle --timeout-ms 60000" in orca[wait]
    assert "--timeout " not in orca[wait]
    sent = (dispatch.fake / "sent_text.txt").read_bytes().decode("utf-8")
    assert sent == _notice(dispatch.task.as_posix())
    assert line["task_file"] == dispatch.task.as_posix()
    terminal = next(c for c in orca if c.startswith("terminal create"))
    assert terminal.endswith(
        f"{ORCA_SHELL}--command COMPOSE_PROJECT_NAME=task-282"
        " CLAUDE_CODE_DISABLE_BG_SHELL_PRESSURE_REAP=1 claude"
        " --model opus --effort medium"
        f" --settings '{_settings(dispatch.root.as_posix())}' --json"
    )
    assert "--add-dir" not in terminal
    # The same string in the JSON, for a resume to copy (review 6934849677 suggestion 3).
    assert line["settings"] == _settings(dispatch.root.as_posix())
    # The screen is read for a menu after the wait and before the send (#835).
    screen = next(i for i, c in enumerate(orca) if "--screen" in c)
    assert orca[screen].startswith("terminal read --terminal term_new")
    assert wait < screen < send
    assert "branch -m YiCheng0608/task-282-dryrun task/282-dryrun" in " ".join(
        dispatch.calls("git")
    )
    update = [c for c in dispatch.calls("gh") if "updateProjectV2ItemFieldValue" in c]
    assert len(update) == 1 and "o=OPT-DEV" in update[0] and "i=ITEM-1" in update[0]


def test_dispatch_starts_claude_with_the_task_compose_project(
    dispatch: Harness,
) -> None:
    """AC-3 (#339): the terminal's claude runs with COMPOSE_PROJECT_NAME=task-<issue>, not
    the coordinator's, and (#595) with Claude Code's reaping of background shells under
    memory pressure turned off."""
    claude = dispatch.bin / "claude"
    claude.write_text(
        "#!/usr/bin/env bash\n"
        'printf "%s|%s|%s" "$COMPOSE_PROJECT_NAME"'
        ' "${CLAUDE_CODE_DISABLE_BG_SHELL_PRESSURE_REAP:-}" "$*" >"$FAKE_DIR/claude.txt"\n',
        encoding="utf-8",
        newline="\n",
    )
    claude.chmod(0o755)
    dispatch.write("run_terminal_command", "")
    result = dispatch.run(
        "dispatch.sh",
        "282",
        "dryrun",
        "--task-file",
        dispatch.task.as_posix(),
        COMPOSE_PROJECT_NAME="stock-lab",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    ran = (dispatch.fake / "claude.txt").read_text(encoding="utf-8")
    assert ran == (
        "task-282|1|--model opus --effort medium"
        f" --settings {_settings(dispatch.task.parent.as_posix())}"
    )
    # The prefix is POSIX syntax: on Windows the terminal's shell is Git Bash whatever Orca's
    # default; elsewhere Orca takes no --shell and spawns the login shell.
    (create,) = [c for c in dispatch.calls("orca") if c.startswith("terminal create")]
    assert f" {ORCA_SHELL}--command " in create
    assert ("--shell" in create) == (os.name == "nt")


def test_dispatch_sends_one_line_with_the_path_and_none_of_the_task_text(
    dispatch: Harness,
) -> None:
    """#315 AC-2: the terminal gets one sentence and the path, never the task text."""
    result = _dispatch(dispatch)
    assert result.returncode == 0, result.stdout + result.stderr
    sends = [c for c in dispatch.calls("orca") if c.startswith("terminal send")]
    assert len(sends) == 1
    sent = (dispatch.fake / "sent_text.txt").read_bytes().decode("utf-8")
    assert "\n" not in sent and "\r" not in sent
    body = dispatch.task.read_text(encoding="utf-8").splitlines()
    for line in body:
        assert line not in sent and line not in sends[0]
    assert sent.replace(dispatch.task.as_posix(), "<path>") == _notice("<path>")


def test_dispatch_sends_the_absolute_path_of_a_relative_task_file(
    dispatch: Harness,
) -> None:
    """The engineer session runs in the new worktree, so a relative path would miss."""
    result = _dispatch(dispatch, "task.md")  # the scripts run with cwd = sandbox root
    assert result.returncode == 0, result.stdout + result.stderr
    sent = (dispatch.fake / "sent_text.txt").read_bytes().decode("utf-8")
    assert sent == _notice(dispatch.task.as_posix())


def test_dispatch_lets_claude_read_a_task_file_under_spaces_and_cjk(
    dispatch: Harness,
) -> None:
    """#327 review A: a space or CJK in the directory reaches claude whole; since #835
    it is in the single-quoted --settings JSON, the CJK as \\u escapes (only ASCII is
    typed for it), and claude gets back the directory as it is."""
    folder = dispatch.root / "t282" / "任務 檔"
    folder.mkdir(parents=True)
    task = folder / "task.md"
    shutil.copyfile(dispatch.task, task)
    claude = dispatch.bin / "claude"
    claude.write_text(
        "#!/usr/bin/env bash\n"
        'while [ $# -gt 0 ]; do [ "$1" = --settings ] && printf %s "$2"'
        ' >"$FAKE_DIR/settings.json"; shift; done\n',
        encoding="utf-8",
        newline="\n",
    )
    claude.chmod(0o755)
    dispatch.write("run_terminal_command", "")
    result = _dispatch(dispatch, task.as_posix())
    assert result.returncode == 0, result.stdout + result.stderr
    terminal = next(
        c for c in dispatch.calls("orca") if c.startswith("terminal create")
    )
    assert f"--settings '{_settings(folder.as_posix())}' --json" in terminal
    assert "任務" not in terminal and "\\u4efb\\u52d9 \\u6a94" in terminal
    settings = json.loads((dispatch.fake / "settings.json").read_text(encoding="utf-8"))
    assert settings == {"permissions": {"additionalDirectories": [folder.as_posix()]}}
    sent = (dispatch.fake / "sent_text.txt").read_bytes().decode("utf-8")
    assert sent == _notice(task.as_posix())


@pytest.mark.parametrize(
    "where, error",
    [
        ("a\nb.md", "任務檔路徑不能有換行"),
        ("a\rb.md", "任務檔路徑不能有換行"),
        ("a$b/task.md", "任務檔目錄不能含"),
        ("a%b/task.md", "任務檔目錄不能含"),
        ("a!b/task.md", "任務檔目錄不能含"),
        ("a`b/task.md", "任務檔目錄不能含"),
        ("a'b/task.md", "任務檔目錄不能含"),
    ],
    ids=["lf", "cr", "dollar", "percent", "bang", "backtick", "single-quote"],
)
def test_dispatch_refuses_a_task_path_it_cannot_pass_on(
    dispatch: Harness, where: str, error: str
) -> None:
    """A newline would end the sent line; these characters expand in the shell that
    runs --command (cmd, PowerShell or bash). Refused before anything is created."""
    task = dispatch.root / where
    if "\n" not in where and "\r" not in where:  # Windows file names cannot hold either
        task.parent.mkdir(parents=True)
        shutil.copyfile(dispatch.task, task)
    # Through the environment: Windows splits a command-line argument at a newline.
    result = dispatch.run_bash(
        'exec bash "$1" 282 dryrun --task-file "$TASK"',
        (dispatch.ops / "dispatch.sh").as_posix(),
        TASK=task.as_posix(),
    )
    assert result.returncode == 64, result.stdout + result.stderr
    assert error in result.stderr
    assert not dispatch.calls("orca") and not dispatch.calls("git")


def test_dispatch_help_shows_the_line_it_sends(dispatch: Harness) -> None:
    """#315 AC-3: --help and WORKFLOW 任務流程第 2 步 quote the sent line. The doc is
    in BACKEND_READ_FILES (tools/ci/stock_lab_checks.py), so a change to it alone runs this test."""
    help_text = dispatch.run("dispatch.sh", "--help")
    assert help_text.returncode == 0, help_text.stderr
    assert _notice("<path>") in help_text.stdout
    assert "additionalDirectories" in help_text.stdout
    assert "30000" not in help_text.stdout
    workflow = (ROOT / "docs" / "WORKFLOW.md").read_text(encoding="utf-8")
    assert _notice("<path>") in workflow
    assert (
        '--effort <effort> --settings \'{\\"permissions\\":{\\"additionalDirectories\\":'
        '[\\"<任務檔目錄>\\"]}}\'" --json' in workflow
    )
    assert "orca terminal read --terminal <handle> --screen --json" in workflow
    # The allowance lives only in that claude process (#835 decision 6934230800): the
    # resume command carries the same --settings.
    assert (
        "claude --resume <ID> --effort <原 level> --settings"
        ' \'{"permissions":{"additionalDirectories":["<任務檔目錄>"]}}\'' in workflow
    )


# The screens a fresh session stopped at (#835): the trust menu as the coordinator read it
# when #834 was dispatched (#835 comment 6933488869, AC-1 E1), and the read-permission
# menu of a session in default mode (AC-1 E4b).
TRUST_MENU = [
    "$ claude --model claude-opus-5-5 --effort medium --add-dir"
    ' "C:/Users/YiCheng/t834/task"',
    " Adding a new directory:",
    " C:\\Users\\YiCheng\\t834\\task",
    " This session hasn't worked here before. Is this a directory you created or one"
    " you trust?",
    " Claude Code'll be able to read, edit, and execute files here. Your answer holds"
    " for this session.",
    " Security guide",
    " ❯ No, exit",
    "   Yes, add it",
    " Enter to confirm · Esc to cancel",
]
PERMISSION_MENU = [
    " Read(C:\\Users\\YiCheng\\t835\\exp\\new1\\f.md)",
    " Do you want to proceed?",
    " ❯ 1. Yes",
    "   2. Yes, allow reading from /c/Users/YiCheng/t835/exp/new1 during this session",
    "   3. No",
    " Esc to cancel · Tab to amend",
]


def _screen(tail: list[str], wrapped: list[bool] | None = None, **terminal) -> dict:
    """An `orca terminal read --screen` answer; tailRows as Orca gives them."""
    rows = [
        {"wrapped": w, "trailingSpaces": 0} for w in (wrapped or [False] * len(tail))
    ]
    return _ok(
        {"terminal": {"tail": tail, "tailRows": rows, "source": "screen"} | terminal}
    )


def _assert_not_sent(dispatch: Harness, result: subprocess.CompletedProcess) -> dict:
    line = _json_line(result)
    assert line["sent"] is False and line["turn_started"] is False
    assert not [c for c in dispatch.calls("orca") if c.startswith("terminal send")]
    assert not (dispatch.fake / "sent_text.txt").exists()
    assert not [c for c in dispatch.calls("gh") if "updateProjectV2" in c]
    return line


@pytest.mark.parametrize(
    "screen, kind",
    [(TRUST_MENU, "信任框"), (PERMISSION_MENU, "確認框")],
    ids=["trust", "permission"],
)
def test_dispatch_stops_at_a_menu_without_sending(
    dispatch: Harness, screen: list[str], kind: str
) -> None:
    """#835 AC-3: tui-idle is satisfied with the start-up trust menu open (AC-1 E1), and
    an Enter there lands on "No, exit". A menu on the screen sends nothing, not even
    Enter, and is exit 5 with the terminal and what the user is to choose, for the
    kind of menu it is (review 6934849677 suggestion 2)."""
    dispatch.answer("orca_terminal_read", _screen(screen))
    result = _dispatch(dispatch)
    assert result.returncode == 5, result.stdout + result.stderr
    line = _assert_not_sent(dispatch, result)
    assert line["terminal"] == "term_new"
    assert "term_new" in line["error"] and "#282 dryrun" in line["error"]
    assert f"停在{kind}" in line["error"]
    if screen is TRUST_MENU:
        assert "Yes, add it" in line["error"] and "No, exit" in line["error"]
    else:
        assert "Yes, add it" not in line["error"]
        assert (
            "Do you want to proceed?" in line["error"] and "3 不允許" in line["error"]
        )


@pytest.mark.parametrize(
    "tail, wrapped",
    [
        # The terminal wrapped the row: tailRows[1].wrapped says row 1 goes on row 0.
        (
            [
                " This session hasn't worked here before. Is this a directory you created or one you tr",
                "ust?",
            ],
            [False, True],
        ),
        # Claude Code broke the line itself: two rows, the words apart by the break.
        ([" Is this a directory you created or one you", "   trust?"], [False, False]),
    ],
    ids=["terminal-wrap", "tui-line-break"],
)
def test_dispatch_finds_a_mark_split_over_rows(
    dispatch: Harness, tail: list[str], wrapped: list[bool]
) -> None:
    """#835 review 6934849677 suggestion 1: a narrow pane splits "one you trust" over
    rows; the rows are joined back (wrapped) and blanks made one space before matching."""
    dispatch.answer("orca_terminal_read", _screen(tail, wrapped))
    result = _dispatch(dispatch)
    assert result.returncode == 5, result.stdout + result.stderr
    assert "one you trust" in _assert_not_sent(dispatch, result)["error"]


@pytest.mark.parametrize(
    "answer",
    [
        # Orca could not render the screen and gave the accumulated output instead, where
        # a TUI's cursor-drawn spaces are gone (orca terminal read --help).
        _screen(["Entertoconfirm·Esctocancel"], source="screen-unavailable"),
        # An older host: no source at all.
        _ok({"terminal": {"tail": ["❯ No, exit"]}}),
        _screen([]),
        _screen(["", "   ", ""]),
    ],
    ids=["screen-unavailable", "no-source", "empty", "blank-rows"],
)
def test_dispatch_does_not_send_without_a_rendered_screen(
    dispatch: Harness, answer: dict
) -> None:
    """#835 review 6934849677 must-fix 1: only a rendered screen with text on it can show
    that no menu is open; anything else is "the screen could not be read", exit 1."""
    dispatch.answer("orca_terminal_read", answer)
    result = _dispatch(dispatch)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "讀不到 terminal 畫面" in _assert_not_sent(dispatch, result)["error"]


def test_dispatch_stops_when_orca_refuses_the_send_at_a_menu(
    dispatch: Harness,
) -> None:
    """#835: a menu that opens between the read and the send: Orca refuses the text and
    Enter with agent_prompt_blocked (#720), so nothing went in; exit 5, not 3."""
    dispatch.answer(
        "orca_terminal_send",
        {"ok": False, "error": {"code": "agent_prompt_blocked", "message": "x"}},
    )
    result = _dispatch(dispatch)
    assert result.returncode == 5, result.stdout + result.stderr
    line = _json_line(result)
    assert line["sent"] is False and "agent_prompt_blocked" in line["error"]
    assert not [c for c in dispatch.calls("gh") if "updateProjectV2" in c]


def test_dispatch_does_not_send_when_the_screen_cannot_be_read(
    dispatch: Harness,
) -> None:
    """#835: with no screen there is no knowing a menu is not open: nothing is sent."""
    dispatch.answer(
        "orca_terminal_read", {"ok": False, "error": {"code": "terminal_not_found"}}
    )
    result = _dispatch(dispatch)
    assert result.returncode == 1, result.stdout + result.stderr
    assert _json_line(result)["sent"] is False
    assert not [c for c in dispatch.calls("orca") if c.startswith("terminal send")]


@pytest.mark.parametrize(
    "wait",
    [
        {"ok": False, "error": {"code": "timeout", "message": "timeout"}},
        {"ok": False, "error": {"code": "invalid_argument", "message": "Unknown flag"}},
        _ok({"wait": {"condition": "tui-idle", "satisfied": False}}),
    ],
    ids=["timeout", "bad-flag", "satisfied-false"],
)
def test_dispatch_does_not_send_when_the_terminal_is_not_ready(
    dispatch: Harness, wait: dict
) -> None:
    dispatch.answer("orca_terminal_wait", wait)
    result = _dispatch(dispatch)
    assert result.returncode == 1, result.stdout + result.stderr
    assert _json_line(result)["sent"] is False
    assert not [c for c in dispatch.calls("orca") if c.startswith("terminal send")]
    assert not (dispatch.fake / "sent_text.txt").exists()
    assert not [c for c in dispatch.calls("gh") if "updateProjectV2" in c]


def test_dispatch_reports_a_send_without_turn_started(dispatch: Harness) -> None:
    dispatch.answer(
        "orca_terminal_send",
        _ok({"send": {"accepted": True, "prompt": {"stages": ["input_accepted"]}}}),
    )
    result = _dispatch(dispatch)
    assert result.returncode == 3, result.stdout + result.stderr
    line = _json_line(result)
    assert line["sent"] is True and line["turn_started"] is False
    assert (
        len([c for c in dispatch.calls("orca") if c.startswith("terminal send")]) == 1
    )


def test_dispatch_refuses_an_existing_branch_before_creating_anything(
    dispatch: Harness,
) -> None:
    dispatch.write("branches.txt", "task/282-dryrun\n")
    result = _dispatch(dispatch)
    assert result.returncode == 1, result.stdout + result.stderr
    assert not [c for c in dispatch.calls("orca") if c.startswith("worktree create")]


def test_dispatch_no_board_leaves_the_board_alone(dispatch: Harness) -> None:
    result = dispatch.run(
        "dispatch.sh",
        "282",
        "dryrun",
        "--task-file",
        dispatch.task.as_posix(),
        "--no-board",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert _json_line(result)["board"] == "skipped"
    # The AC are read all the same (#1759); nothing of the board is.
    assert dispatch.calls("gh") == [
        "issue view 282 --repo YiCheng0608/stock-lab --json body"
    ]


def test_dispatch_adds_an_issue_missing_from_the_board(dispatch: Harness) -> None:
    dispatch.answer("gh_board", _board(item=None))
    dispatch.write("board_item.txt", "ITEM-NEW\n")
    result = _dispatch(dispatch)
    assert result.returncode == 0, result.stdout + result.stderr
    gh = dispatch.calls("gh")
    add = [c for c in gh if "addProjectV2ItemById" in c]
    assert len(add) == 1 and "c=ISSUE-NODE" in add[0]
    assert any("updateProjectV2" in c and "i=ITEM-NEW" in c for c in gh)


def _git_subcommands(h: Harness) -> list[str]:
    """The git calls without their leading ``-C <dir>``."""
    return [c.split(" ", 2)[2] if c.startswith("-C ") else c for c in h.calls("git")]


def _dispatch_from(h: Harness, base: str | None) -> subprocess.CompletedProcess:
    args = ["282", "dryrun", "--task-file", h.task.as_posix()]
    if base is not None:
        args += ["--base", base]
    return h.run("dispatch.sh", *args)


def test_dispatch_without_base_fetches_and_checks_origin_master(
    dispatch: Harness,
) -> None:
    """#332: no --base runs the commands dispatch.sh ran before --base existed."""
    dispatch.write(
        "refs.txt", f"origin/master {SHA}\norigin/{INTEGRATION} {INTEGRATION_SHA}\n"
    )
    result = _dispatch_from(dispatch, None)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert line["head"] == SHA and line["base"] == SHA
    assert _git_subcommands(dispatch) == [
        "show-ref --verify --quiet refs/heads/task/282-dryrun",
        "fetch --quiet origin master",
        "rev-parse origin/master",
        # The master index check (#704): the checkout's fast-forward to origin/master, then
        # the newest merges of the checkout and their files.
        "symbolic-ref --quiet --short HEAD",
        "status --porcelain --untracked-files=no",
        "merge --ff-only --quiet origin/master",
        "rev-list --first-parent --merges -n 5 HEAD",
        f"-c core.quotepath=false diff --name-only --diff-filter=d {MERGE_SHA}^1 {MERGE_SHA}",
        "rev-parse HEAD",
        "branch -m YiCheng0608/task-282-dryrun task/282-dryrun",
    ]
    create = [c for c in dispatch.calls("orca") if c.startswith("worktree create")]
    assert create == [
        f"worktree create --repo id:{REPO_ID} --name task-282-dryrun --no-parent "
        "--setup skip --json"
    ]


def test_dispatch_from_another_base_starts_the_worktree_at_its_tip(
    dispatch: Harness,
) -> None:
    """AC-1 (#332): --base origin/<branch> fetches it and the new HEAD is its tip."""
    dispatch.write(
        "refs.txt", f"origin/master {SHA}\norigin/{INTEGRATION} {INTEGRATION_SHA}\n"
    )
    result = _dispatch_from(dispatch, f"origin/{INTEGRATION}")
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert line["head"] == INTEGRATION_SHA and line["base"] == INTEGRATION_SHA
    assert line["sent"] is True and line["branch"] == "task/282-dryrun"
    git = _git_subcommands(dispatch)
    assert f"fetch --quiet origin {INTEGRATION}" in git
    assert f"rev-parse origin/{INTEGRATION}" in git
    assert not [c for c in git if "master" in c]
    (create,) = [c for c in dispatch.calls("orca") if c.startswith("worktree create")]
    assert create.endswith(f"--setup skip --base-branch origin/{INTEGRATION} --json")


@pytest.mark.parametrize(
    "base, worktree_head, named",
    [
        (None, INTEGRATION_SHA, "origin/master"),
        (f"origin/{INTEGRATION}", SHA, f"origin/{INTEGRATION}"),
    ],
    ids=["master-worktree-elsewhere", "integration-worktree-on-master"],
)
def test_dispatch_opens_no_terminal_when_the_worktree_is_not_at_the_base(
    dispatch: Harness, base: str | None, worktree_head: str, named: str
) -> None:
    """The HEAD check compares with the --base tip, not always origin/master (#332)."""
    dispatch.write(
        "refs.txt", f"origin/master {SHA}\norigin/{INTEGRATION} {INTEGRATION_SHA}\n"
    )
    # Orca started the worktree somewhere other than the base asked for.
    dispatch.write("worktree_head.txt", worktree_head + "\n")
    result = _dispatch_from(dispatch, base)
    assert result.returncode == 1, result.stdout + result.stderr
    assert f"HEAD 不是最新 {named}" in result.stderr
    line = _json_line(result)
    assert line["sent"] is False and line["head"] == worktree_head
    assert not [c for c in dispatch.calls("orca") if c.startswith("terminal")]
    assert not [c for c in dispatch.calls("gh") if "updateProjectV2" in c]


@pytest.mark.parametrize(
    "base",
    [
        INTEGRATION,
        "origin/",
        "origin/-x",
        "origin//x",
        "origin/x/",
        "origin/a..b",
        "origin/a b",
        "origin/a;b",
    ],
)
def test_dispatch_refuses_a_base_that_is_not_origin_branch(
    dispatch: Harness, base: str
) -> None:
    result = _dispatch_from(dispatch, base)
    assert result.returncode == 64, result.stdout + result.stderr
    assert "--base" in result.stderr
    assert not dispatch.calls("git") and not dispatch.calls("orca")


# --- close_task.sh -----------------------------------------------------------------


@pytest.fixture
def close(h: Harness):
    h.integration_branches(INTEGRATION)
    wt = h.root / "wt" / "task-282-dryrun"
    wt.mkdir(parents=True)
    (wt / "file.txt").write_text("x", encoding="utf-8")
    h.wt = wt
    h.answer(
        "orca_worktree_list",
        _ok(
            {
                "worktrees": [
                    {
                        "path": wt.as_posix(),
                        "branch": "refs/heads/task/282-dryrun",
                        "id": f"{REPO_ID}::{wt.as_posix()}",
                    },
                    {
                        "path": (h.root / "wt" / "task-2820-other").as_posix(),
                        "branch": "refs/heads/task/2820-other",
                        "id": "other",
                    },
                ]
            }
        ),
    )
    h.answer(
        "orca_terminal_list",
        _ok(
            {
                "terminals": [
                    {
                        "handle": "term_agent",
                        "worktreePath": str(wt),
                        "agentIdentity": "claude",
                        "lastOutputAt": 1,
                    },
                    {
                        "handle": "term_shell",
                        "worktreePath": wt.as_posix(),
                        "lastOutputAt": 1,
                    },
                    {
                        "handle": "term_elsewhere",
                        "worktreePath": "C:/x",
                        "lastOutputAt": 1,
                    },
                ]
            }
        ),
    )
    h.answer("orca_terminal_wait", _ok({"wait": {"satisfied": True}}))
    h.write("branches.txt", "master\ntask/282-dryrun\n")
    # Another task's worktree: --extra-dir must never reach it. (The task's own worktree
    # goes through orca worktree rm.)
    other = h.root / "wt" / "task-253-other"
    other.mkdir(parents=True)
    (other / "keep.txt").write_text("k", encoding="utf-8")
    h.other = other
    h.write(
        "git_worktrees.txt",
        f"worktree {h.repo.as_posix()}\nHEAD {SHA}\n\n"
        f"worktree {other.as_posix()}\nHEAD {SHA}\nbranch refs/heads/task/253-other\n\n"
        f"worktree {wt.as_posix()}\nHEAD {SHA}\nbranch refs/heads/task/282-dryrun\n\n",
    )
    h.answer(
        "gh_pr_list",
        [
            {
                "number": 290,
                "state": "MERGED",
                "mergeCommit": {"oid": MERGE_SHA},
                "headRefName": "task/282-dryrun",
                "baseRefName": "master",
            }
        ],
    )
    h.answer(
        "gh_run_list",
        [
            {"headSha": MERGE_SHA, "status": "completed", "conclusion": "success"},
            {"headSha": "c" * 40, "status": "completed", "conclusion": "failure"},
        ],
    )
    extra = h.root / "t282"
    (extra / "deps").mkdir(parents=True)
    (extra / "deps" / "a.txt").write_text("a", encoding="utf-8")
    target = h.root / "shared-node-modules"
    target.mkdir()
    (target / "keep.txt").write_text("keep", encoding="utf-8")
    _link(target, extra / "deps" / "node_modules")
    h.extra, h.target = extra, target
    yield h
    link = extra / "deps" / "node_modules"
    if link.is_symlink():
        link.unlink()
    elif link.is_junction():
        os.rmdir(link)


def _link(target: Path, link: Path) -> None:
    if os.name == "nt":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


DELETING = ("terminal close", "worktree rm")


def _assert_nothing_deleted(h: Harness) -> None:
    assert not [c for c in h.calls("orca") if c.startswith(DELETING)]
    assert not [c for c in h.calls("git") if " branch -D " in f" {c} " or "prune" in c]
    assert not [c for c in h.calls("gh") if "updateProjectV2" in c]
    assert not _issue_closes(h)
    assert not h.calls("docker")
    assert h.wt.is_dir() and (h.extra / "deps" / "a.txt").is_file()
    assert "task/282-dryrun" in h.branches()
    assert (h.target / "keep.txt").is_file()


def test_close_task_removes_everything_and_unlinks_junctions_first(
    close: Harness,
) -> None:
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert line["pr"] == 290 and line["merge_commit"] == MERGE_SHA
    assert line["board"] == "完成"
    orca = close.calls("orca")
    closed = [c for c in orca if c.startswith("terminal close")]
    assert [c.split()[3] for c in closed] == ["term_agent", "term_shell"]
    rm = next(i for i, c in enumerate(orca) if c.startswith("worktree rm"))
    assert all(orca.index(c) < rm for c in closed)
    assert f"--worktree {REPO_ID}::{close.wt.as_posix()} --force" in orca[rm]
    assert not close.wt.exists() and not close.extra.exists()
    assert "task/282-dryrun" not in close.branches()
    # The junction (symlink on Linux) was unlinked on its own before the tree went, and
    # what it pointed to is untouched.
    steps = line["steps"]
    unlinked = [i for i, s in enumerate(steps) if s.endswith("/deps/node_modules")]
    assert len(unlinked) == 1 and steps[unlinked[0]].startswith("unlinked:")
    assert unlinked[0] < steps.index(f"extra_removed:{close.extra.as_posix()}")
    assert (close.target / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert any("worktree prune" in c for c in close.calls("git"))
    assert any("updateProjectV2" in c and "o=OPT-DONE" in c for c in close.calls("gh"))


def test_close_task_needs_slug_when_the_issue_has_two_worktrees(close: Harness) -> None:
    second = close.root / "wt" / "task-282-coordinator-scripts"
    second.mkdir(parents=True)
    listing = json.loads((close.fake / "orca_worktree_list.json").read_text("utf-8"))
    listing["result"]["worktrees"].append(
        {
            "path": second.as_posix(),
            "branch": "refs/heads/task/282-coordinator-scripts",
            "id": f"{REPO_ID}::{second.as_posix()}",
        }
    )
    close.answer("orca_worktree_list", listing)
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "--slug" in result.stderr
    _assert_nothing_deleted(close)

    args = ("--slug", "dryrun", "--no-board", "--extra-dir", close.extra.as_posix())
    result = close.run("close_task.sh", "282", *args)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _json_line(result)["board"] == "skipped"
    assert not close.wt.exists() and second.is_dir()
    assert not [c for c in close.calls("gh") if "updateProjectV2" in c]


# --- #1219: the worktree dispatch.sh named, whatever branch it is on --------------------


def _wt_on(h: Harness, branch: str | None, *, extra_path: Path | None = None) -> None:
    """The orca listing with the task's worktree (task-282-dryrun) on BRANCH (None:
    detached); with EXTRA_PATH, that worktree stays on task/282-dryrun and EXTRA_PATH is
    a second task-282-* worktree on BRANCH."""
    listing = json.loads((h.fake / "orca_worktree_list.json").read_text("utf-8"))
    rows = listing["result"]["worktrees"]
    row = rows[0]
    if extra_path is not None:
        extra_path.mkdir(parents=True)
        row = {
            "path": extra_path.as_posix(),
            "id": f"{REPO_ID}::{extra_path.as_posix()}",
        }
        rows.append(row)
    row.pop("branch", None)
    if branch is not None:
        row["branch"] = f"refs/heads/{branch}"
    h.answer("orca_worktree_list", listing)


def test_close_task_takes_the_dispatch_worktree_on_another_branch(
    close: Harness,
) -> None:
    """AC-1 (#1219): the worktree task-282-dryrun was switched to docs/282-y for a second
    PR; it is still the task's, so it goes with its terminals and docs/282-y."""
    _wt_on(close, "docs/282-y")
    close.write("branches.txt", "master\ntask/282-dryrun\ndocs/282-y\n")
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert line["worktree"] == close.wt.as_posix()
    assert line["branch"] == "task/282-dryrun" and line["board"] == "完成"
    orca = close.calls("orca")
    assert [c.split()[3] for c in orca if c.startswith("terminal close")] == [
        "term_agent",
        "term_shell",
    ]
    assert any(c.startswith("worktree rm") for c in orca)
    assert not close.wt.exists()
    assert "task/282-dryrun" not in close.branches()
    assert "docs/282-y" not in close.branches()
    steps = line["steps"]
    assert "branch_deleted" in steps and "worktree_branch_deleted:docs/282-y" in steps
    assert "merge-base --is-ancestor refs/heads/docs/282-y origin/master" in (
        _git_subcommands(close)
    )


@pytest.mark.parametrize("state", ["branch-unmerged", "detached-unmerged"])
def test_close_task_deletes_nothing_when_the_worktrees_other_head_is_not_merged(
    close: Harness, state: str
) -> None:
    """AC-1 (#1219): the dispatch worktree on another branch (or detached) whose HEAD is
    not in origin/master: refused, nothing deleted."""
    if state == "branch-unmerged":
        _wt_on(close, "docs/282-y")
        close.write("git_ancestor_exit_docs_282-y", "1")
    else:
        _wt_on(close, None)
        close.write("worktree_head.txt", "d" * 40 + "\n")
        close.write("git_ancestor_exit_" + "d" * 40, "1")
    close.write("branches.txt", "master\ntask/282-dryrun\ndocs/282-y\n")
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "未刪除任何東西" in result.stderr and "origin/master" in result.stderr
    _assert_nothing_deleted(close)
    assert "docs/282-y" in close.branches()


@pytest.mark.parametrize(
    "slug, branch",
    [
        ("dryrun", "docs/282-y"),
        ("dryrun", None),
        (None, "docs/282-y"),
    ],
    ids=["slug-other-branch", "slug-detached", "no-slug-two-worktrees"],
)
def test_close_task_refuses_a_task_worktree_it_did_not_choose(
    close: Harness, slug: str | None, branch: str | None
) -> None:
    """AC-1 (#1219): a task-282-* worktree that is not the one to delete would stay with
    its terminals while the board says 完成: refused, nothing deleted, no board."""
    other = close.root / "wt" / "task-282-x"
    _wt_on(close, branch, extra_path=other)
    args = ["282", "--extra-dir", close.extra.as_posix()]
    if slug:
        args += ["--slug", slug]
    result = close.run("close_task.sh", *args)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "未刪除任何東西" in result.stderr
    assert other.as_posix() in result.stderr
    if slug:
        assert "沒有被選為要刪的" in result.stderr
        assert ("docs/282-y" if branch else "detached") in result.stderr
    else:
        assert "--slug" in result.stderr
    _assert_nothing_deleted(close)
    assert other.is_dir() and _json_line(result)["board"] == ""


def test_close_task_deletes_the_issues_other_merged_task_branches(
    close: Harness,
) -> None:
    """AC-1 (#1219, decision 7380941588): after task/282-dryrun's PR, task/282-a (merged,
    no worktree) goes; task/282-b (not in origin/master) and task/282-w (a worktree has
    it) stay, listed with the reason; the close is not stopped."""
    close.write(
        "branches.txt",
        "master\ntask/282-dryrun\ntask/282-a\ntask/282-b\ntask/282-w\n",
    )
    close.write("git_ancestor_exit_task_282-b", "1")
    trees = (close.fake / "git_worktrees.txt").read_text("utf-8")
    close.write(
        "git_worktrees.txt",
        trees + f"worktree {(close.root / 'elsewhere').as_posix()}\nHEAD {SHA}\n"
        "branch refs/heads/task/282-w\n\n",
    )
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert line["board"] == "完成"
    assert close.branches() == ["master", "task/282-b", "task/282-w"]
    steps = line["steps"]
    assert "other_branch_deleted:task/282-a" in steps
    assert "other_branch_kept:task/282-b:不在 origin/master" in steps
    assert "other_branch_kept:task/282-w:worktree 在用" in steps
    assert steps.index("branch_deleted") < steps.index(
        "other_branch_deleted:task/282-a"
    )


@pytest.mark.parametrize(
    "pr_list",
    [
        [],
        [{"number": 290, "state": "OPEN", "mergeCommit": None, "headRefName": "x"}],
        [{"number": 290, "state": "CLOSED", "mergeCommit": None, "headRefName": "x"}],
        # A merge commit alone is not proof: only state MERGED is.
        [
            {
                "number": 290,
                "state": "OPEN",
                "mergeCommit": {"oid": MERGE_SHA},
                "headRefName": "x",
            }
        ],
    ],
    ids=["no-pr", "open", "closed-unmerged", "open-with-merge-commit"],
)
def test_close_task_deletes_nothing_when_the_pr_is_not_merged(
    close: Harness, pr_list: list
) -> None:
    close.answer("gh_pr_list", pr_list)
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "未刪除任何東西" in result.stderr
    _assert_nothing_deleted(close)


@pytest.mark.parametrize(
    "runs",
    [
        [],
        [{"headSha": MERGE_SHA, "status": "in_progress", "conclusion": ""}],
        [{"headSha": MERGE_SHA, "status": "completed", "conclusion": "failure"}],
        [
            {"headSha": "c" * 40, "status": "completed", "conclusion": "failure"},
            {"headSha": MERGE_SHA, "status": "completed", "conclusion": "success"},
        ],
    ],
    ids=["no-run", "pending", "failure", "newer-master-run-red"],
)
def test_close_task_deletes_nothing_when_master_ci_is_not_green(
    close: Harness, runs: list
) -> None:
    close.answer("gh_run_list", runs)
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    _assert_nothing_deleted(close)


# --- #1275: the Issue's AC lines before anything is deleted ---------------------------
# #1043 and #1147 were closed by their PRs with AC lines not ticked; one AC of each was
# held for later by a commitment (c53, c128), the others were forgotten. Their AC lines
# as they read (shortened), not ticked as the PRs left them on 11/26 and 11/28; ticked
# by hand on 12/05 (#1043 7431075249, #1147 7431066178).
BODY_1043 = (
    "## 驗收條件\n\n"
    "- [ ] AC-1：口徑在上線前寫進規格，由快照測試釘住。\n"
    "- [ ] AC-2：`defer` 照原價位算假設結果、`reprice` 同時記重算與原價位的結果。\n"
    "- [ ] AC-3：champion 與 shadow 分版本統計，重跑同一天不重複寫，有測試。\n"
    "- [ ] AC-4：正式 DB 唯讀副本上對已存的判讀日算一次並貼結果。\n"
)
BODY_1147 = (
    "## 驗收條件\n\n"
    "- [ ] AC-1：口徑照 3/4 寫死、在看任何結果前合併；口徑與雜湊有快照測試。\n"
    "- [ ] AC-2：`ai_levels`、`rule_levels`、`open_hold` 各有手算的 fixture 測試。\n"
    "- [ ] AC-3：依判讀方式分組的欄位與「樣本不足」門檻照 3/4，門檻是常數、有測試。\n"
    "- [ ] AC-4：正式 DB 唯讀副本上以 T1 寫入的資料跑一次 `ai-list-score` 與 `monthly_review`。\n"
    "- [ ] AC-5：文件同 PR 更新；改動相關的測試檔、`ruff check` 通過。\n"
)


def _tick(body: str, *numbers: int) -> str:
    for n in numbers:
        body = body.replace(f"- [ ] AC-{n}：", f"- [x] AC-{n}：")
    return body


BODY_1043_TICKED = _tick(BODY_1043, 1, 2, 3)


def _add(cid: str, issue: int, comment: int, due: str | None, text: str) -> dict:
    return {
        "type": "add",
        "id": cid,
        "issue": issue,
        "due": due,
        "text": text,
        "url": f"https://github.com/YiCheng0608/stock-lab/issues/{issue}#issuecomment-{comment}",
        "at": "2026-11-26T00:00:00Z",
        "session_id": None,
    }


# The two commitments as they were added (text shortened).
C53 = _add(
    "c53",
    1043,
    7199421749,
    "2026-12-07T02:00:00Z",
    "#1043 AC-4：讀回 11/30～12/04 daily 的 premarket_score 步驟列，貼 #1043",
)
C128 = _add(
    "c128",
    1147,
    7239549519,
    "2026-12-05T02:00:00Z",
    "#1147 AC-4：T4 合併部署後，正式 DB 唯讀讀回 ai_list_score 步驟列，貼 #1147",
)
C128_DONE = {"type": "done", "id": "c128", "at": "2026-12-05T02:30:21Z", "url": None}
# #1675: two commitments that held their AC as a range, read as naming the two ends only
# (AC-2, AC-3 reported as promised by nothing, #1487 7620925389, #1607 7871219928).
# Their AC lines (shortened) and the texts as the commitments file has them (shortened).
BODY_1487 = (
    "## 驗收條件\n\n"
    "- [ ] AC-1：99～114 年每年存 raw；各大行業的「總計」列與報告表 1 一致。\n"
    "- [ ] AC-2：`…`、`—` 都是空值加狀態，不補零。\n"
    "- [ ] AC-3：對照表涵蓋研究 DB 全部一般產業碼。\n"
    "- [ ] AC-4：重跑冪等：第二次跑 changed 0、寫入 0 列。\n"
    "- [x] AC-5：範圍第 9 項的文件已改。\n"
)
BODY_1607 = (
    "## 驗收條件\n\n"
    "- [ ] AC-1：比較組與判準先登記，再實跑。\n"
    "- [ ] AC-2：工具有手算 fixture 測試（新進與續抱分開）；研究 DB 實跑一次。\n"
    "- [ ] AC-3：結論分成「替換」「並列觀察」「不換」，交給使用者決定。\n"
)
C434 = _add(
    "c434",
    1487,
    7609004061,
    None,
    "#1487：master d451fd00 CI 綠後勾 AC-5；回報後逐條核對 AC-1～AC-4（113 年 "
    "details 正好更正 7608543921 兩處）對了才勾；close_task.sh 1487",
)
C552 = _add(
    "c552",
    1607,
    7831448729,
    None,
    "#1607（派工 term_81e6b62d，715f74de）：PR CI 綠後 review；master CI 綠勾 "
    "AC-1～3、輸出搬 evidence/1607、close_task.sh 1607；結果貼 #1602",
)
# case: (Issue, body, commitments file lines, the AC the rule must name).
PRECEDENTS = {
    "1043-as-closed": (1043, BODY_1043, [C53], [1, 2, 3]),
    "1147-as-closed": (1147, BODY_1147, [C128], [1, 2, 3, 5]),
    "1043-ticked": (1043, BODY_1043_TICKED, [C53], []),
    "1147-ticked": (1147, _tick(BODY_1147, 1, 2, 3, 4, 5), [C128, C128_DONE], []),
    # #1675 AC-1: a range names every AC between its ends.
    "1487-range": (1487, BODY_1487, [C434], []),
    "1607-range": (1607, BODY_1607, [C552], []),
}


@pytest.mark.parametrize("case", list(PRECEDENTS))
def test_close_task_on_the_precedents(close: Harness, case: str) -> None:
    """AC-1, AC-3 (#1275): #1043 and #1147 as their PRs closed them (here as #282, the
    commitments moved with it) are refused with the AC no commitment names; ticked by
    hand they close. #1675 AC-1: #1487 and #1607, their AC held by a range, close."""
    number, body, records, left = PRECEDENTS[case]
    _ac_body(close, body)
    with (close.data / "logs" / "commitments.jsonl").open("a", encoding="utf-8") as out:
        for record in records:
            if record["type"] == "add":
                record = {
                    **record,
                    "issue": 282,
                    "text": record["text"].replace(f"#{number}", "#282"),
                    "url": record["url"].replace(f"/issues/{number}#", "/issues/282#"),
                }
            out.write(json.dumps(record, ensure_ascii=False) + "\n")
    result = close.close_task(close.extra)
    if left:
        error = _ac_refused(close, result)
        names = "、".join(f"AC-{n}" for n in left)
        assert f"#282 的 {names} 沒勾" in error
    else:
        assert result.returncode == 0, result.stdout + result.stderr
        assert not close.wt.exists()


AC_BODY = (
    "## 驗收條件\n\n"
    "- [x] AC-1：做完的。\n"
    "- [ ] AC-2：留到合併後的。\n"
    "  - [ ] AC-3：縮排的也算。\n"
    "- [X] AC-4：大寫 X 也是勾了。\n"
    "- [ ] ~~AC-5：照決定移走的。~~\n"
)


def _ac_body(h: Harness, body: str) -> None:
    h.answer("gh_issue_body", {"body": body})


def _ac_refused(h: Harness, result: subprocess.CompletedProcess, rc: int = 5) -> str:
    assert result.returncode == rc, result.stdout + result.stderr
    error = _json_line(result)["error"]
    assert "未刪除任何東西" in error
    _assert_nothing_deleted(h)
    assert not [c for c in h.calls("gh") if c.startswith("run list")]
    return error


def test_close_task_refuses_an_ac_not_ticked_without_a_commitment(
    close: Harness,
) -> None:
    """AC-1 (#1275): AC-2 and AC-3 are not ticked and nothing promises them: exit 5, the
    two named with both ways out, and nothing deleted, the board untouched."""
    _ac_body(close, AC_BODY)
    _promise(close, "c1", 282, "#282 AC-1：已勾的那條也有承諾，不影響")
    error = _ac_refused(close, close.close_task(close.extra))
    assert "#282 的 AC-2、AC-3 沒勾" in error
    # PR #1279 review 2: where the commitment goes and how it names each AC.
    assert "照 PR #290 的證據在 #282 本文勾掉" in error
    assert "在 #282（不是 PR 頁）留統籌承諾" in error
    assert "（逐條或寫範圍「AC-1～3」）" in error and "commit.sh add" in error
    assert "AC-5" not in error and "AC-4" not in error
    # The body was read once, the commitments file not written.
    assert [c for c in close.calls("gh") if c.startswith("issue view")] == [
        "issue view 282 --repo YiCheng0608/stock-lab --json body"
    ]


def test_close_task_goes_on_when_each_ac_left_has_a_commitment(close: Harness) -> None:
    """AC-1: a commitment not kept yet naming each AC not ticked (one of them through its
    link only) lets the close go on; one without a time counts as well."""
    _ac_body(close, AC_BODY)
    _promise(close, "c1", 282, "#282 AC-2：12/07 讀回")
    with (close.data / "logs" / "commitments.jsonl").open("a", encoding="utf-8") as out:
        record = {
            "type": "add",
            "id": "c2",
            "due": "2026-12-07T01:00:00Z",
            "text": "AC-3 部署後讀回",
            "url": "https://github.com/YiCheng0608/stock-lab/issues/282#issuecomment-9",
            "at": "2026-11-20T00:00:00Z",
        }
        out.write(json.dumps(record, ensure_ascii=False) + "\n")
    before = (close.data / "logs" / "commitments.jsonl").read_bytes()
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _json_line(result)["board"] == "完成"
    assert not close.wt.exists()
    assert (close.data / "logs" / "commitments.jsonl").read_bytes() == before


@pytest.mark.parametrize("how", ["kept", "ac-10-only-ac-1", "other-issue", "other-ac"])
def test_close_task_refuses_a_commitment_that_does_not_cover_the_ac(
    close: Harness, how: str
) -> None:
    """AC-1: a commitment already kept, one naming AC-1 when AC-10 is open, one of another
    Issue (its text naming this one's AC), and one naming another AC do not count."""
    if how == "ac-10-only-ac-1":
        _ac_body(close, "- [x] AC-1：做完。\n- [ ] AC-10：留著。\n")
        _promise(close, "c1", 282, "#282 AC-1：讀回")
        want = "AC-10"
    else:
        _ac_body(close, "- [ ] AC-2：留著。\n")
        want = "AC-2"
        if how == "kept":
            _promise(close, "c1", 282, "#282 AC-2：讀回")
            _promise_kept(close, "c1")
        elif how == "other-issue":
            _promise(close, "c1", 283, "#282 AC-2：寫錯 Issue 的承諾")
        else:
            _promise(close, "c1", 282, "#282 AC-20：別條")
    error = _ac_refused(close, close.close_task(close.extra))
    assert f"#282 的 {want} 沒勾" in error


@pytest.mark.parametrize(
    "body",
    [
        "- [x] AC-1：做完。\n- [X] AC-2：做完。\n- [ ] ~~AC-3：照決定取消。~~\n",
        "沒有 AC 行的 Issue（研究單）。\n- [ ] 一般待辦\n",
    ],
    ids=["ticked-and-struck", "no-ac-lines"],
)
def test_close_task_takes_ticked_struck_and_no_ac_lines(
    close: Harness, body: str
) -> None:
    """AC-1: `- [X]`, a struck AC and an Issue with no AC line pass, without the
    commitments file (it is not there)."""
    _ac_body(close, body)
    assert not (close.data / "logs" / "commitments.jsonl").exists()
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    "how", ["no-file", "no-logs", "bad-line", "no-body", "no-script"]
)
def test_close_task_refuses_when_the_ac_check_cannot_be_read(
    close: Harness, how: str
) -> None:
    """AC-1: an AC not ticked with no commitments file, no logs/ directory or a line of it
    that cannot be read, or a body gh cannot read: no pass, nothing deleted."""
    _ac_body(close, AC_BODY)
    env = {}
    if how == "no-file":
        want = "AC-2、AC-3 沒勾"
    elif how == "no-logs":
        env["STOCK_DATA_DIR"] = (close.root / "no-such-data").as_posix()
        want = "承諾檔讀不到，AC 沒有核對：沒有 logs/ 目錄"
    elif how == "bad-line":
        _promise(close, "c1", 282, "#282 AC-2、AC-3：讀回")
        with (close.data / "logs" / "commitments.jsonl").open("a") as out:
            out.write("{not json\n")
        want = "承諾檔讀不到，AC 沒有核對："
    elif how == "no-body":
        close.write("gh_issue_body_fails", "")
        want = "讀不到 #282 的本文（AC 沒有核對）"
    else:
        # Review suggestion 2: Python's own exit 2 is not taken for the file's.
        (close.ops / "commitments.py").unlink()
        want = f"找不到 {close.ops.as_posix()}/commitments.py，AC 沒有核對"
    rc = 5 if how == "no-file" else 1
    error = _ac_refused(close, close.close_task(close.extra, **env), rc)
    assert want in error
    if how == "bad-line":
        assert "第 2 列讀不懂" in error


# The branch's 20 newest runs, all green and none of them the merge commit's (#542).
NEWER_RUNS = [
    {"headSha": f"{i:040x}", "status": "completed", "conclusion": "success"}
    for i in range(1, 21)
]


def _commit_lookups(h: Harness) -> list[str]:
    return [c for c in h.calls("gh") if c.startswith("run list") and "--commit" in c]


def test_close_task_looks_up_a_merge_commit_older_than_the_newest_runs(
    close: Harness,
) -> None:
    """AC-1 (#542): an Issue reopened for an AC after the merge (#461) can be closed."""
    close.answer("gh_run_list", NEWER_RUNS)
    # Two runs of the merge commit listed lowest id first: the latest one (highest
    # databaseId) decides, not the first listed (#314).
    close.answer(
        "gh_run_list_commit",
        [
            {
                "databaseId": 3,
                "headSha": MERGE_SHA,
                "status": "completed",
                "conclusion": "cancelled",
            },
            {
                "databaseId": 7,
                "headSha": MERGE_SHA,
                "status": "completed",
                "conclusion": "success",
            },
        ],
    )
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not close.wt.exists() and not close.extra.exists()
    [lookup] = _commit_lookups(close)
    assert f"--branch master --event push --workflow CI --commit {MERGE_SHA}" in lookup
    assert _run_branches(close) == ["master", "master"]


@pytest.mark.parametrize(
    "commit_runs, error",
    [
        ([], "merge commit bbbbbbbbb 的 CI 是 missing"),
        (
            [
                {
                    "databaseId": 4,
                    "headSha": MERGE_SHA,
                    "status": "completed",
                    "conclusion": "success",
                },
                {
                    "databaseId": 9,
                    "headSha": MERGE_SHA,
                    "status": "completed",
                    "conclusion": "failure",
                },
            ],
            "merge commit bbbbbbbbb 的 CI 是 failure",
        ),
        (
            [
                {
                    "databaseId": 9,
                    "headSha": "c" * 40,
                    "status": "completed",
                    "conclusion": "success",
                }
            ],
            "merge commit bbbbbbbbb 的 CI 是 missing",
        ),
        (None, "gh run list --commit 失敗"),
    ],
    ids=["no-run", "latest-red", "other-commit", "gh-fails"],
)
def test_close_task_deletes_nothing_when_an_older_merge_commit_is_not_green(
    close: Harness, commit_runs: list | None, error: str
) -> None:
    """AC-2 (#542): the lookup by commit refuses as the branch list does."""
    close.answer("gh_run_list", NEWER_RUNS)
    if commit_runs is None:
        close.write("gh_run_list_commit_fails", "")
    else:
        close.answer("gh_run_list_commit", commit_runs)
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert error in result.stderr
    _assert_nothing_deleted(close)


def test_close_task_does_not_look_up_a_merge_commit_the_newest_runs_list(
    close: Harness,
) -> None:
    close.answer(
        "gh_run_list",
        NEWER_RUNS
        + [{"headSha": MERGE_SHA, "status": "completed", "conclusion": "success"}],
    )
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    assert not _commit_lookups(close)


def _merged_into(h: Harness, base: str, state: str = "MERGED") -> None:
    h.answer(
        "gh_pr_list",
        [
            {
                "number": 290,
                "state": state,
                "mergeCommit": {"oid": MERGE_SHA},
                "headRefName": "task/282-dryrun",
                "baseRefName": base,
            }
        ],
    )


def _issue_closes(h: Harness) -> list[str]:
    return [c for c in h.calls("gh") if c.startswith("issue close")]


def _integration_green(h: Harness) -> None:
    """A PR into INTEGRATION whose merge commit's CI on INTEGRATION is green."""
    _merged_into(h, INTEGRATION)
    h.answer(
        INTEGRATION_RUNS,
        [{"headSha": MERGE_SHA, "status": "completed", "conclusion": "success"}],
    )


def _run_branches(h: Harness) -> list[str]:
    """The --branch of every gh run list call."""
    return [
        c.split("--branch ", 1)[1].split()[0]
        for c in h.calls("gh")
        if c.startswith("run list")
    ]


def test_close_task_checks_ci_on_the_branch_the_pr_merged_into(close: Harness) -> None:
    """AC-2 (#332): a PR into an integration branch is judged by its CI and history."""
    _merged_into(close, INTEGRATION)
    # master has no run of the merge commit and its newest run is red: only INTEGRATION's
    # runs may decide.
    close.answer(
        "gh_run_list",
        [{"headSha": "c" * 40, "status": "completed", "conclusion": "failure"}],
    )
    close.answer(
        INTEGRATION_RUNS,
        [{"headSha": MERGE_SHA, "status": "completed", "conclusion": "success"}],
    )
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert line["base"] == INTEGRATION and line["merge_commit"] == MERGE_SHA
    assert _run_branches(close) == [INTEGRATION]
    git = _git_subcommands(close)
    assert f"fetch --quiet origin {INTEGRATION}" in git
    assert (
        f"merge-base --is-ancestor refs/heads/task/282-dryrun origin/{INTEGRATION}"
        in git
    )
    assert not [
        c for c in git if c.startswith(("fetch", "merge-base")) and "master" in c
    ]
    assert not close.wt.exists() and not close.extra.exists()
    # AC-5: GitHub does not act on Closes #282 in a PR into a branch other than master.
    assert line["issue_close"] == "closed"
    assert _issue_closes(close) == [
        "issue close 282 --repo YiCheng0608/stock-lab --comment PR #290 已合併進 "
        f"{INTEGRATION}，merge commit bbbbbbbbb 的 CI 綠（close_task.sh）"
    ]


def test_close_task_checks_master_ci_for_a_pr_into_master(close: Harness) -> None:
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert line["base"] == "master" and line["issue_close"] == "not_needed"
    assert _run_branches(close) == ["master"]
    git = _git_subcommands(close)
    assert "fetch --quiet origin master" in git
    assert "merge-base --is-ancestor refs/heads/task/282-dryrun origin/master" in git
    # AC-5: merging into master closed the Issue already.
    assert not _issue_closes(close)


@pytest.mark.parametrize(
    "why", ["dirty-worktree", "busy-terminal", "protected-extra-dir"]
)
def test_close_task_leaves_the_issue_open_when_a_later_check_fails(
    close: Harness, why: str
) -> None:
    """AC-5 (#332): the integration branch's CI is green, yet a later check refuses."""
    _integration_green(close)
    dirs = [close.extra]
    if why == "dirty-worktree":
        close.write("git_status.txt", " M file.txt\n")
    elif why == "busy-terminal":
        close.answer("orca_terminal_wait", _ok({"wait": {"satisfied": False}}))
    else:
        dirs = [close.data]
    result = close.close_task(*dirs)
    assert result.returncode == 1, result.stdout + result.stderr
    assert _json_line(result)["issue_close"] == ""
    _assert_nothing_deleted(close)


def test_close_task_deletes_nothing_when_the_issue_cannot_be_closed(
    close: Harness,
) -> None:
    _integration_green(close)
    close.write("gh_issue_close_fails", "")
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "gh issue close #282 失敗" in result.stderr
    assert "未刪除任何東西" in result.stderr
    assert _json_line(result)["issue_close"] == "failed"
    assert not [c for c in close.calls("orca") if c.startswith(DELETING)]
    assert close.wt.is_dir() and "task/282-dryrun" in close.branches()


def test_close_task_rerun_goes_on_when_the_issue_is_already_closed(
    close: Harness,
) -> None:
    """#332 review 3: a rerun after a failed delete step finds the Issue closed."""
    _integration_green(close)
    close.answer("gh_issue_view", {"state": "CLOSED"})
    # Were the close tried, it would fail: it must not be.
    close.write("gh_issue_close_fails", "")
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert line["issue_close"] == "already_closed" and line["board"] == "完成"
    assert not _issue_closes(close)
    assert not close.wt.exists() and not close.extra.exists()
    assert "task/282-dryrun" not in close.branches()


def test_close_task_takes_a_failed_close_of_an_issue_now_closed_as_closed(
    close: Harness,
) -> None:
    """The close errs, yet the Issue reads back closed: cleanup goes on."""
    _integration_green(close)
    close.answer("gh_issue_view", {"state": "OPEN"})
    close.write("gh_issue_close_fails", "")
    close.write("gh_issue_close_sets_closed", "")
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _json_line(result)["issue_close"] == "closed"
    assert len(_issue_closes(close)) == 1
    assert not close.wt.exists() and not close.extra.exists()


@pytest.mark.parametrize("base", ["release/v1", "task/999-other", "feat/other"])
def test_close_task_refuses_a_pr_into_a_branch_that_is_not_long_lived(
    close: Harness, base: str
) -> None:
    """#332 review 2: only master and the integration branches are cleanup targets."""
    _merged_into(close, base)
    close.answer(
        f"gh_run_list_{base.replace('/', '_')}",
        [{"headSha": MERGE_SHA, "status": "completed", "conclusion": "success"}],
    )
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert (
        f"目標分支 {base} 不是 master 或長期整合分支（{INTEGRATION}）" in result.stderr
    )
    assert not _run_branches(close)
    _assert_nothing_deleted(close)


def test_close_task_refuses_a_pr_into_feat_docker_now_that_it_reached_master(
    close: Harness,
) -> None:
    """AC-1 (#428): feat/docker reached master (PR #420) and is no longer an integration
    branch: the repository's own close_task.sh refuses a PR into it, deleting nothing.

    It reads the repository's list on purpose (#448): the line below copies the real
    script over the sandbox one, whose list the other tests rewrite to INTEGRATION. So
    the test fails if feat/docker, or any branch listed in the repository, is back in
    ``integration_branches``; it is not a test of the sandbox list.
    """
    shutil.copyfile(OPS / "close_task.sh", close.ops / "close_task.sh")
    _merged_into(close, "feat/docker")
    close.answer(
        "gh_run_list_feat_docker",
        [{"headSha": MERGE_SHA, "status": "completed", "conclusion": "success"}],
    )
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "目標分支 feat/docker 不是 master 或長期整合分支" in result.stderr
    assert not _run_branches(close)
    _assert_nothing_deleted(close)


@pytest.mark.parametrize("base", ["master", INTEGRATION])
def test_close_task_without_integration_branches_takes_only_master(
    close: Harness, base: str
) -> None:
    """#428: an empty integration_branches=() is valid; a PR into master is closed as
    before, a PR into any other branch is refused and the message says there is none."""
    close.integration_branches()
    if base != "master":
        _integration_green(close)
    result = close.close_task(close.extra)
    if base == "master":
        assert result.returncode == 0, result.stdout + result.stderr
        line = _json_line(result)
        assert line["base"] == "master" and line["issue_close"] == "not_needed"
        assert _docker_steps(line) == [
            "docker_none",
            "docker_prune_skipped:no_task_resources",
        ]
        assert not close.wt.exists() and not close.extra.exists()
    else:
        assert result.returncode == 1, result.stdout + result.stderr
        assert (
            f"目標分支 {INTEGRATION} 不是 master 或長期整合分支（目前沒有）"
            in result.stderr
        )
        assert not _run_branches(close)
        _assert_nothing_deleted(close)


def test_close_task_no_board_leaves_the_issue_open(close: Harness) -> None:
    _integration_green(close)
    result = close.run(
        "close_task.sh", "282", "--no-board", "--extra-dir", close.extra.as_posix()
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert _json_line(result)["issue_close"] == "skipped"
    assert not _issue_closes(close)


@pytest.mark.parametrize(
    "state, runs, error",
    [
        ("OPEN", None, "PR 尚未合併"),
        ("MERGED", [], f"{INTEGRATION} 上 merge commit bbbbbbbbb 的 CI 是 missing"),
        (
            "MERGED",
            [{"headSha": MERGE_SHA, "status": "in_progress", "conclusion": ""}],
            f"{INTEGRATION} 上 merge commit bbbbbbbbb 的 CI 是 pending",
        ),
        (
            "MERGED",
            [{"headSha": MERGE_SHA, "status": "completed", "conclusion": "failure"}],
            f"{INTEGRATION} 上 merge commit bbbbbbbbb 的 CI 是 failure",
        ),
        (
            "MERGED",
            [
                {"headSha": "c" * 40, "status": "completed", "conclusion": "failure"},
                {"headSha": MERGE_SHA, "status": "completed", "conclusion": "success"},
            ],
            f"{INTEGRATION} 最新一次 CI 是 failure",
        ),
    ],
    ids=["not-merged", "no-run", "pending", "failure", "newer-run-red"],
)
def test_close_task_deletes_nothing_when_a_pr_into_an_integration_branch_is_not_done(
    close: Harness, state: str, runs: list | None, error: str
) -> None:
    """AC-2 (#332): master's CI is green for the merge commit, INTEGRATION's is not."""
    _merged_into(close, INTEGRATION, state)
    if runs is not None:
        close.answer(INTEGRATION_RUNS, runs)
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert error in result.stderr and "未刪除任何東西" in result.stderr
    # A merge commit the branch list does not show is looked up by itself (#542), also
    # on INTEGRATION.
    lookups = 2 if runs == [] else 1
    assert _run_branches(close) == ([] if state == "OPEN" else [INTEGRATION] * lookups)
    _assert_nothing_deleted(close)


def test_close_task_deletes_nothing_when_the_branch_is_not_in_the_integration_branch(
    close: Harness,
) -> None:
    _merged_into(close, INTEGRATION)
    close.answer(
        INTEGRATION_RUNS,
        [{"headSha": MERGE_SHA, "status": "completed", "conclusion": "success"}],
    )
    close.write("git_ancestor_exit", "1")
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert f"不在 origin/{INTEGRATION} 的 commit" in result.stderr
    _assert_nothing_deleted(close)


@pytest.mark.parametrize("base", [None, "", "-x", "a..b", "a b"])
def test_close_task_deletes_nothing_without_a_readable_target_branch(
    close: Harness, base: str | None
) -> None:
    pr = {
        "number": 290,
        "state": "MERGED",
        "mergeCommit": {"oid": MERGE_SHA},
        "headRefName": "task/282-dryrun",
    }
    if base is not None:
        pr["baseRefName"] = base
    close.answer("gh_pr_list", [pr])
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "目標分支" in result.stderr
    assert not _run_branches(close)
    _assert_nothing_deleted(close)


@pytest.mark.parametrize(
    "which",
    [
        "data-dir",
        "data-subdir",
        "named-stock-lab-data",
        "repo-root",
        "inside-repo",
        "other-worktree",
        "home",
    ],
)
def test_close_task_refuses_an_extra_dir_it_must_not_delete(
    close: Harness, which: str
) -> None:
    (close.data / "logs" / "keep.log").write_text("k", encoding="utf-8")
    named = close.root / "elsewhere" / "stock-lab-data" / "x"
    named.mkdir(parents=True)
    (close.repo / "keep.txt").write_text("k", encoding="utf-8")
    (close.home / "keep.txt").write_text("k", encoding="utf-8")
    path = {
        "data-dir": close.data,
        "data-subdir": close.data / "logs",
        "named-stock-lab-data": named,
        "repo-root": close.repo,
        "inside-repo": close.ops,
        "other-worktree": close.other,
        "home": close.home,
    }[which]
    result = close.close_task(close.extra, path)
    # The protected stand-ins first: with the first refusal removed, remove_tree's own
    # guard_dir must still keep them (the run then fails later with exit 3).
    assert (close.data / "logs" / "keep.log").is_file() and named.is_dir()
    assert (close.repo / "keep.txt").is_file() and (
        close.ops / "close_task.sh"
    ).is_file()
    assert (close.home / "keep.txt").is_file() and path.is_dir()
    assert (close.other / "keep.txt").is_file()
    assert result.returncode == 1, result.stdout + result.stderr
    _assert_nothing_deleted(close)


# --- close_task.sh: files a doc or comment names stay (#1545) ----------------------
# #813: a source PDF in t813/source/ the 回報 named; #1541: t1541/q and t1541/out that
# docs/spec/evidence.md named. Both were deleted by --extra-dir with no evidence/<n>.

EVIDENCE_SOURCES = ("docs", "issue-body", "issue-comment", "pr-body", "pr-comment")


def _ev_comment(cid: int, body: str, author: str = "OWNER") -> dict:
    return {"id": cid, "body": body, "author_association": author}


def _evidence_files(h: Harness) -> None:
    (h.extra / "q").mkdir()
    (h.extra / "q" / "q1.py").write_text("select 1", encoding="utf-8")
    (h.extra / "task").mkdir()
    (h.extra / "task" / "task.md").write_text("task", encoding="utf-8")


def _name_it(h: Harness, source: str, text: str) -> None:
    if source == "docs":
        h.write("git_grep.txt", f"origin/master:docs/spec/evidence.md:11002:{text}\n")
    elif source == "issue-body":
        h.answer("gh_issue_body", {"body": text})
    elif source == "issue-comment":
        h.answer("gh_comments_282", [_ev_comment(7643992945, text)])
    elif source == "pr-body":
        pr = json.loads((h.fake / "gh_pr_list.json").read_text(encoding="utf-8"))
        pr[0]["body"] = text
        h.answer("gh_pr_list", pr)
    else:
        h.answer("gh_comments_290", [_ev_comment(6914957748, text, "MEMBER")])


def _evidence_refused(h: Harness, result: subprocess.CompletedProcess) -> str:
    assert result.returncode == 1, result.stdout + result.stderr
    error = _json_line(result)["error"]
    assert "未刪除任何東西" in error
    _assert_nothing_deleted(h)
    assert (h.extra / "q" / "q1.py").is_file()
    return error


@pytest.mark.parametrize("source", EVIDENCE_SOURCES)
def test_close_task_keeps_an_extra_dir_whose_file_is_named(
    close: Harness, source: str
) -> None:
    """A file under --extra-dir that a doc, the Issue or the PR names, with no
    evidence/<n>: nothing deleted, and the error says where and where to move it."""
    _evidence_files(close)
    _name_it(close, source, f"腳本在 `~/{close.extra.name}/q/q1.py`。")
    error = _evidence_refused(close, close.close_task(close.extra))
    where = {
        "docs": "docs/spec/evidence.md:11002",
        "issue-body": "#282 本文",
        "issue-comment": "#282 留言 7643992945",
        "pr-body": "PR #290 本文",
        "pr-comment": "PR #290 留言 6914957748",
    }[source]
    assert f"{where} 寫到 {close.extra.as_posix()}/q" in error
    assert f"{(close.data / 'evidence' / '282').as_posix()}/" in error
    assert "--no-evidence-needed" in error


def test_close_task_keeps_home_t_issue_named_without_extra_dir(close: Harness) -> None:
    """~/t<issue> not given as --extra-dir: the host sweep would delete it in this run."""
    home_t = close.home / "t282"
    (home_t / "out").mkdir(parents=True)
    (home_t / "out" / "q1.json").write_text("{}", encoding="utf-8")
    close.write(
        "git_grep.txt", "origin/master:docs/x.md:3:輸出在 /Users/me/t282/out/q1.json\n"
    )
    result = close.run("close_task.sh", "282")
    assert result.returncode == 1, result.stdout + result.stderr
    assert f"docs/x.md:3 寫到 {home_t.as_posix()}/out" in _json_line(result)["error"]
    assert (home_t / "out" / "q1.json").is_file() and close.wt.is_dir()


@pytest.mark.parametrize(
    "case",
    ["outsider-comment", "task-file", "not-there", "the-dir-itself", "other-task"],
)
def test_close_task_goes_on_when_nothing_under_the_dir_is_named(
    close: Harness, case: str
) -> None:
    """Anyone may comment on the public repo: an outsider's comment does not hold the
    close. The task file, a name not under the dir and the dir itself do not either."""
    _evidence_files(close)
    name = close.extra.name
    if case == "outsider-comment":
        close.answer(
            "gh_comments_282", [_ev_comment(1, f"看 ~/{name}/q/q1.py", "NONE")]
        )
    else:
        text = {
            "task-file": f"任務檔 /Users/me/{name}/task/task.md",
            "not-there": f"~/{name}/gone/x.txt",
            "the-dir-itself": f"worktree 外暫存目錄：`/Users/me/{name}`、~/{name}/",
            "other-task": f"~/{name}0/q/q1.py、~/x{name}/q/",
        }[case]
        _name_it(close, "issue-comment", text)
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "evidence_not_referenced" in _json_line(result)["steps"]
    assert not close.extra.exists()


def _sums(directory: Path, text: str | None = None) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "q1.py").write_text("select 1", encoding="utf-8")
    import hashlib

    digest = hashlib.sha256(b"select 1").hexdigest()
    (directory / "SHA256SUMS").write_text(
        text if text is not None else f"{digest}  q1.py\n", encoding="utf-8"
    )


def _sums_kept(evidence: Path, files: dict[str, str]) -> None:
    """evidence/<n>/ holding FILES (relative path -> text) under their first-level names,
    with a SHA256SUMS every line of which checks out."""
    import hashlib

    lines = []
    for name, text in files.items():
        path = evidence / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        lines.append(f"{digest}  {name}\n")
    (evidence / "SHA256SUMS").write_text("".join(lines), encoding="utf-8")


def test_close_task_deletes_a_named_dir_once_the_evidence_checks_out(
    close: Harness,
) -> None:
    """Moved under its first-level name (~/t282/q/q1.py -> evidence/282/q/q1.py) with a
    SHA256SUMS that checks out: deleted."""
    _evidence_files(close)
    _name_it(close, "docs", f"~/{close.extra.name}/q/q1.py")
    evidence = close.data / "evidence" / "282"
    _sums_kept(evidence, {"q/q1.py": "select 1"})
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"evidence_verified:{evidence.as_posix()}" in _json_line(result)["steps"]
    assert not close.extra.exists() and (evidence / "q" / "q1.py").is_file()


def test_close_task_refuses_a_named_name_missing_from_checked_out_evidence(
    close: Harness,
) -> None:
    """#1557 (PR #1554 review, suggestion 1): only q/ moved, out/ named too. SHA256SUMS
    checks out, yet out is not under evidence/282/, so nothing is deleted."""
    _evidence_files(close)
    (close.extra / "out").mkdir()
    (close.extra / "out" / "q4.txt").write_text("4", encoding="utf-8")
    _name_it(
        close,
        "pr-body",
        f"~/{close.extra.name}/q/q1.py、~/{close.extra.name}/out/q4.txt",
    )
    evidence = close.data / "evidence" / "282"
    _sums_kept(evidence, {"q/q1.py": "select 1"})
    error = _evidence_refused(close, close.close_task(close.extra))
    assert f"PR #290 本文 寫到 {close.extra.as_posix()}/out" in error
    assert f"{close.extra.as_posix()}/q →" not in error
    # Both refusals carry the example `~/t282/out/… 搬成 <evidence>/out/…`: the arrow
    # is only in the line listing what is missing (PR #1562 review).
    assert f"→ {evidence.as_posix()}/out" in error and "驗得過" in error
    assert "照原名搬" in error
    assert "--no-evidence-needed" in error
    assert (close.extra / "out" / "q4.txt").is_file()


def test_close_task_refuses_evidence_moved_without_its_first_level_name(
    close: Harness,
) -> None:
    """#1557 scope 2: ~/t282/q/q1.py moved flat to evidence/282/q1.py does not count;
    the first-level name q has to be kept."""
    _evidence_files(close)
    _name_it(close, "docs", f"~/{close.extra.name}/q/q1.py")
    evidence = close.data / "evidence" / "282"
    _sums_kept(evidence, {"q1.py": "select 1"})
    error = _evidence_refused(close, close.close_task(close.extra))
    assert f"docs/spec/evidence.md:11002 寫到 {close.extra.as_posix()}/q" in error
    assert f"→ {evidence.as_posix()}/q" in error and "驗得過" in error


@pytest.mark.parametrize("kept", [True, False], ids=["kept", "missing"])
def test_close_task_checks_a_named_file_at_the_first_level(
    close: Harness, kept: bool
) -> None:
    """#1557: ~/t282/report.txt named; evidence/282/report.txt there lets the close go
    on, missing refuses it."""
    _evidence_files(close)
    (close.extra / "report.txt").write_text("r", encoding="utf-8")
    _name_it(close, "issue-comment", f"報告在 ~/{close.extra.name}/report.txt")
    evidence = close.data / "evidence" / "282"
    _sums_kept(evidence, {"report.txt": "r"} if kept else {"q/q1.py": "select 1"})
    result = close.close_task(close.extra)
    if kept:
        assert result.returncode == 0, result.stdout + result.stderr
        assert f"evidence_verified:{evidence.as_posix()}" in _json_line(result)["steps"]
        assert not close.extra.exists()
    else:
        error = _evidence_refused(close, result)
        assert f"#282 留言 7643992945 寫到 {close.extra.as_posix()}/report.txt" in error
        assert f"→ {evidence.as_posix()}/report.txt" in error


def test_close_task_counts_a_first_level_symlink_in_the_evidence(
    close: Harness,
) -> None:
    """#1557: evidence/282/q a symlink, even a dangling one, counts as there (-L)."""
    _evidence_files(close)
    _name_it(close, "docs", f"~/{close.extra.name}/q/q1.py")
    evidence = close.data / "evidence" / "282"
    _sums_kept(evidence, {"note.txt": "n"})
    (evidence / "q").symlink_to(close.root / "no-such-dir")
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"evidence_verified:{evidence.as_posix()}" in _json_line(result)["steps"]
    assert not close.extra.exists()


def test_close_task_records_only_the_reason_when_the_evidence_also_checks_out(
    close: Harness,
) -> None:
    """#1557: --no-evidence-needed comes before the references; with a SHA256SUMS that
    checks out too, the step is evidence_waived alone."""
    _evidence_files(close)
    _name_it(close, "docs", f"~/{close.extra.name}/q/q1.py")
    _sums_kept(close.data / "evidence" / "282", {"note.txt": "n"})
    result = close.run(
        "close_task.sh",
        "282",
        "--extra-dir",
        close.extra.as_posix(),
        "--no-evidence-needed",
        "一次性比對",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _json_line(result)["steps"]
    assert "evidence_waived:一次性比對" in steps
    assert not [s for s in steps if s.startswith("evidence_verified:")], steps
    assert not close.extra.exists()


def test_close_task_verifies_the_evidence_when_nothing_is_named(close: Harness) -> None:
    """#1557: a SHA256SUMS that checks out and no reference: evidence_verified, not
    evidence_not_referenced."""
    _evidence_files(close)
    evidence = close.data / "evidence" / "282"
    _sums_kept(evidence, {"note.txt": "n"})
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _json_line(result)["steps"]
    assert f"evidence_verified:{evidence.as_posix()}" in steps
    assert "evidence_not_referenced" not in steps
    assert not close.extra.exists()


@pytest.mark.parametrize(
    "fails, says",
    [
        ("gh_comments.fail", "讀不到 #282 的留言"),
        ("gh_comments_290.fail", "讀不到 PR #290 的留言"),
        ("git_grep_fails", "git grep origin/master 失敗"),
    ],
)
def test_close_task_reads_the_references_even_when_the_evidence_checks_out(
    close: Harness, fails: str, says: str
) -> None:
    """#1557: a checked-out SHA256SUMS no longer skips the references, so a read that
    fails refuses as it does without one."""
    _evidence_files(close)
    _sums_kept(close.data / "evidence" / "282", {"q/q1.py": "select 1"})
    close.write(fails, "HTTP 502")
    error = _evidence_refused(close, close.close_task(close.extra))
    assert says in error and "無法確認" in error


@pytest.mark.parametrize(
    "sums, why",
    [
        ("0" * 64 + "  q1.py\n", "SHA256SUMS 對不上：q1.py"),
        ("", "SHA256SUMS 是空的"),
        ("0" * 64 + "  ../t282/q/q1.py\n", "SHA256SUMS 的路徑不在目錄裡"),
        ("0" * 64 + "  missing.txt\n", "SHA256SUMS 列的檔不在：missing.txt"),
        ("q1.py\n", "SHA256SUMS 有讀不懂的列"),
        (None, "SHA256SUMS 讀不到"),
    ],
    ids=["mismatch", "empty", "outside", "missing", "unreadable-line", "no-file"],
)
def test_close_task_refuses_a_named_dir_when_the_evidence_does_not_check_out(
    close: Harness, sums: str | None, why: str
) -> None:
    _evidence_files(close)
    _name_it(close, "docs", f"~/{close.extra.name}/q/q1.py")
    evidence = close.data / "evidence" / "282"
    _sums(evidence, sums)
    if sums is None:
        (evidence / "SHA256SUMS").unlink()
    assert why in _evidence_refused(close, close.close_task(close.extra))


def test_close_task_deletes_a_named_dir_with_a_reason_given(close: Harness) -> None:
    _evidence_files(close)
    _name_it(close, "issue-comment", f"~/{close.extra.name}/q/q1.py")
    result = close.run(
        "close_task.sh",
        "282",
        "--extra-dir",
        close.extra.as_posix(),
        "--no-evidence-needed",
        "q1.py 是一次性比對，結果已貼在留言",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _json_line(result)["steps"]
    assert "evidence_waived:q1.py 是一次性比對，結果已貼在留言" in steps
    assert not close.extra.exists()


@pytest.mark.parametrize(
    "fails, says",
    [
        ("gh_comments.fail", "讀不到 #282 的留言"),
        ("gh_comments_290.fail", "讀不到 PR #290 的留言"),
        ("git_grep_fails", "git grep origin/master 失敗"),
    ],
)
def test_close_task_refuses_when_the_references_cannot_be_read(
    close: Harness, fails: str, says: str
) -> None:
    _evidence_files(close)
    close.write(fails, "HTTP 502")
    error = _evidence_refused(close, close.close_task(close.extra))
    assert says in error and "無法確認" in error


def test_close_task_refuses_comments_it_cannot_parse(close: Harness) -> None:
    _evidence_files(close)
    close.write("gh_comments_282.json", "<html>502</html>")
    error = _evidence_refused(close, close.close_task(close.extra))
    assert "引用核對失敗：#282 的留言讀不懂" in error


def test_close_task_greps_the_name_of_a_dir_given_with_a_trailing_slash(
    close: Harness,
) -> None:
    """PR #1554 review: --extra-dir .../t282/ left the git grep pattern empty, and
    git grep -e "" printed every line of the repository."""
    _evidence_files(close)
    _name_it(close, "docs", f"~/{close.extra.name}/q/q1.py")
    result = close.run(
        "close_task.sh", "282", "--extra-dir", close.extra.as_posix() + "//"
    )
    _evidence_refused(close, result)
    greps = [c for c in close.calls("git") if " grep " in f" {c} "]
    assert len(greps) == 1 and f" -e {close.extra.name} " in f" {greps[0]} ", greps
    assert " -e  " not in f" {greps[0]} " and not greps[0].endswith("-e")


def test_close_task_checks_every_extra_dir(close: Harness) -> None:
    """Two --extra-dir: a file named under the second one refuses the close, and the
    error names that one."""
    _evidence_files(close)
    second = close.root / "t282b"
    (second / "out").mkdir(parents=True)
    (second / "out" / "q1.json").write_text("{}", encoding="utf-8")
    _name_it(close, "pr-body", "輸出在 ~/t282b/out/q1.json")
    error = _evidence_refused(close, close.close_task(close.extra, second))
    assert f"PR #290 本文 寫到 {second.as_posix()}/out" in error
    assert f"{close.extra.as_posix()}/q" not in error
    assert (second / "out" / "q1.json").is_file()


def test_close_task_lists_ten_references_and_the_count(close: Harness) -> None:
    _evidence_files(close)
    names = [f"n{i:02d}" for i in range(12)]
    for name in names:
        (close.extra / name).mkdir()
    _name_it(
        close, "issue-body", " ".join(f"~/{close.extra.name}/{n}/x" for n in names)
    )
    error = _evidence_refused(close, close.close_task(close.extra))
    assert f"{close.extra.as_posix()}/n09" in error
    assert f"{close.extra.as_posix()}/n10" not in error
    assert "（共 12 處）" in error


def test_close_task_refuses_a_file_as_extra_dir(close: Harness) -> None:
    """PR #1554 review: a file has nothing under it to look for, so it is not taken."""
    path = close.root / "t282.log"
    path.write_text("x", encoding="utf-8")
    result = close.close_task(close.extra, path)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "不是目錄" in _json_line(result)["error"]
    _assert_nothing_deleted(close)
    assert path.is_file()


def test_close_task_says_when_the_evidence_is_only_packed(close: Harness) -> None:
    _evidence_files(close)
    _name_it(close, "docs", f"~/{close.extra.name}/q/q1.py")
    (close.data / "evidence").mkdir(parents=True, exist_ok=True)
    (close.data / "evidence" / "282.tar.zst").write_bytes(b"x")
    error = _evidence_refused(close, close.close_task(close.extra))
    assert "只剩打包的" in error and "282.tar.zst" in error


def test_close_task_memory_rerun_hint_keeps_the_reason(close: Harness) -> None:
    """PR #1554 review: the rerun after a memory failure carries --no-evidence-needed,
    or ~/t<issue> still there would refuse it."""
    _evidence_files(close)
    (close.memory / "MEMORY.md").write_text("", encoding="utf-8")
    result = close.run(
        "close_task.sh",
        "282",
        "--extra-dir",
        close.extra.as_posix(),
        "--no-evidence-needed",
        "一次性 比對",
    )
    assert result.returncode == 3, result.stdout + result.stderr
    error = _json_line(result)["error"]
    assert "記憶檢查失敗" in error
    assert error.endswith("--pr 290 --no-evidence-needed 一次性\\ 比對"), error


def test_evidence_refs_counts_only_trusted_comments(h: Harness, tmp_path) -> None:
    """cj evidence-refs on its own (#1545): an outsider's comment names nothing."""
    d = tmp_path / "t9"
    (d / "q").mkdir(parents=True)
    comments = json.dumps(
        [
            _ev_comment(1, "~/t9/q/a", "NONE"),
            _ev_comment(2, "~/t9/q/a", "CONTRIBUTOR"),
            _ev_comment(3, "C:\\Users\\me\\t9\\q\\a", "COLLABORATOR"),
        ]
    )
    stdin = (
        "\0".join(
            [
                "git",
                "",
                "issue",
                '{"body": ""}',
                "pr",
                '[{"body": null}]',
                "issue-comments",
                comments,
                "pr-comments",
                "[]",
            ]
        )
        + "\0"
    )
    result = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            str(h.ops / "coordinator_json.py"),
            "evidence-refs",
            "9",
            "10",
            str(h.home),
            str(d),
        ],
        input=stdin,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == [f"#9 留言 3\t{d}/q"]


@pytest.mark.parametrize(
    "call",
    [
        "printf '{\"a\": 1}' | cj get a",
        "json_str x",
        "board_set 806 開發中",
        "memory_check",
    ],
    ids=["cj", "json_str", "board_set", "memory_check"],
)
def test_lib_functions_without_find_python_say_what_is_missing(
    h: Harness, call: str
) -> None:
    """#806 AC-3: a shell that sourced coordinator_lib.sh and went on without find_python
    has an empty $python; cj ran a command named "" (": command not found", no reason:
    #350 and twice more). Now it names find_python and STOCK_PYTHON and fails; after
    find_python the same call works. Red on the lib before #806."""
    code = 'script_dir="$1"; shift; . "$script_dir/coordinator_lib.sh"; '
    result = h.run_bash(code + call, h.ops.as_posix(), STOCK_PYTHON="")
    assert result.returncode == 2, result.stdout + result.stderr
    assert "command not found" not in result.stderr
    assert "find_python" in result.stderr and "STOCK_PYTHON" in result.stderr
    # board_set stops before its first gh call (PR #831 review 3: the shared quota).
    assert h.calls("gh") == []
    if call.startswith(("printf", "json_str")):
        found = h.run_bash(
            code + f"find_python; {call}", h.ops.as_posix(), STOCK_PYTHON=""
        )
        assert found.returncode == 0, found.stderr
        assert found.stdout.strip() in ("1", '"x"')


_LIB = 'script_dir="$1"; shift; . "$script_dir/coordinator_lib.sh"; '


@pytest.mark.parametrize(
    ("checkout", "project"),
    [
        (
            "C:/Users/me/Desktop/taiwan-stock-research",
            "C-Users-me-Desktop-taiwan-stock-research",
        ),
        ("/Users/me/stock-lab", "Users-me-stock-lab"),
        ("/home/runner/work/stock-lab", "home-runner-work-stock-lab"),
    ],
    ids=["windows", "macos", "linux"],
)
def test_the_master_index_project_is_named_after_the_checkout_path(
    h: Harness, checkout: str, project: str
) -> None:
    """#937: the default project follows the host's management checkout, as the engine names
    it, instead of one machine's path written into the lib."""
    result = h.run_bash(_LIB + 'cbm_project_name "$1"', h.ops.as_posix(), checkout)
    assert result.returncode == 0, result.stderr
    assert result.stdout == project


def test_cbm_calls_refuse_an_empty_project_name(h: Harness) -> None:
    """#937 review: a project name that could not be derived fails every CLI call by name,
    rather than letting index_repository build a second, unnamed project."""
    result = h.run_bash(
        _LIB + 'cbm_project=""; cbm_call index_status "{}"; echo "rc=$? $cbm_error"',
        h.ops.as_posix(),
    )
    assert "rc=1 " in result.stdout and "STOCK_CBM_PROJECT" in result.stdout
    assert not (h.fake / "cbm_calls.log").exists()


def test_epoch_helpers_round_trip(h: Harness) -> None:
    """#937: GNU date (Git Bash, Linux) or BSD date (macOS) give the same text."""
    result = h.run_bash(
        _LIB + 'epoch_fmt 1795240800; epoch_fmt 1795240800 "%Y-%m-%d %H:%M"; '
        "iso_epoch 2026-11-21T06:00:00Z",
        h.ops.as_posix(),
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split("\n")[:3] == [
        "2026-11-21T06:00:00Z",
        "2026-11-21 06:00",
        "1795240800",
    ]


def test_find_python_skips_a_python_older_than_3_12(h: Harness) -> None:
    """#937: macOS's /usr/bin/python3 is 3.9; an explicit one that old is refused by name."""
    old = h.root / "old-python"
    old.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    old.chmod(0o755)
    result = h.run_bash(
        _LIB + "find_python", h.ops.as_posix(), STOCK_PYTHON=old.as_posix()
    )
    assert result.returncode == 2
    assert "3.12" in result.stderr


def _guard(h: Harness, path: str, *mode: str) -> str:
    """guard_dir from the sandbox's coordinator_lib.sh: it only prints, never deletes."""
    result = h.run_bash(
        'script_dir="$1"; shift; . "$script_dir/coordinator_lib.sh"; guard_dir "$@"',
        h.ops.as_posix(),
        path,
        *mode,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_guard_dir_names_every_protected_path(h: Harness) -> None:
    other = h.root / "wt" / "task-253-other"
    closing = h.root / "wt" / "task-282-dryrun"
    for directory in (other, closing):
        directory.mkdir(parents=True)
        (directory / ".git").write_text("gitdir: x\n", encoding="utf-8")
    h.write(
        "git_worktrees.txt",
        f"worktree {h.repo.as_posix()}\n\nworktree {other.as_posix()}\n\n"
        f"worktree {closing.as_posix()}\n\n",
    )
    (h.home / "stock-lab-data" / "raw").mkdir(parents=True)
    protected = {
        "repo root": h.repo,
        "inside the repo": h.ops,
        "another worktree": other,
        "inside another worktree": other / "backend",
        "the worktree being closed": closing,
        "$HOME": h.home,
        "a parent of $HOME": h.root,
        "$STOCK_DATA_DIR": h.data,
        "under $STOCK_DATA_DIR": h.data / "logs",
        "$HOME/stock-lab-data": h.home / "stock-lab-data",
        "under a stock-lab-data": h.home / "stock-lab-data" / "raw",
        "a stock-lab-data elsewhere": h.root / "x" / "stock-lab-data",
    }
    for name, path in protected.items():
        assert path.resolve().is_relative_to(h.root.resolve()), name
        assert _guard(h, path.as_posix()), name
    # Roots cannot be sandbox stand-ins; guard_dir only reads them.
    assert _guard(h, "/")
    if os.name == "nt":
        assert _guard(h, "C:/") and _guard(h, "C:\\")
    allowed = h.root / "t282"
    allowed.mkdir()
    assert _guard(h, allowed.as_posix()) == ""
    # A worktree directory git no longer lists keeps its .git file until removed.
    gone = h.root / "wt" / "task-282-gone"
    gone.mkdir(parents=True)
    (gone / ".git").write_text("gitdir: x\n", encoding="utf-8")
    assert _guard(h, gone.as_posix())
    assert _guard(h, gone.as_posix(), "residual") == ""


# Run by _inner_pytest beside a copy of backend/tests/conftest.py: repositories in
# tmp_path as this file's Harness, test_worker_job and test_verify_tools build
# them (an empty .git directory, a .git file, a read-only git object file), one in a
# test that then skips; with INNER_KILL=1 a test exits the process before pytest's
# teardown, as a killed run does; with INNER_HOLD=<file> another keeps its repository
# until that file exists (#422).
INNER_TESTS = r"""
import os
import stat
import time

import pytest


def test_builds_repositories(tmp_path):
    (tmp_path / "repo" / ".git").mkdir(parents=True)
    (tmp_path / "linked").mkdir()
    (tmp_path / "linked" / ".git").write_text("gitdir: x\n")
    obj = tmp_path / "work" / ".git" / "objects" / "ab" / "cdef"
    obj.parent.mkdir(parents=True)
    obj.write_text("x")
    os.chmod(obj, stat.S_IREAD)
    (tmp_path / "work" / "debug.txt").write_text("kept")
    assert os.environ["INNER_FAIL"] == "0"


def test_skips_after_building_one(tmp_path):
    (tmp_path / "project" / ".git").mkdir(parents=True)
    pytest.skip("skipped with a .git in its tmp_path")


def test_killed_after_building_one(tmp_path):
    if os.environ["INNER_KILL"] != "1":
        pytest.skip("not killed")
    (tmp_path / "project" / ".git").mkdir(parents=True)
    os._exit(3)


def test_holds_one_until_released(tmp_path):
    hold = os.environ["INNER_HOLD"]
    if not hold:
        pytest.skip("not held")
    (tmp_path / "project" / ".git").mkdir(parents=True)
    open(hold + ".ready", "w").close()
    deadline = time.monotonic() + 100
    while not os.path.exists(hold) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert os.path.exists(hold)
"""


def _inner_run(
    h: Harness,
    fail: bool,
    basetemp: str = "b",
    kill: bool = False,
    hold: Path | None = None,
) -> tuple[Path, list[str], dict[str, str]]:
    """The command and environment of a pytest run with --basetemp in an engineer's temp
    directory outside the worktree, as #272 and #270 had it (C:/v270/pt/b): returns that
    directory too. Runs with another BASETEMP name go to the same directory, as #279's
    t279/b1, bf did. Every run records itself in <sandbox>/runs, never in the real
    home (#422)."""
    inner = h.root / "inner"
    inner.mkdir(exist_ok=True)
    shutil.copyfile(Path(__file__).with_name("conftest.py"), inner / "conftest.py")
    (inner / "test_inner.py").write_text(INNER_TESTS, encoding="utf-8")
    temp = h.root / "t290"
    (temp / "tmp").mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("STOCK_")}
    env.update(
        TMPDIR=str(temp / "tmp"),
        TEMP=str(temp / "tmp"),
        TMP=str(temp / "tmp"),
        PYTEST_RUNS_DIR=str(h.root / "runs"),
        # An OS error text in a warning is in the console's code page otherwise.
        PYTHONIOENCODING="utf-8",
        INNER_FAIL="1" if fail else "0",
        INNER_KILL="1" if kill else "0",
        INNER_HOLD=str(hold) if hold else "",
    )
    command = [sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-q"]
    command += ["--rootdir", str(inner), "--confcutdir", str(inner)]
    command += ["--basetemp", str(temp / basetemp), str(inner)]
    if hold:
        command += ["-k", "holds_one"]
    return temp, command, env


def _inner_pytest(
    h: Harness, fail: bool, basetemp: str = "b", kill: bool = False
) -> tuple[Path, subprocess.CompletedProcess]:
    temp, command, env = _inner_run(h, fail, basetemp, kill)
    # cwd backend: the copied conftest imports app and worker, as under CI.
    result = subprocess.run(
        command,
        cwd=ROOT / "backend",
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
    )
    return temp, result


def test_a_green_pytest_run_leaves_no_repository_in_its_basetemp(h: Harness) -> None:
    """#290: the repositories tests build in tmp_path made close_task.sh refuse an
    engineer's temp directory holding the --basetemp. conftest.py removes the basetemp
    of a green run, so the directory passes guard_dir as it is."""
    temp, result = _inner_pytest(h, fail=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "1 passed, 3 skipped" in result.stdout
    assert not (temp / "b").exists(), _repositories(temp)
    assert _guard(h, temp.as_posix()) == ""


def _repositories(top: Path) -> list[str]:
    return sorted(p.relative_to(top).as_posix() for p in top.rglob(".git"))


def test_a_failed_run_then_a_green_run_on_another_basetemp_leave_no_repository(
    h: Harness,
) -> None:
    """#304: a failed run kept its basetemp with the repositories in it, and the green
    run that followed took another basetemp and never cleared it (#278's s/b, #279's
    t279/bf). The failed run keeps its debug files but no .git, so the directory
    passes guard_dir as it is."""
    temp, failed = _inner_pytest(h, fail=True, basetemp="b1")
    assert failed.returncode == 1, failed.stdout + failed.stderr
    temp, green = _inner_pytest(h, fail=False, basetemp="b2")
    assert green.returncode == 0, green.stdout + green.stderr
    assert _repositories(temp) == []
    assert not (temp / "b2").exists()
    [debug] = (temp / "b1").rglob("debug.txt")
    assert debug.read_text(encoding="utf-8") == "kept"
    assert (debug.parent.parent / "repo").is_dir()
    assert _guard(h, temp.as_posix()) == ""


def test_a_killed_pytest_run_leaves_only_the_repository_of_the_test_it_was_in(
    h: Harness,
) -> None:
    """#304: a run killed before pytest_sessionfinish (a command timeout) has deleted the
    repositories of every test that finished; that of the test it was in stays, and
    guard_dir is not loosened for a basetemp: it refuses the directory and names it."""
    temp, result = _inner_pytest(h, fail=True, kill=True)
    assert result.returncode == 3, result.stdout + result.stderr
    [left] = _repositories(temp)
    assert left.startswith("b/test_killed_after_building_on"), left
    reason = _guard(h, temp.as_posix())
    assert reason.startswith("裡面有 .git（") and "test_killed" in reason, reason


def test_the_next_run_removes_the_repository_of_a_run_that_was_killed(
    h: Harness,
) -> None:
    """#422: a killed run keeps the repository of the test it was in, and the next run on
    another basetemp never visited it (#386, #394, #392: t<issue>/ was refused by
    close_task.sh each time). Every run now removes what the dead ones left when it
    starts, the other files of their basetemp stay for debugging."""
    temp, killed = _inner_pytest(h, fail=True, basetemp="full2", kill=True)
    assert killed.returncode == 3, killed.stdout + killed.stderr
    [left] = _repositories(temp)
    assert left.startswith("full2/test_killed_after_building_on"), left
    temp, green = _inner_pytest(h, fail=False, basetemp="full3")
    assert green.returncode == 0, green.stdout + green.stderr
    assert _repositories(temp) == []
    assert "removed 1 .git left in" in green.stderr, green.stderr
    assert (temp / "full2").is_dir() and not (temp / "full3").exists()
    assert not list((h.root / "runs").iterdir())
    assert _guard(h, temp.as_posix()) == ""


# What #386, #394 and #392 each found in t<issue>/ (#422): the basetemp of a run that was
# killed and the directory of the test it was in, with an empty repository.
KILLED_RUNS = (
    ("t386", "tmp/full2", "test_close_task_deletes_nothin0"),
    ("t394", "pf", "test_close_task_refuses_an_ext4"),
    ("t392", "tmp/full3", "test_close_task_takes_a_failed0"),
)


def test_the_next_run_removes_the_repositories_left_in_the_three_task_directories(
    h: Harness,
) -> None:
    """#422: the leftovers of t386, t394 and t392 as the sessions recorded them (a record
    in the runs directory, a marker nobody holds any more): one later run in a fourth
    directory removes all three, and every task directory passes guard_dir as it is."""
    runs = h.root / "runs"
    runs.mkdir()
    for number, (issue, basetemp, test_dir) in enumerate(KILLED_RUNS):
        top = h.root / issue / basetemp
        (top / test_dir / "repo" / ".git").mkdir(parents=True)
        (top / test_dir / "repo" / "debug.txt").write_text("kept", encoding="utf-8")
        token = f"{number:032x}"
        (top / f".pytest-run-{token}").write_text("", encoding="utf-8")
        (runs / f"{token}.json").write_text(
            json.dumps({"basetemp": str(top)}), encoding="utf-8"
        )
        assert _guard(h, (h.root / issue).as_posix()).startswith("裡面有 .git（")
    temp, green = _inner_pytest(h, fail=False, basetemp="b1")
    assert green.returncode == 0, green.stdout + green.stderr
    for issue, basetemp, test_dir in KILLED_RUNS:
        top = h.root / issue
        assert _repositories(top) == [], issue
        assert _guard(h, top.as_posix()) == "", issue
        assert (top / basetemp / test_dir / "repo" / "debug.txt").read_text(
            encoding="utf-8"
        ) == "kept"
    assert not list(runs.iterdir())


def test_a_run_that_is_still_going_keeps_its_repository_when_another_run_starts(
    h: Harness,
) -> None:
    """#422: the lock on the marker tells a run that died from one that is only slow. A
    second run starting while the first is in a test must leave its repository alone, and
    both clear their records when they end."""
    release = h.root / "release"
    temp, command, env = _inner_run(h, fail=False, basetemp="going", hold=release)
    going = subprocess.Popen(
        command,
        cwd=ROOT / "backend",
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    )
    try:
        ready = Path(f"{release}.ready")
        deadline = time.monotonic() + 100
        while not ready.exists() and going.poll() is None:
            assert time.monotonic() < deadline, "the first run never reached its test"
            time.sleep(0.1)
        assert ready.exists(), going.communicate()
        temp, other = _inner_pytest(h, fail=False, basetemp="other")
        assert other.returncode == 0, other.stdout + other.stderr
        assert "removed" not in other.stderr, other.stderr
        [kept] = _repositories(temp)
        assert kept.startswith("going/test_holds_one_until_releas"), kept
        assert len(list((h.root / "runs").glob("*.json"))) == 1
    finally:
        release.write_text("go", encoding="utf-8")
        try:
            out, err = going.communicate(timeout=100)
        except subprocess.TimeoutExpired:
            going.kill()
            out, err = going.communicate()
    assert going.returncode == 0, out + err
    assert _repositories(temp) == [] and not (temp / "going").exists()
    assert not list((h.root / "runs").iterdir())


def test_a_record_whose_basetemp_was_emptied_is_dropped_without_touching_it(
    h: Harness,
) -> None:
    """#422: nothing but the marker says a directory is still the basetemp of the
    session that was recorded. A directory that lost it (pytest emptied the basetemp for
    a new run, someone reused the path) keeps its repository; the record goes."""
    runs = h.root / "runs"
    runs.mkdir()
    reused = h.root / "t11" / "b"
    (reused / "work" / ".git").mkdir(parents=True)
    record = runs / f"{'a' * 32}.json"
    record.write_text(json.dumps({"basetemp": str(reused)}), encoding="utf-8")
    _, green = _inner_pytest(h, fail=False)
    assert green.returncode == 0, green.stdout + green.stderr
    assert (reused / "work" / ".git").is_dir()
    assert not record.exists()


def test_a_record_that_cannot_be_kept_does_not_change_the_result_of_the_run(
    h: Harness,
) -> None:
    """#422: the record is a convenience for the next run. With no directory to keep it
    in, the run only warns and ends as it would have, its own basetemp cleared."""
    (h.root / "runs").write_text(
        "a file where the directory should be", encoding="utf-8"
    )
    temp, green = _inner_pytest(h, fail=False)
    assert green.returncode == 0, green.stdout + green.stderr
    assert "this pytest run is not recorded" in green.stderr, green.stderr
    assert not (temp / "b").exists()


def test_a_failed_session_keeps_its_basetemp_without_a_repository(
    request, tmp_path: Path, capsys
) -> None:
    """#304: what no test's teardown reached (a module or session fixture's
    tmp_path_factory directory) loses its .git when the session ends unsuccessful;
    the rest of the basetemp stays for debugging."""
    basetemp = tmp_path / "basetemp"
    (basetemp / "fixture0" / "repo" / ".git").mkdir(parents=True)
    (basetemp / "fixture0" / "debug.txt").write_text("kept", encoding="utf-8")
    factory = SimpleNamespace(_basetemp=basetemp)
    session = SimpleNamespace(config=SimpleNamespace(_tmp_path_factory=factory))
    _conftest(request).pytest_sessionfinish(session, 1)
    assert _repositories(basetemp) == []
    assert (basetemp / "fixture0" / "repo").is_dir()
    assert (basetemp / "fixture0" / "debug.txt").read_text(encoding="utf-8") == "kept"
    assert "without its 1 .git (#304)" in capsys.readouterr().err


def test_dropping_repositories_does_not_follow_a_link(request, tmp_path: Path) -> None:
    """#304: the .git removal of a failed run does not enter a junction or symlink and
    deletes a .git that is a link as the link itself: what lies outside the basetemp
    stays as it was. Stand-ins under tmp_path only (#282)."""
    outside = tmp_path / "outside"
    (outside / ".git").mkdir(parents=True)
    (outside / "file.txt").write_text("k", encoding="utf-8")
    target = tmp_path / "target"
    target.mkdir()
    (target / "file.txt").write_text("k", encoding="utf-8")
    basetemp = tmp_path / "basetemp"
    (basetemp / "a" / ".git" / "objects").mkdir(parents=True)
    obj = basetemp / "a" / ".git" / "objects" / "cdef"
    obj.write_text("x", encoding="utf-8")
    obj.chmod(stat.S_IREAD)
    (basetemp / "b").mkdir()
    (basetemp / "b" / ".git").write_text("gitdir: x\n", encoding="utf-8")
    (basetemp / "c").mkdir()
    _link(outside, basetemp / "c" / "link")
    (basetemp / "d").mkdir()
    _link(target, basetemp / "d" / ".git")
    (basetemp / "a" / "debug.txt").write_text("kept", encoding="utf-8")

    failures: list = []
    assert _conftest(request)._drop_repositories(basetemp, failures) == 3
    assert failures == []
    # Path.rglob enters a junction, so the deleted paths are named one by one.
    for gone in ("a", "b", "d"):
        assert not os.path.lexists(basetemp / gone / ".git"), gone
    assert (basetemp / "a" / "debug.txt").read_text(encoding="utf-8") == "kept"
    assert (outside / ".git").is_dir() and (outside / "file.txt").is_file()
    assert (target / "file.txt").read_text(encoding="utf-8") == "k"
    link = basetemp / "c" / "link"
    assert (link / ".git").is_dir()
    if link.is_junction():
        os.rmdir(link)
    else:
        link.unlink()


def _conftest(request):
    """backend/tests/conftest.py as pytest loaded it for this run."""
    here = Path(__file__).with_name("conftest.py").resolve()
    return next(
        plugin
        for plugin in request.config.pluginmanager.get_plugins()
        if getattr(plugin, "__file__", None) and Path(plugin.__file__).resolve() == here
    )


def test_basetemp_cleanup_does_not_chmod_a_link(
    request, tmp_path: Path, monkeypatch
) -> None:
    """#290 review L2: the retry after a failed delete makes the path writable, but never
    through a link (a junction on Windows, a symlink elsewhere): chmod would reach its
    target outside the basetemp."""
    target = tmp_path / "outside"
    target.mkdir()
    link = tmp_path / "basetemp" / "link"
    link.parent.mkdir()
    _link(target, link)
    chmods: list[str] = []
    monkeypatch.setattr(os, "chmod", lambda path, *a, **k: chmods.append(str(path)))

    def delete_fails(path):
        raise PermissionError(path)

    failures: list = []
    _conftest(request)._retry_writable(delete_fails, str(link), failures)
    assert chmods == [] and [str(p) for p, _ in failures] == [str(link)]
    monkeypatch.undo()
    if link.is_junction():
        os.rmdir(link)
    else:
        link.unlink()
    assert target.is_dir()


@pytest.mark.skipif(
    os.name == "nt",
    reason="os.chmod follows a symlink on POSIX; Windows' Python 3.12 does not, and an "
    "unprivileged Windows user cannot make the read-only directory below",
)
def test_a_green_run_leaves_a_symlink_target_outside_the_basetemp_as_it_was(
    request, tmp_path: Path
) -> None:
    """#290 review L2 on a real tree: the symlink in a directory rmtree cannot write to
    fails to unlink and goes to the retry, which must not chmod its target."""
    target = tmp_path / "outside.txt"
    target.write_text("k", encoding="utf-8")
    target.chmod(0o644)
    sub = tmp_path / "basetemp" / "sub"
    sub.mkdir(parents=True)
    (sub / "link").symlink_to(target)
    sub.chmod(0o500)
    factory = SimpleNamespace(_basetemp=sub.parent)
    session = SimpleNamespace(config=SimpleNamespace(_tmp_path_factory=factory))
    try:
        _conftest(request).pytest_sessionfinish(session, 0)
    finally:
        sub.chmod(0o700)
    assert stat.S_IMODE(target.stat().st_mode) == 0o644
    assert target.read_text(encoding="utf-8") == "k"


@pytest.mark.parametrize(
    "state", ["dirty", "unmerged-commit", "busy-agent", "own-terminal"]
)
def test_close_task_deletes_nothing_when_the_worktree_is_in_use(
    close: Harness, state: str
) -> None:
    env = {}
    if state == "dirty":
        close.write("git_status.txt", " M backend/app/api.py\n")
    elif state == "unmerged-commit":
        close.write("git_ancestor_exit", "1")
    elif state == "busy-agent":
        close.answer("orca_terminal_wait", {"ok": False, "error": {"code": "timeout"}})
    else:
        env["ORCA_TERMINAL_HANDLE"] = "term_shell"
    result = close.close_task(close.extra, **env)
    assert result.returncode == 1, result.stdout + result.stderr
    _assert_nothing_deleted(close)


def test_close_task_takes_a_branch_orca_already_deleted_as_done(close: Harness) -> None:
    """#290: show-ref saw the branch, orca worktree rm deleted it, branch -D said "not
    found": the branch is gone, so the extra dirs and the board still follow."""
    close.write("git_branch_gone_at_delete", "")
    result = close.close_task(close.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    steps = line["steps"]
    assert "branch_already_gone" in steps and "branch_deleted" not in steps
    assert steps.index("branch_already_gone") < steps.index(
        f"extra_removed:{close.extra.as_posix()}"
    )
    assert "task/282-dryrun" not in close.branches() and not close.extra.exists()
    assert line["board"] == "完成"
    assert any("updateProjectV2" in c and "o=OPT-DONE" in c for c in close.calls("gh"))


@pytest.mark.parametrize("state", ["in-use", "unreadable"])
def test_close_task_stops_when_the_branch_cannot_be_deleted(
    close: Harness, state: str
) -> None:
    """#290: a branch that is still there after branch -D (checked out elsewhere) is a
    failed step: exit 3, the extra dirs stay and the board is not set to 完成. So is one
    show-ref then cannot read (128): only its 1 means the branch is gone (review L1)."""
    close.write("git_branch_in_use", "")
    if state == "unreadable":
        close.write("git_unreadable_after_delete", "")
    result = close.close_task(close.extra)
    assert result.returncode == 3, result.stdout + result.stderr
    line = _json_line(result)
    assert line["error"] == "刪本地 branch 失敗：task/282-dryrun"
    assert not [s for s in line["steps"] if s.startswith(("branch_", "extra_"))]
    assert line["board"] == ""
    assert not [c for c in close.calls("gh") if "updateProjectV2" in c]
    assert "task/282-dryrun" in close.branches()
    assert (close.extra / "deps" / "a.txt").is_file()


# --- close_task.sh: Docker resources (#360) ------------------------------------------

# The task's resources: compose's <project>-<service> images and <project>_<name> volumes and
# networks (projects t282-a, t282, task-282-x), images tagged t282/t282-*, a container named
# for the task and one made from its image under a random name.
OURS = {
    "containers": [
        (
            "t282-a-backend-1",
            "exited",
            "t282-a-backend",
            "t282-a_stock-data",
            "t282-a_default",
        ),
        ("task-282-run", "created", "alpine:3.20", "", "bridge"),
        ("elated_turing", "exited", "stock-lab-backend:t282", "", "bridge"),
    ],
    "images": [
        "stock-lab-backend:t282",
        "stock-lab-web:t282-a",
        "t282-a-backend:latest",
        "task-282-x-web:latest",
    ],
    "volumes": ["t282_stock-data", "t282-a_stock-data", "task-282_cache"],
    "networks": ["t282_default", "t282-a_default"],
}
# Everything else: base images, dangling ones, the user's other projects, and Issues 2820 and
# 28, whose names start with the same digits.
THEIRS = {
    "containers": [
        (
            "t2820-a-backend-1",
            "exited",
            "t2820-a-backend",
            "t2820_stock-data",
            "t2820_default",
        ),
        ("user-db", "exited", "postgres:16", "userdata", "bridge"),
    ],
    "images": [
        "python:3.12-slim",
        "node:22-alpine",
        "nginx:1.27-alpine",
        "alpine:3.20",
        "<none>:<none>",
        "postgres:16",
        "myproj-app:latest",
        "stock-lab-backend:latest",
        "stock-lab-backend:t2820",
        "t2820-backend:latest",
        "t28-backend:latest",
    ],
    "volumes": ["userdata", "t2820_stock-data", "t28_cache"],
    "networks": ["bridge", "host", "none", "t2820_default"],
}
KINDS = {
    "containers": "container",
    "images": "image",
    "volumes": "volume",
    "networks": "network",
}
DOCKER_DELETES = (
    "rm ",
    "rmi ",
    "volume rm ",
    "network rm ",
    "image prune",
    "builder prune",
)


def _docker_names(rows: list) -> list[str]:
    return [row[0] if isinstance(row, tuple) else row for row in rows]


def _set_docker(h: Harness, **kinds: list) -> None:
    for kind, rows in kinds.items():
        lines = []
        for row in rows:
            if kind == "images":
                row = tuple(row.rsplit(":", 1))
            lines.append("\t".join(row) if isinstance(row, tuple) else row)
        h.write(f"docker_{kind}.tsv", "".join(f"{line}\n" for line in lines))


def _docker_left(h: Harness, kind: str) -> list[str]:
    path = h.fake / f"docker_{kind}.tsv"
    rows = [line.split("\t") for line in path.read_text("utf-8").splitlines() if line]
    return [f"{r[0]}:{r[1]}" if kind == "images" else r[0] for r in rows]


def _docker_deletes(h: Harness) -> list[str]:
    return [c for c in h.calls("docker") if c.startswith(DOCKER_DELETES)]


def _docker_steps(line: dict) -> list[str]:
    return [s for s in line["steps"] if s.startswith("docker_")]


def _removed(kinds: dict) -> list[str]:
    return [
        f"docker_removed:{KINDS[kind]}:{name}"
        for kind in KINDS
        for name in _docker_names(kinds[kind])
    ]


@pytest.fixture
def docker(close: Harness) -> Harness:
    _set_docker(close, **{kind: OURS[kind] + THEIRS[kind] for kind in KINDS})
    return close


def _assert_theirs_left(h: Harness) -> None:
    for kind in KINDS:
        assert _docker_left(h, kind) == _docker_names(THEIRS[kind]), kind


def test_close_task_removes_the_docker_resources_named_for_the_task(
    docker: Harness,
) -> None:
    """AC-1 (#360): every kind of the task's resources goes, containers first, each by name
    (images as repository:tag, never -f); base images, dangling ones, other projects' and
    those of Issues 2820 and 28 stay. With no other Docker task, dangling images and build
    cache are pruned last."""
    result = docker.close_task(docker.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert _docker_steps(line) == _removed(OURS) + [
        "docker_pruned:images",
        "docker_pruned:build_cache",
    ]
    steps = line["steps"]
    assert steps.index(f"extra_removed:{docker.extra.as_posix()}") < steps.index(
        "docker_removed:container:t282-a-backend-1"
    )
    _assert_theirs_left(docker)
    assert _docker_deletes(docker) == [
        *(f"rm {name}" for name in _docker_names(OURS["containers"])),
        *(f"rmi {name}" for name in OURS["images"]),
        *(f"volume rm {name}" for name in OURS["volumes"]),
        *(f"network rm {name}" for name in OURS["networks"]),
        "image prune -f",
        "builder prune -f --all --filter until=168h",
    ]
    assert line["board"] == "完成"


@pytest.mark.parametrize(
    "row",
    [
        ("t282-a-web-1", "running", "nginx:1.27-alpine", "", "bridge"),
        ("busy", "running", "stock-lab-web:t282-a", "", "bridge"),
        ("busy", "running", "alpine:3.20", "t282_stock-data", "bridge"),
        ("busy", "running", "alpine:3.20", "userdata", "bridge,t282-a_default"),
        ("t282-a-scheduler-1", "paused", "alpine:3.20", "", "bridge"),
    ],
    ids=["named", "image", "volume", "network", "paused"],
)
def test_close_task_keeps_the_docker_resources_while_one_runs(
    docker: Harness, row: tuple
) -> None:
    """AC-1 (#360): a running container named for the task or using one of its images,
    volumes or networks: none of the task's resources is deleted, the JSON says which
    container and what was kept, and nothing is pruned. The close itself goes on."""
    _set_docker(docker, containers=OURS["containers"] + THEIRS["containers"] + [row])
    result = docker.close_task(docker.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    kept = [
        f"docker_kept:{KINDS[kind]}:{name}"
        for kind in KINDS
        for name in _docker_names(OURS[kind])
    ]
    assert _docker_steps(line) == [
        f"docker_running:{row[0]}",
        *kept,
        "docker_prune_skipped:running_containers",
    ]
    assert not _docker_deletes(docker)
    assert _docker_left(docker, "images") == OURS["images"] + THEIRS["images"]
    assert line["board"] == "完成" and not docker.wt.exists()


@pytest.mark.parametrize(
    "why", ["volume", "image-tag", "subtask", "unknown", "running"]
)
def test_close_task_leaves_the_prune_to_the_last_docker_task(
    docker: Harness, why: str
) -> None:
    """AC-1 (#360): the task's own resources go, but dangling images and build cache stay
    while another Docker task is in progress: worktree task/253-other has resources named
    t253 (a volume, an image tag), or its HEAD holds INTEGRATION's first commit of its own
    (a Docker subtask), or git cannot tell (exit 128); or while any container runs."""
    first = "e" * 40
    reason = "docker_prune_skipped:other_docker_tasks:253"
    if why == "volume":
        _set_docker(
            docker, volumes=OURS["volumes"] + THEIRS["volumes"] + ["t253_stock-data"]
        )
    elif why == "image-tag":
        _set_docker(
            docker, images=OURS["images"] + THEIRS["images"] + ["stock-lab-api:t253"]
        )
    elif why in ("subtask", "unknown"):
        docker.write("git_rev_list.txt", f"{first}\n{'f' * 40}\n")
        docker.write(f"git_ancestor_exit_{first}", "0" if why == "subtask" else "128")
    else:
        row = ("user-web", "running", "nginx:1.27-alpine", "", "bridge")
        _set_docker(
            docker, containers=OURS["containers"] + THEIRS["containers"] + [row]
        )
        reason = "docker_prune_skipped:running_containers"
    result = docker.close_task(docker.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert _docker_steps(line) == _removed(OURS) + [reason]
    assert not [c for c in docker.calls("docker") if "prune" in c]
    if why == "subtask":
        assert f"merge-base --is-ancestor {first} {SHA}" in _git_subcommands(docker)


def test_close_task_prunes_when_no_other_worktree_is_a_docker_subtask(
    docker: Harness,
) -> None:
    """AC-1 (#360): INTEGRATION has commits of its own, but task/253-other's HEAD holds none
    of them (merge-base exit 1): it is no Docker task, so the prune runs."""
    first = "e" * 40
    docker.write("git_rev_list.txt", f"{first}\n")
    docker.write(f"git_ancestor_exit_{first}", "1")
    result = docker.close_task(docker.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _docker_steps(_json_line(result))[-2:] == [
        "docker_pruned:images",
        "docker_pruned:build_cache",
    ]
    assert any(
        c.startswith(
            f"rev-list --first-parent --reverse origin/master..origin/{INTEGRATION}"
        )
        for c in _git_subcommands(docker)
    )


@pytest.mark.parametrize("case", ["master", "integration", "no-board"])
def test_close_task_prunes_only_for_a_docker_task(close: Harness, case: str) -> None:
    """#360: a task with no Docker resources deletes nothing in Docker; it prunes only when
    it is a Docker subtask (its PR went into an integration branch). A dry run (--no-board)
    never prunes, even with resources of its own."""
    args = ["--extra-dir", close.extra.as_posix()]
    if case == "integration":
        _integration_green(close)
    elif case == "no-board":
        _set_docker(close, volumes=["t282_stock-data"])
        args.insert(0, "--no-board")
    result = close.run("close_task.sh", "282", *args)
    assert result.returncode == 0, result.stdout + result.stderr
    expected = {
        "master": ["docker_none", "docker_prune_skipped:no_task_resources"],
        "integration": [
            "docker_none",
            "docker_pruned:images",
            "docker_pruned:build_cache",
        ],
        "no-board": [
            "docker_removed:volume:t282_stock-data",
            "docker_prune_skipped:not_requested",
        ],
    }[case]
    assert _docker_steps(_json_line(result)) == expected
    assert bool([c for c in close.calls("docker") if "prune" in c]) == (
        case == "integration"
    )


@pytest.mark.parametrize("how", ["missing", "down", "hangs"])
def test_close_task_skips_docker_when_it_does_not_answer(
    docker: Harness, how: str
) -> None:
    """AC-1 (#360): no docker command, no daemon, or a daemon that does not answer within the
    time limit: one docker_skipped step, nothing in Docker deleted, and the close is done."""
    docker.write(f"docker_{how}", "")
    started = datetime.now()
    result = docker.close_task(docker.extra, CLOSE_TASK_DOCKER_TIMEOUT="2")
    elapsed = (datetime.now() - started).total_seconds()
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    reason = {"missing": "no_docker", "down": "daemon_unreachable", "hangs": "timeout"}[
        how
    ]
    assert _docker_steps(line) == [f"docker_skipped:{reason}"]
    assert len(docker.calls("docker")) == 1 and not _docker_deletes(docker)
    assert _docker_left(docker, "volumes") == OURS["volumes"] + THEIRS["volumes"]
    assert line["board"] == "完成" and "task/282-dryrun" not in docker.branches()
    # The fake would hang for 60 s: only the time limit ends it.
    assert elapsed < 40


def test_close_task_reports_a_docker_resource_it_could_not_delete(
    docker: Harness,
) -> None:
    """#360: a volume docker refuses to delete is a docker_failed step; the other resources
    and the prune still go, and the close does not fail."""
    docker.write("docker_fails.txt", "t282_stock-data\n")
    result = docker.close_task(docker.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _docker_steps(_json_line(result))
    expected = _removed(OURS)
    expected[expected.index("docker_removed:volume:t282_stock-data")] = (
        "docker_failed:volume:t282_stock-data"
    )
    assert steps == expected + ["docker_pruned:images", "docker_pruned:build_cache"]
    assert "t282_stock-data" in _docker_left(docker, "volumes")


# The production project's containers (#941): api and web run all the time on the host.
PROD = [
    (
        "stock-lab-api-1",
        "running",
        "stock-lab-backend:v1.2.76",
        "stock-lab_stock-data",
        "stock-lab_default",
        "stock-lab",
    ),
    (
        "stock-lab-web-1",
        "running",
        "stock-lab-web:v1.2.76",
        "",
        "stock-lab_default",
        "stock-lab",
    ),
]


def test_close_task_prunes_while_only_the_production_containers_run(
    docker: Harness,
) -> None:
    """AC-1 (#941): the production project's running api and web do not hold up the prune:
    the task's resources go, then dangling images and build cache, and production's
    images, volume and network stay. Before #941 any running container skipped it."""
    _set_docker(docker, containers=OURS["containers"] + THEIRS["containers"] + PROD)
    _set_docker(
        docker,
        volumes=OURS["volumes"]
        + THEIRS["volumes"]
        + ["stock-lab_stock-data", "stock-lab-research"],
    )
    result = docker.close_task(docker.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert _docker_steps(line) == _removed(OURS) + [
        "docker_pruned:images",
        "docker_pruned:build_cache",
    ]
    assert _docker_left(docker, "containers") == _docker_names(
        THEIRS["containers"] + PROD
    )
    assert _docker_left(docker, "volumes")[-2:] == [
        "stock-lab_stock-data",
        "stock-lab-research",
    ]
    assert "stock-lab-backend:latest" in _docker_left(docker, "images")


@pytest.mark.parametrize("why", ["other-task", "no-project", "other-project"])
def test_close_task_with_production_running_still_skips_the_prune_for_other_work(
    docker: Harness, why: str
) -> None:
    """AC-1 (#941): with production running, the prune is still left alone while another
    Docker task is in progress (worktree task/253-other has a t253 volume), or while a
    container of no compose project (a research `docker run`) or of another project runs."""
    containers = OURS["containers"] + THEIRS["containers"] + PROD
    reason = "docker_prune_skipped:running_containers"
    if why == "other-task":
        _set_docker(
            docker, volumes=OURS["volumes"] + THEIRS["volumes"] + ["t253_stock-data"]
        )
        reason = "docker_prune_skipped:other_docker_tasks:253"
    elif why == "no-project":
        containers.append(
            ("research", "running", "stock-lab-backend:v1", "stock-lab-research", "")
        )
    else:
        containers.append(
            ("myproj-app-1", "running", "myproj-app:latest", "", "bridge", "myproj")
        )
    _set_docker(docker, containers=containers)
    result = docker.close_task(docker.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _docker_steps(_json_line(result)) == _removed(OURS) + [reason]
    assert not [c for c in docker.calls("docker") if "prune" in c]


def test_docker_listing_asks_for_the_compose_project_label(docker: Harness) -> None:
    """#941: the container listing carries the compose project, which tells production's
    containers apart."""
    docker.close_task(docker.extra)
    ps = next(c for c in docker.calls("docker") if c.startswith("ps -a"))
    assert ps.endswith('\t{{.Label "com.docker.compose.project"}}')


# --- #1503: the task name rule written once, the Docker settings failing safe -------------

# Names around Issue 36 (and 3, 360, 776): the rule before #1503, written out, judges each the
# same as task_name_re built from workflow.json task_prefixes.
RULE_NAMES = (
    "t36",
    "t360",
    "t036",
    "t3",
    "t36x",
    "t36.1",
    "t36-a",
    "t36_b",
    "t36-",
    "t36.",
    "task-36",
    "task-36_x",
    "task-36-x",
    "task-36.y",
    "task-36x",
    "task-360",
    "task-036",
    "task36",
    "task--36",
    "t-36",
    "tt36",
    "xt36",
    "T36",
    "TASK-36",
    "ta36",
    "t",
    "task-",
    "36",
    "",
    "stock-lab",
    "stock-lab-backend",
    "stock-lab_stock-data",
    "stock-lab-research",
    "task-776_research",
    "t776",
    "evidence/36",
    "t36/x",
    "t 36",
    "-t36",
    "t36　",
)
RULE_ISSUES = ("36", "3", "360", "776", "036")


def test_the_task_name_rule_judges_as_before(h: Harness) -> None:
    """AC-2 (#1503): owned_name (docker_cleanup, docker_task_issues) and sweep.sh's listing
    (awk, task_name_re) give every name the same answer as the rule written out before,
    ^(t|task-)<n>([-_.]|$); sweep.sh's commitments (Python, task_prefix_alt) the same as
    its old pattern."""
    names = "\n".join(RULE_NAMES) + "\n"
    h.write("names.txt", names)
    code = r"""
script_dir="$1"; . "$script_dir/coordinator_lib.sh" || exit 9
printf 'alt\t%s\n' "$task_prefix_alt"
while IFS= read -r name; do
  for n in 36 3 360 776 036; do
    old=0 new=0
    [[ "$name" =~ ^(t|task-)$n([-_.]|$) ]] && old=1
    owned_name "$n" "$name" && new=1
    printf 'owned\t%s\t%s\t%s\t%s\n' "$n" "$name" "$old" "$new"
  done
done < "$FAKE_DIR/names.txt"
# The listing's numbers: the old awk and the new one, over the same names.
listing="$(sed 's/^/volume\t/' "$FAKE_DIR/names.txt")"
old="$(printf '%s\n' "$listing" | awk -F '\t' '{ if (match($2, /^(t|task-)[0-9]+([-_.]|$)/)) { s = substr($2, 1, RLENGTH); gsub(/[^0-9]/, "", s); print $2 "=" (s + 0) } }')"
new="$(printf '%s\n' "$listing" | awk -F '\t' -v re="$task_name_re" '{ if (match($2, re)) { s = substr($2, 1, RLENGTH); gsub(/[^0-9]/, "", s); print $2 "=" (s + 0) } }')"
printf 'awk_old\t%s\n' "$old" | paste -sd ' ' -
printf 'awk_new\t%s\n' "$new" | paste -sd ' ' -
"""
    result = h.run_bash(code, h.ops.as_posix())
    assert result.returncode == 0, result.stdout + result.stderr
    lines = [line.split("\t") for line in result.stdout.splitlines()]
    alt = next(line[1] for line in lines if line[0] == "alt")
    assert alt == "t|task-"
    owned = [line for line in lines if line[0] == "owned"]
    assert len(owned) == len(RULE_NAMES) * len(RULE_ISSUES)
    differ = [(n, name) for _, n, name, old, new in owned if old != new]
    assert differ == []
    # The table is not empty both ways: some names are owned, most are not.
    assert ("36", "task-36_x") in [
        (n, name) for _, n, name, _, new in owned if new == "1"
    ]
    assert ("36", "t360") in [(n, name) for _, n, name, _, new in owned if new == "0"]
    awk_old = next(line[1] for line in lines if line[0] == "awk_old")
    awk_new = next(line[1] for line in lines if line[0] == "awk_new")
    assert awk_new == awk_old and "task-776_research=776" in awk_new
    # sweep.sh's commitments: its pattern line, run with the prefixes as sweep.sh passes them.
    line = next(
        x.strip()
        for x in (h.ops / "sweep.sh").read_text(encoding="utf-8").splitlines()
        if x.strip().startswith("name = re.compile(")
    )
    scope = {"re": re, "sys": SimpleNamespace(argv=["-c", "ops", "logs", alt])}
    exec(line, scope)
    old = re.compile(r"(?<![A-Za-z0-9])(?:t|task-|evidence/)0*([0-9]+)(?![0-9])")
    texts = (
        *RULE_NAMES,
        "結案先不清 ~/t282",
        "留著 task-776_research 給 #790",
        "evidence/036 與 t0 與 task-007",
        "https://github.com/o/r/issues/36#issuecomment-1",
        "at36 xtask-36 t36x2 t 36",
    )
    for text in texts:
        assert scope["name"].findall(text) == old.findall(text), text


def _docker_settings(h: Harness, change: dict) -> None:
    """The sandbox copy of workflow.json with CHANGE (None: the key left out)."""
    path = h.ops / "workflow.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data.update(change)
    for key, value in change.items():
        if value is None:
            del data[key]
    path.write_text(json.dumps(data), encoding="utf-8")


# (change to workflow.json, words of the step's reason): a key left out or empty, a value
# of the wrong form (a pattern that would take every name, a digit, not a list), and a
# production project named like a task's resources.
BAD_DOCKER_SETTINGS = [
    pytest.param({"compose_project": None}, "缺鍵 compose_project", id="no-project"),
    pytest.param({"task_prefixes": None}, "缺鍵 task_prefixes", id="no-prefixes"),
    pytest.param({"compose_project": ""}, "compose_project 要是", id="empty-project"),
    pytest.param({"task_prefixes": []}, "task_prefixes 要是", id="empty-prefixes"),
    pytest.param({"task_prefixes": [""]}, "task_prefixes 要是", id="empty-prefix"),
    pytest.param({"task_prefixes": [".*"]}, "task_prefixes 要是", id="pattern"),
    pytest.param({"task_prefixes": ["t|x"]}, "task_prefixes 要是", id="alternation"),
    pytest.param({"task_prefixes": ["t1"]}, "task_prefixes 要是", id="digit"),
    pytest.param({"task_prefixes": "t"}, "task_prefixes 要是", id="not-a-list"),
    pytest.param(
        {"compose_project": "Stock Lab"}, "compose_project 要是", id="bad-project"
    ),
    pytest.param(
        {"compose_project": "t36"}, "是任務資源的名字", id="project-is-a-task-name"
    ),
]


def _no_docker_delete(h: Harness) -> None:
    assert _docker_deletes(h) == []
    assert not [c for c in h.calls("docker") if "prune" in c]


@pytest.mark.parametrize(("change", "reason"), BAD_DOCKER_SETTINGS)
def test_close_task_deletes_no_docker_resource_with_bad_docker_settings(
    docker: Harness, change: dict, reason: str
) -> None:
    """AC-3 (#1503): a Docker key of workflow.json missing, empty or bad: close_task.sh
    calls no docker at all and says why in one step; the rest of the close runs as before
    (the --extra-dir goes, the board is set)."""
    _docker_settings(docker, change)
    result = docker.close_task(docker.extra)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    steps = _docker_steps(line)
    assert len(steps) == 1 and steps[0].startswith("docker_skipped:config:"), steps
    assert reason in steps[0]
    assert docker.calls("docker") == []
    for kind in KINDS:
        assert _docker_left(docker, kind) == _docker_names(OURS[kind] + THEIRS[kind])
    assert f"extra_removed:{docker.extra.as_posix()}" in line["steps"]


@pytest.mark.parametrize(("change", "reason"), BAD_DOCKER_SETTINGS)
def test_sweep_deletes_no_docker_resource_with_bad_docker_settings(
    swept: Harness, change: dict, reason: str
) -> None:
    """AC-3 (#1503): the same for sweep.sh: no docker call, no prune, one step with the
    reason. A bad production project leaves the directories to the rules before; without
    good prefixes a commitment's t<n> cannot be read, so every task's directory stays
    (fewer deletes, never more)."""
    volumes = _docker_left(swept, "volumes")
    _docker_settings(swept, change)
    _, line = _sweep(swept)
    steps = line["steps"]
    config = [s for s in steps if s.startswith(("docker_", "sweep_kept:docker"))]
    assert len(config) == 1 and config[0].startswith("docker_skipped:config:"), steps
    assert reason in config[0]
    assert swept.calls("docker") == []
    for kind in KINDS:
        assert _docker_left(swept, kind), kind
    assert _docker_left(swept, "volumes") == volumes
    t100 = (swept.home / "t100").as_posix()
    if "task_prefixes" in change:
        assert "sweep_skipped:commitments_unreadable:task_prefixes" in steps
        assert f"sweep_kept:dir:{t100}:commitments_unreadable" in steps
        assert (swept.home / "t100" / "b1").is_dir()
    else:
        assert f"sweep_removed:dir:{t100}" in steps


@pytest.mark.parametrize("script", ["close_task.sh", "sweep.sh"])
def test_unreadable_settings_stop_before_any_delete(
    docker: Harness, script: str
) -> None:
    """AC-3 (#1503): workflow.json that cannot be read stops close_task.sh and sweep.sh
    at the start (#1433: exit 2, the path and the reason on stderr), before any docker
    call or directory delete."""
    (docker.ops / "workflow.json").write_text('{"github_owner": "x",', encoding="utf-8")
    (docker.home / "t100").mkdir()
    _issue(docker, 100, "closed")
    if script == "close_task.sh":
        result = docker.close_task(docker.extra)
    else:
        result = docker.run(script, STOCK_SWEEP="on", CLAUDE_CODE_SESSION_ID=S_SELF)
    assert result.returncode == 2, result.stdout + result.stderr
    assert "workflow.json" in result.stderr and "不是有效的 JSON" in result.stderr
    assert docker.calls("docker") == []
    _no_docker_delete(docker)
    assert (docker.extra / "deps" / "a.txt").is_file()
    assert (docker.home / "t100").is_dir()
    for kind in KINDS:
        assert _docker_left(docker, kind) == _docker_names(OURS[kind] + THEIRS[kind])


def test_docker_prune_refuses_bad_docker_settings(h: Harness) -> None:
    """#1503: docker_prune checks the settings itself (sweep.sh calls it at its end)."""
    _docker_settings(h, {"compose_project": None})
    code = r"""
script_dir="$1"; . "$script_dir/coordinator_lib.sh" || exit 9
steps=()
docker_prune "" ""
printf '%s\n' "${steps[@]}"
"""
    result = h.run_bash(code, h.ops.as_posix())
    assert result.returncode == 0, result.stdout + result.stderr
    (step,) = result.stdout.splitlines()
    assert (
        step.startswith("docker_prune_skipped:config:")
        and "缺鍵 compose_project" in step
    )
    assert h.calls("docker") == []


# --- Claude Code scratchpads (#472) ---------------------------------------------------
# Every directory below lies under the sandbox's TEMP (Harness.temp): the refusals are
# tested on stand-ins only, never on the real Temp, a worktree or the data directory (#282).

S_ENG = "11111111-1111-4111-8111-111111111111"  # the engineer's 回報：開工
S_HANDOVER = "22222222-2222-4222-8222-222222222222"  # a second 回報：開工 (a handover)
S_SELF = "33333333-3333-4333-8333-333333333333"  # the session running close_task.sh
S_OTHER = "44444444-4444-4444-8444-444444444444"  # another task's session
S_QUESTION = "55555555-5555-4555-8555-555555555555"  # named in a 提問, not a 開工
S_LINK = "66666666-6666-4666-8666-666666666666"  # its directory is a junction/symlink
S_MISSING = "77777777-7777-4777-8777-777777777777"  # named, but no directory
S_OLD = "88888888-8888-4888-8888-888888888888"  # in the task's old-format directory


def _start(
    *sessions: str,
    first: str = "回報：開工",
    cid: int = 1,
    tail: str = "",
    author: str = "OWNER",
) -> dict:
    lines = [first, "", "- branch：`task/282-dryrun`"]
    lines += [f"- session：`{s}`{tail}" for s in sessions]
    body = "\n".join(lines + ["- HEAD：`" + SHA + "`"])
    return {
        "id": cid,
        "author_association": author,
        "body": body,
        "html_url": f"https://github.com/YiCheng0608/stock-lab/issues/282#issuecomment-{cid}",
    }


def _old_format(path: Path) -> str:
    """The old Claude Code project directory name of a working directory."""
    return re.sub(r"[^A-Za-z0-9]", "-", path.as_posix())


def _session(top: Path, name: str, *files: str) -> Path:
    directory = top / name
    (directory / "scratchpad").mkdir(parents=True)
    for file in files or ("note.txt",):
        (directory / "scratchpad" / file).write_text(name, encoding="utf-8")
    return directory


def _scratch_steps(line: dict) -> list[str]:
    return [s for s in line["steps"] if s.startswith("scratchpad_")]


@pytest.fixture
def scratch(close: Harness):
    claude = close.temp / "claude"
    hashed, other = claude / "09e6f7bbfb126098", claude / "18fda106b57dcbd6"
    close.claude, close.hashed, close.other_project = claude, hashed, other
    eng = _session(hashed, S_ENG)
    # A junction (a symlink on Linux) inside the scratchpad, to a directory outside Temp.
    outside = close.root / "outside-node-modules"
    outside.mkdir()
    (outside / "keep.txt").write_text("keep", encoding="utf-8")
    _link(outside, eng / "scratchpad" / "node_modules")
    close.outside = outside
    for name in (S_SELF, S_OTHER, S_QUESTION, "not-a-uuid"):
        _session(hashed, name)
    # Third level and first level, with an engineer's id as the name: not session
    # directories, so neither is deleted.
    _session(hashed / "deep", S_ENG)
    _session(claude, S_ENG)
    _session(other, S_HANDOVER)
    # The session directory itself is a junction/symlink to outside Temp: only the link goes.
    linked = close.root / "outside-session"
    _session(linked.parent, linked.name)
    _link(linked, other / S_LINK)
    close.linked = linked
    # The task's own old-format directory, and two that only look like it.
    old = claude / _old_format(close.wt)
    _session(old, S_OLD)
    close.old = old
    close.lookalikes = [
        claude / (_old_format(close.wt) + "-x"),
        claude / _old_format(close.root / "wt" / "task-2820-other"),
    ]
    for top in close.lookalikes:
        _session(top, S_OLD)
    close.answer(
        "gh_comments",
        [
            # As engineers write it: the model after the id.
            _start(S_ENG, cid=1, tail="（claude-opus-5-5）"),
            _start(S_QUESTION, first="提問：要不要換手？", cid=2),
            _start(S_HANDOVER, first="\n回報：開工（換手）", cid=3, author="MEMBER"),
            # The repo is public: an outside account names another task's live session.
            _start(S_OTHER, cid=5, author="NONE"),
            _start(S_OTHER, cid=6, author="CONTRIBUTOR"),
            # Not ids: a non-UUID, and S_OTHER with one more character.
            _start(
                S_LINK, S_SELF, S_MISSING, "not-a-uuid", S_OTHER + "0", S_ENG, cid=4
            ),
        ],
    )
    yield close
    for link in (eng / "scratchpad" / "node_modules", other / S_LINK):
        if link.is_symlink():
            link.unlink()
        elif link.is_junction():
            os.rmdir(link)


def test_close_task_removes_the_scratchpads_its_start_reports_name(
    scratch: Harness,
) -> None:
    """AC-1 (#472): the session directories every 回報：開工 names (a handover's too) and
    the task's old-format directory go; another session's (also when an outside account's
    回報：開工 names it, PR #485 review), this session's, a non-UUID name, a third-level and
    a first-level directory stay."""
    result = scratch.close_task(scratch.extra, CLAUDE_CODE_SESSION_ID=S_SELF)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    hashed, other, old = scratch.hashed, scratch.other_project, scratch.old
    assert _scratch_steps(line) == [
        f"scratchpad_removed:{(hashed / S_ENG).as_posix()}",
        f"scratchpad_removed:{(other / S_HANDOVER).as_posix()}",
        f"scratchpad_removed:{(other / S_LINK).as_posix()}",
        f"scratchpad_skipped:own_session:{(hashed / S_SELF).as_posix()}",
        f"scratchpad_skipped:not_found:{S_MISSING}",
        f"scratchpad_removed:{(old / S_OLD).as_posix()}",
        f"scratchpad_removed:{old.as_posix()}",
    ]
    assert line["board"] == "完成"
    assert not (hashed / S_ENG).exists() and not (other / S_HANDOVER).exists()
    assert not old.exists()
    for kept in (
        hashed / S_SELF,
        hashed / S_OTHER,
        hashed / S_QUESTION,
        hashed / "not-a-uuid",
        hashed / "deep" / S_ENG,
        scratch.claude / S_ENG,
        *(top / S_OLD for top in scratch.lookalikes),
    ):
        assert (kept / "scratchpad" / "note.txt").is_file(), kept


@pytest.mark.skipif(
    os.name == "nt", reason="a fake Darwin uname turns Git Bash's paths off"
)
def test_close_task_finds_the_scratchpads_under_the_macos_root(
    scratch: Harness,
) -> None:
    """#937: on macOS Claude Code keeps scratchpads under /private/tmp/claude-<uid> and TEMP
    is not set; close_task.sh looks there (STOCK_CLAUDE_TMP_ROOT in its place here, with a
    uname that answers Darwin) and removes the same directories as under $TEMP/claude."""
    uname = scratch.bin / "uname"
    uname.write_text("#!/bin/sh\necho Darwin\n", encoding="utf-8")
    uname.chmod(0o755)
    result = scratch.run_bash(
        'unset TEMP; exec bash "$@"',
        (scratch.ops / "close_task.sh").as_posix(),
        "282",
        "--extra-dir",
        scratch.extra.as_posix(),
        CLAUDE_CODE_SESSION_ID=S_SELF,
        STOCK_CLAUDE_TMP_ROOT=scratch.claude.as_posix(),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _scratch_steps(_json_line(result))
    assert f"scratchpad_removed:{(scratch.hashed / S_ENG).as_posix()}" in steps
    assert (
        f"scratchpad_skipped:own_session:{(scratch.hashed / S_SELF).as_posix()}"
        in steps
    )
    assert not (scratch.hashed / S_ENG).exists()
    assert (scratch.hashed / S_SELF / "scratchpad" / "note.txt").is_file()


def test_close_task_only_unlinks_links_in_and_at_a_scratchpad(scratch: Harness) -> None:
    """AC-3 (#472): a junction/symlink inside a session directory, and a session directory
    that is one, point outside Temp: each link is unlinked first, never followed, and what
    it points to stays as it was."""
    result = scratch.close_task(scratch.extra, CLAUDE_CODE_SESSION_ID=S_SELF)
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _json_line(result)["steps"]
    inner = (scratch.hashed / S_ENG / "scratchpad" / "node_modules").as_posix()
    at = (scratch.other_project / S_LINK).as_posix()
    assert steps.index(f"unlinked:{inner}") < steps.index(
        f"scratchpad_removed:{(scratch.hashed / S_ENG).as_posix()}"
    )
    assert steps.index(f"unlinked:{at}") < steps.index(f"scratchpad_removed:{at}")
    assert (scratch.outside / "keep.txt").read_text(encoding="utf-8") == "keep"
    assert (scratch.linked / "scratchpad" / "note.txt").read_text(
        encoding="utf-8"
    ) == "outside-session"
    assert not os.path.lexists(at)


def test_close_task_does_not_follow_a_scratchpad_project_that_is_a_link(
    scratch: Harness,
) -> None:
    """AC-3 (#472): Temp/claude/<project> is a junction/symlink to outside Temp: the session
    directory under it is reached through a link, so it is refused, and the target stays."""
    target = scratch.root / "outside-project"
    _session(target, S_MISSING)
    project = scratch.claude / "2cefcad9e5e0d6ff"
    _link(target, project)
    scratch.answer("gh_comments", [_start(S_MISSING)])
    try:
        result = scratch.close_task(scratch.extra, CLAUDE_CODE_SESSION_ID=S_SELF)
    finally:
        if project.is_symlink():
            project.unlink()
        elif project.is_junction():
            os.rmdir(project)
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _scratch_steps(_json_line(result))
    refused = f"scratchpad_skipped:refused:{(project / S_MISSING).as_posix()}:"
    assert len(steps) == 3 and steps[0].startswith(refused), steps
    assert (target / S_MISSING / "scratchpad" / "note.txt").is_file()


@pytest.mark.parametrize(
    "case",
    ["no_start", "outside_author", "unreadable", "not_found", "no_temp", "no_own_id"],
)
def test_close_task_skips_the_scratchpads_it_cannot_find(
    scratch: Harness, case: str
) -> None:
    """AC-2 (#472): no session id in the comments (or only in an outside account's), comments
    gh cannot read, a session with no directory, no TEMP, no CLAUDE_CODE_SESSION_ID (a shell
    outside Claude cannot tell its own directory, PR #485 review): a scratchpad_skipped step,
    nothing in Temp deleted, and the close done as before (exit 0, board 完成)."""
    env = {"CLAUDE_CODE_SESSION_ID": S_SELF}
    expected = {
        "no_start": ["scratchpad_skipped:no_session_id"],
        "outside_author": ["scratchpad_skipped:no_session_id"],
        "unreadable": ["scratchpad_skipped:comments_unreadable"],
        "not_found": [f"scratchpad_skipped:not_found:{S_MISSING}"],
        "no_temp": ["scratchpad_skipped:no_temp"],
        "no_own_id": ["scratchpad_skipped:no_own_session_id"],
    }[case]
    if case == "no_start":
        scratch.answer("gh_comments", [_start(S_ENG, first="回報：PR 已開")])
    elif case == "outside_author":
        scratch.answer(
            "gh_comments",
            [_start(S_ENG, author=a, cid=i) for i, a in enumerate(("NONE", "", None))],
        )
    elif case == "no_own_id":
        del env["CLAUDE_CODE_SESSION_ID"]
    elif case == "unreadable":
        scratch.write("gh_comments.fail", "HTTP 502")
        # Unreadable comments refuse the evidence check (#1545), even with evidence/<n>/
        # that checks out (#1557): a reason given lets the close reach the scratchpads.
    elif case == "not_found":
        scratch.answer("gh_comments", [_start(S_MISSING)])
    shutil.rmtree(scratch.old)
    if case == "no_temp":
        # Unset inside bash: Git Bash turns an empty or relative TEMP it is started with
        # into a path under the working directory.
        result = scratch.run_bash(
            'unset TEMP; exec bash "$@"',
            (scratch.ops / "close_task.sh").as_posix(),
            "282",
            "--extra-dir",
            scratch.extra.as_posix(),
            **env,
        )
    elif case == "unreadable":
        result = scratch.run(
            "close_task.sh",
            "282",
            "--extra-dir",
            scratch.extra.as_posix(),
            "--no-evidence-needed",
            "留言讀不到的測試",
            **env,
        )
    else:
        result = scratch.close_task(scratch.extra, **env)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert _scratch_steps(line) == expected
    assert line["board"] == "完成" and "task/282-dryrun" not in scratch.branches()
    assert (scratch.hashed / S_ENG / "scratchpad" / "note.txt").is_file()


FAILING_RM = r"""#!/usr/bin/env bash
case "$*" in *"$FAIL_RM"*) echo "rm: cannot remove: Device or resource busy" >&2; exit 1 ;; esac
exec /bin/rm "$@"
"""


@pytest.mark.parametrize("case", ["rm_fails", "holds_git"])
def test_close_task_goes_on_when_a_scratchpad_cannot_be_deleted(
    scratch: Harness, case: str
) -> None:
    """AC-2 (#472): rm fails on the engineer's session directory, or guard_dir refuses it (a
    .git inside): a scratchpad_skipped step, the other scratchpads still go, and the close
    is done (exit 0, board 完成)."""
    eng = scratch.hashed / S_ENG
    env = {"CLAUDE_CODE_SESSION_ID": S_SELF}
    if case == "rm_fails":
        rm = scratch.bin / "rm"
        rm.write_text(FAILING_RM, encoding="utf-8", newline="\n")
        rm.chmod(0o755)
        env["FAIL_RM"] = S_ENG
        reason = f"scratchpad_skipped:delete_failed:{eng.as_posix()}"
    else:
        (eng / "scratchpad" / "repo" / ".git").mkdir(parents=True)
        reason = f"scratchpad_skipped:refused:{eng.as_posix()}:裡面有 .git"
    result = scratch.close_task(scratch.extra, **env)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    steps = _scratch_steps(line)
    assert steps[0].startswith(reason), steps
    assert (
        f"scratchpad_removed:{(scratch.other_project / S_HANDOVER).as_posix()}" in steps
    )
    assert line["board"] == "完成"
    assert (eng / "scratchpad" / "note.txt").is_file()


def test_close_task_dry_run_leaves_the_scratchpads_alone(scratch: Harness) -> None:
    """#472: a dry run (--no-board) borrows a PR on a throwaway branch, and the Issue's
    engineer may still be at work: no scratchpad is read or deleted. The comments are
    read only by the evidence check (#1545: a dry run deletes --extra-dir too)."""
    result = scratch.run(
        "close_task.sh", "282", "--no-board", "--extra-dir", scratch.extra.as_posix()
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert _scratch_steps(_json_line(result)) == ["scratchpad_skipped:no_board"]
    assert "evidence_not_referenced" in _json_line(result)["steps"]
    assert [c.split("?")[0] for c in scratch.calls("gh") if "/comments" in c] == [
        "api repos/YiCheng0608/stock-lab/issues/282/comments",
        "api repos/YiCheng0608/stock-lab/issues/290/comments",
    ]
    assert (scratch.hashed / S_ENG / "scratchpad" / "note.txt").is_file()
    assert (scratch.old / S_OLD / "scratchpad" / "note.txt").is_file()


def test_close_task_removes_the_turn_hook_state_of_its_sessions(
    scratch: Harness,
) -> None:
    """#595: the turn hook's state files of the sessions the 回報：開工 comments name go
    with the scratchpads (one read of the comments); another session's stays, and a dry
    run touches none."""
    sessions = scratch.data / "logs" / "sessions"
    sessions.mkdir(parents=True)
    for sid in (S_ENG, S_HANDOVER, S_OTHER, S_SELF):
        (sessions / f"{sid}.json").write_text("{}", encoding="utf-8")
    # A write the hook did not finish: removed with its session's file.
    (sessions / f".{S_ENG}.json.tmp.4242").write_text("{", encoding="utf-8")
    (sessions / f".{S_OTHER}.json.tmp.4243").write_text("{", encoding="utf-8")
    dry = scratch.run(
        "close_task.sh", "282", "--no-board", "--extra-dir", scratch.extra.as_posix()
    )
    assert dry.returncode == 0, dry.stdout + dry.stderr
    assert "session_state_skipped:no_board" in _json_line(dry)["steps"]
    assert len(list(sessions.glob("*.json"))) == 4
    before = len(scratch.calls("gh"))
    result = scratch.close_task(scratch.extra, CLAUDE_CODE_SESSION_ID=S_SELF)
    assert result.returncode == 0, result.stdout + result.stderr
    steps = [s for s in _json_line(result)["steps"] if s.startswith("session_state_")]
    assert sorted(steps) == sorted(
        f"session_state_removed:{sid}" for sid in (S_ENG, S_HANDOVER, S_SELF)
    )
    assert sorted(p.name for p in sessions.iterdir()) == sorted(
        [f"{S_OTHER}.json", f".{S_OTHER}.json.tmp.4243"]
    )
    # One read of the Issue's comments in this run (the dry run, which read them for the
    # evidence check, #1545, deleted --extra-dir: this run has none to check).
    assert len([c for c in scratch.calls("gh")[before:] if "/comments" in c]) == 1


def test_close_task_reads_the_issue_comments_once_for_evidence_and_scratchpads(
    scratch: Harness,
) -> None:
    """#1545: the evidence check and the scratchpad cleanup share one read of the Issue's
    comments; the PR's comments are one more call."""
    result = scratch.close_task(scratch.extra, CLAUDE_CODE_SESSION_ID=S_SELF)
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _json_line(result)["steps"]
    assert "evidence_not_referenced" in steps
    assert any(s.startswith("scratchpad_removed:") for s in steps), steps
    reads = [c.split("?")[0] for c in scratch.calls("gh") if "/comments" in c]
    assert reads == [
        "api repos/YiCheng0608/stock-lab/issues/282/comments",
        "api repos/YiCheng0608/stock-lab/issues/290/comments",
    ]


def test_close_task_refused_leaves_the_scratchpads_alone(scratch: Harness) -> None:
    """#472 (PR #485 review): a close refused on its checks (the PR is not merged) deletes
    no scratchpad and does not read the comments."""
    scratch.answer("gh_pr_list", [])
    result = scratch.close_task(scratch.extra, CLAUDE_CODE_SESSION_ID=S_SELF)
    assert result.returncode == 1, result.stdout + result.stderr
    assert "未刪除任何東西" in result.stderr
    _assert_nothing_deleted(scratch)
    assert _scratch_steps(_json_line(result)) == []
    assert not [c for c in scratch.calls("gh") if "/comments" in c]
    for top in (scratch.hashed / S_ENG, scratch.other_project / S_HANDOVER):
        assert (top / "scratchpad" / "note.txt").is_file()
    assert (scratch.old / S_OLD / "scratchpad" / "note.txt").is_file()
    assert (scratch.outside / "keep.txt").is_file()


# --- patrol.sh ---------------------------------------------------------------------


def _patrol(h: Harness, *args: str) -> subprocess.CompletedProcess:
    return h.run(
        "patrol.sh", "--session-id", "sess-1", "--terminal", "term_coord", *args
    )


def _queue_event(seq: int, id_: str, kind: str = "comment", **extra) -> dict:
    return {
        "type": "event",
        "seq": seq,
        "id": id_,
        "kind": kind,
        "detected_at": "2026-10-25T11:50:00Z",
        "at": "2026-10-25T11:30:00Z",
        "ref": "#282",
        "summary": "提問： 要不要加旗標？",
        "url": "https://github.com/YiCheng0608/stock-lab/issues/282#issuecomment-9",
        **extra,
    }


@pytest.fixture
def patrol(h: Harness) -> Harness:
    # What patrol.sh asked gh before #316 is still answered by the fake: the tests
    # assert that patrol asks it nothing but the questions (#401).
    h.answer("gh_pr_list", [])
    logs = h.data / "logs"
    (logs / "events.jsonl").write_text(
        "".join(
            json.dumps(e, ensure_ascii=False) + "\n"
            for e in (
                _queue_event(1, "comment:9"),
                _queue_event(2, "ci:290:abc:success:1", "ci", ref="PR #290", url=""),
                _queue_event(3, "comment:10"),
            )
        ),
        encoding="utf-8",
    )
    (logs / "monitor-heartbeat.json").write_text(
        '{"written_at":"2026-10-25T11:59:00Z","pid":"1","mode":"wake","gh_calls":2}',
        encoding="utf-8",
    )
    (logs / "monitor-state.json").write_text(
        json.dumps(
            {
                "prs_at": "2026-10-25T11:59:00Z",
                "prs": [
                    "PR #290 ci=pending merge=BLOCKED labels=independent-review 統籌操作腳本"
                ],
                # The job log lines as the monitor read them (#338): in the container the
                # logs below are in the volume, and patrol prints these instead.
                "polled_at": "2026-10-25T11:59:00Z",
                "jobs": {
                    "daily": "daily-20261024.log ===== 2026-10-24T13:30:00Z end exit=0",
                    "news": "沒有日誌",
                    "watchdog": "2026-10-25T11:45:00Z schedules_ok | 排程無異常",
                },
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    (logs / "daily-20261024.log").write_text(
        "===== 2026-10-24T13:30:00Z end exit=0\n", encoding="utf-8"
    )
    (logs / "news-20261025.log").write_text(
        "===== 2026-10-25T10:00:00Z end exit=0 news_llm_exit=0\n", encoding="utf-8"
    )
    (logs / "watchdog.log").write_text(
        "2026-10-25T11:45:00Z schedules_ok | 排程無異常\n", encoding="utf-8"
    )
    h.answer("gh_questions", _threads([]))
    # #710: a transcript below the context limit, so the run is as before it.
    _transcript(h, [62_094, 100_000])
    return h


def _call_row(context: int, **extra) -> dict:
    """An assistant row of a Claude Code transcript whose call had this context."""
    usage = {
        "input_tokens": 4,
        "cache_read_input_tokens": context - 4 - 1_000,
        "cache_creation_input_tokens": 1_000,
        "output_tokens": 200,
    }
    return {
        "type": "assistant",
        "isSidechain": False,
        "message": {"id": f"msg-{context}", "model": "claude-x", "usage": usage},
        **extra,
    }


def _transcript(
    h: Harness,
    contexts: list[int],
    session: str = "sess-1",
    under: Path | None = None,
    tail: str = "",
    project: str = "C--proj",
) -> Path:
    """sess-1's transcript under $HOME/.claude/projects (or UNDER/projects), one call
    per context, then TAIL as written (a line being written has no newline)."""
    path = (under or h.home / ".claude") / "projects" / project / f"{session}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [{"type": "user", "message": {"content": "hi"}}]
    rows += [_call_row(c) for c in contexts]
    path.write_text(
        "".join(json.dumps(r) + "\n" for r in rows) + tail,
        encoding="utf-8",
        newline="\n",
    )
    return path


def _boundary(**extra) -> dict:
    """A compact_boundary row as Claude Code writes it (#811)."""
    return {
        "type": "system",
        "subtype": "compact_boundary",
        "isSidechain": False,
        "sessionId": "sess-1",
        "timestamp": "2026-10-25T11:00:00Z",
        "compactMetadata": {"trigger": "auto", "preTokens": 368_373},
        **extra,
    }


def _compacted(h: Harness, main: int, hook: int | None = None) -> None:
    """sess-1 compacted MAIN times in its main conversation (compact_boundary rows
    appended to its transcript, when there is one) and HOOK times as the PreCompact
    hook counted (MAIN by default; more when its subagents compacted too)."""
    (h.data / "logs" / "compactions" / "sess-1.count").write_text(
        f"{main if hook is None else hook}\n", encoding="utf-8"
    )
    path = h.home / ".claude" / "projects" / "C--proj" / "sess-1.jsonl"
    if path.exists():
        with open(path, "a", encoding="utf-8", newline="\n") as f:
            f.write("".join(json.dumps(_boundary()) + "\n" for _ in range(main)))


def _files(root: Path) -> dict[str, bytes]:
    return {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file()
    }


def test_patrol_writes_only_the_heartbeat_and_reads_the_queue(patrol: Harness) -> None:
    before = _files(patrol.data)
    result = _patrol(patrol)
    assert result.returncode == 0, result.stdout + result.stderr
    heartbeat = patrol.data / "logs" / "coordinator-heartbeat.json"
    assert json.loads(heartbeat.read_text(encoding="utf-8")) == {
        "session_id": "sess-1",
        "terminal_handle": "term_coord",
        "written_at": "2026-10-25T12:00:00Z",
    }
    after = _files(patrol.data)
    # And the slots verdict the monitor's reminder reads (#1582).
    assert {k for k in after if after[k] != before.get(k)} == {
        "logs/coordinator-heartbeat.json",
        "logs/slots-verdict.json",
    }
    out = result.stdout
    assert "monitor：2026-10-25T11:59:00Z（60 秒前，mode=wake）" in out
    assert "open PR（monitor 2026-10-25T11:59:00Z）：1 個" in out
    assert "PR #290 ci=pending merge=BLOCKED" in out
    assert "未處理事件：3 個（seq 1～3）" in out
    assert "[1] comment #282 2026-10-25T11:30:00Z 提問： 要不要加旗標？" in out
    assert (
        "排程 daily（monitor 2026-10-25T11:59:00Z）：daily-20261024.log"
        " ===== 2026-10-24T13:30:00Z end exit=0" in out
    )
    # From the state, not from news-20261025.log beside it.
    assert "排程 news（monitor 2026-10-25T11:59:00Z）：沒有日誌" in out
    assert (
        "看門狗（monitor 2026-10-25T11:59:00Z）：2026-10-25T11:45:00Z schedules_ok"
        in out
    )
    # #316 AC-2: the closing hint points at the queue, not at a monitor the session keeps.
    last = out.strip().splitlines()[-1]
    assert "--done" in last and "監看" not in last


def test_patrol_calls_gh_only_for_the_questions(patrol: Harness) -> None:
    """#316 AC-4, AC-5 and #401: PRs, CI and new comments come from the queue; the one gh
    call is the GraphQL query of the unanswered questions (#331 決定 6582924536)."""
    runs = ((), ("--done", "2"), ("--take-over",))
    for args in runs:
        result = _patrol(patrol, *args)
        assert result.returncode == 0, result.stdout + result.stderr
        assert "open PR（monitor 2026-10-25T11:59:00Z）：1 個" in result.stdout
        assert "未回覆的提問：0 則" in result.stdout
    calls = patrol.calls("gh")
    assert len(calls) == len(runs)
    assert all(c.startswith("api graphql ") and "OpenQuestions" in c for c in calls)
    assert not [c for c in calls if "pr list" in c or "issues/comments" in c]
    # --max-gh 0 leaves the questions unread and asks gh nothing.
    result = _patrol(patrol, "--max-gh", "0")
    assert result.returncode == 0, result.stdout + result.stderr
    assert len(patrol.calls("gh")) == len(runs)
    assert "未回覆的提問：未查完（gh 呼叫已達上限 0）" in result.stdout


def test_patrol_done_marks_up_to_a_seq_or_one_id(patrol: Harness) -> None:
    result = _patrol(patrol, "--done", "2")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "標記已處理：2 個" in result.stdout
    assert "未處理事件：1 個（seq 3～3）" in result.stdout
    done_file = patrol.data / "logs" / "events-done.jsonl"
    assert [json.loads(line) for line in done_file.read_text("utf-8").splitlines()] == [
        {
            "type": "done",
            "at": "2026-10-25T12:00:00Z",
            "session_id": "sess-1",
            "ids": ["comment:9", "ci:290:abc:success:1"],
        }
    ]
    assert "未處理事件：0 個" in _patrol(patrol, "--done", "comment:10").stdout
    result = _patrol(patrol, "--done", "comment:404")
    assert result.returncode == 2, result.stdout + result.stderr
    assert "沒有這個事件：comment:404" in result.stderr


@pytest.mark.parametrize("cap", [None, "1", "0"])
def test_patrol_stays_within_the_gh_call_cap(patrol: Harness, cap: str | None) -> None:
    result = _patrol(patrol, *(["--max-gh", cap] if cap else []))
    assert result.returncode == 0, result.stdout + result.stderr
    limit = int(cap) if cap else 1
    assert len(patrol.calls("gh")) <= limit
    assert f"gh 呼叫：{len(patrol.calls('gh'))}／上限 {limit}" in result.stdout
    # Past the cap the questions are reported as not read, and the rest still prints.
    if limit < 1:
        # One line only (PR #406 review).
        assert "略過 未回覆的提問" not in result.stdout
        assert [
            ln for ln in result.stdout.splitlines() if ln.startswith("未回覆的提問")
        ] == [f"未回覆的提問：未查完（gh 呼叫已達上限 {limit}）"]
    else:
        assert "未回覆的提問：0 則" in result.stdout
    assert "未處理事件：3 個（seq 1～3）" in result.stdout
    assert (
        "排程 daily（monitor 2026-10-25T11:59:00Z）：daily-20261024.log"
        in result.stdout
    )


# --- unanswered questions (#401) ---------------------------------------------------


def _comment(cid: int, body: str, number: int = 401, at: str = "09:00:00") -> dict:
    """A comment at 2026-10-25 <at> UTC, or at <at> itself when it holds a date.

    No database id: a comment is known by the #issuecomment-<id> in its url.
    """
    kind = "pull" if number >= 900 else "issues"
    return {
        "url": f"https://github.com/YiCheng0608/stock-lab/{kind}/{number}#issuecomment-{cid}",
        "createdAt": at if "T" in at else f"2026-10-25T{at}Z",
        "body": body,
    }


def _thread(number: int, *comments: dict, state: str = "OPEN") -> dict:
    return {
        "number": number,
        "state": state,
        "comments": {"totalCount": len(comments), "nodes": list(comments)},
    }


def _threads(
    issues: list[dict],
    prs: list[dict] = (),
    total: int | None = None,
    governance: str | None = None,
) -> dict:
    """The answer of patrol's one GraphQL call; GOVERNANCE is #1's body (#807), not in
    the answer when None (then the #1 check says 未查完)."""
    extra = {} if governance is None else {"governance": {"body": governance}}
    return {
        "data": {
            "repository": {
                **extra,
                "issues": {
                    "totalCount": len(issues) if total is None else total,
                    "nodes": issues,
                },
                "pullRequests": {"totalCount": len(prs), "nodes": list(prs)},
                "merged": {"nodes": []},
                # The open research-loop Issues (#1582): 2 is no exit 13.
                "research": {"totalCount": 2},
            },
            # The slots part of the same answer (#727): an empty board.
            "user": {"projectV2": {"items": {"totalCount": 0, "nodes": []}}},
        }
    }


QUESTION = _comment(11, "提問：要不要加旗標？\n\n選項：A／B；建議 A；卡住 AC-2。")
QUESTION_URL = QUESTION["url"]
OTHER_URL = "https://github.com/YiCheng0608/stock-lab/issues/401#issuecomment-99"


@pytest.mark.parametrize(
    ("answer", "listed"),
    [
        (_threads([_thread(401, QUESTION)]), True),
        (
            _threads(
                [
                    _thread(
                        401,
                        QUESTION,
                        _comment(
                            12, f"決定：回覆 {QUESTION_URL}\n\n選 A。", at="10:00:00"
                        ),
                    )
                ]
            ),
            False,
        ),
        (
            _threads(
                [
                    _thread(
                        401,
                        QUESTION,
                        _comment(
                            12, f"決定：回覆 {OTHER_URL}\n\n選 A。", at="10:00:00"
                        ),
                    )
                ]
            ),
            True,
        ),
        (_threads([_thread(401, QUESTION, state="CLOSED")]), False),
        # A 決定 in the PR answers the question in its Issue.
        (
            _threads(
                [_thread(401, QUESTION)],
                [_thread(901, _comment(13, f"決定：{QUESTION_URL} 選 A", number=901))],
            ),
            False,
        ),
        # Only the first line gives the type: a 決定 that quotes the link lower down in a
        # 回報 does not answer it, and 提問 later in a comment is not a question.
        (
            _threads(
                [
                    _thread(
                        401,
                        QUESTION,
                        _comment(
                            12, f"回報：收到\n\n決定：{QUESTION_URL}", at="10:00:00"
                        ),
                        _comment(14, "回報：進度\n\n提問：這不算", at="10:30:00"),
                    )
                ]
            ),
            True,
        ),
        # A 決定 has to carry the comment link: the bare id does not answer it.
        (
            _threads([_thread(401, QUESTION, _comment(12, "決定：回覆 11，選 A。"))]),
            True,
        ),
        # A bold first line is not a type.
        (
            _threads(
                [_thread(401, QUESTION, _comment(12, f"**決定：** {QUESTION_URL}"))]
            ),
            True,
        ),
    ],
    ids=[
        "a-no-decision",
        "b-decision-links-it",
        "c-decision-links-another",
        "d-issue-closed",
        "decision-in-the-pr",
        "type-is-the-first-line",
        "decision-with-only-the-id",
        "bold-decision",
    ],
)
def test_patrol_lists_unanswered_questions(
    patrol: Harness, answer: dict, listed: bool
) -> None:
    patrol.answer("gh_questions", answer)
    result = _patrol(patrol)
    assert result.returncode == 0, result.stdout + result.stderr
    line = f"#401 經過 3 小時 0 分 {QUESTION_URL}"
    if listed:
        assert "未回覆的提問：1 則\n" in result.stdout
        assert f"  {line}\n" in result.stdout
    else:
        assert "未回覆的提問：0 則\n" in result.stdout
        assert QUESTION_URL not in result.stdout.split("未回覆的提問")[1]
    # Closed Issues and PRs are not asked for, and the query carries the repository.
    query = next(c for c in patrol.calls("gh") if "OpenQuestions" in c)
    assert "issues(states:OPEN," in query and "pullRequests(states:OPEN," in query
    assert "owner=YiCheng0608" in query and "name=stock-lab" in query


@pytest.mark.parametrize("decided", [False, True])
def test_one_decision_answers_two_questions_and_a_bom_or_blank_lines_are_fine(
    patrol: Harness, decided: bool
) -> None:
    """A BOM, blank lines or spaces before the type keep it; a quote does not."""
    first = _comment(11, chr(0xFEFF) + "提問：BOM 開頭", at="09:00:00")
    second = _comment(15, "\n\n  提問：前面有空行與空白", at="09:10:00")
    quoted = _comment(16, "> 提問：引用不算", at="09:20:00")
    comments = [first, second, quoted]
    if decided:
        both = f"決定：回覆 {first['url']} 與 {second['url']}，都選 A。"
        comments.append(_comment(17, both, at="10:00:00"))
    patrol.answer("gh_questions", _threads([_thread(401, *comments)]))
    result = _patrol(patrol)
    assert result.returncode == 0, result.stdout + result.stderr
    section = result.stdout.split("未回覆的提問：")[1]
    if decided:
        assert section.startswith("0 則\n")
    else:
        assert section.startswith("2 則\n")
        assert [r.strip() for r in section.splitlines()[1:3]] == [
            f"#401 經過 3 小時 0 分 {first['url']}",
            f"#401 經過 2 小時 50 分 {second['url']}",
        ]
    assert quoted["url"] not in section


def test_patrol_lists_questions_oldest_first_with_their_age(patrol: Harness) -> None:
    patrol.answer(
        "gh_questions",
        _threads(
            [
                _thread(401, _comment(21, "提問：後問的", at="11:20:00")),
                _thread(386, _comment(22, "提問:半形冒號也算", number=386)),
            ],
            [
                _thread(
                    905,
                    _comment(23, "提問：兩天前", number=905, at="2026-10-23T09:00:00Z"),
                )
            ],
        ),
    )
    result = _patrol(patrol)
    assert result.returncode == 0, result.stdout + result.stderr
    section = result.stdout.split("未回覆的提問：")[1]
    assert section.startswith("3 則\n")
    rows = [r.strip() for r in section.splitlines()[1:4]]
    assert rows == [
        "#905 經過 2 天 3 小時 https://github.com/YiCheng0608/stock-lab/pull/905#issuecomment-23",
        "#386 經過 3 小時 0 分 https://github.com/YiCheng0608/stock-lab/issues/386#issuecomment-22",
        "#401 經過 40 分 https://github.com/YiCheng0608/stock-lab/issues/401#issuecomment-21",
    ]


@pytest.mark.parametrize("how", ["threads", "comments"])
def test_patrol_says_which_questions_it_could_not_read(
    patrol: Harness, how: str
) -> None:
    thread = _thread(401, QUESTION)
    if how == "comments":
        thread["comments"]["totalCount"] = 130
        answer = _threads([thread])
        note = "未查完：#401 有 130 則留言，只讀了最新 1 則"
    else:
        answer = _threads([thread], total=150)
        note = "未查完：open Issue 150 個，只讀了 1 個"
    patrol.answer("gh_questions", answer)
    result = _patrol(patrol)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "未回覆的提問：1 則（未查完）" in result.stdout
    assert f"  {note}\n" in result.stdout


def test_patrol_leaves_the_governance_issue_out(patrol: Harness) -> None:
    governance = _thread(1, _comment(31, "提問：#1 的留言不套類型", number=1))
    governance["comments"]["totalCount"] = 175
    # The body names the comment, so the #1 check (#807) lists nothing either.
    patrol.answer(
        "gh_questions",
        _threads(
            [governance, _thread(401, QUESTION)],
            governance="- 某決策（[31](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-31)）",
        ),
    )
    result = _patrol(patrol)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "未回覆的提問：1 則\n" in result.stdout
    questions = result.stdout.split("未回覆的提問")[1].split("gh 呼叫：")[0]
    assert "#1 " not in questions
    assert "#1 漏同步：0 則" in result.stdout
    assert "未查完" not in result.stdout


def test_patrol_counts_no_question_when_it_only_has_a_note(patrol: Harness) -> None:
    patrol.answer("gh_questions", _threads([_thread(401)], total=150))
    result = _patrol(patrol)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "未回覆的提問：0 則（未查完）\n  未查完：open Issue 150 個" in result.stdout


@pytest.mark.parametrize("how", ["fails", "graphql-error"])
def test_patrol_goes_on_when_the_questions_cannot_be_read(
    patrol: Harness, how: str
) -> None:
    if how == "fails":
        patrol.write("gh_questions_fails", "")
    else:
        patrol.answer("gh_questions", {"errors": [{"message": "rate limited"}]})
    result = _patrol(patrol)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "未回覆的提問：未查完（gh api graphql 失敗）" in result.stdout
    assert "排程 news（monitor 2026-10-25T11:59:00Z）：沒有日誌" in result.stdout
    assert "gh 呼叫：1／上限 1" in result.stdout


def test_patrol_says_when_the_monitor_has_stopped(patrol: Harness) -> None:
    logs = patrol.data / "logs"
    (logs / "monitor-heartbeat.json").write_text(
        '{"written_at":"2026-10-25T11:40:00Z","pid":"1","mode":"wake","gh_calls":2}',
        encoding="utf-8",
    )
    assert "已停擺超過 10 分鐘" in _patrol(patrol).stdout
    (logs / "monitor-heartbeat.json").unlink()
    assert "monitor：沒有心跳" in _patrol(patrol).stdout


def test_patrol_reads_compactions_and_handoff(patrol: Harness) -> None:
    logs = patrol.data / "logs"
    _compacted(patrol, 2)
    (logs / "handoff-sess-1.json").write_text("{}", encoding="utf-8")
    (logs / "coordinator-heartbeat.json").write_text(
        '{"session_id":"sess-1","terminal_handle":"term_coord",'
        '"written_at":"2026-10-25T11:40:00Z"}',
        encoding="utf-8",
    )
    result = _patrol(patrol)
    # #534: the handoff condition ends the run with exit 10 and a last line of its own.
    assert result.returncode == 10, result.stdout + result.stderr
    assert "壓縮 2 次：已達換手條件" in result.stdout
    assert "換手標記存在" in result.stdout
    assert "換手中" in result.stdout.strip().splitlines()[-1]


def _subagent_compacted(h: Harness, n: int = 1) -> Path:
    """A subagent's transcript under <session id>/subagents/ with N compactions: its
    rows are sidechains with the parent's sessionId (#811 已查證)."""
    folder = h.home / ".claude" / "projects" / "C--proj" / "sess-1" / "subagents"
    path = folder / "agent-a861ccda67049a526.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [_call_row(300_000, isSidechain=True, sessionId="sess-1")]
    rows += [_boundary(isSidechain=True) for _ in range(n)]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


@pytest.mark.parametrize(
    ("main", "hook", "header", "due"),
    [
        (1, 2, "壓縮 1 次（hook 記 2 次，含子代理）", False),
        (2, 2, "壓縮 2 次：已達換手條件", True),
        (2, 3, "壓縮 2 次（hook 記 3 次，含子代理）：已達換手條件", True),
        (0, 1, "壓縮 0 次（hook 記 1 次，含子代理）", False),
        (1, 0, "壓縮 1 次（hook 記 0 次）", False),
    ],
)
def test_patrol_counts_only_the_main_conversations_compactions(
    patrol: Harness, main: int, hook: int, header: str, due: bool
) -> None:
    """#811 AC-1: the count is the compact_boundary rows of the main transcript that
    are not a sidechain; a subagent's (in <session id>/subagents/, and the hook counted
    it under the parent's id) is not one. The hook's number is shown when it differs."""
    _subagent_compacted(patrol, hook - main if hook > main else 1)
    # A sidechain row in the main transcript is not the main conversation's either.
    path = patrol.home / ".claude" / "projects" / "C--proj" / "sess-1.jsonl"
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(_boundary(isSidechain=True)) + "\n")
    _compacted(patrol, main, hook)
    result = _patrol(patrol)
    out = result.stdout
    assert result.returncode == (10 if due else 0), out + result.stderr
    line = next(ln for ln in out.splitlines() if ln.startswith("壓縮 "))
    suffix = "（手冊「統籌 session」自動換手機制）" if due else ""
    assert line == header + suffix, line
    last = out.strip().splitlines()[-1]
    assert ("已達換手條件" in last) is due
    assert (f"已壓縮 {main} 次（門檻 2 次）" in last) is due


@pytest.mark.parametrize("why", ["missing", "not_json"])
@pytest.mark.parametrize("hook", [1, 2])
def test_patrol_falls_back_to_the_hook_count_without_a_transcript(
    patrol: Harness, why: str, hook: int
) -> None:
    """#811 AC-2: a transcript not found or not understood is not 0 compactions: the
    hook's count is used and the line says so; at 2 the handoff holds (exit 10)."""
    path = patrol.home / ".claude" / "projects" / "C--proj" / "sess-1.jsonl"
    if why == "missing":
        path.unlink()
    else:
        path.write_text("not json\n", encoding="utf-8")
    _subagent_compacted(patrol)
    _compacted(patrol, 0, hook)
    result = _patrol(patrol)
    out = result.stdout
    due = hook >= 2
    assert result.returncode == (10 if due else 0), out + result.stderr
    line = next(ln for ln in out.splitlines() if ln.startswith("壓縮 "))
    reason = "找不到紀錄檔" if why == "missing" else "沒有 JSON 列"
    assert line.startswith(
        f"壓縮 {hook} 次（hook 計數，可能含子代理；紀錄檔未讀到：{reason}"
    ), line
    assert line.endswith("：已達換手條件（手冊「統籌 session」自動換手機制）") is due
    last = out.strip().splitlines()[-1]
    assert (f"已壓縮 {hook} 次（門檻 2 次）" in last) is due


def test_patrol_counts_compactions_in_the_named_transcript(patrol: Harness) -> None:
    """--transcript names the file for the count as for the context (#811)."""
    named = _transcript(patrol, [100_000], session="other-session")
    with open(named, "a", encoding="utf-8", newline="\n") as f:
        f.write("".join(json.dumps(_boundary()) + "\n" for _ in range(2)))
    _compacted(patrol, 0, 2)
    result = _patrol(patrol)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "壓縮 0 次（hook 記 2 次，含子代理）" in result.stdout.splitlines()
    result = _patrol(patrol, "--transcript", named.as_posix())
    assert result.returncode == 10, result.stdout + result.stderr
    assert "壓縮 2 次：已達換手條件（手冊「統籌 session」自動換手機制）" in (
        result.stdout.splitlines()
    )


# --- #534: handoff condition as the last line, commitments ----------------------------


@pytest.mark.parametrize("count", ["0", "1", "2", "7"])
def test_patrol_ends_with_the_handoff_condition_and_exit_10(
    patrol: Harness, count: str
) -> None:
    """AC-2: at 2 compactions or more the last line says so and the exit code is 10;
    below that neither. The rest of the listing is printed as before."""
    if count != "0":
        _compacted(patrol, int(count))
    result = _patrol(patrol)
    last = result.stdout.strip().splitlines()[-1]
    due = int(count) >= 2
    assert result.returncode == (10 if due else 0), result.stdout + result.stderr
    assert ("已達換手條件" in last) is due
    assert (f"已壓縮 {count} 次" in last) is due
    # Nothing else changed: the events, the commitments and the closing hint are there.
    assert "未處理事件：3 個（seq 1～3）" in result.stdout
    assert "未兌現的承諾：0 則" in result.stdout
    assert "其餘依手冊" in result.stdout
    # Through a pipe, | tail -1 shows it too, and the shell sees the code with pipefail.
    piped = patrol.run_bash(
        'set -o pipefail; bash "$1" --session-id sess-1 --terminal term_coord | tail -1',
        (patrol.ops / "patrol.sh").as_posix(),
    )
    assert piped.returncode == (10 if due else 0), piped.stdout + piped.stderr
    assert ("已達換手條件" in piped.stdout) is due
    assert piped.stdout.count("\n") == 1


# --- #1740: the CLI versions of the scheduler container and the host ------------------


def _cli_line(result: subprocess.CompletedProcess) -> str:
    (line,) = [x for x in result.stdout.splitlines() if x.startswith("CLI 版本：")]
    return line


MODULES = "/usr/local/lib/node_modules"


def _clis(
    h: Harness,
    container: tuple[str | None, str | None],
    host: tuple[str, str],
    record: str = "",
) -> None:
    """The container's installed versions (None: no package.json) and deploy.json, as the
    exec prints them, and what the host's CLIs print."""
    files = [
        (f"{MODULES}/@anthropic-ai/claude-code/package.json", container[0]),
        (f"{MODULES}/@openai/codex/package.json", container[1]),
    ]
    texts = [
        (path, json.dumps({"name": "x", "version": v}, indent=2) if v else "")
        for path, v in files
    ] + [("/data/logs/deploy.json", record)]
    h.write("docker_scheduler.txt", "c0ffee5c4ed0\n")
    h.write("docker_exec.txt", "".join(f"\n=== {p}\n{t}" for p, t in texts))
    h.write("claude_version.txt", f"{host[0]} (Claude Code)\n")
    h.write("codex_version.txt", f"codex-cli {host[1]}\n")


def _record(claude: str, codex: str) -> str:
    """deploy.json with the sources of the two versions."""
    return json.dumps(
        {
            "tag": "v1",
            "cli_versions": {
                "claude_code": {"version": "9.1.312", "source": claude},
                "codex": {"version": "9.177.4", "source": codex},
            },
        }
    )


NEW_CLIS = ("9.1.354", "9.179.0")
OLD_CLIS = ("9.1.312", "9.179.0")


def test_patrol_prints_the_same_cli_versions(patrol: Harness) -> None:
    _clis(patrol, NEW_CLIS, NEW_CLIS)
    result = _patrol(patrol)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _cli_line(result) == (
        "CLI 版本：claude 容器 9.1.354／主機 9.1.354；codex 容器 9.179.0／主機 9.179.0"
    )
    (ps,) = [c for c in patrol.calls("docker") if c.startswith("ps ")]
    assert "label=com.docker.compose.project=stock-lab" in ps
    assert "label=com.docker.compose.oneoff=False" in ps
    # The container's files are read: no CLI is started beside a running job.
    (run,) = [c for c in patrol.calls("docker") if c.startswith("exec ")]
    assert "package.json" in run and "--version" not in run


# No record, one from before #1740, a broken one, and one that followed the host.
@pytest.mark.parametrize("record", ["", '{"tag": "v1"}', "{", _record("host", "host")])
def test_patrol_marks_cli_versions_that_differ(patrol: Harness, record: str) -> None:
    _clis(patrol, OLD_CLIS, NEW_CLIS, record)
    result = _patrol(patrol)
    # Printed only: the exit code and the slots are what they were.
    assert result.returncode == 0, result.stdout + result.stderr
    line = _cli_line(result)
    assert "claude 容器 9.1.312／主機 9.1.354；codex 容器 9.179.0／主機 9.179.0" in line
    assert "；claude 不一致：" in line and "重跑 deploy.sh" in line
    assert "指定版本" not in line


def test_patrol_does_not_ask_to_deploy_over_a_pinned_cli(patrol: Harness) -> None:
    """PR #1742 review: a CLI rolled back with deploy.sh's option is not one to redeploy."""
    _clis(patrol, OLD_CLIS, NEW_CLIS, _record("option", "host"))
    line = _cli_line(_patrol(patrol))
    assert line == (
        "CLI 版本：claude 容器 9.1.312（指定版本，部署時用選項）／主機 9.1.354；"
        "codex 容器 9.179.0／主機 9.179.0"
    )


def test_patrol_keeps_the_pin_when_the_other_cli_differs(patrol: Harness) -> None:
    _clis(patrol, ("9.1.312", "9.177.4"), NEW_CLIS, _record("option", "host"))
    line = _cli_line(_patrol(patrol))
    assert "；codex 不一致：" in line
    assert "帶 --claude-code-version 9.1.312 保留指定版本" in line


@pytest.mark.parametrize(
    "why", ["no_scheduler", "docker_down", "docker_missing", "exec_fails", "no_codex"]
)
def test_patrol_prints_unreadable_cli_versions_and_goes_on(
    patrol: Harness, why: str
) -> None:
    _clis(patrol, NEW_CLIS, NEW_CLIS)
    if why == "no_scheduler":
        patrol.write("docker_scheduler.txt", "")
    elif why == "exec_fails":
        (patrol.fake / "docker_exec.txt").unlink()
    elif why == "no_codex":
        _clis(patrol, (NEW_CLIS[0], None), NEW_CLIS)
        (patrol.fake / "codex_version.txt").unlink()
    else:
        patrol.write(why, "")
    result = _patrol(patrol)
    assert result.returncode == 0, result.stdout + result.stderr
    line = _cli_line(result)
    if why == "no_codex":
        assert (
            "claude 容器 9.1.354／主機 9.1.354；codex 容器 讀不到／主機 讀不到" in line
        )
        assert "容器的 codex 套件 package.json 讀不出版本" in line
        # With the path: which codex this is depends on who runs patrol.
        path = (patrol.bin / "codex").as_posix()
        assert f"主機：codex --version 失敗（exit 1；{path}）" in line
    else:
        assert (
            "claude 容器 讀不到／主機 9.1.354；codex 容器 讀不到／主機 9.179.0" in line
        )
        assert "（容器：" in line
    # Nothing known to differ, and the rest of patrol is there.
    assert "不一致" not in line
    assert "未處理事件：3 個（seq 1～3）" in result.stdout
    assert "其餘依手冊" in result.stdout


# --- #710: the context limit -------------------------------------------------------


@pytest.mark.parametrize(
    ("context", "limit", "due"),
    [
        (100_000, None, False),
        (320_000, None, False),
        (320_001, None, True),
        (793_547, None, True),
        (300_000, "250000", True),
        (500_000, "600000", False),
    ],
)
def test_patrol_hands_off_above_the_context_limit(
    patrol: Harness, context: int, limit: str | None, due: bool
) -> None:
    """AC-1: the context of the session's last call above the limit (320K, or
    STOCK_CONTEXT_LIMIT) is a handoff condition beside 2 compactions: the header says
    how far it is, the last line says so and the exit code is 10; at or below, as before."""
    path = _transcript(patrol, [62_094, context - 50_000, context])
    env = {"STOCK_CONTEXT_LIMIT": limit} if limit else {}
    result = patrol.run(
        "patrol.sh", "--session-id", "sess-1", "--terminal", "term_coord", **env
    )
    out = result.stdout
    assert result.returncode == (10 if due else 0), out + result.stderr
    shown = int(limit or 320_000)
    header = next(line for line in out.splitlines() if line.startswith("context："))
    assert header.startswith(
        f"context：{context}（門檻 {shown}，{round(100 * context / shown)}%）"
    ), header
    assert path.as_posix() in header
    assert ("已達換手條件" in header) is due
    # Beside the compactions line, in the header.
    lines = out.splitlines()
    assert lines[lines.index(header) - 1] == "壓縮 0 次"
    last = out.strip().splitlines()[-1]
    assert ("已達換手條件" in last) is due
    assert (f"context {context} 超過門檻 {shown}" in last) is due
    assert "未處理事件：3 個（seq 1～3）" in out
    assert "其餘依手冊" in out


def test_patrol_context_limit_defaults_below_the_autocompact_point(
    patrol: Harness,
) -> None:
    """#958 AC-1: the coordinator opens with --autocompact 400k and compacts at about
    367K (400K less the 33K buffer), so the default limit is 320,000, below 400,000:
    the handoff is due before the compaction. STOCK_CONTEXT_LIMIT still overrides it."""
    _transcript(patrol, [320_001])
    result = _patrol(patrol)
    header = next(
        line for line in result.stdout.splitlines() if line.startswith("context：")
    )
    match = re.match(r"context：320001（門檻 (\d+)，", header)
    assert match, header
    default = int(match.group(1))
    assert default == 320_000, header
    assert default < 400_000
    assert result.returncode == 10, result.stdout + result.stderr
    assert "context 320001 超過門檻 320000" in result.stdout.strip().splitlines()[-1]
    overridden = patrol.run(
        "patrol.sh",
        "--session-id",
        "sess-1",
        "--terminal",
        "term_coord",
        STOCK_CONTEXT_LIMIT="400000",
    )
    assert overridden.returncode == 0, overridden.stdout + overridden.stderr
    assert "context：320001（門檻 400000，80%）" in overridden.stdout


def test_patrol_names_both_handoff_conditions(patrol: Harness) -> None:
    _transcript(patrol, [500_000])
    _compacted(patrol, 2)
    result = _patrol(patrol)
    assert result.returncode == 10, result.stdout + result.stderr
    last = result.stdout.strip().splitlines()[-1]
    assert "已壓縮 2 次（門檻 2 次）、context 500000 超過門檻 320000" in last
    assert "自動換手機制換手" in last


def test_patrol_reads_the_last_call_of_the_newest_transcript(patrol: Harness) -> None:
    """The last assistant row with a usage counts: not a sidechain's, not <synthetic>,
    not a line still being written; CLAUDE_CONFIG_DIR before $HOME/.claude, and of
    several files for the id the last modified one."""
    config = patrol.root / "orca-profile"
    tail = (
        json.dumps(_call_row(900_000, isSidechain=True))
        + "\n"
        + json.dumps(
            {
                "type": "assistant",
                "message": {"model": "<synthetic>", "usage": {"input_tokens": 0}},
            }
        )
        + "\n"
        + '{"type":"assistant","message":{"usage":{"input_tokens":99'
    )
    newest = _transcript(patrol, [62_094, 300_000], under=config, tail=tail)
    old = _transcript(patrol, [700_000], under=config, project="C--old")
    os.utime(old, (1, 1))
    other = _transcript(patrol, [800_000], session="sess-10", under=config)
    os.utime(other, (2**31, 2**31))
    home = _transcript(patrol, [600_000])
    os.utime(home, (1, 1))
    result = patrol.run(
        "patrol.sh",
        "--session-id",
        "sess-1",
        "--terminal",
        "term_coord",
        CLAUDE_CONFIG_DIR=config.as_posix(),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert (
        f"context：300000（門檻 320000，94%）（{newest.as_posix()}）" in result.stdout
    )
    # --transcript names the file and wins.
    result = _patrol(patrol, "--transcript", home.as_posix())
    assert result.returncode == 10, result.stdout + result.stderr
    assert (
        f"context：600000（門檻 320000，188%）：已達換手條件（{home.as_posix()}）"
        in (result.stdout)
    )


@pytest.mark.parametrize("why", ["missing", "no_usage", "not_json"])
def test_patrol_warns_when_the_transcript_cannot_be_read(
    patrol: Harness, why: str
) -> None:
    """#710 決定 6877357244: a transcript not found or not understood is one warning
    line; the exit code and the rest are as before. From the 3rd patrol in a row the
    line before the last says so; a patrol that reads it resets the count."""
    path = patrol.home / ".claude" / "projects" / "C--proj" / "sess-1.jsonl"
    if why == "missing":
        path.unlink()
        reason = "找不到紀錄檔"
    else:
        path.write_text(
            '{"type":"user"}\n' if why == "no_usage" else "not json\n",
            encoding="utf-8",
        )
        reason = "沒有 usage 列"
    misses = patrol.data / "logs" / "compactions" / "sess-1.context-misses"
    for n in (1, 2, 3, 4):
        result = _patrol(patrol)
        out = result.stdout
        assert result.returncode == 0, out + result.stderr
        warning = next(
            line for line in out.splitlines() if line.startswith("context：")
        )
        assert warning.startswith(f"context：未讀到（{reason}"), warning
        assert f"連續 {n} 次" in warning
        assert misses.read_text(encoding="utf-8") == f"{n}\n"
        assert "未處理事件：3 個（seq 1～3）" in out
        lines = out.strip().splitlines()
        assert (f"context 已連續 {n} 次讀不到" in lines[-1]) is (n >= 3)
    # With 2 compactions the handoff line stays the last and the warning is before it.
    _compacted(patrol, 2)
    lines = _patrol(patrol).stdout.strip().splitlines()
    assert "context 已連續 5 次讀不到" in lines[-2]
    assert "已達換手條件" in lines[-1]
    _transcript(patrol, [100_000])
    result = _patrol(patrol)
    assert "context：100000（門檻 320000，31%）" in result.stdout
    assert not misses.exists()


@pytest.mark.parametrize("limit", ["0", "32萬", "320k", "-1"])
def test_patrol_refuses_a_bad_context_limit(patrol: Harness, limit: str) -> None:
    result = patrol.run(
        "patrol.sh",
        "--session-id",
        "sess-1",
        "--terminal",
        "term_coord",
        STOCK_CONTEXT_LIMIT=limit,
    )
    assert result.returncode == 64, result.stdout + result.stderr
    assert "STOCK_CONTEXT_LIMIT" in result.stderr


def test_session_cost_report_counts_cost_wakes_and_actions(h: Harness) -> None:
    """AC-3 (#708 AC-7): cost units input 1, cache read 0.1, cache write 2, output 5;
    a wake with no outward command counts as one with no action; a message written as
    two rows counts once, with the last row's usage."""

    def call(mid: str, cr: int, out: int = 100, command: str | None = None) -> dict:
        content = (
            [{"type": "tool_use", "id": mid, "input": {"command": command}}]
            if command
            else []
        )
        return {
            "type": "assistant",
            "message": {
                "id": mid,
                "model": "claude-x",
                "content": content,
                "usage": {
                    "input_tokens": 10,
                    "cache_read_input_tokens": cr,
                    "cache_creation_input_tokens": 1_000,
                    "output_tokens": out,
                },
            },
        }

    def prompt(text: str) -> dict:
        return {"type": "user", "message": {"content": text}}

    wake = "有 2 個事件，請處理佇列：bash tools/ops/patrol.sh（處理完以 --done 標記）"
    rows = [
        prompt("你是 stock-lab 的統籌"),
        call("m1", 60_000),
        prompt(wake),
        call("m2", 100_000, command="bash tools/ops/patrol.sh"),
        prompt(wake),
        call("m3", 200_000, out=1, command="bash tools/ops/comment.sh 1 x"),
        call("m3", 200_000, out=300, command="bash tools/ops/comment.sh 1 x"),
        {
            "type": "system",
            "subtype": "compact_boundary",
            "timestamp": "T1",
            "compactMetadata": {"preTokens": 201_010},
        },
        call("side", 900_000) | {"isSidechain": True},
        # A scheduled task's turn is not the wake's before it.
        {"type": "system", "subtype": "scheduled_task_fire"},
        call("m4", 50_000),
        call("syn", 0) | {"message": {"model": "<synthetic>", "usage": {}}},
    ]
    path = h.root / "t.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    result = h.run_bash(
        '"$STOCK_PYTHON" -X utf8 "$1" report "$2"',
        (h.ops / "session_cost.py").as_posix(),
        path.as_posix(),
    )
    out = result.stdout
    assert result.returncode == 0, out + result.stderr

    def units(cr: int, out: int) -> float:
        return 10 + 0.1 * cr + 2 * 1_000 + 5 * out

    total = (
        units(60_000, 100)
        + units(100_000, 100)
        + units(200_000, 300)
        + units(50_000, 100)
    )
    assert f"總成本單位：{total:,.0f}（呼叫 4 次" in out
    assert "第 1 次呼叫 61,010、最大 201,010、最後 51,010" in out
    wakes = units(100_000, 100) + units(200_000, 300)
    assert f"喚醒：2 次、平均成本 {wakes / 2:,.0f}／次、平均呼叫 1.0 次" in out
    quiet = units(100_000, 100)
    assert (
        f"沒有對外動作的喚醒：1／2（50.0%）、佔總成本 {100 * quiet / total:.1f}%" in out
    )
    assert "壓縮：1 次；T1 壓縮前 201,010" in out


def test_session_cost_report_prints_per_call_per_action_and_after_compaction(
    h: Harness,
) -> None:
    """#711 AC-6: each ACTION match in a command is one outward action (two in one
    command count two); the average cost and context per call; the context of the
    first call after each compaction, sidechains not counted."""

    def call(mid: str, ctx: int, command: str | None = None) -> dict:
        content = (
            [{"type": "tool_use", "id": mid, "input": {"command": command}}]
            if command
            else []
        )
        return {
            "type": "assistant",
            "message": {
                "id": mid,
                "model": "claude-x",
                "content": content,
                "usage": {"input_tokens": ctx, "output_tokens": 0},
            },
        }

    def compact(at: str) -> dict:
        return {
            "type": "system",
            "subtype": "compact_boundary",
            "timestamp": at,
            "compactMetadata": {"preTokens": 1},
        }

    rows = [
        {"type": "user", "message": {"content": "你是 stock-lab 的統籌"}},
        call("m1", 1_000, "gh pr merge 5 --squash && git push origin x"),
        call("m2", 3_000, "bash tools/ops/comment.sh 5 x; gh issue close 5"),
        call("m3", 2_000, "bash tools/ops/patrol.sh"),
        compact("T1"),
        call("side", 900_000) | {"isSidechain": True},
        call("m4", 500),
        call("m5", 700, "bash tools/ops/dispatch.sh 6"),
        compact("T2"),
        call("m6", 800),
    ]
    path = h.root / "t.jsonl"

    def write(items: list[dict]) -> None:
        path.write_text("".join(json.dumps(r) + "\n" for r in items), encoding="utf-8")

    def report() -> str:
        result = h.run_bash(
            '"$STOCK_PYTHON" -X utf8 "$1" report "$2"',
            (h.ops / "session_cost.py").as_posix(),
            path.as_posix(),
        )
        assert result.returncode == 0, result.stdout + result.stderr
        return result.stdout

    write(rows)
    out = report()
    assert "每次呼叫：平均成本 1,333、平均 context 1,333" in out  # 8,000 / 6
    assert "對外動作：5 個、每個動作成本 1,600" in out
    assert "壓縮後第 1 次呼叫 context：500、800" in out
    # A compaction with no call after it yet; no action at all.
    rows[1:4] = [call("m1", 1_000)]
    write(rows[:-1])
    out = report()
    assert "對外動作：1 個、每個動作成本 2,200" in out
    assert "壓縮後第 1 次呼叫 context：500、（還沒有呼叫）" in out
    write([rows[0], call("m1", 9)])
    out = report()
    assert "對外動作：0 個、每個動作成本 —" in out
    assert "壓縮後第 1 次呼叫" not in out


TAKE_OVER_FAILED = 'take_over：失敗：close\n{"ok":false,"done":["heartbeat"]}\n'
TAKE_OVER_OK = 'take_over：全部完成\n{"ok":true,"done":["close","memory"]}\n'
SAVED_PREVIEW = (
    "<persisted-output>\nOutput too large (20KB). Full output saved to: "
    "C:\\cfg\\projects\\p\\s\\tool-results\\b1.txt\n\nPreview\n</persisted-output>"
)


def _takeover_rows(case: str = "ok") -> list[dict]:
    """A coordinator's take over: AGENTS.md read, #1's body saved by Claude Code and
    read back, take_over.sh named by sed (not a run), run, failed and continued with
    --from, then the open Issues and patrol.sh in one call. Every call outputs 100."""

    def call(mid: str, ctx: int, *uses: tuple[str, str, dict]) -> dict:
        return {
            "type": "assistant",
            "cwd": "C:\\repo",
            "message": {
                "id": mid,
                "model": "claude-x",
                "content": [
                    {"type": "tool_use", "id": t, "name": name, "input": i}
                    for t, name, i in uses
                ],
                "usage": {
                    "input_tokens": 1,
                    "cache_read_input_tokens": ctx - 1_001,
                    "cache_creation_input_tokens": 1_000,
                    "output_tokens": 100,
                },
            },
        }

    def bash(t: str, command: str) -> tuple[str, str, dict]:
        return (t, "Bash", {"command": command})

    def result(t: str, text: str) -> dict:
        return {
            "type": "user",
            "message": {
                "content": [{"type": "tool_result", "tool_use_id": t, "content": text}]
            },
        }

    run1, run2 = "bash tools/ops/take_over.sh term_old", "echo x"
    second = TAKE_OVER_OK
    patrol = "bash tools/ops/wake_listener_start.sh; bash tools/ops/patrol.sh 2>&1"
    if case == "no_take_over":
        run1 = "echo x"
    elif case == "never_ok":
        run2, second = (
            "cd C:/repo && tools/ops/take_over.sh term_old --from close",
            (TAKE_OVER_FAILED),
        )
    elif case == "no_patrol":
        patrol = "bash tools/ops/wake_listener_start.sh"
    if case != "no_take_over" and run2 == "echo x":
        run2 = "bash tools/ops/take_over.sh term_old --from close"
    return [
        {"type": "user", "message": {"content": "你是 stock-lab 的統籌"}},
        call("m1", 30_000, ("t1", "Read", {"file_path": "C:\\repo\\AGENTS.md"})),
        result("t1", "a" * 7_000),
        call("m2", 33_100, bash("t2", "gh issue view 1 --json body -q .body")),
        result("t2", SAVED_PREVIEW),
        # One message written as two rows; a sidechain's call is not the session's.
        call("m3", 35_100),
        call(
            "m3",
            35_100,
            ("t3", "Read", {"file_path": "C:/cfg/projects/p/s/tool-results/b1.txt"}),
        ),
        call("side", 900_000, bash("ts", "bash tools/ops/patrol.sh"))
        | {"isSidechain": True},
        result("t3", "b" * 20_000),
        call("m4", 45_100, bash("t4", "sed -n 1,80p tools/ops/take_over.sh")),
        result("t4", "c" * 1_000),
        call("m5", 45_600, bash("t5", run1)),
        result("t5", TAKE_OVER_FAILED),
        call("m6", 46_100, bash("t6", run2)),
        result("t6", second),
        call(
            "m7",
            46_600,
            bash("t7", "gh issue list --state open"),
            bash("t8", patrol),
        ),
        result("t7", "d" * 2_000),
        result("t8", "e" * 4_000),
        call("m8", 49_100),
    ]


def _takeover(h: Harness, rows: list[dict]) -> subprocess.CompletedProcess:
    path = h.root / "t.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return h.run_bash(
        '"$STOCK_PYTHON" -X utf8 "$1" takeover "$2"',
        (h.ops / "session_cost.py").as_posix(),
        path.as_posix(),
    )


def test_session_cost_takeover_prints_the_three_points_and_groups(h: Harness) -> None:
    """#803 AC-1: the 2nd point is the take_over.sh run that printed "ok":true (here the
    2nd, continued with --from; sed naming the file is not a run), the 3rd the first
    patrol.sh after it; what each call adds past its own output is shared by the tool
    results before the next call by bytes; a saved long output read back counts as the
    command's."""
    result = _takeover(h, _takeover_rows())
    out = result.stdout
    assert result.returncode == 0, out + result.stderr
    assert (
        "context：第 1 次呼叫 30,000、take_over.sh 之後 46,600"
        '（第 2 次執行、印出 "ok":true；共執行 2 次）、patrol.sh 之後 49,100' in out
    )
    assert (
        "增量：第 1 次呼叫 → take_over.sh 16,600、take_over.sh → patrol.sh 2,500、"
        "合計 19,100" in out
    )
    preview = len(SAVED_PREVIEW.encode())
    groups = {
        "讀檔：AGENTS.md": (7_000, 3_000),
        "讀 #1": (preview + 20_000, 1_900 + 9_900),
        "讀檔：tools/ops/take_over.sh": (1_000, 400),
        "take_over.sh 輸出": (
            len(TAKE_OVER_FAILED.encode()) + len(TAKE_OVER_OK.encode()),
            800,
        ),
        "讀其他 Issue／PR": (2_000, 800),
        "patrol.sh 輸出": (4_000, 1_600),
    }
    for group, (size, tokens) in groups.items():
        assert f"  {group}：{size:,} B、{tokens:,}、{size / tokens:.2f}" in out, group
    assert "  統籌自己的輸出：" in out and "B、700、" in out
    assert "其他（提示、附件）" not in out
    size = sum(s for s, _ in groups.values())
    tokens = sum(t for _, t in groups.values())
    assert (
        f"位元組／token：工具結果 {size:,} B ÷ {tokens:,} = {size / tokens:.2f}" in out
    )
    assert "其中讀 repo 檔案 2.35" in out  # 8,000 B ÷ 3,400


@pytest.mark.parametrize(
    "case,missing",
    [
        ("no_take_over", "找不到 take_over.sh 的工具結果"),
        ("never_ok", 'take_over.sh 執行 2 次，沒有一次印出 "ok":true'),
        ("no_patrol", "找不到 take_over.sh 之後的 patrol.sh 工具結果"),
    ],
)
def test_session_cost_takeover_names_a_missing_point(
    h: Harness, case: str, missing: str
) -> None:
    """#803 AC-1: a point not found is one line saying which, no numbers, exit 5."""
    result = _takeover(h, _takeover_rows(case))
    out = result.stdout
    assert result.returncode == 5, out + result.stderr
    assert out.splitlines()[1:] == [missing]
    assert "context：" not in out and "30,000" not in out


def _tool(t: str, command: str) -> dict:
    return {"type": "tool_use", "id": t, "name": "Bash", "input": {"command": command}}


def _result(t: str, text: str) -> dict:
    return {
        "type": "user",
        "message": {
            "content": [{"type": "tool_result", "tool_use_id": t, "content": text}]
        },
    }


def _patrol_later(rows: list[dict]) -> None:
    """m8 runs patrol.sh too, and m9 (50,000) is the call after it."""
    m8 = rows[-1]
    m8["message"]["content"].append(_tool("t9", "bash tools/ops/patrol.sh"))
    m9 = json.loads(json.dumps(m8))
    m9["message"]["id"] = "m9"
    m9["message"]["content"] = []
    m9["message"]["usage"]["cache_read_input_tokens"] = 50_000 - 1_001
    rows += [_result("t9", "f" * 10), m9]


def _row(rows: list[dict], mid: str) -> dict:
    return next(
        r
        for r in rows
        if r.get("type") == "assistant"
        and r["message"]["id"] == mid
        and r["message"]["content"]
    )


@pytest.mark.parametrize(
    "case,points",
    [
        # One sed or grep reading both scripts is not a run of either (review
        # 6912162312 must-fix 1: "patrol.sh tools/ops/take_over.sh" is not "sh ...").
        ("multi_file_reads", (46_600, 2, 50_000)),
        # A --closed-only run printing "ok":true is not the 2nd point.
        ("closed_only", (46_600, 2, 49_100)),
        # patrol.sh --heartbeat-only is not the 3rd point.
        ("heartbeat_only", (46_600, 2, 50_000)),
        # patrol.sh in the same command as the ok run: the 3rd point is the 2nd.
        ("same_command", (46_600, 2, 46_600)),
    ],
)
def test_session_cost_takeover_counts_only_runs_of_the_scripts(
    h: Harness, case: str, points: tuple[int, int, int]
) -> None:
    """#803 AC-1 and the definitions in docs/ops/COORDINATOR_REFERENCE.md 換手偵測: which
    tool results are the 2nd and 3rd points."""
    rows = _takeover_rows()
    m4, m6, m7 = (_row(rows, m) for m in ("m4", "m6", "m7"))
    at = rows.index(m4) + 1
    if case == "multi_file_reads":
        m4["message"]["content"].append(
            _tool("t4b", "sed -n 1,40p tools/ops/patrol.sh tools/ops/take_over.sh")
        )
        rows.insert(at, _result("t4b", "g" * 10))
        m7["message"]["content"][1] = _tool(
            "t8", "grep -n x tools/ops/take_over.sh tools/ops/patrol.sh"
        )
        _patrol_later(rows)
    elif case == "closed_only":
        m4["message"]["content"].append(
            _tool("t4b", "bash tools/ops/take_over.sh --closed-only")
        )
        rows.insert(at, _result("t4b", TAKE_OVER_OK))
    elif case == "heartbeat_only":
        m7["message"]["content"][1] = _tool(
            "t8", "bash tools/ops/patrol.sh --heartbeat-only --take-over"
        )
        _patrol_later(rows)
    else:
        m6["message"]["content"][0]["input"]["command"] += (
            " && bash tools/ops/patrol.sh"
        )
        m7["message"]["content"][1] = _tool("t8", "echo x")
    second, nth, third = points
    result = _takeover(h, rows)
    out = result.stdout
    assert result.returncode == 0, out + result.stderr
    assert (
        f"context：第 1 次呼叫 30,000、take_over.sh 之後 {second:,}"
        f'（第 {nth} 次執行、印出 "ok":true；共執行 2 次）、patrol.sh 之後 {third:,}'
        in out
    ), out


def test_session_cost_reads_a_transcript_cut_inside_a_character(h: Harness) -> None:
    """Review 6912162312 must-fix 4: a transcript still being written may end inside a
    multi-byte character; takeover and report skip that line, and the next session
    is still printed."""
    path = h.root / "t.jsonl"
    rows = "".join(json.dumps(r) + "\n" for r in _takeover_rows())
    path.write_bytes(rows.encode() + '{"type":"user","message":"統'.encode()[:-1])
    for command in ("takeover", "report"):
        result = h.run_bash(
            f'"$STOCK_PYTHON" -X utf8 "$1" {command} "$2" "$2"',
            (h.ops / "session_cost.py").as_posix(),
            path.as_posix(),
        )
        out = result.stdout
        assert result.returncode == 0, out + result.stderr
        assert out.count("== t") == 2, out


def _commit(h: Harness, *args: str, session: str = "sess-old"):
    return h.run("commit.sh", *args, CLAUDE_CODE_SESSION_ID=session)


PROMISE = "https://github.com/YiCheng0608/stock-lab/issues/461#issuecomment-6672885313"
# One open commitment per Issue, and why a far or undated one waits (#1759; its own rules
# are in test_commitment_rules.py).
WAIT = ("--wait-reason", "forward")


def _promise_on(issue: int) -> str:
    return PROMISE.replace("/461#", f"/{issue}#")


def test_commitments_outlive_the_session_until_done(patrol: Harness) -> None:
    """AC-1: what commit.sh add wrote in one session is listed by patrol.sh in another,
    past-due ones marked; after done it is no longer listed."""
    # NOW is 2026-10-25 12:00 UTC (20:00 Taipei).
    added = [
        (
            "2026-10-25T21:10+08:00",
            "查 emerging_issuers 有列、「興櫃」名稱",
        ),
        ("2026-10-25T09:00:00Z", "#461 AC-3：seed 20261107，30 筆"),
        ("none", "合併後才清 worktree"),
    ]
    urls = [_promise_on(n) for n in (461, 462, 463)]
    for url, (due, text) in zip(urls, added):
        wait = WAIT if due == "none" else ()
        result = _commit(
            patrol, "add", "--due", due, "--url", url, "--text", text, *wait
        )
        assert result.returncode == 0, result.stdout + result.stderr
    assert [
        json.loads(line)["id"]
        for line in (patrol.data / "logs" / "commitments.jsonl")
        .read_text(encoding="utf-8")
        .splitlines()
    ] == ["c1", "c2", "c3"]
    first = json.loads(
        (patrol.data / "logs" / "commitments.jsonl").read_text("utf-8").splitlines()[0]
    )
    assert first == {
        "type": "add",
        "id": "c1",
        "issue": 461,
        "due": "2026-10-25T13:10:00Z",
        "text": added[0][1],
        "url": PROMISE,
        "at": "2026-10-25T12:00:00Z",
        "session_id": "sess-old",
    }

    # Another session's patrol (sess-1) lists the two due, past due first, and counts the
    # one without a time (#1759); commit.sh list prints all three.
    result = _patrol(patrol)
    assert result.returncode == 0, result.stdout + result.stderr
    lines = result.stdout.splitlines()
    head = lines.index("未兌現的承諾：3 則（已到期 1 則）")
    due = [
        f"  [c2] [已到期] 2026-10-25 17:00（台北） #462 #461 AC-3：seed 20261107，30 筆 {urls[1]}",
        f"  [c1] 2026-10-25 21:10（台北） #461 {added[0][1]} {urls[0]}",
    ]
    assert lines[head + 1 : head + 3] == due
    assert lines[head + 3].startswith("  其餘 1 則")
    assert _commit(patrol, "list").stdout.splitlines() == [
        lines[head],
        *due,
        f"  [c3] 無到期時間 #463 〔等待理由 forward〕合併後才清 worktree {urls[2]}",
    ]

    done = _commit(patrol, "done", "c2", session="sess-1")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "c2 已兌現" in done.stdout
    # Marking it again changes nothing.
    again = _commit(patrol, "done", "c2", session="sess-1")
    assert again.returncode == 0 and "已標記兌現" in again.stdout
    result = _patrol(patrol)
    assert "未兌現的承諾：2 則（已到期 0 則）" in result.stdout
    assert "[c2]" not in result.stdout
    assert "[c1]" in result.stdout and "其餘 1 則" in result.stdout
    listed = _commit(patrol, "list")
    assert listed.returncode == 0, listed.stderr
    assert "[c1]" in listed.stdout and "[c3]" in listed.stdout
    assert listed.stdout.splitlines()[0] == "未兌現的承諾：2 則（已到期 0 則）"


@pytest.mark.parametrize(
    "args",
    [
        ("add", "--due", "2026-10-25 21:30", "--url", PROMISE, "--text", "x"),
        ("add", "--due", "none", "--url", "https://example.com/1", "--text", "x"),
        ("add", "--due", "none", "--url", PROMISE, "--text", "  "),
        ("add", "--due", "none", "--url", PROMISE),
        ("add", "--due", "none", "--url", PROMISE, "--text", "x", "--extra", "y"),
        ("list", "extra"),
        ("forget", "c1"),
    ],
    ids=[
        "due-format",
        "url",
        "empty-text",
        "no-text",
        "unknown-flag",
        "list-arg",
        "verb",
    ],
)
def test_commit_refuses_bad_arguments_and_writes_nothing(
    patrol: Harness, args: tuple
) -> None:
    result = _commit(patrol, *args)
    assert result.returncode == 64, result.stdout + result.stderr
    assert not (patrol.data / "logs" / "commitments.jsonl").exists()


def test_commit_done_of_an_unknown_id_and_an_unreadable_line(patrol: Harness) -> None:
    result = _commit(patrol, "done", "c9")
    assert result.returncode == 3, result.stdout + result.stderr
    assert "沒有這個承諾：c9" in result.stderr
    path = patrol.data / "logs" / "commitments.jsonl"
    # A partial last line (a crash mid-write) is reported and does not hide the rest.
    path.write_text('{"type": "add", "id": "c1"', encoding="utf-8")
    due = "2026-10-25T21:00+08:00"
    added = _commit(patrol, "add", "--due", due, "--url", PROMISE, "--text", "y")
    assert added.returncode == 0, added.stderr
    assert added.stdout.strip() == "c1"
    out = _patrol(patrol).stdout
    assert "未兌現的承諾：1 則（已到期 0 則）" in out
    assert "  [c1] 2026-10-25 21:00（台北） #461 y" in out
    assert "承諾檔第 1 列讀不懂，略過" in out


DONE_URL = "https://github.com/YiCheng0608/stock-lab/issues/461#issuecomment-7"


def test_commit_done_takes_the_id_and_url_in_any_order(patrol: Harness) -> None:
    """PR #535 review: `done --url X c1` is c1, not an id "--url"."""
    for n in (461, 462):
        args = ("--due", "none", "--url", _promise_on(n), "--text", "x", *WAIT)
        assert _commit(patrol, "add", *args).returncode == 0
    result = _commit(patrol, "done", "--url", DONE_URL, "c2")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "c2 已兌現" in result.stdout
    last = (patrol.data / "logs" / "commitments.jsonl").read_text("utf-8").splitlines()
    assert json.loads(last[-1])["id"] == "c2"
    assert json.loads(last[-1])["url"] == DONE_URL
    for args in (("--url", DONE_URL), ("c1", "c2"), ("c1", "--url"), ("--url",)):
        bad = _commit(patrol, "done", *args)
        assert bad.returncode == 64, (args, bad.stdout + bad.stderr)
    assert "[c1]" in _commit(patrol, "list").stdout


def test_commitments_list_both_adds_of_one_id(patrol: Harness) -> None:
    """PR #535 review: two adds with one id (a hand edit) are both listed, flagged, and
    done marks both."""
    line = {
        "type": "add",
        "id": "c1",
        "issue": 461,
        "due": None,
        "url": PROMISE,
        "at": "2026-10-25T11:00:00Z",
        "session_id": "s",
    }
    (patrol.data / "logs" / "commitments.jsonl").write_text(
        "".join(
            json.dumps({**line, "text": t}, ensure_ascii=False) + "\n"
            for t in ("第一件", "第二件")
        ),
        encoding="utf-8",
    )
    out = _commit(patrol, "list").stdout
    assert "未兌現的承諾：2 則（已到期 0 則）" in out
    assert "第一件" in out and "第二件" in out
    assert "承諾檔的 id c1 有 2 筆" in out
    args = ("--due", "none", "--url", _promise_on(462), "--text", "y", *WAIT)
    assert _commit(patrol, "add", *args).stdout.strip() == "c2"
    assert _commit(patrol, "done", "c1").returncode == 0
    assert "未兌現的承諾：1 則" in _commit(patrol, "list").stdout


def test_commit_add_waits_for_the_lock_and_never_reuses_an_id(patrol: Harness) -> None:
    """PR #535 review: add holds a lock while it reads the next id and appends, so adds
    run together take different ids; a lock held by another writer stops it (exit 2,
    nothing written), and one left behind long ago is taken over."""
    together = patrol.run_bash(
        "pids=(); for i in 1 2 3 4; do"
        ' bash "$1" add --due none --wait-reason forward --url "${2/461/$i}"'
        ' --text "同時 $i" & pids+=($!); done;'
        ' rc=0; for p in "${pids[@]}"; do wait "$p" || rc=1; done; exit $rc',
        (patrol.ops / "commit.sh").as_posix(),
        PROMISE,
    )
    assert together.returncode == 0, together.stdout + together.stderr
    assert sorted(together.stdout.split()) == ["c1", "c2", "c3", "c4"]
    lock = patrol.data / "logs" / ".commitments.lock"
    assert not lock.exists()
    # Held by a live writer: refused after the wait, nothing written.
    lock.mkdir()
    before = (patrol.data / "logs" / "commitments.jsonl").read_bytes()
    last = ("add", "--due", "none", "--url", PROMISE, "--text", "z", *WAIT)
    held = _commit(patrol, *last)
    assert held.returncode == 2, held.stdout + held.stderr
    assert "被鎖住" in held.stderr
    assert (patrol.data / "logs" / "commitments.jsonl").read_bytes() == before
    # Left by a writer that died two minutes ago: taken over.
    old = time.time() - 120
    os.utime(lock, (old, old))
    taken = _commit(patrol, *last)
    assert taken.returncode == 0, taken.stdout + taken.stderr
    assert taken.stdout.strip() == "c5"
    assert not lock.exists()


# --- #1568: a trading-day job on a weekend ----------------------------------------------
# #253, #1229 c236, #1509 c479: a commitment waiting for daily / preopen due on a day the
# job does not run, found only when due. commit.sh add refuses it.
DAILY_END = "讀 daily 的 job_end，核對 #1509 AC-2"


def _commitment_lines(h: Harness) -> list[dict]:
    path = h.data / "logs" / "commitments.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text("utf-8").splitlines()]


@pytest.mark.parametrize(
    "due, text, weekday, job, next_due",
    [
        # A next weekday inside a time add refuses (#1759) is moved to its end.
        # #1509 c479: "tonight's 21:30 daily end", 2026-12-12 is a Saturday.
        ("2026-12-12T22:37+08:00", DAILY_END, "六", "daily", "2026-12-14T23:30+08:00"),
        # #1229 c236: 08:40 after the 08:20 preopen on Saturday 2026-12-05.
        (
            "2026-12-05T08:40+08:00",
            "讀回 08:20 preopen 的結果",
            "六",
            "preopen",
            "2026-12-07T08:50+08:00",
        ),
        (
            "2026-12-13T09:30+08:00",
            "盤中通知有沒有送出",
            "日",
            "盤中",
            "2026-12-14T09:30+08:00",
        ),
        # Saturday 23:30 Taipei is 15:30Z the same day; Sunday 00:00 Taipei is 16:00Z
        # on Saturday in UTC: the Taipei date counts.
        (
            "2026-12-12T15:30:00Z",
            "核對 Intraday 的 jsonl",
            "六",
            "Intraday",
            "2026-12-14T23:30+08:00",
        ),
        (
            "2026-12-12T16:00Z",
            "premarket-ai 的判讀",
            "日",
            "premarket-ai",
            "2026-12-14T00:00+08:00",
        ),
        # PR #1569 review: the names as the modules, tables and columns write them.
        (
            "2026-12-12T10:00+08:00",
            "讀 ai_short_score 步驟列與 ai_list_scores",
            "六",
            "ai_short",
            "2026-12-14T10:00+08:00",
        ),
        (
            "2026-12-13T09:00+08:00",
            "讀 premarket_ai 的結果",
            "日",
            "premarket_ai",
            "2026-12-14T09:00+08:00",
        ),
    ],
    ids=[
        "daily-saturday",
        "preopen-saturday",
        "intraday-sunday",
        "utc-saturday",
        "utc-sunday-taipei",
        "underscore-ai-short",
        "underscore-premarket-ai",
    ],
)
def test_commit_refuses_a_trading_day_job_due_on_a_weekend(
    patrol: Harness, due: str, text: str, weekday: str, job: str, next_due: str
) -> None:
    """#1568 AC-2: refused with exit 64, nothing written; the message names the date, the
    day of the week, the job, the next weekday and how to mean it."""
    args = ("--due", due, "--url", PROMISE, "--text", text, *WAIT)
    result = _commit(patrol, "add", *args)
    assert result.returncode == 64, result.stdout + result.stderr
    assert result.stdout == ""
    assert _commitment_lines(patrol) == []
    assert f"是星期{weekday}" in result.stderr, result.stderr
    assert f"「{job}」" in result.stderr, result.stderr
    assert f"例如 --due {next_due}" in result.stderr, result.stderr
    assert "--weekend-ok <理由>" in result.stderr, result.stderr
    assert "未寫入" in result.stderr


def test_commit_trading_day_message_in_full(patrol: Harness) -> None:
    """#1568 AC-2: the whole message for #1509 c479."""
    result = _commit(
        patrol,
        "add",
        "--due",
        "2026-12-12T22:37+08:00",
        "--url",
        PROMISE,
        "--text",
        DAILY_END,
        *WAIT,
    )
    assert result.returncode == 64
    assert result.stderr.strip() == (
        "未寫入：\n- --due 2026-12-12 22:37（台北）是星期六，--text 提到只在交易日跑的「daily」"
        "（docs/ops/SCHEDULING.md 排程表，週一至週五）：那天沒有這一輪，未寫入。"
        "改到下一個週間日 2026-12-14（一），例如 --due 2026-12-14T23:30+08:00；"
        "確定要排在那天，加 --weekend-ok <理由>（寫進承諾檔）\n"
        "改成（照抄；< > 要自己選一個填）：\n"
        "  bash tools/ops/commit.sh add --due 2026-12-14T23:30+08:00"
        f" --url '{PROMISE}' --text '{DAILY_END}' --wait-reason forward"
    )


@pytest.mark.parametrize(
    "due, text",
    [
        # A weekday, Taipei: Friday 2026-12-11 23:37 and Monday 2026-12-14 08:50.
        ("2026-12-11T23:37+08:00", DAILY_END),
        ("2026-12-14T08:50+08:00", "讀回 08:20 preopen 的結果"),
        # Friday 23:30 Taipei written in UTC (Friday 15:30Z), and Monday 00:30 Taipei
        # that is Sunday 16:30Z in UTC.
        ("2026-12-11T15:30:00Z", DAILY_END),
        ("2026-12-13T16:30Z", DAILY_END),
        # A weekend without a trading-day job; words that only contain one do not count.
        ("2026-12-12T23:37+08:00", "看 #1522 的 patent-gazette 回補有沒有跑完"),
        ("2026-12-13T10:00+08:00", "tonight 的 dailyish 報表、notifyer 不算"),
        ("none", DAILY_END),
    ],
    ids=[
        "friday",
        "monday",
        "utc-friday",
        "utc-sunday-is-monday-taipei",
        "weekend-no-job",
        "weekend-word-inside",
        "no-due",
    ],
)
def test_commit_takes_a_weekday_or_a_weekend_without_a_trading_day_job(
    patrol: Harness, due: str, text: str
) -> None:
    args = ("--due", due, "--url", PROMISE, "--text", text, *WAIT)
    result = _commit(patrol, "add", *args)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == "c1"
    [line] = _commitment_lines(patrol)
    assert line["text"] == text and "weekend_ok" not in line


def test_commit_weekend_ok_writes_the_reason(patrol: Harness) -> None:
    """#1568 AC-2: --weekend-ok takes it and writes the reason; an empty reason is
    refused like any bad argument."""
    empty = _commit(
        patrol,
        "add",
        "--due",
        "2026-12-12T22:37+08:00",
        "--url",
        PROMISE,
        "--text",
        DAILY_END,
        "--weekend-ok",
        "  ",
    )
    assert empty.returncode == 64, empty.stdout + empty.stderr
    assert "--weekend-ok 要寫理由" in empty.stderr
    assert _commitment_lines(patrol) == []
    result = _commit(
        patrol,
        "add",
        "--weekend-ok",
        "週六補跑 daily --force",
        *WAIT,
        "--due",
        "2026-12-12T23:37+08:00",
        "--url",
        PROMISE,
        "--text",
        DAILY_END,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    [line] = _commitment_lines(patrol)
    assert line["id"] == "c1"
    assert line["due"] == "2026-12-12T15:37:00Z"
    assert line["weekend_ok"] == "週六補跑 daily --force"
    # The record is read back as any other: listed, and done marks it.
    assert "[c1] 2026-12-12 23:37（台北）" in _commit(patrol, "list").stdout
    assert _commit(patrol, "done", "c1").returncode == 0


@pytest.mark.parametrize(
    "due, text",
    [
        ("2026-12-14T23:37+08:00", DAILY_END),
        ("2026-12-12T23:37+08:00", "看 #1522 的回補有沒有跑完"),
        ("none", DAILY_END),
    ],
    ids=["weekday", "weekend-no-job", "no-due"],
)
def test_commit_weekend_ok_is_kept_only_when_it_is_needed(
    patrol: Harness, due: str, text: str
) -> None:
    """PR #1569 review: --weekend-ok on a promise the check takes anyway is not written
    (the record would claim a weekend that is not there); add says so and goes on."""
    result = _commit(
        patrol,
        "add",
        "--due",
        due,
        "--url",
        PROMISE,
        "--text",
        text,
        "--weekend-ok",
        "r",
        *WAIT,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip() == "c1"
    assert "--weekend-ok 用不到" in result.stderr, result.stderr
    [line] = _commitment_lines(patrol)
    assert "weekend_ok" not in line


def test_trading_day_jobs_match_the_schedule_table() -> None:
    """#1568: commitments.TRADING_DAY_JOBS is the jobs of docs/ops/SCHEDULING.md's
    schedule table triggered 週一至週五: a job added there and not here fails."""
    sys.path.insert(0, str(OPS))
    try:
        import commitments
    finally:
        sys.path.remove(str(OPS))
    table = (ROOT / "docs" / "ops" / "SCHEDULING.md").read_text("utf-8")
    rows = re.findall(r"^\| ([^|]+?) \| ([^|]+?) \| ", table, re.M)
    weekdays = {
        re.match(r"[\w-]+", name).group(0)
        for name, trigger in rows
        if trigger.startswith("週一至週五")
    }
    assert "daily" in weekdays and "preopen" in weekdays, rows
    assert set(commitments.TRADING_DAY_JOBS) == weekdays


# --- review of PR #283 -------------------------------------------------------------


def _short_name(path: Path) -> str:
    """The 8.3 short form of an existing Windows path (the long form when disabled)."""
    import ctypes

    buffer = ctypes.create_unicode_buffer(1024)
    if not ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, 1024):
        return str(path)
    return buffer.value


def test_close_task_refuses_an_extra_dir_reaching_the_data_dir_through_a_link(
    close: Harness,
) -> None:
    """B1: <x>/lnk/logs with lnk -> the data directory must not delete its logs."""
    keep = close.data / "logs" / "keep.log"
    keep.write_text("k", encoding="utf-8")
    hop = close.root / "hop"
    hop.mkdir()
    _link(close.data, hop / "lnk")
    try:
        result = close.close_task(close.extra, hop / "lnk" / "logs")
        assert keep.is_file()
        assert result.returncode == 1, result.stdout + result.stderr
        _assert_nothing_deleted(close)
    finally:
        link = hop / "lnk"
        if link.is_symlink():
            link.unlink()
        elif link.is_junction():
            os.rmdir(link)


@pytest.mark.skipif(os.name != "nt", reason="8.3 short names exist on Windows only")
def test_close_task_refuses_the_data_dir_by_its_short_name(close: Harness) -> None:
    """B2: C:/Users/YiCheng/STOCK-~3 is the real data directory's short name."""
    data = close.root / "stockdata-production"
    (data / "raw").mkdir(parents=True)
    (data / "raw" / "keep.db").write_text("k", encoding="utf-8")
    short = _short_name(data)
    if Path(short).name.lower() == data.name.lower():
        pytest.skip("8.3 short names are disabled on this volume")
    result = close.run(
        "close_task.sh",
        "282",
        "--extra-dir",
        close.extra.as_posix(),
        "--extra-dir",
        short.replace("\\", "/") + "/raw",
        STOCK_DATA_DIR=data.as_posix(),
    )
    assert (data / "raw" / "keep.db").is_file()
    assert result.returncode == 1, result.stdout + result.stderr
    _assert_nothing_deleted(close)


@pytest.mark.skipif(os.name != "nt", reason="the /tmp alias is Git Bash on Windows")
def test_guard_dir_sees_one_path_in_its_msys_and_windows_spellings(h: Harness) -> None:
    """M4: cygpath -u turned C:/…/AppData/Local/Temp/x into /tmp/x but left /c/… alone."""
    # Only the sandbox's own data directory, spelled through the /tmp mount: that needs
    # tmp_path under the mount (pytest's default basetemp in %TEMP% is).
    temp = subprocess.run(
        [BASH, "-c", "cygpath -m /tmp"], capture_output=True, text=True, check=True
    ).stdout.strip()
    data_windows = h.data.as_posix()
    if not data_windows.lower().startswith(temp.lower() + "/"):
        pytest.skip(f"tmp_path is not under the /tmp mount ({temp}): no /tmp spelling")
    data_msys = "/tmp" + data_windows[len(temp) :]
    data_drive = _bash_path(h.data)
    for data, extra in (
        (data_msys, data_windows + "/logs"),
        (data_windows, data_drive + "/logs"),
        (data_windows, data_msys + "/logs"),
        (data_drive, data_msys + "/logs"),
    ):
        reason = h.run_bash(
            'script_dir="$1"; shift; . "$script_dir/coordinator_lib.sh"; guard_dir "$@"',
            h.ops.as_posix(),
            extra,
            STOCK_DATA_DIR=data,
        ).stdout.strip()
        assert reason, (data, extra)


@pytest.mark.parametrize("listing", ["orca_terminal_list", "orca_worktree_list"])
def test_close_task_deletes_nothing_when_an_orca_listing_fails(
    close: Harness, listing: str
) -> None:
    """M3: an ok:false listing is not "no terminals" / "no worktree"."""
    close.answer(listing, {"ok": False, "error": {"code": "runtime_unavailable"}})
    result = close.close_task(close.extra)
    assert result.returncode == 1, result.stdout + result.stderr
    _assert_nothing_deleted(close)


@pytest.mark.parametrize(
    "send",
    [
        {"ok": False, "error": {"code": "transport", "message": "lost"}},
        _ok({"send": {"accepted": False}}),
    ],
    ids=["send-failed", "not-accepted"],
)
def test_dispatch_treats_an_unconfirmed_send_as_maybe_sent(
    dispatch: Harness, send: dict
) -> None:
    """L5: the text may be in the terminal already, so not exit 1 (\"not sent\")."""
    dispatch.answer("orca_terminal_send", send)
    result = _dispatch(dispatch)
    assert result.returncode == 3, result.stdout + result.stderr
    assert _json_line(result)["sent"] is None
    assert (
        len([c for c in dispatch.calls("orca") if c.startswith("terminal send")]) == 1
    )


def test_close_task_refuses_a_pr_whose_head_is_another_branch(close: Harness) -> None:
    """L6: --pr pointing at another task's PR is refused unless explicitly allowed."""
    close.answer(
        "gh_pr_view",
        {
            "number": 271,
            "state": "MERGED",
            "mergeCommit": {"oid": MERGE_SHA},
            "headRefName": "task/264-news-candidate-exchange",
            "baseRefName": "master",
        },
    )
    result = close.run(
        "close_task.sh", "282", "--pr", "271", "--extra-dir", close.extra.as_posix()
    )
    assert result.returncode == 1, result.stdout + result.stderr
    _assert_nothing_deleted(close)
    result = close.run(
        "close_task.sh",
        "282",
        "--pr",
        "271",
        "--allow-pr-head-mismatch",
        "--no-board",
        "--extra-dir",
        close.extra.as_posix(),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert not close.wt.exists()


def _heartbeat(h: Harness, session: str, written_at: str) -> Path:
    path = h.data / "logs" / "coordinator-heartbeat.json"
    path.write_text(
        json.dumps(
            {
                "session_id": session,
                "terminal_handle": "term_x",
                "written_at": written_at,
            }
        ),
        encoding="utf-8",
    )
    return path


def test_patrol_does_not_overwrite_another_live_coordinators_heartbeat(
    patrol: Harness,
) -> None:
    """L7: a heartbeat of another session from 20 minutes ago stays as it is."""
    path = _heartbeat(patrol, "other", "2026-10-25T11:40:00Z")
    before = path.read_bytes()
    result = _patrol(patrol)
    assert result.returncode != 0, result.stdout + result.stderr
    assert path.read_bytes() == before


@pytest.mark.parametrize("how", ["handoff-marker", "take-over", "stale"])
def test_patrol_takes_over_a_heartbeat_when_allowed(patrol: Harness, how: str) -> None:
    written = "2026-10-25T10:30:00Z" if how == "stale" else "2026-10-25T11:40:00Z"
    path = _heartbeat(patrol, "other", written)
    args = []
    if how == "handoff-marker":
        (patrol.data / "logs" / "handoff-other.json").write_text("{}", encoding="utf-8")
    elif how == "take-over":
        args = ["--take-over"]
    result = _patrol(patrol, *args)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(path.read_text(encoding="utf-8"))["session_id"] == "sess-1"
    assert not list((patrol.data / "logs").glob("*.tmp*"))


def test_guard_dir_refuses_any_path_through_a_link(h: Harness) -> None:
    """A link on the way is refused whatever it points at, with or without the tail.

    cygpath -m resolves junctions itself, so a path converted with it no longer shows
    the link: <x>/lnk/sub came out as <target>/sub and was allowed (AC-2 rerun, #283).
    """
    target = h.root / "anywhere"
    (target / "exists").mkdir(parents=True)
    hop = h.root / "hop"
    hop.mkdir()
    _link(target, hop / "lnk")
    try:
        spellings = [(hop / "lnk").as_posix()]
        if os.name == "nt":
            spellings += [str(hop / "lnk"), _bash_path(hop / "lnk")]
        for base in spellings:
            for tail in ("", "/exists", "/missing", "/missing/deeper"):
                assert _guard(h, base + tail), base + tail
        assert _guard(h, target.as_posix() + "/exists") == ""
    finally:
        link = hop / "lnk"
        if link.is_symlink():
            link.unlink()
        elif link.is_junction():
            os.rmdir(link)


def test_close_task_never_takes_the_pr_head_as_the_branch_of_another_task(
    close: Harness,
) -> None:
    """With the worktree gone, --pr's head task/264-… is not this task's branch."""
    close.answer("orca_worktree_list", _ok({"worktrees": []}))
    close.write("branches.txt", "master\ntask/264-news-candidate-exchange\n")
    close.answer(
        "gh_pr_view",
        {
            "number": 271,
            "state": "MERGED",
            "mergeCommit": {"oid": MERGE_SHA},
            "headRefName": "task/264-news-candidate-exchange",
            "baseRefName": "master",
        },
    )
    args = ("--slug", "dryrun", "--pr", "271", "--allow-pr-head-mismatch", "--no-board")
    result = close.run("close_task.sh", "282", *args)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "task/264-news-candidate-exchange" in close.branches()
    assert not [c for c in close.calls("git") if " branch -D " in f" {c} "]


# Built inside bash, from a file: passed from Python as an argument (argv or -c), MSYS
# rewrites the backslashes before the script sees them, so a UNC path could not be
# tested that way (#283 review M1). Only the sandbox's data directory is spelled.
NON_LOCAL_SPELLINGS = r"""
script_dir="$1"
. "$script_dir/coordinator_lib.sh"
spellings() {
  local d="$STOCK_DATA_DIR" w
  if command -v cygpath >/dev/null 2>&1; then
    w="$(cygpath -w "$d")"
    printf '%s\n' "\\\\localhost\\${w:0:1}\$${w:2}\\raw" \
      "//localhost/${w:0:1}\$/${d:3}/raw" \
      "\\\\?\\$w\\raw" \
      "\\\\.\\$w\\raw" \
      "//?/$d/raw" \
      "${w:0:2}raw" \
      "\\${w:3}\\raw"
  else
    printf '%s\n' "//localhost$d/raw" "\\\\localhost$d/raw" "//$d/raw"
  fi
  printf '%s\n' "raw" "data/raw" "./data/raw"
}
spellings | while IFS= read -r p; do printf '%s\t%s\n' "$p" "$(guard_dir "$p")"; done
"""

UNC_CLOSE_TASK = r"""
w="$(cygpath -w "$STOCK_DATA_DIR")"
unc="\\\\localhost\\${w:0:1}\$${w:2}\\raw"
printf 'extra=%s\n' "$unc" >&2
exec bash "$1" 282 --extra-dir "$2" --extra-dir "$unc"
"""


def _bash_file(
    h: Harness, name: str, body: str, *args: str
) -> subprocess.CompletedProcess:
    script = h.root / name
    script.write_text(body, encoding="utf-8", newline="\n")
    return h.run_bash('f="$1"; shift; . "$f"', script.as_posix(), *args)


def test_guard_dir_refuses_unc_device_and_relative_paths(h: Harness) -> None:
    """M1: \\\\localhost\\C$\\… reached the data directory past both guards."""
    result = _bash_file(h, "spellings.sh", NON_LOCAL_SPELLINGS, h.ops.as_posix())
    assert result.returncode == 0, result.stderr
    rows = [line.split("\t", 1) for line in result.stdout.splitlines()]
    assert len(rows) >= 6, result.stdout
    assert any(row[0].startswith("\\\\") for row in rows), result.stdout
    for row in rows:
        assert len(row) == 2 and row[1], row


@pytest.mark.skipif(os.name != "nt", reason="UNC paths are a Windows matter")
def test_close_task_refuses_a_unc_extra_dir_built_in_bash(close: Harness) -> None:
    keep = close.data / "raw" / "keep.db"
    keep.parent.mkdir(parents=True, exist_ok=True)
    keep.write_text("k", encoding="utf-8")
    result = _bash_file(
        close,
        "close_unc.sh",
        UNC_CLOSE_TASK,
        (close.ops / "close_task.sh").as_posix(),
        close.extra.as_posix(),
    )
    assert "extra=\\\\localhost\\" in result.stderr, result.stderr
    assert keep.is_file()
    assert result.returncode == 1, result.stdout + result.stderr
    _assert_nothing_deleted(close)


@pytest.mark.parametrize(
    "content",
    [
        '{"session_id":"other","terminal_handle":"t","written_at":"yesterday"}',
        '{"session_id":"sess-1","terminal_handle":"t","written_at":"bad"}',
        '{"terminal_handle":"t","written_at":"2026-10-25T11:40:00Z"}',
        "not json",
        "",
    ],
    ids=["bad-time", "own-session-bad-time", "no-session", "not-json", "empty"],
)
def test_patrol_keeps_a_heartbeat_it_cannot_read(patrol: Harness, content: str) -> None:
    """L3: a malformed heartbeat counts as another session's; --take-over replaces it."""
    path = patrol.data / "logs" / "coordinator-heartbeat.json"
    path.write_text(content, encoding="utf-8")
    before = path.read_bytes()
    result = _patrol(patrol)
    assert result.returncode == 3, result.stdout + result.stderr
    assert path.read_bytes() == before
    result = _patrol(patrol, "--take-over")
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(path.read_text(encoding="utf-8"))["session_id"] == "sess-1"


def _check(name: str, started: str, **state: str) -> dict:
    return {"name": name, "startedAt": f"2026-10-25T20:{started}Z", **state}


def _run_check(name: str, run: int, started: str, **state: str) -> dict:
    """A check of CI workflow run `run` (detailsUrl carries the run id, #740)."""
    return {
        **_check(name, started, **state),
        "workflowName": "CI",
        "detailsUrl": f"https://github.com/YiCheng0608/stock-lab/actions/runs/{run}/job/{run + len(name)}",
    }


# #740, PR #735 on 2026-11-15: run 100 was cancelled by run 200 of the same head, which
# lists suite and required only once they are queued.
_CANCELLED_RUN = [
    _run_check("changes", 100, "04:00", conclusion="SUCCESS"),
    _run_check("backend", 100, "04:01", conclusion="SUCCESS"),
    _run_check("suite", 100, "04:02", conclusion="CANCELLED"),
    _run_check("required", 100, "04:03", conclusion="CANCELLED"),
    _run_check("changes", 200, "05:00", conclusion="SUCCESS"),
    _run_check("backend", 200, "05:01", status="IN_PROGRESS"),
]
_NEW_RUN_DONE = [
    _run_check("backend", 200, "05:01", conclusion="SUCCESS"),
    _run_check("suite", 200, "05:10", conclusion="SUCCESS"),
    _run_check("required", 200, "05:20", conclusion="SUCCESS"),
]


@pytest.mark.parametrize(
    ("rollup", "expected"),
    [
        (
            [
                _check("backend", "04:13", conclusion="CANCELLED"),
                _check("backend", "04:55", conclusion="SUCCESS"),
                _check("required", "04:41", conclusion="FAILURE"),
                _check("required", "13:23", conclusion="SUCCESS"),
            ],
            "success",
        ),
        (
            [
                _check("required", "04:41", conclusion="SUCCESS"),
                _check("required", "13:23", conclusion="FAILURE"),
            ],
            "failure",
        ),
        (
            [
                _check("required", "04:41", conclusion="FAILURE"),
                _check("required", "13:23", status="IN_PROGRESS"),
            ],
            "pending",
        ),
        (
            [
                _check("required", "04:41", conclusion="SUCCESS"),
                {
                    "name": "required",
                    "status": "QUEUED",
                    "conclusion": "",
                    "startedAt": "0001-01-01T00:00:00Z",
                    "completedAt": "0001-01-01T00:00:00Z",
                },
            ],
            "pending",
        ),
        (
            [
                {
                    **_check("required", "04:41", conclusion="FAILURE"),
                    "workflowName": "A",
                },
                {
                    **_check("required", "13:23", conclusion="SUCCESS"),
                    "workflowName": "B",
                },
            ],
            "failure",
        ),
        (_CANCELLED_RUN, "pending"),
        (_CANCELLED_RUN[:5] + _NEW_RUN_DONE, "success"),
        (
            _CANCELLED_RUN[:5]
            + _NEW_RUN_DONE[:1]
            + [_run_check("suite", 200, "05:10", conclusion="FAILURE")],
            "failure",
        ),
        (
            _CANCELLED_RUN[:5]
            + _NEW_RUN_DONE
            + [
                {
                    **_run_check("lint", 50, "03:00", conclusion="FAILURE"),
                    "workflowName": "Docs",
                }
            ],
            "failure",
        ),
    ],
    ids=[
        "superseded-failure",
        "latest-failure",
        "latest-running",
        "queued-zero-time",
        "same-name-other-workflow",
        "cancelled-run-newer-run-partial",
        "cancelled-run-newer-run-green",
        "cancelled-run-newer-run-red",
        "other-workflow-kept",
    ],
)
def test_patrol_reads_only_the_latest_run_of_each_check(
    patrol: Harness, rollup: list[dict], expected: str
) -> None:
    """#286: a run replaced by a newer one of the same check no longer decides ci=;
    #740: of the CI workflow only its newest run (newest_ci_run) counts.
    Since #316 the PR line comes from the monitor's last poll."""
    patrol.answer(
        "gh_pr_list",
        [
            {
                "number": 285,
                "title": "策略框架",
                "isDraft": False,
                "mergeStateStatus": "CLEAN",
                "statusCheckRollup": rollup,
                "labels": [],
            }
        ],
    )
    polled = patrol.run("monitor.sh", "--once", "--record-only", MONITOR_NOW=str(NOW))
    assert polled.returncode == 0, polled.stdout + polled.stderr
    result = _patrol(patrol)
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"PR #285 ci={expected} merge=CLEAN" in result.stdout


@pytest.mark.parametrize("handle", ["-x", "--enter", "--terminal=x"])
def test_patrol_refuses_a_handle_orca_would_read_as_an_option(tmp_path, handle) -> None:
    """#338 review: the heartbeat's handle is what the wake listener wakes; one starting
    with "-" never gets there (patrol.sh exits 64 before writing the heartbeat)."""
    h = Harness(tmp_path)
    result = h.run("patrol.sh", "--session-id", "coord", "--terminal", handle)
    assert result.returncode == 64, result.stdout + result.stderr
    assert "不能以 - 開頭" in result.stderr
    assert not (h.data / "logs" / "coordinator-heartbeat.json").exists()


# --- #727: the slots line and the vacancy exit -----------------------------------------
# slots.py's verdicts have their own tests (test_slots.py); these run patrol.sh with the
# fake git listing one task worktree and the fake gh answering the one GraphQL call.


def _slot_answer(board_numbers=(33,)) -> dict:
    answer = _threads([_thread(10)])
    answer["data"]["repository"]["merged"] = {"nodes": []}
    answer["data"]["user"] = {
        "projectV2": {
            "items": {
                "totalCount": len(board_numbers),
                "nodes": [
                    {
                        "content": {
                            "__typename": "Issue",
                            "number": n,
                            "title": "[任務] 下一張",
                            "state": "OPEN",
                            "url": f"https://github.com/YiCheng0608/stock-lab/issues/{n}",
                            "body": "",
                            "milestone": {"title": "V1.1"},
                            "blockedBy": {"totalCount": 0, "nodes": []},
                        }
                    }
                    for n in board_numbers
                ],
            }
        }
    }
    return answer


@pytest.fixture
def slotted(patrol: Harness) -> Harness:
    patrol.write(
        "git_worktrees.txt",
        f"worktree {patrol.root.as_posix()}/repo\nHEAD {'0' * 40}\nbranch refs/heads/master\n\n"
        f"worktree {patrol.root.as_posix()}/wt\nHEAD {'a' * 40}\nbranch refs/heads/task/10-x\n",
    )
    patrol.answer("gh_questions", _slot_answer())
    return patrol


def test_patrol_ends_with_the_vacancy_and_exit_11(slotted: Harness) -> None:
    """#727 AC-2: a free slot and a 待辦 task to dispatch: the last line and exit 11, with
    the questions and the slots read by the one gh call."""
    result = _patrol(slotted)
    assert result.returncode == 11, result.stdout + result.stderr
    lines = result.stdout.strip().splitlines()
    assert "名額：已用 1／3（算：#10 開發中）" in lines
    assert "  #10 算：開發中（沒有 PR）（task/10-x）" in lines
    assert lines[-1] == "名額空缺 2 個，請派工：#33（patrol exit 11）"
    assert sum(line.startswith("名額空缺") for line in lines) == 1
    calls = slotted.calls("gh")
    assert len(calls) == 1 and "OpenQuestions" in calls[0] and "blockedBy" in calls[0]


def test_patrol_puts_the_handoff_after_the_vacancy(slotted: Harness) -> None:
    _compacted(slotted, 2)
    result = _patrol(slotted)
    assert result.returncode == 10, result.stdout + result.stderr
    lines = result.stdout.strip().splitlines()
    assert lines[-1].startswith("已達換手條件")
    assert lines[-2] == "名額空缺 2 個，請派工：#33（換手條件成立，不派工，交給新統籌）"


def test_patrol_with_a_handoff_marker_prints_the_vacancy_only(slotted: Harness) -> None:
    (slotted.data / "logs" / "handoff-sess-1.json").write_text("{}", encoding="utf-8")
    result = _patrol(slotted)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip().splitlines()[-1] == (
        "名額空缺 2 個，請派工：#33（換手中，不派工，只印出）"
    )


def test_patrol_in_the_daily_window_prints_the_vacancy_only(slotted: Harness) -> None:
    """#727 AC-2: 台北 22:00 is in the daily window (no new task): printed, exit 0."""
    at = int(datetime(2026, 10, 25, 14, 0, tzinfo=timezone.utc).timestamp())
    result = slotted.run(
        "patrol.sh",
        "--session-id",
        "sess-1",
        "--terminal",
        "term_coord",
        PATROL_NOW=str(at),
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "daily 時段不派新工，只印出" in result.stdout.strip().splitlines()[-1]


@pytest.mark.parametrize("how", ["max-gh-0", "gh-fails"])
def test_patrol_without_github_counts_the_task_and_claims_no_vacancy(
    slotted: Harness, how: str
) -> None:
    if how == "gh-fails":
        slotted.write("gh_questions_fails", "")
        result = _patrol(slotted)
    else:
        result = _patrol(slotted, "--max-gh", "0")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "名額：已用 1／3（算：#10 判定不了）（未查完" in result.stdout
    assert not any(ln.startswith("名額空缺") for ln in result.stdout.splitlines())


def test_patrol_reads_the_questions_when_slots_cannot_give_its_query(
    slotted: Harness,
) -> None:
    """PR #737 review 6882741345 (must-fix 2): the questions do not depend on slots.py;
    its query failing sends the questions' own query (still one gh call)."""
    (slotted.ops / "slots.py").write_text("import sys\nsys.exit(1)\n", encoding="utf-8")
    slotted.answer("gh_questions", _threads([_thread(401, QUESTION)]))
    result = _patrol(slotted)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "未回覆的提問：1 則" in result.stdout
    assert QUESTION_URL in result.stdout
    assert "名額：判定不了（slots.py query 失敗" in result.stdout
    (call,) = slotted.calls("gh")
    assert "OpenQuestions" in call and "blockedBy" not in call


def test_patrol_reads_the_questions_of_a_partial_answer(slotted: Harness) -> None:
    """gh exits 1 with data and errors (measured: a project it cannot resolve answers
    data.user.projectV2 null and an error, exit 1): the questions are read from it, the
    slots claim no dispatchable task."""
    answer = _slot_answer()
    answer["data"]["repository"]["issues"]["nodes"].append(_thread(401, QUESTION))
    answer["data"]["repository"]["issues"]["totalCount"] += 1
    answer["data"]["user"] = {"projectV2": None}
    answer["errors"] = [{"type": "NOT_FOUND", "path": ["user", "projectV2"]}]
    slotted.answer("gh_questions", answer)
    slotted.write("gh_questions_partial", "")
    result = _patrol(slotted)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "未回覆的提問：1 則（gh exit 1，GitHub 回部分錯誤" in result.stdout
    assert QUESTION_URL in result.stdout
    assert "待辦：未查完（GitHub 回部分錯誤：user.projectV2）" in result.stdout
    assert not any(
        ln.startswith("名額空缺") and "請派工" in ln
        for ln in result.stdout.splitlines()
    )


# --- #807: #1's body against its comments, and its size --------------------------------
# One answer, the same GraphQL call: #1's body is the `governance` alias, its latest
# comments the #1 thread of the issues list.

MARK = "\n\n<!-- stock-lab:coordinator -->"
ISSUE1 = "https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-"


def _c1(cid: int, body: str, at: str = "09:00:00") -> dict:
    return _comment(cid, body, number=1, at=at)


def _governance(*comments: dict, body: str = "## 決策索引\n") -> dict:
    return _threads([_thread(1, *comments)], governance=body)


def _sync_lines(out: str) -> list[str]:
    """The rows under the 本文沒有的留言 line."""
    lines = out.splitlines()
    start = next(
        (i for i, ln in enumerate(lines) if ln.startswith("#1 本文沒有的留言")), None
    )
    if start is None:
        return []
    rows = []
    for ln in lines[start + 1 :]:
        if not ln.startswith("  "):
            break
        rows.append(ln.strip())
    return rows


DECISION_1 = _c1(6900000001, "決定：使用者 2026-10-25 在統籌 session 交代兩件事" + MARK)


@pytest.mark.parametrize(
    ("comments", "body", "listed"),
    [
        # A 決定 whose id the body does not hold: listed.
        ([DECISION_1], "## 決策索引\n- 別的（[6800000000](…)）\n", [6900000001]),
        # The id in the body as a comment link, or bare in brackets: not listed.
        ([DECISION_1], f"- 兩件事（[看留言]({ISSUE1}6900000001)）\n", []),
        ([DECISION_1], "- 兩件事（[6900000001]）\n", []),
        # A longer id holding it is another id.
        ([DECISION_1], "- 兩件事（[69000000012]）\n", [6900000001]),
        # Up to the archive line's comment (#794 AC-1, the line starts with 歸檔：): not
        # listed, the archive's own id too; after it, listed.
        (
            [
                DECISION_1,
                _c1(6900000005, "回報：整理前的本文全文" + MARK),
                _c1(6900000009, "決定：歸檔之後" + MARK, at="10:00:00"),
            ],
            f"## 決策索引\n  歸檔：[6900000005]({ISSUE1}6900000005)（整理前的本文全文）\n",
            [6900000009],
        ),
        # A decision line that says 歸檔 with a link is no archive line (PR #810 review).
        (
            [DECISION_1],
            f"- 舊的歸檔到留言（[6900000005]({ISSUE1}6900000005)）\n",
            [6900000001],
        ),
        # 本文：不同步 in a coordinator's one-off 決定 (any line but the first): not
        # listed; the user's 同意 it answers is covered, one level down.
        (
            [
                _c1(6900000030, "同意"),
                _c1(
                    6900000031,
                    "決定：PR #900 合併（回覆 [6900000030]）\n\n本文：不同步（一次性同意）"
                    + MARK,
                ),
            ],
            "## 決策索引\n",
            [],
        ),
        # A 同意 answered by a 決定 in the body: covered. Answered by one neither in the
        # body nor marked: both listed.
        (
            [
                _c1(6900000032, "同意"),
                _c1(6900000033, "決定：照建議做（回覆 [6900000032]）" + MARK),
            ],
            f"- 照建議做（[6900000033]({ISSUE1}6900000033)）\n",
            [],
        ),
        (
            [
                _c1(6900000032, "同意"),
                _c1(6900000033, "決定：照建議做（回覆 [6900000032]）" + MARK),
            ],
            "## 決策索引\n",
            [6900000032, 6900000033],
        ),
        # A BOM before the type keeps it: a 部署 left out, a 決定 listed.
        (
            [
                _c1(6900000040, chr(0xFEFF) + "部署：tag `v1.2.5` 的 image 已啟動"),
                _c1(6900000041, chr(0xFEFF) + "決定：BOM 開頭" + MARK),
                _c1(6900000042, "決定:半形冒號" + MARK),
            ],
            "## 決策索引\n",
            [6900000041, 6900000042],
        ),
        # The coordinator's 回報 and 部署, 待使用者 and 決定 lower down: not listed.
        (
            [
                _c1(6900000002, "回報：派 #10" + MARK),
                _c1(6900000003, "部署：tag `v1.2.3` 的 image 已啟動" + MARK),
                _c1(6900000004, "待使用者：請選 A 或 B" + MARK),
                _c1(6900000006, "回報：收到\n\n決定：引用" + MARK),
            ],
            "## 決策索引\n",
            [],
        ),
        # 統籌承諾 and 決定（補充…） are listed.
        (
            [
                _c1(6900000007, "統籌承諾：明天 09:00 核對" + MARK),
                _c1(6900000008, "決定（補充 6900000001）：還有一件" + MARK),
            ],
            f"- 兩件事 [6900000001]({ISSUE1}6900000001)\n",
            [6900000007, 6900000008],
        ),
        # Without the coordinator mark: the user (or a cloud session for the user) is
        # listed; the scripts' own comments and 部署／統籌 session 更換 are not.
        (
            [
                _c1(6900000010, "使用者決定（由雲端 session 轉述）：拿掉說明文字"),
                _c1(
                    6900000011,
                    "待使用者：請開統籌。事件佇列有 4 個未處理事件\n\n"
                    "（事件 monitor `tools/ops/monitor.sh` 自動留言，同一心跳只留一則。）",
                ),
                _c1(
                    6900000012,
                    "待使用者：daily 失敗\n\n（看門狗 `tools/ops/watchdog.sh` 自動留言，"
                    "同一異常每日最多一則。）",
                ),
                _c1(
                    6900000013,
                    "部署：tag `v1.2.4` 的 image 已以 `docker compose up -d` 啟動",
                ),
                _c1(6900000014, "回報：統籌 session 更換：term_x／sess"),
                _c1(6900000015, "回報：開工\n\n- session：x"),
                _c1(6900000016, "回報：收到（回覆 [6900000010]）"),
            ],
            "## 決策索引\n",
            [6900000010],
        ),
    ],
    ids=[
        "missing-decision",
        "id-as-link",
        "id-bare",
        "longer-id",
        "archive",
        "decision-line-saying-archive",
        "not-synced-mark",
        "reply-covered",
        "reply-not-covered",
        "bom-and-half-width",
        "coordinator-reports",
        "commitment-and-addendum",
        "unmarked",
    ],
)
def test_patrol_lists_the_comments_missing_from_the_governance_body(
    patrol: Harness, comments: list[dict], body: str, listed: list[int]
) -> None:
    """#807 AC-1: each comment that should be in #1's body and is not, one row with its
    time, id and first line; then the last line says so and the exit is 12."""
    patrol.answer("gh_questions", _governance(*comments, body=body))
    result = _patrol(patrol)
    out = result.stdout
    assert f"#1 漏同步：{len(listed)} 則（最近 {len(comments)} 則留言裡" in out
    rows = _sync_lines(out)
    assert [int(r.split()[1]) for r in rows] == listed
    last = out.strip().splitlines()[-1]
    if listed:
        assert result.returncode == 12, out + result.stderr
        assert last == (
            f"#1 漏同步 {len(listed)} 則：照 docs/COORDINATOR.md「決策落地」"
            "補進 #1 本文的決策索引（patrol exit 12）"
        )
    else:
        assert result.returncode == 0, out + result.stderr
        assert "漏同步" not in last and "本文沒有的留言" not in out


def test_patrol_names_the_time_id_and_first_line_of_a_missing_comment(
    patrol: Harness,
) -> None:
    long = "決定：" + "很長的第一行" * 20 + "\n\n第二行不印"
    patrol.answer(
        "gh_questions",
        _governance(
            _c1(6900000021, long + MARK, at="10:00:00"),
            _c1(6900000020, "\n\n使用者：先派 #742", at="09:00:00"),
        ),
    )
    result = _patrol(patrol)
    assert result.returncode == 12, result.stdout + result.stderr
    rows = _sync_lines(result.stdout)
    assert rows[0] == "2026-10-25T09:00:00Z 6900000020 使用者：先派 #742"
    at, cid, first = rows[1].split(" ", 2)
    assert (at, cid) == ("2026-10-25T10:00:00Z", "6900000021")
    assert len(first) == 60 and first.endswith("…") and first.startswith("決定：很長")
    assert "第二行" not in result.stdout


def test_patrol_puts_the_handoff_after_a_missing_decision(patrol: Harness) -> None:
    """#807 AC-1: the handoff condition as well: exit 10, both printed."""
    _compacted(patrol, 2)
    patrol.answer("gh_questions", _governance(DECISION_1))
    result = _patrol(patrol)
    assert result.returncode == 10, result.stdout + result.stderr
    lines = result.stdout.strip().splitlines()
    assert lines[-1].startswith("已達換手條件")
    assert "#1 漏同步：1 則（最近 1 則留言裡，id 不在本文）" in lines
    assert _sync_lines(result.stdout) == [
        "2026-10-25T09:00:00Z 6900000001 決定：使用者 2026-10-25 在統籌 session 交代兩件事"
    ]
    assert not any("patrol exit 12" in ln for ln in lines)


def test_patrol_puts_the_vacancy_after_a_missing_decision(slotted: Harness) -> None:
    """#807: a free slot as well: exit 11, the missing comment printed before it."""
    answer = _slot_answer()
    answer["data"]["repository"]["issues"]["nodes"].append(_thread(1, DECISION_1))
    answer["data"]["repository"]["governance"] = {"body": "## 決策索引\n"}
    slotted.answer("gh_questions", answer)
    result = _patrol(slotted)
    assert result.returncode == 11, result.stdout + result.stderr
    lines = result.stdout.strip().splitlines()
    assert lines[-1] == "名額空缺 2 個，請派工：#33（patrol exit 11）"
    assert [r.split()[1] for r in _sync_lines(result.stdout)] == ["6900000001"]


def test_patrol_in_the_daily_window_ends_with_a_missing_decision(
    slotted: Harness,
) -> None:
    """The daily window prints the vacancy only; a missing decision still exits 12."""
    answer = _slot_answer()
    answer["data"]["repository"]["issues"]["nodes"].append(_thread(1, DECISION_1))
    answer["data"]["repository"]["governance"] = {"body": "## 決策索引\n"}
    slotted.answer("gh_questions", answer)
    at = int(datetime(2026, 10, 25, 14, 0, tzinfo=timezone.utc).timestamp())
    result = slotted.run(
        "patrol.sh",
        "--session-id",
        "sess-1",
        "--terminal",
        "term_coord",
        PATROL_NOW=str(at),
    )
    assert result.returncode == 12, result.stdout + result.stderr
    lines = result.stdout.strip().splitlines()
    assert "daily 時段不派新工，只印出" in lines[-2]
    assert lines[-1].endswith("（patrol exit 12）")


def test_patrol_with_a_handoff_marker_prints_a_missing_decision_only(
    patrol: Harness,
) -> None:
    (patrol.data / "logs" / "handoff-sess-1.json").write_text("{}", encoding="utf-8")
    patrol.answer("gh_questions", _governance(DECISION_1))
    result = _patrol(patrol)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.strip().splitlines()[-1] == "#1 漏同步 1 則（換手中，只印出）"


@pytest.mark.parametrize(
    ("size", "limit", "line"),
    [
        (14_336, None, None),
        (14_337, None, "#1 本文 14,337 位元組（14.0 KB），超過上限 14,336"),
        (41_752, None, "#1 本文 41,752 位元組（40.8 KB），超過上限 14,336"),
        (41_752, "51200", None),
        (12_000, "10240", "#1 本文 12,000 位元組（11.7 KB），超過上限 10,240"),
    ],
)
def test_patrol_says_when_the_governance_body_is_above_its_limit(
    patrol: Harness, size: int, limit: str | None, line: str | None
) -> None:
    """#807 AC-2: in UTF-8 bytes (a CJK character is 3), 14 KB or
    STOCK_GOVERNANCE_BODY_LIMIT; a hint in the header only, the exit code as before."""
    head = f"- 兩件事 [6900000001]({ISSUE1}6900000001)\n"
    pad = size - len(head.encode("utf-8"))
    body = head + "決" * (pad // 3) + "x" * (pad % 3)
    assert len(body.encode("utf-8")) == size
    patrol.answer("gh_questions", _governance(DECISION_1, body=body))
    env = {"STOCK_GOVERNANCE_BODY_LIMIT": limit} if limit else {}
    result = patrol.run(
        "patrol.sh", "--session-id", "sess-1", "--terminal", "term_coord", **env
    )
    assert result.returncode == 0, result.stdout + result.stderr
    lines = result.stdout.splitlines()
    sized = [ln for ln in lines if ln.startswith("#1 本文 ")]
    assert sized == ([line] if line else [])
    if line:
        # In the header: before the slots and the events.
        assert lines.index(line) < next(
            i for i, ln in enumerate(lines) if ln.startswith("未處理事件")
        )
    assert "#1 漏同步：0 則" in result.stdout


@pytest.mark.parametrize("limit", ["0", "14k", "-1"])
def test_patrol_refuses_a_bad_governance_body_limit(
    patrol: Harness, limit: str
) -> None:
    result = patrol.run(
        "patrol.sh",
        "--session-id",
        "sess-1",
        "--terminal",
        "term_coord",
        STOCK_GOVERNANCE_BODY_LIMIT=limit,
    )
    assert result.returncode == 64, result.stdout + result.stderr
    assert "STOCK_GOVERNANCE_BODY_LIMIT" in result.stderr


def test_patrol_names_the_archive_comment_it_took(patrol: Harness) -> None:
    body = f"歸檔：[6900000005]({ISSUE1}6900000005)（整理前的本文全文）\n"
    patrol.answer("gh_questions", _governance(DECISION_1, body=body))
    result = _patrol(patrol)
    assert result.returncode == 0, result.stdout + result.stderr
    assert (
        "#1 漏同步：0 則（最近 1 則留言裡，id 不在本文、也不早於歸檔留言 6900000005）"
        in result.stdout.splitlines()
    )


@pytest.mark.parametrize(
    ("how", "why"),
    [
        ("max-gh-0", "GitHub 沒讀到"),
        ("gh-fails", "GitHub 沒讀到"),
        ("graphql-error", "GitHub 沒讀到"),
        ("no-body", "沒讀到 #1 本文"),
        ("no-thread", "沒讀到 #1 的留言"),
        ("comments-null", "沒讀到 #1 的留言"),
        ("nodes-null", "沒讀到 #1 的留言"),
        ("two-archive-lines", "歸檔：開頭的行有 2 行"),
        ("archive-line-without-link", "歸檔行沒有 #1 留言連結"),
        ("archive-line-with-two-links", "歸檔行有 2 個 #1 留言連結"),
    ],
)
def test_patrol_does_not_take_an_unread_governance_issue_for_none_missing(
    patrol: Harness, how: str, why: str
) -> None:
    """#807 AC-3: GitHub not read, the answer without #1's body or comments, or an archive
    line that cannot be told (PR #810 review 6912088904): 未查完 with why, no row, the
    exit as before."""
    args = []
    answer = _governance(DECISION_1)
    thread = answer["data"]["repository"]["issues"]["nodes"][0]
    archive = f"歸檔：[6900000005]({ISSUE1}6900000005)\n"
    if how == "max-gh-0":
        args = ["--max-gh", "0"]
    elif how == "gh-fails":
        patrol.write("gh_questions_fails", "")
    elif how == "graphql-error":
        answer = {"errors": [{"message": "rate limited"}]}
    elif how == "no-body":
        answer = _threads([_thread(1, DECISION_1)])
    elif how == "no-thread":
        answer = _threads([_thread(401)], governance="x")
    elif how == "comments-null":
        thread["comments"] = None
    elif how == "nodes-null":
        thread["comments"]["nodes"] = None
    elif how == "two-archive-lines":
        answer = _governance(DECISION_1, body=archive + archive)
    elif how == "archive-line-without-link":
        answer = _governance(DECISION_1, body="歸檔：之後補\n")
    else:
        answer = _governance(
            DECISION_1, body=archive.rstrip() + f" [6900000006]({ISSUE1}6900000006)\n"
        )
    patrol.answer("gh_questions", answer)
    result = _patrol(patrol, *args)
    assert result.returncode == 0, result.stdout + result.stderr
    (line,) = [ln for ln in result.stdout.splitlines() if ln.startswith("#1 漏同步")]
    assert line == f"#1 漏同步：未查完（{why}）"
    assert _sync_lines(result.stdout) == []


def test_patrol_checks_the_governance_issue_when_slots_cannot_give_its_query(
    slotted: Harness,
) -> None:
    """The questions' own query carries #1's body as well (slots.py query failed)."""
    (slotted.ops / "slots.py").write_text("import sys\nsys.exit(1)\n", encoding="utf-8")
    slotted.answer("gh_questions", _governance(DECISION_1))
    result = _patrol(slotted)
    assert result.returncode == 12, result.stdout + result.stderr
    assert "名額：判定不了（slots.py query 失敗" in result.stdout
    assert [r.split()[1] for r in _sync_lines(result.stdout)] == ["6900000001"]
    (call,) = slotted.calls("gh")
    assert "governance:issue(number:1){body}" in call and "blockedBy" not in call


def test_patrol_checks_the_governance_issue_within_one_gh_call(
    patrol: Harness,
) -> None:
    """#807 AC-3: --max-gh 1 reads #1's body in the one call, and the body of no other
    thread is asked for."""
    patrol.answer("gh_questions", _governance(DECISION_1))
    result = _patrol(patrol, "--max-gh", "1")
    assert result.returncode == 12, result.stdout + result.stderr
    assert "gh 呼叫：1／上限 1" in result.stdout
    (call,) = patrol.calls("gh")
    assert call.count("governance:issue(number:1){body}") == 1
    assert (
        "issues(states:OPEN,first:100){totalCount nodes{number state comments" in call
    )


# --- #804: patrol.sh --overview ----------------------------------------------------------
# overview.py's page has its own tests (test_overview.py); these run patrol.sh: the page
# comes from the same GraphQL answer, the backfill is one more call only when a thread has
# more comments than it read (decision 6913246451), and the last lines stay last.


def _long_thread(number: int = 702, read: int = 100, total: int = 150) -> dict:
    comments = [
        _comment(
            n, f"回報：第 {n} 則", number, f"2026-10-25T09:{n // 60:02d}:{n % 60:02d}Z"
        )
        for n in range(total - read + 1, total + 1)
    ]
    thread = _thread(number, *comments)
    thread["comments"]["totalCount"] = total
    return thread


def test_patrol_without_overview_prints_no_page(slotted: Harness) -> None:
    result = _patrol(slotted)
    assert "=== 現況頁" not in result.stdout
    assert "gh 呼叫：1／上限 1" in result.stdout


def test_patrol_overview_reads_the_page_from_the_one_call(slotted: Harness) -> None:
    """#804 AC-1: no thread over a page: the page from the one call (gh calls 1 of 2),
    before the last lines, and the exit as without it."""
    result = _patrol(slotted, "--overview")
    assert result.returncode == 11, result.stdout + result.stderr
    out = result.stdout
    assert "gh 呼叫：1／上限 2" in out
    assert len(slotted.calls("gh")) == 1
    assert "=== 現況頁：索引（" in out and "=== 現況頁結束：" in out
    assert "## #10 " in out and "  名額：算：開發中（沒有 PR）" in out
    lines = out.strip().splitlines()
    assert lines[-1] == "名額空缺 2 個，請派工：#33（patrol exit 11）"
    assert out.index("=== 現況頁結束：") < out.index("其餘依手冊")


def test_patrol_overview_backfills_a_thread_over_a_page(slotted: Harness) -> None:
    """Decision 6913246451: one more call for the oldest totalCount-100, merged by url
    (the comment both answers hold is listed once)."""
    answer = _slot_answer()
    answer["data"]["repository"]["issues"]["nodes"].append(_long_thread())
    slotted.answer("gh_questions", answer)
    old = [
        _comment(
            n, f"回報：第 {n} 則", 702, f"2026-10-25T08:{n // 60:02d}:{n % 60:02d}Z"
        )
        for n in range(1, 52)
    ]
    slotted.answer(
        "gh_backfill", {"data": {"repository": {"t702": {"comments": {"nodes": old}}}}}
    )
    # The full section of #702 (decision 6914347432): every comment on a line; the
    # numbers after --overview are not taken for another option.
    result = _patrol(slotted, "--overview", "#702", "10", "--max-gh", "2")
    assert result.returncode == 11, result.stdout + result.stderr
    out = result.stdout
    assert "=== 現況頁：#702 #10 的完整段落" in out
    assert "gh 呼叫：2／上限 2" in out
    calls = slotted.calls("gh")
    assert len(calls) == 2 and "OverviewBackfill" in calls[1]
    assert "t702:issueOrPullRequest(number:702)" in calls[1] and "first:50" in calls[1]
    assert sum(" 51 回報：第 51 則" in ln for ln in out.splitlines()) == 1
    assert sum("回報：第 " in ln for ln in out.splitlines()) == 150
    assert "未查完：共 150 則" not in out


@pytest.mark.parametrize("how", ["max-gh-1", "fails"])
def test_patrol_overview_without_the_backfill_says_not_read(
    slotted: Harness, how: str
) -> None:
    """Decision 6913246451: at the --max-gh limit (or the call failing) the page says
    未查完 with the range missing, never taken as complete."""
    answer = _slot_answer()
    answer["data"]["repository"]["issues"]["nodes"].append(_long_thread())
    slotted.answer("gh_questions", answer)
    if how == "fails":
        slotted.write("gh_backfill_fails", "")
        result = _patrol(slotted, "--overview")
        assert (
            "  未查完：共 150 則，缺第 1～50 則（補查的 gh api graphql 失敗）"
            in result.stdout
        )
    else:
        result = _patrol(slotted, "--overview", "--max-gh", "1")
        assert len(slotted.calls("gh")) == 1
        assert (
            "  未查完：共 150 則，缺第 1～50 則（gh 呼叫已達上限 1，沒有補查）"
            in result.stdout
        )
    assert result.returncode == 11, result.stdout + result.stderr


def test_patrol_overview_without_github_prints_the_local_part(slotted: Harness) -> None:
    result = _patrol(slotted, "--overview", "--max-gh", "0")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "現況頁：未查完（GitHub 沒讀到），只印本機的部分" in result.stdout
    assert slotted.calls("gh") == []


# --- the host sweep (#941, sweep.sh) ----------------------------------------------------
# Every path lies under the sandbox: HOME, TEMP (Claude Code's scratchpads under TEMP/claude,
# trivy-* in TEMP) and the data directory are Harness stand-ins, Docker is the fake.

DAY = 86400


def _age(path: Path, days: float) -> None:
    """Set PATH and everything in it (links themselves, not their targets) DAYS old."""
    when = time.time() - days * DAY
    for top, dirs, files in os.walk(path, topdown=False):
        for name in dirs + files:
            os.utime(Path(top) / name, (when, when), follow_symlinks=False)
    os.utime(path, (when, when), follow_symlinks=False)


def _issue(h: Harness, n: int, state: str) -> None:
    h.answer(f"gh_issue_{n}", {"number": n, "state": state})


def _sweep(
    h: Harness, *args: str, **env: str
) -> tuple[subprocess.CompletedProcess, dict]:
    env.setdefault("CLAUDE_CODE_SESSION_ID", S_SELF)
    result = h.run("sweep.sh", *args, **env)
    assert result.returncode == 0, result.stdout + result.stderr
    return result, _json_line(result)


@pytest.fixture
def swept(h: Harness) -> Harness:
    """t100 closed, no worktree: its things go. t200 closed but its worktree is open, t300
    open, t400's state cannot be read: theirs stay. t500 is closed and holds a .git (a
    checkout), t600 is closed and is the data directory: refused. Production and research
    volumes, base images and the release images are named for no task."""
    for n in (100, 200, 300, 400, 500, 600):
        d = h.home / f"t{n}"
        (d / "b1").mkdir(parents=True)
        (d / "b1" / "x.txt").write_text("x", encoding="utf-8")
    (h.home / "t500" / ".git").mkdir()
    for name in ("stock-lab-data", "stock-lab-release", "t12x", "evidence"):
        (h.home / name).mkdir()
        (h.home / name / "keep.txt").write_text("k", encoding="utf-8")
    (h.home / "stock-lab-release" / ".git").mkdir()
    for n, state in (
        (100, "closed"),
        (200, "closed"),
        (300, "open"),
        (500, "closed"),
        (600, "closed"),
    ):
        _issue(h, n, state)
    h.write(
        "git_worktrees.txt",
        f"worktree {h.repo.as_posix()}\nHEAD {SHA}\nbranch refs/heads/master\n\n"
        f"worktree {(h.root / 'wt' / 'task-200-x').as_posix()}\nHEAD {SHA}\n"
        "branch refs/heads/task/200-x\n\n",
    )
    _set_docker(
        h,
        containers=[
            (
                "t100-a-backend-1",
                "exited",
                "t100-a-backend",
                "t100-a_stock-data",
                "t100-a_default",
            ),
            ("t300-a-backend-1", "exited", "t300-a-backend", "", "t300-a_default"),
            *PROD,
        ],
        images=[
            "t100-a-backend:latest",
            "stock-lab-backend:t100",
            "t300-a-backend:latest",
            "stock-lab-backend:v1.2.76",
            "stock-lab-web:v1.2.76",
            "python:3.12-slim",
            "<none>:<none>",
        ],
        volumes=[
            "t100-a_stock-data",
            "t200_stock-data",
            "t400_cache",
            "stock-lab_stock-data",
            "stock-lab-research",
        ],
        networks=["bridge", "t100-a_default", "t300-a_default", "stock-lab_default"],
    )
    return h


def test_sweep_removes_only_what_closed_tasks_without_a_worktree_left(
    swept: Harness,
) -> None:
    """AC-3 (#941): t100's directory and Docker resources go; t200 (worktree), t300 (open),
    t400 (unreadable) stay; t500 (a .git inside) and t600 (the data directory) are refused;
    the production and research volumes, the release checkout, stock-lab-data, evidence and
    names that are not t<digits> are not touched."""
    home = swept.home
    # The data directory has its logs/ (no commitments file: no commitment).
    (home / "t600" / "logs").mkdir()
    result, line = _sweep(swept, STOCK_DATA_DIR=(home / "t600").as_posix())
    steps = line["steps"]
    assert line["error"] is None
    assert f"sweep_removed:dir:{(home / 't100').as_posix()}" in steps
    assert not (home / "t100").exists()
    assert f"sweep_kept:dir:{(home / 't200').as_posix()}:worktree" in steps
    assert f"sweep_kept:dir:{(home / 't300').as_posix()}:open" in steps
    assert f"sweep_kept:dir:{(home / 't400').as_posix()}:issue_unreadable" in steps
    refused = [s for s in steps if s.startswith("sweep_skipped:dir:")]
    assert [s.split(":")[2].rsplit("/", 1)[1] for s in refused] == ["t500", "t600"]
    for n in (200, 300, 400, 500, 600):
        assert (home / f"t{n}" / "b1" / "x.txt").is_file(), n
    for name in ("stock-lab-data", "stock-lab-release", "t12x", "evidence"):
        assert (home / name / "keep.txt").is_file(), name
    assert [s for s in steps if s.startswith("docker_removed:")] == [
        "docker_removed:container:t100-a-backend-1",
        "docker_removed:image:t100-a-backend:latest",
        "docker_removed:image:stock-lab-backend:t100",
        "docker_removed:volume:t100-a_stock-data",
        "docker_removed:network:t100-a_default",
    ]
    assert "sweep_kept:docker:200:worktree" in steps
    assert "sweep_kept:docker:300:open" in steps
    assert "sweep_kept:docker:400:issue_unreadable" in steps
    assert _docker_left(swept, "volumes") == [
        "t200_stock-data",
        "t400_cache",
        "stock-lab_stock-data",
        "stock-lab-research",
    ]
    assert _docker_left(swept, "images") == [
        "t300-a-backend:latest",
        "stock-lab-backend:v1.2.76",
        "stock-lab-web:v1.2.76",
        "python:3.12-slim",
        "<none>:<none>",
    ]
    assert _docker_left(swept, "containers") == ["t300-a-backend-1"] + _docker_names(
        PROD
    )
    # t200 has resources and a worktree: a Docker task in progress, so no prune.
    assert steps[-1] == "docker_prune_skipped:other_docker_tasks:200"
    # One state read per Issue, for the directory and the Docker resources alike.
    assert sorted(c.split("/")[-1] for c in swept.calls("gh")) == [
        "100",
        "300",
        "400",
        "500",
        "600",
    ]
    assert not [
        c for c in swept.calls("docker") if "volume prune" in c or "system" in c
    ]


def test_sweep_prunes_while_only_production_runs(swept: Harness) -> None:
    """AC-1/AC-3 (#941): with no task's Docker work left and only production running, the
    sweep ends with the prune; --no-prune (close_task.sh's) leaves it out."""
    swept.write(
        "git_worktrees.txt", f"worktree {swept.repo.as_posix()}\nHEAD {SHA}\n\n"
    )
    _issue(swept, 400, "closed")
    _issue(swept, 200, "closed")
    _issue(swept, 300, "closed")
    _, line = _sweep(swept, "--no-prune")
    assert line["steps"][-1] == "docker_prune_skipped:not_requested"
    assert not [c for c in swept.calls("docker") if "prune" in c]
    _, line = _sweep(swept)
    assert line["steps"][-2:] == ["docker_pruned:images", "docker_pruned:build_cache"]
    assert _docker_left(swept, "volumes") == [
        "stock-lab_stock-data",
        "stock-lab-research",
    ]


def _scratch_dirs(h: Harness) -> dict[str, Path]:
    claude = h.temp / "claude"
    dirs = {
        "old": claude / "hash-a" / S_ENG,
        "recent": claude / "hash-a" / S_HANDOVER,
        "own": claude / "-Users-me-stock-lab" / S_SELF,
        "touched": claude / "-Users-me-stock-lab" / S_OTHER,
        "not-uuid": claude / "hash-a" / "notes",
    }
    for d in dirs.values():
        (d / "scratchpad").mkdir(parents=True)
        (d / "scratchpad" / "a.txt").write_text("a", encoding="utf-8")
    for name in ("old", "own", "touched", "not-uuid"):
        _age(dirs[name], 8)
    # A file written yesterday keeps a session whose directories are older.
    os.utime(dirs["touched"] / "scratchpad" / "a.txt", (time.time() - DAY,) * 2)
    _age(dirs["recent"], 6)
    return dirs


def test_sweep_removes_scratchpads_untouched_for_seven_days_but_its_own(
    h: Harness,
) -> None:
    """AC-3 (#941): a session directory with nothing changed for 7 days goes; one changed
    within them (the directory or a file in it), this session's own, and a directory whose
    name is no session id stay."""
    dirs = _scratch_dirs(h)
    _, line = _sweep(h)
    steps = line["steps"]
    assert f"scratchpad_removed:{dirs['old'].as_posix()}" in steps
    assert f"scratchpad_skipped:own_session:{dirs['own'].as_posix()}" in steps
    assert "scratchpad_recent:2" in steps
    assert not dirs["old"].exists()
    for name in ("recent", "own", "touched", "not-uuid"):
        assert (dirs[name] / "scratchpad" / "a.txt").is_file(), name


def test_sweep_without_its_own_session_id_deletes_no_scratchpad(h: Harness) -> None:
    """AC-3 (#941): outside Claude Code (no CLAUDE_CODE_SESSION_ID) its own directory cannot
    be told apart, so none is deleted."""
    dirs = _scratch_dirs(h)
    _, line = _sweep(h, CLAUDE_CODE_SESSION_ID="")
    assert "scratchpad_skipped:no_own_session_id" in line["steps"]
    assert all(d.exists() for d in dirs.values())


def test_sweep_does_not_follow_a_scratchpad_that_is_a_link(h: Harness) -> None:
    """AC-3 (#941): an old session directory that is a link is unlinked; what it points to
    (here a stand-in for the data directory) stays."""
    target = h.data / "keep"
    target.mkdir(parents=True)
    (target / "k.txt").write_text("k", encoding="utf-8")
    link = h.temp / "claude" / "hash-a" / S_ENG
    link.parent.mkdir(parents=True)
    _link(target, link)
    _age(link, 8)
    _, line = _sweep(h)
    assert f"scratchpad_removed:{link.as_posix()}" in line["steps"]
    assert not link.exists() and not link.is_symlink()
    assert (target / "k.txt").is_file()


def test_sweep_removes_trivy_temp_dirs_older_than_a_day(h: Harness) -> None:
    """AC-3 (#941): docker scout's trivy-* in TEMP go after a day untouched; a newer one and
    other names in TEMP stay."""
    for name in ("trivy-old", "trivy-new", "other-old"):
        (h.temp / name / "db").mkdir(parents=True)
        (h.temp / name / "db" / "f").write_text("f", encoding="utf-8")
    (h.temp / "trivy-file").write_text("f", encoding="utf-8")
    for name in ("trivy-old", "other-old", "trivy-file"):
        _age(h.temp / name, 2)
    _, line = _sweep(h)
    steps = line["steps"]
    assert f"trivy_removed:{(h.temp / 'trivy-old').as_posix()}" in steps
    assert f"trivy_removed:{(h.temp / 'trivy-file').as_posix()}" in steps
    assert f"trivy_recent:{(h.temp / 'trivy-new').as_posix()}" in steps
    assert not (h.temp / "trivy-old").exists()
    assert (h.temp / "trivy-new" / "db" / "f").is_file()
    assert (h.temp / "other-old" / "db" / "f").is_file()


def test_sweep_without_docker_still_sweeps_the_directories(h: Harness) -> None:
    """#941: no docker answers: one docker_skipped step, no prune, the rest goes on."""
    (h.home / "t100").mkdir()
    _issue(h, 100, "closed")
    h.write("docker_down", "")
    _, line = _sweep(h)
    assert "docker_skipped:daemon_unreachable" in line["steps"]
    assert not (h.home / "t100").exists()
    assert not [c for c in h.calls("docker") if "prune" in c]


def _promise(h: Harness, cid: str, issue: int, text: str) -> None:
    """Append a commitment (commit.sh add's record) to the sandbox commitments file."""
    record = {
        "type": "add",
        "id": cid,
        "issue": issue,
        "due": None,
        "text": text,
        "url": f"https://github.com/YiCheng0608/stock-lab/issues/{issue}#issuecomment-1",
        "at": "2026-11-20T00:00:00Z",
        "session_id": None,
    }
    with (h.data / "logs" / "commitments.jsonl").open("a", encoding="utf-8") as out:
        out.write(json.dumps(record, ensure_ascii=False) + "\n")


def _promise_kept(h: Harness, cid: str) -> None:
    with (h.data / "logs" / "commitments.jsonl").open("a", encoding="utf-8") as out:
        out.write(
            json.dumps({"type": "done", "id": cid, "at": "x", "url": None}) + "\n"
        )


@pytest.fixture
def held(h: Harness) -> Harness:
    """t100 and t700 closed, no worktree: t700 is a commitment's Issue, t100's research
    volume is named in another commitment's text (#776's task-776_research for #790)."""
    for n in (100, 700):
        (h.home / f"t{n}" / "b1").mkdir(parents=True)
        _issue(h, n, "closed")
    _set_docker(h, volumes=["task-100_research", "t700_stock-data"])
    _promise(h, "c1", 700, "結案時先不清 ~/t700，留給下一張用")
    _promise(h, "c2", 790, "volume `task-100_research` 留給 #790 當副本來源")
    return h


def test_sweep_keeps_what_a_commitment_not_kept_yet_holds(held: Harness) -> None:
    """PR #942 review M1: a commitment not kept yet holds its Issue's things and those of
    the t<n>/task-<n> its text names; once kept (commit.sh done) they go."""
    _, line = _sweep(held)
    steps = line["steps"]
    for n in (100, 700):
        assert f"sweep_kept:dir:{(held.home / f't{n}').as_posix()}:commitment" in steps
        assert f"sweep_kept:docker:{n}:commitment" in steps
        assert (held.home / f"t{n}" / "b1").is_dir()
    assert _docker_left(held, "volumes") == ["task-100_research", "t700_stock-data"]
    # A commitment holds without reading the Issue.
    assert held.calls("gh") == []
    _promise_kept(held, "c1")
    _promise_kept(held, "c2")
    _, line = _sweep(held)
    for n in (100, 700):
        assert f"sweep_removed:dir:{(held.home / f't{n}').as_posix()}" in line["steps"]
        assert not (held.home / f"t{n}").exists()
    assert _docker_left(held, "volumes") == []


def test_sweep_keeps_the_dir_a_commitment_names_whatever_the_prefixes(
    held: Harness,
) -> None:
    """PR #1506 review: ~/t<n> is dispatch.sh's name, not a task_prefixes one; with prefixes
    that leave t out, a commitment of another Issue naming t<n> still holds n, and its
    directory stays."""
    _docker_settings(held, {"task_prefixes": ["task-"]})
    _promise(held, "c3", 1456, "結案先不清 ~/t100，留給 #1456 對照")
    _, line = _sweep(held)
    steps = line["steps"]
    assert f"sweep_kept:dir:{(held.home / 't100').as_posix()}:commitment" in steps
    assert (held.home / "t100" / "b1").is_dir()
    # task-100_research is a resource of task 100 under ["task-"]; held too.
    assert "sweep_kept:docker:100:commitment" in steps
    assert _docker_left(held, "volumes") == ["task-100_research", "t700_stock-data"]


@pytest.mark.parametrize("how", ["bad-line", "no-logs", "no-data-dir"])
def test_sweep_keeps_every_task_when_the_commitments_cannot_be_read(
    held: Harness, how: str
) -> None:
    """PR #942 review M1: a commitments file with a line that cannot be read, a data
    directory without logs/, or no data directory: one commitments_unreadable step, and
    nothing of any task goes (it may be the line that holds it)."""
    env = {}
    if how == "bad-line":
        with (held.data / "logs" / "commitments.jsonl").open("a") as out:
            out.write("{not json\n")
    elif how == "no-logs":
        env["STOCK_DATA_DIR"] = (held.root / "data-elsewhere").as_posix()
        (held.root / "data-elsewhere").mkdir()
    else:
        env["STOCK_DATA_DIR"] = (held.root / "no-such-data").as_posix()
    _issue(held, 300, "closed")
    (held.home / "t300").mkdir()
    _, line = _sweep(held, **env)
    steps = line["steps"]
    assert "sweep_skipped:commitments_unreadable" in steps
    for n in (100, 300, 700):
        assert (
            f"sweep_kept:dir:{(held.home / f't{n}').as_posix()}:commitments_unreadable"
            in steps
        )
        assert (held.home / f"t{n}").is_dir()
    assert "sweep_kept:docker:100:commitments_unreadable" in steps
    assert _docker_left(held, "volumes") == ["task-100_research", "t700_stock-data"]


# --- evidence/<n>/ packed into <n>.tar.zst (#1440) ---------------------------------------
# The fake zstd stores the tar stream as it is (-dc gives it back), so the archive is read
# with tar alone; <fake>/zstd_fail makes it fail, <fake>/zstd_tamper changes "original" to
# "tampered" in what it stores, <fake>/zstd_sleep makes it hang. test_sweep_packs_with_the_real_zstd uses the real one.
FAKE_ZSTD = r"""#!/usr/bin/env bash
d="$FAKE_DIR"
printf '%s\n' "$*" >>"$d/zstd_calls.log"
[ -f "$d/zstd_fail" ] && exit 1
# <fake>/zstd_sleep: the packing zstd writes a little, then waits to be killed.
if [ -f "$d/zstd_sleep" ] && [ "$1" != -dc ]; then
  printf 'part' >"${@: -1}"
  # Renamed into place: the test polls for zstd.pid and must never read it empty.
  echo "$$" >"$d/zstd.pid.tmp"
  mv "$d/zstd.pid.tmp" "$d/zstd.pid"
  exec sleep 60
fi
[ "$1" = -dc ] && exec cat "$2"
out="${@: -1}"
if [ -f "$d/zstd_tamper" ]; then
  "$STOCK_PYTHON" -c 'import sys; sys.stdout.buffer.write(sys.stdin.buffer.read().replace(b"original", b"tampered"))' >"$out"
else
  cat >"$out"
fi
"""


def _closed(h: Harness, n: int, days: float) -> None:
    when = datetime.fromtimestamp(time.time() - days * DAY, tz=timezone.utc)
    h.answer(
        f"gh_issue_{n}",
        {
            "number": n,
            "state": "closed",
            "closed_at": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
        },
    )


def _evidence_tree(path: Path) -> dict[str, tuple]:
    out = {}
    for p in sorted(path.rglob("*")):
        rel = p.relative_to(path).as_posix()
        if p.is_symlink():
            out[rel] = ("link", os.readlink(p))
        elif p.is_dir():
            out[rel] = ("dir",)
        else:
            out[rel] = ("file", p.read_bytes())
    return out


def _evidence_dir(h: Harness, n: int, days: float) -> Path:
    d = h.data / "evidence" / str(n)
    (d / "raw" / "deep").mkdir(parents=True)
    (d / "empty").mkdir()
    (d / "summary.md").write_text(f"# {n} original\n中文\n", encoding="utf-8")
    (d / "raw" / "deep" / "page.bin").write_bytes(bytes(range(256)) * 40)
    (d / "SHA256SUMS").write_text("x  summary.md\n", encoding="utf-8")
    (d / "latest").symlink_to("summary.md")
    _age(d, days)
    return d


def _unpacked(h: Harness, archive: Path) -> dict[str, tuple]:
    """The archive through the fake zstd (a plain tar), unpacked into the sandbox."""
    out = h.root / f"unpacked-{archive.name}"
    out.mkdir()
    subprocess.run(["tar", "-xf", str(archive), "-C", str(out)], check=True)
    (top,) = out.iterdir()
    return _evidence_tree(top)


@pytest.fixture
def evidence(h: Harness) -> Harness:
    """evidence/: 100 closed 40 days ago, untouched for 40 days: packed. 101 closed 10 days
    ago, 102 changed 5 days ago: recent. 300 open, 700 held by a commitment naming
    evidence/700, 800 with a worktree: kept. notes/ is no Issue."""
    (h.bin / "zstd").write_text(FAKE_ZSTD, encoding="utf-8", newline="\n")
    (h.bin / "zstd").chmod(0o755)
    for n, days in ((100, 40), (101, 40), (102, 5), (300, 40), (700, 40), (800, 40)):
        _evidence_dir(h, n, days)
    (h.data / "evidence" / "notes").mkdir()
    # A leading zero is no Issue number (#1440 review): left alone, its Issue not read.
    (h.data / "evidence" / "100").rename(h.data / "evidence" / "0100")
    _evidence_dir(h, 100, 40)
    for n in (100, 700, 800):
        _closed(h, n, 40)
    _closed(h, 101, 10)
    _issue(h, 300, "open")
    _promise(h, "c1", 1, "#700 的答案在 evidence/700/summary.md，下週再讀一次")
    h.write(
        "git_worktrees.txt",
        f"worktree {h.repo.as_posix()}\nHEAD {SHA}\nbranch refs/heads/master\n\n"
        f"worktree {(h.root / 'wt' / 'task-800-x').as_posix()}\nHEAD {SHA}\n"
        "branch refs/heads/task/800-x\n\n",
    )
    return h


def test_sweep_packs_the_evidence_of_tasks_closed_30_days_ago(
    evidence: Harness,
) -> None:
    """AC-4 (#1440): evidence/100/ (closed 40 days ago) becomes 100.tar.zst holding the same
    entries, the directory gone; closed 10 days ago, changed 5 days ago, open, held by a
    commitment and with a worktree stay as they were. A run again packs nothing twice."""
    root = evidence.data / "evidence"
    trees = {n: _evidence_tree(root / str(n)) for n in (100, 101, 102, 300, 700, 800)}
    _, line = _sweep(evidence, "--no-prune")
    steps = line["steps"]
    archive = root / "100.tar.zst"
    assert f"evidence_packed:100:{archive.stat().st_size}" in steps
    assert not (root / "100").exists()
    assert _unpacked(evidence, archive) == trees[100]
    assert "evidence_kept:300:open" in steps
    assert "evidence_kept:700:commitment" in steps
    assert "evidence_kept:800:worktree" in steps
    assert "evidence_recent:2" in steps
    for n in (101, 102, 300, 700, 800):
        assert _evidence_tree(root / str(n)) == trees[n], n
        assert not (root / f"{n}.tar.zst").exists()
    assert sorted(p.name for p in root.iterdir()) == sorted(
        ["0100", "100.tar.zst", "101", "102", "300", "700", "800", "notes"]
    )
    assert not [s for s in steps if ":0100" in s]
    # 102 changed within 30 days: its Issue is not read.
    assert not [c for c in evidence.calls("gh") if c.endswith(("/issues/102", "/0100"))]
    packed = archive.read_bytes()
    zstd_calls = evidence.calls("zstd")
    _, line = _sweep(evidence, "--no-prune")
    assert not [s for s in line["steps"] if s.startswith("evidence_packed:")]
    assert archive.read_bytes() == packed
    assert evidence.calls("zstd") == zstd_calls


@pytest.mark.parametrize(
    "how, reason",
    [("zstd_fail", "pack_failed"), ("zstd_tamper", "unpack_mismatch")],
)
def test_sweep_keeps_the_evidence_when_packing_fails(
    evidence: Harness, how: str, reason: str
) -> None:
    """AC-4 (#1440): zstd failing, or an archive that unpacks to other bytes, keeps
    evidence/100/ as it was, leaves no archive or temporary file, and names 100."""
    root = evidence.data / "evidence"
    before = _evidence_tree(root / "100")
    evidence.write(how, "")
    _, line = _sweep(evidence, "--no-prune")
    assert f"evidence_failed:100:{reason}" in line["steps"]
    assert _evidence_tree(root / "100") == before
    assert sorted(p.name for p in root.iterdir()) == sorted(
        [".100.pack_failed", "0100", "100", "101", "102", "300", "700", "800", "notes"]
    )
    assert not list(evidence.temp.glob("evidence-*"))
    # #1440 review: the next sweep leaves it alone, without zstd, until something in
    # it is newer than the stamp.
    calls = evidence.calls("zstd")
    _, line = _sweep(evidence, "--no-prune")
    assert "evidence_kept:100:failed_before" in line["steps"]
    assert evidence.calls("zstd") == calls
    stamp = root / ".100.pack_failed"
    os.utime(stamp, (time.time() - 50 * DAY,) * 2)
    newer = root / "100" / "added.txt"
    newer.write_text("added", encoding="utf-8")
    _age(root / "100", 45)  # newer than the stamp, yet untouched for 30 days
    _, line = _sweep(evidence, "--no-prune")
    assert f"evidence_failed:100:{reason}" in line["steps"]
    assert len(evidence.calls("zstd")) > len(calls)


def test_sweep_never_packs_an_evidence_directory_with_a_keep_file(
    evidence: Harness,
) -> None:
    """#1440 review: <n>/.keep (a long-lived input, such as evidence/1100/ for filings
    fetch) keeps <n>/ for good, without reading the Issue."""
    root = evidence.data / "evidence"
    (root / "100" / ".keep").write_text("", encoding="utf-8")
    _age(root / "100", 40)
    _, line = _sweep(evidence, "--no-prune")
    assert "evidence_kept:100:keep" in line["steps"]
    assert (root / "100" / "summary.md").is_file()
    assert not (root / "100.tar.zst").exists()
    assert not [c for c in evidence.calls("gh") if c.endswith("/issues/100")]


def test_sweep_cleans_what_a_killed_pack_left_a_day_ago(evidence: Harness) -> None:
    """#1440 review: a pack killed with SIGKILL leaves evidence/.<n>.*.tar.zst.partial and
    $TMPDIR/evidence-<n>-*; a day later the next sweep removes them, newer ones stay."""
    root = evidence.data / "evidence"
    old_partial = root / ".900.abc.tar.zst.partial"
    new_partial = root / ".901.def.tar.zst.partial"
    old_tmp = evidence.temp / "evidence-900-xyz"
    new_tmp = evidence.temp / "evidence-901-xyz"
    for f in (old_partial, new_partial):
        f.write_bytes(b"part")
    for d in (old_tmp, new_tmp):
        (d / "900" / "ro").mkdir(parents=True)
        (d / "900" / "ro" / "a.txt").write_text("a", encoding="utf-8")
        (d / "900" / "ro").chmod(0o500)
    _age(old_tmp, 2)
    os.utime(old_partial, (time.time() - 2 * DAY,) * 2)
    _, line = _sweep(evidence, "--no-prune")
    steps = line["steps"]
    assert f"evidence_cleaned:{old_partial.as_posix()}" in steps
    assert f"evidence_cleaned:{old_tmp.as_posix()}" in steps
    assert not old_partial.exists() and not old_tmp.exists()
    assert new_partial.exists() and new_tmp.exists()
    (new_tmp / "900" / "ro").chmod(0o700)


def test_a_pack_ended_by_sigterm_leaves_nothing_behind(evidence: Harness) -> None:
    """#1440 review: SIGTERM while zstd writes: zstd is killed, the temporary archive and
    unpack directory go, <n>/ stays, a failure is printed and stamped."""
    root = evidence.data / "evidence"
    before = _evidence_tree(root / "100")
    evidence.write("zstd_sleep", "")
    env = {
        **os.environ,
        "PATH": f"{evidence.bin}{os.pathsep}{os.environ.get('PATH', '')}",
        "FAKE_DIR": evidence.fake.as_posix(),
        "TMPDIR": evidence.temp.as_posix(),
        "STOCK_PYTHON": sys.executable,
    }
    closed = datetime.fromtimestamp(time.time() - 40 * DAY, tz=timezone.utc).isoformat()
    process = subprocess.Popen(
        [
            sys.executable,
            str(evidence.ops / "evidence_pack.py"),
            "pack",
            str(root),
            "100",
        ]
        + ["--closed-at", closed],
        env=env,
        stdout=subprocess.PIPE,
        text=True,
    )
    pid_file = evidence.fake / "zstd.pid"
    deadline = time.monotonic() + 30
    while not pid_file.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert pid_file.exists(), "zstd never started"
    zstd_pid = int(pid_file.read_text().strip())
    process.terminate()
    out, _ = process.communicate(timeout=30)
    assert out.strip() == "evidence_failed:100:interrupted:SIGTERM"
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        try:
            os.kill(zstd_pid, 0)
        except ProcessLookupError:
            break
        time.sleep(0.05)
    else:
        raise AssertionError("zstd still runs")
    assert _evidence_tree(root / "100") == before
    assert not list(root.glob(".100.*partial"))
    assert (root / ".100.pack_failed").is_file()
    assert not list(evidence.temp.glob("evidence-*"))


def test_sweep_keeps_the_evidence_next_to_an_archive(evidence: Harness) -> None:
    """#1440: an evidence/100.tar.zst already there (a delete that failed before) keeps
    evidence/100/ and the archive as they are."""
    root = evidence.data / "evidence"
    (root / "100.tar.zst").write_bytes(b"older")
    _, line = _sweep(evidence, "--no-prune")
    assert "evidence_kept:100:archive_exists" in line["steps"]
    assert (root / "100" / "summary.md").is_file()
    assert (root / "100.tar.zst").read_bytes() == b"older"


@pytest.mark.skipif(shutil.which("zstd") is None, reason="no zstd on PATH")
def test_sweep_packs_with_the_real_zstd(evidence: Harness) -> None:
    """#1440: the real zstd; the archive unpacks with the command docs/ops/LOCAL.md gives."""
    (evidence.bin / "zstd").unlink()
    root = evidence.data / "evidence"
    before = _evidence_tree(root / "100")
    _, line = _sweep(evidence, "--no-prune")
    archive = root / "100.tar.zst"
    assert f"evidence_packed:100:{archive.stat().st_size}" in line["steps"]
    out = evidence.root / "real"
    out.mkdir()
    subprocess.run(
        f'zstd -dc "{archive}" | tar -xf - -C "{out}"', shell=True, check=True
    )
    assert _evidence_tree(out / "100") == before


@pytest.mark.parametrize("how", ["fails", "empty", "other-checkout"])
def test_sweep_deletes_nothing_of_a_task_without_a_worktree_list(
    held: Harness, how: str
) -> None:
    """PR #942 review M2: git worktree list failing, answering nothing, or not listing this
    checkout (it was not read) keeps every task's directory and Docker resources."""
    _promise_kept(held, "c1")
    _promise_kept(held, "c2")
    if how == "fails":
        held.write("git_worktree_fails", "")
    elif how == "empty":
        held.write("git_worktrees.txt", "")
    else:
        held.write(
            "git_worktrees.txt",
            f"worktree {(held.root / 'elsewhere').as_posix()}\nHEAD {SHA}\n\n",
        )
    _, line = _sweep(held)
    steps = line["steps"]
    assert "sweep_skipped:worktrees_unreadable" in steps
    for n in (100, 700):
        assert (
            f"sweep_kept:dir:{(held.home / f't{n}').as_posix()}:worktrees_unreadable"
            in steps
        )
        assert f"sweep_kept:docker:{n}:worktrees_unreadable" in steps
        assert (held.home / f"t{n}" / "b1").is_dir()
    assert _docker_left(held, "volumes") == ["task-100_research", "t700_stock-data"]
    assert steps[-1] == "docker_prune_skipped:worktrees_unreadable"
    assert not [c for c in held.calls("docker") if re.search(r"\brmi?\b|prune", c)]


def test_sweep_refuses_to_run_from_the_release_checkout(held: Harness) -> None:
    """PR #942 review S3: the release checkout sees no task worktree, so a sweep from it
    refuses (exit 2, error set) and deletes nothing, as deploy.sh does."""
    _promise_kept(held, "c1")
    _promise_kept(held, "c2")
    result = held.run(
        "sweep.sh",
        STOCK_RELEASE_DIR=held.repo.as_posix(),
        CLAUDE_CODE_SESSION_ID=S_SELF,
    )
    assert result.returncode == 2, result.stdout + result.stderr
    line = _json_line(result)
    assert line["steps"] == [] and "發佈 checkout" in line["error"]
    assert (held.home / "t100").is_dir()
    assert held.calls("docker") == []


def test_close_task_keeps_the_closed_tasks_dir_a_commitment_holds(
    close: Harness,
) -> None:
    """PR #942 review M1: the coordinator keeps ~/t<issue> by a commitment and no
    --extra-dir; the sweep in the same close_task.sh run (Issue closed, worktree gone)
    keeps it."""
    (close.home / "t282" / "b1").mkdir(parents=True)
    _issue(close, 282, "closed")
    _promise(close, "c1", 282, "結案先不清 ~/t282")
    # What git lists once the close removed the task's worktree.
    close.write(
        "git_worktrees.txt",
        f"worktree {close.repo.as_posix()}\nHEAD {SHA}\n\n"
        f"worktree {close.other.as_posix()}\nHEAD {SHA}\n"
        "branch refs/heads/task/253-other\n\n",
    )
    result = close.close_task(STOCK_SWEEP="on", CLAUDE_CODE_SESSION_ID=S_SELF)
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _json_line(result)["steps"]
    assert (
        f"sweep:sweep_kept:dir:{(close.home / 't282').as_posix()}:commitment" in steps
    )
    assert (close.home / "t282" / "b1").is_dir()


def test_close_task_runs_the_sweep_after_its_own_cleanup(close: Harness) -> None:
    """#941: after a close, the sweep's steps follow the task's own as sweep:<step>; it runs
    with --no-prune (the close pruned), and a dry run does not sweep."""
    (close.home / "t100").mkdir()
    _issue(close, 100, "closed")
    result = close.close_task(
        close.extra, STOCK_SWEEP="on", CLAUDE_CODE_SESSION_ID=S_SELF
    )
    assert result.returncode == 0, result.stdout + result.stderr
    steps = _json_line(result)["steps"]
    first = next(i for i, s in enumerate(steps) if s.startswith("sweep:"))
    assert steps.index("docker_prune_skipped:no_task_resources") < first
    assert f"sweep:sweep_removed:dir:{(close.home / 't100').as_posix()}" in steps
    assert "sweep:docker_prune_skipped:not_requested" in steps
    assert not (close.home / "t100").exists()
    (close.home / "t100").mkdir()
    close.write("branches.txt", "master\ntask/282-dryrun\n")
    close.wt.mkdir(parents=True, exist_ok=True)
    result = close.run(
        "close_task.sh",
        "282",
        "--no-board",
        STOCK_SWEEP="on",
        CLAUDE_CODE_SESSION_ID=S_SELF,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "sweep_skipped:no_board" in _json_line(result)["steps"]
    assert (close.home / "t100").is_dir()


@pytest.mark.parametrize("how", ["exit", "no-json"])
def test_close_task_goes_on_when_the_sweep_fails(close: Harness, how: str) -> None:
    """#941: a sweep that fails or prints no JSON is one sweep_failed step; the close is
    done (exit 0, board 完成)."""
    body = "echo boom >&2; exit 3\n" if how == "exit" else "echo not json\n"
    (close.ops / "sweep.sh").write_text(body, encoding="utf-8", newline="\n")
    result = close.close_task(close.extra, STOCK_SWEEP="on")
    assert result.returncode == 0, result.stdout + result.stderr
    line = _json_line(result)
    assert ("sweep_failed:3" if how == "exit" else "sweep_failed:0") in line["steps"]
    assert line["board"] == "完成"


@pytest.mark.parametrize("catalog", [True, False])
def test_codex_dispatch(dispatch: Harness, catalog: bool) -> None:
    """#1738: the family's newest slug by the catalog's priority; no catalog, no --model."""
    worker = dispatch.repo / "backend" / "worker"
    worker.mkdir(parents=True)
    shutil.copyfile(
        ROOT / "backend/worker/agent_provider.py", worker / "agent_provider.py"
    )
    if catalog:
        codex = dispatch.home / ".codex"
        codex.mkdir(exist_ok=True)
        models = [
            {"slug": "gpt-7-sol", "priority": 1},
            {"slug": "gpt-6-astra", "priority": 4},
            {"slug": "gpt-7-astra", "priority": 2},
            {"slug": "gpt-8-astra", "priority": 3},
        ]
        (codex / "models_cache.json").write_text(
            json.dumps({"models": models}), encoding="utf-8"
        )
    result = dispatch.run(
        "dispatch.sh",
        "282",
        "dryrun",
        "--task-file",
        dispatch.task.as_posix(),
        "--provider",
        "codex",
        "--model",
        "sonnet",
    )
    assert result.returncode == 0, result.stdout + result.stderr
    command = next(c for c in dispatch.calls("orca") if c.startswith("terminal create"))
    flags = "--model gpt-7-astra " if catalog else ""
    assert (
        f"STOCK_AGENT_PROVIDER=codex codex {flags}-c model_reasoning_effort=low"
        in command
    )
    assert "claude" not in command.lower()
    assert _json_line(result)["settings"] == ""


def test_codex_dispatch_blocks_mismatch(dispatch: Harness) -> None:
    worker = dispatch.repo / "backend" / "worker"
    worker.mkdir(parents=True)
    shutil.copyfile(
        ROOT / "backend/worker/agent_provider.py", worker / "agent_provider.py"
    )
    result = dispatch.run(
        "dispatch.sh",
        "282",
        "dryrun",
        "--task-file",
        dispatch.task.as_posix(),
        "--effort",
        "high",
        STOCK_AGENT_PROVIDER="codex",
    )
    assert result.returncode == 64
    assert "unsupported Codex" in result.stderr
