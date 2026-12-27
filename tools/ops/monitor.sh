#!/usr/bin/env bash
# Coordinator event monitor (Issue #316; docs/COORDINATOR.md 無人值守運作 and
# docs/ops/COORDINATOR_REFERENCE.md 事件 monitor,
# docs/ops/MONITOR.md): resident on the host under a runner (monitor_runner.sh, launchd on
# macOS, #1509), or one poll a minute (--once) started by a scheduler job (stock-lab's
# backup: the scheduler container's serve, #338). The lock below lets one of them poll at a
# time. No LLM: every --interval seconds it
# polls the open PRs (CI, mergeStateStatus), the repository's new Issue/PR comments, the
# task worktrees and the project's event sources (workflow.json event_sources, #1460;
# docs/ops/MONITOR.md 專案的事件來源), appends the events not queued yet to
# <queue>/events.jsonl (tools/ops/event_queue.py) and has the waker wake the coordinator
# terminal of the heartbeat with one line "有 N 個事件…" for them. The coordinator's
# commitments past due (<queue>/commitments.jsonl) are events too, with no gh (#1894). When the queue has
# waited an hour with no coordinator heartbeat since, it comments on #1 asking the user
# to open a coordinator; it never opens a session itself (#1 6245309556, 6320448594).
# When the coordinator terminal has been at a permission or trust menu for 10 minutes
# (prompt_blocked wakes, #720), that #1 comment says so instead; it never answers the menu.
# An engineer terminal at such a menu for 10 minutes is an event, engineer_prompt_blocked
# (#873, event_queue.py engineer_menu_events); nobody's menu is answered here either.
#
# gh: at most 2 calls per poll (open PRs, then comments; the #1 comment takes the
# comments' turn) and polls at least 60 seconds apart: the 5000/hour API limit is
# shared by every session on the account. A call GitHub refuses for its credentials
# (gh_auth.sh, as the watchdog judges it, #337) is an event too, once per Taipei day:
# the coordinator comments with its own gh. Every gh and orca call ends within
# MONITOR_CALL_TIMEOUT seconds (120): a hung call would hold the lock and stop the
# polls. One monitor at a time (<queue>/monitor.lock/).
# To stop it, create <queue>/monitor.stop: the monitor removes it and exits after
# the poll it is in.
# Each poll appends a line to <queue>/monitor.log and rewrites
# <queue>/monitor-heartbeat.json, which the watchdog reads. After it, a calls line says what
# each outside call of the poll took and how it ended (#1613; docs/ops/MONITOR.md
# 每輪的呼叫耗時). The two Orca listings (task worktrees, engineer terminals) are not what
# the wake waits on: they run beside the gh calls, each call within MONITOR_LIST_TIMEOUT (45; the worktrees take two, #1948),
# so one that hangs costs the poll that much at most, not the gh timeout on top of it.
#
# The queue directory holds the monitor's files and the coordinator's (heartbeat,
# events-done.jsonl, written by patrol.sh); the project's event sources read
# <data>/logs (record --source-logs), or wherever their files are for the runner named
# in MONITOR_RUNNER (#1509). A monitor in a container is given the host directory it has
# bind mounted as --queue-dir, so patrol.sh reads the queue where it always did (#338).
#
# Resident (no --once), it checks before each poll after the first whether the files of
# this directory it runs (the scripts, the Python modules with the event sources, the
# settings) changed on disk since it started; then it logs code_changed and exits, and
# its runner starts the new version (a deploy changing the release checkout, #1509).
#
# Beside the polls, resident and not --record-only, it starts disk_guard.sh tick every 10
# minutes in the background (#1760): the cleanup when the disk runs low, and once a day.
# process_health.sh tick goes the same way (#1762): the daily process check.
# In the same way, with a real orca, it runs retired_tabs.py each poll (#1761): the tab of a
# retired coordinator that Orca opened again is closed.
#
# Usage: monitor.sh [options]
#   --once            one poll, then exit
#   --interval S      seconds between polls, default 60, at least 60
#   --record-only     record events only: no wake, no comment (gh reads still count)
#   --data-dir DIR    default $STOCK_DATA_DIR, then $HOME/<data_dir_name> (docs/ops/WORKFLOW_CONFIG.md)
#   --queue-dir DIR   default <data>/logs
#   --python EXE      default $STOCK_PYTHON, then this checkout's .venv, then python3
#   --orca EXE        for the task worktrees and the default waker, or a script that
#                     answers `worktree list --json` (http_orca.sh where Orca is not);
#                     "none" skips the worktrees. Default orca on PATH, then
#                     $LOCALAPPDATA/Programs/orca/resources/bin/orca.exe
#   --waker CMD       run as `CMD TERMINAL TEXT` for a due wake; exit 0 sent, 3 not
#                     idle, 4 at a permission or trust menu (#720), else failed. Default tools/ops/orca_wake.sh (http_wake.sh
#                     where Orca is not); "none" leaves the wake out and records nothing
#   --runner KIND     who runs this monitor (monitor_runner.sh gives launchd): written in
#                     the heartbeat with the host name, and exported as MONITOR_RUNNER to
#                     the event sources (#1509). Left out, the heartbeat has neither and
#                     MONITOR_RUNNER is unset
# Test hooks: MONITOR_NOW (epoch seconds, with --once), MONITOR_CALL_TIMEOUT,
#   MONITOR_LIST_TIMEOUT (seconds for each Orca listing call, 45, #1613),
#   MONITOR_SLEEP (seconds between resident polls in place of --interval, #1509),
#   MONITOR_LOCK_RETRY (seconds a resident monitor waits to try a held lock again, 7).
set -u
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$script_dir/coordinator_lib.sh"
. "$script_dir/gh_auth.sh"

