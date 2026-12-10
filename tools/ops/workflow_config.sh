# The workflow tools' settings for bash (#1433); sourced, not run. coordinator_lib.sh
# sources it; a hook that does not source that lib (compact_hook.sh) sources this alone,
# so it keeps to bash 3.2 (macOS's /bin/bash). Keys, defaults and the environment
# variables that win: docs/ops/WORKFLOW_CONFIG.md.
#
# wf_load: reads tools/ops/workflow.json beside this file (workflow_config.py shell, on the
# first Python 3.8 or later found: $STOCK_PYTHON, the repo's .venv, python3.12, python3,
# python) and sets wf_<key> for every key (wf_daily_start, wf_daily_end for daily_window),
# then the environment's values over them:
#   wf_wake_url               $STOCK_WAKE_URL, else http://host.docker.internal:<file's port>/wake
#   wf_wake_listener_port     $WAKE_LISTENER_PORT, else the file's
#   wf_governance_body_limit  $STOCK_GOVERNANCE_BODY_LIMIT, else the file's
#   wf_data_dir               $STOCK_DATA_DIR, else $HOME/<data_dir_name>
#   wf_release_dir            $STOCK_RELEASE_DIR, else $HOME/<release_dir_name>
#   wf_gh_repo                <github_owner>/<github_repo>
# Values from the environment are not checked here; the tool that uses one checks it as
# before. Returns 2, the file's path and the reason on stderr, when no Python runs or the
# file cannot be used; then no wf_ variable is set.
wf_ops_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
wf_config="$wf_ops_dir/workflow.json"

wf_load() {
  local py="" c out
  for c in "${STOCK_PYTHON:-}" "$wf_ops_dir/../../.venv/Scripts/python.exe" "$wf_ops_dir/../../.venv/bin/python" \
    python3.12 python3 python; do
    [ -n "$c" ] || continue
    if "$c" -c 'import sys; sys.exit(sys.version_info < (3, 8))' >/dev/null 2>&1; then
      py="$c"
      break
    fi
  done
  if [ -z "$py" ]; then
    printf 'workflow_config: 流程設定讀不到：%s：找不到 3.8 以上的 Python（用 STOCK_PYTHON 指定）\n' "$wf_config" >&2
    return 2
  fi
  out="$("$py" -X utf8 "$wf_ops_dir/workflow_config.py" shell)" || return 2
  eval "$out"
  wf_wake_url="${STOCK_WAKE_URL:-http://host.docker.internal:$wf_wake_listener_port/wake}"
  wf_wake_listener_port="${WAKE_LISTENER_PORT:-$wf_wake_listener_port}"
  wf_governance_body_limit="${STOCK_GOVERNANCE_BODY_LIMIT:-$wf_governance_body_limit}"
  wf_data_dir="${STOCK_DATA_DIR:-$HOME/$wf_data_dir_name}"
  wf_release_dir="${STOCK_RELEASE_DIR:-$HOME/$wf_release_dir_name}"
  wf_gh_repo="$wf_github_owner/$wf_github_repo"
}
