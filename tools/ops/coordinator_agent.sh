#!/usr/bin/env bash
# Start inside the coordinator's Orca terminal, after checking its heartbeat.
set -u
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$script_dir/coordinator_lib.sh"
[ "$#" -le 1 ] || die "usage: coordinator_agent.sh [session-id]" 64
case "${1:-}" in *[!a-zA-Z0-9_-]*|-*) die "invalid session id" 64 ;; esac
case "${STOCK_AGENT_PROVIDER-claude}" in
  codex)
    unset CLAUDE_CODE_SESSION_ID
    find_python
    mapped="$("$python" "$script_dir/../../backend/worker/agent_provider.py" opus medium)" || die "Codex model mapping unavailable" 64
    read -r model effort <<< "$mapped"
    if [ "$#" = 1 ]; then set -- resume "$1"; fi
    exec codex --model "$model" -c "model_reasoning_effort=$effort" "$@"
    ;;
  claude)
    unset CODEX_THREAD_ID
    if [ "$#" = 1 ]; then set -- --resume "$1"; fi
    exec claude --model claude-opus-5-5 --effort xhigh --autocompact 400k "$@"
    ;;
  *) die "STOCK_AGENT_PROVIDER must be claude or codex" 64 ;;
esac
