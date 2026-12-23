#!/usr/bin/env bash
# Deploy a tag as images (Issue #340, after #314; docs/RELEASE.md): build the backend and web
# images of the tag, tag them with its name, `docker compose up -d` them, record what runs and
# comment on #1. The scheduled jobs run in the scheduler container on the image, so this is the
# one way a new version reaches them. The release checkout is the compose project directory:
# the tag is checked out there (the build context and the compose file are the tag's) and the
# env file (.env, never in Git) stays there. Run it from another checkout (the master
# management checkout): checking out the tag rewrites the files of the release checkout.
#
# Refuses, leaving the checkout, the images, the containers and the volumes as they were, when:
#   - the checkout has uncommitted changes (untracked files count, ignored ones do not) or a
#     git operation in progress (index.lock, MERGE_HEAD);
#   - the host's Claude Code or Codex version cannot be read (cli_versions.py: no such command,
#     it fails, or prints another form) and no option names it (#1740). Never the
#     Dockerfile's default instead: that one is for CI and development, and older;
#   - origin has no such tag;
#   - the latest CI run of the tag's own commit (`gh run list --commit`, highest run id)
#     is not success; the commit need not be on master (a release/v1 commit has its own CI);
#   - a job is running: the daily, news, watchdog and statements (#1643) locks of the data volume
#     (backend/worker/job.py) are taken inside a running container of the project that mounts
#     it, the scheduler, else the api or a one-off `compose run` of either (a job run by hand),
#     with `worker.job lock --keep-stdin`, held until this script closes its stdin or dies, and
#     kept until the new containers are up, so no job starts meanwhile; a held one refuses the
#     deploy. With none of them running no job can hold a lock, and none is taken. A scheduler
#     of an image before #340 does not know --keep-stdin: exit 2, stop it first;
#   - a Taipei trading day between 08:10:00 and 08:50:00, both included (#1618): the morning
#     list and its message run then (adr 08:11, night 08:15, preopen 08:20, premarket-ai, ai-list and
#     ai-short 08:21, notify 08:45); each takes a lock of its own, none of them the daily,
#     news, watchdog or statements lock checked above, so that check does not see them, and recreating
#     the scheduler kills them (12/16, #1603). The clock is the host's in Taipei (DEPLOY_NOW,
#     an ISO time with an offset, is a test clock for the tests and the deploy smoke, as
#     DEPLOY_LOCK_WAIT is: not a bypass, and printed on stderr whenever it is set); a Monday to
#     Friday inside the window asks the container that would hold the locks whether the
#     stored calendar marks the day closed (morning_window.py, worker.notify.is_trading_day);
#     one it cannot read, or that gives no answer in DEPLOY_LOCK_WAIT seconds, counts as a
#     trading day. With no api or scheduler running no job can
#     be killed, and nothing is asked. Asked again after the build, before any container
#     changes, as the DB revision check below. The refusal names when to deploy again;
#   - the tag predates #340: its docker-compose.yml does not tag the images with
#     STOCK_RELEASE_TAG, so what runs could not be told from the image;
#   - after the build, before any container changes (#456): the alembic_version of the
#     volume's DB, read by the new backend image with the volume mounted read-only
#     (db_revision.py), is not that image's alembic head: behind (back up, then init-db with
#     the tag's code: the commands are printed), ahead (an older tag than the DB: docs/RELEASE.md
#     版本回退), or no volume, no DB, no single alembic_version row. The checkout is put back on
#     what it was on; the images just built stay. Never migrates, never writes the DB.
# Then: fetch the tag, `git checkout` it (detached HEAD), `docker compose build` with
# STOCK_RELEASE_TAG=<tag> and STOCK_GIT_HEAD=<its commit> (images <project>-backend:<tag> and
# <project>-web:<tag>) and, as build arguments, the host's Claude Code and Codex versions or
# the ones the options name (#1740: the same tag run again after the host updated builds
# and starts an image with the new ones), check the DB revision, write /data/logs/deploy.json in the volume
# (tag, HEAD, images, the image the scheduler ran before, time, operator; the watchdog
# compares the scheduler's image with it), `docker compose up -d --no-build --force-recreate --wait`, read
# back that each service runs its
# tagged image and that the new scheduler's own check (watchdog_helper.py deploy-image) is
# ok, turn off a maintenance mode turned on by hand (#468; a backfill's own is left alone;
# deploy.json gets "maintenance"), release the locks, delete the release images but the one
# deployed and the one before it (#941: <project>-backend/-web only; "release_images" in the
# JSON), run the host sweep (sweep.sh: "sweep" in the JSON) and comment on #1. A refused or
# failed deploy deletes no image and does not sweep. Whether a deploy is authorised is not checked
# here: deploying is the user's decision (docs/COORDINATOR.md 無人值守運作).
#
# Usage: deploy.sh <tag> [options]
#   --checkout DIR      the release checkout; default $STOCK_RELEASE_DIR, then $HOME/stock-lab-release
#   --project NAME      the compose project; default $STOCK_COMPOSE_PROJECT, then stock-lab
#                       (COMPOSE_PROJECT_NAME is ignored: a task session sets it to task-<issue>)
#   --operator NAME     who deploys, for the record and #1; default git config user.name
#   --wait-timeout SEC  for `compose up --wait`; default 300
#   --claude-code-version X.Y.Z, --codex-version X.Y.Z
#                       install this version in the backend image and do not read the host's:
#                       to go back when a new CLI breaks the jobs (an older tag does not: its
#                       build takes the host's too), or where the host has no such CLI. Not
#                       kept: the next deploy without it takes the host's. The caller's
#                       CLAUDE_CODE_VERSION and CODEX_VERSION are ignored
#   --codex-home PATH  opt in to the scheduler Codex overlay with this dedicated login directory
#   --web-port N, --api-port N, --env-file PATH
#                       WEB_PORT, API_PORT and STOCK_ENV_FILE for compose (docs/ops/SETUP.md
#                       Docker compose). The caller's own are dropped, so a shell left with a smoke
#                       test's cannot move production: without these options compose takes
#                       them from the checkout's .env, then its defaults
#   --no-comment        no comment on #1 (a rehearsal on a throwaway checkout and project)
#   --python EXE        Python for the JSON; default $STOCK_PYTHON, then this checkout's .venv, then python3
# Prints one JSON line (a revision refusal adds db_revision and head). Exit 0 deployed; 1
# refused (nothing changed but, after the build, the new images); 3 a step failed after the
# checkout started: before the record (build) the containers still run the previous images and
# the record is the previous one; after it (up, read-back) the watchdog reports the mismatch;
# fix the cause and run again with the same tag; 4 deployed but the #1 comment failed; 2/64 bad
# setup or arguments.
set -u
script_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$script_dir/coordinator_lib.sh"

