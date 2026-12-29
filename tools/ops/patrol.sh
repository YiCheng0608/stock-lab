#!/usr/bin/env bash
# Coordinator patrol (Issue #282, #316, #401; docs/COORDINATOR.md 無人值守運作; its output in
# docs/ops/COORDINATOR_REFERENCE.md patrol 的輸出), in
# the handbook's order: write the heartbeat, read this session's compaction count and
# handoff marker, then the event queue the monitor (tools/ops/monitor.sh) keeps: its
# heartbeat, its last open PR snapshot, the schedule jobs' latest log lines as it read them,
# then the unanswered questions (a 提問 comment no 決定 comment links to, #401) and the
# events not handled yet. Prints a short summary. PRs, CI and new comments come from the
# queue: GitHub is polled by the monitor only (#316 AC-4). The one gh call is the questions'
# GraphQL query, as whether a question is answered needs every open thread's comments as
# they are now (closed Issues, which 決定 links which), which the queue's events do not hold.
#
# After the monitor and the wake listener, one line of the Claude Code and Codex versions in the
# scheduler container and on this host, marked when they differ (cli_versions.py, #1740); one
# that cannot be read is printed as 讀不到. No exit code depends on it.
#
# Then the free space of the host and the Docker VM, marked below workflow.json disk_guard's
# limits, with the last cleanup (disk_guard.py, #1760); printed only, like the versions.
#
# Then the commitments to handle now (commit.sh, #534): past due (marked), due within 24
# hours, or with every --after holding, which the questions' answer tells; the others are
# one line with their number, `commit.sh list` prints them all (#1759). After them the
# notices of closed research Issues not sent yet, each with its command (close_notify.py,
# #1918; nothing when there is none, no gh call, no exit code of its own). Whether the
# next research topics are to be asked for, with the command, is printed after the slots,
# from the questions' answer (topic_request.py, #1963; no gh call, no exit code; what it read
# of #1314 is kept in <data>/logs/topic-state.json for the monitor, #1969). When this
# session reached the handoff condition (2 compactions, or the context of its last model
# call above STOCK_CONTEXT_LIMIT, #710), the last line says so again and the exit code is
# 10, so neither a grep of the event lines nor `| tail -1` misses it (#534: the header
# line was filtered out and a coordinator went on for 6 compactions).
#
# The context comes from this session's transcript (session_cost.py context): found by
# session id under $CLAUDE_CONFIG_DIR/projects, then $HOME/.claude/projects, or named by
# --transcript / STOCK_TRANSCRIPT. A transcript not found or not understood is a warning
# only (#710 決定 6877357244); from the 3rd patrol in a row without it the line before the
# last says so.
#
# Files written: <data>/logs/coordinator-heartbeat.json (through a temporary file in the
# same directory and mv), <data>/logs/compactions/<session>.context-misses (the patrols in
# a row the context could not be read; removed once it is), <session>.patrol-seen.json
# beside it (#1836, below), with --done one line in
# <data>/logs/events-done.jsonl, and on every way out after the slots
# <data>/logs/slots-verdict.json (slots.py verdict: a temporary file and rename; the
# monitor's hourly slots_reminder reads it, #1582) and <data>/logs/topic-state.json
# (topic_request.py, the same way: what was read of #1314, for the monitor's topic_due,
# #1969). --no-topic writes only
# <data>/logs/no-topic.json, the same way.
#
# Nothing to open (#1892): while the coordinator's "沒有可開的項目" comment recorded with
# --no-topic holds (slots.py no_topic_state: the research inputs on origin/master are as
# they were, by the local git, #1314's body was not edited after the comment, from the same
# GraphQL answer, and the comment is under 7 days old), the research line has
# "；已查過，下次每日提醒：<comment>" after it, the exit stays 13, and the verdict file's
# no_topic makes the monitor remind once a day instead of hourly.
#
# The slots (#727): after the questions, slots.py prints 名額：已用 N／3 with each task
# counted or not and the comment it was decided on, read from the same GraphQL answer
# (so still one gh call) and the local `git worktree list` with `git status` of each task
# worktree. With a slot free and a 待辦 task to dispatch, the last line is
# 名額空缺 M 個，請派工：#n and the exit 11; in the daily window (台北, workflow.json) or
# with this session's handoff marker it is printed only (in the daily window the exit is
# then 0, or 12 when a #1 comment is missing, below), and when the handoff condition holds
# it goes before the handoff line (exit 10). GitHub not read (gh failed,
# --max-gh 0): every task is counted as 判定不了 and no vacancy is claimed. A task whose
# engineer terminal the monitor last saw at a permission or trust menu (monitor-state.json
# engineer_menus, #873) is tagged 工程師停在確認框 on both lines.
#
# #1's body (#807, docs/ops/COORDINATOR_REFERENCE.md 決策落地的比對), from the same answer (its body is the
# one extra field, its latest 100 comments are already there): above
# STOCK_GOVERNANCE_BODY_LIMIT bytes the header says "#1 本文 N 位元組（K KB），超過上限 M"
# (a hint only). The 決定 and 統籌承諾 comments and the ones without the coordinator mark
# whose id is neither in the body nor up to its archive line (歸檔：) and that no covered
# comment names (本文：不同步, PR #810 review 6912088904) are listed before the last lines
# (coordinator_json.governance_check), with the header line "#1 漏同步：N 則", and the last
# line says so with exit 12, after the handoff's 10 and the slots' 11 (the lines of each
# printed all the same); with this session's handoff marker printed only (exit 0).
# GitHub not read: "#1 漏同步：未查完", never 0.
#
# Exit: 0; 10 the handoff condition holds (whether or not every part of the listing could
#   be read, such as the questions 未查完); 2 a file could not be written or read back, a
#   --done failed; 3 another session's heartbeat was kept; 11 a slot is free and a 待辦
#   task can be dispatched (not in the daily window, no handoff marker); 12 a comment of
#   #1 is missing from its body (no handoff marker); 13 fewer than 2 open research-loop
#   Issues, a slot free and no 待辦 task to dispatch, not in the daily window (#1582; after
#   10, 11 and 12, the research line printed before #1's when 12 ends it; no handoff
#   marker; the count not read is never 0); 64 bad arguments.
#
# Shorter output (#1836): what this session was printed before and is the same now, and the
# header's lines that say all is well, are put on one line (coordinator_json.py condense);
# anything else, and every commitment past due, question and event not handled, is printed
# whole. The first patrol of a session prints all of it, as does the first one after a
# compaction and any with --full; with --overview the header is short from the first one.
# The lines printed are remembered in <data>/logs/compactions/<session>.patrol-seen.json.
#
# Usage: patrol.sh [options]
#   --session-id ID   default $CLAUDE_CODE_SESSION_ID or $CODEX_THREAD_ID
#   --terminal H      default $ORCA_TERMINAL_HANDLE
#   --done X          mark events handled before listing the rest: X is an event id, or
#                     a seq for every event not done up to it (pending or quiet, #440);
#                     repeatable
#   --max-gh N        at most N gh calls, default 1 (the questions and slots), 2 with
#                     --overview; 0 prints the questions as not read (未查完)
#   --overview [N...] also print the overview page (overview.py, #804) before the last
#                     lines: the index (what a new coordinator reads), or with Issue or
#                     PR numbers after it the full sections of those (read before acting
#                     on one; decision 6914347432). Built from the same GraphQL answer,
#                     plus one more call only when a thread has more comments than it
#                     read (the oldest ones, decision 6913246451); what is still not
#                     read is printed as 未查完
#   --full            shorten nothing; with --overview print the whole index (#1836)
#   --take-over       overwrite another session's heartbeat younger than an hour (a new
#                     coordinator taking over without the old one's handoff marker)
#   --heartbeat-only  write the heartbeat and stop (take_over.sh's first step)
#   --no-topic URL    record the coordinator's comment on #1314 whose first line says
#                     沒有可開的項目 and stop (no heartbeat, one gh call); from the next
#                     patrol on exit 13 reminds once a day. Exit 65 when the comment does
#                     not qualify, 1 when GitHub was not read, 2 when git or the write
#                     failed; nothing is written then
#   --transcript PATH this session's transcript, default $STOCK_TRANSCRIPT, then found
#                     by session id
#   --data-dir DIR    default $STOCK_DATA_DIR, then $HOME/<data_dir_name> (docs/ops/WORKFLOW_CONFIG.md)
#   --python EXE      default $STOCK_PYTHON, then this checkout's .venv, then python3
# Environment: STOCK_CONTEXT_LIMIT, the context in tokens above which the handoff
#   condition holds, default 320000 (docs/ops/COORDINATOR_REFERENCE.md 換手偵測);
#   STOCK_GOVERNANCE_BODY_LIMIT, #1's body in UTF-8 bytes above which the header says so,
#   default governance_body_limit of workflow.json (docs/ops/WORKFLOW_CONFIG.md).
# Test hook: PATROL_NOW (epoch seconds).
set -u
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$script_dir/coordinator_lib.sh"

