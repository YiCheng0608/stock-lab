"""tools/ops/deploy.sh with a fake gh, a fake docker and a recording git (#314, #340).

Each test builds an "origin" repository and a clone of it, the release checkout, under
tmp_path, with tags on origin, and copies deploy.sh and its helpers into a sandbox. A bin
directory in front of PATH holds a fake ``gh`` that answers ``run list`` from a JSON file
the test writes, a fake ``docker`` that keeps the images, the running containers and the
volume's deploy.json as files and records every call, and a ``git`` that records every call
before running the real git, so the tests can assert that nothing is pulled and that a
refused deploy changes no image, container or volume. HOME is under tmp_path; nothing
touches GitHub, Docker, the real checkout or the real data. The lock the deploy takes in the
scheduler container is worker.job's own (the Linux test at the end).
"""

from __future__ import annotations

import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

import worker.job as job
from app.migration_revisions import REVISIONS

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = (
    "deploy.sh",
    # #1433: the workflow settings coordinator_lib.sh and coordinator_json.py read
    "workflow.json",
    "workflow_config.sh",
    "workflow_config.py",
    "coordinator_lib.sh",
    "coordinator_json.py",
    "db_revision.py",
    # #1618: the morning window, on the host and piped into the lock holder
    "morning_window.py",
    # #1740: the host's Claude Code and Codex versions
    "cli_versions.py",
    "comment.sh",
    # #834, #1465: comment.sh runs the outbound checks (outbound.py) on the body first
    "outbound.py",
    "quote_guard.py",
    "quote_patterns.json",
)
PROJECT = "stock-lab"
# #1618: the harness's clock, a Wednesday (a trading day: the volume's DB lists no closure)
# past the morning window; the window's tests set their own.
OUTSIDE_WINDOW = "2026-12-16T10:00:00+08:00"
# #1740: what the harness's host CLIs print, as deploy.sh records it.
HOST_CLIS = {
    "claude_code": {"version": "9.1.354", "source": "host"},
    "codex": {"version": "9.179.0", "source": "host"},
}
# docker-compose.yml before and after #340: only the second tags the images.
COMPOSE_BEFORE = "x-backend: &backend\n  image: ${COMPOSE_PROJECT_NAME}-backend\n"
COMPOSE = (
    "x-backend: &backend\n"
    "  image: ${COMPOSE_PROJECT_NAME}-backend:${STOCK_RELEASE_TAG:-latest}\n"
)


def _bash() -> str | None:
    if os.name == "nt":
        git_bash = (
            Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
            / "Git"
            / "bin"
            / "bash.exe"
        )
        return str(git_bash) if git_bash.exists() else None
    return shutil.which("bash")


def _bash_path(path: Path) -> str:
    """PATH entry form inside bash: /c/x/y for C:\\x\\y on Windows."""
    if os.name == "nt" and path.drive:
        return "/" + path.drive[0].lower() + path.as_posix()[2:]
    return path.as_posix()


BASH = _bash()
REAL_GIT = shutil.which("git")
pytestmark = pytest.mark.skipif(
    BASH is None or REAL_GIT is None, reason="bash and git are required"
)

FAKE_GH = r"""#!/usr/bin/env bash
d="$FAKE_DIR"
printf '%s\n' "$*" >>"$d/gh_calls.log"
case "$1 $2" in
  "run list") cat "$d/gh_run_list.json" 2>/dev/null || echo '[]' ;;
  "api repos/YiCheng0608/stock-lab/issues/"*/comments)
    # comment.sh (#711): the request on stdin; comment.md is the body without the mark.
    cat >"$d/comment.json"
    [ -f "$d/gh_comment_fails" ] && exit 1
    "$FAKE_PYTHON" -X utf8 -c '
import json, sys
body = json.load(open(sys.argv[1], encoding="utf-8"))["body"]
mark = "\n\n<!-- stock-lab:coordinator -->"
assert body.endswith(mark), body
open(sys.argv[2], "w", encoding="utf-8", newline="\n").write(body[: -len(mark)] + "\n")
' "$d/comment.json" "$d/comment.md" || exit 1
    echo '{"html_url": "https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-1"}' ;;
esac
exit 0
"""

# claude and codex (#1740): `--version` prints <fake>/<name>_version; <name>_fails makes it
# exit 1. Any other call fails, so no test can start a real session.
FAKE_CLI = r"""#!/usr/bin/env bash
name="$(basename "$0")"
printf '%s\n' "$*" >>"$FAKE_DIR/${name}_calls.log"
[ "$*" = --version ] && [ ! -f "$FAKE_DIR/${name}_fails" ] || exit 1
cat "$FAKE_DIR/${name}_version"
"""

FAKE_GIT = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >>"$FAKE_DIR/git_calls.log"
exec "$REAL_GIT" "$@"
"""

# The fake docker's state, under $FAKE_DIR/docker: images (one ref per line), running (the tag
# the project's containers run), containers (`docker ps` lines: id, service, oneoff label; none without
# the file), volume/deploy.json, volume/stock.db (a real SQLite file: `docker run` of the DB
# revision check runs the piped db_revision.py on it), no_volume (volume inspect fails), locks_held (a job holds a lock: the lock exec exits 75),
# old_image (the holder's worker.job knows no --keep-stdin: exit 2), lock_hangs (the holder
# never answers). Every call goes to docker_calls.log, the lock holder's end too ("lock
# released"), so the order of the steps can be read back. on_lock, when it exists, runs as the
# lock is taken. build/run/up/readback_fails make that step fail; readback holds what the new
# scheduler's check prints.
FAKE_DOCKER = r"""#!/usr/bin/env bash
d="$FAKE_DIR/docker"
log="$FAKE_DIR/docker_calls.log"
printf '%s\n' "$*" >>"$log"
running() { cat "$d/running" 2>/dev/null; }
if [ "$1" = compose ]; then
  shift
  while [ $# -gt 0 ]; do case "$1" in -p | -f) shift 2 ;; *) break ;; esac; done
  sub="$1"
  shift
  case "$sub" in
    version) exit 0 ;;
    build)
      printf 'build project=%s tag=%s head=%s web=%s api=%s env_file=%s monitor=%s coordination=%s\n' \
        "$COMPOSE_PROJECT_NAME" "$STOCK_RELEASE_TAG" "$STOCK_GIT_HEAD" "${WEB_PORT-}" \
        "${API_PORT-}" "${STOCK_ENV_FILE-}" "${STOCK_MONITOR-}" "${STOCK_COORDINATION_DIR-}" >>"$log"
      [ -f "$d/build_fails" ] && exit 1
      # Newest first, as `docker images` lists them (#941).
      { printf '%s\n' "$COMPOSE_PROJECT_NAME-backend:$STOCK_RELEASE_TAG" \
          "$COMPOSE_PROJECT_NAME-web:$STOCK_RELEASE_TAG"; cat "$d/images" 2>/dev/null; } >"$d/images.new"
      mv "$d/images.new" "$d/images"
      exit 0 ;;
    run)
      if [[ "$*" == *"--entrypoint python scheduler"* ]]; then
        [ ! -f "$d/login_fails" ]
        exit $?
      fi
      [ -f "$d/run_fails" ] && exit 1
      mkdir -p "$d/volume"
      cat >"$d/volume/deploy.json"
      exit 0 ;;
    up)
      [ -f "$d/up_fails" ] && exit 1
      printf '%s\n' "$STOCK_RELEASE_TAG" >"$d/running"
      printf 'c0ffee5c4ed01e7 scheduler False\nfeedface0001 api False\n' >"$d/containers"
      exit 0 ;;
    ps)
      t="$(running)"
      printf 'api %s\nscheduler %s\nweb %s\n' "$COMPOSE_PROJECT_NAME-backend:$t" \
        "$COMPOSE_PROJECT_NAME-backend:$t" "$COMPOSE_PROJECT_NAME-web:$t"
      exit 0 ;;
    exec)
      # #468: `maintenance off --only-manual` in the new scheduler. volume/maintenance holds
      # manual or command (who turned it on); maintenance_fails makes the call fail.
      case "$*" in
        *"worker.cli maintenance off --only-manual"*)
          [ -f "$d/maintenance_fails" ] && { echo boom >&2; exit 1; }
          case "$(cat "$d/volume/maintenance" 2>/dev/null)" in
            manual) rm -f "$d/volume/maintenance"; echo '{"deploy_maintenance": "turned_off"}' ;;
            command) echo '{"deploy_maintenance": "kept_command_held"}' ;;
            *) echo '{"deploy_maintenance": "none"}' ;;
          esac
          exit 0 ;;
      esac
      [ -f "$d/readback_fails" ] && exit 1
      cat "$d/readback" 2>/dev/null || echo "deploy_image ok image=fake"
      exit 0 ;;
  esac
  exit 0
