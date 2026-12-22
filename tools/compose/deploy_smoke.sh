#!/usr/bin/env bash
# Rehearsal of tools/ops/deploy.sh with real Docker (#340); CI compose job, or by hand from the
# repo root (Git Bash on Windows too, where deploy.sh runs in production):
#
#   bash tools/compose/deploy_smoke.sh
#
# A throwaway origin holding this checkout's files as one commit with the tags t1 and t2, a
# release checkout cloned from it, a fake gh that reports every commit's CI as success, and
# --no-comment. The origin's scheduler runs on a quiet clock (tools/compose/smoke_clock.py,
# #1531): serve --now at a Monday 22:16, so no trigger fires during the smoke and takes a
# lock the steps below expect free or the test job's. Its own project (DEPLOY_SMOKE_PROJECT, default stock-lab-deploy-smoke) and
# ports (DEPLOY_SMOKE_WEB_PORT 18180, DEPLOY_SMOKE_API_PORT 18100), no env file; it never
# reads .env and never touches another project.
#
# 1. Deploy t1 with no scheduler running (no locks to take): every service runs its t1 image.
# 2. A job holds the daily lock in the scheduler: deploy t2 is refused (exit 1); the images,
#    containers, volumes and the volume's deploy.json are as before, and the job still runs
#    and holds the lock (a refused deploy leaves a running job alone, #430). The seed marks
#    the quiet clock's day's daily done, so serve starts no catch-up daily that would hold
#    the lock instead.
# 2b. The DB's alembic_version set behind, then ahead of t2's head: deploy t2 is refused (exit
#    1) after its build, the containers, volumes and deploy.json as before, every service on
#    t1, the DB revision as set (#456). Then back at the head.
# 3. Deploy t2: the locks are taken and let go, every service runs its t2 image, the record
#    names t2 and the t1 image before it, and the new scheduler's watchdog check is ok.
# 4. Deploy t2 again: every service runs the image the tag names after the new build.
#
# After each deploy the scheduler container's `claude --version` and `codex --version` and the
# record's cli_versions are the ones asked for (#1740). A CI runner has neither CLI to read, so
# the smoke names the defaults of backend/Dockerfile with deploy.sh's options; reading the
# host's is tested with fakes (backend/tests/test_deploy.py).
#
# At the end it removes the project's containers, network, volume and images, and the
# throwaway directory. So the project must be a test one (tools/compose/test_project.sh):
# stock-lab or STOCK_COMPOSE_PROJECT, or a name without t<n>/task-<n>/smoke, exits 2 first.
# deploy.sh gets the ports and the missing env file as options: it drops inherited ones.
set -euo pipefail

repo="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
project="${DEPLOY_SMOKE_PROJECT:-stock-lab-deploy-smoke}"
. "$repo/tools/compose/test_project.sh"
refuse_unless_test_project "$project"
export WEB_PORT="${DEPLOY_SMOKE_WEB_PORT:-18180}" API_PORT="${DEPLOY_SMOKE_API_PORT:-18100}"
work="$(mktemp -d)"
# No env file: a path that does not exist (docker-compose.yml, required: false).
export STOCK_ENV_FILE="$work/no-env-file"
# Container paths (/data, /tmp) reach docker as written; only docker's, as git in deploy.sh
# needs Git Bash's conversion.
docker() { MSYS_NO_PATHCONV=1 command docker "$@"; }
unset COMPOSE_FILE COMPOSE_PROFILES COMPOSE_PROJECT_NAME
python="${STOCK_PYTHON:-$(command -v python3 || command -v python)}"
release="$work/release"
native() { if command -v cygpath > /dev/null; then cygpath -m "$1"; else printf '%s' "$1"; fi; }
compose() { docker compose -p "$project" -f "$(native "$release")/docker-compose.yml" "$@"; }

cleanup() {
    STOCK_RELEASE_TAG=t1 compose down --volumes --remove-orphans > /dev/null 2>&1 || true
    for ref in backend:seed backend:t1 backend:t2 web:t1 web:t2; do
        docker image rm "$project-$ref" > /dev/null 2>&1 || true
    done
    rm -rf -- "$work"
}
trap cleanup EXIT

fail() {
    echo "FAIL: $*" >&2
    exit 1
}

