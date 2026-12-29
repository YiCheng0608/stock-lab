#!/usr/bin/env bash
# Host sweep (Issue #941; docs/ops/WORKFLOW_REFERENCE.md 結案, docs/RELEASE.md): what tasks,
# sessions and deploys leave on the development and production host and nothing else deletes.
# close_task.sh runs it after its cleanup (with --no-prune: it pruned already) and deploy.sh
# after a deploy that checks out; it can be run by hand too. Deletes only:
#   - $HOME/t<n> (the name exactly: t and digits) when Issue (or PR) n reads back closed, no
#     task/<n>-* or task-<n>-* worktree is left and no commitment not kept yet holds n (below); through guard_dir and remove_tree, as close_task.sh's
#     --extra-dir, so a directory holding a .git, the data directory or a link on the way is
#     refused;
#   - the Docker resources named for task n (task_name_re and docker_cleanup in
#     coordinator_lib.sh, the prefixes from workflow.json task_prefixes: t<n>, task-<n> with
#     the ones there now; stopped containers, images as repository:tag, volumes, networks; none while
#     one of them runs) for the same n: Issue closed, no worktree, no commitment;
#     Both go only with evidence that they are this project's (#1973, not_ours in
#     coordinator_lib.sh): ~/t<n>/task/*.md links this repo's Issue or PR n. They stay, the
#     reason in the step, without one (no_task_file, no_task_link: a directory made by hand,
#     another project's parent Issue), when n is another project's too (#1948: a worktree of
#     another repo in `orca worktree list`, a task file linking its n) and when Orca's list or
#     the task file cannot be read. Before ~/t<n> goes, its first level (names and bytes) is
#     the step sweep_contents:dir:<path>:<JSON>; one that cannot be listed stays;
#   - Claude Code scratchpads, <claude root>/<project>/<session id> (claude_tmp_root: $TEMP/claude
#     on Windows, /private/tmp/claude-<uid> on macOS), when nothing in one changed for 7 days;
#     this session's own (CLAUDE_CODE_SESSION_ID) stays, and without that id none is deleted;
#   - $TEMP/trivy-* (docker scout's, Windows) when nothing in it changed for a day;
#   - <data>/evidence/<n>/ (#1440), packed into <data>/evidence/<n>.tar.zst by
#     evidence_pack.py, for the same n (Issue closed, no worktree, no commitment) once it has
#     no .keep, nothing in it changed for evidence_days and the Issue closed evidence_days
#     ago; <n>/ is deleted only after the archive unpacks to the same files. A failure before
#     that keeps <n>/ and writes evidence/.<n>.pack_failed: <n>/ is left alone until
#     something in it is newer than that stamp. A failure deleting <n>/ leaves the full
#     archive and what is left of <n>/. Before the loop, evidence_pack.py clean removes the
#     temporary files of a pack killed a day ago or more;
#   - dangling images and build cache (docker_prune: only with no container running but the
#     production project's and no Docker task in progress), unless --no-prune.
# Never touched: the volumes, images and containers of other names (the production project's
# (workflow.json compose_project) volumes, a research volume, the release images: deploy.sh
# keeps the current and the previous one), the data directory (but evidence/ above), the
# release checkout (workflow.json release_dir_name, STOCK_RELEASE_DIR), open tasks.
# With Docker settings it cannot use (docker_config_problem: a key of workflow.json missing
# or bad) it deletes no Docker resource and prunes nothing (docker_skipped:config:<reason>),
# and with no task prefix it keeps every task's directory and evidence as well
# (sweep_skipped:commitments_unreadable:task_prefixes): a commitment naming one could not be read. No `docker system prune`,
# `docker volume prune` or `git clean`. An Issue state or worktree list that cannot be read
# keeps everything it would decide; so does a worktree list that does not list this checkout
# (git answered nothing: PR #942 review).
# A 統籌承諾 (docs/COORDINATOR.md) not kept yet in <data>/logs/commitments.jsonl holds n when
# its Issue is n or its text or link names <prefix><n> (task_prefix_alt), t<n> (~/t<n>, whatever the
# prefixes) or evidence/<n> (PR #942 review: #776 kept the
# volume task-776_research for #790). A data directory without logs/, or a commitments file
# that cannot be read or has a line that cannot be read, keeps every task's things; logs/
# without the file is no commitment. Run from the release checkout it refuses (it sees no
# task worktree there), as deploy.sh does.
#
# Usage: sweep.sh [--dry-run] [--no-prune] [--python EXE]
#   --dry-run  only judge ~/t<n> and the tasks' Docker resources (sweep_would_remove:dir:…,
#              docker_would_remove:…, sweep_kept:…); deletes and writes nothing, and leaves
#              the rest (evidence, scratchpads, trivy-*, prune) out
# Prints one JSON line, {"steps": [...], "error": null}: every outcome is a step. Exit 0 also
# when a step failed; 2/64 bad setup (error set) or arguments.
set -u
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$script_dir/coordinator_lib.sh"