fi
case "$1" in
  # #941: `ps -a --format {{.Image}}` lists the images containers use: what runs, and the
  # lines of used (stopped containers).
  ps)
    case "$*" in
      *"{{.Image}}"*)
        t="$(running)"
        [ -z "$t" ] || printf '%s\n' "stock-lab-backend:$t" "stock-lab-web:$t"
        cat "$d/used" 2>/dev/null ;;
      *) cat "$d/containers" 2>/dev/null ;;
    esac
    exit 0 ;;
  inspect) echo "stock-lab-backend:$(running)"; exit 0 ;;
  # #941: `images --format` lists the images file as "REPOSITORY TAG" (newest first: the
  # file's order); rmi REF drops the line, and fails for one in rmi_fails or not there.
  images)
    sed 's/\(.*\):\([^:]*\)$/\1 \2/' "$d/images" 2>/dev/null; exit 0 ;;
  rmi)
    grep -qxF "$2" "$d/rmi_fails" 2>/dev/null && { echo "conflict: $2" >&2; exit 1; }
    grep -qxF "$2" "$d/images" || exit 1
    grep -vxF "$2" "$d/images" >"$d/images.tmp"; mv "$d/images.tmp" "$d/images"
    exit 0 ;;
  volume)
    # volume inspect: the project's data volume exists unless no_volume does.
    [ "$2" = inspect ] && [ ! -f "$d/no_volume" ] && exit 0
    exit 1 ;;
  run)
    # The DB revision check (#456): the script on stdin runs on this Python against the
    # volume's stock.db, with the repo's backend as the image's code.
    script="$FAKE_DIR/db_revision_stdin.py"
    cat >"$script"
    PYTHONPATH="$FAKE_BACKEND" exec "$FAKE_PYTHON" -X utf8 "$script" "$d/volume/stock.db" ;;
  image)
    shift 2
    for ref in "$@"; do grep -qxF "$ref" "$d/images" 2>/dev/null || exit 1; done
    exit 0 ;;
  exec)
    # #1618: the morning window's calendar, piped to `python - calendar <day> /data/stock.db`
    # in the lock holder: run on this Python against the volume's stock.db (calendar_fails:
    # the exec fails; calendar_hangs: it never answers).
    if [ "$8" = calendar ]; then
      [ -f "$d/calendar_fails" ] && exit 1
      [ -f "$d/calendar_hangs" ] && exec sleep 60
      script="$FAKE_DIR/calendar_stdin.py"
      cat >"$script"
      PYTHONPATH="$FAKE_BACKEND" exec "$FAKE_PYTHON" -X utf8 "$script" calendar "$9" "$d/volume/stock.db"
    fi
    [ -f "$d/on_lock" ] && bash "$d/on_lock"
    # locks_held: empty, any lock is held; else the name of the one held (#1643), which
    # refuses only when this exec takes it.
    if [ -f "$d/locks_held" ]; then
      held="$(cat "$d/locks_held")"
      held="${held:-daily}"
      case " $* " in
        *" /data/locks/$held.lock "*) echo "locked: /data/locks/$held.lock" >&2; exit 75 ;;
      esac
    fi
    if [ -f "$d/old_image" ]; then echo "error: unrecognized arguments: --keep-stdin" >&2; exit 2; fi
    [ -f "$d/lock_hangs" ] && exec sleep 60
    echo held
    cat >/dev/null
    echo "lock released" >>"$log"
    exit 0 ;;
esac
exit 0
"""


def git(cwd: Path, *args: str) -> str:
    completed = subprocess.run(
        [
            REAL_GIT,
            "-c",
            "user.name=test",
            "-c",
            "user.email=test@example.com",
            "-c",
            "init.defaultBranch=master",
            *args,
        ],
        cwd=cwd,
        capture_output=True,
        text=True,
        check=True,
    )
    return completed.stdout.strip()


class Harness:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.bin = root / "bin"
        self.fake = root / "fake"
        self.docker = self.fake / "docker"
        self.home = root / "home"
        self.sandbox = root / "sandbox"
        self.origin = root / "origin"
        self.checkout = root / "release"
        for directory in (self.bin, self.docker, self.home, self.origin):
            directory.mkdir(parents=True)
        ops = self.sandbox / "tools" / "ops"
        ops.mkdir(parents=True)
        for name in SCRIPTS:
            shutil.copyfile(ROOT / "tools" / "ops" / name, ops / name)
        self.script = ops / "deploy.sh"
        for name, body in (
            ("gh", FAKE_GH),
            ("git", FAKE_GIT),
            ("docker", FAKE_DOCKER),
            ("claude", FAKE_CLI),
            ("codex", FAKE_CLI),
        ):
            path = self.bin / name
            path.write_text(body, encoding="utf-8", newline="\n")
            path.chmod(0o755)
        self.host_cli(claude="9.1.354 (Claude Code)", codex="codex-cli 9.179.0")

        # origin: v0 predates #340 (its compose file tags no image), v1 is a lightweight tag
        # on the next commit, v2 an annotated tag on the one after.
        self.commit({"README.md": "v0\n", "docker-compose.yml": COMPOSE_BEFORE})
        git(self.origin, "tag", "v0")
        self.commit({"README.md": "v1\n", "docker-compose.yml": COMPOSE})
        git(self.origin, "tag", "v1")
        self.commit({"README.md": "v2\n"})
        git(self.origin, "tag", "-a", "v2", "-m", "v2")
        self.sha = {
            t: git(self.origin, "rev-parse", f"{t}^{{commit}}")
            for t in ("v0", "v1", "v2")
        }
        git(
            self.root,
            "clone",
            "--quiet",
            "--no-tags",
            str(self.origin),
            str(self.checkout),
        )
        git(self.checkout, "checkout", "--quiet", "--detach", self.sha["v0"])
        self.ci("success")
        # The project runs v0 with its scheduler, as after an earlier deploy.
        self.images(f"{PROJECT}-backend:v0", f"{PROJECT}-web:v0")
        (self.docker / "running").write_text("v0\n", encoding="utf-8")
        self.containers("c0ffee5c4ed01e7 scheduler False", "feedface0001 api False")
        # The volume's DB is at the head of the code the images are built from.
        self.db_revision(REVISIONS[-1])

    def host_cli(self, **printed: str) -> None:
        """What the host's claude and codex print for --version (#1740)."""
        for name, text in printed.items():
            (self.fake / f"{name}_version").write_text(f"{text}\n", encoding="utf-8")

    def built_with(self) -> list[tuple[str, str]]:
        """(Claude Code, Codex) of each `compose build`, from its build arguments."""
        out = []
        for call in self.calls("docker"):
            words = call.split()
            if words[0] != "compose" or "build" not in words:
                continue
            args = dict(
                words[n + 1].split("=", 1)
                for n, word in enumerate(words)
                if word == "--build-arg"
            )
            out.append((args["CLAUDE_CODE_VERSION"], args["CODEX_VERSION"]))
        return out

    def db_revision(self, *versions: str, table: bool = True) -> None:
        """The volume's stock.db with these alembic_version rows (none: no table)."""
        path = self.docker / "volume" / "stock.db"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)
        with closing(sqlite3.connect(path)) as connection:
            connection.execute("CREATE TABLE other (x)")
            if table:
                connection.execute("CREATE TABLE alembic_version (version_num TEXT)")
                connection.executemany(
                    "INSERT INTO alembic_version VALUES (?)", [(v,) for v in versions]
                )
            connection.commit()

    def db_versions(self) -> list[str]:
        path = self.docker / "volume" / "stock.db"
        with closing(
            sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True)
        ) as connection:
            return [r[0] for r in connection.execute("SELECT * FROM alembic_version")]

    def commit(self, files: dict[str, str]) -> None:
        for name, text in files.items():
            path = self.origin / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
        if not (self.origin / ".git").exists():
            git(self.origin, "init", "--quiet")
        git(self.origin, "add", "-A")
        git(self.origin, "commit", "--quiet", "-m", "commit")

    def ci(self, *conclusions: str, status: str = "completed") -> None:
        """CI runs of every tagged commit, newest (highest run id) first."""
        runs = [
            {
                "databaseId": 1000 - n,
                "headSha": sha,
                "status": status,
                "conclusion": conclusion,
            }
            for n, conclusion in enumerate(conclusions)
            for sha in self.sha.values()
        ]
        (self.fake / "gh_run_list.json").write_text(json.dumps(runs), encoding="utf-8")

    def containers(self, *lines: str) -> None:
        """The project's running containers: `<id> <service> <com.docker.compose.oneoff>`."""
        (self.docker / "containers").write_text(
            "".join(f"{line}\n" for line in lines), encoding="utf-8"
        )

    def images(self, *refs: str) -> None:
        (self.docker / "images").write_text(
            "".join(f"{ref}\n" for ref in refs), encoding="utf-8"
        )

    def calls(self, name: str) -> list[str]:
        path = self.fake / f"{name}_calls.log"
        return path.read_text(encoding="utf-8").splitlines() if path.exists() else []

    def head(self) -> str:
        return git(self.checkout, "rev-parse", "HEAD")

    def docker_state(self) -> dict[str, str | None]:
        """The images, what runs and the volume's record, as the fake docker keeps them."""
        state = {}
        for name in ("images", "running", "containers", "volume/deploy.json"):
            path = self.docker / name
            state[name] = path.read_text(encoding="utf-8") if path.exists() else None
        return state

    def state(self) -> tuple:
        """What a refused deploy must leave as it was."""
        return (
            self.head(),
            git(self.checkout, "status", "--porcelain"),
            git(self.checkout, "tag", "--list"),
            self.docker_state(),
        )

    def mutations(self) -> list[str]:
        """docker calls that change an image, a container or a volume."""
        changing = (
            "build",
            "run",
            "up",
            "down",
            "create",
            "rm",
            "rmi",
            "tag",
            "volume",
        )
        return [
            call
            for call in self.calls("docker")
            if set(call.split()) & set(changing)
            and not call.startswith(("ps ", "volume inspect "))
            and not self.is_revision_check(call)
        ]

    @staticmethod
    def is_revision_check(call: str) -> bool:
        """The DB revision check's `docker run` (#456): read-only volume, no network."""
        return call.startswith("run --rm -i --network none -v ") and (
            "_stock-data:/data:ro --entrypoint python " in call
        )

    @property
    def record(self) -> dict | None:
        path = self.docker / "volume" / "deploy.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def calendar(self, *rows: tuple[str, str]) -> None:
        """trading_calendar_days in the volume's stock.db: (date, kind) rows of TWSE."""
        path = self.docker / "volume" / "stock.db"
        with closing(sqlite3.connect(path)) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS trading_calendar_days (id INTEGER PRIMARY KEY, "
                "exchange TEXT, calendar_date DATE, year INTEGER, kind TEXT, name TEXT, "
                "description TEXT, source TEXT, collected_at DATETIME, "
                "raw_payload_id INTEGER)"
            )
            connection.executemany(
                "INSERT INTO trading_calendar_days (exchange, calendar_date, year, kind, "
                "name, description, source, collected_at, raw_payload_id) VALUES ('TWSE', "
                "?, 2026, ?, 'x', '', 'twse_holiday_schedule', '2026-01-01 00:00:00', 1)",
                rows,
            )
            connection.commit()

    def deploy(
        self, tag: str, *args: str, extra_env: dict[str, str | None] | None = None
    ) -> SimpleNamespace:
        env = {
            k: v
            for k, v in os.environ.items()
            if not k.startswith(("STOCK_", "DEPLOY_", "GIT_", "COMPOSE_"))
        }
        env.update(
            PATH=str(self.bin) + os.pathsep + env.get("PATH", ""),
            FAKE_DIR=self.fake.as_posix(),
            FAKE_BIN=_bash_path(self.bin),
            REAL_GIT=Path(REAL_GIT).as_posix(),
            HOME=self.home.as_posix(),
            STOCK_PYTHON=Path(sys.executable).as_posix(),
            FAKE_PYTHON=Path(sys.executable).as_posix(),
            FAKE_BACKEND=(ROOT / "backend").as_posix(),
            # A task session's project (tools/ops/dispatch.sh): never the one deployed.
            COMPOSE_PROJECT_NAME="task-340",
            # The host sweep (#941) has its own test, with a stand-in sweep.sh.
            STOCK_SWEEP="off",
            # #1618: a Wednesday morning past the window, so no test meets it by the clock.
            DEPLOY_NOW=OUTSIDE_WINDOW,
        )
        for key, value in (extra_env or {}).items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
        # Git for Windows' bin/bash.exe puts /mingw64/bin (the real git) in front of
        # PATH, so the fake bin directory is put first again inside bash.
        completed = subprocess.run(
            [
                BASH,
                "-c",
                'PATH="$FAKE_BIN:$PATH"; exec bash "$@"',
                "bash",
                self.script.as_posix(),
                tag,
                "--checkout",
                self.checkout.as_posix(),
                "--operator",
                "測試者",
                *args,
            ],
            env=env,
            cwd=self.root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=180,
        )
        lines = [line for line in completed.stdout.splitlines() if line.startswith("{")]
        return SimpleNamespace(
            code=completed.returncode,
            out=completed.stdout + completed.stderr,
            result=json.loads(lines[-1]) if lines else None,
        )


