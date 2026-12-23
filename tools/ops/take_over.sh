#!/usr/bin/env bash
# A new coordinator's mechanical take-over steps in one run (Issue #534; docs/COORDINATOR.md
# 統籌 session): the handover text (docs/ops/COORDINATOR_REFERENCE.md 開啟命令, #850) names
# this script instead of listing the steps, so none
# is left to the model's memory. The handbook's account of the steps is in
# docs/ops/COORDINATOR_REFERENCE.md 接手腳本的步驟 (#828). In order, each read back before
# the next:
#   heartbeat   patrol.sh --heartbeat-only --take-over: the heartbeat names this session
#               and terminal, so the monitor and the wake listener wake this one
#   listener    wake_listener_start.sh (kept when one runs)
#   comment     on #1 through comment.sh: "回報：統籌 session 更換：<handle>／<session>",
#               with the commitments not kept yet
#   row         the one list line under "## 現任統籌" of #1's body replaced (every other
#               byte as it was), then the body read back and compared
#   close       the old coordinator terminal: orca terminal read prints its last screen and
#               draft (a line more when the draft has text); orca terminal wait --for
#               tui-idle starts in the background, then one short fixed text is sent so
#               a turn ends (#806). After satisfied:true end_session.py ends the claude in it
#               with /exit (#1761: Orca opens a tab closed over background work again), and
#               only then the whole tab is closed (orca terminal close --tab) and read back
#               as gone. A deploy.sh, close_task.sh or dispatch.sh still running under the old
#               claude, a menu already open, a screen it does not know, or a read, send or wait that fails closes
#               nothing. A Codex session is closed as it is; one that has ended already (a run
#               going on) gets no text
#               (skipped with --no-old-terminal). Then, with the old terminal closed or
#               --no-old-terminal, the old session (the heartbeat's when the run began) is
#               appended to <data>/logs/retired-coordinators.jsonl, unless it is there
#               already (#1676): agent_guard.cjs refuses its every tool call and
#               coordinator_agent.sh its resume, when Orca restores the closed terminal.
#               A close that fails writes nothing; a list that cannot be written fails close
#   relisten    wake_listener_start.sh again, then --status: a listener that ran before the
#               take-over must stop answering within TAKE_OVER_LISTENER_WAIT seconds first
#               (on Windows it ends with the old terminal, docs/ops/MONITOR.md); one that
#               still answers is stopped (kill) and waited for when it is this checkout's
#               (on macOS it outlives the terminal, #997: lsof finds the one process on the
#               port, ps its command line: $script_dir/wake_listener.py with this run's
#               --data-dir and --port; the start after it is tried again while the port
#               is in TIME_WAIT, up to TAKE_OVER_REBIND_WAIT seconds), else the step
#               fails naming the PID and command line. One this run started is kept;
#               --from relisten neither waits nor stops one (skipped with
#               --no-old-terminal)
#   commitments the commitments not kept yet (commit.sh list)
#   closed      the Issues and PRs closed in the last 48 hours (#713): every merged PR's
#               merge commit has green CI (the CI workflow's push run) and no worktree or
#               local branch is left (an Issue's task/<n>-* too, and a worktree directory
#               task-<n>-*, detached or not); an Issue closed as completed has every
#               AC line of its body ticked or named by a commitment not kept yet, one
#               by one or in a range such as AC-1～3 (#1275, #1675, commitments.py
#               uncovered_ac); one line per Issue or PR with something
#               wrong or not read, one for the rest (closed_check in
#               coordinator_json.py). One gh call per page of 100, at most 3 (#787):
#               one report for all; more than 300, a page that cannot be read, or
#               anything else not read prints as "未查完", never as fine. It never
#               fails the run: the coordinator acts on what it prints
#   memory      memory_check.py on the Claude Code memory directory (read only, #705;
#               $STOCK_MEMORY_DIR or the one Claude Code keeps for this repo): a failure
#               names the memory and the check; the coordinator fixes it and goes on
#               --from memory (docs/ops/COORDINATOR_REFERENCE.md 記憶的檢查)
# A step that fails stops the run: nothing after it is done, and the steps already done are
# printed with the command that goes on from the failed one (--from). The last line is
# JSON: {"ok", "done": [steps], "failed": step or null, "reason", "comment_url"}.
#
# What is printed (#1836): the old terminal's screen and draft, what ran under its claude,
# the retired list's line, the commitments past due (the others counted), the closed and
# memory steps' reports, stderr, and all a failed step wrote. What a step that went well
# says besides (the heartbeat, the listener's start and restart, the comment, #1's row, the
# commitments not due) goes with all of the above to <data>/logs/take-over-<session id>.log,
# named on the line before the JSON; when that file cannot be written it is printed instead.
#
# OLD_HANDLE must be the terminal the heartbeat names (another session's), so no other
# terminal is closed. The first step overwrites the heartbeat, so the run keeps what it
# named, and whether a listener ran before it, in <data>/logs/take-over-<session id>.json;
# a run with --from reads that instead and is refused without it. The file goes when every
# step is done.
#
# Usage: take_over.sh OLD_HANDLE|--no-old-terminal [options]
#   OLD_HANDLE         the old coordinator terminal, as the heartbeat names it
#   --no-old-terminal  it no longer exists: the close step is skipped
#   --from STEP        start at STEP (heartbeat, listener, comment, row, close, relisten,
#                      commitments, closed, memory)
#                      after a run stopped there; from row on, --comment-url is needed
#   --comment-url URL  the #1 comment an earlier run posted (it printed it)
#   --session-id ID    default $CLAUDE_CODE_SESSION_ID or $CODEX_THREAD_ID
#   --terminal H       this session's terminal, default $ORCA_TERMINAL_HANDLE
#   --data-dir DIR     default $STOCK_DATA_DIR, then $HOME/<data_dir_name> (docs/ops/WORKFLOW_CONFIG.md)
#   --python EXE       default $STOCK_PYTHON, then this checkout's .venv, then python3
#   --closed-only      run the closed step alone and nothing else: no handle, no session,
#                      nothing written; only --python goes with it (exit 0, or 2
#                      without Python)
# Exit: 0 every step done; 1 a step failed (see the output); 64 bad arguments, or an
#   OLD_HANDLE the heartbeat (or the record) does not name (nothing done); 2 no Python.
# Test hooks: PATROL_NOW (epoch seconds), TAKE_OVER_LISTENER_WAIT (seconds the old
#   terminal's listener gets to stop after the close, default 10), TAKE_OVER_CLOSED_HOURS
#   (the closed step's window, default 48), TAKE_OVER_CLOSE_WAIT (seconds the close step
#   waits for the old terminal to turn idle after its text, default 600: the old session
#   may compact first), TAKE_OVER_CLOSE_SETTLE (seconds between starting that wait and
#   sending the text, default 2), TAKE_OVER_EXIT_WAIT (seconds the old claude gets to end
#   after /exit, default 60), TAKE_OVER_LSOF, TAKE_OVER_PS, TAKE_OVER_KILL (the
#   commands relisten finds and stops the old listener with, default lsof, ps, kill),
#   TAKE_OVER_REBIND_WAIT (seconds the start after that stop is tried again, default 60),
#   WAKE_LISTENER_PORT (the listener's port, as wake_listener_start.sh takes it).
set -u
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$script_dir/coordinator_lib.sh"