session_id="${CLAUDE_CODE_SESSION_ID:-${CODEX_THREAD_ID:-}}" handle="${ORCA_TERMINAL_HANDLE:-}" max_gh=default take_over=0 done_args=()
full=0 heartbeat_only=0 no_topic="" transcript="${STOCK_TRANSCRIPT:-}" overview=0 overview_numbers=()
while [ $# -gt 0 ]; do
  case "$1" in
    -h | --help) awk 'NR > 1 && !/^#/ { exit } NR > 1' "${BASH_SOURCE[0]}"; exit 0 ;;
    --take-over) take_over=1; shift; continue ;;
    --full) full=1; shift; continue ;;
    --overview)
      overview=1
      shift
      while [ $# -gt 0 ] && [[ "$1" =~ ^#?[0-9]+$ ]]; do overview_numbers+=("${1#\#}"); shift; done
      continue ;;
    --heartbeat-only) heartbeat_only=1; shift; continue ;;
    --session-id | --terminal | --done | --max-gh | --data-dir | --python | --transcript | --no-topic)
      [ $# -ge 2 ] || die "$1 needs a value" 64
      case "$1" in
        --session-id) session_id="$2" ;;
        --terminal) handle="$2" ;;
        --done) done_args+=("$2") ;;
        --max-gh) max_gh="$2" ;;
        --data-dir) data_dir="$2" ;;
        --python) python="$2" ;;
        --transcript) transcript="$2" ;;
        --no-topic)
          no_topic="$2"
          [[ "$no_topic" =~ ^https://github\.com/[A-Za-z0-9._/-]+/issues/[0-9]+#issuecomment-[0-9]+$ ]] \
            || die "--no-topic 要是 Issue 留言的連結（…/issues/<n>#issuecomment-<id>）：$no_topic" 64 ;;
      esac
      shift 2
      continue
      ;;
    *) die "unknown argument: $1" 64 ;;
  esac
done
[ "$max_gh" != default ] || max_gh=$((1 + overview))
case "$max_gh" in '' | *[!0-9]*) die "--max-gh must be a number" 64 ;; esac
context_limit="${STOCK_CONTEXT_LIMIT:-320000}"
case "$context_limit" in '' | *[!0-9]* | 0*) die "STOCK_CONTEXT_LIMIT 要是正整數（token 數）：$context_limit" 64 ;; esac
gov_limit="$wf_governance_body_limit"
case "$gov_limit" in '' | *[!0-9]* | 0*) die "STOCK_GOVERNANCE_BODY_LIMIT 要是正整數（位元組數）：$gov_limit" 64 ;; esac
case "$session_id" in '' | *[!A-Za-z0-9_-]*) die "--session-id（或 CLAUDE_CODE_SESSION_ID、CODEX_THREAD_ID）必填，只能有英數、_、-" 64 ;; esac
case "$handle" in '' | -* | *[!A-Za-z0-9_-]*) die "--terminal（或 ORCA_TERMINAL_HANDLE）必填，只能有英數、_、-，不能以 - 開頭" 64 ;; esac
iso_re='^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$'
find_python