# The origin: this checkout's tracked files as they are in the working tree (a shallow CI
# checkout cannot be pushed), the scheduler's command on the quiet clock, committed once and
# tagged twice.
git_q() { git -c user.name=deploy-smoke -c user.email=deploy-smoke@example.com -c init.defaultBranch=main "$@"; }
mkdir -p "$work/src" "$work/bin"
git -C "$repo" ls-files -z | tar -C "$repo" --null -T - -cf - | tar -xf - -C "$work/src"
# On the real clock the scheduler's triggers fired during the smoke: the 21:30 daily held
# the daily lock before step 2's test job could, news on an even hour and the watchdog at :15
# and :45 held theirs as a deploy asked for them (#1531). serve --now starts its clock at a
# moment no trigger fires near (backend/tests/test_deploy_smoke_clock.py).
"$python" "$repo/tools/compose/smoke_clock.py" rewrite "$work/src/docker-compose.yml" \
    || fail "could not put the scheduler on the quiet clock"
quiet_day="$("$python" "$repo/tools/compose/smoke_clock.py" day | tr -d '\r')"
# deploy.sh's own clock for its morning window (#1618): the same quiet moment, never inside it
# (backend/tests/test_deploy_window.py).
quiet_now="$("$python" "$repo/tools/compose/smoke_clock.py" now | tr -d '\r')"
[ -n "$quiet_now" ] || fail "smoke_clock.py now printed no quiet clock"
git_q -C "$work/src" init --quiet
git_q -C "$work/src" add -A
git_q -C "$work/src" commit --quiet -m "deploy smoke"
git_q -C "$work/src" tag t1
git_q -C "$work/src" tag -a t2 -m t2
git_q clone --quiet --bare "$work/src" "$work/origin.git"
git_q clone --quiet --no-tags "$work/origin.git" "$release"
sha="$(git -C "$work/src" rev-parse HEAD)"

