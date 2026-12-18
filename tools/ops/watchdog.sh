#!/usr/bin/env bash
# Schedule watchdog, run at :15 and :45 of every hour by worker.cli serve in the
# scheduler container (backend/worker/serve.py). Checks the daily, news and news-llm jobs
# for anomalies from their logs and the read-only database, the data
# invariants in that database and the event monitor's heartbeat (#316), and
# comments on #1; also whether claude -p and gh were refused for their
# credentials (CLAUDE_CODE_OAUTH_TOKEN, GH_TOKEN; #337). Operation:
# docs/ops/WATCHDOG.md. Every run appends to <data>/logs/watchdog.log.
#
# Usage: watchdog.sh [--dry-run] [--data-dir DIR] [--monitor-dir DIR] [--python EXE]
#   --dry-run       decide and print the actions; no gh call, no comment
#   --data-dir      default $STOCK_DATA_DIR, then $HOME/stock-lab-data
#   --monitor-dir   the event monitor's queue directory, default <data>/logs (serve gives
#                   the scheduler container's mount of the host's queue directory, #338;
#                   the host runner of #1509 writes the same directory)
#   --python        default $STOCK_PYTHON, then this checkout's .venv, then python3
# A relative DIR is taken from the current directory (#326). A run that holds the
# lock also removes the work directories that killed runs left in <data>/logs.
# Test hook: WATCHDOG_NOW (epoch seconds).
set -u
export LANG=C.UTF-8 LC_ALL=C.UTF-8

script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
repo_root="$(cd "$script_dir/../.." && pwd)"
arguments=("$@")
dry_run=0
data_dir="${STOCK_DATA_DIR:-$HOME/stock-lab-data}"
python="${STOCK_PYTHON:-}"
monitor_dir=""
while [ $# -gt 0 ]; do
  case "$1" in
    --dry-run) dry_run=1 ;;
    --data-dir) data_dir="${2:?--data-dir needs a value}"; shift ;;
    --monitor-dir) monitor_dir="${2:?--monitor-dir needs a value}"; shift ;;
    --python) python="${2:?--python needs a value}"; shift ;;
    -h|--help) sed -n '2,18p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 64 ;;
  esac
  shift
done

# The run that takes the lock starts the locked run from backend/ (below), so a
# relative directory would name one place here and another there: the lock in the
# caller's directory, the log, the database and the heartbeat in backend/ (#326).
# Both are made absolute now, and the locked run gets the absolute ones (the last
# --data-dir and --monitor-dir of its arguments win).
absolute() { # absolute DIR: DIR from the current directory unless it already is absolute
  case "$1" in
    # A drive path has the separator after the colon: a:b is a relative name (#448).
    /*|[A-Za-z]:[\\/]*) printf '%s' "$1" ;;
    *) printf '%s/%s' "$PWD" "${1#./}" ;;
  esac
}
data_dir="$(absolute "$data_dir")"
# The helpers run from backend/ too, and data_check.py finds the stored raw files
# from STOCK_DATA_DIR.
[ -z "${STOCK_DATA_DIR:-}" ] || export STOCK_DATA_DIR="$(absolute "$STOCK_DATA_DIR")"
arguments+=(--data-dir "$data_dir")
if [ -n "$monitor_dir" ]; then
  monitor_dir="$(absolute "$monitor_dir")"
  arguments+=(--monitor-dir "$monitor_dir")
fi

GH_REPO='YiCheng0608/stock-lab'
NEWS_INTERVAL_SECONDS=7200
# The us job (#568, #681): Tuesday to Saturday 07:30, 08:30 and 09:30, so the longest gap
# between its logs is Saturday to Tuesday (3 days); one day more is stale.
US_STALE_SECONDS=$((4 * 86400))
US_FAILED_RUNS=2
# notify (#728): Monday to Friday 08:45; judged from 09:10, so the :15 run reports it before
# the 09:00 open is long past.
NOTIFY_AFTER_HM=910
# preopen (#760): Monday to Friday 08:20, at most 15 minutes plus serve's 5-minute
# backstop; judged from 09:00, so the 09:15 run reports it.
PREOPEN_AFTER_HM=900
# premarket-ai (#1041): Monday to Friday 08:21, at most 12 minutes plus serve's 5-minute
# backstop, only between 08:21 and 08:45; judged from 09:15 (the 09:15 run).
PREMARKET_AI_AFTER_HM=915
# ai-list (#1145): Monday to Friday 08:21 beside premarket-ai, the same limits and
# window; judged from 09:15 (the 09:15 run).
AI_LIST_AFTER_HM=915
# ai-short (#1231): Monday to Friday 08:21 beside premarket-ai and ai-list, the same
# limits and window; judged from 09:15 (the 09:15 run).
AI_SHORT_AFTER_HM=915
# intraday (#801): Monday to Friday 08:59 to 13:31, a round a minute from 09:00 to 13:30;
# judged from 13:45 (the 13:45 run), after its last round.
INTRADAY_AFTER_HM=1345
INTRADAY_POLLS=271
# The day's daily is judged from 23:10 Taipei (#466): its log, its result and the
# data check. By then the 23:00 trigger (the retry of a 21:30 that failed or did
# not run, or the institutional refetch after a 21:30 success) has written its
# log line and schedule_runs row, so a 21:30 that 23:00 still retries is not
# reported early. That leaves the 23:15 and 23:45 runs; a 23:00 retry still
# running at 23:15 is judged at 23:45.
DAILY_RESULT_AFTER_HM=2310
# The trading day before is judged again from 00:30 (#466 review): a run started at
# 23:00 is past serve's 80-minute limit and 5-minute backstop by then.
DAILY_PREVIOUS_AFTER_HM=0030
DAILY_PREVIOUS_RUNNING_MINUTES=85
# The daily data check (#390): DATA_CHECK_MAX_DAYS checks of at most
# DATA_CHECK_TIMEOUT_SECONDS each stay inside the task's 10-minute limit.
DATA_CHECK_TIMEOUT_SECONDS=240
DATA_CHECK_MAX_DAYS=2
DATA_CHECK_LOOKBACK_DAYS=4
DATA_CHECK_LAST_HM=2345
# Maintenance mode (#468): on longer than this is reported, so that it is not forgotten.
MAINTENANCE_MAX_HOURS=12

now="${WATCHDOG_NOW:-$(date -u +%s)}"
data_check_timeout="${WATCHDOG_DATA_CHECK_TIMEOUT:-$DATA_CHECK_TIMEOUT_SECONDS}"
logs="$data_dir/logs"
log_file="$logs/watchdog.log"
monitor_dir="${monitor_dir:-$logs}"
mkdir -p "$logs" || exit 1

iso() { date -u -d "@$1" +%Y-%m-%dT%H:%M:%SZ; }

# log EVENT "key=value ..." "說明": one line in the log, echoed to stdout.
log() {
  local line
  line="$(iso "$now") $1"
  [ -n "$2" ] && line="$line $2"
  [ "$dry_run" = 1 ] && line="$line dry_run=1"
  line="$line | $3"
  printf '%s\n' "$line" >>"$log_file"
  printf '%s\n' "$line"
}

# --- python (lock and read-only database checks) --------------------------------
found=0  # 1 once an anomaly is reported or a check could not run
python_missing=""
if [ -z "$python" ]; then
  for candidate in "$repo_root/.venv/bin/python" python3 python; do
    if "$candidate" -c 'import sys' >/dev/null 2>&1; then python="$candidate"; break; fi
  done
fi
if [ -z "$python" ] || ! "$python" -c 'import sys' >/dev/null 2>&1; then
  python_missing="${python:-none}"
  python=""
fi

# --- lock -----------------------------------------------------------------------
# The file lock of the scheduled jobs (backend/worker/job.py): Python holds it
# and runs this script again as its child; the OS drops it when Python ends,
# killed or not, and the child ends with it (#313; replaces the lock directory
# that a killed run left behind for 30 minutes, #224). Without Python the run
# goes unlocked; scheduled runs still do not overlap: serve starts them 30 minutes
# apart and ends one after 10 (backend/worker/serve.py).
#
# WATCHDOG_LOCK_HELD only tells the run it starts not to take the lock again; it
# proves nothing, since anyone can type it. What a run needs to remove work
# directories is that its parent is the lock runner of this lock, which only starts
# its command after it holds the lock and holds it until the command ends. That is
# read from /proc (the kernel's view), not from the environment (#448).
lock_file="$data_dir/locks/watchdog.lock"
# The command line `-m worker.job lock FILE --` is a contract with backend/worker/job.py
# (main): a change to it makes this return 1 and only logs lock_unverified; the
# watchdog tests that remove left work directories then fail.
parent_holds_lock() { # the parent process is `-m worker.job lock "$lock_file" --`
  local args=() i
  [ -r "/proc/$PPID/cmdline" ] && mapfile -d '' -t args <"/proc/$PPID/cmdline" || return 1
  for ((i = 1; i + 3 < ${#args[@]}; i++)); do
    [ "${args[i - 1]}" = -m ] && [ "${args[i]}" = worker.job ] && [ "${args[i + 1]}" = lock ] \
      && [ "${args[i + 2]}" = "$lock_file" ] && [ "${args[i + 3]}" = -- ] && return 0
  done
  return 1
}
if [ -n "$python" ] && [ -z "${WATCHDOG_LOCK_HELD:-}" ]; then
  (cd "$repo_root/backend" && WATCHDOG_LOCK_HELD=1 exec "$python" -X utf8 -m worker.job \
    lock "$lock_file" -- "$BASH" "$script_dir/watchdog.sh" "${arguments[@]}")
  status=$?
  if [ "$status" = 75 ]; then
    log locked "" "上一次執行仍持有 lock，本次略過"
    exit 0
  fi
  exit "$status"
fi
work="$(mktemp -d "$logs/.watchdog.XXXXXX")" || exit 1
trap 'rm -rf "$work"' EXIT

# Work directories of killed runs (#326): SIGKILL skips the trap above, so a run
# killed at the task's time limit left its logs/.watchdog.XXXXXX behind for good.
# Only a run that holds the lock removes them: then no other run is going, so every
# directory but this run's own (never listed, whatever the order) is left over. A
# run without Python is unlocked and removes nothing; a link or a file with such a
# name is not a work directory. A dry run only says what it would remove.
# "Holds the lock" is parent_holds_lock, not WATCHDOG_LOCK_HELD: a run with the flag
# typed by hand goes on without the lock and without removing anything (#448).
lock_proven=0
if [ -n "${WATCHDOG_LOCK_HELD:-}" ]; then
  if parent_holds_lock; then
    lock_proven=1
  else
    log lock_unverified "" "WATCHDOG_LOCK_HELD 已設定，但上層程序不是持有 $lock_file 的 worker.job lock：本次沒有鎖，不清理殘留的工作目錄"
  fi
fi
if [ "$lock_proven" = 1 ]; then
  stale_work=()
  for stale in "$logs"/.watchdog.??????; do
    [ "$stale" != "$work" ] && [ -d "$stale" ] && [ ! -L "$stale" ] && stale_work+=("$stale")
  done
  if [ "${#stale_work[@]}" -gt 0 ]; then
    if [ "$dry_run" = 1 ]; then
      log stale_work_planned "count=${#stale_work[@]}" "將移除被強制終止的看門狗殘留的工作目錄：${stale_work[*]##*/}"
    else
      removed=()
      kept=()
      for stale in "${stale_work[@]}"; do
        rm -rf -- "$stale"
        if [ -e "$stale" ]; then kept+=("${stale##*/}"); else removed+=("${stale##*/}"); fi
      done
      [ "${#removed[@]}" -gt 0 ] && log stale_work_removed "count=${#removed[@]}" "已移除被強制終止的看門狗殘留的工作目錄：${removed[*]}"
      [ "${#kept[@]}" -gt 0 ] && log stale_work_not_removed "count=${#kept[@]}" "殘留的工作目錄刪不掉：${kept[*]}"
    fi
  fi