tag="" checkout="${STOCK_RELEASE_DIR:-$HOME/stock-lab-release}" project="${STOCK_COMPOSE_PROJECT:-stock-lab}"
operator="" wait_timeout=300 comment=1 web_port="" api_port="" env_file="" codex_home=""
claude_code_version="" codex_version=""
# Seconds to wait for the lock holder to answer (tests shorten it).
lock_wait="${DEPLOY_LOCK_WAIT:-120}"
while [ $# -gt 0 ]; do
  case "$1" in
    -h | --help) awk 'NR > 1 && !/^#/ { exit } NR > 1' "${BASH_SOURCE[0]}"; exit 0 ;;
    --no-comment) comment=0 ;;
    --checkout | --project | --operator | --wait-timeout | --python | --web-port | --api-port | --env-file | --codex-home | \
      --claude-code-version | --codex-version)
      [ $# -ge 2 ] && [ -n "$2" ] || die "$1 needs a value" 64
      case "$1" in
        --checkout) checkout="$2" ;;
        --project) project="$2" ;;
        --operator) operator="$2" ;;
        --wait-timeout) wait_timeout="$2" ;;
        --python) python="$2" ;;
        --web-port) web_port="$2" ;;
        --api-port) api_port="$2" ;;
        --env-file) env_file="$2" ;;
        --codex-home) codex_home="$2" ;;
        --claude-code-version) claude_code_version="$2" ;;
        --codex-version) codex_version="$2" ;;
      esac
      shift 2
      continue
      ;;
    -*) die "unknown argument: $1" 64 ;;
    *) [ -z "$tag" ] && tag="$1" || die "unexpected argument: $1" 64 ;;
  esac
  shift
done
[ -n "$tag" ] || die "usage: deploy.sh <tag> [options]" 64
git check-ref-format "refs/tags/$tag" || die "不是合法的 tag 名稱：$tag" 64
# The tag is also the images' tag: [A-Za-z0-9_][A-Za-z0-9_.-]{0,127}.
[[ "$tag" =~ ^[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}$ ]] || die "tag $tag 不能當 image tag" 64
[[ "$project" =~ ^[a-z0-9][a-z0-9_-]*$ ]] || die "不是合法的 compose project 名稱：$project" 64
[[ "$wait_timeout" =~ ^[1-9][0-9]*$ ]] || die "--wait-timeout 要是正整數秒：$wait_timeout" 64
for port in "$web_port" "$api_port"; do
  [ -z "$port" ] || [[ "$port" =~ ^[1-9][0-9]{0,4}$ ]] || die "不是埠號：$port" 64
done
# An exact version, not latest or a range: the build cache would keep what it stood for once.
for version in "$claude_code_version" "$codex_version"; do
  [ -z "$version" ] || [[ "$version" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[0-9A-Za-z.-]+)?$ ]] \
    || die "不是 X.Y.Z 的版本號：$version" 64
done
[[ "$lock_wait" =~ ^[1-9][0-9]*$ ]] || die "DEPLOY_LOCK_WAIT 要是正整數秒：$lock_wait" 64
find_python
# The Taipei clock for the morning window (#1618): DEPLOY_NOW, else the real one.
now_args=()
if [ -n "${DEPLOY_NOW:-}" ]; then
  now_args=("$DEPLOY_NOW")
  printf '%s: 測試時鐘 DEPLOY_NOW=%s（不是旁路；正式部署不設）\n' "$(basename "$0")" "$DEPLOY_NOW" >&2
fi
"$python" -X utf8 - window ${now_args[@]+"${now_args[@]}"} <"$script_dir/morning_window.py" >/dev/null \
  || die "DEPLOY_NOW 要是含時區的 ISO 時間：${DEPLOY_NOW:-}" 64