now="${PATROL_NOW:-$(date -u +%s)}"
iso() { epoch_fmt "$1"; }
logs="$data_dir/logs"
heartbeat="$logs/coordinator-heartbeat.json"
[ -d "$logs" ] || die "資料目錄沒有 logs/：$logs" 2

# --no-topic (#1892): one gh call reads the comment, slots.py checks and records it.
if [ -n "$no_topic" ]; then
  [ "$max_gh" -ge 1 ] || die "--no-topic 要讀一次 GitHub，不能和 --max-gh 0 一起用" 64
  comment="$(gh api "repos/$GH_REPO/issues/comments/${no_topic##*-}")" && [ -n "$comment" ] \
    || die "GitHub 讀不到這則留言，沒有記下：$no_topic" 1
  printf '%s' "$comment" | "$python" -X utf8 "$script_dir/slots.py" no-topic "$logs" "$now" "$repo_root" "$no_topic"
  exit $?
fi

# 1. heartbeat. Another session's heartbeat younger than an hour (the handbook's liveness
# window) is kept unless that session left a handoff marker or --take-over is given
# (#283 review L7). A heartbeat that cannot be read (not JSON, no session id, a bad
# written_at) is treated the same: kept unless --take-over (#283 review L3).
prev_session="" prev_at=""
if [ -e "$heartbeat" ]; then
  prev_session="$(cj get session_id <"$heartbeat" 2>/dev/null)" || prev_session=""
  prev_at="$(cj get written_at <"$heartbeat" 2>/dev/null)" || prev_at=""
  prev_epoch=""
  [[ "$prev_at" =~ $iso_re ]] && prev_epoch="$(iso_epoch "$prev_at")"
  case "$prev_session" in '' | *[!A-Za-z0-9_-]*) prev_epoch="" ;; esac
  if [ "$take_over" = 0 ]; then
    [ -n "$prev_epoch" ] || die "心跳檔讀不懂（session_id 或 written_at 缺少或格式不對），視同另一個 session 的心跳，未覆寫；確定接手才加 --take-over：$heartbeat" 3
    if [ "$prev_session" != "$session_id" ] && [ ! -f "$logs/handoff-$prev_session.json" ] \
      && [ $((now - prev_epoch)) -lt 3600 ]; then
      die "心跳檔屬於另一個統籌 session $prev_session（${prev_at}，$(((now - prev_epoch) / 60)) 分鐘前），它沒有換手標記，未覆寫；確定接手才加 --take-over" 3
    fi
  fi
