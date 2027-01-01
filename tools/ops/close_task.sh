#!/usr/bin/env bash
# Clean up a merged task (Issue #282; docs/WORKFLOW.md 任務流程第 6 步). Checks first,
# deletes nothing unless every check passes:
#   - the task's PR is merged and CI on its target branch (the PR's baseRefName: master,
#     or one of integration_branches below, #332; any other target is refused) is green
#     for its merge commit (and the newest run on that branch is not red);
#   - every AC line of the Issue's body not ticked (`- [ ] AC-<n>`) is named by a
#     commitment not kept yet of the Issue in <data>/logs/commitments.jsonl (#1275;
#     commitments.py ac): exit 5 otherwise, and 1 when the body or that file cannot be read;
#   - the task's worktree (on task/<issue>-*, or named task-<issue>-* by dispatch.sh
#     whatever branch it is on now, #1219) has no uncommitted changes and its branch (or
#     detached HEAD) is in origin/<target branch>; this shell does not run inside it; no
#     other task-<issue>-* worktree is left unchosen (one on its own task/<issue>-* branch
#     that --slug did not pick excepted);
#   - every terminal of the worktree is idle (agents: tui-idle; shells: no output for
#     --idle-seconds), and none is the caller's own;
#   - no --extra-dir is protected (guard_dir in coordinator_lib.sh): the repo root and
#     every worktree `git worktree list` names (the task's own worktree goes through
#     `orca worktree rm`, never --extra-dir), anything inside a git repo,
#     $HOME and its parents, / and drive roots, any <data_dir_name> directory and what is
#     under it, and $STOCK_DATA_DIR. Paths are compared as written and as resolved; one
#     whose resolved form differs (a junction or symlink on the way, an 8.3 short name) is
#     refused outright. A failed orca, gh or git read refuses too;
#   - every .git inside an --extra-dir is a clone with nothing to lose (extra_repos in
#     coordinator_json.py, #2008: no uncommitted, untracked or ignored file, no stash, HEAD
#     and every ref but refs/remotes in origin/master or the PR's merge commit, or a tag
#     this checkout has too), or a test's in the basetemp of a pytest run that was killed
#     (pytest_repo there: conftest.py's marker, which nobody holds). Checked again, all of
#     them, right before the first --extra-dir goes, and each directory's before it goes
#     (exit 3 when the answer changed); what went are the steps
#     extra_clone_removed:<dir>:<HEAD> and extra_pytest_repo_removed:<dir>;
#   - no file under an --extra-dir, or under ~/t<issue> (the host sweep below deletes it in
#     this run once the worktree is gone), is named by the docs on origin/<target> (git
#     grep), the Issue's or the PR's body or their comments (the owner's, members' and
#     collaborators'; task/, the task file, aside), unless <data>/evidence/<issue>/ has a
#     SHA256SUMS every line of which checks out and each named first-level name is under
#     that directory too (out for ~/t<issue>/out/q4.txt: moved as
#     evidence/<issue>/out/q4.txt, not flattened; #1557), or --no-evidence-needed gives a reason (#1545: #813 and #1541 lost files a
#     doc or comment named). The refusal lists where each is named and where to move it
#     (evidence/<issue>/<first-level name>); a read that fails refuses too, and
#     so does an --extra-dir that is a file (nothing under it to look for).
# Deleting checks guard_dir again (remove_tree), so one broken check is not enough to
# delete a protected path; for a directory whose repositories were checked that is without
# the .git checks (residual), and same_repos makes those again instead.
# Then, for a PR into a branch other than master, close the Issue (`gh issue close`):
# GitHub acts on `Closes #<issue>` only in a PR into the default branch (#332). An Issue
# already closed (a rerun) is left as it is; a failed close of an open Issue stops here,
# nothing deleted.
# The task's Docker resources go only with evidence that they are this project's, its worktree
# or its task file, and no sign of another project's of the same number (#1948, #1973,
# not_ours in coordinator_lib.sh); else they stay: step docker_kept:<why>. So does an
# --extra-dir named t<n>, or inside one, when that n is another project's, and ~/t<n> of
# another Issue than this one without that evidence (other_dir): step extra_kept:<dir>:<why>.
# The names do not tell whose they are; look, then delete by hand. What an --extra-dir held
# at its first level is the step extra_contents:<dir>:<JSON, names and bytes>.
# Then: close the terminals (each whole tab, read back as gone, #1761; the agents are not
# ended first as take_over.sh does: their workspace goes next), `orca worktree rm --force`, `git worktree prune`, delete the
# local branch (one orca already deleted counts: step branch_already_gone, #290) and the
# worktree's other branch (worktree_branch_deleted:<name>), then the Issue's other local
# task/<issue>-* branches no worktree has and origin/<target> holds (other_branch_deleted;
# the rest are listed as other_branch_kept:<name>:<reason>, never failing the close), delete
# each --extra-dir (junctions and symlinks unlinked first, never followed), delete the
# Claude Code scratchpads of the task's sessions (scratchpad_cleanup below, #472): the
# session ids come from the Issue's 回報：開工 comments by the owner, members and
# collaborators (author_association: the repo is public), the directories are
# $TEMP/claude/<project>/<id> (two levels down, UUID names only; this session's own,
# CLAUDE_CODE_SESSION_ID, stays, and without that id none is deleted) and the old-format
# $TEMP/claude/<worktree path, "-" for every character but A-Z a-z 0-9>; whatever cannot
# be found or deleted only adds a scratchpad_skipped step, and a dry run (--no-board)
# touches none. Then the turn hook's state files of the same sessions,
# <data>/logs/sessions/<id>.json (#595; session_state_cleanup, same rules). Then delete the
# task's Docker resources (docker_cleanup in coordinator_lib.sh, #360: images, stopped
# containers, volumes and networks named t<issue>/task-<issue>; none while one of them runs;
# then dangling images and build cache once no container runs but the production project's
# (#941) and no other Docker task is in progress; no docker or
# no answer in time only adds a docker_skipped step), set the board to 完成, and read back
# that all of it is gone (before the board: the host sweep, sweep.sh with --no-prune, #941:
# other closed tasks' ~/t<n> and Docker resources, scratchpads untouched for 7 days, old
# trivy-*; its steps are listed as sweep:<step>, and it never fails the close). Then, for a
# PR into master and not a dry run (--no-board), the
# master index (#704): fast-forward this checkout (it must be on master with no uncommitted
# change to tracked files) to origin/master, rebuild its codebase-memory index with the
# same-engine CLI and verify the files the merge commit changed (cbm_ensure in
# coordinator_lib.sh: one forced rebuild when only the mtime rule is left); a missing CLI,
# a time-out, an answer that cannot be read or an index still stale is exit 3 (rerun with
# --pr <n>), and the board stays as it was. Last, the Claude Code memory directory
# (memory_check.py, read only, #705; $STOCK_MEMORY_DIR or the one Claude Code keeps for
# this repo): a failure, or no directory, is exit 3 the same way, the memory and check
# named in "error"; the coordinator fixes the memory, then reruns. After the board, whether
# it was set or not (exit 0 or 4) and not in a dry run, a closed Issue with the research
# label gets a line in <data>/logs/close-notify.jsonl: the notice owed (#1918, close_notify.py
# add: one gh call, none without workflow.json close_notify_to; its step close_notify_*).
# Nothing is sent here, and a failure is only the step close_notify_failed:<why>.
#
# Usage: close_task.sh <issue> [--extra-dir <path>]... [options]
#   --slug S          the task is task/<issue>-S or worktree task-<issue>-S (needed when
#                     an issue has several)
#   --pr N            the task's PR; default: the merged PR whose head is the branch
#   --allow-pr-head-mismatch  accept a --pr whose head is another branch (a dry run)
#   --no-board        leave the board and the Issue alone (a dry run on a throwaway branch)
#   --repo-id ID      Orca repo id; default: the repo whose remote is the configured
#                     github_owner/github_repo (docs/ops/WORKFLOW_CONFIG.md)
#   --idle-seconds N  a shell terminal is idle after N seconds without output, default 30
#   --python EXE      default $STOCK_PYTHON, then this checkout's .venv, then python3
#   --no-evidence-needed REASON  delete what is named under the directories anyway: the
#                     reason goes into the JSON as evidence_waived:<reason> (#1545)
# Prints one JSON line. Exit 0 done; 1 a check failed (nothing deleted); 3 a step failed
# after deleting started (the JSON says which steps ran); 4 only the board update
# failed; 5 an AC line of the Issue is not ticked and no commitment not kept yet names
# it (#1275; nothing deleted, the AC named in "error"); 2/64 bad setup or arguments.
{
# The whole script is one brace group: bash reads all of it before running any, so a
# fast-forward of this checkout that rewrites this file mid-run (#704 review) cannot
# change what runs next.
set -u
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$script_dir/coordinator_lib.sh"

# The long-lived integration branches a task PR may merge into besides master (#332;
# docs/WORKFLOW.md 長期整合分支); a PR into any other branch (release/*) is refused.
# tools/ci/test_checks.py (WorkflowTriggers) reads this line: CI runs on PRs into and
# pushes to master, release/** and each of these. None at present: the Docker one (#331)
# reached master in PR #420 and was taken off in #428.
integration_branches=()

issue="" slug="" pr="" repo_id="" idle_seconds=30 set_board=1 allow_head_mismatch=0 waiver=""
extra=()
while [ $# -gt 0 ]; do
  case "$1" in
    -h | --help) awk 'NR > 1 && !/^#/ { exit } NR > 1' "${BASH_SOURCE[0]}"; exit 0 ;;
    --no-board) set_board=0 ;;
    --allow-pr-head-mismatch) allow_head_mismatch=1 ;;
    --extra-dir | --slug | --pr | --repo-id | --idle-seconds | --python | --no-evidence-needed)
      [ $# -ge 2 ] && [ -n "$2" ] || die "$1 needs a value" 64
      case "$1" in
        --no-evidence-needed) waiver="$2" ;;
        --extra-dir) extra+=("$2") ;;
        --slug) slug="$2" ;;
        --pr) pr="$2" ;;
        --repo-id) repo_id="$2" ;;
        --idle-seconds) idle_seconds="$2" ;;
        --python) python="$2" ;;
      esac
      shift 2
      continue
      ;;
    -*) die "unknown argument: $1" 64 ;;
    *) [ -z "$issue" ] && issue="$1" || die "unexpected argument: $1" 64 ;;
  esac
  shift