steps_all=(heartbeat listener comment row close relisten commitments closed memory)
session_id="${CLAUDE_CODE_SESSION_ID:-${CODEX_THREAD_ID:-}}" handle="${ORCA_TERMINAL_HANDLE:-}" old="" from=heartbeat comment_url=""
old_given=0 closed_only=0 take_over_args=0
while [ $# -gt 0 ]; do
  case "$1" in
    -h | --help) awk 'NR > 1 && !/^#/ { exit } NR > 1' "${BASH_SOURCE[0]}"; exit 0 ;;
    --closed-only) closed_only=1; shift ;;
    --no-old-terminal) [ "$old_given" = 0 ] || die "舊 handle 只能給一個" 64; old_given=1; old=""; shift ;;
    --from | --comment-url | --session-id | --terminal | --data-dir | --python)
      [ $# -ge 2 ] || die "$1 needs a value" 64
      [ "$1" = --python ] || take_over_args=1
      case "$1" in
        --from) from="$2" ;;
        --comment-url) comment_url="$2" ;;
        --session-id) session_id="$2" ;;
        --terminal) handle="$2" ;;
        --data-dir) data_dir="$2" ;;
        --python) python="$2" ;;
      esac
      shift 2
      ;;
    -*) die "unknown argument: $1" 64 ;;
    *)
      [ "$old_given" = 0 ] || die "舊 handle 只能給一個：$1" 64
      # An empty handle would read as --no-old-terminal (PR #535 review 1).
      [ -n "$1" ] || die "舊 handle 是空字串；舊 terminal 已不存在時明寫 --no-old-terminal" 64
      old_given=1
      old="$1"
      shift
      ;;
  esac
done