fi
written_at="$(iso "$now")"
tmp="$logs/.coordinator-heartbeat.json.tmp.$$"
if ! printf '{"session_id":"%s","terminal_handle":"%s","written_at":"%s"}' "$session_id" "$handle" "$written_at" >"$tmp" \
  || ! mv -f "$tmp" "$heartbeat"; then
  rm -f "$tmp"
  die "寫不進心跳檔：$heartbeat" 2
fi
[ "$(cj get written_at <"$heartbeat")" = "$written_at" ] || die "心跳檔讀回不符：$heartbeat" 2
heartbeat_line="心跳 $written_at session=$session_id terminal=$handle（$heartbeat）"
[ "$heartbeat_only" = 0 ] || { echo "$heartbeat_line"; exit 0; }

# 2. compaction count and handoff marker
# The count is the main conversation's compactions in this session's transcript (#811,
# session_cost.py compactions): the PreCompact hook gets the parent's session id for a
# subagent's compaction too, so its .count has those. The hook's count only when the
# transcript cannot be read, said so on the line.
count_file="$logs/compactions/$session_id.count"
hook_count=0
[ -f "$count_file" ] && hook_count="$(tr -dc '0-9' <"$count_file")"
hook_count="${hook_count:-0}"
# Strip leading zeros so 08 is not read as octal.
hook_count="$((10#$hook_count))"
# Both readings of the transcript at the same time (#1836), the exit code on a last line.
read_transcript() {
  if [ -n "$transcript" ]; then
    "$python" -X utf8 "$script_dir/session_cost.py" "$1" --transcript "$transcript" 2>&1
  else
    "$python" -X utf8 "$script_dir/session_cost.py" "$1" --session-id "$session_id" 2>&1
  fi
  printf '\n%s' "$?"
}
exec 3< <(read_transcript compactions) 4< <(read_transcript context)
compact_out="$(cat <&3)" context_out="$(cat <&4)"
exec 3<&- 4<&-
compact_rc="${compact_out##*$'\n'}" compact_out="${compact_out%$'\n'*}"
context_rc="${context_out##*$'\n'}" context_out="${context_out%$'\n'*}"
compact_out="${compact_out%$'\n'}" context_out="${context_out%$'\n'}"
if [ "$compact_rc" = 0 ] && [[ "$compact_out" =~ ^([0-9]+)\ (.*)$ ]]; then
  count="$((10#${BASH_REMATCH[1]}))"
  count_note=""
  if [ "$hook_count" -gt "$count" ]; then
    count_note="（hook 記 $hook_count 次，含子代理）"
  elif [ "$hook_count" != "$count" ]; then
    count_note="（hook 記 $hook_count 次）"
  fi
else
  count="$hook_count"
  count_note="（hook 計數，可能含子代理；紀錄檔未讀到：${compact_out:-session_cost.py exit $compact_rc}）"
fi
# How much is printed (#1836): full with --full; auto, which is full for the first patrol
# of a session and the first after a compaction, short after; index or card, the short
# page or a thread's section, with --overview. emit NAME TEXT keeps a part; print_parts
# prints them all, shortened by one call; whole when that call fails.
seen_file="$logs/compactions/$session_id.patrol-seen.json"
mode=auto
if [ "$full" = 1 ]; then
  mode=full
