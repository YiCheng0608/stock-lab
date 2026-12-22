#!/usr/bin/env bash
# The process check (Issue #1762; docs/ops/MONITOR.md 流程健檢): process_health.py and
# process_health_weekly.py with this checkout's Python and the coordinator's logs.
#
# Usage: process_health.sh tick [options]     the daily check if it is due (monitor.sh)
#        process_health.sh run [options]      the daily check now; prints it, writes nothing
#        process_health.sh weekly [--dry-run] [options]   the weekly check with an LLM: opens
#                                             or reopens Issues; --dry-run changes nothing
#   --logs DIR        default <data>/logs
#   --python EXE      default $STOCK_PYTHON, then this checkout's .venv, then python3
#   --orca EXE        default orca (tick and run)
# Exit: 0; 2 bad setup or a check that failed; 64 bad arguments.
set -u
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$script_dir/coordinator_lib.sh"

command="" logs="" orca_exe=orca dry=()
while [ $# -gt 0 ]; do
  case "$1" in
    -h | --help) awk 'NR > 1 && !/^#/ { exit } NR > 1' "${BASH_SOURCE[0]}"; exit 0 ;;
    tick | run | weekly) command="$1"; shift ;;
    --dry-run) dry=(--dry-run); shift ;;
    --logs | --python | --orca)
      [ $# -ge 2 ] && [ -n "$2" ] || die "$1 needs a value" 64
      case "$1" in --logs) logs="$2" ;; --python) python="$2" ;; --orca) orca_exe="$2" ;; esac
      shift 2
      ;;
    *) die "unknown argument: $1" 64 ;;
  esac
done
[ -n "$command" ] || die "要給 tick、run 或 weekly" 64
[ "$command" = weekly ] || [ ${#dry[@]} = 0 ] || die "$command 不收 --dry-run" 64
find_python
logs="${logs:-$data_dir/logs}"
[ -d "$logs" ] || die "資料目錄沒有 logs/：$logs" 2
if [ "$command" = weekly ]; then
  exec "$python" -X utf8 "$script_dir/process_health_weekly.py" "$logs" ${dry[@]+"${dry[@]}"}
fi
exec "$python" -X utf8 "$script_dir/process_health.py" "$command" "$logs" --orca "$orca_exe"