# closed_check: the closed step's report (see the header). Prints; always returns 0.
closed_check() {
  local hours="${TAKE_OVER_CLOSED_HOURS:-48}" since dir query wt="" br="" rc=0
  local page=0 cursor="" where="" failed="" n search logs
  local -a after=()
  since="$(epoch_fmt "$((${PATROL_NOW:-$(date -u +%s)} - hours * 3600))")"
  dir="$(mktemp -d)" || { echo "關閉單核對：未查完（建不了暫存目錄）"; return 0; }
  git -C "$repo_root" worktree list --porcelain >"$dir/worktrees" && wt="$dir/worktrees"
  git -C "$repo_root" for-each-ref --format='%(refname:short)' refs/heads/ >"$dir/branches" \
    && br="$dir/branches"
  query="$(cj closed-query)"
  # Sorted by creation time, which never changes: without a sort the search is by best
  # match, ties fall in any order from one call to the next and a page repeats one the
  # page before had (PR #788 review). One closed while the pages are read still moves
  # the others along: closed-check's count then says 未查完.
  search="repo:$GH_REPO is:closed closed:>=$since sort:created-asc"
  # Page after page by the search cursor (#787): closed-next prints none after the last
  # page there is or the last one read (CLOSED_PAGES), and closed-check says 未查完 when
  # the search goes on. A page that cannot be read leaves the whole report unread: the
  # pages before it are not taken as complete.
  while :; do
    page=$((page + 1))
    # The first page keeps its words of before paging; later ones name the page.
    [ "$page" -gt 1 ] && where="第 $page 頁 "
    # ${after[@]+...}: an empty array is unbound under set -u before bash 4.4.
    if ! gh api graphql -f q="$search" -f query="$query" ${after[@]+"${after[@]}"} \
      >"$dir/page.$page"; then
      failed="${where}gh api graphql 失敗"
      break
    fi
    rc=0
    cursor="$(cj closed-next "$page" <"$dir/page.$page")" || rc=$?
    case "$rc" in
      0) ;;
      3) failed="${where}GraphQL 的回答沒有 data.search"; break ;;
      4) failed="${where}說有下一頁卻沒有游標"; break ;;
      # A Python error: its traceback is on stderr.
      *) failed="${where}closed-next 失敗，exit $rc"; break ;;
    esac
    [ -n "$cursor" ] || break
    after=(-f after="$cursor")
  done
  if [ -n "$failed" ]; then
    echo "關閉單核對：未查完（${failed}；gh 呼叫 $page 次）"
  else
    rc=0
    # The commitments file the AC lines are checked against (#1275), read only; a path
    # that cannot be spelt for Python is "", which closed-check says it did not read.
    logs="$(native "$data_dir/logs")" || logs=""
    # Page by page in order, not by file name (page.10 sorts before page.2).
    for ((n = 1; n <= page; n++)); do cat "$dir/page.$n"; done \
      | cj closed-check "$since" "$wt" "$br" "$logs" || rc=$?
    case "$rc" in
      0) ;;
      3) echo "關閉單核對：未查完（GraphQL 的回答沒有 data.search；gh 呼叫 $page 次）" ;;
      # A Python error: its traceback is on stderr.
      *) echo "關閉單核對：未查完（closed-check 失敗，exit $rc；gh 呼叫 $page 次）" ;;
    esac
  fi
  rm -rf -- "$dir"
  return 0
}
if [ "$closed_only" = 1 ]; then
  [ "$old_given" = 0 ] && [ "$take_over_args" = 0 ] \
    || die "--closed-only 只能和 --python 一起用（不要舊 handle、--from、--comment-url、--session-id、--terminal、--data-dir）" 64
  find_python
  closed_check
  exit 0
fi
[ "$old_given" = 1 ] || die "要給舊統籌的 terminal handle，或 --no-old-terminal" 64
case "$session_id" in '' | *[!A-Za-z0-9_-]*) die "--session-id（或 CLAUDE_CODE_SESSION_ID、CODEX_THREAD_ID）必填，只能有英數、_、-" 64 ;; esac
case "$handle" in '' | -* | *[!A-Za-z0-9_-]*) die "--terminal（或 ORCA_TERMINAL_HANDLE）必填，只能有英數、_、-，不能以 - 開頭" 64 ;; esac
if [ -n "$old" ]; then
  case "$old" in -* | *[!A-Za-z0-9_-]*) die "舊 handle 只能有英數、_、-，不能以 - 開頭：$old" 64 ;; esac
  [ "$old" != "$handle" ] || die "舊 handle 是這個 session 自己的 terminal：$old" 64
fi
start=-1
for i in "${!steps_all[@]}"; do [ "${steps_all[$i]}" = "$from" ] && start=$i; done
[ "$start" -ge 0 ] || die "--from 要是 ${steps_all[*]} 其中之一：$from" 64
url_re="^https://github\\.com/${wf_gh_repo//./\\.}/issues/$wf_governance_issue#issuecomment-([0-9]+)\$"
if [ "$start" -gt 2 ]; then
  [[ "$comment_url" =~ $url_re ]] || die "--from $from 要給前一次貼的 #1 留言連結 --comment-url（…/issues/1#issuecomment-<id>）" 64
elif [ -n "$comment_url" ]; then
  die "--comment-url 只在 --from row 之後用；comment 步驟會貼新的留言" 64
fi
find_python
logs="$data_dir/logs"
now="${PATROL_NOW:-$(date -u +%s)}"
heartbeat="$logs/coordinator-heartbeat.json"
handle_re='^[A-Za-z0-9_][A-Za-z0-9_-]*$'

# The old handle must be the terminal the heartbeat names, so no other terminal (an
# engineer's waiting for a review) is closed (PR #535 review 2). The heartbeat is
# overwritten by the first step, so what it named is kept in the run's record, which a
# run going on with --from reads instead; the record goes when every step is done.
# The old session id is kept there too (#1676): the close step retires it.
record="$logs/take-over-$session_id.json"
rec_old="" rec_listener="" rec_old_session=""
if [ -f "$record" ]; then
  rec_old="$(cj get old_handle <"$record" 2>/dev/null)" || rec_old=""
  rec_listener="$(cj get listener <"$record" 2>/dev/null)" || rec_listener=""
  rec_old_session="$(cj get old_session <"$record" 2>/dev/null)" || rec_old_session=""