fi

if [ -n "$python_missing" ]; then
  log python_missing "python=$python_missing" "找不到可用的 Python，跳過 DB 檢查（daily 結果、news_llm、資料不變量）；日誌檢查照做"
  found=1
fi
helper() { "$python" -X utf8 "$script_dir/watchdog_helper.py" "$@"; }

# --- anomalies (gh and files only) -----------------------------------------------
taipei=$((now + 28800))
taipei_date="$(date -u -d "@$taipei" +%Y%m%d)"
taipei_iso="$(date -u -d "@$taipei" +%Y-%m-%d)"
taipei_hm="$(date -u -d "@$taipei" +%H%M)"
taipei_dow="$(date -u -d "@$taipei" +%u)"

# gh_auth_error EXIT ERR_FILE (#337), shared with monitor.sh.
. "$script_dir/gh_auth.sh"
gh_state=ok  # unauthorized once GitHub refuses gh's credentials in this run

gh_refused() { # gh_refused EXIT ERR_FILE: log a refused gh call
  gh_state=unauthorized
  found=1
  log gh_auth_failed "exit=$1 date=$taipei_date" "GitHub 拒絕 gh 的認證（$(tail -n 1 "$2" 2>/dev/null)）：本次異常無法在 #1 留言，恢復後補留；請更新 .env 的 GH_TOKEN"
}