@pytest.fixture
def harness(tmp_path) -> Harness:
    return Harness(tmp_path)


def assert_no_pull(h: Harness) -> None:
    assert not [call for call in h.calls("git") if " pull" in f" {call}"]


# Deploying (AC-1) --------------------------------------------------------------------


def test_a_green_tag_is_built_tagged_started_and_recorded(harness):
    result = harness.deploy("v1")
    assert result.code == 0, result.out
    sha = harness.sha["v1"]
    assert harness.head() == sha
    # Images of the tag, built from the checked-out tag with its commit.
    calls = harness.calls("docker")
    assert (
        f"build project={PROJECT} tag=v1 head={sha} web= api= env_file= monitor= coordination="
        in calls
    )
    assert (
        f"{PROJECT}-backend:v1\n{PROJECT}-web:v1\n" in harness.docker_state()["images"]
    )
    assert harness.docker_state()["running"] == "v1\n"
    record = harness.record
    assert record == {
        "tag": "v1",
        "HEAD": sha,
        "image": f"{PROJECT}-backend:v1",
        "web_image": f"{PROJECT}-web:v1",
        "previous_image": f"{PROJECT}-backend:v0",
        "deployed_at": record["deployed_at"],
        "operator": "測試者",
        "project": PROJECT,
        "checkout": record["checkout"],
        "cli_versions": HOST_CLIS,
        # #468: no maintenance mode was on.
        "maintenance": "none",
    }
    assert record["deployed_at"].endswith("Z")
    assert record["checkout"].endswith("/release")
    assert result.result == {
        "deployed": True,
        "tag": "v1",
        "HEAD": sha,
        "image": f"{PROJECT}-backend:v1",
        "web_image": f"{PROJECT}-web:v1",
        "previous_image": f"{PROJECT}-backend:v0",
        "cli_versions": HOST_CLIS,
        "locks": "held",
        "maintenance": "none",
        "commented": True,
        # #941: the deployed tag and the one before it stay; the sweep is off in the tests.
        "release_images": ["release_image_kept:v1", "release_image_kept:v0"],
        "sweep": None,
    }
    assert any(f"--commit {sha}" in c for c in harness.calls("gh"))
    assert_no_pull(harness)


def test_the_steps_run_in_order_while_the_locks_are_held(harness):
    assert harness.deploy("v1", "--no-comment").code == 0
    calls = harness.calls("docker")

    def at(text: str) -> int:
        return next(n for n, call in enumerate(calls) if text in call)

    lock = at("exec -i c0ffee5c4ed01e7 python -X utf8 -m worker.job lock")
    steps = [
        lock,
        at("build project="),
        at("image inspect stock-lab-backend:v1 stock-lab-web:v1"),
        at("volume inspect -f {{.Name}} stock-lab_stock-data"),
        at("run --rm -i --network none -v stock-lab_stock-data:/data:ro "),
        at(" run --rm --no-deps -T --entrypoint sh scheduler -c "),
        at(" up -d --no-build --force-recreate --wait --wait-timeout 300"),
        at(" ps --format "),
        at(" exec -T scheduler "),
        # #468: a manual maintenance mode ends once the new scheduler checks out.
        at("worker.cli maintenance off --only-manual --reason deployed v1"),
        at("lock released"),
    ]
    # The record is in the volume before the new containers start; the locks go last.
    assert steps == sorted(steps), calls
    # Each lock wraps the next, the innermost holds until stdin closes.
    for name in ("daily", "news", "watchdog", "statements"):
        assert f"lock --keep-stdin /data/locks/{name}.lock --" in calls[lock]
    assert calls[lock].endswith("sh -c echo held; exec cat >/dev/null")
    assert "watchdog_helper.py deploy-image /data/logs/deploy.json" in calls[steps[8]]


def test_compose_gets_the_project_and_file_and_never_the_session_project(harness):
    harness.deploy("v1", "--no-comment", "--project", "t340-other")
    compose = [c for c in harness.calls("docker") if c.startswith("compose ")]
    checkout = harness.record["checkout"]
    assert compose[0] == "compose version"
    for call in compose[1:]:
        assert call.startswith(
            f"compose -p t340-other -f {checkout}/docker-compose.yml "
        )
    assert harness.record["image"] == "t340-other-backend:v1"


def test_with_no_api_or_scheduler_running_no_lock_is_taken(harness):
    (harness.docker / "running").unlink()
    (harness.docker / "containers").unlink()
    result = harness.deploy("v1", "--no-comment")
    assert result.code == 0, result.out
    assert result.result["locks"] == "none"
    assert result.result["previous_image"] is None
    assert harness.record["previous_image"] is None
    assert not [c for c in harness.calls("docker") if c.startswith("exec ")]


def test_without_a_scheduler_the_locks_are_taken_in_the_api(harness):
    # The api, or a one-off `compose run` (its label is the service's): a job run by hand.
    harness.containers("feedface0001 api False")
    result = harness.deploy("v1", "--no-comment")
    assert result.code == 0, result.out
    assert result.result["locks"] == "held"
    assert result.result["previous_image"] is None
    (lock,) = [c for c in harness.calls("docker") if c.startswith("exec -i ")]
    assert lock.startswith("exec -i feedface0001 python -X utf8 -m worker.job lock ")


def test_a_job_run_by_hand_without_a_scheduler_refuses_the_deploy(harness):
    harness.containers("0ff1ce000001 api True")
    (harness.docker / "locks_held").touch()
    before = harness.state()
    result = harness.deploy("v1")
    assert_refused_unchanged(harness, before, result, "排程執行中")


@pytest.mark.parametrize("held", ["statements", "daily"])
def test_a_running_statements_or_daily_job_refuses_the_deploy(harness, held):
    """#1643: the 09:10 statements job's lock is taken as daily's is."""

    (harness.docker / "locks_held").write_text(held, encoding="utf-8")
    before = harness.state()
    result = harness.deploy("v1")
    assert_refused_unchanged(harness, before, result, "排程執行中")
    assert "statements" in result.out


def test_a_lock_the_deploy_does_not_take_does_not_refuse_it(harness):
    """The fake refuses only the locks named in the exec (the check above is real)."""

    (harness.docker / "locks_held").write_text("preopen", encoding="utf-8")
    assert harness.deploy("v1", "--no-comment").code == 0


def test_inherited_ports_and_env_file_never_reach_compose(harness):
    # A shell left with a smoke test's (tools/compose/deploy_smoke.sh) cannot move production.
    left = {"WEB_PORT": "18180", "API_PORT": "18100", "STOCK_ENV_FILE": "/smoke/env"}
    assert harness.deploy("v1", "--no-comment", extra_env=left).code == 0
    assert any(
        c.startswith("build project=stock-lab tag=v1 ")
        and c.endswith(" web= api= env_file= monitor= coordination=")
        for c in harness.calls("docker")
    )
    options = (
        "--web-port",
        "18180",
        "--api-port",
        "18100",
        "--env-file",
        "/rehearsal/env",
    )
    assert harness.deploy("v2", "--no-comment", *options).code == 0
    assert any(
        c.startswith("build project=stock-lab tag=v2 ")
        and c.endswith(
            " web=18180 api=18100 env_file=/rehearsal/env monitor= coordination="
        )
        for c in harness.calls("docker")
    )


def test_inherited_monitor_settings_never_reach_compose(harness):
    """#338: production's event monitor takes STOCK_MONITOR and STOCK_COORDINATION_DIR from
    the release checkout's env file only; a shell left with a sandbox's cannot point the
    production queue elsewhere, or switch the monitor on or off."""
    left = {"STOCK_MONITOR": "on", "STOCK_COORDINATION_DIR": "C:/sandbox/e2e/logs"}
    assert harness.deploy("v1", "--no-comment", extra_env=left).code == 0
    builds = [c for c in harness.calls("docker") if c.startswith("build ")]
    assert builds and all(c.endswith(" monitor= coordination=") for c in builds), builds


def test_redeploying_the_running_tag_still_releases_the_locks(harness):
    assert harness.deploy("v1", "--no-comment").code == 0
    result = harness.deploy("v1", "--no-comment")
    assert result.code == 0, result.out
    assert result.result["previous_image"] == f"{PROJECT}-backend:v1"
    assert harness.calls("docker").count("lock released") == 2


# The #1 comment (AC-3) ---------------------------------------------------------------