once=0 interval=60 record_only=0 orca_exe="" queue="" waker="$script_dir/orca_wake.sh" runner=""
while [ $# -gt 0 ]; do
  case "$1" in
    -h | --help) awk 'NR > 1 && !/^#/ { exit } NR > 1' "${BASH_SOURCE[0]}"; exit 0 ;;
    --once) once=1; shift; continue ;;
    --record-only) record_only=1; shift; continue ;;
    --interval | --data-dir | --queue-dir | --python | --orca | --waker | --runner)
      [ $# -ge 2 ] || die "$1 needs a value" 64
      case "$1" in
        --interval) interval="$2" ;;
        --data-dir) data_dir="$2" ;;
        --queue-dir) queue="$2" ;;
        --python) python="$2" ;;
        --orca) orca_exe="$2" ;;
        --waker) waker="$2" ;;
        --runner) runner="$2" ;;
      esac
      shift 2
      continue
      ;;
    *) die "unknown argument: $1" 64 ;;
  esac
done
case "$interval" in '' | *[!0-9]*) die "--interval must be a number" 64 ;; esac
[ "$interval" -ge 60 ] || die "--interval 至少 60 秒（gh 限流全帳號共用）" 64
case "$runner" in *[!A-Za-z0-9_.-]*) die "--runner 只能是英數與 _ . -：$runner" 64 ;; esac
sleep_s="${MONITOR_SLEEP:-$interval}"
# The event sources learn who runs the monitor (#1509; docs/ops/MONITOR.md 專案的事件來源).
if [ -n "$runner" ]; then export MONITOR_RUNNER="$runner"; else unset MONITOR_RUNNER; fi
find_python
if [ -z "$orca_exe" ]; then
  if command -v orca >/dev/null 2>&1; then
    orca_exe=orca
  else
    # A scheduler's or launchd's PATH may have no orca. Orca's install directory: Windows, then macOS.
    orca_exe="${LOCALAPPDATA:-}/Programs/orca/resources/bin/orca.exe"
    [ -x "$orca_exe" ] || [ ! -x /Applications/Orca.app/Contents/Resources/bin/orca ] || orca_exe=/Applications/Orca.app/Contents/Resources/bin/orca
  fi
fi

# A script in place of orca or the waker (http_orca.sh, http_wake.sh where Orca is not)
# runs through bash: a file from a Windows checkout has no execute bit.
orca_runner=()
case "$orca_exe" in *.sh) orca_runner=(bash) ;; esac

call_timeout="${MONITOR_CALL_TIMEOUT:-120}"
# The coordinator terminal must be idle within this long, or the wake waits.
wake_wait_ms=15000
call() { alive; timeout -k 10 "$call_timeout" "$@"; }
# The Orca listings (#1613): wake_listener.py --terminals spends 35 seconds at most on its
# own orca calls (TERMINALS_BUDGET), and writes each one's calls line as it ends; the other
# 10 are Python's start and imports on a host short of memory (#1613 review).
list_timeout="${MONITOR_LIST_TIMEOUT:-45}"
case "$list_timeout" in '' | *[!0-9]* | 0) die "MONITOR_LIST_TIMEOUT 要是正整數：$list_timeout" 64 ;; esac
list_call() { alive; timeout -k 5 "$list_timeout" "$@"; }