elif [ "$start" = 0 ]; then
  hb_session=""
  [ -f "$heartbeat" ] && { hb_session="$(cj get session_id <"$heartbeat" 2>/dev/null)" || hb_session=""; }
  if [ -n "$hb_session" ] && [ "$hb_session" != "$session_id" ]; then
    rec_old="$(cj get terminal_handle <"$heartbeat" 2>/dev/null)" || rec_old=""
    rec_old_session="$hb_session"
  fi
elif [ -n "$old" ]; then
  die "續跑（--from $from）要有前一次記下的舊 handle，找不到 $record；未做任何步驟" 64
fi
[[ "$rec_old" =~ $handle_re ]] || rec_old=""
[[ "$rec_old_session" =~ $handle_re ]] && [ "$rec_old_session" != "$session_id" ] || rec_old_session=""
case "$rec_listener" in running | started) ;; *) rec_listener="" ;; esac
if [ -n "$old" ] && [ "$old" != "$rec_old" ]; then
  die "給的舊 handle $old 不是心跳記的舊統籌 terminal（${rec_old:-心跳沒有記別的 session 的 terminal}），未做任何步驟；照心跳給，舊 terminal 已不存在時用 --no-old-terminal" 64
fi
write_record() {
  local tmp="$record.tmp.$$"
  printf '{"session_id":"%s","old_handle":"%s","old_session":"%s","listener":"%s","written_at":"%s"}\n' \
    "$session_id" "$rec_old" "$rec_old_session" "$rec_listener" "$(epoch_fmt "$now")" >"$tmp" \
    && mv -f "$tmp" "$record" && [ "$(cj get old_handle <"$record" 2>/dev/null)" = "$rec_old" ] \
    || { rm -f "$tmp"; return 1; }
}

# retire: the old session appended to the retired list (#1676; the format is in
# docs/ops/COORDINATOR_REFERENCE.md 退役清單), one line written with one append and read
# back; a session the list has already is not written again. No old session known (no
# other session's heartbeat when the run began, or a record of a run before #1676): one
# line says so and nothing is written. Returns 1 when the list cannot be written.
# retired_at is the time of the write (PATROL_NOW in the tests), not the run's start: the
# close waits up to TAKE_OVER_CLOSE_WAIT seconds first (PR #1681 review 4). A list whose
# last byte is not a newline (a row added by hand without one) gets one first, so the new
# row is a line of its own that agent_guard.cjs can read (review 3).
retired="$logs/retired-coordinators.jsonl"
retire() {
  local line lead=""
  if [ -z "$rec_old_session" ]; then
    say "退役清單：未寫（不知道前任的 session id：接手開始時心跳沒有記別的 session）"
    return 0
  fi
  if [ -f "$retired" ] && grep -q -E "(^|[{,])[[:space:]]*\"session_id\"[[:space:]]*:[[:space:]]*\"$rec_old_session\"" "$retired" 2>/dev/null; then
    say "退役清單：$rec_old_session 已在 $retired"
    return 0
  fi
  line="$(printf '{"session_id":"%s","terminal_handle":"%s","successor_session_id":"%s","successor_terminal_handle":"%s","retired_at":"%s"}' \
    "$rec_old_session" "$rec_old" "$session_id" "$handle" "$(epoch_fmt "${PATROL_NOW:-$(date -u +%s)}")")"
  [ -s "$retired" ] && [ -n "$(tail -c 1 "$retired" 2>/dev/null)" ] && lead=$'\n'
  printf '%s%s\n' "$lead" "$line" >>"$retired" 2>/dev/null && grep -q -F -x -- "$line" "$retired" 2>/dev/null || return 1
  say "退役清單：$rec_old_session（${rec_old:-terminal 未記}）由 $handle 接手（$retired）"
}

work="$(mktemp -d)" || die "建不了暫存目錄" 2
trap 'rm -rf -- "$work"' EXIT

# The run's log (#1836), appended to by a run going on with --from. say TEXT: printed and
# logged; note TEXT: logged only, printed when it cannot be; quiet COMMAND...: its stdout
# as note when it went well, as say when it failed, its stderr printed either way.
log="$logs/take-over-$session_id.log"
if ! printf '=== take_over.sh %s --from %s（%s）\n' "${old:---no-old-terminal}" "$from" "$(epoch_fmt "$now")" \
  2>/dev/null >>"$log"; then
  echo "take_over：日誌檔寫不進去（$log），全部印在這裡"
  log=""
fi
keep() { [ -n "$log" ] && printf '%s\n' "$1" 2>/dev/null >>"$log"; }
say() { printf '%s\n' "$1"; keep "$1" || true; }
note() { keep "$1" || printf '%s\n' "$1"; }
restart_note() { note "$1"; restart_said+="$1"$'\n'; }
quiet() {
  local rc=0
  "$@" >"$work/quiet.out" 2>"$work/quiet.err" || rc=$?
  if [ -s "$work/quiet.out" ]; then
    if [ "$rc" = 0 ]; then note "$(cat "$work/quiet.out")"; else say "$(cat "$work/quiet.out")"; fi
  fi
  if [ -s "$work/quiet.err" ]; then cat "$work/quiet.err" >&2; keep "$(cat "$work/quiet.err")" || true; fi
  return "$rc"
}

