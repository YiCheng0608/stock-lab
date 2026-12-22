#!/usr/bin/env bash
# The coordinator's commitments (Issue #534; docs/COORDINATOR.md 無人值守運作 統籌承諾):
# a 統籌承諾 comment on the Issue, then this, so the promise outlives the session that
# made it. A one-off timer of the session is a reminder only: it dies with the session,
# the file does not. patrol.sh lists what is not kept yet, the ones past due marked, and
# take_over.sh prints the list to the next coordinator. The file and its fields are
# described in commitments.py.
#
# File written: <data>/logs/commitments.jsonl (one line appended per add or done).
#
# Usage:
#   commit.sh add --due DUE --url URL --text TEXT [--after REFS] [--needs NEEDS]
#                 [--wait-reason hardware|source|forward] [--replaces IDS] [--weekend-ok REASON]
#       DUE   when it is to be kept: 2026-11-07T09:23+08:00, 2026-11-07T01:23:00Z, or
#             none (no set time, such as "after the merge")
#       URL   the 統籌承諾 comment (…/issues/<n>#issuecomment-<id>); the Issue comes from it
#       TEXT  what is to be done, one line
#       REFS  what it waits for, comma-separated: an Issue or PR number (1736: closed or
#             merged) or a commitment (c712: kept); patrol.sh lists it once all of them hold.
#             What is left after a dispatch waits for its own Issue: --due none --after <n>
#       NEEDS what it takes for itself while it runs, comma-separated: research-db (a write
#             to the research DB), prod-copy (a copy of the production DB), quiet-docker (no
#             container but the production ones), disk:<GB> (a notice only, never refused)
#       IDS   the open commitments this one takes the place of (c712,c713), in one write
#     refused (exit 64, nothing written, #1759) with every reason and one whole command
#     that passes once its < > are filled in (<c1 還沒做的事>: what is left of a commitment
#     it replaces; refused as long as it is there): the Issue has an open commitment not in IDS; REFS come back to this one
#     or are due later; another commitment within 4 hours needs the same thing and neither
#     waits for the other; DUE is in 08:15-08:50 or 21:15-23:30 Taipei; DUE is more than 24
#     hours away, or none without REFS, and no --wait-reason (hardware, a source not out
#     yet, a forward record; anything else is done now)
#     refused (exit 64) when DUE is a Saturday or Sunday in Taipei and TEXT names a job
#     that runs on weekdays only (daily, preopen, 盤中…; commitments.py TRADING_DAY_JOBS,
#     #1568); REASON says why that day is meant anyway and is written with it
#     prints the new id (c<N>); on stderr, each commitment it replaced, whole
#   commit.sh done ID [--url URL]   kept; URL is the comment that says so (any order)
#   commit.sh list                  all that is not kept yet (patrol.sh prints only what is
#                                   past due, due in 24 hours, or whose REFS hold)
# Options for all: --data-dir DIR (default $STOCK_DATA_DIR, then $HOME/<data_dir_name>,
#   docs/ops/WORKFLOW_CONFIG.md),
#   --python EXE (default $STOCK_PYTHON, then this checkout's .venv, then python3),
#   --session-id ID (default $CLAUDE_CODE_SESSION_ID or $CODEX_THREAD_ID; recorded, may be empty).
# Exit: 0 done; 64 bad arguments (nothing written); 3 done of an id never added; 2 no
#   logs/ directory, no Python, the file locked by another add/done past 5 seconds, or a
#   write that failed (the file is as it was).
# Test hook: PATROL_NOW (epoch seconds).
set -u
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$script_dir/coordinator_lib.sh"

command="${1:-}"
case "$command" in
  -h | --help) awk 'NR > 1 && !/^#/ { exit } NR > 1' "${BASH_SOURCE[0]}"; exit 0 ;;
  '') die "要給 add、done 或 list（--help 看用法）" 64 ;;
  add | done | list) shift ;;
  *) die "unknown command: $command（add、done、list）" 64 ;;
esac
session_id="${CLAUDE_CODE_SESSION_ID:-${CODEX_THREAD_ID:-}}" args=()
while [ $# -gt 0 ]; do
  case "$1" in
    --data-dir | --python | --session-id)
      [ $# -ge 2 ] || die "$1 needs a value" 64
      case "$1" in
        --data-dir) data_dir="$2" ;;
        --python) python="$2" ;;
        --session-id) session_id="$2" ;;
      esac
      shift 2
      ;;
    *) args+=("$1"); shift ;;
  esac
done
case "$session_id" in *[!A-Za-z0-9_-]*) die "--session-id 只能有英數、_、-" 64 ;; esac
logs="$data_dir/logs"
[ -d "$logs" ] || die "資料目錄沒有 logs/：$logs" 2
find_python
now="${PATROL_NOW:-$(date -u +%s)}"
c() { "$python" -X utf8 "$script_dir/commitments.py" "$@"; }
case "$command" in
  list)
    [ ${#args[@]} -eq 0 ] || die "list 不收參數：${args[*]}" 64
    c list "$logs" "$now"
    ;;
  *) c "$command" "$logs" "$now" "$session_id" "${args[@]+"${args[@]}"}" ;;
esac
