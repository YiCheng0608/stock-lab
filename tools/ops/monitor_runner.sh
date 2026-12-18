#!/usr/bin/env bash
# Host runner of the event monitor on macOS (Issue #1509; docs/ops/MONITOR.md 主機 runner):
# a launchd agent keeps the release checkout's monitor.sh resident (no --once, a poll a
# minute) and starts it again when it ends. While it holds <queue>/monitor.lock/, a monitor
# started elsewhere with --once (stock-lab's scheduler container) logs already_running and
# goes away (#338); uninstall ends it with TERM, its lock goes with it and the --once one
# takes over at its next minute.
#
# Usage (install, uninstall, status, trial from the management checkout):
#   monitor_runner.sh install     write ~/Library/LaunchAgents/<label>.plist and load it
#                                 (bootout, then bootstrap gui/<uid>); run again to replace it
#   monitor_runner.sh uninstall   bootout and remove the plist; the log stays
#   monitor_runner.sh status      the plist, launchd's state of the agent, the runner log's
#                                 last lines and the monitor heartbeat; exit 0 running,
#                                 1 not installed, 3 installed but not running. A plist of
#                                 another ProcessType than install writes says so: install again
#   monitor_runner.sh trial       one poll as the agent would run it (its PATH, its token),
#                                 --once --record-only --waker none, into a temporary queue
#                                 directory that is removed after: says whether gh, orca
#                                 (worktrees, terminals) and each event source answer;
#                                 exit 0 all of them, 1 not
#   monitor_runner.sh run [--data-dir D] [--python P] [--orca O]
#                                 what launchd runs, in the release checkout: reads the
#                                 GH_TOKEN line of the checkout's env file and execs
#                                 monitor.sh --interval 60 --runner launchd with it
#
# Names (from tools/ops/workflow.json, docs/ops/WORKFLOW_CONFIG.md): the label is
# com.<github_repo>.monitor and the runner log ~/Library/Logs/<github_repo>/monitor-runner.log,
# beside the agent of cbm_lock_touch.sh. The release checkout is STOCK_RELEASE_DIR, else
# ~/<release_dir_name>; the queue directory <data>/logs (STOCK_DATA_DIR, else
# ~/<data_dir_name>), which must be the host directory a container monitor has as its queue.
#
# The token: launchd gives a job nothing of the env file, and the host's own gh login is
# not used. `run` reads the one GH_TOKEN= line (as wake_listener.py reads only
# STOCK_WAKE_TOKEN) and exports it to monitor.sh alone; the value is never written in the
# plist, on a command line or in the log. Without the line the monitor is not started: the
# reason is logged, and launchd tries again a few minutes later.
# PATH: launchd's has system directories only. install writes the directories of the bash
# running it (4.1 or later), the Python, timeout (or gtimeout), gh and orca into the plist,
# and those of the programs the event sources declare (HOST_PROGRAMS, #1514; stock-lab's
# stock_lab_events.py: docker), and refuses when one is missing or the sources cannot be
# asked. Nothing is written into the release checkout: deploy.sh refuses a checkout with
# files git does not ignore.
#
# ProcessType Interactive (#1613): launchd throttles the CPU and the disk of a Background
# job (and, less, of one with none; man launchd.plist), and every orca call of the monitor
# starts Orca's Electron CLI anew. On 12-17, with the host short of memory and swapping, the
# Background agent's orca and docker calls ran into their timeouts while the same calls took
# seconds in a terminal (the agent ran at priority 4, a terminal at 31). The monitor sleeps
# most of the minute; nothing it does is heavy.
#
# Test hooks: MONITOR_RUNNER_TOKEN_FILE (the env file), MONITOR_RUNNER_PASS (names of
#   variables trial keeps besides HOME and PATH, for the tests' fakes),
#   MONITOR_RUNNER_RETRY_S (run's wait before it exits without a token, default 300),
#   MONITOR_RUNNER_ORCA_APP (the orca of the app bundle, looked for when PATH has none;
#   a Mac with Orca would find the real one).
set -u
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$script_dir/coordinator_lib.sh"

label="com.$wf_github_repo.monitor"
plist="${HOME:?}/Library/LaunchAgents/$label.plist"
log_dir="$HOME/Library/Logs/$wf_github_repo"
log_file="$log_dir/monitor-runner.log"
domain="gui/$(id -u)"
process_type=Interactive
queue="$data_dir/logs"

usage() { die "usage: monitor_runner.sh install | uninstall | status | trial | run [--data-dir D] [--python P] [--orca O]" 64; }
stamp() { date -u +%Y-%m-%dT%H:%M:%SZ; }