# extra: more JSON members for the refusal line (the DB revision check's).
extra=""
refuse() {
  printf '{"deployed": false, "tag": %s, "reason": %s%s}\n' "$(json_str "$tag")" "$(json_str "$1")" "$extra"
  die "拒絕部署：$1" 1
}
fail() {
  printf '{"deployed": false, "tag": %s, "failed": %s}\n' "$(json_str "$tag")" "$(json_str "$1")"
  die "部署中斷：$1" 3
}

checkout="$(cd "$checkout" 2>/dev/null && pwd)" || die "發佈 checkout 不存在：$checkout" 2
git -C "$checkout" rev-parse --git-dir >/dev/null 2>&1 || die "不是 git checkout：$checkout" 2
checkout_native="$(native "$checkout")" || die "發佈 checkout 不是本機的絕對路徑：$checkout" 2
command -v docker >/dev/null 2>&1 || die "找不到 docker" 2

# docker gets its own paths (/data/...) as written: Git Bash would turn them into C:/...
dk() { MSYS_NO_PATHCONV=1 docker "$@"; }
# Only this script's settings reach compose: the project and the file by name, the tag and its
# commit for the image names and STOCK_GIT_HEAD (docker-compose.yml). sha is set below.
# The scheduler's event monitor settings come from the checkout's env file only too: a shell
# left with a sandbox's STOCK_COORDINATION_DIR would point production's queue there (#338).
unset COMPOSE_FILE COMPOSE_PROFILES WEB_PORT API_PORT STOCK_ENV_FILE STOCK_MONITOR STOCK_COORDINATION_DIR
[ -z "$web_port" ] || export WEB_PORT="$web_port"
[ -z "$api_port" ] || export API_PORT="$api_port"
[ -z "$env_file" ] || export STOCK_ENV_FILE="$env_file"
unset STOCK_CODEX_HOME
if [ -n "$codex_home" ]; then
  [ -d "$codex_home" ] || die "--codex-home 目錄不存在" 64
  STOCK_CODEX_HOME="$(native "$(cd "$codex_home" && pwd -P)")" || die "--codex-home 路徑無法轉換" 64
  [ ! "$codex_home" -ef "$HOME/.codex" ] || die "請使用獨立的 Codex 目錄" 64
  export STOCK_CODEX_HOME
fi
compose() {
  if [ -n "$codex_home" ]; then
    set -- -f "$checkout_native/docker-compose.codex.yml" "$@"
  fi
  COMPOSE_PROJECT_NAME="$project" STOCK_RELEASE_TAG="$tag" STOCK_GIT_HEAD="$sha" \
    dk compose -p "$project" -f "$checkout_native/docker-compose.yml" "$@"
}
dk compose version >/dev/null 2>&1 || die "docker compose 無法執行（Docker Desktop 沒有開？）" 2

# clean: no uncommitted change and no git operation in progress in the checkout.
clean() {
  local status marker
  for marker in index.lock MERGE_HEAD; do
    [ -e "$(git -C "$checkout" rev-parse --path-format=absolute --git-path "$marker")" ] \
      && refuse "發佈 checkout 有進行中的 git 操作（$marker）"
  done
  status="$(git -C "$checkout" status --porcelain)" || refuse "讀不到發佈 checkout 的 git status"
  [ -z "$(printf '%s' "$status" | tr -d '\r')" ] || refuse "發佈 checkout 有未 commit 的改動：$checkout"
}

# --- the CLI versions of the backend image (#1740) -------------------------------------------
# cli_version CLI OPTION: the host's version of CLI, or a refusal naming OPTION; in the main
# shell, so the refusal ends the script. The answer is in $cli_version.
cli_version() {
  local err reason
  err="$(mktemp)" || die "建不了暫存檔，無法讀主機的 $1 版本" 2
  # stdout alone is the version (it ends up in a RUN of the Dockerfile): a warning of Python's
  # on stderr is shown, not taken for a part of it.
  if ! cli_version="$("$python" -X utf8 "$script_dir/cli_versions.py" host "$1" 2>"$err")"; then
    reason="$(tr -d '\r' <"$err")"
    rm -f "$err"
    refuse "讀不到主機的 $1 版本（$reason）；以 $2 <X.Y.Z> 指定要裝進 image 的版本"
  fi
  cat "$err" >&2
  rm -f "$err"
  cli_version="${cli_version//$'\r'/}"
}
claude_code_source=option codex_source=option
if [ -z "$claude_code_version" ]; then
  cli_version claude --claude-code-version
  claude_code_version="$cli_version" claude_code_source=host
fi
if [ -z "$codex_version" ]; then
  cli_version codex --codex-version
  codex_version="$cli_version" codex_source=host
fi
# What was built in, for the output and the record.
cli_json="{\"claude_code\": {\"version\": $(json_str "$claude_code_version"), \"source\": \"$claude_code_source\"}, \"codex\": {\"version\": $(json_str "$codex_version"), \"source\": \"$codex_source\"}}"

within "$script_dir" "$checkout" && refuse "這支腳本在發佈 checkout 裡；請從另一個 checkout（master 管理 checkout）執行"
clean
refs="$(git -C "$checkout" ls-remote --tags origin "refs/tags/$tag" "refs/tags/$tag^{}")" \
  || refuse "git ls-remote origin 失敗"