# --- what each outside call of a poll took (#1613): "name seconds result" lines in
# <work>/calls (the listings' subshells append theirs too), logged as the poll's calls line.
# Result: ok, timeout (timeout's 124, or 137 when its -k had to kill), exit<N>, or what a
# Python step reports for its own calls (event_queue.py record, wake_listener.py --terminals).
now_ms() {
  if [ -n "${EPOCHREALTIME:-}" ]; then
    local t="${EPOCHREALTIME/[.,]/}"
    echo $((10#$t / 1000))
  else
    echo $(($(date +%s) * 1000))
  fi
}
call_result() { case "$1" in 0) echo ok ;; 124 | 137) echo timeout ;; *) echo "exit$1" ;; esac; }
note_call() { # note_call NAME START_MS STATUS
  local ms
  [ -n "${work:-}" ] && [ -d "$work" ] || return 0
  ms=$(($(now_ms) - $2))
  printf '%s %d.%02d %s\n' "$1" $((ms / 1000)) $((ms % 1000 / 10)) "$(call_result "$3")" >>"$work/calls"
}
timed() { # timed NAME CMD...: CMD's exit code, its time noted as NAME
  local name="$1" start status
  shift
  start="$(now_ms)"
  "$@"
  status=$?
  note_call "$name" "$start" "$status"
  return "$status"
}
# The calls lines a Python step printed (call NAME SECONDS RESULT) into <work>/calls.
# A Windows Python ends its lines with \r (#1613 review).
take_calls() { tr -d '\r' | sed -n 's/^call \([^ ]* [0-9.]* [^ ]*\)$/\1/p' >>"$work/calls"; }
log_calls() { # log_calls POLL_START_MS: the calls line of this poll
  local ms list=""
  ms=$(($(now_ms) - $1))
  [ -f "$work/calls" ] && list="$(awk '{ printf " %s=%s:%s", $1, $2, $3 }' "$work/calls")"
  log calls "$(printf 'poll_s=%d.%02d' $((ms / 1000)) $((ms % 1000 / 10)))$list" >/dev/null
}

source_logs="$data_dir/logs"
logs="${queue:-$source_logs}"
mkdir -p "$logs" || die "建不了 $logs" 2
log_file="$logs/monitor.log"
lock_dir="$logs/monitor.lock"
mode=wake
[ "$record_only" = 1 ] && mode=record-only
eq() { timed "eq_$1" "$python" -X utf8 "$script_dir/event_queue.py" "$@"; }
clock() { if [ "$once" = 1 ] && [ -n "${MONITOR_NOW:-}" ]; then echo "$MONITOR_NOW"; else date -u +%s; fi; }
iso() { epoch_fmt "$1"; }
log() { # log EVENT TEXT
  local line
  line="$(iso "$(clock)") $1 mode=$mode $2"
  printf '%s\n' "$line" >>"$log_file"
  printf '%s\n' "$line"
}