done
case "$issue" in '' | *[!0-9]*) die "<issue> must be a number" 64 ;; esac
case "$pr$idle_seconds" in *[!0-9]*) die "--pr/--idle-seconds must be numbers" 64 ;; esac
case "$slug" in -* | *[!a-z0-9-]*) die "--slug uses a-z, 0-9 and '-' only" 64 ;; esac
prefix="task/$issue-"
find_python

wt_path="" wt_id="" branch="" base_branch="" merge_sha="" issue_close="" board="" steps=()

report() { # report EXIT [ERROR]
  local error=null done_steps="" s
  [ -n "${2:-}" ] && error="$(json_str "$2")"
  for s in "${steps[@]+"${steps[@]}"}"; do done_steps="$done_steps${done_steps:+,}$(json_str "$s")"; done
  printf '{"issue":%s,"pr":%s,"base":%s,"merge_commit":%s,"worktree":%s,"branch":%s,"issue_close":%s,"steps":[%s],"board":%s,"error":%s}\n' \
    "$issue" "${pr:-null}" "$(json_str "$base_branch")" "$(json_str "$merge_sha")" "$(json_str "$wt_path")" "$(json_str "$branch")" \
    "$(json_str "$issue_close")" "$done_steps" "$(json_str "$board")" "$error"
  [ -n "${2:-}" ] && printf 'close_task.sh: %s\n' "$2" >&2
  exit "$1"
}
refuse() { report 1 "$1（未刪除任何東西）"; }

# branch_gone: show-ref answers 1 for a missing ref; any other failure (128: git could
# not read the repo) is not proof that the branch is gone (#290).
branch_gone() { # branch_gone [NAME], default $branch
  local rc=0
  git -C "$repo_root" show-ref --verify --quiet "refs/heads/${1:-$branch}" || rc=$?
  [ "$rc" = 1 ]
}