anomaly() { # anomaly KEY SUMMARY [DETAILS_FILE]: at most one #1 comment per key per Taipei day
  local key="$1" body status
  found=1
  if grep -qF " anomaly_commented key=$key date=$taipei_date" "$log_file" 2>/dev/null; then
    log anomaly_already_commented "key=$key date=$taipei_date" "今日已就此異常留言，不再留"
    return
  fi
  body="待使用者：$2
${3:+
$(cat "$3")
}
（看門狗 \`tools/ops/watchdog.sh\` 自動留言，同一異常每日最多一則；日誌 \`$log_file\`。）"
  if [ "$dry_run" = 1 ]; then
    log anomaly_planned "key=$key date=$taipei_date" "將在 #1 留言"
    printf '將在 #1 留言：\n%s\n' "$body"
    return
  fi
  # Not marked commented: the next run after gh is accepted again posts it.
  if [ "$gh_state" = unauthorized ]; then
    log anomaly_not_commented "key=$key date=$taipei_date" "gh 未通過認證，未在 #1 留言：$2"
    return
  fi
  printf '%s\n' "$body" >"$work/comment.md"
  gh issue comment 1 --repo "$GH_REPO" --body-file "$work/comment.md" >"$work/gh.out" 2>"$work/gh.err"
  status=$?
  if [ "$status" = 0 ]; then
    log anomaly_commented "key=$key date=$taipei_date url=$(tail -n 1 "$work/gh.out")" "已在 #1 留言：$2"
  elif gh_auth_error "$status" "$work/gh.err"; then
    gh_refused "$status" "$work/gh.err"
    log anomaly_not_commented "key=$key date=$taipei_date" "gh 未通過認證，未在 #1 留言：$2"
  else
    log anomaly_comment_failed "key=$key" "#1 留言失敗：$(tail -n 1 "$work/gh.err" 2>/dev/null)"
  fi
}

# gh: one read of the repository each run, so an expired GH_TOKEN is found on a
# run without anomalies too. A refusal is logged every run; once gh is accepted
# again, one #1 comment (key gh_auth) covers the runs since the last one.
if [ "$dry_run" = 0 ]; then
  gh api "repos/$GH_REPO" --jq .full_name >"$work/probe.out" 2>"$work/probe.err"
  status=$?
  if [ "$status" != 0 ]; then
    if gh_auth_error "$status" "$work/probe.err"; then
      gh_refused "$status" "$work/probe.err"
    else
      log gh_probe_failed "exit=$status" "讀取 repo 失敗（不是認證錯誤）：$(tail -n 1 "$work/probe.err" 2>/dev/null)；照常嘗試留言"
    fi
  fi
fi
if [ "$gh_state" = ok ]; then
  # "<runs> <first> <last> <keys>" of the gh_auth_failed lines after the last
  # gh_auth comment; keys are the anomalies not commented meanwhile.
  outage="$(awk '
    / anomaly_commented key=gh_auth / { n = 0; first = ""; split("", seen); keys = "" }
    / gh_auth_failed / { n++; if (first == "") first = $1; last = $1 }
    / anomaly_not_commented / && n {
      for (i = 2; i <= NF; i++) if ($i ~ /^key=/) {
        k = substr($i, 5)
        if (k != "gh_auth" && !(k in seen)) { seen[k] = 1; keys = keys (keys == "" ? "" : ",") k }
      }
    }
    END { if (n) print n, first, last, (keys == "" ? "-" : keys) }
  ' "$log_file" 2>/dev/null)"
  if [ -n "$outage" ]; then
    read -r outage_runs outage_first outage_last outage_keys <<<"$outage"
    missed="期間沒有其他異常"
    [ "$outage_keys" != - ] && missed="期間沒能留言的異常：\`${outage_keys//,/\`、\`}\`，仍存在的本次照常留言"
    anomaly gh_auth "gh 認證：$outage_first 到 $outage_last 的 $outage_runs 次看門狗執行，GitHub 都拒絕了 gh 的認證（\`HTTP 401\` 或沒有 token），這段期間看門狗無法在 #1 留言；$missed。請確認 \`.env\` 的 \`GH_TOKEN\`（fine-grained PAT）的到期日，換新 token 後重啟 scheduler 容器。"
  fi
fi

# Maintenance mode (#468, backend/worker/job.py): while <data>/locks/maintenance is
# there, the daily and news jobs only log `skipped reason=maintenance` and write no
# run row. Each run logs that it is on; on past MAINTENANCE_MAX_HOURS is reported. A
# day whose daily only skipped for it (no run row) is not reported below. Without
# Python the marker is dated by its modification time.
maintenance_marker="$data_dir/locks/maintenance"
if [ -e "$maintenance_marker" ]; then
  state=""
  [ -n "$python" ] && state="$(helper maintenance "$maintenance_marker" "$now" 2>>"$work/helper.err")"
  if [ -z "$state" ] && modified="$(stat -c %Y "$maintenance_marker" 2>/dev/null)"; then
    state="on $((now - modified)) $(iso "$modified") unknown"
  fi
  if [ "${state%% *}" = on ]; then
    read -r _ maintenance_age maintenance_since maintenance_reason <<<"$state"
    log maintenance_on "since=$maintenance_since hours=$((maintenance_age / 3600))" "維護模式中（原因：$maintenance_reason）：daily 與 news 只記 skipped，看門狗與 monitor 照常"
    if [ "$maintenance_age" -gt $((MAINTENANCE_MAX_HOURS * 3600)) ]; then
      anomaly maintenance_long "維護模式：自 $maintenance_since 開啟已 $((maintenance_age / 3600)) 小時（上限 $MAINTENANCE_MAX_HOURS 小時；原因：$maintenance_reason），這段期間 daily 與 news 都沒有執行。維護做完了就關掉：\`docker compose -p <P> exec scheduler python -m worker.cli maintenance off --reason '<做完什麼>'\`；還要繼續就不用處理，每天會再提醒一次（docs/ops/SCHEDULING.md 維護模式）。"
    fi
  fi
fi
# Expired (#468 AC-5): serve removed the marker of a backfill or backtest that stopped
# beating (killed without its finally, e.g. SIGKILL or the OOM killer). Daily and news
# run again, but the command did not finish: reported once a Taipei day.
if [ -n "$python" ]; then
  expired="$(helper maintenance-expired "$logs/maintenance.log" "$now" 2>>"$work/helper.err")" || expired=""
  if [ -n "$expired" ]; then
    read -r expired_at expired_owner expired_pid expired_minutes expired_reason <<<"$expired"
    anomaly maintenance_expired "維護模式：\`$expired_owner\`（pid $expired_pid，\`$expired_reason\`）的心跳停了 $expired_minutes 分鐘，serve 在 $expired_at 自動解除維護模式，daily 與 news 已恢復。這個作業沒有正常結束（可能被 OOM 或 SIGKILL 結束），請查它的輸出與 \`$logs/maintenance.log\`，必要時以相同參數重跑（回補會從 manifest 續做）。"
  fi
fi
skipped_for_maintenance() { # skipped_for_maintenance LOG: a daily of that log skipped for maintenance
  [ -f "$1" ] && grep -qE '^===== skipped reason=maintenance ' "$1"
}

# daily: from 23:10 on a weekday, the day's log needs an end line (only once daily
# logs exist; daily-*.log* counts the ones job.py gzipped after 7 days, #1440). A 21:30 run ends by its 80-minute limit (backend/worker/serve.py), and
# a 23:00 trigger that finds it running writes an end line of its own.
if compgen -G "$logs/daily-*.log*" >/dev/null && [ "$taipei_dow" -le 5 ] \
  && [ $((10#$taipei_hm)) -ge "$DAILY_RESULT_AFTER_HM" ]; then
  daily_log="$logs/daily-$taipei_date.log"
  if [ ! -f "$daily_log" ]; then
    anomaly daily_no_end "daily 排程：台北 $taipei_date 已過 23:00 的重試，\`$daily_log\` 不存在（今日未執行）。"
  elif ! grep -qE '^===== .* end exit=' "$daily_log"; then
    anomaly daily_no_end "daily 排程：台北 $taipei_date 已過 23:00 的重試，\`$daily_log\` 沒有結束列（可能卡住或中斷）。"
  fi
fi

# daily: from 23:10 on a weekday, the day's runs in schedule_runs (read-only
# database) must have ended success or non_trading_day.
if [ -n "$python" ] && [ -f "$data_dir/stock.db" ] && compgen -G "$logs/daily-*.log*" >/dev/null \
  && [ "$taipei_dow" -le 5 ] && [ $((10#$taipei_hm)) -ge "$DAILY_RESULT_AFTER_HM" ]; then
  result="$(helper daily-result "$data_dir/stock.db" "$taipei_iso" "$now" 2>>"$work/helper.err")" || result=error
  case "$result" in
    success|non_trading_day|running|skip) ;;
    none)
      # Without a log the daily_no_end check above has reported it already. A daily
      # that only skipped for maintenance mode wrote no row (#468).
      if skipped_for_maintenance "$logs/daily-$taipei_date.log"; then
        log daily_maintenance "date=$taipei_iso" "daily 因維護模式跳過，沒有 run 列，不算異常"
      else
        [ -f "$logs/daily-$taipei_date.log" ] && anomaly daily_result "daily 排程：台北 $taipei_iso 有日誌但 \`schedule_runs\` 沒有這一天的 run（worker 未能啟動），請看 \`$logs/daily-$taipei_date.log\`。"
      fi ;;
    error) found=1; log daily_check_failed "" "讀取 stock.db 的 schedule_runs 失敗：$(tail -n 1 "$work/helper.err" 2>/dev/null)" ;;
    catchup_incomplete) anomaly daily_result "daily 排程：台北 $taipei_iso 當日成功，但補抓前幾個交易日沒有補齊（catchup），請查 \`python -m worker.cli schedule-runs --date $taipei_iso\` 的 catchup 步驟，必要時依 docs/ops/SCHEDULING.md 重跑與回補 手動 backfill。" ;;
    *) anomaly daily_result "daily 排程：台北 $taipei_iso 的 daily 結果是 \`$result\`（不是 success／non_trading_day），請查 \`python -m worker.cli schedule-runs --date $taipei_iso\` 與 \`$logs/daily-$taipei_date.log\`。" ;;
  esac
fi

# daily, the trading day before (#466 review 6641540634): a 23:00 retry (or a catch-up
# after a restart) that hangs is still running at 23:45 and only ended by its job at
# 00:20, after the day's checks. So from 00:30 the last weekday before today is judged
# as above, with a run still running past serve's limit and backstop
# (DAILY_PREVIOUS_RUNNING_MINUTES) failed. Once per day: not when that night already
# commented on it (key daily_result, its date) or an earlier run did (key
# daily_result_<date>, e.g. Saturday's for Friday).
if [ -n "$python" ] && [ -f "$data_dir/stock.db" ] && compgen -G "$logs/daily-*.log*" >/dev/null \
  && [ $((10#$taipei_hm)) -ge "$DAILY_PREVIOUS_AFTER_HM" ]; then
  previous=$((taipei - 86400))
  while [ "$(date -u -d "@$previous" +%u)" -gt 5 ]; do previous=$((previous - 86400)); done
  previous_iso="$(date -u -d "@$previous" +%Y-%m-%d)"
  previous_date="$(date -u -d "@$previous" +%Y%m%d)"
  if ! grep -qF " anomaly_commented key=daily_result date=$previous_date " "$log_file" 2>/dev/null \
    && ! grep -qF " anomaly_commented key=daily_result_$previous_date " "$log_file" 2>/dev/null; then
    result="$(helper daily-result "$data_dir/stock.db" "$previous_iso" "$now" "$DAILY_PREVIOUS_RUNNING_MINUTES" 2>>"$work/helper.err")" || result=error
    case "$result" in
      success|non_trading_day|running|skip) ;;
      none)
        if skipped_for_maintenance "$logs/daily-$previous_date.log"; then
          # Maintenance across midnight (#468 review 6647096392): 21:30 and 23:00 both
          # skipped, ended after midnight, so serve's catch-up (today's date only) never ran it.
          anomaly "daily_result_$previous_date" "daily 排程：台北 $previous_iso（前一個交易日）的 daily 因維護模式整晚都被跳過（21:30 與 23:00 都在維護中，午夜後才解除），沒有補跑。下一個交易日 daily 的 catchup 會補抓這一天的 collect，但不補 analyze、candidates 等；要這一天的訊號與候選，請在維護結束後手動跑 \`python -m worker.cli daily --date $previous_iso\`（docs/ops/SCHEDULING.md 維護模式）。"
        else
          [ -f "$logs/daily-$previous_date.log" ] && anomaly "daily_result_$previous_date" "daily 排程：台北 $previous_iso（前一個交易日）有日誌但 \`schedule_runs\` 沒有這一天的 run（worker 未能啟動），請看 \`$logs/daily-$previous_date.log\`。"
        fi ;;
      error) found=1; log daily_check_failed "date=$previous_iso" "讀取 stock.db 的 schedule_runs 失敗：$(tail -n 1 "$work/helper.err" 2>/dev/null)" ;;
      catchup_incomplete) anomaly "daily_result_$previous_date" "daily 排程：台北 $previous_iso（前一個交易日）成功，但補抓前幾個交易日沒有補齊（catchup），請查 \`python -m worker.cli schedule-runs --date $previous_iso\` 的 catchup 步驟，必要時依 docs/ops/SCHEDULING.md 重跑與回補 手動 backfill。" ;;
      *) anomaly "daily_result_$previous_date" "daily 排程：台北 $previous_iso（前一個交易日）的 daily 結果是 \`$result\`（不是 success／non_trading_day；仍是 running 而超過 ${DAILY_PREVIOUS_RUNNING_MINUTES} 分的視為 failed，例如 23:00 的重試卡住），請查 \`python -m worker.cli schedule-runs --date $previous_iso\` 與 \`$logs/daily-$previous_date.log\`。" ;;
    esac
  fi
fi

# Daily data check (#390): each trading day whose daily ended success is
# checked once, from 23:10 (after the 23:00 institutional refetch): the day's
# rows against their official raw captures (tools/ops/data_check.py; it also
# requests the day's official ex-right result tables). Read-only; nothing is
# repaired. A day is settled once its check is logged data_check_done (no
# finding, or the finding comment posted) or its "not checked" comment is
# posted; until then each run retries it. Today's last chance is the 23:45 run;
# a day the night left unsettled (machine off, past midnight) is checked by
# the next runs, within DATA_CHECK_LOOKBACK_DAYS, with one chance. At most
# DATA_CHECK_MAX_DAYS checks a run, oldest first.
# Test hooks: WATCHDOG_DATA_CHECK_ARGS (extra helper arguments; --offline),
# WATCHDOG_DATA_CHECK_TIMEOUT (seconds).
data_check_settled() { # data_check_settled ISO COMPACT
  grep -F " data_check_done date=$1 " "$log_file" 2>/dev/null | grep -qvF " dry_run=1" \
    || grep -qF " anomaly_commented key=data_check_incomplete_$2 " "$log_file" 2>/dev/null
}

data_check_day() { # data_check_day ISO COMPACT LAST: check one day; LAST=1 comments a check it could not finish
  local day="$1" compact="$2" last="$3" check status state facts reason
  # shellcheck disable=SC2086
  check="$(timeout "$data_check_timeout" "$python" -X utf8 "$script_dir/watchdog_helper.py" data-check "$data_dir/stock.db" "$day" --scratch "$work" ${WATCHDOG_DATA_CHECK_ARGS:-} 2>>"$work/helper.err")"
  status=$?
  if [ "$status" = 124 ]; then
    found=1
    reason="逾時（${data_check_timeout} 秒）"
    log data_check_failed "date=$day exit=124" "當日資料核對逾時（${data_check_timeout} 秒），下次再試"
  elif [ "$status" != 0 ]; then
    found=1
    reason="失敗（exit $status：$(tail -n 1 "$work/helper.err" 2>/dev/null)）"
    log data_check_failed "date=$day exit=$status" "當日資料核對失敗：$(tail -n 1 "$work/helper.err" 2>/dev/null)；下次再試"
  else
    read -r _ state facts <<<"${check%%$'\n'*}"
    case "$state" in
      ok) log data_check_done "$facts" "當日資料核對無不一致"; return ;;
      skip) return ;;  # a database without the checked tables
      violation)
        printf '%s\n' "${check#*$'\n'}" >"$work/data_check.md"
        anomaly "data_check_$compact" "當日資料核對：交易日 $day 寫進 DB 的資料與官方 raw 有 $(printf '%s\n' $facts | sed -n 's/^findings=//p') 筆不一致（明細如下，資料未修正）。請依 docs/ops/WATCHDOG.md 判斷要開 Issue 修正或重跑。" "$work/data_check.md"
        # Settled only once the comment is on #1 (now or earlier): a failed
        # gh call leaves the day to the next run.
        if [ "$dry_run" = 1 ] || grep -qF " anomaly_commented key=data_check_$compact " "$log_file"; then
          log data_check_done "$facts" "當日資料核對有不一致，已在 #1 留言"
          return
        fi
        reason="有 $(printf '%s\n' $facts | sed -n 's/^findings=//p') 筆不一致，但 #1 留言沒有送出" ;;
      pending)
        reason="法人重抓一直是 running"
        log data_check_pending "$facts" "法人重抓仍在執行，下次再核對" ;;
      *)
        found=1
        reason="輸出無法判讀（${check%%$'\n'*}）"
        log data_check_failed "date=$day" "當日資料核對輸出無法判讀：${check%%$'\n'*}；下次再試" ;;
    esac
  fi
  [ "$last" = 1 ] || return 0
  anomaly "data_check_incomplete_$compact" "當日資料核對：交易日 $day 沒有核對完，原因：$reason。看門狗不會再自動核對這一天；請手動跑 \`python tools/ops/watchdog_helper.py data-check $data_dir/stock.db $day --all\`，依 docs/ops/WATCHDOG.md 處理，並查 \`$log_file\` 的 \`data_check_*\` 列。"
}

if [ -n "$python" ] && [ -f "$data_dir/stock.db" ] && compgen -G "$logs/daily-*.log*" >/dev/null; then
  checked=0
  for back in $(seq "$DATA_CHECK_LOOKBACK_DAYS" -1 0); do
    at=$((taipei - back * 86400))
    day="$(date -u -d "@$at" +%Y-%m-%d)"
    compact="$(date -u -d "@$at" +%Y%m%d)"
    [ "$(date -u -d "@$at" +%u)" -le 5 ] && [ -f "$logs/daily-$compact.log" ] || continue
    last=1
    if [ "$back" = 0 ]; then
      [ $((10#$taipei_hm)) -ge "$DAILY_RESULT_AFTER_HM" ] || continue
      [ $((10#$taipei_hm)) -ge "$DATA_CHECK_LAST_HM" ] || last=0
    fi
    data_check_settled "$day" "$compact" && continue
    [ "$checked" -lt "$DATA_CHECK_MAX_DAYS" ] || break
    outcome="$(helper daily-result "$data_dir/stock.db" "$day" "$now" 2>>"$work/helper.err")" || continue
    [ "$outcome" = success ] || continue
    checked=$((checked + 1))
    data_check_day "$day" "$compact" "$last"
  done
fi

# news: runs every 2 hours; three missed runs in a row (only once news logs exist). A log
# job.py gzipped after 7 days (#1440) keeps its mtime and counts too, so a job stopped for
# more than 7 days is still reported.
newest=0
for file in "$logs"/news-*.log "$logs"/news-*.log.gz; do
  [ -f "$file" ] || continue
  mtime="$(stat -c %Y "$file")"
  [ "$mtime" -gt "$newest" ] && newest="$mtime"
done
if [ "$newest" -gt 0 ] && [ $((now - newest)) -gt $((3 * NEWS_INTERVAL_SECONDS)) ]; then
  anomaly news_no_log "news 排程：最新日誌寫於 $(iso "$newest")，已連續 3 次（每 2 小時一次）沒有新日誌。"
fi

# us (#568): no new log for 4 days, or the last two runs ended with a non-zero exit
# (partial 2, failed 1); only once us logs exist. Gzipped logs (older than 7 days, #1440)
# count for the newest; the end lines are read from the .log files only.
newest=0
us_files=()
for file in "$logs"/us-*.log "$logs"/us-*.log.gz; do
  [ -f "$file" ] || continue
  [[ "$file" == *.log ]] && us_files+=("$file")
  mtime="$(stat -c %Y "$file")"
  [ "$mtime" -gt "$newest" ] && newest="$mtime"
done
if [ "$newest" -gt 0 ] && [ $((now - newest)) -gt "$US_STALE_SECONDS" ]; then
  anomaly us_no_log "美股 us 排程：最新日誌寫於 $(iso "$newest")，已超過 4 天沒有新日誌（週二至週六 07:30、08:30、09:30 跑 \`index-bars us-collect\`）。"
fi
if [ "${#us_files[@]}" -gt 0 ]; then
  us_exits="$(cat "${us_files[@]}" | sed -nE 's/^===== [^ ]+ end exit=([0-9]+) .*/\1/p' | tail -n "$US_FAILED_RUNS")"
  if [ "$(printf '%s\n' "$us_exits" | grep -c .)" = "$US_FAILED_RUNS" ] \
    && ! printf '%s\n' "$us_exits" | grep -qx 0; then
    anomaly us_failed "美股 us 排程：最近 $US_FAILED_RUNS 次都沒有成功（exit $(printf '%s' "$us_exits" | tr '\n' ' ')），請查 \`logs/us-*.log\` 與 \`/api/ingestion-runs?q=us_index_collect&include_metadata=true\`；修好後跑 \`worker.cli job us --trigger manual --min-free-memory-gb 2\`。"
  fi
fi

# unfinished_run LOG: a run of the day's job log started and never ended (#760 review
# 6890045056). The runs of a day append to one file, a concurrent one interleaved
# (already_running), so an earlier run's end line must not hide a later stuck run:
# count the start lines against the end lines.
unfinished_run() {
  local starts ends
  starts="$(grep -cE '^===== [^ ]+ start ' "$1")"
  ends="$(grep -cE '^===== [^ ]+ end exit=' "$1")"
  [ "$starts" -gt "$ends" ]
}

# notify (#728): Monday to Friday from 09:10, the day's notify log is missing or has a run
# without its end line (serve did not run it; a closed day still logs skipped
# non_trading_day), or its last outcome is failed. not_configured is no failure. Only
# once notify logs exist.
notify_log="$logs/notify-$taipei_date.log"
if compgen -G "$logs/notify-*.log" >/dev/null && [ "$taipei_dow" -le 5 ] \
  && [ $((10#$taipei_hm)) -ge "$NOTIFY_AFTER_HM" ]; then
  notify_resend="\`docker compose -p <P> exec scheduler python -m worker.cli notify --send --trigger manual\`"
  if [ ! -f "$notify_log" ]; then
    anomaly notify_missing "每日 Telegram 通知：今天（$taipei_iso）沒有 08:45 通知的日誌（\`logs/notify-$taipei_date.log\` 不存在），scheduler 可能沒在跑；確認 scheduler 後以 $notify_resend 補送。"
  elif unfinished_run "$notify_log"; then
    # Started and never ended (#728 review 6882303076): killed by serve's backstop or stuck.
    anomaly notify_missing "每日 Telegram 通知：今天（$taipei_iso）的通知開始了但沒有跑完（\`logs/notify-$taipei_date.log\` 有 start 沒有對應的 end 列），可能卡住或被 serve 的保險時間結束；查 \`docker logs\` 的 \`serve killed job=notify\` 與該日誌，再以 $notify_resend 補送。"
  else
    notify_last="$(sed -nE 's/^--- result (status=[a-z_]+.*)$/\1/p' "$notify_log" \
      | grep -v '^status=skipped' | tail -n 1)"
    case "$notify_last" in
      status=failed*)
        anomaly notify_failed "每日 Telegram 通知：今天（$taipei_iso）的通知送失敗（\`${notify_last:0:300}\`），請查 \`logs/notify-$taipei_date.log\`：token 或 chat id 錯誤時更正發佈 checkout 的認證檔並重建 scheduler，網路問題恢復後以 $notify_resend 補送。"
        ;;
      "")
        # Only skips: a scheduled run outside 08:45-13:30 on a trading day (the host
        # asleep at 08:45, review 6882535482) records too_late and nothing else.
        notify_late="$(sed -nE 's/^--- result status=skipped reason=too_late at=([0-9:]+).*/\1/p' \
          "$notify_log" | tail -n 1)"
        if [ -n "$notify_late" ]; then
          anomaly notify_missed "每日 Telegram 通知：今天（$taipei_iso）08:45～13:30 scheduler 沒有送出（\`too_late at=$notify_late\`：排程到 $notify_late 才跑，主機可能睡眠或 scheduler 停過），收盤後不補送；請查主機與 \`docker logs\` 的 scheduler 是否在 08:45 前後運作。"
        fi
        ;;
    esac
  fi
fi

# preopen (#760 decision 6889924853): Monday to Friday from 09:00 (08:20 plus its 15
# minutes and serve's 5-minute backstop), the day's preopen log is missing or has a run
# without its end line, its last outcome that is not a skip is failed (and no run of the
# day checked), or it has only skips and one is too_late. The other skips
# (non_trading_day, already_checked, no_list, already_running, maintenance) are no
# anomaly. Only once preopen logs exist.
preopen_log="$logs/preopen-$taipei_date.log"
if compgen -G "$logs/preopen-*.log" >/dev/null && [ "$taipei_dow" -le 5 ] \
  && [ $((10#$taipei_hm)) -ge "$PREOPEN_AFTER_HM" ]; then
  preopen_rerun="\`docker compose -p <P> exec scheduler python -m worker.cli preopen --trigger manual\`"
  if [ ! -f "$preopen_log" ]; then
    anomaly preopen_missing "開盤前檢查：今天（$taipei_iso）沒有 08:20 開盤前檢查的日誌（\`logs/preopen-$taipei_date.log\` 不存在），scheduler 可能沒在跑，今日名單頁會一直寫「尚未檢查」；確認 scheduler 後以 $preopen_rerun 補跑（\`--trigger manual\` 不受時段限制）。"
  elif unfinished_run "$preopen_log"; then
    anomaly preopen_missing "開盤前檢查：今天（$taipei_iso）的檢查開始了但沒有跑完（\`logs/preopen-$taipei_date.log\` 有 start 沒有對應的 end 列），可能卡住或被 serve 的保險時間結束；查 \`docker logs\` 的 \`serve killed job=preopen\` 與該日誌，修好後以 $preopen_rerun 補跑（\`--trigger manual\` 不受時段限制）。"
  else
    preopen_last="$(sed -nE 's/^--- result (status=[a-z_]+.*)$/\1/p' "$preopen_log" \
      | grep -v '^status=skipped' | tail -n 1)"
    case "$preopen_last" in
      status=failed*)
        # A --force rerun failing after the day's checked rolls back: the page still has
        # that check (review 6890045056 suggestion 4), so no anomaly.
        if ! grep -qE '^--- result status=checked( |$)' "$preopen_log"; then
          anomaly preopen_failed "開盤前檢查：今天（$taipei_iso）的檢查失敗（\`${preopen_last:0:300}\`），今日名單頁會寫「尚未檢查」；請查 \`logs/preopen-$taipei_date.log\`，修好後以 $preopen_rerun 補跑（\`--trigger manual\` 不受時段限制）。"
        fi
        ;;
      "")
        preopen_late="$(sed -nE 's/^--- result status=skipped reason=too_late at=([0-9:]+).*/\1/p' \
          "$preopen_log" | tail -n 1)"
        if [ -n "$preopen_late" ]; then
          anomaly preopen_missed "開盤前檢查：今天（$taipei_iso）08:20～13:30 scheduler 沒有跑到（\`too_late at=$preopen_late\`：排程到 $preopen_late 才跑，主機可能睡眠或 scheduler 停過），今日名單頁會寫「尚未檢查」；請查主機與 \`docker logs\` 的 scheduler 是否在 08:20 前後運作，要補可用 $preopen_rerun 手動跑（\`--trigger manual\` 不受時段限制）。"
        fi
        ;;
    esac
  fi
fi

# premarket-ai (#1041): Monday to Friday from 09:15, the day's premarket-ai log is missing
# or has a run without its end line (premarket_ai_missing), its last outcome that is not
# a skip is failed or rejected and no run of the day is done (premarket_ai_failed), or it
# has only skips and one is too_late (premarket_ai_missed). The other skips
# (non_trading_day, already_done, already_running, maintenance, low_memory) are no
# anomaly. Only once premarket-ai logs exist.
premarket_log="$logs/premarket-ai-$taipei_date.log"
if compgen -G "$logs/premarket-ai-*.log" >/dev/null && [ "$taipei_dow" -le 5 ] \
  && [ $((10#$taipei_hm)) -ge "$PREMARKET_AI_AFTER_HM" ]; then
  premarket_rerun="\`docker compose -p <P> exec scheduler python -m worker.cli premarket-ai --trigger manual\`"
  if [ ! -f "$premarket_log" ]; then
    anomaly premarket_ai_missing "早盤 AI 判讀：今天（$taipei_iso）沒有 08:21 早盤 AI 判讀的日誌（\`logs/premarket-ai-$taipei_date.log\` 不存在），scheduler 可能沒在跑，早盤判讀只存檔、不送（#1146）；確認 scheduler 後要補可用 $premarket_rerun（開盤後補跑的判讀只供紀錄）。"
  elif unfinished_run "$premarket_log"; then
    anomaly premarket_ai_missing "早盤 AI 判讀：今天（$taipei_iso）的判讀開始了但沒有跑完（\`logs/premarket-ai-$taipei_date.log\` 有 start 沒有對應的 end 列），可能卡住或被 serve 的保險時間結束；查 \`docker logs\` 的 \`serve killed job=premarket-ai\` 與該日誌。"
  else
    premarket_last="$(sed -nE 's/^--- result (status=[a-z_]+.*)$/\1/p' "$premarket_log" \
      | grep -v '^status=skipped' | tail -n 1)"
    case "$premarket_last" in
      status=failed* | status=rejected*)
        # A manual run that was done later the same day ends it.
        if ! grep -qE '^--- result status=done( |$)' "$premarket_log"; then
          anomaly premarket_ai_failed "早盤 AI 判讀：今天（$taipei_iso）的判讀沒有完成（\`${premarket_last:0:300}\`），早盤判讀只存檔、不送（#1146），08:45 的 AI 名單不受影響；\`rate_limited\`／\`not_logged_in\` 是訂閱額度或登入，\`rejected\` 是 AI 回應沒過核對；請查 \`logs/premarket-ai-$taipei_date.log\` 與 \`premarket_ai_readings\` 當天的列。"
        fi
        ;;
      "")
        premarket_late="$(sed -nE 's/^--- result status=skipped reason=too_late at=([0-9:]+).*/\1/p' \
          "$premarket_log" | tail -n 1)"
        if [ -n "$premarket_late" ]; then
          anomaly premarket_ai_missed "早盤 AI 判讀：今天（$taipei_iso）08:21～08:45 scheduler 沒有跑到（\`too_late at=$premarket_late\`：排程到 $premarket_late 才跑，主機可能睡眠或 scheduler 停過），早盤判讀只存檔、不送（#1146），錯過不補；請查主機與 \`docker logs\` 的 scheduler 是否在 08:21 前後運作。"
        fi
        ;;
    esac
  fi
fi

# ai-list (#1145): as premarket-ai, on the day's ai-list log: missing or a run without
# its end line (ai_list_missing), its last outcome that is not a skip is failed or
# rejected and no run of the day is done (ai_list_failed), or only skips and one is
# too_late (ai_list_missed). One #1 comment a Taipei day each; no Telegram (the
# list is not shown yet). Only once ai-list logs exist.
ai_list_log="$logs/ai-list-$taipei_date.log"
if compgen -G "$logs/ai-list-*.log" >/dev/null && [ "$taipei_dow" -le 5 ] \
  && [ $((10#$taipei_hm)) -ge "$AI_LIST_AFTER_HM" ]; then
  ai_list_rerun="\`docker compose -p <P> exec scheduler python -m worker.cli ai-list --trigger manual\`"
  if [ ! -f "$ai_list_log" ]; then
    anomaly ai_list_missing "AI 名單：今天（$taipei_iso）沒有 08:21 AI 名單的日誌（\`logs/ai-list-$taipei_date.log\` 不存在），scheduler 可能沒在跑，今天沒有 AI 名單；確認 scheduler 後要補可用 $ai_list_rerun（開盤後補的名單只供紀錄）。"
  elif unfinished_run "$ai_list_log"; then
    anomaly ai_list_missing "AI 名單：今天（$taipei_iso）的 AI 名單開始了但沒有跑完（\`logs/ai-list-$taipei_date.log\` 有 start 沒有對應的 end 列），可能卡住或被 serve 的保險時間結束；查 \`docker logs\` 的 \`serve killed job=ai-list\` 與該日誌。"
  else
    ai_list_last="$(sed -nE 's/^--- result (status=[a-z_]+.*)$/\1/p' "$ai_list_log" \
      | grep -v '^status=skipped' | tail -n 1)"
    case "$ai_list_last" in
      status=failed* | status=rejected*)
        # A manual run that was done later the same day ends it.
        if ! grep -qE '^--- result status=done( |$)' "$ai_list_log"; then
          anomaly ai_list_failed "AI 名單：今天（$taipei_iso）的 AI 名單沒有完成（\`${ai_list_last:0:300}\`）；\`rate_limited\`／\`not_logged_in\` 是訂閱額度或登入，\`rejected\` 是 AI 回應沒過核對；請查 \`logs/ai-list-$taipei_date.log\` 與 \`ai_list_readings\` 當天的列。"
        fi
        ;;
      "")
        ai_list_late="$(sed -nE 's/^--- result status=skipped reason=too_late at=([0-9:]+).*/\1/p' \
          "$ai_list_log" | tail -n 1)"
        if [ -n "$ai_list_late" ]; then
          anomaly ai_list_missed "AI 名單：今天（$taipei_iso）08:21～08:45 scheduler 沒有跑到（\`too_late at=$ai_list_late\`：排程到 $ai_list_late 才跑，主機可能睡眠或 scheduler 停過），今天沒有 AI 名單，錯過不補；請查主機與 \`docker logs\` 的 scheduler 是否在 08:21 前後運作。"
        fi
        ;;
    esac
  fi
fi

# ai-short (#1231): as ai-list, on the day's ai-short log: ai_short_missing,
# ai_short_failed (a day without a short pool is failed reason=no_short_pool too) and
# ai_short_missed. One #1 comment a Taipei day each; no Telegram (the short list is
# not shown yet). Only once ai-short logs exist.
ai_short_log="$logs/ai-short-$taipei_date.log"
if compgen -G "$logs/ai-short-*.log" >/dev/null && [ "$taipei_dow" -le 5 ] \
  && [ $((10#$taipei_hm)) -ge "$AI_SHORT_AFTER_HM" ]; then
  ai_short_rerun="\`docker compose -p <P> exec scheduler python -m worker.cli ai-short --trigger manual\`"
  if [ ! -f "$ai_short_log" ]; then
    anomaly ai_short_missing "AI 短線名單：今天（$taipei_iso）沒有 08:21 AI 短線名單的日誌（\`logs/ai-short-$taipei_date.log\` 不存在），scheduler 可能沒在跑，今天沒有 AI 短線名單；確認 scheduler 後要補可用 $ai_short_rerun（開盤後補的名單只供紀錄）。"
  elif unfinished_run "$ai_short_log"; then
    anomaly ai_short_missing "AI 短線名單：今天（$taipei_iso）的 AI 短線名單開始了但沒有跑完（\`logs/ai-short-$taipei_date.log\` 有 start 沒有對應的 end 列），可能卡住或被 serve 的保險時間結束；查 \`docker logs\` 的 \`serve killed job=ai-short\` 與該日誌。"
  else
    ai_short_last="$(sed -nE 's/^--- result (status=[a-z_]+.*)$/\1/p' "$ai_short_log" \
      | grep -v '^status=skipped' | tail -n 1)"
    case "$ai_short_last" in
      status=failed* | status=rejected*)
        # A manual run that was done later the same day ends it.
        if ! grep -qE '^--- result status=done( |$)' "$ai_short_log"; then
          anomaly ai_short_failed "AI 短線名單：今天（$taipei_iso）的 AI 短線名單沒有完成（\`${ai_short_last:0:300}\`）；\`no_short_pool\` 是名單日沒有短線池晚上那輪（查 daily 的 \`short_pool\` 步驟），\`rate_limited\`／\`not_logged_in\` 是訂閱額度或登入，\`rejected\` 是 AI 回應沒過核對；請查 \`logs/ai-short-$taipei_date.log\` 與 \`ai_list_readings\` 當天 \`list_kind=short\` 的列。"
        fi
        ;;
      "")
        ai_short_late="$(sed -nE 's/^--- result status=skipped reason=too_late at=([0-9:]+).*/\1/p' \
          "$ai_short_log" | tail -n 1)"
        if [ -n "$ai_short_late" ]; then
          anomaly ai_short_missed "AI 短線名單：今天（$taipei_iso）08:21～08:45 scheduler 沒有跑到（\`too_late at=$ai_short_late\`：排程到 $ai_short_late 才跑，主機可能睡眠或 scheduler 停過），今天沒有 AI 短線名單，錯過不補；請查主機與 \`docker logs\` 的 scheduler 是否在 08:21 前後運作。"
        fi
        ;;
    esac
  fi
fi

# intraday (#801 decision 6906133359): Monday to Friday from 13:45 (the 13:45 run, after
# the 13:30 round), the day's intraday log is missing, or its successful rounds (`--- poll`
# lines with ok>0) are fewer than 80% of a full day's INTRADAY_POLLS. Not judged: a day
# the stored calendar marks closed, or a log whose results say non_trading_day,
# not_configured (no FUGLE_API_KEY yet) or no_targets. One #1 comment a Taipei day (key
# intraday_result_<date>). Only once intraday logs exist.
intraday_log="$logs/intraday-$taipei_date.log"
if compgen -G "$logs/intraday-*.log" >/dev/null && [ "$taipei_dow" -le 5 ] \
  && [ $((10#$taipei_hm)) -ge "$INTRADAY_AFTER_HM" ]; then
  intraday_closed=""
  if [ -n "$python" ] && [ -f "$data_dir/stock.db" ]; then
    intraday_closed="$(helper closed-day "$data_dir/stock.db" "$taipei_iso" 2>>"$work/helper.err")" \
      || intraday_closed=""
  fi
  intraday_key="intraday_result_$taipei_date"
  intraday_where="請查 \`logs/intraday-$taipei_date.log\` 與 \`docker logs\` 的 \`serve start job=intraday\`／\`serve end job=intraday\`"
  if [ "$intraday_closed" = closed ]; then
    :
  elif [ ! -f "$intraday_log" ]; then
    anomaly "$intraday_key" "盤中即時通知：今天（$taipei_iso）沒有盤中通知的日誌（\`logs/intraday-$taipei_date.log\` 不存在），08:59 的 intraday 沒有跑，今天盤中沒有通知；scheduler 可能沒在跑，$intraday_where。"
  elif ! grep -qE '^--- result status=(not_configured|skipped reason=(non_trading_day|no_targets))( |$)' \
    "$intraday_log"; then
    intraday_ok="$(grep -cE '^--- poll .* ok=[1-9][0-9]* ' "$intraday_log")"
    if [ $((intraday_ok * 100)) -lt $((INTRADAY_POLLS * 80)) ]; then
      intraday_last="$(sed -nE 's/^--- result (status=[a-z_]+.*)$/\1/p' "$intraday_log" | tail -n 1)"
      anomaly "$intraday_key" "盤中即時通知：今天（$taipei_iso）成功的輪詢 $intraday_ok 次，少於整天 $INTRADAY_POLLS 次的 80%（09:00～13:30 每分鐘一輪），最後的結果是 \`${intraday_last:-（沒有 result 列：仍在跑或被中斷）}\`；可能是富果回應失敗（每 5 分鐘一輪）、key 無效或限流（當天停止）、或 scheduler 中途停過，$intraday_where。"
    fi
  fi
fi

# news_llm (read-only database): the last three batches all pending; and
# failures without batches (claude not found, API key in the environment,
# killed by the task limit): the last three runs failed.  The news logs'
# last three news_llm_exit values also catch a run that wrote no row at all
# (news_llm_results table missing).
llm_failed=""
if [ -n "$python" ] && [ -f "$data_dir/stock.db" ]; then
  pending="$(helper news-llm-pending "$data_dir/stock.db" 3 2>>"$work/helper.err")" \
    && failed_runs="$(helper news-llm-failed "$data_dir/stock.db" 3 "$now" 2>>"$work/helper.err")" \
    || pending=error
  case "$pending" in
    3) anomaly news_llm_pending "news_llm：最近連續 3 批判讀都是 pending（可能未登入 LLM CLI 或額度用盡），請查 \`/api/ingestion-runs?q=news_llm&include_metadata=true\`（每批的 pending 記在 metadata）。" ;;
    error) found=1; log news_llm_check_failed "" "讀取 stock.db 失敗：$(tail -n 1 "$work/helper.err" 2>/dev/null)" ;;
  esac
  [ "$pending" != error ] && [ "$failed_runs" = 3 ] \
    && llm_failed="24 小時內最近 3 筆 \`run_type=news_llm\` 的 run 都是 failed（執行逾 90 分鐘仍為 running 的也算）"
fi
# Only end lines of the last 24 hours, so stale logs (news stopped) are not
# reported again every day; the news_no_log check covers a stopped job.
yesterday="$(date -u -d "@$((taipei - 86400))" +%Y%m%d)"
llm_exits="$(for file in "$logs/news-$yesterday.log" "$logs/news-$taipei_date.log"; do
    [ -f "$file" ] && grep -E '^===== [^ ]+ end .*news_llm_exit=' "$file"
  done | tr -d '\r' | while read -r _ stamp rest; do
    at="$(date -d "$stamp" +%s 2>/dev/null)" || continue
    [ "$at" -ge $((now - 86400)) ] && [ "$at" -le "$now" ] && printf '%s\n' "${rest##*news_llm_exit=}"
  done | tail -n 3 | tr '\n' ' ')"
if [ "$(printf '%s' "$llm_exits" | wc -w)" -eq 3 ] && ! printf '%s' "$llm_exits" | grep -qvE '^((1|wrapper_error) )+$'; then
  llm_failed="${llm_failed:+$llm_failed；}news 日誌 24 小時內最後 3 次的 \`news_llm_exit\` 是 ${llm_exits% }"
fi
# claude -p authentication (read-only database): the latest news_llm or
# candidate_notes run of the last 24 hours had a batch refused for its login
# or CLAUDE_CODE_OAUTH_TOKEN (#337). Its items stay pending until a later run.
if [ -n "$python" ] && [ -f "$data_dir/stock.db" ]; then
  if auth="$(helper llm-auth "$data_dir/stock.db" "$now" 2>>"$work/helper.err")"; then
    case "$auth" in
      ""|skip) ;;
      *) if [ "${STOCK_AGENT_PROVIDER:-claude}" = codex ]; then
           anomaly llm_auth "Codex 認證失敗，請檢查 scheduler 的 CODEX_HOME 與 ChatGPT 登入。最近一次 run：$auth"
         else
           anomaly llm_auth "Claude Code 認證：\`claude -p\` 回 auth error（未登入，或 \`CLAUDE_CODE_OAUTH_TOKEN\` 過期或被撤銷），最近一次 run：$(printf '%s\n' "$auth" | awk '{ sub(/ run_id=/, " run "); printf "%s%s", (NR > 1 ? "、" : ""), $0 }')。該批新聞判讀與候選說明是 \`pending\`，其餘批次跳過，下次執行重試。請在有瀏覽器的本機跑 \`claude setup-token\`，把印出的 token 填進 \`.env\` 的 \`CLAUDE_CODE_OAUTH_TOKEN\`，再重啟 scheduler 容器。"
         fi ;;
    esac
  else
    found=1
    log llm_auth_check_failed "" "讀取 stock.db 的 LLM run 失敗：$(tail -n 1 "$work/helper.err" 2>/dev/null)"
  fi
fi
[ -n "$llm_failed" ] && anomaly news_llm_failed "news_llm：$llm_failed（可能找不到 LLM CLI、環境有 API 金鑰、表未建立或被排程逾時終止），請查 news 日誌的 news-llm 段落與 \`/api/ingestion-runs?q=news_llm\`。"

# The coordinator's event monitor (tools/ops/monitor.sh, docs/ops/MONITOR.md) writes
# its heartbeat every poll; ten minutes without one means nobody wakes the
# coordinator; ten polls in a row with a failed gh call mean it polls for nothing.
# No heartbeat file: the monitor is not registered, no check.
if [ -n "$python" ]; then
  beat="$(helper monitor-beat "$monitor_dir/monitor-heartbeat.json" "$now" 2>>"$work/helper.err")" || beat=error
  case "$beat" in
    stale\ *)
      read -r _ age at <<<"$beat"
      anomaly monitor_stale "事件 monitor：最後一次輪詢在 $at（$((age / 60)) 分鐘前），停擺超過 10 分鐘，統籌不會被喚醒。請依 docs/ops/MONITOR.md 查 \`$monitor_dir/monitor.log\`、macOS 主機 runner 的 \`bash tools/ops/monitor_runner.sh status\`（launchd agent 與它的日誌）與容器備援的 \`docker compose -p stock-lab logs scheduler\`，必要時重新啟動。" ;;
    gh_failed\ *)
      read -r _ polls since error <<<"$beat"
      anomaly monitor_gh_failed "事件 monitor：gh 從 $since 起連續 $polls 輪失敗（最後的錯誤：$error），佇列收不到 PR 與留言的事件。可能是 gh 登入過期（\`gh auth status\`），或帳號共用的 5000 次／小時限流已用完（\`gh api rate_limit\`）；請一併查 \`$monitor_dir/monitor.log\`（docs/ops/MONITOR.md）。" ;;
    unreadable) anomaly monitor_stale "事件 monitor：\`$monitor_dir/monitor-heartbeat.json\` 讀不出輪詢時間，統籌可能不會被喚醒。請依 docs/ops/MONITOR.md 查 \`$monitor_dir/monitor.log\`。" ;;
    error) found=1; log monitor_check_failed "" "讀取 monitor 心跳失敗：$(tail -n 1 "$work/helper.err" 2>/dev/null)" ;;
  esac
fi

# Data invariants (read-only database), every run: the numbers go to stdout,
# a violation is reported like any other anomaly. The data is not repaired.
value() { printf '%s\n' $facts | sed -n "s/^$1=//p"; }  # value KEY: from this line's facts
if [ -n "$python" ] && [ -f "$data_dir/stock.db" ]; then
  if checks="$(helper invariants "$data_dir/stock.db" "$taipei_iso" "$now" 2>>"$work/helper.err")"; then
    while read -r name state facts; do
      printf 'invariant %s %s %s\n' "$name" "$state" "$facts"
      [ "$state" = violation ] || continue
      case "$name" in
        future_trading_date) anomaly invariant_future_date "資料不變量：\`market_bars\` 最新 \`trading_date\` 是 $(value max_trading_date)，晚於台北今日 $(value today)（日期解析或來源錯誤），請查最近的 daily 日誌與 \`/api/ingestion-runs\`。" ;;
        latest_bar_provenance) anomaly invariant_bar_provenance "資料不變量：最新交易日 $(value trading_date) 的 $(value bars) 列 \`market_bars\` 中，$(value unknown_source) 列 \`source\` 是 \`unknown\` 或空、$(value null_data_as_of) 列沒有 \`data_as_of\`，請查該日的 daily 日誌與寫入來源。" ;;
        instrument_status_sync) anomaly invariant_status_sync "資料不變量：最近一次標的狀態同步被防呆略過（$(value skipped)；absent 為官方清單缺席、dormant 為 60 個交易日沒有行情列）：兩者合計超過該交易所現行標的的 5%，標的狀態沒有更新。請依 docs/ops/WATCHDOG.md 查該日 collect run 的 \`instrument_status_sync\`。" ;;
        execution_calendar) anomaly invariant_execution_calendar "資料不變量：最新訊號日 $(value signal_date) 的 $(value signals) 筆 analysis 訊號中，$(value without_date) 筆沒有規則最早執行日（\`earliest_execution_date\` 為空）：官方休市表缺該年度，或 daily 的 trading_calendar 步驟失敗。請依 docs/ops/SCHEDULING.md 日誌與 run 記錄 查該日 analyze 步驟的 \`execution_calendar\` 與 trading_calendar 步驟，必要時跑 \`python -m worker.cli trading-calendar\`。" ;;
        strategy_levels) anomaly invariant_strategy_levels "資料不變量：daily run $(value run_id)（目標日 $(value target_date)）的 strategy_levels 步驟是 \`$(value status)\`：這一步不影響 run 狀態，個股頁策略總表的觀察價位不會更新。請依 docs/ops/SCHEDULING.md 日誌與 run 記錄 查該 run 的 \`schedule_run_steps\` 錯誤，修正後跑 \`python -m worker.cli strategy-levels --date $(value target_date)\`。" ;;
        candidate_notes) anomaly invariant_candidate_notes "資料不變量：最新候選日 $(value trading_date) 的候選清單（candidate run $(value candidate_run_id)）有 $(value candidates) 檔候選，已產生 $(value minutes) 分鐘，但完成的 AI 說明是 0 檔（首頁與候選頁只會顯示「此檔尚未產生 AI 說明」）：可能是手動重產候選時加了 \`--skip-notes\`、在其他指令重算了候選，或 LLM CLI 失敗（額度或每日呼叫上限；登入被拒時由登入失敗的留言處理，這則不重複）。請查 \`/api/ingestion-runs?q=candidate_notes&include_metadata=true\`，再跑 \`python -m worker.cli candidate-notes --date $(value trading_date)\` 補上（docs/ops/CLI.md）。" ;;
        period_backfill)
          # Once per window (#539), not once a day: the step runs every day of
          # the window, and a fix waits for the next window's first days anyway.
          pb_key="invariant_period_backfill_$(value window)"
          if grep -qF " anomaly_commented key=$pb_key date=" "$log_file" 2>/dev/null; then
            found=1
            log anomaly_already_commented "key=$pb_key" "此窗口已就 period_backfill 留言，不再留"
          else
            anomaly "$pb_key" "資料不變量：daily 最近 $(value failures) 次的 period_backfill（MOPS 季報與月營收在法定期限前後的窗口回補，期別到 $(value window)）都不是 \`success\`／\`skipped\`，最近一次是 run $(value run_id)（目標日 $(value target_date)）的 \`$(value status)\`：窗口內換期後才上市的新股、晚申報與更正沒有補進來。這一步不影響 run 狀態。請以 \`python -m worker.cli schedule-runs --date $(value target_date)\` 看 \`summary_json.period_backfill\` 的 \`error\`，修正後手動跑 \`python -m worker.cli fundamentals backfill --quarters 2\`／\`revenue backfill --months 2\`（docs/ops/SCHEDULING.md）。同一窗口只留這一則。"
          fi ;;
        quarterly_statements_coverage)
          # Once per quarter and reason (#1643): the rows and the cash flows fill
          # over days, a daily comment would repeat the same gap.
          qs_key="invariant_quarterly_statements_coverage_$(value quarter)_$(value reason)"
          if grep -qF " anomaly_commented key=$qs_key date=" "$log_file" 2>/dev/null; then
            found=1
            log anomaly_already_commented "key=$qs_key" "此季已就季報大項覆蓋留言，不再留"
          else
            anomaly "$qs_key" "資料不變量：$(value quarter) 的 \`quarterly_statements\` 在最後申報期限後（$(value since) 起判定），上市櫃普通股 $(value companies) 家中有列的 $(value rows) 家（$(value share)）、有現金流量的 $(value cash_flows) 家，低於 98%（不足的是 \`$(value reason)\`：rows 是大項列，cash_flow 是 30 天窗口結束後的現金流量）。大項列每天由 daily 的 collect 從 OpenAPI t187ap06／07 寫入，晚申報與現金流量由每天 09:10 的 \`statements\` job 從 MOPS 新站補；最新一次不是 success 的 OpenAPI 來源：$(value failed_feeds)。請查 \`/api/ingestion-runs?q=quarterly_statements&include_metadata=true\` 與 \`logs/statements-*.log\`，修正後手動跑 \`python -m worker.cli quarterly-statements season --date <該季窗口內的日期>\`（$(value since) 前一天起 30 天內，窗口外的日期不發請求；給了窗口內的日期就會照常發請求，約 1,950 個、2 小時），或 \`quarterly-statements pages --quarter $(value quarter)\` 補缺列（docs/ops/CLI.md）。同一季同一原因只留這一則。"
          fi ;;
        llm_done_provenance) anomaly invariant_llm_provenance "資料不變量：\`news_llm_results\` 的 $(value done) 列 \`llm_status=done\` 中，$(value missing_model) 列沒有 \`llm_model\`、$(value empty_prompt_version) 列 \`prompt_version\` 為空，請查 news 日誌的 news-llm 段落。" ;;
      esac
    done <<<"$checks"
  else
    found=1
    log invariants_check_failed "" "讀取 stock.db 的資料不變量失敗：$(tail -n 1 "$work/helper.err" 2>/dev/null)"
  fi
fi

# The deployed version (#340): the image this watchdog runs in (the scheduler
# container's STOCK_IMAGE_TAG and STOCK_GIT_HEAD) must be the image and HEAD that
# tools/ops/deploy.sh recorded in <logs>/deploy.json. No record yet (never
# deployed) is skipped; a deploy holds the watchdog lock until the record is written.
if [ -n "$python" ]; then
  record="$logs/deploy.json"
  if check="$(helper deploy-image "$record" 2>>"$work/helper.err")"; then
    read -r name state facts <<<"$check"
    printf 'invariant %s %s %s\n' "$name" "$state" "$facts"
    if [ "$state" = violation ] && [ "$(value reason)" = unreadable_record ]; then
      anomaly invariant_deploy_image "部署不變量：部署記錄 \`$record\` 讀不懂（不是 JSON，或缺 \`image\`／\`HEAD\`／\`tag\`），無法核對排程跑的版本。請依 docs/RELEASE.md 以 \`tools/ops/deploy.sh\` 重新部署目前該跑的 tag。"
    elif [ "$state" = violation ]; then
      anomaly invariant_deploy_image "部署不變量：scheduler 跑的 image 是 \`$(value image)\`（HEAD \`$(value head)\`），不是部署記錄 \`$record\` 的 \`$(value recorded)\`（HEAD \`$(value recorded_head)\`，tag \`$(value tag)\`）：容器在 \`deploy.sh\` 之外被重建（例如 \`docker compose up --build\`），或 \`deploy.sh\` 在寫記錄後的 \`compose up\` 失敗（exit 3），排程跑的不是記錄的版本。請看 #1 的部署留言，依 docs/RELEASE.md 以 \`tools/ops/deploy.sh\` 重新部署。"
    fi
  else
    found=1
    log deploy_check_failed "" "讀取部署記錄失敗：$(tail -n 1 "$work/helper.err" 2>/dev/null)"
  fi
fi
[ "$found" = 0 ] && log schedules_ok "" "排程無異常"
exit 0