# --- one monitor at a time. A lock whose pid is gone, or whose monitor has not beaten
# for 10 minutes, was left by a killed or hung run and is taken over. The lock holds
# "pid token": a monitor whose lock was taken over stops at its next check (each poll's
# start, before the #1 comment, before the queue) and leaves the new owner's lock and
# work directory alone (#316 review S3, S-a). It also names the host: a pid of another
# host or container (another PID namespace) says nothing here, so such a lock counts as
# held while its monitor beats, which it does every poll (#338).
# The heartbeat is written at the end of a poll with the poll's start time, so a slow
# poll (a gh or orca call takes up to the call timeout) ages it past 3 minutes while its
# monitor still works. The owner therefore also writes the epoch to <lock>/alive when it
# takes the lock, at every lock check and before every gh, orca or waker call; a lock of
# another host is taken over only when both the heartbeat is 3 minutes old and alive is
# older than the longest single step, the waker's 2 calls + 30 s, plus a minute (#1509
# review). A lock without alive (a monitor before #1509) goes by the heartbeat alone.
host="${HOSTNAME:-$(uname -n)}"
token="$$ $(date +%s%N)$RANDOM $host"
alive_limit=$((2 * call_timeout + 30 + 60))
owns_lock() { # no $(...): the EXIT trap runs it in the main shell (#1829)
  local owner=""
  { IFS= read -r owner <"$lock_dir/pid"; } 2>/dev/null
  [ "$owner" = "$token" ]
}
alive() { owns_lock && date -u +%s >"$lock_dir/alive" 2>/dev/null; return 0; }
keep_lock() { # in a step: ends it when the monitor is to stop or its lock is another's
  end_if_stopping
  owns_lock && { alive; return 0; }
  log lock_lost "pid=$$ owner=$(cat "$lock_dir/pid" 2>/dev/null)"
  exit "$lock_lost"
}
held_by="" # the owner take_lock last logged already_running for
take_lock() { # 0 when this monitor took the lock, 1 when another holds it (logged once)
  mkdir "$lock_dir" 2>/dev/null && return 0
  local owner="" owner_host="" ages beat_age alive_age held=""
  read -r owner _ owner_host <"$lock_dir/pid" 2>/dev/null
  ages="$("$python" -X utf8 -c '
import json, sys, time
from datetime import datetime
now = time.time()
try:
    at = json.load(open(sys.argv[1], encoding="utf-8"))["written_at"]
    beat = int(now - datetime.fromisoformat(at.replace("Z", "+00:00")).timestamp())
except Exception:
    beat = 999999
try:
    alive = int(now - int(open(sys.argv[2], encoding="utf-8").read().strip()))
except Exception:
    alive = 999999
print(beat, alive)
' "$logs/monitor-heartbeat.json" "$lock_dir/alive")"
  read -r beat_age alive_age <<<"$ages"
  if [ -n "$owner_host" ] && [ "$owner_host" != "$host" ]; then
    # Three missed polls: a container that was recreated (a new host name) takes over in
    # minutes, not after the 10 minutes the watchdog reports as a stopped monitor.
    if [ "$beat_age" -lt 180 ] || [ "$alive_age" -lt "$alive_limit" ]; then
      held="pid=$owner host=$owner_host"
    fi
  elif [ -n "$owner" ] && kill -0 "$owner" 2>/dev/null && [ "$beat_age" -lt 600 ]; then
    held="pid=$owner"
  fi
  if [ -n "$held" ]; then
    if [ "$held" != "$held_by" ]; then
      log already_running "$held" >/dev/null
      if [ -n "$owner_host" ] && [ "$owner_host" != "$host" ]; then
        echo "monitor 已在 $owner_host 執行（pid $owner），本次不啟動"
      else
        echo "monitor 已在執行（pid $owner），本次不啟動"
      fi
    fi
    held_by="$held"
    return 1
  fi
  rm -rf "$lock_dir"
  mkdir "$lock_dir" 2>/dev/null || die "取不到 $lock_dir" 2
  log lock_stale_removed "pid=${owner:-?} host=${owner_host:-$host} beat_age_s=$beat_age alive_age_s=$alive_age"
}
# code_sums: "crc size name" of each file of this directory a poll runs (the scripts, the
# Python modules with the event sources, the settings); a resident monitor compares it
# before each poll with what it started with (#1509).
code_sums() {
  local f
  for f in "$script_dir"/*.sh "$script_dir"/*.py "$script_dir"/*.json; do
    [ -f "$f" ] || continue
    printf '%s %s\n' "$(cksum <"$f" | tr -s ' \t' '  ')" "${f##*/}"
  done
}
# code_changed: the names whose line differs (changed, added or removed), at most 5.
code_changed() {
  diff <(printf '%s\n' "$code_start") <(printf '%s\n' "$1") | sed -n 's/^[<>] [^ ]* [^ ]* //p' |
    sort -u | head -n 5 | tr '\n' ' ' | sed 's/ $//'
}
code_same() { # a step: 1 when the files changed since the start, logged
  local now
  now="$(code_sums)"
  [ "$now" = "$code_start" ] && return 0
  log code_changed "files=$(code_changed "$now")"
  return 1
}
[ "$once" = 1 ] || code_start="$(code_sums)"

# Resident, a held lock is tried again every MONITOR_LOCK_RETRY seconds (7: not a
# multiple of the minute a --once of the other host starts on), not left to the
# runner's restart, which would meet the same --once minute after minute (#1509 review).
if ! take_lock; then
  [ "$once" = 1 ] && exit 0
  until take_lock; do
    sleep "${MONITOR_LOCK_RETRY:-7}" &
    wait $!
  done