elif [ "$overview" = 1 ]; then
  [ ${#overview_numbers[@]} -gt 0 ] && mode=card || mode=index
fi
mkdir -p "$logs/compactions" 2>/dev/null
parts="" shortened=0
emit() { [ -z "$2" ] || parts+="$1"$'\037'"$2"$'\036'; }
head_line() { emit head "$1"; }
print_whole() {
  local part
  while IFS= read -r -d $'\036' part; do printf '%s\n' "${part#*$'\037'}"; done <<<"$parts"
}
print_parts() {
  local short
  if short="$(printf '%s' "$parts" | cj condense "$mode" "$seen_file" "$count")"; then
    printf '%s\n' "$short"
    # condense puts the header's lines in order on a first line of its own.
    [[ "$short" != 正常：* ]] || shortened=1
  else
    print_whole
  fi
}
head_line "$heartbeat_line"
handoff_due=0
if [ "$count" -ge 2 ]; then
  handoff_due=1
  head_line "壓縮 $count 次$count_note：已達換手條件（手冊「統籌 session」自動換手機制）"
else
  head_line "壓縮 $count 次$count_note"
fi
# The context of this session's last model call (#710).
misses_file="$logs/compactions/$session_id.context-misses"
context_due=0 context="" misses=0
if [ "$context_rc" = 0 ] && [[ "$context_out" =~ ^([0-9]+)\ (.*)$ ]]; then
  context="${BASH_REMATCH[1]}" context_path="${BASH_REMATCH[2]}"
  rm -f "$misses_file"
  pct="$(awk -v a="$context" -v b="$context_limit" 'BEGIN { printf "%.0f%%", 100 * a / b }')"
  if [ "$context" -gt "$context_limit" ]; then
    context_due=1
    head_line "context：$context（門檻 $context_limit，$pct）：已達換手條件（$context_path）"
  else
    head_line "context：$context（門檻 $context_limit，$pct）（$context_path）"
  fi
else
  [ -f "$misses_file" ] && misses="$(tr -dc '0-9' <"$misses_file")"
  misses="$((10#${misses:-0} + 1))"
  mkdir -p "$logs/compactions" 2>/dev/null
  printf '%s\n' "$misses" >"$misses_file" 2>/dev/null || true
  head_line "context：未讀到（${context_out:-session_cost.py exit $context_rc}；連續 $misses 次）"
fi
marker="$logs/handoff-$session_id.json"
if [ -f "$marker" ]; then head_line "換手標記存在：$marker（換手中，不合併、不派工、不留言）"; else head_line "換手標記：無"; fi

# 3. the event queue: mark what was handled, then the monitor and what is left
eq() { "$python" -X utf8 "$script_dir/event_queue.py" "$@"; }
if [ ${#done_args[@]} -gt 0 ]; then
  eq done "$logs" "$now" "$session_id" "${done_args[@]}" \
    || { print_whole; die "--done 失敗（見上一行）" 2; }
fi
# Four readings that do not depend on each other, taken at the same time (#1836) and
# printed in this order:
# - The monitor's heartbeat (who polled, #1509), open PRs and the event sources' lines from
#   its last poll: the job logs may be out of this shell's reach (a container's volume, #338).
# - The wake listener a monitor in a container wakes this session through (#338); the host
#   runner wakes it with orca itself (#1509).
# - The CLI versions of the scheduler container and this host (#1740), where the project has
#   the script: printed only, whatever it finds or fails at.
# - The disk space (#1760), printed the same way.
read_cli() {
  [ -f "$script_dir/cli_versions.py" ] || return 0
  "$python" -X utf8 "$script_dir/cli_versions.py" patrol || echo "CLI 版本：讀不到（cli_versions.py 失敗，見上一行）"
}
read_disk() {
  [ -f "$script_dir/disk_guard.py" ] || return 0
  "$python" -X utf8 "$script_dir/disk_guard.py" patrol "$logs" || echo "磁碟：讀不到（disk_guard.py 失敗，見上一行）"
}
exec 3< <(eq status "$logs" "$now") 4< <(bash "$script_dir/wake_listener_start.sh" --status 2>&1) \
  5< <(read_cli) 6< <(read_disk)
monitor_text="$(cat <&3)"
head_line "$monitor_text"
head_line "$(cat <&4)"
head_line "$(cat <&5)"
head_line "$(cat <&6)"
exec 3<&- 4<&- 5<&- 6<&-
# Questions nobody answered (#401): one GraphQL call reads the open Issues and PRs with
# their comments; coordinator_json.py decides which 提問 has no 決定 linking to it.
# The same call reads what the slots need (#727): open PRs' heads, commits and CI, the
# board's 待辦 with blocked-by and body; slots.py decides.
# The questions come first (PR #737 review 6882741345): when slots.py cannot give its
# query, the questions' own query is sent instead and the slots are not judged. gh exits 1
# on a partial answer (data and errors, such as a project it may not read) with the data
# on stdout: the questions are read from it and slots.py claims no dispatchable task.
gh_calls=0 out="" slots_query=1 questions=""
if ! query="$("$python" -X utf8 "$script_dir/slots.py" query 2>/dev/null)" || [ -z "$query" ]; then
  slots_query=0
  query="$(cj questions-query)"
fi
if [ "$gh_calls" -lt "$max_gh" ]; then
  gh_calls=$((gh_calls + 1))
  out="$(gh api graphql -f owner="${GH_REPO%%/*}" -f name="${GH_REPO#*/}" -f query="$query")"
  gh_rc=$?
  partial=""
  if [ "$gh_rc" != 0 ]; then
    if printf '%s' "$out" | cj get data.repository >/dev/null 2>&1; then
      partial="（gh exit $gh_rc，GitHub 回部分錯誤，提問照讀到的判定）"
    else
      out=""
    fi
  fi
  if [ -n "$out" ] && lines="$(printf '%s' "$out" | cj questions "$now")"; then
    n="$(printf '%s\n' "$lines" | grep -c '^#')"
    questions="未回覆的提問：$n 則$(printf '%s\n' "$lines" | grep -q '^未查完' && echo '（未查完）')$partial"
    [ -n "$lines" ] && questions+=$'\n'"$(printf '%s\n' "$lines" | sed 's/^/  /')"
  else
    out=""
    questions="未回覆的提問：未查完（gh api graphql 失敗）"
  fi
else
  questions="未回覆的提問：未查完（gh 呼叫已達上限 $max_gh）"
fi
emit questions "$questions"
# The overview's backfill (#804 decision 6913246451): one more call, only when a thread has
# more comments than the answer above holds; for the overview only (the questions and
# the slots read the answer above). Not made or failed: the page says 未查完.
overview_dir="" backfill_file="" backfill_note=""
if [ "$overview" = 1 ]; then
  overview_dir="$(mktemp -d 2>/dev/null)" || overview_dir=""
  trap '[ -n "$overview_dir" ] && rm -f -- "$overview_dir"/* && rmdir -- "$overview_dir"' EXIT
  backfill_query=""
  [ -n "$out" ] && backfill_query="$(printf '%s' "$out" | "$python" -X utf8 "$script_dir/overview.py" backfill-query ${overview_numbers[@]+"${overview_numbers[@]}"})"
  if [ -n "$backfill_query" ]; then
    if [ -z "$overview_dir" ]; then
      backfill_note="建不了暫存目錄"
    elif [ "$gh_calls" -ge "$max_gh" ]; then
      backfill_note="gh 呼叫已達上限 $max_gh，沒有補查"
    else
      gh_calls=$((gh_calls + 1))
      backfill_file="$overview_dir/backfill.json"
      if ! gh api graphql -f owner="${GH_REPO%%/*}" -f name="${GH_REPO#*/}" -f query="$backfill_query" >"$backfill_file"; then
        backfill_note="補查的 gh api graphql 失敗"
        printf '%s' "$(cat "$backfill_file" 2>/dev/null)" | cj get data.repository >/dev/null 2>&1 \
          && backfill_note="補查的 gh api graphql 回部分錯誤"
      fi
    fi
  fi
fi
head_line "gh 呼叫：$gh_calls／上限 $max_gh"
# #1's body against its comments (#807), from the same answer: the header says the body's
# size above the limit (a hint only) and how many comments are missing from it; those are
# held for the end, with exit 12 after the handoff's 10 and the slots' 11.
gov_missing=""
if [ -n "$out" ]; then
  gov_lines="$(printf '%s' "$out" | cj governance "$gov_limit")"
  gov_rc=$?
  case "$gov_rc" in
    0 | 12)
      head_line "$(printf '%s\n' "$gov_lines" | grep -v '^  ')"
      gov_missing="$(printf '%s\n' "$gov_lines" | grep '^  ')" ;;
    *) head_line "#1 漏同步：未查完（coordinator_json.py governance exit $gov_rc）" ;;
  esac
else
  head_line "#1 漏同步：未查完（GitHub 沒讀到）"
fi
# The slots (#727): the local task worktrees and whether each is clean, with the answer
# above (none when gh was not called or failed: every task is 判定不了 and counted). The
# vacancy line is held for the end, so `| tail -1` sees it (exit 11, after the handoff's 10).
vacancy="" vacancy_rc=0
# The slots' verdict for the monitor (#1582): slots.py writes its fields here, finish
# below writes <logs>/slots-verdict.json with this run's exit on every way out from here.
verdict_fields="$(mktemp 2>/dev/null)" || verdict_fields=""
# Whether the recorded "nothing to open" still holds (#1892): the JSON for the verdict, then
# the note for the research line when it does. Failed: not valid, the hourly reminders.
no_topic_doc="" no_topic_note=""
if no_topic_out="$(printf '%s' "$out" | "$python" -X utf8 "$script_dir/slots.py" no-topic-state "$logs" "$now" "$repo_root")"; then
  no_topic_doc="${no_topic_out%%$'\n'*}"
  [ "$no_topic_doc" = "$no_topic_out" ] || no_topic_note="；${no_topic_out#*$'\n'}"
fi
finish() {
  local has_marker=0
  [ -f "$marker" ] && has_marker=1
  if ! "$python" -X utf8 "$script_dir/slots.py" verdict "$logs" "$now" "$1" "$verdict_fields" "$has_marker" "$no_topic_doc"; then
    echo "名額判定檔寫不進去：$logs/slots-verdict.json（monitor 的名額提醒用它，見 docs/ops/MONITOR.md）" >&2
  fi
  [ -n "$verdict_fields" ] && rm -f -- "$verdict_fields"
  exit "$1"
}
slot_dir="$(mktemp -d 2>/dev/null)" || slot_dir=""
if [ "$slots_query" = 0 ]; then
  emit slots "名額：判定不了（slots.py query 失敗，提問改用 questions-query 讀；名額沒判定）"
  [ -n "$slot_dir" ] && rmdir "$slot_dir" 2>/dev/null
elif [ -z "$slot_dir" ]; then
  emit slots "名額：判定不了（建不了暫存目錄）"
else
  wt=""
  : >"$slot_dir/status"
  if git -C "$repo_root" worktree list --porcelain >"$slot_dir/worktrees" 2>/dev/null; then
    wt="$slot_dir/worktrees"
    # Which worktree is a task's: coordinator_json.py task_issue, for slots.py too (#1799).
    while IFS=$'\t' read -r _ _ _ path; do
      if st="$(git -C "$path" status --porcelain 2>/dev/null)"; then
        [ -z "$st" ] && state=clean || state=dirty
      else
        state=unknown
      fi
      printf '%s\t%s\n' "$state" "$path" >>"$slot_dir/status"
    done < <("$python" -X utf8 "$script_dir/coordinator_json.py" task-worktrees <"$wt" | tr -d '\r')
  fi
  slot_lines="$(printf '%s' "$out" | "$python" -X utf8 "$script_dir/slots.py" report "$now" "$wt" "$slot_dir/status" "$logs/monitor-state.json" "$verdict_fields")"
  slot_rc=$?
  if [ -n "$overview_dir" ]; then
    # The overview reads the same listing (#804); the EXIT trap removes it.
    [ -n "$wt" ] && mv -f "$wt" "$overview_dir/worktrees" && wt="$overview_dir/worktrees"
    mv -f "$slot_dir/status" "$overview_dir/status" 2>/dev/null
  fi
  rm -f "$slot_dir/worktrees" "$slot_dir/status"; rmdir "$slot_dir" 2>/dev/null
  case "$slot_rc" in
    0 | 11 | 13)
      last="$(printf '%s\n' "$slot_lines" | tail -n 1)"
      case "$last" in
        名額空缺*請派工* | 研究單*開研究單)
          vacancy="$last" vacancy_rc="$slot_rc"
          emit slots "$(printf '%s\n' "$slot_lines" | sed '$d')" ;;
        *) emit slots "$slot_lines" ;;
      esac ;;
    *) emit slots "名額：判定不了（slots.py exit $slot_rc）" ;;
  esac