cat > "$work/bin/gh" << 'EOF'
#!/usr/bin/env bash
# gh run list --commit <sha> ...: one green CI run of that commit.
while [ $# -gt 0 ]; do
  [ "$1" = --commit ] && { printf '[{"databaseId": 1, "headSha": "%s", "status": "completed", "conclusion": "success"}]\n' "$2"; exit 0; }
  shift
done
echo "deploy smoke: unexpected gh call" >&2
exit 1
EOF
chmod +x "$work/bin/gh"

# dockerfile_arg NAME: the default of ARG NAME in the Dockerfile the smoke deploys.
dockerfile_arg() { sed -n "s/^ARG $1=//p" "$work/src/backend/Dockerfile" | tr -d '\r'; }
claude_code="$(dockerfile_arg CLAUDE_CODE_VERSION)" codex="$(dockerfile_arg CODEX_VERSION)"
[ -n "$claude_code" ] && [ -n "$codex" ] || fail "backend/Dockerfile names no default CLI versions"

# PATH takes /c/... in Git Bash, never C:/... (mktemp's form when TMPDIR is one).
bin="$work/bin"
command -v cygpath > /dev/null && bin="$(cygpath -u "$bin")"
deploy() {
    PATH="$bin:$PATH" STOCK_PYTHON="$python" DEPLOY_NOW="$quiet_now" bash "$repo/tools/ops/deploy.sh" "$1" \
        --checkout "$release" --project "$project" --operator deploy-smoke --no-comment \
        --web-port "$WEB_PORT" --api-port "$API_PORT" --env-file "$STOCK_ENV_FILE" \
        --claude-code-version "$claude_code" --codex-version "$codex"
}

# images: the project's image tags; state: what a refused deploy must leave as it was;
# containers: the same but the images (a deploy refused after its build keeps the new ones).
images() { docker image ls --format '{{.Repository}}:{{.Tag}} {{.ID}}' | grep "^$project-" | sort; }
containers() {
    docker ps -a --filter "label=com.docker.compose.project=$project" --format '{{.Names}} {{.ID}} {{.Image}} {{.State}}' | sort
    docker volume ls -q --filter "label=com.docker.compose.project=$project" | sort
    STOCK_RELEASE_TAG=t1 compose exec -T scheduler cat /data/logs/deploy.json
}
state() {
    images
    containers
}

expect_images() {
    local tag="$1" running
    running="$(STOCK_RELEASE_TAG="$tag" compose ps --format '{{.Service}} {{.Image}} {{.State}}' | sort)"
    echo "$running"
    [ "$running" = "$(printf 'api %s running\nscheduler %s running\nweb %s running' \
        "$project-backend:$tag" "$project-backend:$tag" "$project-web:$tag")" ] \
        || fail "the services do not all run their $tag images"
}

# expect_clis TAG: the CLIs in the scheduler container and the record are the ones asked for.
expect_clis() {
    local got want
    got="$(STOCK_RELEASE_TAG="$1" compose exec -T scheduler sh -c 'claude --version; codex --version' < /dev/null | tr -d '\r')"
    want="$(printf '%s (Claude Code)\ncodex-cli %s' "$claude_code" "$codex")"
    echo "$got"
    [ "$got" = "$want" ] || fail "the scheduler's CLIs are not Claude Code $claude_code and Codex $codex"
    STOCK_RELEASE_TAG="$1" compose exec -T scheduler cat /data/logs/deploy.json < /dev/null | "$python" -c '
import json, sys
want = {n: {"version": v, "source": "option"} for n, v in zip(("claude_code", "codex"), sys.argv[1:])}
got = json.load(sys.stdin)["cli_versions"]
assert got == want, got' "$claude_code" "$codex" || fail "the record does not name the CLI versions"
}

echo "== seed: the verify fixture database in the project's stock-data volume, the quiet day's daily done"
# serve runs a daily as it starts on a weekday past 21:30 when the day's has not completed
# (worker/serve.py missed_daily); that daily would hold the daily lock of step 2 (#430). The
# quiet clock is a Monday 22:16 (smoke_clock.py), so a success row of its day keeps it from
# starting. No trigger fires within 25 minutes of each scheduler's start (#1531): a smoke
# that took longer could still meet one, and fails then, saying so (step 2's checks, or a
# deploy refused for 排程執行中).
STOCK_RELEASE_TAG=seed compose run --rm --no-deps --build -e STOCK_SEED_FIXTURE=1 api python -X utf8 -c '
import sqlite3, sys
from datetime import datetime, timezone

day = sys.argv[1]
stamp = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(sep=" ")
with sqlite3.connect("/data/stock.db") as conn:
    conn.execute(
        "INSERT INTO schedule_runs (job, target_date, trigger, status, started_at, finished_at,"
        " records, summary_json) VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
        ("daily", day, "manual", "success", stamp, stamp, "{}"),
    )
print("daily done:", day)
' "$quiet_day"

echo "== 1. deploy t1, no scheduler running"
deploy t1 | tee "$work/t1.json"
grep -q '"deployed": true' "$work/t1.json" || fail "t1 not deployed"
grep -q '"locks": "none"' "$work/t1.json" || fail "t1 took locks without a scheduler"
STOCK_RELEASE_TAG=t1 compose ps
expect_images t1
expect_clis t1

echo "== 2. a job holds the daily lock: deploy t2 is refused and changes nothing"
scheduler="$(STOCK_RELEASE_TAG=t1 compose ps -q scheduler)"
# lock_code: the exit of taking the daily lock in the scheduler; 75 while another holds it.
lock_code() {
    local code=0
    docker exec "$scheduler" python -m worker.job lock /data/locks/daily.lock -- true 2> /dev/null || code=$?
    echo "$code"
}
# processes: pid, parent pid and command line of each process in the scheduler, from /proc
# (procps is not one of backend/Dockerfile's packages, #441 review).
processes() {
    docker exec "$scheduler" sh -c 'echo "PID PPID COMMAND"
        for d in /proc/[0-9]*; do
            c="$(tr "\0" " " < "$d/cmdline" 2> /dev/null)" && [ -n "$c" ] || continue
            echo "${d#/proc/} $(sed -n "s/^PPid:[[:space:]]*//p" "$d/status" 2> /dev/null) $c"
        done'
}
# The test job writes the pid of its lock process only once it holds the lock: the command
# runs under it, so a lock taken by another process leaves no pid file (#430).
docker exec "$scheduler" rm -f /tmp/holder.pid
docker exec -d "$scheduler" python -m worker.job lock /data/locks/daily.lock -- \
    sh -c 'echo "$PPID" > /tmp/holder.pid; exec sleep 600'
holder=""
for _ in $(seq 30); do
    holder="$(docker exec "$scheduler" cat /tmp/holder.pid 2> /dev/null | tr -d '\r')" || holder=""
    [ -n "$holder" ] && break
    sleep 1
done
[ -n "$holder" ] || fail "the test job did not take the daily lock (lock exit $(lock_code)); the scheduler's processes:
$(processes)"
# holding: the test job's lock process is still there and the daily lock still held.
holding() {
    docker exec "$scheduler" sh -c 'tr "\0" " " < "/proc/$1/cmdline"' _ "$holder" 2> /dev/null \
        | grep -q 'worker.job lock /data/locks/daily.lock' \
        || fail "the test job (pid $holder) that held the daily lock is gone $1; the scheduler's processes:
$(processes)"
    local code
    code="$(lock_code)"
    [ "$code" = 75 ] || fail "the daily lock is not held $1 (lock exit $code, want 75)"
}
holding "before the deploy"
echo "ok the test job (pid $holder) holds the daily lock"
before="$(state)"
set +e
deploy t2 > "$work/t2-refused.json"
code=$?
set -e
cat "$work/t2-refused.json"
[ "$code" = 1 ] || fail "deploy t2 with the daily lock held: exit $code, want 1"
grep -q '排程執行中' "$work/t2-refused.json" || fail "refused for another reason"
holding "after the refused deploy"
echo "ok the test job (pid $holder) still holds the daily lock"
after="$(state)"
[ "$before" = "$after" ] || fail "a refused deploy changed something: $(diff <(echo "$before") <(echo "$after"))"
echo "ok unchanged:"
echo "$after"
docker exec "$scheduler" sh -c 'kill "$1"' _ "$holder" || fail "could not end the test job (pid $holder)"
for _ in $(seq 30); do
    code="$(lock_code)"
    [ "$code" = 0 ] && break
    sleep 1
done
[ "$code" = 0 ] || fail "the daily lock is still held after the test job ended (lock exit $code)"
echo "ok the test job ended and let go of the daily lock"

echo "== 2b. the DB behind, then ahead of t2's alembic head: deploy t2 is refused, no container changes (#456)"
# The seeded DB is at the head; the api of t1 writes the revision (it read it only at start).
revision() {
    STOCK_RELEASE_TAG=t1 compose exec -T api python -X utf8 -c '
import sqlite3, sys
from app.migration_revisions import REVISIONS
with sqlite3.connect("/data/stock.db") as conn:
    if len(sys.argv) > 1:
        conn.execute("UPDATE alembic_version SET version_num = ?", (sys.argv[1],))
    print(conn.execute("SELECT version_num FROM alembic_version").fetchone()[0], REVISIONS[-2], REVISIONS[-1])
' "$@" | tr -d '\r'
}
read -r current behind head <<< "$(revision)"
[ "$current" = "$head" ] || fail "the seeded DB is at $current, not the head $head"
for rev in "$behind" 0099_from_a_later_tag; do
    revision "$rev" > /dev/null
    before="$(containers)"
    set +e
    deploy t2 > "$work/t2-revision.json"
    code=$?
    set -e
    cat "$work/t2-revision.json"
    [ "$code" = 1 ] || fail "deploy t2 with the DB at $rev: exit $code, want 1"
    grep -q "\"db_revision\": \"$rev\", \"head\": \"$head\"" "$work/t2-revision.json" \
        || fail "refused for another reason with the DB at $rev"
    after="$(containers)"
    [ "$before" = "$after" ] || fail "a deploy refused for the DB revision changed a container: $(diff <(echo "$before") <(echo "$after"))"
    expect_images t1
    [ "$(revision | cut -d' ' -f1)" = "$rev" ] || fail "the refused deploy wrote the DB revision"
    echo "ok the DB at $rev: refused, the containers still run t1"
done
revision "$head" > /dev/null

echo "== 3. deploy t2"
deploy t2 | tee "$work/t2.json"
grep -q '"deployed": true' "$work/t2.json" || fail "t2 not deployed"
grep -q '"locks": "held"' "$work/t2.json" || fail "t2 took no locks with a scheduler running"
grep -q "\"previous_image\": \"$project-backend:t1\"" "$work/t2.json" || fail "t2 does not name t1 before it"
STOCK_RELEASE_TAG=t2 compose ps
expect_images t2
expect_clis t2
record="$(STOCK_RELEASE_TAG=t2 compose exec -T scheduler cat /data/logs/deploy.json)"
echo "$record"
"$python" -c 'import json, sys; r = json.loads(sys.argv[1]); assert (r["tag"], r["HEAD"], r["image"], r["previous_image"]) == ("t2", sys.argv[2], sys.argv[3] + "-backend:t2", sys.argv[3] + "-backend:t1"), r' \
    "$record" "$sha" "$project" || fail "the record is not t2's"
STOCK_RELEASE_TAG=t2 compose exec -T scheduler bash /app/tools/ops/watchdog.sh --dry-run --data-dir /data 2> /dev/null | grep 'invariant deploy_image' | tee "$work/watchdog.txt"
grep -q '^invariant deploy_image ok ' "$work/watchdog.txt" || fail "the scheduler's watchdog does not find its image recorded"
docker exec "$(STOCK_RELEASE_TAG=t2 compose ps -q scheduler)" python -m worker.job lock /data/locks/daily.lock -- true \
    || fail "the daily lock is still held after the deploy"
echo "ok the locks are free"

# As after an update of the host's CLIs (#1740). The versions are the same here, so the build is
# all cache: the case where compose, not told to recreate, leaves a container on the old image.
echo "== 4. deploy t2 again"
deploy t2 | tee "$work/t2-again.json"
grep -q '"deployed": true' "$work/t2-again.json" || fail "t2 not deployed again"
expect_images t2
expect_clis t2

echo "deploy smoke passed"