fi
printf '%s\n' "$token" >"$lock_dir/pid"
alive

# --- stopping (#1829). bash 5.2 runs a pending trap as it starts to parse a $(...) it
# expands, with ")" already set as the end of the input: the trap's own text is then a
# syntax error ("trap: line 2: unexpected EOF while looking for matching `)'"), so
# `exit 143` never ran and the monitor ended with 1, or went on with its lock. So from here
# on this shell expands no $(...): what needs one is a step, a subshell this shell only
# waits for (a subshell has no trap). A TERM during a step lets it end its current call, as
# the step looks for stop_mark before its next gh or waker call, while it waits for the
# listings and before the queue (end_if_stopping); once the queue is written, only the waker
# is left out. A TERM between steps or in the sleep ends the monitor at once. A step whose
# monitor was killed (KILL runs no trap) ends at the same places.
in_step="" stopping="" stop_mark="$lock_dir/stop.$$" lock_lost=75
# A second TERM must not end the EXIT trap before it has removed the lock.
end_by_term() { trap '' INT TERM; exit 143; }
on_term() {
  [ -n "$in_step" ] || end_by_term
  stopping=1
  : >"$stop_mark"
} 2>/dev/null
end_if_stopping() { [ ! -e "$stop_mark" ] && kill -0 "$$" 2>/dev/null || exit 0; }
step() { # step CMD...: CMD's exit code
  local pid rc
  in_step=1
  "$@" &
  pid=$!
  wait "$pid"
  rc=$?
  # The trap ended the wait, not the step: the lock is held until the step has ended.
  while [ -n "$stopping" ] && kill -0 "$pid" 2>/dev/null; do wait "$pid"; done
  in_step=""
  [ -z "$stopping" ] || end_by_term
  return "$rc"
}
trap 'trap "" INT TERM; owns_lock && rm -rf "$lock_dir"' EXIT
trap on_term INT TERM

gh_call() { # gh_call OUT ARGS...: one gh call of this poll, within the timeout
  local out="$1" err label status name
  end_if_stopping
  shift
  gh_calls=$((gh_calls + 1))
  err="$work/gh-$gh_calls.err"
  label="gh $1"
  [ "$1" = api ] || label="$label $2"
  name="gh_$1"
  [ "$1" = api ] || name="gh_$1_$2"
  timed "$name" call gh "$@" >"$out" 2>"$err"
  status=$?
  [ "$status" = 0 ] && return 0
  gh_failed=1
  gh_auth_error "$status" "$err" && gh_refused=1
  # The error of this call, not a warning an earlier call of the poll wrote (S-c).
  if [ "$status" = 124 ]; then
    gh_error="$label: timeout ${call_timeout}s"
  else
    gh_error="$(tr -d '\r' <"$err" | grep -v '^[[:space:]]*$' | tail -n 1)"
    gh_error="$label: ${gh_error:-exit $status}"
  fi
  return "$status"
}

run_waker() { # run_waker TERMINAL TEXT: the waker's exit code (124 when it hung)
  local runner=()
  end_if_stopping
  case "$waker" in *.sh) runner=(bash) ;; esac
  [ "$orca_exe" = none ] || export ORCA_EXE="$orca_exe"
  alive
  # Its orca calls end within the call timeout each, two at most: a wait, then a send
  # (idle) or a show (not idle, to tell a permission or trust menu, #720).
  WAKE_WAIT_MS="$wake_wait_ms" MONITOR_CALL_TIMEOUT="$call_timeout" STOCK_PYTHON="$python" \
    timed waker timeout -k 10 $((2 * call_timeout + 30)) ${runner[@]+"${runner[@]}"} "$waker" "$@" >/dev/null 2>&1
}

# list_failed NAME: why the listing NAME failed, for the poll line: its timeout, else the
# last line of its stderr that is not a calls line, else its exit code.
list_failed() {
  local rc why
  rc="$(cat "$work/$1.rc" 2>/dev/null)"
  case "$rc" in
    124 | 137) echo "timeout ${list_timeout}s"; return ;;
    '') echo "no exit code"; return ;;
  esac
  why="$(tr -d '\r' <"$work/$1.err" 2>/dev/null | grep -v '^call ' | grep -v '^[[:space:]]*$' | tail -n 1 | cut -c1-100)"
  echo "exit $rc${why:+: $why}"
}