done_steps=() reason=""
report() {
  local ok="$1" failed="$2" list="" s
  for s in "${done_steps[@]+"${done_steps[@]}"}"; do list+="${list:+,}$(json_str "$s")"; done
  if [ "$ok" = true ]; then
    echo "take_over：全部完成：${done_steps[*]}${log:+；完整輸出：$log}"
  else
    echo "take_over：已完成：${done_steps[*]:-（無）}；失敗：$failed（$reason）" >&2
    local again="bash tools/ops/take_over.sh ${old:---no-old-terminal} --from $failed"
    [ -n "$comment_url" ] && again+=" --comment-url $comment_url"
    echo "take_over：修好原因後續跑：$again" >&2
    [ -z "$log" ] || echo "take_over：完整輸出：$log" >&2
    keep "take_over：失敗：$failed（$reason）；續跑：$again" || true
  fi
  printf '{"ok":%s,"done":[%s],"failed":%s,"reason":%s,"comment_url":%s}\n' "$ok" "$list" \
    "$([ -n "$failed" ] && json_str "$failed" || echo null)" \
    "$([ -n "$reason" ] && json_str "$reason" || echo null)" \
    "$([ -n "$comment_url" ] && json_str "$comment_url" || echo null)"
}
restart_said=""
fail() {
  reason="$2"
  # What the listener's restart said went to the log only: a failed step prints it (#1836).
  [ -z "$log" ] || [ -z "$restart_said" ] || printf '%s' "$restart_said" >&2
  report false "$1"
  exit 1
}

# end_session COMMAND [options]: end_session.py on the old terminal; end_why: its reason.
end_session() {
  local command="$1"
  shift
  "$python" -X utf8 "$script_dir/end_session.py" "$command" "$old" "$rec_old_session" "$@" \
    2>"$work/end.err" | tr -d '\r'
  return "${PIPESTATUS[0]}"
}
end_why() { tr -d '\r' <"$work/end.err" | tail -n 1; }

listener_up() { bash "$script_dir/wake_listener_start.sh" --status >/dev/null 2>&1; }
listener_wait="${TAKE_OVER_LISTENER_WAIT:-10}"
close_wait="${TAKE_OVER_CLOSE_WAIT:-600}" close_settle="${TAKE_OVER_CLOSE_SETTLE:-2}"
exit_wait="${TAKE_OVER_EXIT_WAIT:-60}"
# A wait that is not a whole number would make a [ -ge ] test fail as "not yet", and the
# wait after relisten's kill would go on for ever (PR #999 review): refused before any step.
for n in "$close_wait" "$close_settle" "$listener_wait" "$exit_wait"; do
  case "$n" in '' | *[!0-9]*) die "TAKE_OVER_CLOSE_WAIT、TAKE_OVER_CLOSE_SETTLE、TAKE_OVER_LISTENER_WAIT、TAKE_OVER_EXIT_WAIT 要是秒數（整數）：$n" 64 ;; esac