def test_the_comment_on_1_names_the_tag_head_images_and_record(harness):
    result = harness.deploy("v2")
    assert result.code == 0, result.out
    record = harness.record
    sha = harness.sha["v2"]
    (call,) = [c for c in harness.calls("gh") if "/comments" in c]
    assert call == (
        "api repos/YiCheng0608/stock-lab/issues/1/comments --method POST --input -"
    )
    comment = (harness.fake / "comment.md").read_text(encoding="utf-8")
    assert comment == (
        "部署：tag `v2` 的 image 已以 `docker compose up -d` 啟動\n"
        "\n"
        f"- HEAD：`{sha}`\n"
        "- image：`stock-lab-backend:v2`（api、scheduler）、`stock-lab-web:v2`（web）；"
        "前一版 `stock-lab-backend:v0`\n"
        "- Claude Code：`9.1.354`（host）；Codex：`9.179.0`（host）"
        "（host＝跟主機；option＝部署時指定）\n"
        f"- compose project：`stock-lab`；發佈 checkout：`{record['checkout']}`\n"
        f"- 操作者：測試者；時間：{record['deployed_at']}（UTC）\n"
        "- 維護模式：`none`（turned_off＝手動開的已在部署後關掉；none＝沒開；"
        "kept_command_held＝回補或回測持有，不動；failed＝關不掉，看門狗 12 小時後提醒）\n"
        "\n"
        "（`tools/ops/deploy.sh` 自動留言；部署記錄在 volume 的 `/data/logs/deploy.json`，"
        "看門狗以它核對 scheduler 跑的 image。）\n"
    )


def test_the_comment_on_1_has_the_coordinator_mark_and_wakes_nobody(harness):
    """#711 AC-4: the comment goes through comment.sh, so its last line is the
    coordinator mark and the event monitor queues it quiet (coordinator_comment)."""
    assert harness.deploy("v2").code == 0
    request = json.loads((harness.fake / "comment.json").read_text(encoding="utf-8"))
    assert request["body"].endswith("\n\n<!-- stock-lab:coordinator -->")
    sys.path.insert(0, str(ROOT / "tools" / "ops"))
    try:
        import event_queue
    finally:
        sys.path.remove(str(ROOT / "tools" / "ops"))
    comment = {
        "id": 9,
        "created_at": "2026-11-14T12:00:00Z",
        "issue_url": "https://api.github.com/repos/YiCheng0608/stock-lab/issues/1",
        "html_url": "https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-9",
        "body": request["body"],
    }
    (event,) = event_queue.comment_events([comment], 0)
    assert event["quiet"] == "coordinator_comment"
    assert event["summary"].startswith("部署：tag `v2` 的 image")
    assert not [c for c in harness.calls("gh") if c.startswith("issue")]


def test_the_first_deploy_comments_that_there_was_no_previous_image(harness):
    (harness.docker / "running").unlink()
    (harness.docker / "containers").unlink()
    assert harness.deploy("v1").code == 0
    comment = (harness.fake / "comment.md").read_text(encoding="utf-8")
    assert "；前一版 無（scheduler 沒有在執行）\n" in comment


def test_no_comment_leaves_1_alone(harness):
    result = harness.deploy("v1", "--no-comment")
    assert result.code == 0 and result.result["commented"] is False
    assert not [c for c in harness.calls("gh") if c.startswith("issue")]


def test_a_failed_comment_exits_4_after_deploying(harness):
    (harness.fake / "gh_comment_fails").touch()
    result = harness.deploy("v1")
    assert result.code == 4, result.out
    assert harness.docker_state()["running"] == "v1\n" and harness.record
    assert result.result == {
        "deployed": True,
        "tag": "v1",
        "HEAD": harness.sha["v1"],
        "image": f"{PROJECT}-backend:v1",
        "cli_versions": HOST_CLIS,
        "commented": False,
        # #941: the image cleanup ran before the comment; the sweep is off in the tests.
        "release_images": ["release_image_kept:v1", "release_image_kept:v0"],
        "sweep": None,
    }


# The CLI versions of the image (#1740) --------------------------------------------------


def test_the_hosts_cli_versions_are_built_in_and_recorded(harness):
    # A caller's variables of the same names change nothing.
    left = {"CLAUDE_CODE_VERSION": "1.0.0", "CODEX_VERSION": "0.1.0"}
    result = harness.deploy("v1", "--no-comment", extra_env=left)
    assert result.code == 0, result.out
    assert harness.built_with() == [("9.1.354", "9.179.0")]
    assert harness.record["cli_versions"] == HOST_CLIS
    assert result.result["cli_versions"] == HOST_CLIS


def test_the_same_tag_run_again_builds_with_the_hosts_new_versions(harness):
    assert harness.deploy("v1", "--no-comment").code == 0
    harness.host_cli(claude="9.1.400 (Claude Code)", codex="codex-cli 9.180.0-alpha.2")
    result = harness.deploy("v1", "--no-comment")
    assert result.code == 0, result.out
    assert harness.built_with() == [
        ("9.1.354", "9.179.0"),
        ("9.1.400", "9.180.0-alpha.2"),
    ]
    assert harness.record["cli_versions"]["claude_code"]["version"] == "9.1.400"


def test_a_version_option_wins_and_the_host_is_not_read(harness):
    # The host's CLIs would refuse the deploy if they were read.
    for name in ("claude", "codex"):
        (harness.fake / f"{name}_fails").touch()
    options = ("--claude-code-version", "2.1.312", "--codex-version", "0.177.4")
    result = harness.deploy("v1", *options)
    assert result.code == 0, result.out
    assert harness.calls("claude") == harness.calls("codex") == []
    assert harness.built_with() == [("2.1.312", "0.177.4")]
    want = {
        "claude_code": {"version": "2.1.312", "source": "option"},
        "codex": {"version": "0.177.4", "source": "option"},
    }
    assert harness.record["cli_versions"] == result.result["cli_versions"] == want
    comment = (harness.fake / "comment.md").read_text(encoding="utf-8")
    assert "- Claude Code：`2.1.312`（option）；Codex：`0.177.4`（option）" in comment


def test_one_option_leaves_the_other_cli_to_the_host(harness):
    # Windows without codex: --codex-version alone is enough.
    (harness.fake / "codex_fails").touch()
    result = harness.deploy("v1", "--no-comment", "--codex-version", "0.177.4")
    assert result.code == 0, result.out
    assert harness.built_with() == [("9.1.354", "0.177.4")]
    sources = {k: v["source"] for k, v in result.result["cli_versions"].items()}
    assert sources == {"claude_code": "host", "codex": "option"}


@pytest.mark.parametrize(
    "cli,printed,option",
    [
        ("claude", None, "--claude-code-version"),
        ("codex", None, "--codex-version"),
        ("claude", "", "--claude-code-version"),
        ("claude", "2.1 (Claude Code)", "--claude-code-version"),
        ("claude", "2.1.354", "--claude-code-version"),
        ("codex", "codex 0.179.0", "--codex-version"),
        ("codex", "codex-cli latest", "--codex-version"),
    ],
)
def test_an_unreadable_host_version_is_refused_and_changes_nothing(
    harness, cli, printed, option
):
    if printed is None:
        (harness.fake / f"{cli}_fails").touch()
    else:
        harness.host_cli(**{cli: printed})
    before = harness.state()
    result = harness.deploy("v1")
    assert_refused_unchanged(harness, before, result, f"讀不到主機的 {cli} 版本")
    assert option in result.result["reason"]
    # Which one it is depends on the PATH of whoever deploys.
    assert (harness.bin / cli).as_posix() in result.result["reason"]


def test_a_warning_on_stderr_is_not_taken_for_a_part_of_the_version(harness):
    """PR #1742 review: the version ends up in a RUN of the Dockerfile."""
    noisy = harness.bin / "noisy_python"
    noisy.write_text(
        "#!/usr/bin/env bash\n"
        'case "$*" in *"cli_versions.py host "*) echo "a warning" >&2 ;; esac\n'
        'exec "$FAKE_PYTHON" "$@"\n',
        encoding="utf-8",
        newline="\n",
    )
    noisy.chmod(0o755)
    result = harness.deploy("v1", "--no-comment", "--python", noisy.as_posix())
    assert result.code == 0, result.out
    assert "a warning" in result.out
    assert harness.built_with() == [("9.1.354", "9.179.0")]
    assert harness.record["cli_versions"] == HOST_CLIS


def test_the_dockerfile_declares_the_cli_versions_after_the_slow_layers():
    """PR #1742 review: a build argument is in the cache key of every RUN below its ARG;
    above apt, gh or pip each new CLI version builds them again with the locks held."""
    text = (ROOT / "backend" / "Dockerfile").read_text(encoding="utf-8")
    slow = max(
        text.rindex(s) for s in ("apt-get install", "GH_VERSION}", "pip install")
    )
    npm = text.index("npm install --global")
    for name in ("CLAUDE_CODE_VERSION", "CODEX_VERSION"):
        assert text.count(f"ARG {name}=") == 1
        assert slow < text.index(f"ARG {name}=") < npm


def test_a_host_without_the_cli_is_refused_and_names_the_option(harness):
    # Not on PATH at all (a Windows host without codex); the machine's own is hidden too.
    (harness.bin / "codex").unlink()
    path = os.pathsep.join(
        d
        for d in os.environ.get("PATH", "").split(os.pathsep)
        if not shutil.which("codex", path=d)
    )
    before = harness.state()
    result = harness.deploy(
        "v1", extra_env={"PATH": str(harness.bin) + os.pathsep + path}
    )
    assert_refused_unchanged(harness, before, result, "PATH 上找不到 codex")
    assert "--codex-version" in result.result["reason"]


@pytest.mark.parametrize("version", ["latest", "2.1", "^2.1.0", "2.1.312 --x"])
def test_an_option_that_is_no_exact_version_is_a_usage_error(harness, version):
    before = harness.state()
    result = harness.deploy("v1", "--claude-code-version", version)
    assert result.code == 64, result.out
    assert harness.state() == before
    assert harness.mutations() == []


# Refusing (AC-2): the checkout, images, containers and volume stay as they were ---------