refs="$(printf '%s\n' "$refs" | tr -d '\r')"
# An annotated tag's commit is on its peeled ^{} line; a lightweight tag has only one.
sha="$(printf '%s\n' "$refs" | awk -v r="refs/tags/$tag^{}" '$2 == r { print $1 }')"
[ -n "$sha" ] || sha="$(printf '%s\n' "$refs" | awk -v r="refs/tags/$tag" '$2 == r { print $1 }')"
[ -n "$sha" ] || refuse "origin 沒有 tag $tag"
out="$(gh run list --repo "$GH_REPO" --commit "$sha" --workflow CI --limit 20 \
  --json databaseId,headSha,status,conclusion)" || refuse "gh run list 失敗"
ci="$(printf '%s' "$out" | cj commit-ci "$sha")"
[ "$ci" = success ] || refuse "tag $tag 的 commit ${sha:0:9} 最新一次 CI 是 $ci，不是 success"

# --- the job locks, in a running container that mounts the volume ---------------------
# The project's running api and scheduler containers, one-off `compose run` ones included
# (the label is the service's); web mounts no volume. The scheduler is the service's own
# container (com.docker.compose.oneoff=False, #342 decision 8): a `compose run scheduler …`
# one-off does not run the schedule, so it is neither the previous image nor the first
# choice to hold the locks. Without that scheduler the locks are held in the api, else in any
# other running api or scheduler container of the project (a one-off).
containers="$(dk ps --filter "label=com.docker.compose.project=$project" --filter status=running \
  --format '{{.ID}} {{.Label "com.docker.compose.service"}} {{.Label "com.docker.compose.oneoff"}}')" \
  || die "docker ps 失敗" 2
containers="${containers//$'\r'/}"
service() { printf '%s\n' "$containers" | awk -v s="$1" -v o="$2" '$2 == s && (o == "" || $3 == o) { print $1; exit }'; }
scheduler="$(service scheduler False)"
holder="$scheduler"
[ -n "$holder" ] || holder="$(service api False)"
[ -n "$holder" ] || holder="$(service api "")"
[ -n "$holder" ] || holder="$(service scheduler "")"

# --- the morning window (#1618), before the locks and the build -----------------------------
# morning REFUSE: on a Taipei trading day between 08:10 and 08:50 refuse with REFUSE (refuse,
# or refuse_built after the build: then the checkout is on the tag, and any failure here goes
# through REFUSE too, never die). The holder's answer is kept for the day; it gets
# DEPLOY_LOCK_WAIT seconds, as the locks do, and no answer in time counts as a trading day.
calendar_day="" calendar_kind=""
morning() {
  local line word day reopen rest note="" out pid waited=0
  line="$("$python" -X utf8 - window ${now_args[@]+"${now_args[@]}"} <"$script_dir/morning_window.py")" \
    || "$1" "讀不到台北時間（morning_window.py window 失敗），無法確認是否在早上的名單與通知時段"
  read -r word day reopen rest <<<"${line//$'\r'/}"
  case "$word" in
    outside) [ -z "$day" ] || "$1" "讀不懂早上時段的檢查結果：$line"; return 0 ;;
    inside) [ -n "$reopen" ] && [ -z "$rest" ] || "$1" "讀不懂早上時段的檢查結果：$line" ;;
    *) "$1" "讀不懂早上時段的檢查結果：$line" ;;
  esac
  [ -n "$holder" ] || return 0
  if [ "$day" != "$calendar_day" ]; then
    out="$(mktemp)" || "$1" "建不了暫存檔，無法讀休市表"
    ( MSYS_NO_PATHCONV=1 exec docker exec -i "$holder" python -X utf8 - calendar "$day" /data/stock.db \
      <"$script_dir/morning_window.py" >"$out" ) &
    pid=$!
    while kill -0 "$pid" 2>/dev/null && [ "$waited" -lt "$lock_wait" ]; do
      sleep 1
      waited=$((waited + 1))
    done
    if kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null
      wait "$pid" 2>/dev/null
      calendar_kind=timeout
    elif wait "$pid"; then
      calendar_kind="$(tr -d '\r' <"$out")"
    else
      calendar_kind=unreadable
    fi
    rm -f "$out"
    calendar_day="$day"
  fi
  [ "$calendar_kind" = closed ] && return 0
  case "$calendar_kind" in
    trading) ;;
    timeout) note="（容器 ${holder:0:12} 在 $lock_wait 秒內沒有回答休市表，當交易日）" ;;
    *) note="（容器 ${holder:0:12} 讀不到休市表，當交易日）" ;;
  esac
  "$1" "台北交易日 $day 08:10～08:50 是早上的名單與通知時段（adr 08:11、night 08:15、preopen 08:20、AI 判讀與名單 08:21、notify 08:45），部署會殺掉跑到一半的 job$note；下一個可部署時間：台北 ${reopen/T/ } 起"
}
morning refuse