fi
# Commitments kept across sessions (#534): what the coordinators promised and did not do yet,
# the ones to handle now in full (#1759; $out has the open Issues and PRs an --after names).
# Read at the same time as the queue's events.
exec 3< <(eq pending "$logs") \
  4< <(printf '%s' "$out" | "$python" -X utf8 "$script_dir/commitments.py" patrol "$logs" "$now" \
    || echo "未兌現的承諾：讀不了承諾檔（$logs/commitments.jsonl）") \
  5< <("$python" -X utf8 "$script_dir/close_notify.py" patrol "$now" --logs "$logs" \
    || echo "待送的結案通知：讀不到（$logs/close-notify.jsonl）") \
  6< <(printf '%s' "$out" | "$python" -X utf8 "$script_dir/topic_request.py" patrol "$now" --logs "$logs" \
    || echo "找題請求：判定不了（topic_request.py 失敗，見上一行）")
emit topics "$(cat <&6)"
emit events "$(cat <&3)"
emit commitments "$(cat <&4)"
emit notify "$(cat <&5)"
exec 3<&- 4<&- 5<&- 6<&-
print_parts
# The overview page (#804), before the last lines so `| tail -1` still sees them.
if [ "$overview" = 1 ]; then
  ov_wt="" ov_status=""
  if [ "$slots_query" = 1 ] && [ -n "$overview_dir" ] && [ -f "$overview_dir/worktrees" ]; then
    ov_wt="$overview_dir/worktrees" ov_status="$overview_dir/status"
  fi
  printf '%s' "$out" | "$python" -X utf8 "$script_dir/overview.py" page "$now" "$ov_wt" "$ov_status" \
    "$logs" "$backfill_file" "$backfill_note" $([ "$full" = 1 ] && echo --full) ${overview_numbers[@]+"${overview_numbers[@]}"} \
    || echo "現況頁：印不出來（overview.py 失敗，見上一行）"