def assert_refused_unchanged(h: Harness, before: tuple, result, text: str) -> None:
    assert result.code == 1, result.out
    assert text in result.out
    assert result.result["deployed"] is False
    assert h.state() == before
    assert h.mutations() == []
    assert not [c for c in h.calls("gh") if c.startswith("issue")]
    assert_no_pull(h)


@pytest.mark.parametrize(
    "conclusions,status,shown",
    [
        (("failure",), "completed", "failure"),
        (("failure", "success"), "completed", "failure"),
        (("success",), "in_progress", "pending"),
        ((), "completed", "missing"),
    ],
    ids=["red", "red-after-green", "running", "no-run"],
)
def test_a_tag_whose_ci_is_not_green_is_refused_and_changes_nothing(
    harness, conclusions, status, shown
):
    harness.ci(*conclusions, status=status)
    before = harness.state()
    result = harness.deploy("v1")
    assert_refused_unchanged(harness, before, result, f"CI 是 {shown}")
    assert not [c for c in harness.calls("git") if c.split()[2:3] == ["fetch"]]
    # Refused before the locks: no docker call at all but the version check.
    assert harness.calls("docker") == ["compose version"]


@pytest.mark.parametrize("cancelled_id,code", [(1, 0), (3, 1)], ids=["older", "newer"])
def test_the_latest_run_is_the_highest_run_id_not_the_first_listed(
    harness, cancelled_id, code
):
    # Two runs created at the same second: gh lists them in any order, and the
    # concurrency group cancels the older one (PR #330's own CI).
    sha = harness.sha["v1"]
    runs = [
        {
            "databaseId": cancelled_id,
            "headSha": sha,
            "status": "completed",
            "conclusion": "cancelled",
        },
        {
            "databaseId": 2,
            "headSha": sha,
            "status": "completed",
            "conclusion": "success",
        },
    ]
    (harness.fake / "gh_run_list.json").write_text(json.dumps(runs), encoding="utf-8")
    result = harness.deploy("v1", "--no-comment")
    assert result.code == code, result.out
    assert (harness.head() == sha) is (code == 0)
    if code:
        assert "CI 是 cancelled" in result.out


def test_a_tag_before_340_is_refused_and_changes_nothing(harness):
    git(harness.checkout, "checkout", "--quiet", "--detach", harness.sha["v1"])
    before = harness.state()
    result = harness.deploy("v0")
    assert_refused_unchanged(harness, before, result, "早於 #340")
    # Refused after the fetch: the tag ref the fetch created is deleted again.
    assert any(c.split()[2:3] == ["fetch"] for c in harness.calls("git"))
    assert harness.calls("docker")[-1] == "lock released"


def test_a_refusal_after_the_fetch_keeps_a_tag_that_was_there(harness):
    git(harness.checkout, "fetch", "--quiet", "origin", "refs/tags/v0:refs/tags/v0")
    before = harness.state()
    assert "v0" in before[2]
    result = harness.deploy("v0")
    assert_refused_unchanged(harness, before, result, "早於 #340")


def test_a_running_job_refuses_the_deploy_and_changes_nothing(harness):
    (harness.docker / "locks_held").touch()
    before = harness.state()
    result = harness.deploy("v1")
    assert_refused_unchanged(harness, before, result, "排程執行中")
    assert not [c for c in harness.calls("git") if c.split()[2:3] == ["fetch"]]


# #538: a held lock's coprocess exits 75 at once, and bash, once it has reaped it, unsets
# LOCKS and LOCKS_PID and closes their fds at the next command. REAPED, put after a line of
# the lock block of the sandbox's deploy.sh, waits for that and says what is left of LOCKS.
REAPED = (
    'while kill -0 "$!" 2>/dev/null; do sleep 0.1; done; sleep 0.1; '
    "printf 'probe LOCKS_PID=%s\\n' \"${LOCKS_PID-unset}\" >&2"
)
LOCK_BLOCK = (
    "  coproc LOCKS {",
    "  lock_pid=$!",
    "  lock_r=${LOCKS[0]-}",
    "    exec {lock_r}<&- {lock_w}>&-",
)
LOCK_BLOCK_IDS = ("after-coproc", "after-pid", "after-fds-read", "after-copies")


# The last line of deploy.sh's build command.
BUILD_END = '  || fail "docker compose build 失敗'


def delay_after(h: Harness, start: str, code: str) -> None:
    """Puts a line of code after the one line of the sandbox's deploy.sh starting so."""
    lines = h.script.read_text(encoding="utf-8").split("\n")
    at = [n for n, line in enumerate(lines) if line.startswith(start)]
    assert len(at) == 1, start
    lines.insert(at[0] + 1, code)
    h.script.write_text("\n".join(lines), encoding="utf-8", newline="\n")


def test_bash_drops_an_ended_coprocess_and_its_pid_but_not_its_status(tmp_path):
    # Why: the line deploy.sh had before #538 fails here under set -u; $! and wait do not.
    script = tmp_path / "coproc.sh"
    script.write_text(
        "set -u\ncoproc LOCKS { exit 75; }\np=$!\n"
        f"{REAPED}\n"
        'wait "$p"; echo "wait $?"\nlock_pid=$LOCKS_PID\necho unreachable\n',
        encoding="utf-8",
        newline="\n",
    )
    completed = subprocess.run(
        [BASH, script.as_posix()], capture_output=True, text=True, timeout=60
    )
    assert completed.stdout == "wait 75\n"
    assert "probe LOCKS_PID=unset" in completed.stderr
    assert "LOCKS_PID: unbound variable" in completed.stderr
    assert completed.returncode != 0


@pytest.mark.parametrize("start", LOCK_BLOCK, ids=LOCK_BLOCK_IDS)
def test_a_held_lock_whose_coprocess_is_gone_before_it_is_read_refuses(harness, start):
    (harness.docker / "locks_held").touch()
    delay_after(harness, start, REAPED)
    before = harness.state()
    result = harness.deploy("v1")
    # The probe shows the coprocess was reaped and LOCKS dropped before the next line ran.
    assert "probe LOCKS_PID=unset" in result.out
    assert "unbound variable" not in result.out
    assert_refused_unchanged(harness, before, result, "排程執行中")
    assert not [c for c in harness.calls("git") if c.split()[2:3] == ["fetch"]]


@pytest.mark.parametrize("start", LOCK_BLOCK, ids=LOCK_BLOCK_IDS)
def test_a_lock_taken_with_a_delay_in_the_lock_block_still_deploys(harness, start):
    # A held lock's coprocess does not end, so the same delay changes nothing.
    delay_after(harness, start, "sleep 0.5")
    result = harness.deploy("v1", "--no-comment")
    assert result.code == 0, result.out
    assert result.result["locks"] == "held"
    assert harness.head() == harness.sha["v1"]
    assert "lock released" in harness.calls("docker")


def test_a_tag_that_moved_after_the_ci_check_is_refused(harness):
    # origin's tag moves to another commit between the CI check and the fetch.
    (harness.docker / "on_lock").write_text(
        f'"$REAL_GIT" -C "{harness.origin.as_posix()}" tag -f v1 {harness.sha["v2"]}'
        " >/dev/null\n",
        encoding="utf-8",
    )
    before = harness.state()
    result = harness.deploy("v1")
    assert_refused_unchanged(harness, before, result, "不是 CI 核對過的")


@pytest.mark.parametrize("change", ["modified", "untracked", "index.lock"])
def test_uncommitted_changes_refuse_the_deploy(harness, change):
    if change == "modified":
        (harness.checkout / "README.md").write_text("local\n", encoding="utf-8")
    elif change == "untracked":
        (harness.checkout / "notes.txt").write_text("x\n", encoding="utf-8")
    else:
        (harness.checkout / ".git" / "index.lock").touch()
    before = harness.state()
    result = harness.deploy("v1")
    text = "進行中的 git 操作" if change == "index.lock" else "未 commit 的改動"
    assert_refused_unchanged(harness, before, result, text)
    assert harness.calls("gh") == []


def test_a_tag_missing_on_origin_is_refused(harness):
    before = harness.state()
    result = harness.deploy("v9")
    assert_refused_unchanged(harness, before, result, "origin 沒有 tag v9")


def test_a_deploy_from_inside_the_checkout_is_refused(harness):
    ops = harness.checkout / "tools" / "ops"
    ops.mkdir(parents=True)
    for name in SCRIPTS:
        shutil.copyfile(harness.script.parent / name, ops / name)
    harness.script = ops / "deploy.sh"
    before = harness.head()
    result = harness.deploy("v1")
    assert result.code == 1 and "這支腳本在發佈 checkout 裡" in result.out, result.out
    assert harness.head() == before and harness.mutations() == []


# The DB revision against the tag's alembic head (#456) ---------------------------------
# After the build and before any container changes: a DB behind or ahead of the head is
# refused (exit 1), the containers, the record, the DB and the checkout as they were.


def assert_refused_after_build(h: Harness, before: tuple, result, text: str) -> None:
    """As assert_refused_unchanged, but the build ran: its images are the one change."""
    assert result.code == 1, result.out
    assert text in result.out
    assert result.result["deployed"] is False
    head, status, tags, docker = before
    assert h.state()[:3] == (head, status, tags)
    after = h.docker_state()
    built = f"{PROJECT}-backend:v1\n{PROJECT}-web:v1\n"
    assert after["images"] == built + docker["images"]
    assert {k: v for k, v in after.items() if k != "images"} == {
        k: v for k, v in docker.items() if k != "images"
    }
    # Nothing but the build and the read-only check: no record, no up, no other run.
    others = [c for c in h.mutations() if not c.startswith("build ")]
    assert len(others) == 1, others
    assert others[0].startswith(f"compose -p {PROJECT} -f ") and others[0].endswith(
        "/docker-compose.yml build"
        f" --build-arg CLAUDE_CODE_VERSION={HOST_CLIS['claude_code']['version']}"
        f" --build-arg CODEX_VERSION={HOST_CLIS['codex']['version']}"
    ), others
    assert not [c for c in h.calls("docker") if " up " in f" {c} "]
    assert h.calls("docker")[-1] == "lock released"
    assert not [c for c in h.calls("gh") if c.startswith("issue")]
    assert_no_pull(h)