# The long-lived integration branches (docker_task_issues): the one list is close_task.sh's.
integration_branches=()
line="$(grep -m 1 '^integration_branches=(' "$script_dir/close_task.sh" 2>/dev/null)" || line=""
[[ "$line" =~ ^integration_branches=\(([A-Za-z0-9._/\ -]*)\)$ ]] \
  && read -r -a integration_branches <<<"${BASH_REMATCH[1]}"

prune=1 dry_run=0
while [ $# -gt 0 ]; do
  case "$1" in
    -h | --help) awk 'NR > 1 && !/^#/ { exit } NR > 1' "${BASH_SOURCE[0]}"; exit 0 ;;
    --dry-run) dry_run=1 ;;
    --no-prune) prune=0 ;;
    --python)
      [ $# -ge 2 ] && [ -n "$2" ] || die "$1 needs a value" 64
      python="$2"
      shift
      ;;
    *) die "unknown argument: $1" 64 ;;
  esac
  shift
done
find_python

if within "$script_dir" "$wf_release_dir"; then
  printf '{"steps":[],"error":%s}\n' "$(json_str "這支腳本在發佈 checkout 裡；請從另一個 checkout（master 管理 checkout）執行")"
  exit 2
fi

scratch_days=7 trivy_days=1 evidence_days=30
steps=()

report() {
  local done_steps="" s
  for s in "${steps[@]+"${steps[@]}"}"; do done_steps="$done_steps${done_steps:+,}$(json_str "$s")"; done
  printf '{"steps":[%s],"error":null}\n' "$done_steps"
  exit 0
}

# recent PATH MINUTES: something in PATH (itself included; links not followed) changed within
# MINUTES, or PATH cannot be read: either way it stays.
recent() {
  local out
  out="$(find "$1" -mmin "-$2" -print -quit 2>/dev/null)" || return 0
  [ -n "$out" ]
}

# --- the tasks: closed Issue and no worktree -------------------------------------------
# wt_tasks: the n of every task worktree, space-separated: the one its folder task-<n>-*
# names and the one its branch task/<n>-* names, both when they differ (#1799). Not worked
# out is not read: nothing of a task goes.
wt_tasks=""
wt_ok=0
# listed PATH: PATH is this checkout (both ways, as written and as resolved).
listed() {
  local a b
  a="$(native "$1")" && b="$(native "$repo_root")" || return 1
  [ "$(cj within "$a" "$b" 2>/dev/null)" = yes ] && [ "$(cj within "$b" "$a" 2>/dev/null)" = yes ]
}
if out="$(git -C "$repo_root" worktree list --porcelain)"; then
  # git lists every worktree, this checkout among them; a list without it was not read.
  while IFS= read -r l; do
    case "$l" in "worktree "*) listed "${l#worktree }" && { wt_ok=1; break; } ;; esac
  done < <(printf '%s\n' "$out" | tr -d '\r')
  if rows="$(printf '%s\n' "$out" | cj task-worktrees --any)"; then
    wt_tasks=" $(printf '%s\n' "$rows" | tr -d '\r' | cut -f1 | tr '\n' ' ')"
  else
    wt_ok=0
  fi
fi
[ "$wt_ok" = 1 ] || steps+=("sweep_skipped:worktrees_unreadable")

# held: the n held by a commitment not kept yet (space-separated, spaces around); read the
# way patrol.sh lists them (commitments.py read and state).
held=" " held_ok=0
logs="$data_dir/logs"
if [ -z "$task_prefix_alt" ]; then
  steps+=("sweep_skipped:commitments_unreadable:task_prefixes")
elif [ -d "$logs" ] && logs_native="$(native "$logs")" \
  && out="$("$python" -X utf8 -c '
import os, re, sys
sys.path.insert(0, sys.argv[1])
import commitments as c
path = os.path.join(sys.argv[2], c.FILE)
if os.path.exists(path) and not os.access(path, os.R_OK):
    sys.exit(3)
try:
    records, bad = c.read(sys.argv[2])
except OSError:
    sys.exit(3)
if bad:
    sys.exit(3)