locks=none previous=""
if [ -n "$holder" ]; then
  # Each lock runs the next as its child; the innermost says so and reads stdin until this
  # script closes it, or dies, which releases all four.
  hold=()
  for name in daily news watchdog statements; do
    hold+=(python -X utf8 -m worker.job lock --keep-stdin "/data/locks/$name.lock" --)
  done
  hold+=(sh -c 'echo held; exec cat >/dev/null')
  # exec: the coprocess is docker itself, so a kill reaches it.
  coproc LOCKS { MSYS_NO_PATHCONV=1 exec docker exec -i "$holder" "${hold[@]}"; }
  # Once the coprocess has ended, bash reaps it at any later command and then unsets LOCKS
  # and LOCKS_PID and closes their fds (#538: a held lock exits 75 at once). $! and `wait`
  # outlive that, so the pid is $!, LOCKS is read once with defaults, and its fds are copied
  # in one command that may fail; a coprocess gone by then is left with its exit status
  # only, as one that ended without answering. The originals closed, closing lock_in is the
  # end of its stdin.
  lock_pid=$!
  lock_r=${LOCKS[0]-} lock_w=${LOCKS[1]-} lock_in="" line="" answered=1
  if [ -n "$lock_r" ] && [ -n "$lock_w" ] \
    && { exec {lock_out}<&"$lock_r" {lock_in}>&"$lock_w"; } 2>/dev/null; then
    exec {lock_r}<&- {lock_w}>&-
    IFS= read -r -t "$lock_wait" line <&"$lock_out"
    answered=$?
  fi
  if [ "${line%$'\r'}" != held ]; then
    [ -z "$lock_in" ] || exec {lock_in}>&-
    if [ "$answered" -gt 128 ]; then
      # No answer at all: not waited for any longer than this.
      kill "$lock_pid" 2>/dev/null
      wait "$lock_pid" 2>/dev/null
      die "容器 ${holder:0:12} 在 $lock_wait 秒內沒有回應排程鎖" 2
    fi
    wait "$lock_pid"
    code=$?
    [ "$code" = 75 ] && refuse "排程執行中（容器 ${holder:0:12} 的 daily、news、watchdog 或 statements 鎖被持有）"
    [ "$code" = 2 ] && die "容器 ${holder:0:12} 的 worker.job 不認得 --keep-stdin（image 早於 #340）：先以 docker compose -p $project stop 停掉它再部署" 2
    die "在容器 ${holder:0:12} 拿不到排程鎖（exit $code）" 2
  fi
  locks=held
fi
if [ -n "$scheduler" ]; then
  previous="$(dk inspect -f '{{.Config.Image}}' "$scheduler")" \
    || die "讀不到 scheduler 容器 ${scheduler:0:12} 的 image" 2
  previous="${previous//$'\r'/}"
fi
# The version that ran before, the one image cleanup keeps for a rollback (#941): the
# scheduler's, else the api's; unknown when neither runs or it cannot be read.
prior="$previous"
api="$(service api False)"
if [ -z "$prior" ] && [ -n "$api" ]; then
  prior="$(dk inspect -f '{{.Config.Image}}' "$api" 2>/dev/null)" || prior=""
  prior="${prior//$'\r'/}"
fi

# --- holding the locks: the checkout and the images -----------------------------------
clean
# A refusal after the fetch deletes the tag ref the fetch created, so a refused deploy
# leaves the checkout's tags as they were; a tag that was already there stays.
had_tag=0
git -C "$checkout" rev-parse --verify --quiet "refs/tags/$tag" >/dev/null && had_tag=1
refuse_fetched() {
  [ "$had_tag" = 1 ] || git -C "$checkout" update-ref -d "refs/tags/$tag" \
    || printf '%s: 刪不掉剛 fetch 的 tag %s\n' "$(basename "$0")" "$tag" >&2
  refuse "$1"
}
git -C "$checkout" fetch --quiet --no-tags origin "refs/tags/$tag:refs/tags/$tag" \
  || refuse "git fetch 不到 tag $tag（本機已有同名但指向別處的 tag 時也會失敗）"
[ "$(git -C "$checkout" rev-parse --verify --quiet "refs/tags/$tag^{commit}")" = "$sha" ] \
  || refuse_fetched "fetch 到的 tag $tag 不是 CI 核對過的 ${sha:0:9}"
git -C "$checkout" show "$sha:docker-compose.yml" 2>/dev/null | grep -q 'STOCK_RELEASE_TAG' \
  || refuse_fetched "tag $tag 早於 #340：它的 docker-compose.yml 不以 STOCK_RELEASE_TAG 為 image 打 tag，部署後無法核對跑的版本"

# What the checkout was on, for a refusal after the build to put it back.
prev_head="$(git -C "$checkout" rev-parse --verify HEAD)" || refuse_fetched "讀不到發佈 checkout 的 HEAD"
prev_branch="$(git -C "$checkout" symbolic-ref -q --short HEAD)" || prev_branch=""
git -C "$checkout" -c advice.detachedHead=false checkout --quiet "refs/tags/$tag" \
  || fail "git checkout $tag 失敗"
[ "$(git -C "$checkout" rev-parse --verify HEAD)" = "$sha" ] || fail "checkout 後 HEAD 不是 ${sha:0:9}"
backend="$project-backend:$tag" web="$project-web:$tag"
# --build-arg, not the compose file's args: the compose file is the tag's, and one from before
# #1740 would leave them out unseen. The web image declares neither and ignores them.
compose build --build-arg "CLAUDE_CODE_VERSION=$claude_code_version" \
  --build-arg "CODEX_VERSION=$codex_version" >&2 \
  || fail "docker compose build 失敗（Claude Code $claude_code_version、Codex $codex_version；npm 沒有這一版時以 --claude-code-version、--codex-version 指定）；容器仍跑前一版，修好後以同一個 tag 再跑"