def test_a_db_at_the_head_is_read_by_the_new_image_read_only_and_deployed(harness):
    result = harness.deploy("v1", "--no-comment")
    assert result.code == 0, result.out
    (check,) = [c for c in harness.calls("docker") if c.startswith("run ")]
    assert check == (
        f"run --rm -i --network none -v {PROJECT}_stock-data:/data:ro --entrypoint python "
        f"{PROJECT}-backend:v1 -X utf8 - /data/stock.db"
    )
    assert harness.is_revision_check(check)
    assert harness.db_versions() == [REVISIONS[-1]]
    assert "db_revision" not in result.result


@pytest.mark.parametrize(
    "version,text",
    [
        (REVISIONS[-2], "DB 落後"),
        ("0099_from_a_later_tag", "DB 比這個 tag 新"),
    ],
    ids=["behind", "ahead"],
)
def test_a_db_behind_or_ahead_of_the_head_is_refused_and_no_container_changes(
    harness, version, text
):
    harness.db_revision(version)
    before = harness.state()
    result = harness.deploy("v1")
    assert_refused_after_build(harness, before, result, text)
    assert result.result["db_revision"] == version
    assert result.result["head"] == REVISIONS[-1]
    assert "DB 的 revision" in result.result["reason"]
    assert (
        version in result.result["reason"] and REVISIONS[-1] in result.result["reason"]
    )
    # Read only: the DB is as it was.
    assert harness.db_versions() == [version]


def test_a_db_behind_prints_the_backup_and_init_db_commands(harness):
    harness.db_revision(REVISIONS[-2])
    result = harness.deploy("v1")
    assert result.code == 1, result.out
    assert "docs/RELEASE.md「含 migration 的版本」" in result.out
    # #468: maintenance mode, with stop for a scheduler image from before it.
    assert (
        "  docker compose -p stock-lab exec scheduler python -m worker.cli maintenance on"
        ' --reason "v1"\n'
    ) in result.out
    assert "worker.cli maintenance status\n" in result.out
    assert "上兩行改為：docker compose -p stock-lab stop scheduler" in result.out
    assert "成功後它自己關掉手動開的維護模式" in result.out
    # A shell left with a smoke test's settings runs init-db without them (PR #477 review).
    assert "\n  unset WEB_PORT API_PORT STOCK_ENV_FILE\n" in result.out
    assert (
        '-v stock-lab_stock-data:/data:ro -v "$B":/out'
        # Git Bash's pwd -W spells the checkout C:/…, which docker -v takes; elsewhere pwd.
        f' -v "$({"pwd -W" if os.name == "nt" else "pwd"})/tools/ops/copy_db.py"'
        ":/t/copy_db.py:ro stock-lab-backend:v1 python /t/copy_db.py --src /data/stock.db"
        " --dest /out"
    ) in result.out
    assert (
        "STOCK_RELEASE_TAG=v1 docker compose -p stock-lab run --rm --no-deps api"
        " python -m worker.cli init-db)"
    ) in result.out


def test_a_db_ahead_points_to_the_rollback(harness):
    harness.db_revision("0099_from_a_later_tag")
    result = harness.deploy("v1")
    assert result.code == 1, result.out
    assert "docs/RELEASE.md「版本回退」" in result.result["reason"]
    assert "init-db)" not in result.out


@pytest.mark.parametrize(
    "setup,text",
    [
        ("no_volume", "沒有 volume stock-lab_stock-data"),
        ("no_db", "裡沒有 /data/stock.db"),
        ("no_table", "不是恰好一列"),
        ("two_rows", "不是恰好一列"),
    ],
    ids=["no_volume", "no_db", "no_table", "two_rows"],
)
def test_no_volume_db_or_single_revision_is_refused(harness, setup, text):
    if setup == "no_volume":
        (harness.docker / "no_volume").touch()
    elif setup == "no_db":
        (harness.docker / "volume" / "stock.db").unlink()
    elif setup == "no_table":
        harness.db_revision(table=False)
    else:
        harness.db_revision(REVISIONS[-2], REVISIONS[-1])
    before = harness.state()
    result = harness.deploy("v1")
    assert_refused_after_build(harness, before, result, text)
    if setup == "no_volume":
        # docker run -v would have created the volume: no run at all.
        assert not [c for c in harness.calls("docker") if c.startswith("run ")]


def test_a_refusal_after_the_build_puts_a_branch_checkout_back_on_its_branch(harness):
    git(harness.checkout, "checkout", "--quiet", "master")
    harness.db_revision(REVISIONS[-2])
    before = harness.state()
    result = harness.deploy("v1")
    assert_refused_after_build(harness, before, result, "DB 落後")
    assert git(harness.checkout, "symbolic-ref", "--short", "HEAD") == "master"


def _db_revision_module():
    spec = importlib.util.spec_from_file_location(
        "db_revision_under_test", ROOT / "tools" / "ops" / "db_revision.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "side,falls_back",
    [(None, True), ("-wal", False), ("-shm", False), ("-journal", False)],
    ids=["none", "wal", "shm", "hot-journal"],
)
def test_db_revision_opens_immutable_only_with_no_side_file(
    tmp_path, monkeypatch, side, falls_back
):
    """On the read-only volume `mode=ro` fails when no connection holds the -shm. Only the
    main file alone is opened immutable; a -wal, -shm or hot -journal (PR #477 review) next
    to it is not skipped."""
    db_revision = _db_revision_module()
    path = tmp_path / "stock.db"
    with closing(sqlite3.connect(path)) as connection:
        connection.execute("CREATE TABLE alembic_version (version_num TEXT)")
        connection.execute("INSERT INTO alembic_version VALUES (?)", (REVISIONS[-1],))
        connection.commit()
    if side:
        Path(f"{path}{side}").write_bytes(b"")
    real_connect = sqlite3.connect
    uris = []

    def connect(database, *args, **kwargs):
        uris.append(database)
        if not database.endswith("&immutable=1"):
            # What a read-only mount does to mode=ro without the -shm.
            raise sqlite3.OperationalError("unable to open database file")
        return real_connect(database, *args, **kwargs)

    monkeypatch.setattr(db_revision.sqlite3, "connect", connect)
    if falls_back:
        assert db_revision.revision(path) == ("same", REVISIONS[-1])
        assert uris[-1].endswith("?mode=ro&immutable=1")
    else:
        with pytest.raises(sqlite3.OperationalError):
            db_revision.revision(path)
        assert not [u for u in uris if "immutable" in u]


def test_redeploying_after_init_db_deploys(harness):
    """The refused deploy, then init-db (here: the DB written at the head), then the same tag."""
    harness.db_revision(REVISIONS[-2])
    assert harness.deploy("v1", "--no-comment").code == 1
    harness.db_revision(REVISIONS[-1])
    result = harness.deploy("v1", "--no-comment")
    assert result.code == 0, result.out
    assert harness.docker_state()["running"] == "v1\n"


# A step failing after the checkout started (exit 3) ------------------------------------


def test_a_failed_build_keeps_the_running_containers_and_the_record(harness):
    assert harness.deploy("v1", "--no-comment").code == 0
    record = harness.record
    (harness.docker / "build_fails").touch()
    result = harness.deploy("v2")
    assert result.code == 3, result.out
    assert "docker compose build 失敗" in result.out
    assert harness.docker_state()["running"] == "v1\n" and harness.record == record
    assert not [c for c in harness.calls("gh") if c.startswith("issue")]
    assert harness.calls("docker")[-1] == "lock released"


def test_a_failed_up_leaves_the_new_record_for_the_watchdog(harness):
    (harness.docker / "up_fails").touch()
    result = harness.deploy("v1")
    assert result.code == 3, result.out
    assert "看門狗會回報" in result.out
    assert harness.record["image"] == f"{PROJECT}-backend:v1"
    assert harness.docker_state()["running"] == "v0\n"
    assert not [c for c in harness.calls("gh") if c.startswith("issue")]


def test_a_new_scheduler_whose_check_is_not_ok_fails_the_deploy(harness):
    (harness.docker / "readback").write_text(
        "deploy_image violation image=unknown recorded=stock-lab-backend:v1",
        encoding="utf-8",
    )
    result = harness.deploy("v1")
    assert result.code == 3, result.out
    assert "版本核對不是 ok" in result.out


def test_a_scheduler_of_an_image_before_340_exits_2_and_says_to_stop_it(harness):
    (harness.docker / "old_image").touch()
    before = harness.state()
    result = harness.deploy("v1")
    assert result.code == 2, result.out
    assert (
        "image 早於 #340" in result.out
        and "docker compose -p stock-lab stop" in result.out
    )
    assert harness.state() == before and harness.mutations() == []


def test_a_lock_holder_that_never_answers_exits_2_in_time(harness):
    (harness.docker / "lock_hangs").touch()
    before = harness.state()
    started = time.monotonic()
    result = harness.deploy("v1", extra_env={"DEPLOY_LOCK_WAIT": "2"})
    assert result.code == 2, result.out
    assert "2 秒內沒有回應排程鎖" in result.out
    # The holder is killed, not waited for (it would sleep 60 s).
    assert time.monotonic() - started < 45
    assert harness.state() == before and harness.mutations() == []


def test_bad_arguments_exit_64(harness):
    for args in (
        ["v1", "--project", "Bad Name"],
        ["v1", "--wait-timeout", "0"],
        ["v1", "--web-port", "port"],
    ):
        assert harness.deploy(*args).code == 64
    assert harness.deploy("bad:tag").code == 64
    assert harness.calls("docker") == []


# The lock the deploy holds in the scheduler container -------------------------------


@pytest.mark.skipif(
    not sys.platform.startswith("linux"), reason="worker.job runs on Linux only (#333)"
)
def test_a_lock_with_keep_stdin_is_held_until_its_stdin_closes(tmp_path):
    path = tmp_path / "locks" / "daily.lock"
    holder = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "worker.job",
            "lock",
            "--keep-stdin",
            str(path),
            "--",
            "sh",
            "-c",
            "echo held; exec cat >/dev/null",
        ],
        cwd=ROOT / "backend",
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout.readline() == "held\n"
        lock = job.FileLock(path)
        assert not lock.acquire()
        holder.stdin.close()
        assert holder.wait(timeout=30) == 0
        assert lock.acquire()
        lock.release()
    finally:
        if holder.poll() is None:
            holder.kill()
    # Without --keep-stdin the command reads nothing: the same cat ends at once.
    started = time.monotonic()
    code = job.main(["lock", str(path), "--", "sh", "-c", "exec cat >/dev/null"])
    assert code == 0 and time.monotonic() - started < 30


