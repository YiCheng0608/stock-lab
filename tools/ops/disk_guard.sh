#!/usr/bin/env bash
# The disk cleanup (Issue #1760; docs/ops/LOCAL.md 磁碟不足自動清理): disk_guard.py with the
# task names' rule and the Docker settings' check of coordinator_lib.sh, which are written
# there alone, as is which numbers are another project's too (other_issues, #1948; Orca is
# asked, 15 seconds a call at most). What is deleted and what never is: disk_guard.py's first lines.
#
# Usage: disk_guard.sh run [--dry-run] [options]   clean now; one JSON line. --dry-run
#                                                  deletes and writes nothing
#        disk_guard.sh tick [options]              clean if it is due (monitor.sh)
#        disk_guard.sh need [options]              before a dispatch: exit 1 when less than
#                                                  dispatch_*_min_gb is free even after a
#                                                  cleanup
#        disk_guard.sh need --copy-of PATH [--to volume|host]   before a copy of the production
#                                                  container's SQLite file PATH (default to a
#                                                  volume); run it before `docker run -v
#                                                  <name>:…`, which makes the volume
#   --logs DIR        default <data>/logs
#   --python EXE      default $STOCK_PYTHON, then this checkout's .venv, then python3
# Exit: 0 (a delete that failed is a step); 1 need: not enough, or a copy whose size or room
# cannot be read; 2 bad setup or an unexpected failure; 3 not now (the hours to stay out of,
# or another cleanup runs); 64 bad arguments.
set -u
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$script_dir/coordinator_lib.sh"

command="" logs="" extra=()
while [ $# -gt 0 ]; do
  case "$1" in
    -h | --help) awk 'NR > 1 && !/^#/ { exit } NR > 1' "${BASH_SOURCE[0]}"; exit 0 ;;
    run | tick | need) command="$1"; shift ;;
    --dry-run) extra+=("$1"); shift ;;
    --copy-of | --to)
      [ $# -ge 2 ] && [ -n "$2" ] || die "$1 needs a value" 64
      extra+=("$1=$2")
      shift 2
      ;;
    --logs | --python)
      [ $# -ge 2 ] && [ -n "$2" ] || die "$1 needs a value" 64
      if [ "$1" = --logs ]; then logs="$2"; else python="$2"; fi
      shift 2
      ;;
    *) die "unknown argument: $1" 64 ;;
  esac
done
[ -n "$command" ] || die "要給 run、tick 或 need" 64
for x in "${extra[@]+"${extra[@]}"}"; do
  case "$command:$x" in run:--dry-run | need:--copy-of=* | need:--to=volume | need:--to=host) ;; *) die "$command 不收 $x" 64 ;; esac
done
find_python
logs="${logs:-$data_dir/logs}"
[ -d "$logs" ] || die "資料目錄沒有 logs/：$logs" 2
exec "$python" -X utf8 "$script_dir/disk_guard.py" "$command" "$logs" \
  --names="$task_name_re" --others="$(other_issues)" --problem="$(docker_config_problem)" "${extra[@]+"${extra[@]}"}"