fi
if [ "$shortened" = 1 ]; then
  hint="其餘依手冊：處理完以 --done <seq>、commit.sh done <id> 標記"
  case "$monitor_text" in *已停擺*) hint+="；monitor 停擺，看 logs/monitor.log" ;; esac
  echo "$hint"
else
  echo "其餘依手冊：處理上面的未處理事件（PR 的 CI 與合併、未回覆的提問、名額空缺就派工）與上面列出的承諾，處理完以 --done <seq>、commit.sh done <id> 標記；monitor 停擺時看 logs/monitor.log"
fi
if [ "$misses" -ge 3 ]; then
  echo "context 已連續 $misses 次讀不到：換手只剩壓縮次數一個條件，請查紀錄檔位置（見上方 context 行）"
fi
# The comments missing from #1's body (#807): before the last lines, whichever ends it.
gov_n=0
if [ -n "$gov_missing" ]; then
  gov_n="$(printf '%s\n' "$gov_missing" | grep -c .)"
  echo "#1 本文沒有的留言 $gov_n 則（時間、id、第一行）："
  printf '%s\n' "$gov_missing"
fi
# Last, so no filter of the lines above hides it (#534).
if [ "$handoff_due" = 1 ] || [ "$context_due" = 1 ]; then
  case "$vacancy_rc" in
    13) echo "$vacancy（換手條件成立，不開單，交給新統籌）" ;;
    *) [ -n "$vacancy" ] && echo "$vacancy（換手條件成立，不派工，交給新統籌）" ;;
  esac
  why=""
  [ "$handoff_due" = 1 ] && why="已壓縮 $count 次（門檻 2 次）"
  [ "$context_due" = 1 ] && why="${why:+$why、}context $context 超過門檻 $context_limit"
  if [ -f "$marker" ]; then
    echo "已達換手條件：本 session $why，換手標記已寫，換手中：不合併、不派工、不留言，等新統籌在 #1 留言（patrol exit 10）"
  else
    echo "已達換手條件：本 session $why，現在照 docs/COORDINATOR.md「統籌 session」自動換手機制換手（patrol exit 10）"
  fi
  finish 10