# other_task_branches: the Issue's other local task/<issue>-* branches, once the
# worktree and the chosen branch are gone (#1219, decision 7380941588: an Issue with two
# PRs left the first one's branch). One no worktree has checked out and whose HEAD is in
# origin/<target> is deleted (other_branch_deleted:<name>); any other is kept and listed
# (other_branch_kept:<name>:<reason>). Never fails the close.
other_task_branches() {
  local names trees name
  names="$(git -C "$repo_root" for-each-ref --format='%(refname:short)' "refs/heads/$prefix*")" \
    || { steps+=("other_branches_skipped:branches_unreadable"); return 0; }
  names="$(printf '%s\n' "$names" | tr -d '\r' | grep -vxF -- "${branch:-$prefix}" || true)"
  [ -n "$names" ] || return 0
  trees="$(git -C "$repo_root" worktree list --porcelain)" \
    || { steps+=("other_branches_skipped:worktrees_unreadable"); return 0; }
  trees="$(printf '%s\n' "$trees" | tr -d '\r')"
  while IFS= read -r name; do
    [ -n "$name" ] || continue
    if printf '%s\n' "$trees" | grep -qxF "branch refs/heads/$name"; then
      steps+=("other_branch_kept:$name:worktree 在用")
    elif ! git -C "$repo_root" merge-base --is-ancestor "refs/heads/$name" "origin/$base_branch"; then
      steps+=("other_branch_kept:$name:不在 origin/$base_branch")
    elif git -C "$repo_root" branch -D "$name" >/dev/null || branch_gone "$name"; then
      steps+=("other_branch_deleted:$name")
    else
      steps+=("other_branch_kept:$name:刪除失敗")
    fi
  done <<<"$names"
}

# unlink_one, remove_tree, uuid_re, claude_tmp_root and scratch_remove are in
# coordinator_lib.sh, shared with sweep.sh (#941).

# --- Claude Code scratchpads (#472) ------------------------------------------------
# scratchpad_cleanup: the sessions every 回報：開工 comment of the Issue names
# (`- session：` lines; a handover adds one), at $TEMP/claude/*/<id>: one glob level, no
# search under Temp. Then the task's old-format project directory, the worktree path in
# that spelling, exactly: its session directories, then the directory once empty. Without
# the worktree path the old format is not looked for (whose it is cannot be told).
# task_session_ids: fill task_sids once with the session ids of the Issue's 回報：開工
# comments; returns 1 when the comments cannot be read. Shared by the scratchpads and
# the turn hook's state files (#595), so the comments are read once.
# issue_comments: read the Issue's comments once into issue_comments_raw (the evidence
# check, #1545, reads them before anything is deleted); returns 1 when they cannot be read.
issue_comments_raw="" issue_comments_read=""
issue_comments() {
  if [ -z "$issue_comments_read" ]; then
    issue_comments_read=failed
    issue_comments_raw="$(gh api "repos/$GH_REPO/issues/$issue/comments?per_page=100" --paginate)" || return 1
    issue_comments_read=ok
  fi
  [ "$issue_comments_read" = ok ]
}
task_sids=() task_sids_read=""
task_session_ids() {
  local out
  if [ -z "$task_sids_read" ]; then
    task_sids_read=failed
    issue_comments && out="$(printf '%s' "$issue_comments_raw" | cj start-sessions)" || return 1
    mapfile -t task_sids < <(printf '%s\n' "$out" | tr -d '\r' | grep -E "$uuid_re")
    task_sids_read=ok
  fi
  [ "$task_sids_read" = ok ]
}