dk image inspect "$backend" "$web" >/dev/null || fail "build 後找不到 $backend 或 $web"

# --- the volume's DB revision against the tag's head (#456), before any container changes --
# A refusal here puts the checkout back on what it was on and deletes the fetched tag ref; the
# images just built stay (a later build of the tag takes them from the cache).
refuse_built() {
  if [ -n "$prev_branch" ]; then
    git -C "$checkout" checkout --quiet "$prev_branch" --
  else
    git -C "$checkout" -c advice.detachedHead=false checkout --quiet --detach "$prev_head"
  fi
  [ "$(git -C "$checkout" rev-parse --verify HEAD 2>/dev/null)" = "$prev_head" ] \
    || fail "$1；而且發佈 checkout 退不回 ${prev_head:0:9}（仍在 $tag），容器沒有換"
  refuse_fetched "$1"
}
volume="${project}_stock-data"
# docker run -v would create a missing volume: looked up first.
dk volume inspect -f '{{.Name}}' "$volume" >/dev/null 2>&1 \
  || refuse_built "沒有 volume $volume：api 會拒絕啟動。先以 tag $tag 的程式跑 init-db，或放入 DB 副本，再部署"
# The new image's python, the volume read-only, no network; db_revision.py on stdin, so any
# tag's image runs this checkout's check.
revision="$(dk run --rm -i --network none -v "$volume:/data:ro" --entrypoint python "$backend" \
  -X utf8 - /data/stock.db <"$script_dir/db_revision.py")" \
  || refuse_built "在 $backend 讀不到 volume $volume 裡 DB 的 alembic_version"
revision="${revision//$'\r'/}"
read -r word state db_rev head extra_word <<<"$revision"
[ "$word" = revision ] && [ -n "$head" ] && [ -z "${extra_word:-}" ] \
  || refuse_built "讀不懂 DB revision 的檢查結果：$revision"
extra=", \"db_revision\": $(json_str "$db_rev"), \"head\": $(json_str "$head")"
case "$state" in
  same) extra="" ;;
  behind)
    # The checkout's path for docker -v: Git Bash's pwd -W spells it C:/…; elsewhere pwd.
    pwd_cmd=pwd
    is_windows && pwd_cmd="pwd -W"
    cat >&2 <<EOF
DB 落後 tag $tag：先備份、再用 $tag 的程式跑 init-db，然後以同一個 tag 重跑 deploy.sh。
在 master 管理 checkout 的 bash（Windows 是 Git Bash）依序執行（B 是備份目錄；完整步驟、時段與驗證見 docs/RELEASE.md「含 migration 的版本」）：
  export MSYS_NO_PATHCONV=1
  unset WEB_PORT API_PORT STOCK_ENV_FILE
  docker compose -p $project exec scheduler python -m worker.cli maintenance on --reason "$tag"
  docker compose -p $project exec scheduler python -m worker.cli maintenance status
  # running_jobs 要是 []；scheduler 是 #468 以前的 image 時上兩行改為：docker compose -p $project stop scheduler
  docker run --rm --network none -v $volume:/data:ro -v "\$B":/out -v "\$($pwd_cmd)/tools/ops/copy_db.py":/t/copy_db.py:ro $backend python /t/copy_db.py --src /data/stock.db --dest /out
  git -C "$checkout_native" fetch --quiet --no-tags origin "refs/tags/$tag:refs/tags/$tag"
  git -C "$checkout_native" -c advice.detachedHead=false checkout --quiet "refs/tags/$tag"
  (cd "$checkout_native" && STOCK_RELEASE_TAG=$tag docker compose -p $project run --rm --no-deps api python -m worker.cli init-db)
  # 以同一個 tag 重跑 deploy.sh：成功後它自己關掉手動開的維護模式（deploy.json 的 maintenance 是 turned_off）
EOF
    refuse_built "DB 的 revision 是 $db_rev，tag $tag 的 alembic head 是 $head：DB 落後，新 api 會拒絕啟動。先備份、再以 $tag 的程式跑 init-db（docs/RELEASE.md「含 migration 的版本」）"
    ;;
  ahead)
    refuse_built "DB 的 revision $db_rev 不在 tag $tag 的 revision 清單裡（head 是 $head）：DB 比這個 tag 新，例如部署回舊 tag，舊 api 會拒絕啟動。照 docs/RELEASE.md「版本回退」先換回升級前的備份"
    ;;
  missing) refuse_built "volume $volume 裡沒有 /data/stock.db：api 會拒絕啟動。先以 tag $tag 的程式跑 init-db，或放入 DB 副本，再部署" ;;
  *) refuse_built "volume $volume 裡 DB 的 alembic_version 不是恰好一列（$state：$db_rev）：api 會拒絕啟動" ;;
esac

if [ -n "$codex_home" ]; then
  compose run --rm --no-deps -T --entrypoint python scheduler -c '
import os, sys
from worker import agent_provider, news_llm
home = os.environ.get("CODEX_HOME", "")
sys.exit(0 if agent_provider.PROVIDER == "codex" and home == "/home/app/stock-codex"
         and any(row.split()[4] == home for row in open("/proc/self/mountinfo"))
         and news_llm.preflight()[0] else 1)