poll() {
  local now gh_calls=0 gh_failed=0 gh_refused=0 gh_error="" since summary new pending wake
  local terminal stale_line key body url args=() ro=() work notes="" text out status
  local terminals=() poll_start lists=() name
  poll_start="$(now_ms)"
  keep_lock
  now="$(clock)"
  work="$lock_dir/work.$$"
  rm -rf "$work" && mkdir -p "$work"

  # 0. the task worktrees and the engineer terminals (Orca, no gh), beside the gh calls
  # (#1613): each call in the background within list_timeout, waited for before the queue.
  # The engineer terminals and their menus (#873): where Orca is not, the listener's
  # POST /terminals (http_orca.sh); on the host the same code run here
  # (wake_listener.py --terminals) with the real orca.
  if [ "$orca_exe" != none ]; then
    terminals=("$python" -X utf8 "$script_dir/wake_listener.py" --terminals --orca "$orca_exe")
    [ ${#orca_runner[@]} = 0 ] || terminals=("${orca_runner[@]}" "$orca_exe" terminal list --json)
    (
      timed worktrees list_call ${orca_runner[@]+"${orca_runner[@]}"} "$orca_exe" worktree list --json \
        >"$work/worktrees.json" 2>"$work/worktrees.err"
      rc=$?
      # Orca lists every project's worktrees: which are this one's (#1948). The listener
      # behind a script in place of orca has left the others out.
      if [ "$rc" = 0 ] && [ ${#orca_runner[@]} = 0 ]; then
        timed repo_id list_call "$orca_exe" repo list --json >"$work/repos.json" 2>"$work/worktrees.err"
        rc=$?
        if [ "$rc" = 0 ] && ! cj repo-id "$ORCA_REPO_KEY" <"$work/repos.json" >"$work/repo-id" 2>/dev/null; then
          rc=1
          echo "orca repo list 沒有 $ORCA_REPO_KEY" >"$work/worktrees.err"
        fi
      fi
      echo "$rc" >"$work/worktrees.rc"
    ) &
    lists+=($!)
    (
      timed terminals list_call "${terminals[@]}" >"$work/terminals.json" 2>"$work/terminals.err"
      echo $? >"$work/terminals.rc"
      take_calls <"$work/terminals.err"
    ) &
    lists+=($!)
  fi

  # 1. the #1 comment, when due, takes the comments' gh call this poll
  [ "$record_only" = 1 ] && ro=(--record-only)
  stale_line="$(eq stale "$logs" "$now" "${ro[@]}")"
  key="" body=""
  if [ -n "$stale_line" ]; then
    key="${stale_line%%$'\t'*}"
    body="${stale_line#*$'\t'}"
  fi

  # 2. open PRs
  if gh_call "$work/prs.json" pr list --repo "$GH_REPO" --state open --limit 30 \
    --json number,title,url,isDraft,headRefOid,headRefName,mergeStateStatus,statusCheckRollup,labels; then
    args+=(--prs "$work/prs.json")
  else
    notes="$notes prs=failed"
  fi

  # 3. the #1 comment or new comments
  if [ -n "$key" ] && [ "$record_only" = 1 ]; then
    eq note-stale "$logs" "$now" "$key" -
    notes="$notes stale=planned"
  elif [ -n "$key" ]; then
    keep_lock
    printf '%s\n' "$body" >"$work/comment.md"
    if gh_call "$work/comment.out" issue comment "$wf_governance_issue" --repo "$GH_REPO" --body-file "$work/comment.md"; then
      url="$(tr -d '\r' <"$work/comment.out" | tail -n 1)"
      eq note-stale "$logs" "$now" "$key" "${url:-?}"
      notes="$notes stale=commented url=$url"
    else
      notes="$notes stale=comment_failed"
    fi
  fi
  if [ -z "$key" ]; then
    since="$(eq since "$logs" "$now")"
    if gh_call "$work/comments.json" \
      api "repos/$GH_REPO/issues/comments?since=$since&sort=updated&direction=asc&per_page=100"; then
      args+=(--comments "$work/comments.json")
    else
      notes="$notes comments=failed"
    fi
  fi

  # 4. the listings started at 0: each call ends within list_timeout (+5 s for its kill), and the
  # worktrees are two calls, the second only after the first answered (#1948)
  if [ "$orca_exe" = none ]; then
    notes="$notes worktrees=skipped"
  else
    # Not one long wait: this step has no trap to end it, and past 20 seconds launchd kills
    # the monitor, which leaves its lock (#1829 review).
    for name in "${lists[@]}"; do
      while kill -0 "$name" 2>/dev/null; do end_if_stopping; sleep 0.5; done
    done
    wait "${lists[@]}"
    for name in worktrees terminals; do
      if [ "$(cat "$work/$name.rc" 2>/dev/null)" = 0 ]; then
        args+=(--"$name" "$work/$name.json")
      else
        notes="$notes $name=failed($(list_failed "$name"))"
      fi
    done
  fi

  [ ! -s "$work/repo-id" ] || args+=(--repo-id "$(tr -d '\r' <"$work/repo-id")")

  # 5. queue, then wake; not if another monitor took the lock over meanwhile
  args+=(--source-logs "$source_logs")
  [ "$gh_refused" = 1 ] && args+=(--gh-refused "$gh_error")
  keep_lock
  out="$(eq record "$logs" "$now" "${args[@]}")" || {
    log poll_failed "gh_calls=$gh_calls$notes"
    log_calls "$poll_start"
    return
  }
  printf '%s\n' "$out" | take_calls
  summary="$(printf '%s\n' "$out" | tail -n 1)"
  printf '%s\n' "$out" | grep '^event ' | sed 's/^/  /'
  # A turn hook state file record could not use (#595 review): skipped alone, logged.
  while IFS= read -r skipped; do
    log session_skipped "${skipped#session_skipped }" >/dev/null
  done < <(printf '%s\n' "$out" | grep '^session_skipped ')
  # A project event source that could not be read (#1460): logged once per reason.
  while IFS= read -r failed; do
    log source_failed "${failed#source_failed }" >/dev/null
  done < <(printf '%s\n' "$out" | grep '^source_failed ')
  # The commitments file, or lines of it, not read (#1894): logged once per reason.
  while IFS= read -r failed; do
    log commitments_failed "${failed#commitments_failed }" >/dev/null
  done < <(printf '%s\n' "$out" | grep '^commitments_failed ')
  # What record notes for the poll line (#1582: slots_verdict=stale, patrol's slots
  # verdict older than a day reminds of nothing).
  while IFS= read -r note; do
    notes="$notes ${note#note }"
  done < <(printf '%s\n' "$out" | grep '^note ')
  read -r new pending _ wake terminal <<<"$summary"
  new="${new#new=}" pending="${pending#pending=}" wake="${wake#wake=}" terminal="${terminal#terminal=}"
  if [ "$wake" = 1 ] && [ "$record_only" = 1 ]; then
    # Nothing records a wake in this mode: say it once, for the poll with new events.
    [ "$new" = 0 ] || notes="$notes wake=planned"
  elif [ "$wake" = 1 ] && [ "$waker" = none ]; then
    # Another waker wakes the coordinator and records it.
    notes="$notes wake=deferred"
  elif [ "$wake" = 1 ] && [ "$terminal" = - ]; then
    eq note-wake "$logs" "$now" 0 - no_heartbeat
    notes="$notes wake=failed(no_heartbeat)"
  elif [ "$wake" = 1 ]; then
    # The waker sends only into an idle terminal (GUARDRAILS #282); a failed wake is tried
    # again after 10 minutes.
    text="有 $pending 個事件，請處理佇列：bash tools/ops/patrol.sh（處理完以 --done 標記）"
    run_waker "$terminal" "$text"
    status=$?
    case "$status" in
      0)
        eq note-wake "$logs" "$now" 1 "$terminal" sent
        notes="$notes wake=sent terminal=$terminal"
        ;;
      3)
        eq note-wake "$logs" "$now" 0 "$terminal" not_idle
        notes="$notes wake=failed(not_idle) terminal=$terminal"
        ;;
      4)
        # At a permission or trust menu (#720): tried again like not_idle; past
        # event_queue's PROMPT_BLOCKED_AFTER, stale asks the user on #1.
        eq note-wake "$logs" "$now" 0 "$terminal" prompt_blocked
        notes="$notes wake=failed(prompt_blocked) terminal=$terminal"
        ;;
      *)
        eq note-wake "$logs" "$now" 0 "$terminal" send_failed
        notes="$notes wake=failed terminal=$terminal"
        ;;
    esac
  fi
  eq beat "$logs" "$now" "$mode" "$gh_calls" "$$" "$gh_failed" "$gh_error" "$runner" "$host"
  [ "$gh_failed" = 1 ] && notes="$notes gh_error=$(printf '%s' "$gh_error" | cut -c1-120)"
  log poll "gh_calls=$gh_calls $summary$notes$who" >/dev/null
  log_calls "$poll_start"
  echo "poll $(iso "$now") gh_calls=$gh_calls ${summary}${notes}"
}