# #342 decision 8: a one-off `compose run scheduler …` is not the scheduler -----------------


def test_a_one_off_scheduler_is_not_taken_for_the_scheduler(harness):
    """docker ps can list a `compose run scheduler` one-off first; the locks and the previous
    image are the service's own scheduler's."""

    harness.containers(
        "0ff1ce5c4ed01 scheduler True",
        "c0ffee5c4ed01e7 scheduler False",
        "feedface0001 api False",
    )
    result = harness.deploy("v1", "--no-comment")
    assert result.code == 0, result.out
    (lock,) = [c for c in harness.calls("docker") if c.startswith("exec -i ")]
    assert lock.startswith("exec -i c0ffee5c4ed01e7 "), lock
    inspected = [c for c in harness.calls("docker") if c.startswith("inspect ")]
    assert inspected and all(c.endswith(" c0ffee5c4ed01e7") for c in inspected), (
        inspected
    )


def test_with_only_a_one_off_scheduler_the_api_holds_the_locks_and_nothing_was_running(
    harness,
):
    harness.containers("0ff1ce5c4ed01 scheduler True", "feedface0001 api False")
    result = harness.deploy("v1", "--no-comment")
    assert result.code == 0, result.out
    assert result.result["previous_image"] is None
    (lock,) = [c for c in harness.calls("docker") if c.startswith("exec -i ")]
    assert lock.startswith("exec -i feedface0001 "), lock
    # The one-off scheduler's image is never read as the previous one; the api's is read
    # only for the release image cleanup's rollback tag (#941).
    inspects = [c for c in harness.calls("docker") if c.startswith("inspect ")]
    assert inspects == ["inspect -f {{.Config.Image}} feedface0001"]


def test_a_one_off_scheduler_alone_still_holds_the_locks(harness):
    """A job run by hand in a one-off scheduler mounts the volume too: its locks count."""

    harness.containers("0ff1ce5c4ed01 scheduler True")
    (harness.docker / "locks_held").touch()
    before = harness.state()
    result = harness.deploy("v1")
    assert_refused_unchanged(harness, before, result, "排程執行中")


# Maintenance mode after the deploy (#468 decision 6646032625) -----------------------------


def _maintenance(harness, who: str) -> Path:
    path = harness.docker / "volume" / "maintenance"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(who, encoding="utf-8")
    return path


def test_a_deploy_turns_off_a_maintenance_mode_turned_on_by_hand(harness):
    marker = _maintenance(harness, "manual")
    result = harness.deploy("v1")
    assert result.code == 0, result.out
    assert not marker.exists()
    assert harness.record["maintenance"] == "turned_off"
    assert result.result["maintenance"] == "turned_off"
    comment = (harness.fake / "comment.md").read_text(encoding="utf-8")
    assert "- 維護模式：`turned_off`（turned_off＝手動開的已在部署後關掉" in comment


def test_a_deploy_leaves_a_maintenance_mode_a_backfill_holds(harness):
    marker = _maintenance(harness, "command")
    result = harness.deploy("v1", "--no-comment")
    assert result.code == 0, result.out
    assert marker.read_text(encoding="utf-8") == "command"
    assert harness.record["maintenance"] == "kept_command_held"


@pytest.mark.parametrize("step", ["up_fails", "readback_fails"])
def test_a_failed_deploy_leaves_the_maintenance_mode_on(harness, step):
    """Left to the watchdog's 12-hour report: nothing turns it off on the way out."""

    marker = _maintenance(harness, "manual")
    (harness.docker / step).touch()
    result = harness.deploy("v1", "--no-comment")
    assert result.code == 3, result.out
    assert marker.read_text(encoding="utf-8") == "manual"
    assert not [c for c in harness.calls("docker") if "worker.cli maintenance" in c]


def test_a_maintenance_mode_that_cannot_be_turned_off_is_recorded_and_the_deploy_stands(
    harness,
):
    _maintenance(harness, "manual")
    (harness.docker / "maintenance_fails").touch()
    result = harness.deploy("v1", "--no-comment")
    assert result.code == 0, result.out
    assert harness.record["maintenance"] == "failed"
    assert result.result["maintenance"] == "failed"


# The release images and the host sweep after a deploy (#941) ---------------------------

# Newest first, as `docker images` lists them; v0 runs (Harness), the build adds v1 on top.
OLD_RELEASES = [
    f"{PROJECT}-backend:v0",
    f"{PROJECT}-web:v0",
    f"{PROJECT}-backend:v-old2",
    f"{PROJECT}-web:v-old2",
    f"{PROJECT}-backend:v-old1",
    f"{PROJECT}-web:v-old1",
]
# Never the deploy's to delete: a task's tags, another project's and base images, and one
# a stopped container uses.
OTHERS = [
    f"{PROJECT}-backend:t340",
    f"{PROJECT}-web:task-340-a",
    "t340-other-backend:v-old1",
    "myproj-app:v-old1",
    "python:3.12-slim",
    f"{PROJECT}-web:v-used",
]


def _images(h: Harness) -> list[str]:
    return h.docker_state()["images"].splitlines()


def test_a_deploy_keeps_only_the_deployed_and_the_previous_release_images(harness):
    """AC-2 (#941): after a deploy that checks out, <project>-backend/-web keep the tag
    deployed and the one the scheduler ran before; every other release tag goes as
    repository:tag, never with -f; task tags, other repositories and an image a container
    uses stay."""
    harness.images(*OLD_RELEASES, *OTHERS)
    (harness.docker / "used").write_text(f"{PROJECT}-web:v-used\n", encoding="utf-8")
    result = harness.deploy("v1", "--no-comment")
    assert result.code == 0, result.out
    assert _images(harness) == [
        f"{PROJECT}-backend:v1",
        f"{PROJECT}-web:v1",
        f"{PROJECT}-backend:v0",
        f"{PROJECT}-web:v0",
        *OTHERS,
    ]
    removed = [f"release_image_removed:{ref}" for ref in OLD_RELEASES[2:]]
    assert result.result["release_images"] == [
        *removed,
        f"release_image_kept:in_use:{PROJECT}-web:v-used",
        "release_image_kept:v1",
        "release_image_kept:v0",
    ]
    rmi = [c for c in harness.calls("docker") if c.startswith("rmi")]
    assert rmi == [f"rmi {ref}" for ref in OLD_RELEASES[2:]]
    # After the locks are released: the new containers checked out first.
    calls = harness.calls("docker")
    assert calls.index("lock released") < calls.index(rmi[0])


def test_the_tag_that_ran_before_stays_over_a_newer_one_that_never_ran(harness):
    """PR #942 review S2: a tag built after the one the scheduler runs (a deploy the DB
    revision check refused after the build) is the newest other tag; the one that ran
    before is the rollback, so it stays and the newer one goes."""
    built = [f"{PROJECT}-backend:v-built", f"{PROJECT}-web:v-built"]
    harness.images(*built, *OLD_RELEASES)
    result = harness.deploy("v1", "--no-comment")
    assert result.code == 0, result.out
    left = {ref.split(":")[1] for ref in _images(harness)}
    assert left == {"v1", "v0"}, _images(harness)
    assert [f"release_image_removed:{ref}" for ref in built] == result.result[
        "release_images"
    ][:2]


@pytest.mark.parametrize("case", ["nothing-ran", "same-tag"])
def test_without_another_previous_tag_the_newest_other_release_stays(harness, case):
    """AC-2 (#941): when what ran before is unknown (no scheduler or api running) or is the
    tag deployed again, the newest other release tag is the one kept for a rollback."""
    if case == "nothing-ran":
        harness.containers()
        (harness.docker / "running").write_text("", encoding="utf-8")
        harness.images(*OLD_RELEASES)
        keep = "v0"
    else:
        assert harness.deploy("v1", "--no-comment").code == 0
        harness.images(f"{PROJECT}-backend:v1", f"{PROJECT}-web:v1", *OLD_RELEASES[2:])
        keep = "v-old2"
    result = harness.deploy("v1", "--no-comment")
    assert result.code == 0, result.out
    left = {ref.split(":")[1] for ref in _images(harness)}
    assert left == {"v1", keep}, _images(harness)
    assert result.result["release_images"][-2:] == [
        "release_image_kept:v1",
        f"release_image_kept:{keep}",
    ]


@pytest.mark.parametrize("step", ["refused", "build", "up", "readback"])
def test_a_refused_or_failed_deploy_deletes_no_image_and_does_not_sweep(harness, step):
    """AC-2 (#941): CI not green, or the build, up or the new scheduler's check failing:
    no rmi, every older release image is still there, and no host sweep."""
    harness.images(*OLD_RELEASES)
    log = _stand_in_sweep(harness)
    if step == "refused":
        harness.ci("failure")
    else:
        (harness.docker / f"{step}_fails").touch()
    if step == "readback":
        (harness.docker / "readback_fails").touch()
    result = harness.deploy("v1", "--no-comment", extra_env={"STOCK_SWEEP": "on"})
    assert result.code == (1 if step == "refused" else 3), result.out
    assert not [c for c in harness.calls("docker") if c.startswith("rmi")]
    assert set(OLD_RELEASES) <= set(_images(harness))
    assert not log.exists()


def test_an_image_that_cannot_be_deleted_is_a_step_and_the_deploy_stands(harness):
    harness.images(*OLD_RELEASES)
    (harness.docker / "rmi_fails").write_text(
        f"{PROJECT}-web:v-old1\n", encoding="utf-8"
    )
    result = harness.deploy("v1", "--no-comment")
    assert result.code == 0, result.out
    assert (
        f"release_image_failed:{PROJECT}-web:v-old1" in result.result["release_images"]
    )
    assert f"{PROJECT}-web:v-old1" in _images(harness)