# session_state_cleanup: the turn hook's state files of the task's sessions (#595),
# <data>/logs/sessions/<id>.json, found by the same session ids as the scratchpads. Never
# fails the close; a dry run (--no-board) touches none.
session_state_cleanup() {
  local sid file
  [ "$set_board" = 1 ] || { steps+=("session_state_skipped:no_board"); return 0; }
  task_session_ids || { steps+=("session_state_skipped:comments_unreadable"); return 0; }
  local tmps=()
  for sid in "${task_sids[@]+"${task_sids[@]}"}"; do
    file="$data_dir/logs/sessions/$sid.json"
    # A write the hook did not finish leaves .<id>.json.tmp.<pid> beside it.
    shopt -s nullglob
    tmps=("$data_dir/logs/sessions/.$sid.json.tmp."*)
    shopt -u nullglob
    [ -f "$file" ] || [ ${#tmps[@]} -gt 0 ] || continue
    if rm -f -- "$file" "${tmps[@]+"${tmps[@]}"}" && [ ! -e "$file" ]; then
      steps+=("session_state_removed:$sid")
    else
      steps+=("session_state_skipped:delete_failed:$sid")
    fi
  done
}

scratchpad_cleanup() {
  local claude sid dir old found sids=() dirs=()
  [ "$set_board" = 1 ] || { steps+=("scratchpad_skipped:no_board"); return 0; }
  # Without it this session's own directory cannot be told apart (a shell outside Claude).
  [[ "${CLAUDE_CODE_SESSION_ID:-}" =~ $uuid_re ]] || { steps+=("scratchpad_skipped:no_own_session_id"); return 0; }
  claude_tmp_root || { steps+=("scratchpad_skipped:no_temp"); return 0; }
  claude="$claude_root"
  task_session_ids || { steps+=("scratchpad_skipped:comments_unreadable"); return 0; }
  sids=("${task_sids[@]+"${task_sids[@]}"}")
  [ ${#sids[@]} -gt 0 ] || steps+=("scratchpad_skipped:no_session_id")
  shopt -s nullglob
  for sid in "${sids[@]+"${sids[@]}"}"; do
    dirs=("$claude"/*/"$sid")
    found=0
    for dir in "${dirs[@]+"${dirs[@]}"}"; do
      [ -d "$dir" ] || [ -L "$dir" ] || continue
      found=1
      scratch_remove "$dir"
    done
    [ "$found" = 1 ] || steps+=("scratchpad_skipped:not_found:$sid")
  done
  shopt -u nullglob
  [ -n "$wt_path" ] && old="$(native "$wt_path")" || return 0
  old="$claude/${old//[^A-Za-z0-9]/-}"
  case "${old##*/}" in *-task-"$issue"-*) ;; *) return 0 ;; esac
  [ -d "$old" ] || [ -L "$old" ] || return 0
  if [ -L "$old" ] || [ "$(cj plain "$old" 2>/dev/null)" != yes ]; then
    steps+=("scratchpad_skipped:refused:$old:經過 junction／symlink")
    return 0
  fi
  shopt -s nullglob
  dirs=("$old"/*)
  shopt -u nullglob
  for dir in "${dirs[@]+"${dirs[@]}"}"; do
    [[ "${dir##*/}" =~ $uuid_re ]] && scratch_remove "$dir"
  done
  if rmdir -- "$old" 2>/dev/null; then
    steps+=("scratchpad_removed:$old")
  else
    steps+=("scratchpad_skipped:not_empty:$old")
  fi
}

# --- the host sweep (#941; sweep.sh) ----------------------------------------------------
# What other tasks and sessions left: closed tasks' ~/t<n> and Docker resources, old
# scratchpads, trivy-* in Temp. Run as its own process, so nothing in it can stop the close;
# its steps join ours as sweep:<step>, and a run that fails or prints no readable JSON is one
# sweep_failed step. --no-prune: docker_cleanup above pruned, or chose not to. A dry run
# (--no-board) does not sweep; STOCK_SWEEP=off turns it off (the tests of other steps).
host_sweep() {
  local out rc=0 line
  [ "$set_board" = 1 ] || { steps+=("sweep_skipped:no_board"); return 0; }
  [ "${STOCK_SWEEP:-on}" != off ] || { steps+=("sweep_skipped:off"); return 0; }
  out="$(bash "$script_dir/sweep.sh" --no-prune --python "$python" </dev/null)" || rc=$?
  out="$(printf '%s\n' "$out" | tail -n 1 | "$python" -X utf8 -c '
import json, sys
sys.stdout.reconfigure(newline="\n")
for step in json.loads(sys.stdin.read())["steps"]:
    print(str(step).replace("\n", " "))
' 2>/dev/null)" || { steps+=("sweep_failed:$rc"); return 0; }
  while IFS= read -r line; do
    [ -z "$line" ] || steps+=("sweep:$line")
  done <<<"$out"
  [ "$rc" = 0 ] || steps+=("sweep_failed:$rc")
}

# --- evidence (#1545) ---------------------------------------------------------------
# evidence_check: the directories about to go are the --extra-dir ones and ~/t<issue> (the
# host sweep deletes it once the worktree is gone and the Issue is closed). Every file under
# them that the docs on origin/<target>, the Issue's or PR's body or their comments name
# refuses the close, unless --no-evidence-needed gave a reason, or
# <data>/evidence/<issue>/SHA256SUMS checks out and the named first-level name (out for
# ~/t<issue>/out/q4.txt) is there too, moved under the same name (#1557: a SHA256SUMS that
# checked out once let a partial move through). A read that fails refuses.
evidence_check() {
  local dirs=() dir d evidence why found refs rc=0 grep_out pr_comments pats=() shown
  local verified="" missing=() where target
  for dir in "${extra_live[@]+"${extra_live[@]}"}" "$HOME/t$issue"; do
    [ -d "$dir" ] || continue
    d="$(native "$dir")" || refuse "路徑轉不過來：$dir"
    # A trailing / left the name empty and git grep -e "" printed every line of the repo
    # (PR #1554 review).
    while [ "$d" != "${d%/}" ]; do d="${d%/}"; done
    [ -n "${d##*/}" ] || refuse "路徑沒有最後一段名稱，無法核對引用：$dir"
    dirs+=("$d")
    pats+=(-e "${d##*/}")
  done
  [ ${#dirs[@]} -gt 0 ] || return 0
  evidence="$data_dir/evidence/$issue"
  why="沒有 $evidence"
  [ -e "$evidence.tar.zst" ] && why="$evidence 只剩打包的 $evidence.tar.zst（解開放回 $evidence/ 才驗得到 SHA256SUMS）"
  if [ -d "$evidence" ]; then
    if why="$(cj evidence-sums "$(native "$evidence")")"; then
      verified=1
    else
      why="${why:-SHA256SUMS 驗不過}"
    fi
  fi
  [ -z "$waiver" ] || { steps+=("evidence_waived:$waiver"); return 0; }
  # git grep answers 1 for no match; anything above is a failure (#1545).
  grep_out="$(git -C "$repo_root" grep -n -I -F "${pats[@]}" "origin/$base_branch" --)" || rc=$?
  [ "$rc" -le 1 ] || refuse "git grep origin/$base_branch 失敗，無法確認 ${dirs[*]} 底下沒有被引用的檔"
  issue_comments || refuse "讀不到 #$issue 的留言，無法確認 ${dirs[*]} 底下沒有被引用的檔"
  pr_comments="$(gh api "repos/$GH_REPO/issues/$pr/comments?per_page=100" --paginate)" \
    || refuse "讀不到 PR #$pr 的留言，無法確認 ${dirs[*]} 底下沒有被引用的檔"
  refs="$({
    printf 'git\0%s\0' "$grep_out"
    printf 'issue\0%s\0' "$body"
    printf 'pr\0%s\0' "$pr_json"
    printf 'issue-comments\0%s\0' "$issue_comments_raw"
    printf 'pr-comments\0%s\0' "$pr_comments"
  } | cj evidence-refs "$issue" "$pr" "$(native "$HOME")" "${dirs[@]}")" \
    || refuse "引用核對失敗：${refs:-coordinator_json.py evidence-refs}"
  refs="$(printf '%s' "$refs" | tr -d '\r')"
  if [ -n "$verified" ]; then
    # Each line is <where>\t<dir>/<first-level name>; the name has no / in it.
    while IFS=$'\t' read -r where target; do
      [ -n "$target" ] || continue
      [ -e "$evidence/${target##*/}" ] || [ -L "$evidence/${target##*/}" ] \
        || missing+=("$where 寫到 $target → $evidence/${target##*/}")
    done <<<"$refs"
    if [ ${#missing[@]} -eq 0 ]; then
      steps+=("evidence_verified:$evidence")
      return 0
    fi
    found=${#missing[@]}
    shown="$(printf '%s\n' "${missing[@]}" | head -n 10 | paste -sd '|' - | sed 's/|/；/g')"
    [ "$found" -le 10 ] || shown="$shown；（共 $found 處）"
    refuse "要刪的目錄底下有被引用的檔，$evidence/SHA256SUMS 驗得過，但被引用的第一層名稱不在 $evidence/ 底下：$shown。照原名搬（~/t$issue/out/… 搬成 $evidence/out/…，不要攤平）後重寫 SHA256SUMS，或確定不需要時加 --no-evidence-needed <理由>（結案留言也寫這個理由）"
  fi
  if [ -z "$refs" ]; then
    steps+=("evidence_not_referenced")
    return 0
  fi
  found="$(printf '%s\n' "$refs" | wc -l | tr -d ' ')"
  shown="$(printf '%s\n' "$refs" | head -n 10 | sed 's/\t/ 寫到 /' | paste -sd '|' - | sed 's/|/；/g')"
  [ "$found" -le 10 ] || shown="$shown；（共 $found 處）"
  refuse "要刪的目錄底下有被引用的檔，而 $why：$shown。照原名搬進 $evidence/（~/t$issue/out/… 搬成 $evidence/out/…，不要攤平）並在那裡寫 SHA256SUMS（cd 進去跑 shasum -a 256 <檔>... > SHA256SUMS），或確定不需要時加 --no-evidence-needed <理由>（結案留言也寫這個理由）"
}

# --- checks: nothing is deleted before all of them pass ---------------------------
orca_repo_id
# A failed listing is not an empty one (#283 review M3).
listing="$(orca worktree list --repo "id:$repo_id" --json)"
printf '%s' "$listing" | cj ok || refuse "orca worktree list 失敗"
# The task's worktree is the one on branch task/<issue>-*, or the one dispatch.sh named
# task-<issue>-* whatever branch it is on now (#1219: an engineer switched it to docs/… for
# a second PR). With --slug, the one on task/<issue>-<slug> or named task-<issue>-<slug>.
mapfile -t listed < <(printf '%s' "$listing" | cj worktrees "$prefix" "$issue")
found=() skipped=()
for row in "${listed[@]+"${listed[@]}"}"; do
  IFS=$'\t' read -r row_path row_branch row_folder _ <<<"$row"
  if [ -z "$slug" ] || [ "$row_branch" = "$prefix$slug" ] || [ "$row_folder" = "task-$issue-$slug" ]; then
    found+=("$row")
  # Another task of the same Issue, on its own task/<issue>-* branch: --slug chose this
  # one, so that one stays. Any other task-<issue>-* worktree not chosen is refused below.
  elif [ "$row_branch" = "${row_branch#"$prefix"}" ]; then
    skipped+=("$row_path（branch ${row_branch/#-/detached}）")
  fi
done
[ ${#found[@]} -le 1 ] || refuse "有多個 $prefix* 或 task-$issue-* worktree（用 --slug 指定）：${found[*]}"
# A task-<issue>-* worktree that is not the one chosen would be left behind with its
# terminals while the board says 完成 (#1219).
[ ${#skipped[@]} -eq 0 ] || refuse "worktree 沒有被選為要刪的：${skipped[*]}"
wt_branch="" wt_detached=0
if [ ${#found[@]} -eq 1 ]; then
  IFS=$'\t' read -r wt_path branch _ wt_id <<<"${found[0]}"
fi
# A worktree on a branch that is not task/<issue>-* (or detached): that branch is
# wt_branch, deleted too once it is in origin/<target>; the task branch is looked for as
# when there is no worktree (#1219).
if [ -n "$wt_path" ] && [ "$branch" = "${branch#"$prefix"}" ]; then
  if [ "$branch" = - ]; then wt_detached=1; else wt_branch="$branch"; fi
  branch=""
fi
if [ -z "$branch" ]; then
  if [ -n "$slug" ]; then
    git -C "$repo_root" show-ref --verify --quiet "refs/heads/$prefix$slug" && branch="$prefix$slug"
  else
    branch="$(git -C "$repo_root" for-each-ref --format='%(refname:short)' "refs/heads/$prefix*" | tr -d '\r')"
  fi
  case "$branch" in *$'\n'*) refuse "有多個 $prefix* branch（用 --slug 指定）" ;; esac
fi
[ -n "$branch" ] || [ -n "$pr" ] || refuse "找不到 $prefix$slug* 的 worktree 或 branch；用 --pr 指定 PR"

if [ -n "$pr" ]; then
  out="$(gh pr view "$pr" --repo "$GH_REPO" --json number,state,mergeCommit,headRefName,baseRefName,body)" || refuse "讀不到 PR #$pr"
  out="[$out]"
else
  out="$(gh pr list --repo "$GH_REPO" --head "$branch" --state merged --limit 1 --json number,state,mergeCommit,headRefName,baseRefName,body)" \
    || refuse "gh pr list 失敗"
fi
# The PR's body, for the evidence check below (#1545).
pr_json="$out"
[ "$(printf '%s' "$out" | cj get 0.state)" = MERGED ] || refuse "PR 尚未合併（${branch:-#$pr}）"
pr="$(printf '%s' "$out" | cj get 0.number)"
merge_sha="$(printf '%s' "$out" | cj get 0.mergeCommit.oid)" || refuse "PR #$pr 沒有 merge commit"
# The branch the PR merged into: its CI and its history are what is checked below (#332).
base_branch="$(printf '%s' "$out" | cj get 0.baseRefName)" || refuse "PR #$pr 讀不到目標分支（baseRefName）"
case "$base_branch" in '' | -* | /* | */ | *..* | *[!A-Za-z0-9._/-]*) refuse "PR #$pr 的目標分支名稱不合規則：$base_branch" ;; esac
case " master ${integration_branches[*]} " in
  *" $base_branch "*) ;;
  *) refuse "PR #$pr 的目標分支 $base_branch 不是 master 或長期整合分支（${integration_branches[*]:-目前沒有}）" ;;
esac
head_ref="$(printf '%s' "$out" | cj get 0.headRefName)"
# The PR's head stands in for a branch not found locally only when it is this task's:
# another task's branch is never deleted here.
ours=0
if [ -n "$slug" ]; then
  [ "$head_ref" = "$prefix$slug" ] && ours=1
else
  case "$head_ref" in "$prefix"*) ours=1 ;; esac
fi
[ -n "$branch" ] || [ "$ours" = 0 ] || branch="$head_ref"
[ "$head_ref" = "$branch" ] || [ "$allow_head_mismatch" = 1 ] \
  || refuse "PR #$pr 的 head 是 $head_ref，不是 ${branch:-$prefix$slug*}（確定要借用這個 PR 才加 --allow-pr-head-mismatch）"

# The Issue's AC lines (#1275; the rule is commitments.py's uncovered_ac): each one not
# ticked needs a commitment not kept yet of this Issue that names AC-<n> (or a range
# holding it, AC-1～3, #1675). Exit 5 names the ones that have none; a body or
# commitments file that cannot be read is no pass.
body="$(gh issue view "$issue" --repo "$GH_REPO" --json body)" || refuse "讀不到 #$issue 的本文（AC 沒有核對）"
logs_native="$(native "$data_dir/logs")" || refuse "資料目錄路徑轉不過來：$data_dir/logs"
rc=0
open_ac="$(printf '%s' "$body" | "$python" -X utf8 "$script_dir/commitments.py" ac "$logs_native" "$issue" 2>&1)" || rc=$?
open_ac="$(printf "%s" "$open_ac" | tr -d "\r" | tr "\n" " ")"
open_ac="${open_ac%" "}"
case "$rc" in
  0) ;;
  5)
    case "$open_ac" in *、*) them=它們 ;; *) them=它 ;; esac
    # Where the commitment goes and how it names the AC (PR #1279 review 2): one left on
    # the PR's page has the PR's number as its issue; a range counts (AC-1～3, #1675).
    report 5 "#$issue 的 $open_ac 沒勾，也沒有提到${them}的未兌現承諾（未刪除任何東西）。修法二選一：照 PR #$pr 的證據在 #$issue 本文勾掉；或在 #$issue（不是 PR 頁）留統籌承諾，文字寫出 AC-<n>（逐條或寫範圍「AC-1～3」），再以 bash tools/ops/commit.sh add --url <那則留言> 寫進承諾檔。改好後重跑"
    ;;
  2)
    # Python exits 2 too when it cannot open commitments.py itself (review suggestion 2).
    [ -f "$script_dir/commitments.py" ] || refuse "找不到 $script_dir/commitments.py，AC 沒有核對"
    refuse "承諾檔讀不到，AC 沒有核對：$open_ac"
    ;;
  *) refuse "AC 核對失敗（commitments.py ac exit $rc）：$open_ac" ;;
esac

out="$(gh run list --repo "$GH_REPO" --branch "$base_branch" --event push --workflow CI --limit 20 \
  --json headSha,status,conclusion)" || refuse "gh run list 失敗"
read -r mine newest <<<"$(printf '%s' "$out" | cj ci-state "$merge_sha")"
# A merge commit older than the branch's 20 newest runs (an Issue reopened for an AC after
# the merge, #542) is looked up by itself: its latest run, highest databaseId (#314).
if [ "$mine" = missing ]; then
  out="$(gh run list --repo "$GH_REPO" --branch "$base_branch" --event push --workflow CI \
    --commit "$merge_sha" --limit 20 --json databaseId,headSha,status,conclusion)" \
    || refuse "gh run list --commit 失敗"
  mine="$(printf '%s' "$out" | cj commit-ci "$merge_sha")"
fi
[ "$mine" = success ] || refuse "$base_branch 上 merge commit ${merge_sha:0:9} 的 CI 是 $mine，不是 success"
[ "$newest" != failure ] || refuse "$base_branch 最新一次 CI 是 failure，先修 $base_branch"

git -C "$repo_root" fetch --quiet origin "$base_branch" || refuse "git fetch origin $base_branch 失敗"
if [ -n "$branch" ] && git -C "$repo_root" show-ref --verify --quiet "refs/heads/$branch"; then
  git -C "$repo_root" merge-base --is-ancestor "refs/heads/$branch" "origin/$base_branch" \
    || refuse "本地 branch $branch 有不在 origin/$base_branch 的 commit"
fi
# The worktree's other branch (#1219): its HEAD must be in origin/<target> too; a detached
# worktree's HEAD the same way.
if [ -n "$wt_branch" ]; then
  git -C "$repo_root" merge-base --is-ancestor "refs/heads/$wt_branch" "origin/$base_branch" \
    || refuse "worktree $wt_path 上的 branch $wt_branch 有不在 origin/$base_branch 的 commit"
elif [ "$wt_detached" = 1 ]; then
  if [ -d "$wt_path" ]; then
    wt_head="$(git -C "$wt_path" rev-parse HEAD | tr -d '\r')" || refuse "讀不到 worktree 的 HEAD：$wt_path"
    git -C "$repo_root" merge-base --is-ancestor "$wt_head" "origin/$base_branch" \
      || refuse "worktree $wt_path 的 HEAD ${wt_head:0:9} 不在 origin/$base_branch"
  fi
fi

terminals=()
if [ -n "$wt_path" ]; then
  within "$PWD" "$wt_path" && refuse "目前目錄在要刪的 worktree 裡"
  within "$repo_root" "$wt_path" && refuse "這支腳本來自要刪的 worktree，請從 master checkout 執行"
  if [ -d "$wt_path" ]; then
    status="$(git -C "$wt_path" status --porcelain)" || refuse "讀不到 worktree 的 git status：$wt_path"
    [ -z "$(printf '%s' "$status" | tr -d '\r')" ] || refuse "worktree 有未 commit 的改動：$wt_path"
  fi
  listing="$(orca terminal list --json)"
  printf '%s' "$listing" | cj ok || refuse "orca terminal list 失敗"
  now_ms="$(($(date +%s) * 1000))"
  while read -r handle agent last; do
    [ -n "$handle" ] || continue
    [ "$handle" != "${ORCA_TERMINAL_HANDLE:-}" ] || refuse "worktree 的 terminal $handle 是本 session"
    if [ "$agent" != - ]; then
      orca terminal wait --terminal "$handle" --for tui-idle --timeout-ms 10000 --json | cj satisfied \
        || refuse "terminal $handle（$agent）不是閒置"
    elif [ $((now_ms - last)) -lt $((idle_seconds * 1000)) ]; then
      refuse "terminal $handle 在 $idle_seconds 秒內仍有輸出"
    fi
    terminals+=("$handle")
  done < <(printf '%s' "$listing" | cj terminals "$wt_path")
fi

# has_repo REASON: guard_dir refuses only for a .git inside, its last check. The text is
# guard's in coordinator_json.py; were it changed, the directory would be refused.
has_repo() { case "$1" in "裡面有 .git（"*) return 0 ;; esac; return 1; }
# extra_repos DIR: the repositories in it, a line each, or why one of them must stay (1).
extra_repos() {
  local d top out rc=0
  d="$(native "$1")" && top="$(native "$repo_root")" || { echo "路徑轉不過來：$1"; return 1; }
  out="$(cj extra-repos "$d" "$top" "$merge_sha")" || rc=1
  out="$(printf '%s' "$out" | tr -d '\r')"
  printf '%s' "${out:-沒有列出任何 repo}"
  [ "$rc" = 0 ] && [ -n "$out" ]
}
# same_repos DIR: nothing in it changed since the first check; else repos_why says what.
same_repos() {
  local again
  [ -n "${repos_in[$1]:-}" ] || return 0
  repos_why="$(guard_dir "$1")"
  has_repo "$repos_why" || { repos_why="${repos_why:-裡面的 .git 不見了}"; return 1; }
  again="$(extra_repos "$1")" && [ "$again" = "${repos_in[$1]}" ] && return 0
  repos_why="$again"
  return 1
}

# Read before anything is deleted: others_why is set when nothing says that what is named
# for this task is this project's, or something says it is another's (#1948, #1973).
others_why=""
not_ours "$issue" docker && others_why="$other_why"
extra_live=()
declare -A repos_in=()
repos_why=""
for dir in "${extra[@]+"${extra[@]}"}"; do
  reason="$(guard_dir "$dir")"
  if has_repo "$reason"; then
    repos_in[$dir]="$(extra_repos "$dir")" || refuse "--extra-dir $dir 裡的 repo 不能刪：${repos_in[$dir]}"
    reason=""
  fi
  [ -z "$reason" ] || refuse "--extra-dir $dir $reason"
  # A file is not checked for references (evidence_check looks under directories), so it is
  # no --extra-dir (PR #1554 review).
  [ -L "$dir" ] || [ ! -e "$dir" ] || [ -d "$dir" ] || refuse "--extra-dir $dir 不是目錄"
  if other_dir "$dir" "$issue"; then
    steps+=("extra_kept:$dir:$other_why")
    continue
  fi
  if [ -e "$dir" ] || [ -L "$dir" ]; then extra_live+=("$dir"); else steps+=("extra_absent:$dir"); fi
done
evidence_check

# --- close the Issue: every check above passed -------------------------------------
if [ "$base_branch" = master ]; then
  issue_close=not_needed
elif [ "$set_board" = 0 ]; then
  issue_close=skipped
else
  # A rerun (a delete step failed after the Issue was closed) finds it closed already and
  # goes on; a close that fails counts only when the Issue reads back closed. An
  # unreadable state is not "closed": the close is tried.
  issue_state() { gh issue view "$issue" --repo "$GH_REPO" --json state | cj get state; }
  if [ "$(issue_state)" = CLOSED ]; then
    issue_close=already_closed
  elif gh issue close "$issue" --repo "$GH_REPO" \
    --comment "PR #$pr 已合併進 $base_branch，merge commit ${merge_sha:0:9} 的 CI 綠（close_task.sh）" >/dev/null; then
    issue_close=closed
  elif [ "$(issue_state)" = CLOSED ]; then
    issue_close=closed
  else
    issue_close=failed
    refuse "gh issue close #$issue 失敗（PR #$pr 進 $base_branch，GitHub 不會自動關）"
  fi
fi

# --- delete ------------------------------------------------------------------------
for handle in "${terminals[@]+"${terminals[@]}"}"; do
  close_tab "$handle" || report 3 "terminal close 失敗，或關了以後還在：$handle"
  steps+=("terminal_closed:$handle")
done
if [ -n "$wt_path" ]; then
  if orca worktree rm --worktree "${wt_id:-id:$repo_id::$wt_path}" --force --json | cj ok; then
    steps+=("worktree_removed")
  else
    steps+=("worktree_rm_failed")
  fi
  git -C "$repo_root" worktree prune || report 3 "git worktree prune 失敗"
  steps+=("worktree_pruned")
  if [ -e "$wt_path" ]; then
    git -C "$repo_root" worktree list --porcelain | tr -d '\r' | grep -qixF "worktree $wt_path" \
      && report 3 "worktree 仍登錄在 git：$wt_path"
    reason="$(guard_dir "$wt_path" residual)"
    [ -z "$reason" ] || report 3 "殘留目錄 $wt_path $reason，未刪"
    remove_tree "$wt_path" residual || report 3 "殘留目錄刪不掉：$wt_path"
    steps+=("worktree_dir_removed")
  fi
fi
if [ -n "$branch" ] && git -C "$repo_root" show-ref --verify --quiet "refs/heads/$branch"; then
  if git -C "$repo_root" branch -D "$branch" >/dev/null; then
    steps+=("branch_deleted")
  elif branch_gone; then
    # orca worktree rm deletes the branch too, at times after the show-ref above (#290).
    steps+=("branch_already_gone")
  else
    report 3 "刪本地 branch 失敗：$branch"
  fi
fi
# The worktree's other branch (#1219), checked above to be in origin/<target>.
if [ -n "$wt_branch" ] && git -C "$repo_root" show-ref --verify --quiet "refs/heads/$wt_branch"; then
  if git -C "$repo_root" branch -D "$wt_branch" >/dev/null; then
    steps+=("worktree_branch_deleted:$wt_branch")
  elif branch_gone "$wt_branch"; then
    steps+=("worktree_branch_already_gone:$wt_branch")
  else
    report 3 "刪本地 branch 失敗：$wt_branch"
  fi
fi
other_task_branches
# The repositories once more, in every directory before the first goes (#2008): closing the
# terminals and the worktree took time, and an agent may have committed since.
for dir in "${extra_live[@]+"${extra_live[@]}"}"; do
  same_repos "$dir" || report 3 "--extra-dir $dir 裡的 repo 在核對後變了，暫存目錄都沒刪：$repos_why"
done
for dir in "${extra_live[@]+"${extra_live[@]}"}"; do
  # Named by hand: one that cannot be listed goes all the same. A link's target stays.
  [ -L "$dir" ] || contents_step extra_contents "$dir" || steps+=("extra_contents:$dir:unreadable")
  # Deleting the ones before took time too.
  same_repos "$dir" || report 3 "--extra-dir $dir 裡的 repo 在核對後變了，這個目錄沒刪：$repos_why"
  # residual: guard_dir without its .git checks, made just above; every other one stands.
  remove_tree "$dir" ${repos_in[$dir]:+residual} || report 3 "刪不掉 --extra-dir $dir"
  while IFS=$'\t' read -r kind path head; do
    [ -z "$kind" ] || steps+=("extra_${kind}_removed:$path${head:+:$head}")
  done <<<"${repos_in[$dir]:-}"
  steps+=("extra_removed:$dir")
done
scratchpad_cleanup
session_state_cleanup
# Docker resources named for the task (docker_cleanup in coordinator_lib.sh, #360): never
# fails the close; a dry run (--no-board) does not prune what other tasks share.
docker_prune=if-found
case " ${integration_branches[*]} " in *" $base_branch "*) docker_prune=docker-task ;; esac
[ "$set_board" = 1 ] || docker_prune=never
if [ -n "$others_why" ]; then
  steps+=("docker_kept:$others_why")