' </dev/null || refuse_built "scheduler 無法確認 Codex 專用掛載、寫入權限或 ChatGPT 登入"
fi

# The build took minutes: the window again, before the record and any container changes.
morning refuse_built

[ -n "$operator" ] || operator="$(git -C "$repo_root" config user.name)" || operator="${USERNAME:-${USER:-unknown}}"
deployed_at="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
record="$("$python" -X utf8 - "$tag" "$sha" "$backend" "$web" "$previous" "$deployed_at" \
  "$operator" "$project" "$checkout_native" "$cli_json" <<'PY'
import json, sys

tag, head, image, web, previous, deployed_at, operator, project, checkout, cli = sys.argv[1:]
sys.stdout.reconfigure(newline="\n")
record = {
    "tag": tag,
    "HEAD": head,
    "image": image,
    "web_image": web,
    "previous_image": previous or None,
    "deployed_at": deployed_at,
    "operator": operator,
    "project": project,
    "checkout": checkout,
    "cli_versions": json.loads(cli),
}
print(json.dumps(record, ensure_ascii=False, indent=2))
PY
)" || fail "組不出部署記錄"
# In a container of the new image: the volume is not on the host. The old watchdog cannot read
# it halfway (its lock is held); moved in whole.
printf '%s\n' "$record" | compose run --rm --no-deps -T --entrypoint sh scheduler -c \
  'mkdir -p /data/logs && cat >/data/logs/deploy.json.tmp && mv /data/logs/deploy.json.tmp /data/logs/deploy.json' >&2 \
  || fail "寫不了 volume 裡的 /data/logs/deploy.json；容器仍跑前一版"

# --force-recreate: the same tag built again (#1740) moves the tag to a new image even when all
# layers came from the cache (its provenance differs); compose leaves the web container, whose
# content is unchanged, on the old one, and the check below then finds no tag on it.
compose up -d --no-build --force-recreate --wait --wait-timeout "$wait_timeout" >&2 \
  || fail "docker compose up 失敗；部署記錄已是 $tag，看門狗會回報 scheduler 的 image 不符；修好後以同一個 tag 再跑"
running="$(compose ps --format '{{.Service}} {{.Image}}')" || fail "docker compose ps 失敗"
running="${running//$'\r'/}"
for expected in "api $backend" "scheduler $backend" "web $web"; do
  printf '%s\n' "$running" | grep -qxF "$expected" \
    || fail "${expected%% *} 跑的不是 ${expected#* }：$(printf '%s' "$running" | tr '\n' ';')"
done
check="$(compose exec -T scheduler python -X utf8 /app/tools/ops/watchdog_helper.py deploy-image \
  /data/logs/deploy.json </dev/null)" || fail "讀不回新 scheduler 的版本核對"
check="${check//$'\r'/}"
case "$check" in
  "deploy_image ok "*) ;;
  *) fail "新 scheduler 的版本核對不是 ok：$check" ;;
esac
# Maintenance mode turned on by hand for init-db (docs/RELEASE.md 含 migration 的版本 step 1)
# ends with the deploy, now that the new containers check out (#468 decision 6646032625); one a
# backfill or backtest holds (it beats) is left to it. Recorded in deploy.json as
# "maintenance": turned_off, none, kept_command_held, or failed (the deploy still stands; the
# watchdog reports a maintenance mode left on past 12 hours). Only its stdout is parsed: a warning
# on stderr (it goes to ours) does not turn a success into failed. Before the locks go, so the
# watchdog never reads the record halfway.
maintenance="$(compose exec -T scheduler python -X utf8 -m worker.cli maintenance off --only-manual \
  --reason "deployed $tag" </dev/null)" \
  && maintenance="$(printf '%s' "$maintenance" | "$python" -X utf8 -c \
    'import json, sys; print(json.loads(sys.stdin.read())["deploy_maintenance"])' 2>/dev/null)" \
  && [ -n "$maintenance" ] || maintenance=failed
record="$(printf '%s' "$record" | "$python" -X utf8 -c '
import json, sys
sys.stdout.reconfigure(newline="\n")
record = json.loads(sys.stdin.read())
record["maintenance"] = sys.argv[1]
print(json.dumps(record, ensure_ascii=False, indent=2))
' "$maintenance")" || fail "部署記錄補不進 maintenance=$maintenance"
printf '%s\n' "$record" | compose run --rm --no-deps -T --entrypoint sh scheduler -c \
  'cat >/data/logs/deploy.json.tmp && mv /data/logs/deploy.json.tmp /data/logs/deploy.json' >&2 \
  || fail "部署記錄補不進 maintenance=$maintenance（容器已是 $tag）"
if [ "$locks" = held ]; then
  # The old scheduler took its exec along when up replaced it; a scheduler up kept as it was
  # (the same image) still holds them until now.
  exec {lock_in}>&-
  wait "$lock_pid" 2>/dev/null
fi

