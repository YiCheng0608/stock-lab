#!/usr/bin/env bash
# Waker of the event monitor where Orca is not (#338, B3; stock-lab's scheduler container,
# the backup of the host runner since #1509): asks the wake listener on the host
# (tools/ops/wake_listener.py) to wake the coordinator.
# monitor.sh runs it as `--waker <this script>` with the waker arguments TERMINAL TEXT;
# neither is sent: the listener takes the terminal from the coordinator heartbeat and
# words the line itself, so nothing the container holds reaches the terminal as text.
#
# Usage: http_wake.sh TERMINAL TEXT
# Exit: 0 sent; 3 not idle; 4 the coordinator is at a permission or trust menu
#   (prompt_blocked, #720); 1 anything else (no listener, token refused, no heartbeat on
#   the host, throttled...), which monitor.sh records as a failed wake, tried again
#   after 10 minutes.
# Environment: STOCK_WAKE_TOKEN (the env file, docs/ops/MONITOR.md), STOCK_WAKE_URL
#   (default http://host.docker.internal:<wake_listener_port>/wake, docs/ops/WORKFLOW_CONFIG.md).
set -u
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$script_dir/coordinator_lib.sh"
[ $# = 2 ] || die "usage: http_wake.sh TERMINAL TEXT" 64
answer="$(listener_post /wake)"
status=$?
case "$status $answer" in
  '0 {"result": "sent"}') exit 0 ;;
  '0 {"result": "not_idle"}') exit 3 ;;
  '0 {"result": "prompt_blocked"}') exit 4 ;;
esac
echo "http_wake.sh: ${answer:-no answer}" >&2
exit 1