added, kept = c.state(records)
# The prefixes (task_prefix_alt), and t always: ~/t<n> is the name dispatch.sh gives, whatever
# task_prefixes says, so a commitment naming it still holds n (PR #1506 review).
name = re.compile(r"(?<![A-Za-z0-9])(?:" + sys.argv[3] + r"|t|evidence/)0*([0-9]+)(?![0-9])")
held = set()
for cid, adds in added.items():
    if cid in kept:
        continue
    for r in adds:
        if type(r.get("issue")) is int:
            held.add(r["issue"])
        for text in (r.get("text"), r.get("url")):
            if isinstance(text, str):
                held.update(int(n) for n in name.findall(text))
print(" ".join(str(n) for n in sorted(held)))
' "$(native "$script_dir")" "$logs_native" "$task_prefix_alt")"; then
  held=" $(printf '%s' "$out" | tr -d '\r') " held_ok=1
else
  steps+=("sweep_skipped:commitments_unreadable")
fi
declare -A issue_state=() issue_closed=()
# task_done N: Issue (or PR) N reads back closed, no task/N-* or task-N-* worktree is left and no
# commitment holds N; else sets why to the reason it stays (worktrees_unreadable, worktree,
# commitments_unreadable, commitment, open, issue_unreadable). Not run in $(…): the states
# read (and closed_at, in issue_closed) are kept for the next call.
why=""
task_done() {
  local n="$1" doc
  why=""
  [ "$wt_ok" = 1 ] || { why=worktrees_unreadable; return 1; }
  [[ "$wt_tasks" == *" $n "* ]] && { why=worktree; return 1; }
  [ "$held_ok" = 1 ] || { why=commitments_unreadable; return 1; }
  [[ "$held" == *" $n "* ]] && { why=commitment; return 1; }
  if [ -z "${issue_state[$n]+x}" ]; then
    # The issues endpoint answers for a PR number as well.
    doc="$(gh api "repos/$GH_REPO/issues/$n" 2>/dev/null)" || doc=""
    issue_state[$n]="$(printf '%s' "$doc" | cj get state 2>/dev/null | tr -d '\r')"
    issue_closed[$n]="$(printf '%s' "$doc" | cj get closed_at 2>/dev/null | tr -d '\r')"
  fi
  case "${issue_state[$n]}" in
    closed) return 0 ;;
    open) why=open ;;
    *) why=issue_unreadable ;;
  esac
  return 1
}

# task_gone N KIND: task_done N, and what is named for N is this project's (not_ours in
# coordinator_lib.sh, #1948, #1973; KIND dir or docker). For what is named by the number
# alone, ~/t<n> and Docker; evidence/<n>/ is in this project's data directory and asks
# task_done.
task_gone() {
  task_done "$1" || return 1
  ! not_ours "$1" "$2" || { why="$other_why"; return 1; }
}

shopt -s nullglob
for dir in "$HOME"/t*; do
  name="${dir##*/}"
  [[ "$name" =~ ^t([0-9]+)$ ]] || continue
  [ -d "$dir" ] || [ -L "$dir" ] || continue
  if ! task_gone "${BASH_REMATCH[1]}" dir; then
    steps+=("sweep_kept:dir:$dir:$why")
    continue
  fi
  reason="$(guard_dir "$dir")"
  if [ -n "$reason" ]; then
    steps+=("sweep_skipped:dir:$dir:$reason")
  elif [ "$dry_run" = 1 ]; then
    steps+=("sweep_would_remove:dir:$dir")
  elif ! contents_step sweep_contents:dir "$dir"; then
    steps+=("sweep_skipped:dir:$dir:contents_unreadable")
  elif remove_tree "$dir"; then
    steps+=("sweep_removed:dir:$dir")
  else
    steps+=("sweep_skipped:dir:$dir:delete_failed")
  fi
done
shopt -u nullglob

listing=""
docker_ok=0
problem="$(docker_config_problem)"
if [ -n "$problem" ]; then
  steps+=("docker_skipped:config:$problem")
elif ! listing="$(docker_listing)"; then
  steps+=("docker_skipped:$listing")
  listing=""