# --- after the deploy checks out: the release images and the host sweep (#941) ------------
# Only <project>-backend and <project>-web: the tag just deployed and the one before it stay
# (prior's tag; when that is unknown or the same, the newest other one, as `docker images` lists
# the newest first), and so does any image a container uses (stopped ones included) and any tag
# named for a task (t<n>, task-<n>: close_task.sh and sweep.sh take those). Every other tag goes
# as repository:tag, never by id or with -f. Each outcome is a step; none fails the deploy.
release_steps=()
release_images() {
  local listing used repo t keep=" $tag " prior_tag="" ref
  case "$prior" in "$project-backend:"*) prior_tag="${prior#"$project-backend:"}" ;; esac
  [ -z "$prior_tag" ] || [ "$prior_tag" = "$tag" ] || keep+="$prior_tag "
  listing="$(dk images --format '{{.Repository}} {{.Tag}}')" \
    || { release_steps+=("release_images_skipped:images_unreadable"); return 0; }
  used="$(dk ps -a --no-trunc --format '{{.Image}}')" \
    || { release_steps+=("release_images_skipped:containers_unreadable"); return 0; }
  listing="${listing//$'\r'/}" used="${used//$'\r'/}"
  task_tag() { [[ "$1" =~ ^(t|task-)[0-9]+([-_.]|$) ]] || [ "$1" = '<none>' ]; }
  if [ "$keep" = " $tag " ]; then
    while read -r repo t; do
      [ "$repo" = "$project-backend" ] && [ "$t" != "$tag" ] && ! task_tag "$t" || continue
      keep+="$t "
      break
    done <<<"$listing"
  fi
  while read -r repo t; do
    [ "$repo" = "$project-backend" ] || [ "$repo" = "$project-web" ] || continue
    ! task_tag "$t" || continue
    [[ "$keep" == *" $t "* ]] && continue
    ref="$repo:$t"
    if printf '%s\n' "$used" | grep -qxF "$ref"; then
      release_steps+=("release_image_kept:in_use:$ref")
    elif dk rmi "$ref" >/dev/null; then
      release_steps+=("release_image_removed:$ref")
    else
      release_steps+=("release_image_failed:$ref")
    fi
  done <<<"$listing"
  for t in $keep; do release_steps+=("release_image_kept:$t"); done
}
release_images
# The host sweep runs as its own process: its JSON line goes into ours as "sweep", one that
# fails or prints no JSON is {"error": ...}. STOCK_SWEEP=off turns it off (the tests).
sweep='null'
if [ "${STOCK_SWEEP:-on}" != off ]; then
  rc=0
  out="$(bash "$script_dir/sweep.sh" --python "$python" </dev/null)" || rc=$?
  sweep="$(printf '%s\n' "$out" | tail -n 1 | "$python" -X utf8 -c '
import json, sys
print(json.dumps(json.loads(sys.stdin.read()), ensure_ascii=False))' 2>/dev/null)" \
    || sweep="{\"steps\": [], \"error\": $(json_str "sweep.sh 沒有印出 JSON（exit $rc）")}"
fi
release_json=""
for s in "${release_steps[@]+"${release_steps[@]}"}"; do release_json="$release_json${release_json:+, }$(json_str "$s")"; done
cleanup_json="\"release_images\": [$release_json], \"sweep\": $sweep"

commented=false
if [ "$comment" = 1 ]; then
  body="$(mktemp)"
  trap 'rm -f "$body"' EXIT
  before="無（scheduler 沒有在執行）"
  [ -n "$previous" ] && before="\`$previous\`"
  cat >"$body" <<EOF
部署：tag \`$tag\` 的 image 已以 \`docker compose up -d\` 啟動

- HEAD：\`$sha\`
- image：\`$backend\`（api、scheduler）、\`$web\`（web）；前一版 $before
- Claude Code：\`$claude_code_version\`（$claude_code_source）；Codex：\`$codex_version\`（$codex_source）（host＝跟主機；option＝部署時指定）
- compose project：\`$project\`；發佈 checkout：\`$checkout_native\`
- 操作者：$operator；時間：$deployed_at（UTC）
- 維護模式：\`$maintenance\`（turned_off＝手動開的已在部署後關掉；none＝沒開；kept_command_held＝回補或回測持有，不動；failed＝關不掉，看門狗 12 小時後提醒）

（\`tools/ops/deploy.sh\` 自動留言；部署記錄在 volume 的 \`/data/logs/deploy.json\`，看門狗以它核對 scheduler 跑的 image。）
EOF
  # comment.sh adds the coordinator mark: the event monitor queues it without waking the
  # coordinator, who ran this deploy (#711).
  if ! bash "$script_dir/comment.sh" 1 --body-file "$body" --python "$python" >/dev/null; then
    printf '{"deployed": true, "tag": %s, "HEAD": "%s", "image": %s, "cli_versions": %s, "commented": false, %s}\n' \
      "$(json_str "$tag")" "$sha" "$(json_str "$backend")" "$cli_json" "$cleanup_json"
    die "已部署 $tag（$sha），但 #1 留言失敗；請手動補記" 4
  fi
  commented=true
fi
printf '{"deployed": true, "tag": %s, "HEAD": "%s", "image": %s, "web_image": %s, "previous_image": %s, "cli_versions": %s, "locks": "%s", "maintenance": "%s", "commented": %s, %s}\n' \
  "$(json_str "$tag")" "$sha" "$(json_str "$backend")" "$(json_str "$web")" \
  "$([ -n "$previous" ] && json_str "$previous" || echo null)" "$cli_json" "$locks" "$maintenance" "$commented" "$cleanup_json"
exit 0