done
[ "$close_wait" -gt 0 ] || die "TAKE_OVER_CLOSE_WAIT 要大於 0" 64
# listener_gone: the listener that ran before the take-over (the old terminal's) stops with
# that terminal; wait for it before starting a new one, else the start finds the dying one
# answering and starts nothing. Fails when it still answers after the wait: then it may be
# no listener of the old terminal, or one that ends later and leaves none (PR #535 review 3).
listener_gone() {
  local waited=0
  while listener_up; do
    [ "$waited" -lt "$listener_wait" ] || return 1
    sleep 1
    waited=$((waited + 1))
  done
}
# listener_restart: on macOS the listener outlives the terminal that started it (nohup
# leaves it to launchd, #997), so one that still answers after listener_gone is stopped
# when it is this checkout's: the one process that LISTENs on the port runs
# $script_dir/wake_listener.py with this run's --data-dir and --port. Anything else (no
# lsof or ps, as in Git Bash; no process or more than one; another program, checkout,
# data directory or port; one that still answers or holds the port TAKE_OVER_LISTENER_WAIT
# seconds after the kill) returns 1 with restart_why naming the PID and command line it
# found; only this checkout's listener is ever stopped.
listener_port="$wf_wake_listener_port"
lsof_cmd="${TAKE_OVER_LSOF:-lsof}" ps_cmd="${TAKE_OVER_PS:-ps}" kill_cmd="${TAKE_OVER_KILL:-kill}"
restart_why="" restart_killed=0
listener_restart() {
  local pids pid cmdline started word prev="" script_ok=0 dir_ok=0 port_ok=0
  local -a words=()
  local want="$script_dir/wake_listener.py（--data-dir $data_dir --port $listener_port）"
  if is_windows || ! command -v "$lsof_cmd" >/dev/null 2>&1 || ! command -v "$ps_cmd" >/dev/null 2>&1; then
    restart_why="找不到 lsof／ps，認不出埠 $listener_port 的占用者"
    return 1
  fi
  pids="$("$lsof_cmd" -t -nP -iTCP:"$listener_port" -sTCP:LISTEN 2>/dev/null | sort -u)"
  if [ -z "$pids" ]; then
    restart_why="埠 $listener_port 上找不到 LISTEN 的程序"
    return 1
  fi
  if [ "$(printf '%s\n' "$pids" | wc -l)" -ne 1 ]; then
    restart_why="埠 $listener_port 上 LISTEN 的程序不只一個：PID $(printf '%s' "$pids" | tr '\n' ' ')"
    return 1
  fi
  pid="$pids"
  cmdline="$("$ps_cmd" -p "$pid" -o command= 2>/dev/null | sed 's/[[:space:]]*$//')"
  started="$("$ps_cmd" -p "$pid" -o lstart= 2>/dev/null | sed 's/^[[:space:]]*//; s/[[:space:]]*$//')"
  # Word by word (read -a: no glob): a path with a space in it is not recognised, so
  # nothing is stopped.
  read -ra words <<<"$cmdline"
  for word in ${words[@]+"${words[@]}"}; do
    [ "$word" = "$script_dir/wake_listener.py" ] && script_ok=1
    [ "$prev" = --data-dir ] && [ "$word" = "$data_dir" ] && dir_ok=1
    [ "$prev" = --port ] && [ "$word" = "$listener_port" ] && port_ok=1
    prev="$word"
  done
  if [ "$script_ok$dir_ok$port_ok" != 111 ]; then
    restart_why="埠 $listener_port 上的 PID $pid（命令列：${cmdline:-讀不到}）不是本 checkout 的 wake listener $want"
    return 1
  fi
  restart_note "舊 wake listener：PID $pid（啟動於 ${started:-讀不到}；$cmdline），停止後重啟"
  if ! "$kill_cmd" "$pid"; then
    restart_why="kill $pid 失敗（命令列：$cmdline）"
    return 1
  fi
  restart_killed=1
  # /health stops answering before the dying process lets the port go: a start then
  # cannot bind it (seen on macOS, #997 AC-3), so the port must be free too.
  local waited=0
  while listener_up || [ -n "$("$lsof_cmd" -t -nP -iTCP:"$listener_port" -sTCP:LISTEN 2>/dev/null)" ]; do
    if [ "$waited" -ge "$listener_wait" ]; then
      restart_why="kill $pid 後 $listener_wait 秒仍在回應或仍占著埠 $listener_port（命令列：$cmdline）"
      return 1
    fi
    sleep 1
    waited=$((waited + 1))
  done
}

# listener_rebind: the start after listener_restart. The killed listener answered every
# /health first and closed those connections, so the port sits in TIME_WAIT for a while
# (30 seconds on macOS) and wake_listener.py, which binds it alone (no SO_REUSEADDR),
# cannot have it yet (#997 AC-3): a start that says so (綁不到, Address already in use) is
# tried again every second up to TAKE_OVER_REBIND_WAIT seconds (default 60). Any other
# failure (no token, another program on the port) fails at once with its output. Only
# the last try's output is printed.
rebind_wait="${TAKE_OVER_REBIND_WAIT:-60}" rebind_out=""
case "$rebind_wait" in '' | *[!0-9]*) die "TAKE_OVER_REBIND_WAIT 要是秒數（整數）：$rebind_wait" 64 ;; esac
listener_rebind() {
  local waited=0 rc
  while :; do
    rc=0
    rebind_out="$(bash "$script_dir/wake_listener_start.sh" 2>&1)" || rc=$?
    [ "$rc" = 0 ] && { note "$rebind_out"; return 0; }
    # Only the port not free yet is waited for: exit 2 (another program answers on the
    # port) or any other exit 1 changes nothing on a second try.
    [ "$rc" = 1 ] && [ "$waited" -lt "$rebind_wait" ] || return 1
    case "$rebind_out" in *綁不到* | *'Address already in use'*) ;; *) return 1 ;; esac
    [ "$waited" = 0 ] && restart_note "新 wake listener 還綁不到埠 $listener_port（舊的連線還在 TIME_WAIT），每秒重試，最多 $rebind_wait 秒"
    sleep 1
    waited=$((waited + 1))
  done
}