else
  docker_ok=1
  # The n of every resource named for a task (task_name_re; an image by its repository or its
  # tag). A prefix has no digit, so the digits of the match are the n.
  mapfile -t numbers < <(printf '%s\n' "$listing" | awk -F '\t' -v re="$task_name_re" '
    { n = split($1 == "image" ? $2 "\t" $3 : $2, names, "\t")
      for (i = 1; i <= n; i++)
        if (match(names[i], re)) {
          s = substr(names[i], 1, RLENGTH); gsub(/[^0-9]/, "", s); print s + 0 } }' | sort -un)
  for n in "${numbers[@]+"${numbers[@]}"}"; do
    if task_gone "$n" docker; then
      docker_cleanup "$n" "$([ "$dry_run" = 1 ] && echo dry-run || echo none)"
    else
      steps+=("sweep_kept:docker:$n:$why")
    fi
  done
fi

# A dry run ends here: everything below deletes or writes.
[ "$dry_run" = 0 ] || { steps+=("dry_run:only_dirs_and_docker"); report; }

# --- evidence/<n>/ of tasks closed evidence_days ago, packed (#1440) ----------------------
# .keep, a failure before and nothing changed for evidence_days are checked first, so they
# cost no gh call. A name with a leading zero is no Issue number here.
evidence="$data_dir/evidence"
if [ -d "$evidence" ] && [ ! -L "$evidence" ]; then
  evidence_native="$(native "$evidence")"
  while IFS= read -r out; do
    [ -n "$out" ] && steps+=("$out")
  done < <("$python" -X utf8 "$script_dir/evidence_pack.py" clean "$evidence_native" 2>/dev/null | tr -d '\r')
  recent_evidence=0
  shopt -s nullglob
  for dir in "$evidence"/*; do
    name="${dir##*/}"
    [[ "$name" =~ ^[1-9][0-9]*$ ]] || continue
    [ -d "$dir" ] && [ ! -L "$dir" ] || continue
    if [ -e "$dir/.keep" ] || [ -L "$dir/.keep" ]; then
      steps+=("evidence_kept:$name:keep")
      continue
    fi
    stamp="$evidence/.$name.pack_failed"
    if [ -f "$stamp" ] && [ -z "$(find "$dir" -newer "$stamp" -print -quit 2>/dev/null)" ]; then
      steps+=("evidence_kept:$name:failed_before")
      continue
    fi
    if recent "$dir" $((evidence_days * 1440)); then
      recent_evidence=$((recent_evidence + 1))
      continue
    fi
    if ! task_done "$name"; then
      steps+=("evidence_kept:$name:$why")
      continue
    fi
    out="$("$python" -X utf8 "$script_dir/evidence_pack.py" pack "$evidence_native" "$name" \
      --closed-at "${issue_closed[$name]:-}" --days "$evidence_days" 2>/dev/null | tr -d '\r')"
    case "$out" in
      evidence_recent:*) recent_evidence=$((recent_evidence + 1)) ;;
      evidence_*:"$name"*) steps+=("$out") ;;
      *) steps+=("evidence_failed:$name:no_answer") ;;
    esac
  done
  shopt -u nullglob
  steps+=("evidence_recent:$recent_evidence")
fi

# --- Claude Code scratchpads untouched for scratch_days ---------------------------------
if ! [[ "${CLAUDE_CODE_SESSION_ID:-}" =~ $uuid_re ]]; then
  steps+=("scratchpad_skipped:no_own_session_id")
elif ! claude_tmp_root; then
  steps+=("scratchpad_skipped:no_temp")
else
  kept=0
  shopt -s nullglob
  for dir in "$claude_root"/*/*; do
    [[ "${dir##*/}" =~ $uuid_re ]] || continue
    [ -d "$dir" ] || [ -L "$dir" ] || continue
    if [ "${dir##*/}" != "$CLAUDE_CODE_SESSION_ID" ] && recent "$dir" $((scratch_days * 1440)); then
      kept=$((kept + 1))
      continue
    fi
    scratch_remove "$dir"
  done
  shopt -u nullglob
  steps+=("scratchpad_recent:$kept")
fi

# --- docker scout's trivy-* in Temp (Windows), untouched for trivy_days -----------------
if [ -z "${TEMP:-}" ]; then
  steps+=("trivy_skipped:no_temp")
elif ! temp="$(native "$TEMP")"; then
  steps+=("trivy_skipped:no_temp")
else
  shopt -s nullglob
  for x in "${temp%/}"/trivy-*; do
    recent "$x" $((trivy_days * 1440)) && { steps+=("trivy_recent:$x"); continue; }
    reason="$(guard_dir "$x")"
    if [ -n "$reason" ]; then
      steps+=("trivy_skipped:$x:$reason")
    elif remove_tree "$x"; then
      steps+=("trivy_removed:$x")
    else
      steps+=("trivy_skipped:$x:delete_failed")
    fi
  done
  shopt -u nullglob
fi

# --- dangling images and build cache ----------------------------------------------------
if [ "$prune" = 0 ]; then
  steps+=("docker_prune_skipped:not_requested")
elif [ "$wt_ok" = 0 ]; then
  # docker_prune reads the worktrees again; a list without this checkout reads as no task.
  steps+=("docker_prune_skipped:worktrees_unreadable")
elif [ "$docker_ok" = 1 ]; then
  # Listed again: the deletes above changed what runs and what is named.
  if listing="$(docker_listing)"; then
    docker_prune "$listing" ""
  else
    steps+=("docker_prune_skipped:$listing")
  fi
fi
report