fi
# A free slot with a task to dispatch (#727): after the handoff, since a coordinator
# handing off dispatches nothing; a handoff marker or the daily window prints it only.
# Research tickets below the limit with nothing to dispatch (#1582, exit 13): after the
# handoff's 10, the slots' 11 and #1's 12, printed before #1's line when that one ends it.
if [ -n "$vacancy" ]; then
  if [ -f "$marker" ]; then
    case "$vacancy_rc" in
      13) echo "$vacancy（換手中，不開單，只印出）" ;;
      *) echo "$vacancy（換手中，不派工，只印出）" ;;
    esac
    finish 0
  fi
  if [ "$vacancy_rc" = 11 ]; then
    echo "$vacancy（patrol exit 11）"
    finish 11
  fi
  [ "$vacancy_rc" = 13 ] && [ "$gov_n" = 0 ] || echo "$vacancy$no_topic_note"
fi
# A decision not in #1's body (#807): after the handoff and the slots; a handoff marker
# prints it only (a coordinator handing off does not edit #1).
if [ "$gov_n" -gt 0 ]; then
  if [ -f "$marker" ]; then
    echo "#1 漏同步 $gov_n 則（換手中，只印出）"
    finish 0
  fi
  echo "#1 漏同步 $gov_n 則：照 docs/COORDINATOR.md「決策落地」補進 #1 本文的決策索引（patrol exit 12）"
  finish 12
fi
if [ "$vacancy_rc" = 13 ]; then
  echo "$vacancy（patrol exit 13）$no_topic_note"
  finish 13
fi
finish 0