# read_token FILE: the GH_TOKEN= value (quotes and spaces around it removed) into $token;
# 1 when the file cannot be read or has no such line with a value.
read_token() {
  local line key value
  token=""
  [ -r "$1" ] || return 1
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    key="${line%%=*}"
    key="${key#"${key%%[![:space:]]*}"}"
    key="${key%"${key##*[![:space:]]}"}"
    [ "$key" = GH_TOKEN ] && [ "$line" != "$key" ] || continue
    value="${line#*=}"
    value="${value#"${value%%[![:space:]]*}"}"
    value="${value%"${value##*[![:space:]]}"}"
    value="${value#[\"\']}"
    value="${value%[\"\']}"
    token="$value"
    break
  done <"$1"
  [ -n "$token" ]
}

# tools: the programs the agent needs, as absolute paths (agent_bash, agent_python,
# agent_orca) and the PATH made of their directories (agent_path); missing lists the
# ones not found. Besides the core's (bash, Python, timeout, gh, orca), the programs the
# event sources declare (event_queue.py host-programs, #1514), after gh and before timeout:
# stock-lab's PATH is the one #1509 wrote. sources_error is why they cannot be asked.
tools() {
  local p dirs=() d seen=" " name found=() orca_app names=(gh) want=() line wanted i err last
  missing=()
  sources_error=""
  agent_bash="$BASH"
  # python3.12 on PATH before a checkout's .venv: the agent outlives worktrees.
  [ -n "$python" ] || python="$(command -v python3.12 2>/dev/null)"
  find_python
  agent_python="$(command -v "$python" 2>/dev/null)"
  agent_orca="$(command -v orca 2>/dev/null)"
  orca_app="${MONITOR_RUNNER_ORCA_APP:-/Applications/Orca.app/Contents/Resources/bin/orca}"
  [ -n "$agent_orca" ] || [ ! -x "$orca_app" ] || agent_orca="$orca_app"
  [ -n "$agent_orca" ] || missing+=(orca)
  [ -n "$agent_python" ] || missing+=(python)
  if [ -n "$agent_python" ]; then
    err="$(mktemp "${TMPDIR:-/tmp}/monitor-runner-err.XXXXXX")" || die "建不了暫存檔" 1
    if wanted="$("$agent_python" -X utf8 "$script_dir/event_queue.py" host-programs 2>"$err")"; then
      while IFS= read -r line; do
        [ -n "$line" ] || continue
        names+=("${line%%$'\t'*}")
        want+=("${line#*$'\t'}")
      done <<<"$wanted"
    else
      sources_error="$(tail -n 3 "$err")"
      sources_error="${sources_error:-event_queue.py host-programs 失敗}"
    fi
    rm -f -- "$err"
  fi
  names+=(timeout)
  last=$((${#names[@]} - 1))
  # The programs monitor.sh and the sources look up by name first, so each name finds the
  # one found here. names[0] is the core's gh and names[last] its timeout; a source's
  # program names[i] in between was declared by want[i - 1]. Files on PATH only (type -P):
  # coordinator_lib.sh defines a timeout() function on a host with gtimeout alone, and
  # command -v would give its name, not a directory (#1514 決定 7623212061).
  for i in "${!names[@]}"; do
    name="${names[$i]}"
    p="$(type -P "$name" 2>/dev/null)"
    if [ -z "$p" ] && [ "$i" = "$last" ]; then
      name=gtimeout
      p="$(type -P gtimeout 2>/dev/null)"
    fi
    if [ -n "$p" ]; then
      dirs+=("$(dirname "$p")")
      found+=("$name=$p")
    elif [ "$i" -gt 0 ] && [ "$i" -lt "$last" ]; then
      missing+=("$name（事件來源 ${want[$((i - 1))]} 要的）")
    else
      missing+=("$name")
    fi
  done
  [ -n "$agent_orca" ] && dirs+=("$(dirname "$agent_orca")") && found+=("orca=$agent_orca")
  dirs+=("$(dirname "$agent_bash")")
  [ -n "$agent_python" ] && dirs+=("$(dirname "$agent_python")")
  dirs+=(/usr/bin /bin /usr/sbin /sbin)
  agent_path=""
  for d in "${dirs[@]}"; do
    case "$seen" in *" $d "*) continue ;; esac
    seen="$seen$d "
    agent_path="${agent_path:+$agent_path:}$d"
  done
  # An earlier directory with another program of the same name would win in the agent.
  for p in "${found[@]}"; do
    name="${p%%=*}"
    d="$(PATH="$agent_path"; type -P "$name" 2>/dev/null)"
    [ "$d" = "${p#*=}" ] || missing+=("$name（agent 的 PATH 會找到 ${d:-別的}，不是 ${p#*=}）")
  done
}

release_check() {
  release="$wf_release_dir"
  [ -f "$release/tools/ops/monitor_runner.sh" ] && [ -f "$release/tools/ops/monitor.sh" ] ||
    die "發佈 checkout 沒有 tools/ops/monitor_runner.sh：$release（先部署含 #1509 的 tag，docs/RELEASE.md）" 1
}
token_file() { printf '%s' "${MONITOR_RUNNER_TOKEN_FILE:-$1/.env}"; }

install_agent() {
  tools
  [ -z "$sources_error" ] || die "問不到事件來源要的程式，不裝少了程式的 agent：$sources_error" 1
  [ ${#missing[@]} = 0 ] || die "找不到 ${missing[*]}，launchd 的 agent 跑不了 monitor（裝好或放上 PATH 後再 install）" 1
  release_check
  read_token "$(token_file "$release")" ||
    echo "注意：發佈 checkout 的認證檔沒有 GH_TOKEN 列，agent 會記原因、不啟動 monitor（docs/ops/MONITOR.md 主機 runner）" >&2
  mkdir -p "$(dirname "$plist")" "$log_dir" || die "建不了 $(dirname "$plist") 或 $log_dir" 1
  "$python" -X utf8 - "$plist.tmp" "$label" "$log_file" "$agent_path" "$process_type" \
    "$agent_bash" "$release/tools/ops/monitor_runner.sh" run \
    --data-dir "$data_dir" --python "$agent_python" --orca "$agent_orca" <<'PY' || die "寫不了 $plist" 1
import plistlib
import sys

out, label, log, path, process_type, *program = sys.argv[1:]
doc = {
    "Label": label,
    "ProgramArguments": program,
    "EnvironmentVariables": {"PATH": path},
    "RunAtLoad": True,
    # Started again whenever it ends: a deploy (code_changed), a lock held elsewhere.
    "KeepAlive": True,
    "ThrottleInterval": 60,
    # Not Background: see this script's head (#1613).
    "ProcessType": process_type,
    "StandardOutPath": log,
    "StandardErrorPath": log,
}
with open(out, "wb") as f:
    plistlib.dump(doc, f)
PY
  mv -f "$plist.tmp" "$plist" || die "寫不了 $plist" 1
  # Not loaded yet is fine; a loaded one is replaced so the new plist takes effect.
  launchctl bootout "$domain/$label" 2>/dev/null
  launchctl bootstrap "$domain" "$plist" ||
    die "launchctl bootstrap $domain $plist 失敗；剛 bootout 時 launchd 可能還沒放手（5: Input/output error），再跑一次 install" 1
  echo "installed $label: $plist -> $release/tools/ops/monitor.sh（佇列 $queue，日誌 $log_file）"
  echo "check: bash tools/ops/monitor_runner.sh status"
}

uninstall_agent() {
  launchctl bootout "$domain/$label" 2>/dev/null
  rm -f -- "$plist"
  echo "uninstalled $label（日誌留著：$log_file；容器的 --once 在下一分鐘接手，鎖被 kill -9 留下時要等心跳滿 3 分鐘、鎖的 alive 滿 330 秒）"
}

status_agent() {
  local out state rc=0 installed
  if [ ! -f "$plist" ]; then
    echo "主機 runner：沒有安裝（$plist 不存在）"
    rc=1
  else
    out="$(launchctl print "$domain/$label" 2>&1)"
    state="$(printf '%s\n' "$out" | sed -n 's/^[[:space:]]*state = //p' | head -n 1)"
    echo "主機 runner：$label（$plist）state=${state:-未載入}"
    printf '%s\n' "$out" | grep -E '^[[:space:]]*(pid|last exit code|runs) = ' | sed 's/^[[:space:]]*/  /'
    [ "$state" = running ] || rc=3
  fi
  if [ -f "$log_file" ]; then
    echo "runner 日誌 $log_file 最後 5 列："
    tail -n 5 "$log_file" | sed 's/^/  /'
  fi
  find_python
  # After launchd's state and the log (#1613 review): without a Python, those are printed.
  if [ -f "$plist" ]; then
    installed="$("$python" -X utf8 -c 'import plistlib, sys
print(plistlib.load(open(sys.argv[1], "rb")).get("ProcessType", ""))' "$plist" 2>/dev/null)"
    if [ "${installed:-}" != "$process_type" ]; then
      echo "主機 runner 的 ProcessType=${installed:-未設}，這版 install 寫 $process_type（#1613）：重跑 bash tools/ops/monitor_runner.sh install"
    fi
  fi
  "$python" -X utf8 "$script_dir/event_queue.py" status "$queue" "$(date -u +%s)" | head -n 1
  return "$rc"
}

trial() {
  local tmp out rc=0 poll env_args=(HOME="$HOME") name failed
  tools
  [ -z "$sources_error" ] || die "問不到事件來源要的程式：$sources_error" 1
  [ ${#missing[@]} = 0 ] || die "找不到 ${missing[*]}（agent 的 PATH 會缺）" 1
  release_check
  read_token "$(token_file "$release")" || die "發佈 checkout 的認證檔沒有 GH_TOKEN 列，agent 不會啟動 monitor" 1
  tmp="$(mktemp -d "${TMPDIR:-/tmp}/monitor-trial.XXXXXX")" || die "建不了暫存目錄" 1
  for name in ${MONITOR_RUNNER_PASS:-}; do
    [ -n "${!name+x}" ] && env_args+=("$name=${!name}")
  done
  # launchd's environment: the plist's PATH and HOME, and the token alone of the env file.
  # Builtins only (not env -i, whose command line would hold the token, #1509 review): in
  # the subshell every variable is unexported, then these are exported, then exec.
  out="$(
    while IFS= read -r name; do export -n "$name" 2>/dev/null; done < <(compgen -e)
    export PATH="$agent_path" GH_TOKEN="$token" "${env_args[@]}"
    exec "$agent_bash" "$release/tools/ops/monitor.sh" --once --record-only --waker none \
      --runner launchd --data-dir "$data_dir" --queue-dir "$tmp/queue" \
      --python "$agent_python" --orca "$agent_orca" 2>&1
  )"
  poll="$(grep ' poll ' "$tmp/queue/monitor.log" 2>/dev/null | tail -n 1)"
  echo "試輪（佇列在暫存目錄，正式佇列 $queue 與鎖不動）：${poll:-沒有 poll 列}"
  if [ -z "$poll" ]; then
    printf '%s\n' "$out" | tail -n 5 | sed 's/^/  /'
    rc=1
  else
    case "$poll" in
      *prs=failed* | *comments=failed*)
        echo "gh：不通（$(printf '%s' "$poll" | sed -n 's/.*gh_error=//p' | sed 's/ runner=[^ ]* host=[^ ]*$//')）"
        rc=1
        ;;
      *) echo "gh：通" ;;
    esac
    case "$poll" in *worktrees=failed*) echo "orca worktree：不通"; rc=1 ;; *) echo "orca worktree：通" ;; esac
    case "$poll" in *terminals=failed*) echo "orca terminal：不通"; rc=1 ;; *) echo "orca terminal：通" ;; esac
    # What each call took (#1613; docs/ops/MONITOR.md 每輪的呼叫耗時).
    grep ' calls ' "$tmp/queue/monitor.log" 2>/dev/null | tail -n 1 | sed 's/.* calls mode=[^ ]* /耗時：/'
    failed="$(grep ' source_failed ' "$tmp/queue/monitor.log" | sed 's/.* source_failed mode=[^ ]* //')"
    if [ -n "$failed" ]; then
      printf '%s\n' "$failed" | sed 's/^\([^ ]*\) /事件來源 \1：不通（/; s/$/）/'
      rc=1
    else
      echo "事件來源：通"
    fi
  fi
  rm -rf -- "$tmp"
  return "$rc"
}

run() {
  local data="$data_dir" py="" orca_arg=()
  while [ $# -gt 0 ]; do
    case "$1" in
      --data-dir | --python | --orca)
        [ $# -ge 2 ] || die "$1 needs a value" 64
        case "$1" in
          --data-dir) data="$2" ;;
          --python) py="$2" ;;
          --orca) orca_arg=(--orca "$2") ;;
        esac
        shift 2
        ;;
      *) usage ;;
    esac
  done
  # This checkout: launchd runs the release checkout's copy of this script.
  if ! read_token "$(token_file "$repo_root")"; then
    echo "$(stamp) no_token 認證檔沒有 GH_TOKEN 列，不啟動 monitor（不用主機的 gh 登入）：$(token_file "$repo_root")"
    sleep "${MONITOR_RUNNER_RETRY_S:-300}" &
    wait $!
    exit 78
  fi
  echo "$(stamp) start $repo_root/tools/ops/monitor.sh pid=$$"
  export GH_TOKEN="$token"
  unset token
  # exec: launchd's TERM reaches monitor.sh, which removes its lock. Its poll lines are in
  # <queue>/monitor.log; stderr stays in the runner log.
  exec "$BASH" "$script_dir/monitor.sh" --interval 60 --runner launchd --data-dir "$data" \
    ${py:+--python "$py"} ${orca_arg[@]+"${orca_arg[@]}"} >/dev/null
}

case "${1:-}" in
  install) [ $# = 1 ] || usage; install_agent ;;
  uninstall) [ $# = 1 ] || usage; uninstall_agent ;;
  status) [ $# = 1 ] || usage; status_agent ;;
  trial) [ $# = 1 ] || usage; trial ;;
  run) shift; run "$@" ;;
  *) usage ;;
esac