# The disk cleanup (#1760), where the project has it: in the background, as a cleanup takes
# minutes; disk_guard.py decides whether one is due and lets one run at a time. Killed with
# this monitor (launchd ends its whole group), it has written nothing and is due again.
disk_pid="" disk_next=0
disk_tick() {
  [ "$once" = 0 ] && [ "$record_only" = 0 ] && [ -f "$script_dir/disk_guard.sh" ] || return 0
  [ "$SECONDS" -ge "$disk_next" ] || return 0
  [ -z "$disk_pid" ] || ! kill -0 "$disk_pid" 2>/dev/null || return 0
  disk_next=$((SECONDS + 600))
  (
    out="$(bash "$script_dir/disk_guard.sh" tick --logs "$logs" --python "$python" 2>&1)"
    rc=$?
    [ "$rc" = 0 ] || out="failed exit=$rc $(printf '%s\n' "$out" | tail -n 1)"
    [ -z "$out" ] || log disk_guard "$out" >/dev/null
  ) &
  disk_pid=$!
}

# The daily process check (#1762), where the project has it: as above. process_health.py
# decides whether it is due; what it finds is an event of the next poll.
health_pid="" health_next=0
health_tick() {
  [ "$once" = 0 ] && [ "$record_only" = 0 ] && [ -f "$script_dir/process_health.sh" ] || return 0
  [ "$SECONDS" -ge "$health_next" ] || return 0
  [ -z "$health_pid" ] || ! kill -0 "$health_pid" 2>/dev/null || return 0
  health_next=$((SECONDS + 600))
  (
    out="$(bash "$script_dir/process_health.sh" tick --logs "$logs" --python "$python" --orca "$orca_exe" 2>&1)"
    rc=$?
    [ "$rc" = 0 ] || out="failed exit=$rc $(printf '%s\n' "$out" | tail -n 1)"
    [ -z "$out" ] || log process_health "$out" >/dev/null
  ) &
  health_pid=$!
}