for step in "${steps_all[@]:$start}"; do
  case "$step" in
    heartbeat)
      write_record || fail heartbeat "寫不了接手記錄 $record"
      quiet bash "$script_dir/patrol.sh" --heartbeat-only --take-over --session-id "$session_id" \
        --terminal "$handle" --data-dir "$data_dir" --python "$python" \
        || fail heartbeat "patrol.sh --heartbeat-only 失敗"
      [ "$(cj get session_id <"$logs/coordinator-heartbeat.json" 2>/dev/null)" = "$session_id" ] \
        && [ "$(cj get terminal_handle <"$logs/coordinator-heartbeat.json" 2>/dev/null)" = "$handle" ] \
        || fail heartbeat "心跳檔讀回不是這個 session"
      ;;
    listener)
      # Whether a listener ran before this run (the old terminal's, most likely) or this
      # run starts one in this session's terminal decides what relisten waits for.
      if listener_up; then rec_listener=running; else rec_listener=started; fi
      write_record || fail listener "寫不了接手記錄 $record"
      quiet bash "$script_dir/wake_listener_start.sh" || fail listener "wake_listener_start.sh 失敗"
      listener_up || fail listener "wake_listener_start.sh 之後 --status 仍說 listener 沒在跑"
      ;;
    comment)
      list="$("$python" -X utf8 "$script_dir/commitments.py" list "$logs" "$now")" \
        || fail comment "讀不了承諾檔"
      {
        printf '回報：統籌 session 更換：%s／%s\n\n' "$handle" "$session_id"
        printf -- '- %s（台北）接手；' "$(epoch_fmt "$((now + 8 * 3600))" '%Y-%m-%d %H:%M')"
        if [ -n "$old" ]; then printf '前任 terminal `%s`。\n' "$old"; else printf '前任 terminal 已不存在。\n'; fi
        printf -- '- 由 `tools/ops/take_over.sh` 執行：心跳、wake listener、本留言、本文的現任統籌、關前任 terminal。\n'
        printf -- '- %s\n' "$(printf '%s\n' "$list" | head -n 1)"
        printf '%s\n' "$list" | tail -n +2
      } >"$work/comment.md" || fail comment "寫不了留言本文"
      posted="$(bash "$script_dir/comment.sh" 1 --body-file "$work/comment.md" --python "$python")" \
        || fail comment "comment.sh 失敗：#1 可能已有留言，續跑前先到 GitHub 確認"
      posted="$(printf '%s' "$posted" | tr -d '\r' | tail -n 1)"
      [[ "$posted" =~ $url_re ]] || fail comment "comment.sh 沒有回 #1 的留言連結：$posted"
      comment_url="$posted"
      note "#1 留言：$comment_url"
      ;;
    row)
      [[ "$comment_url" =~ $url_re ]] || fail row "沒有 #1 留言連結"
      cid="${BASH_REMATCH[1]}"
      checkout="$(native "$repo_root")" || checkout="$repo_root"
      at="$(epoch_fmt "$now" %Y-%m-%dT%H:%MZ)"
      row="- terminal \`$handle\`（管理 checkout \`$checkout\`），session \`$session_id\`；$at 接手（[$cid]($comment_url)）。"
      gh api "repos/$GH_REPO/issues/$wf_governance_issue" >"$work/issue.json" || fail row "讀不了 #1 本文"
      cj coordinator-row "$row" <"$work/issue.json" >"$work/body.json" 2>"$work/row.err" \
        || fail row "$(tr -d '\r' <"$work/row.err" | head -n 1)；#1 本文未修改"
      gh api "repos/$GH_REPO/issues/$wf_governance_issue" --method PATCH --input "$work/body.json" >/dev/null \
        || fail row "改 #1 本文失敗（可能已改，續跑前先到 GitHub 確認）"
      gh api "repos/$GH_REPO/issues/$wf_governance_issue" >"$work/readback.json" || fail row "讀回 #1 本文失敗"
      cj same-body "$work/body.json" <"$work/readback.json" || fail row "#1 本文讀回與送出的不同"
      note "#1 本文現任統籌：$row"
      ;;
    close)
      if [ -z "$old" ]; then
        # done keeps close:skipped: no terminal was closed; the list line above says
        # whether the old session was retired (PR #1681 review 5).
        retire || fail close "寫不進退役清單 $retired；修好後續跑 bash tools/ops/take_over.sh --no-old-terminal --from close --comment-url $comment_url"
        done_steps+=("close:skipped")
        continue
      fi
      # What the user may have left in the old terminal goes to this one's screen first
      # (docs/COORDINATOR.md 自動換手機制 4): its last screen and the draft, the unsent text
      # in Orca's input box, which the send below takes away (#806).
      orca terminal read --terminal "$old" --screen --limit 20 --json >"$work/old.json" 2>/dev/null \
        && cj ok <"$work/old.json" >/dev/null 2>&1 \
        || fail close "讀不了舊 terminal $old（orca terminal read 失敗，可能已不存在），未送短訊、未關；orca terminal list --json 確認它已不存在時，改跑 bash tools/ops/take_over.sh --no-old-terminal --from close --comment-url $comment_url"
      say "舊 terminal $old 的最後畫面："
      screen="$(cj get result.terminal.tail <"$work/old.json" 2>/dev/null | "$python" -X utf8 -c '