else
  docker_cleanup "$issue" "$docker_prune"
fi
host_sweep

# --- read back ---------------------------------------------------------------------
[ -z "$wt_path" ] || [ ! -e "$wt_path" ] || report 3 "讀回：worktree 目錄仍在 $wt_path"
[ -z "$branch" ] || branch_gone || report 3 "讀回：branch $branch 仍在或讀不到"
[ -z "$wt_branch" ] || branch_gone "$wt_branch" || report 3 "讀回：branch $wt_branch 仍在或讀不到"
for dir in "${extra_live[@]+"${extra_live[@]}"}"; do
  [ ! -e "$dir" ] && [ ! -L "$dir" ] || report 3 "讀回：$dir 仍在"
done

# --- the master index (#704; cbm_* in coordinator_lib.sh) ---------------------------
# The management checkout (repo_root) goes to the new origin/master by fast-forward, then
# its codebase-memory index is rebuilt and the files this merge changed are verified. A
# failure is exit 3 with the cleanup steps above in "steps"; rerun with --pr <n>.
if [ "$base_branch" != master ]; then
  steps+=("index_skipped:base_$base_branch")
elif [ "$set_board" = 0 ]; then
  steps+=("index_skipped:no_board")
else
  checkout_fast_forward || report 3 "管理 checkout 更新：$cbm_error"
  steps+=("checkout_updated:$(git -C "$repo_root" rev-parse HEAD | tr -d '\r')")
  index_paths="$(cbm_merge_paths "$merge_sha")" || report 3 "索引步驟：讀不到 merge commit ${merge_sha:0:9} 改到的檔案"
  if [ -z "$index_paths" ]; then
    # A merge that only deleted files: the rebuild still runs, there is nothing to verify.
    # cbm_rebuild lists index_waited:<seconds> in cbm_steps when it waited (#766).
    cbm_steps=()
    cbm_rebuild || { steps+=("${cbm_steps[@]+"${cbm_steps[@]}"}"); report 3 "索引步驟：$cbm_error"; }
    steps+=("${cbm_steps[@]+"${cbm_steps[@]}"}" "index_rebuilt" "index_fresh:0")
  else
    cbm_ensure rebuilt "$index_paths" || { steps+=("${cbm_steps[@]+"${cbm_steps[@]}"}"); report 3 "索引步驟：$cbm_error"; }
    steps+=("${cbm_steps[@]}")
  fi