def _stand_in_sweep(h: Harness, body: str | None = None) -> Path:
    """sweep.sh in the sandbox: logs its arguments, prints BODY (default one step)."""
    log = h.fake / "sweep_calls.log"
    body = body or 'echo \'{"steps": ["sweep_removed:dir:/x/t1"], "error": null}\''
    (h.script.parent / "sweep.sh").write_text(
        f'printf \'%s\\n\' "$*" >>"{log.as_posix()}"\n{body}\n',
        encoding="utf-8",
        newline="\n",
    )
    return log


def test_a_deploy_runs_the_host_sweep_and_reports_it(harness):
    """#941: a deploy that checks out runs sweep.sh (with the deploy's Python) and puts its
    JSON line in its own as "sweep"; one that prints no JSON is an error there, and the
    deploy still stands."""
    log = _stand_in_sweep(harness)
    result = harness.deploy("v1", "--no-comment", extra_env={"STOCK_SWEEP": "on"})
    assert result.code == 0, result.out
    assert result.result["sweep"] == {
        "steps": ["sweep_removed:dir:/x/t1"],
        "error": None,
    }
    assert log.read_text(encoding="utf-8").split() == [
        "--python",
        Path(sys.executable).as_posix(),
    ]
    _stand_in_sweep(harness, "echo boom; exit 5")
    result = harness.deploy("v1", "--no-comment", extra_env={"STOCK_SWEEP": "on"})
    assert result.code == 0, result.out
    assert result.result["sweep"] == {
        "steps": [],
        "error": "sweep.sh 沒有印出 JSON（exit 5）",
    }


def test_codex_overlay_is_explicit(harness, tmp_path):
    login = tmp_path / "dedicated login"
    login.mkdir()
    result = harness.deploy("v1", "--no-comment", "--codex-home", str(login))
    assert result.code == 0, result.out
    commands = [c for c in harness.calls("docker") if c.startswith("compose -p")]
    assert commands and all("docker-compose.codex.yml" in c for c in commands)
    assert any("--entrypoint python scheduler" in c for c in commands)


def test_codex_login_refused_before_switch(harness, tmp_path):
    login = tmp_path / "dedicated login"
    login.mkdir()
    (harness.docker / "login_fails").touch()
    result = harness.deploy("v1", "--no-comment", "--codex-home", str(login))
    assert result.code == 1 and "ChatGPT" in result.out
    assert not any(" up -d " in c for c in harness.calls("docker"))
    assert not (harness.docker / "volume/deploy.json").exists()


# The morning window (#1618) --------------------------------------------------------------
# A trading day 08:10:00-08:50:00 Taipei, both ends included, is refused before the locks,
# the fetch and the build; the day is asked of the lock holder (morning_window.py calendar).


def calendar_calls(h: Harness) -> list[str]:
    return [c for c in h.calls("docker") if c.startswith("exec ") and " calendar " in c]


@pytest.mark.parametrize(
    "now",
    [
        "2026-12-16T08:10:00+08:00",
        "2026-12-16T08:15:00+08:00",
        "2026-12-16T08:21:00+08:00",
        "2026-12-16T08:45:16+08:00",
        "2026-12-16T08:50:00+08:00",
        # 12/16's deploy as deploy.json records it.
        "2026-12-16T00:45:16Z",
    ],
)
def test_a_trading_day_morning_refuses_the_deploy_and_changes_nothing(harness, now):
    harness.calendar(("2026-12-25", "closed"))
    before = harness.state()
    result = harness.deploy("v1", extra_env={"DEPLOY_NOW": now})
    assert_refused_unchanged(
        harness, before, result, "台北交易日 2026-12-16 08:10～08:50"
    )
    assert "下一個可部署時間：台北 2026-12-16 08:50:01 起" in result.out
    assert "讀不到休市表" not in result.out
    # Before the locks and the fetch: nothing but the version, ps and the calendar.
    assert not [c for c in harness.calls("git") if c.split()[2:3] == ["fetch"]]
    assert [c.split()[0] for c in harness.calls("docker")] == ["compose", "ps", "exec"]
    assert calendar_calls(harness) == [
        "exec -i c0ffee5c4ed01e7 python -X utf8 - calendar 2026-12-16 /data/stock.db"
    ]


@pytest.mark.parametrize(
    "now",
    [
        "2026-12-16T08:09:59+08:00",
        "2026-12-16T08:50:01+08:00",
        # Saturday and Sunday mornings.
        "2026-12-19T08:30:00+08:00",
        "2026-12-20T08:30:00+08:00",
    ],
)
def test_outside_the_window_or_on_a_weekend_the_deploy_runs(harness, now):
    result = harness.deploy("v1", "--no-comment", extra_env={"DEPLOY_NOW": now})
    assert result.code == 0, result.out
    assert harness.record["tag"] == "v1"
    # Nothing to ask: not inside the window on a Monday to Friday.
    assert calendar_calls(harness) == []


def test_a_holiday_morning_deploys(harness):
    # 2026-12-16 marked closed in the stored calendar, as a typhoon day would not be.
    harness.calendar(("2026-12-16", "closed"))
    result = harness.deploy(
        "v1", "--no-comment", extra_env={"DEPLOY_NOW": "2026-12-16T08:30:00+08:00"}
    )
    assert result.code == 0, result.out
    assert harness.record["tag"] == "v1"
    # Asked once: the check after the build reuses the day's answer.
    assert len(calendar_calls(harness)) == 1


@pytest.mark.parametrize(
    "setup,unreadable",
    [
        # notify's rule: a weekday not marked closed is a session.
        (lambda h: h.calendar(("2026-12-17", "closed")), False),
        (lambda h: h.calendar(("2026-12-16", "unknown")), False),
        # No calendar table, or the exec fails: counted as a trading day.
        (lambda h: None, True),
        (lambda h: (h.docker / "calendar_fails").touch(), True),
    ],
    ids=["other-day-closed", "unknown", "no-table", "exec-fails"],
)
def test_a_day_not_marked_closed_or_unreadable_is_a_trading_day(
    harness, setup, unreadable
):
    setup(harness)
    before = harness.state()
    result = harness.deploy("v1", extra_env={"DEPLOY_NOW": "2026-12-16T08:30:00+08:00"})
    assert_refused_unchanged(harness, before, result, "08:10～08:50")
    assert ("讀不到休市表，當交易日" in result.out) is unreadable


def test_with_no_api_or_scheduler_running_the_window_is_not_asked(harness):
    """Nothing runs, so nothing can be killed, and there is no container to ask."""
    harness.containers()
    result = harness.deploy(
        "v1", "--no-comment", extra_env={"DEPLOY_NOW": "2026-12-16T08:30:00+08:00"}
    )
    assert result.code == 0, result.out
    assert calendar_calls(harness) == []


def test_a_build_that_ends_inside_the_window_is_refused_before_any_container_changes(
    harness,
):
    """Started at 08:09:59, the build ends at 08:16: refused after it, as the DB revision
    check refuses, so the night job at 08:15 is not killed."""
    delay_after(
        harness,
        BUILD_END,
        'now_args=("2026-12-16T08:16:00+08:00")',
    )
    before = harness.state()
    result = harness.deploy("v1", extra_env={"DEPLOY_NOW": "2026-12-16T08:09:59+08:00"})
    assert_refused_after_build(harness, before, result, "08:10～08:50")
    assert len(calendar_calls(harness)) == 1


@pytest.mark.parametrize(
    "line,text",
    [
        # The host Python fails the second time: the checkout is on the tag by then.
        ('now_args=("2026-12-16T08:30:00")', "讀不到台北時間"),
        # Its answer is not one the script knows: not taken for outside (odd_python
        # answers the window check so and runs the real Python for the rest).
        ('python="$FAKE_BIN/odd_python"', "讀不懂早上時段的檢查結果"),
    ],
    ids=["window-fails", "unknown-answer"],
)
def test_a_window_check_that_fails_after_the_build_puts_the_checkout_back(
    harness, line, text
):
    """#1618 review: after the build any failure of the check goes through refuse_built,
    never exit 2 with the checkout left on the tag."""
    odd = harness.bin / "odd_python"
    odd.write_text(
        "#!/usr/bin/env bash\n"
        '[ "$4" = window ] && { echo "maybe 2026-12-16"; exit 0; }\n'
        'exec "$FAKE_PYTHON" "$@"\n',
        encoding="utf-8",
        newline="\n",
    )
    odd.chmod(0o755)
    delay_after(harness, BUILD_END, line)
    before = harness.state()
    result = harness.deploy("v1")
    assert_refused_after_build(harness, before, result, text)


def test_a_holder_that_never_answers_the_calendar_counts_as_a_trading_day(harness):
    (harness.docker / "calendar_hangs").touch()
    before = harness.state()
    started = time.monotonic()
    result = harness.deploy(
        "v1",
        extra_env={
            "DEPLOY_NOW": "2026-12-16T08:30:00+08:00",
            "DEPLOY_LOCK_WAIT": "2",
        },
    )
    assert time.monotonic() - started < 30
    assert_refused_unchanged(harness, before, result, "2 秒內沒有回答休市表，當交易日")


def test_the_test_clock_is_printed_and_a_bad_one_exits_64(harness):
    result = harness.deploy("v1", "--no-comment")
    assert result.code == 0, result.out
    assert f"測試時鐘 DEPLOY_NOW={OUTSIDE_WINDOW}" in result.out
    before = harness.state()
    for bad in ("2026-12-16T08:30:00", "tomorrow"):
        result = harness.deploy("v1", extra_env={"DEPLOY_NOW": bad})
        assert result.code == 64, result.out
        assert "DEPLOY_NOW 要是含時區的 ISO 時間" in result.out
    assert harness.state() == before


def test_without_the_test_clock_the_real_one_is_read(harness):
    result = harness.deploy("v1", "--no-comment", extra_env={"DEPLOY_NOW": None})
    assert "測試時鐘" not in result.out
    # The real clock may be inside the window on a trading day: refused for that alone.
    if result.code:
        assert result.code == 1 and "08:10～08:50" in result.out, result.out
    else:
        assert harness.record["tag"] == "v1"