import json, sys
sys.stdout.reconfigure(newline="\n")
for line in json.load(sys.stdin): print("  |", line)' 2>/dev/null)" || screen="  （讀不到畫面）"
      say "$screen"
      draft="$(cj get result.terminal.draft <"$work/old.json" 2>/dev/null | tr -d '\r')" || draft=""
      if [ -z "$draft" ]; then
        say "舊 terminal $old 的 draft：（空）"
      else
        say "舊 terminal $old 的 draft："
        say "$(printf '%s\n' "$draft" | sed 's/^/  | /')"
        say "提示：舊 terminal 的輸入框有還沒送出的字（上面的 draft），可能是使用者留給舊統籌的話；關掉後讀不到，照 docs/COORDINATOR.md「自動換手機制」第 4 點處理"
      fi
      # A terminal already at its prompt before the take-over turns idle no more, and the
      # wait timed out (2026-11-14, 2026-11-16): one short turn ends in an idle (#806).
      # tui-idle sees only a change to idle, so the wait starts first, in the background,
      # and the text goes after close_settle seconds: a reply that ends before a wait
      # started after the send would leave nothing to see (PR #831 review 1). The wait
      # gets close_wait seconds: the old session may compact or think long first (review
      # 2). The old handle is the one the heartbeat named, never this session's terminal
      # (checked before any step).
      # What runs in it now: with the session ended already (an earlier run stopped after
      # that), no text would ever bring an idle. With a menu open on the screen read above (an
      # earlier run's /exit, say) no text goes either: its Enter would pick an option.
      runs="$(end_session state --screen "$work/old.json")" || fail close "$(end_why)，未送短訊、未關"
      if [ "$runs" != none ]; then
        orca terminal wait --terminal "$old" --for tui-idle --timeout-ms "$((close_wait * 1000))" \
          --json >"$work/wait.json" 2>/dev/null &
        wait_pid=$!
        sleep "$close_settle"
        out="$(orca terminal send --terminal "$old" --text "新統籌 $handle 已接手，要關閉這個 terminal。只回覆收到，不要呼叫工具。" \
          --enter --json 2>/dev/null)" && [ "$(printf '%s' "$out" | cj get result.send.accepted 2>/dev/null)" = true ] \
          || {
            kill "$wait_pid" 2>/dev/null
            wait "$wait_pid" 2>/dev/null
            fail close "對舊 terminal $old 送短訊失敗（orca terminal send 沒有 accepted:true），未關"
          }
        wait "$wait_pid"
        cj satisfied <"$work/wait.json" >/dev/null 2>&1 \
          || fail close "送短訊後 $close_wait 秒內舊 terminal $old 未回到閒置（orca terminal wait 沒有 satisfied:true），未關"
      fi
      if [ "$runs" = claude ]; then
        say "舊統籌的 claude 底下的程序（跟著它結束）："
        end_session end --seconds "$exit_wait" | tee -a "${log:-/dev/null}"
        [ "${PIPESTATUS[0]}" = 0 ] || fail close "$(end_why)，未關"
        say "舊統籌的 claude 已結束"
      fi
      close_tab "$old" || fail close "orca terminal close $old 失敗，或關了以後 orca terminal list 還有它"
      say "已關舊 terminal：$old"
      # The terminal is gone now: going on from here is --no-old-terminal (the read fails).
      retire || fail close "已關舊 terminal $old，但寫不進退役清單 $retired；修好後續跑 bash tools/ops/take_over.sh --no-old-terminal --from close --comment-url $comment_url（relisten 會記 skipped），之後再跑 bash tools/ops/wake_listener_start.sh：舊 terminal 的 listener 在 Windows 隨它結束"
      ;;
    relisten)
      if [ -z "$old" ]; then
        done_steps+=("relisten:skipped")
        continue
      fi
      # A listener this run started lives in this terminal and is kept. One that ran before
      # stops with the old terminal on Windows; on macOS it outlives it and is restarted
      # when it is this checkout's (listener_restart, #997). A run going on --from relisten
      # neither waits nor restarts: whoever runs it checked the listener that still answers.
      restarted=0
      if [ "$rec_listener" != started ] && [ "$from" != relisten ] && ! listener_gone; then
        if ! listener_restart; then
          [ "$restart_killed" = 1 ] \
            && fail relisten "停掉本 checkout 的舊 wake listener 後沒能重啟：$restart_why。查埠的占用者（docs/ops/MONITOR.md），確認後續跑（不再等待）"
          fail relisten "關掉舊 terminal $listener_wait 秒後，接手前就在跑的 wake listener 仍在回應，沒有停它：$restart_why。它可能不是舊 terminal 啟動的，或還沒結束，結束後就沒有 listener。查埠的占用者（docs/ops/MONITOR.md），確認後續跑（不再等待）"
        fi
        restarted=1
      fi
      if [ "$restarted" = 1 ]; then
        listener_rebind || fail relisten "停掉舊 listener 後新的 wake listener 起不來（埠還綁不到時重試到 $rebind_wait 秒）：$rebind_out"
      else
        quiet bash "$script_dir/wake_listener_start.sh" || fail relisten "wake_listener_start.sh 失敗"
      fi
      listener_up || fail relisten "wake_listener_start.sh 之後 --status 仍說 listener 沒在跑"
      restart_said=""
      ;;
    commitments)
      list="$("$python" -X utf8 "$script_dir/commitments.py" list "$logs" "$now")" \
        || fail commitments "讀不了承諾檔"
      # All of them in the log; here the ones past due (patrol.sh prints the ones due
      # within a day), or all when they cannot be told apart or there is no log.
      if keep "$list" && due="$(printf '%s\n' "$list" | cj due-commitments "bash tools/ops/commit.sh list")"; then
        printf '%s\n' "$due"
      else
        printf '%s\n' "$list"
      fi
      ;;
    closed) closed_check | tee -a "${log:-/dev/null}" ;;
    memory)
      if ! memory_check; then
        printf '%s\n' "$memory_out" >&2
        keep "$memory_out" || true
        fail memory "記憶檢查失敗：${memory_failures:-$memory_out}；改好記憶再續跑"
      fi
      say "$memory_out"
      ;;
  esac
  done_steps+=("$step")
done
rm -f -- "$record"
report true ""