fi

# --- the memory directory (#705; memory_check in coordinator_lib.sh) -----------------
# Read only, after the cleanup and the index: a memory this task made stale fails here,
# and the coordinator fixes it once the task is closed (docs/ops/COORDINATOR_REFERENCE.md
# 記憶的檢查). Exit 3 with every step above in "steps", the board as it was; rerun with
# --pr <n> after.
if memory_check; then
  steps+=("memory_ok")
else
  printf '%s\n' "$memory_out" >&2
  report 3 "記憶檢查失敗：${memory_failures:-$memory_out}；改好記憶後續跑 bash tools/ops/close_task.sh $issue${slug:+ --slug $slug} --pr $pr${waiver:+ --no-evidence-needed $(printf '%q' "$waiver")}"
fi

# The notice a closed research Issue owes (#1918): recorded last, when every step a failure
# of which means a rerun (exit 1, 3, 5) is behind. Never fails the close.
close_notify() {
  local out
  [ "$set_board" = 1 ] || return 0
  if out="$("$python" -X utf8 "$script_dir/close_notify.py" add "$issue" --logs "$logs_native" 2>&1)"; then
    [ -z "$out" ] || steps+=("$out")
    return 0
  fi
  out="$(printf '%s\n' "$out" | tail -n 1)"
  steps+=("close_notify_failed:$out")
  echo "結案通知沒有記下（結案不受影響）：$out；補記：python3.12 tools/ops/close_notify.py add $issue" >&2
}

if [ "$set_board" = 1 ]; then
  board="$(board_set "$issue" 完成)" || { board=failed; close_notify; report 4 "看板未設成完成，請手動設定"; }
else
  board=skipped
fi
close_notify
report 0
exit 1 # not reached: report exits
}
