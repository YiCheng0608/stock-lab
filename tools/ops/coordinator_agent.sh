#!/usr/bin/env bash
# Start inside the coordinator's Orca terminal, after checking the retired list and the heartbeat (#1676).
set -u
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$script_dir/coordinator_lib.sh"
[ "$#" -le 1 ] || die "usage: coordinator_agent.sh [session-id]" 64
case "${1:-}" in *[!a-zA-Z0-9_-]*|-*) die "invalid session id" 64 ;; esac

# Two checks before any agent starts (#1676; docs/ops/COORDINATOR_REFERENCE.md 開啟命令), on
# <data>/logs, read with grep and sed only (no Python needed):
# - a session in retired-coordinators.jsonl (take_over.sh closed its terminal) is not resumed:
#   Orca's relay restored such terminals (2026-12-19, 2026-12-20);
# - a heartbeat under 60 minutes old (PATROL_NOW for the tests) of a session other than the
#   one resumed, without that session's handoff marker, is a live coordinator: no second one
#   starts. Its own resume, and the start of its successor after it wrote handoff-<id>.json,
#   go on. A heartbeat that does not exist or cannot be read is no live coordinator (a line
#   says so); a list that does not exist or cannot be read refuses nothing.
# Refused: exit 3, nothing started, the message names the current coordinator's terminal.
logs="$data_dir/logs"
retired="$logs/retired-coordinators.jsonl"
heartbeat="$logs/coordinator-heartbeat.json"
hb_field() { sed -n -E "s/.*\"$1\"[[:space:]]*:[[:space:]]*\"([^\"]*)\".*/\\1/p" "$heartbeat" 2>/dev/null | head -n 1; }
hb_session="" hb_handle="" hb_at=""
if [ -f "$heartbeat" ]; then
  hb_session="$(hb_field session_id)" hb_handle="$(hb_field terminal_handle)" hb_at="$(hb_field written_at)"
fi
if [ "$#" = 1 ] && [ -r "$retired" ] && [ -f "$retired" ] &&
  row="$(grep -E "(^|[{,])[[:space:]]*\"session_id\"[[:space:]]*:[[:space:]]*\"$1\"" "$retired" 2>/dev/null | head -n 1)" && [ -n "$row" ]; then
  successor="$(printf '%s' "$row" | sed -n -E 's/.*"successor_terminal_handle"[[:space:]]*:[[:space:]]*"([^"]*)".*/\1/p')"
  die "session $1 已換手退役（$retired），不 resume；請關掉這個分頁。接手的 terminal：${successor:-（未記）}；現任統籌看心跳：${hb_handle:-（讀不到）}（session ${hb_session:-?}）" 3
fi
if [ -f "$heartbeat" ]; then
  hb_epoch=""
  [[ "$hb_at" =~ ^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z$ ]] && hb_epoch="$(iso_epoch "$hb_at")"
  if [ -z "$hb_epoch" ] || ! [[ "$hb_session" =~ ^[A-Za-z0-9_-]+$ ]]; then
    printf '%s: 心跳檔讀不懂（session_id 或 written_at），不當成有現任統籌：%s\n' "$(basename "$0")" "$heartbeat" >&2
  else
    now="${PATROL_NOW:-$(date -u +%s)}"
    if [ "$hb_session" != "${1:-}" ] && [ ! -f "$logs/handoff-$hb_session.json" ] && [ $((now - hb_epoch)) -lt 3600 ]; then
      die "現任統籌還在：terminal ${hb_handle:-（未記）}（session $hb_session，心跳 $hb_at，$(((now - hb_epoch) / 60)) 分鐘前），沒有換手標記；不另開統籌，請關掉這個分頁，改對 ${hb_handle:-它的 terminal} 送「請跑 bash tools/ops/patrol.sh 處理事件佇列」" 3
    fi
  fi
fi

case "${STOCK_AGENT_PROVIDER-claude}" in
  codex)
    unset CLAUDE_CODE_SESSION_ID
    find_python
    mapped="$("$python" "$script_dir/../../backend/worker/agent_provider.py" opus medium)" || die "Codex model mapping unavailable" 64
    read -r model effort <<< "$mapped"
    if [ "$#" = 1 ]; then set -- resume "$1"; fi
    # "-": no catalog entry for the family, Codex runs its default model (#1738).
    set -- -c "model_reasoning_effort=$effort" "$@"
    [ "$model" = - ] || set -- --model "$model" "$@"
    exec codex "$@"
    ;;
  claude)
    unset CODEX_THREAD_ID
    if [ "$#" = 1 ]; then set -- --resume "$1"; fi
    exec claude --model opus --effort xhigh --autocompact 400k "$@"
    ;;
  *) die "STOCK_AGENT_PROVIDER must be claude or codex" 64 ;;
esac