# The tabs of retired coordinators (#1761), where the project has it: in the background as
# above, one run at a time. What it closes, and what it leaves alone: retired_tabs.py. Not
# through a script in place of orca: the sessions are this host's.
tabs_pid=""
tabs_tick() {
  [ "$once" = 0 ] && [ "$record_only" = 0 ] && [ -f "$script_dir/retired_tabs.py" ] || return 0
  [ "$orca_exe" != none ] && [ ${#orca_runner[@]} = 0 ] || return 0
  [ -z "$tabs_pid" ] || ! kill -0 "$tabs_pid" 2>/dev/null || return 0
  (
    out="$("$python" -X utf8 "$script_dir/retired_tabs.py" "$logs" --orca "$orca_exe" 2>&1)" ||
      out="failed exit=$? $(printf '%s\n' "$out" | tail -n 1)"
    [ -z "$out" ] || while IFS= read -r line; do log retired_tabs "$line" >/dev/null; done <<<"$out"
  ) &
  tabs_pid=$!
}

# A stop file left from before this start was meant for an earlier monitor.
stop_file="$logs/monitor.stop"
[ -e "$stop_file" ] && rm -f "$stop_file" && step log stop_file_removed "" >/dev/null
who=" host=$host"
[ -z "$runner" ] || who=" runner=$runner$who"
step log start "interval_s=$interval pid=$$$who" >/dev/null
poll_step() { poll; exit 0; }
while :; do
  disk_tick
  health_tick
  tabs_tick
  step poll_step
  status=$?
  [ "$status" != "$lock_lost" ] || exit 0
  [ "$status" = 0 ] || exit "$status"
  [ "$once" = 1 ] && break
  # In the background, so a TERM ends the monitor now, not after the sleep.
  sleep "$sleep_s" &
  wait $!
  if [ -e "$stop_file" ]; then
    rm -f "$stop_file"
    step log stopped "by=$stop_file"
    break
  fi
  # Changed on disk: end before the poll, and the runner starts the new version.
  step code_same || break
done
