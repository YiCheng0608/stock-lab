"""The event monitor's host runner on macOS (Issue #1509): tools/ops/monitor_runner.sh.

install writes a launchd agent that keeps the release checkout's monitor.sh resident,
uninstall removes it, status reports it, trial runs one poll as the agent would into a
temporary queue, and run (what launchd starts) gives the monitor the GH_TOKEN line of the
release checkout's env file and nothing else. Everything here is a fake: HOME, launchctl,
gh, orca and docker (test_coordinator_scripts.py's harness), the env file
(MONITOR_RUNNER_TOKEN_FILE). No launchd agent is installed and no real queue is read.
"""

from __future__ import annotations

import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from test_coordinator_scripts import BASH, OPS, Harness
from test_event_monitor import _comment, _coordinator, _pr, _worktrees

pytestmark = pytest.mark.skipif(
    os.name == "nt" or BASH is None, reason="a macOS host tool; bash and POSIX paths"
)

REPO_NAME = json.loads((OPS / "workflow.json").read_text(encoding="utf-8"))[
    "github_repo"
]
LABEL = f"com.{REPO_NAME}.monitor"
TOKEN = "ghp_fakeTOKENvalue0123456789abcdefABCDEF"

# launchctl: each call in <fake>/launchctl_calls.log; print answers <fake>/launchctl_print.txt
# (exit 113, "Could not find service", without one).
FAKE_LAUNCHCTL = r"""#!/usr/bin/env bash
printf '%s\n' "$*" >>"$FAKE_DIR/launchctl_calls.log"
case "$1" in
  print)
    [ -f "$FAKE_DIR/launchctl_print.txt" ] || { echo "Could not find service" >&2; exit 113; }
    cat "$FAKE_DIR/launchctl_print.txt" ;;
esac
exit 0
"""
# gh's hook: the token gh got, and every command line on the machine while it ran.
GH_HOOK = r"""printf '%s\n' "${GH_TOKEN:-<none>}" >>"$FAKE_DIR/gh_token_seen.txt"
if [ -d /proc/self ]; then
  for f in /proc/[0-9]*/cmdline; do tr '\0' ' ' <"$f" 2>/dev/null; echo; done >>"$FAKE_DIR/cmdlines.txt"
fi
"""


@pytest.fixture
def h(tmp_path) -> Harness:
    h = Harness(tmp_path)
    shutil.copyfile(OPS / "monitor_runner.sh", h.ops / "monitor_runner.sh")
    launchctl = h.bin / "launchctl"
    launchctl.write_text(FAKE_LAUNCHCTL, encoding="utf-8", newline="\n")
    launchctl.chmod(0o755)
    h.answer("gh_pr_list", [_pr()])
    h.answer("gh_comments", [_comment(9, "2026-10-25T11:50:00Z")])
    h.answer("orca_worktree_list", _worktrees("task/316-a"))
    h.answer("orca_terminal_list", {"ok": True, "result": {"terminals": []}})
    h.write("gh_pr_list.hook", GH_HOOK)
    _coordinator(h, "2026-10-25T11:55:00Z")
    _env_file(h, f'GH_TOKEN="{TOKEN}"\n')
    return h


def _env_file(h: Harness, text: str) -> Path:
    path = h.root / "auth" / "release.env"
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        "STOCK_WAKE_TOKEN=other-value-not-for-the-monitor-0123456789\n" + text,
        encoding="utf-8",
    )
    return path


def _runner(h: Harness, *args: str, **env: str) -> subprocess.CompletedProcess:
    base = {
        "STOCK_RELEASE_DIR": h.repo.as_posix(),
        "MONITOR_RUNNER_TOKEN_FILE": (h.root / "auth" / "release.env").as_posix(),
        "MONITOR_RUNNER_PASS": "FAKE_DIR FAKE_BIN SANDBOX STOCK_DATA_DIR",
    }
    return h.run("monitor_runner.sh", *args, **{**base, **env})


def _plist(h: Harness) -> dict:
    path = h.home / "Library" / "LaunchAgents" / f"{LABEL}.plist"
    with path.open("rb") as f:
        return plistlib.load(f)


def _no_token_anywhere(h: Harness, *texts: str) -> None:
    for text in texts:
        assert TOKEN not in text
    for path in [*h.home.rglob("*"), *h.data.rglob("*")]:
        if path.is_file():
            assert TOKEN.encode() not in path.read_bytes(), path


def test_install_writes_a_resident_agent_of_the_release_checkout(h: Harness) -> None:
    """AC-1: the plist runs the release checkout's runner (its monitor.sh), resident and
    started again, with a PATH that has bash, Python, timeout, gh, orca and docker; the
    label comes from the settings. Run twice, it replaces the agent. The release
    checkout is not the checkout install runs from."""
    release = h.root / "release"
    (release / "tools" / "ops").mkdir(parents=True)
    for name in ("monitor_runner.sh", "monitor.sh"):
        shutil.copyfile(h.ops / name, release / "tools" / "ops" / name)
    for _ in range(2):
        result = _runner(h, "install", STOCK_RELEASE_DIR=release.as_posix())
        assert result.returncode == 0, result.stdout + result.stderr
    doc = _plist(h)
    assert doc["Label"] == LABEL
    program = doc["ProgramArguments"]
    assert program[0] == BASH or Path(program[0]).name == "bash"
    assert program[1:3] == [
        (release / "tools" / "ops" / "monitor_runner.sh").as_posix(),
        "run",
    ]
    assert program[program.index("--data-dir") + 1] == h.data.as_posix()
    assert program[program.index("--orca") + 1] == (h.bin / "orca").as_posix()
    assert doc["KeepAlive"] is True and doc["RunAtLoad"] is True
    # #1613: not Background, whose throttled CPU and disk ran the orca calls into their
    # timeouts on a host short of memory.
    assert doc["ProcessType"] == "Interactive"
    path = doc["EnvironmentVariables"]["PATH"].split(":")
    for tool in ("gh", "orca", "docker"):
        assert h.bin.as_posix() in path, tool
    assert str(Path(program[program.index("--python") + 1]).parent) in path
    assert str(Path(program[0]).parent) in path
    assert (
        doc["StandardOutPath"]
        == (h.home / "Library" / "Logs" / REPO_NAME / "monitor-runner.log").as_posix()
    )
    uid = os.getuid()
    plist = (h.home / "Library" / "LaunchAgents" / f"{LABEL}.plist").as_posix()
    assert (
        h.calls("launchctl")
        == [
            f"bootout gui/{uid}/{LABEL}",
            f"bootstrap gui/{uid} {plist}",
        ]
        * 2
    )
    _no_token_anywhere(h, result.stdout, result.stderr)
    # Nothing written into the release checkout (deploy.sh refuses untracked files).
    assert sorted(p.name for p in release.rglob("*") if p.is_file()) == [
        "monitor.sh",
        "monitor_runner.sh",
    ]


def test_install_refuses_without_a_tool_the_agent_needs(h: Harness) -> None:
    """orca, which no system directory has (a CI runner has a real docker and gh), and
    not the app bundle's either (a Mac with Orca has one)."""
    (h.bin / "orca").unlink()
    path = os.pathsep.join(
        d
        for d in os.environ.get("PATH", "").split(os.pathsep)
        if d and not (Path(d) / "orca").exists()
    )
    result = _runner(
        h,
        "install",
        PATH=f"{h.bin}{os.pathsep}{path}",
        MONITOR_RUNNER_ORCA_APP=(h.root / "no-app" / "orca").as_posix(),
    )
    assert result.returncode == 1
    assert "找不到 orca" in result.stderr
    assert not (h.home / "Library" / "LaunchAgents").exists()
    assert h.calls("launchctl") == []


def test_install_refuses_a_release_checkout_without_the_runner(h: Harness) -> None:
    release = h.root / "old-release"
    (release / "tools" / "ops").mkdir(parents=True)
    result = _runner(h, "install", STOCK_RELEASE_DIR=release.as_posix())
    assert (
        result.returncode == 1 and "沒有 tools/ops/monitor_runner.sh" in result.stderr
    )
    assert h.calls("launchctl") == []


def test_uninstall_boots_the_agent_out_and_removes_the_plist(h: Harness) -> None:
    assert _runner(h, "install").returncode == 0
    log = h.home / "Library" / "Logs" / REPO_NAME / "monitor-runner.log"
    log.write_text("kept\n", encoding="utf-8")
    result = _runner(h, "uninstall")
    assert result.returncode == 0, result.stderr
    assert not (h.home / "Library" / "LaunchAgents" / f"{LABEL}.plist").exists()
    assert h.calls("launchctl")[-1] == f"bootout gui/{os.getuid()}/{LABEL}"
    assert log.read_text(encoding="utf-8") == "kept\n"
    # Again: nothing to remove, still 0.
    assert _runner(h, "uninstall").returncode == 0


def test_status_says_how_the_agent_is(h: Harness) -> None:
    result = _runner(h, "status")
    assert result.returncode == 1 and "沒有安裝" in result.stdout
    assert _runner(h, "install").returncode == 0
    result = _runner(h, "status")
    assert result.returncode == 3 and "state=未載入" in result.stdout
    h.write(
        "launchctl_print.txt",
        f"gui/501/{LABEL} = {{\n\tstate = running\n\tpid = 4321\n\truns = 2\n"
        "\tlast exit code = 0\n}\n",
    )
    result = _runner(h, "status")
    assert result.returncode == 0, result.stdout
    assert "state=running" in result.stdout and "pid = 4321" in result.stdout
    assert "monitor：沒有心跳" in result.stdout
    assert "ProcessType" not in result.stdout


def test_status_says_an_agent_of_another_process_type_is_installed_again(
    h: Harness,
) -> None:
    """#1613: a plist written before (ProcessType Background) is named, with what to do;
    a deploy alone does not change the plist."""
    assert _runner(h, "install").returncode == 0
    path = h.home / "Library" / "LaunchAgents" / f"{LABEL}.plist"
    doc = _plist(h)
    doc["ProcessType"] = "Background"
    with open(path, "wb") as f:
        plistlib.dump(doc, f)
    out = _runner(h, "status").stdout
    assert (
        "主機 runner 的 ProcessType=Background，這版 install 寫 Interactive" in out
    ), out
    assert "monitor_runner.sh install" in out


def test_run_without_the_token_line_starts_no_monitor(h: Harness) -> None:
    """AC-1: an env file without GH_TOKEN: the reason in the runner log, no monitor, and
    the host's own gh login is not used instead."""
    _env_file(h, "GH_TOKEN=\n")
    result = _runner(h, "run", MONITOR_RUNNER_RETRY_S="0")
    assert result.returncode == 78
    assert "no_token 認證檔沒有 GH_TOKEN 列，不啟動 monitor" in result.stdout
    assert h.calls("gh") == []
    assert not (h.data / "logs" / "monitor.log").exists()


@pytest.mark.skipif(not Path("/proc/self").is_dir(), reason="reads /proc")
def test_run_gives_the_token_to_the_monitor_alone(h: Harness) -> None:
    """AC-1: run execs the resident monitor (--runner launchd) with the token in its
    environment: gh gets it; no command line, log or file has it."""
    logs = h.data / "logs"
    (h.fake / "gh_pr_list.hook").write_text(
        GH_HOOK + f'touch "{(logs / "monitor.stop").as_posix()}"\n', encoding="utf-8"
    )
    result = _runner(h, "run", MONITOR_SLEEP="1")
    assert result.returncode == 0, result.stdout + result.stderr
    assert (h.fake / "gh_token_seen.txt").read_text("utf-8").split() == [TOKEN]
    cmdlines = (h.fake / "cmdlines.txt").read_text("utf-8")
    assert "monitor.sh --interval 60 --runner launchd" in cmdlines
    _no_token_anywhere(h, cmdlines, result.stdout, result.stderr)
    log = (logs / "monitor.log").read_text("utf-8")
    assert " runner=launchd host=" in log and " stopped " in log


def test_trial_polls_into_a_temporary_queue(h: Harness) -> None:
    """AC-1: the trial runs one record-only poll with the agent's PATH and token into a
    temporary directory; the queue directory and its lock are not touched. It says
    whether gh, orca and the event source answered (here docker has no container). The
    token is on no command line: not an env's (#1509 review), nor any while gh runs."""
    logs = h.data / "logs"
    before = {p: p.read_bytes() for p in logs.rglob("*") if p.is_file()}
    env = h.bin / "env"
    env.write_text(
        '#!/bin/sh\nprintf \'%s \' "$@" >>"$FAKE_DIR/env_argv.txt"\nexec /usr/bin/env "$@"\n',
        encoding="utf-8",
        newline="\n",
    )
    env.chmod(0o755)
    result = _runner(h, "trial")
    assert result.returncode == 1, result.stdout + result.stderr
    out = result.stdout
    assert "gh：通" in out and "orca worktree：通" in out and "orca terminal：通" in out
    # What each call took (#1613).
    assert re.search(
        r"^耗時：poll_s=\d+\.\d\d .*\bgh_pr_list=\d+\.\d\d:ok\b", out, re.M
    ), out
    assert "事件來源 stock_lab_events：不通（RuntimeError: 容器不在" in out
    assert (h.fake / "gh_token_seen.txt").read_text("utf-8").split() == [TOKEN]
    after = {p: p.read_bytes() for p in logs.rglob("*") if p.is_file()}
    assert after == before and not (logs / "monitor.lock").exists()
    assert not list(h.temp.glob("monitor-trial.*"))
    seen = [h.fake / "env_argv.txt", h.fake / "cmdlines.txt"]
    _no_token_anywhere(
        h, out, result.stderr, *(f.read_text("utf-8") for f in seen if f.exists())
    )


def test_trial_says_what_does_not_answer(h: Harness) -> None:
    h.write("gh_pr_list.fail", "HTTP 401: Bad credentials")
    h.answer("orca_worktree_list", {"ok": False, "error": {"code": "down"}})
    result = _runner(h, "trial")
    assert result.returncode == 1
    assert "gh：不通（gh pr list: HTTP 401: Bad credentials）" in result.stdout
    assert "orca worktree：不通" in result.stdout


def test_trial_refuses_without_the_token_line(h: Harness) -> None:
    _env_file(h, "")
    result = _runner(h, "trial")
    assert result.returncode == 1 and "沒有 GH_TOKEN 列" in result.stderr
    assert h.calls("gh") == []


# --- #1514: the programs the event sources declare (HOST_PROGRAMS) ----------------------


def _sources(h: Harness, names: list[str]) -> None:
    path = h.ops / "workflow.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["event_sources"] = names
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def _source(h: Harness, name: str, extra: str = "") -> None:
    """An event source with no events and no status lines, and EXTRA."""
    (h.ops / f"{name}.py").write_text(
        "STATUS = ()\n"
        "def events(logs, origin, now):\n    return []\n"
        "def status(logs):\n    return {}\n" + extra,
        encoding="utf-8",
    )


def _without(h: Harness, *programs: str) -> str:
    """A PATH with the fakes but none of PROGRAMS: not the fake's, nor a real one. A
    directory that has one (a CI runner's /usr/bin has docker beside bash) is replaced by
    one of symlinks to everything else in it."""
    for program in programs:
        (h.bin / program).unlink(missing_ok=True)
    dirs = [str(h.bin)]
    for n, d in enumerate(os.environ.get("PATH", "").split(os.pathsep)):
        if not d or not Path(d).is_dir():
            continue
        if any((Path(d) / program).exists() for program in programs):
            copy = h.root / f"path-{n}"
            copy.mkdir(exist_ok=True)
            for entry in Path(d).iterdir():
                if entry.name not in programs and not (copy / entry.name).exists():
                    (copy / entry.name).symlink_to(entry)
            d = str(copy)
        dirs.append(d)
    return os.pathsep.join(dirs)


@pytest.mark.parametrize("how", ["no-sources", "no-declaration"])
def test_without_a_source_that_declares_docker_none_is_asked_for(
    h: Harness, how: str
) -> None:
    """AC-5: docker is the event source's need, not the runner's: with no event source,
    or one that declares no HOST_PROGRAMS, install and trial do without it."""
    if how == "no-sources":
        _sources(h, [])
    else:
        _source(h, "quiet_source")
        _sources(h, ["quiet_source"])
    path = _without(h, "docker")
    trial = _runner(h, "trial", PATH=path)
    assert "找不到" not in trial.stderr, trial.stderr
    assert trial.returncode == 0, trial.stdout + trial.stderr
    assert "gh：通" in trial.stdout and "事件來源：通" in trial.stdout
    result = _runner(h, "install", PATH=path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "docker" not in json.dumps(_plist(h))


def test_install_refuses_without_the_docker_stock_labs_source_declares(
    h: Harness,
) -> None:
    """Under stock-lab's settings docker is still asked for, and the refusal says which
    source wants it."""
    path = _without(h, "docker")
    for command in ("install", "trial"):
        result = _runner(h, command, PATH=path)
        assert result.returncode == 1, command
        assert "找不到 docker（事件來源 stock_lab_events 要的）" in result.stderr
    assert not (h.home / "Library" / "LaunchAgents").exists()
    assert h.calls("launchctl") == []


@pytest.mark.parametrize(
    ("extra", "words"),
    [
        ("raise ImportError('boom')\n", "ImportError: boom"),
        ("HOST_PROGRAMS = 'docker'\n", "HOST_PROGRAMS 要是程式名的陣列"),
        ("HOST_PROGRAMS = ('docker; rm -rf x',)\n", "HOST_PROGRAMS 要是程式名的陣列"),
    ],
    ids=["import", "string", "not-a-name"],
)
def test_install_refuses_when_the_sources_cannot_be_asked(
    h: Harness, extra: str, words: str
) -> None:
    """A source that cannot be loaded, or whose HOST_PROGRAMS is not a list of program
    names: no agent is installed that may lack a program; the reason is on stderr."""
    _source(h, "broken_source", extra)
    _sources(h, ["stock_lab_events", "broken_source"])
    for command in ("install", "trial"):
        result = _runner(h, command)
        assert result.returncode == 1, command
        assert "問不到事件來源要的程式" in result.stderr, result.stderr
        assert "事件來源 broken_source" in result.stderr and words in result.stderr
    assert not (h.home / "Library" / "LaunchAgents").exists()
    assert h.calls("launchctl") == [] and h.calls("gh") == []


def test_stock_labs_agent_path_is_the_one_1509_wrote(h: Harness) -> None:
    """The directories of gh, docker and timeout in that order, then orca, bash, Python
    and the system's: an agent installed by #1509 has this PATH and need not be
    installed again. gh and docker are put in directories of their own to see the order."""
    dirs = {}
    for program in ("gh", "docker"):
        dirs[program] = h.root / f"bin-{program}"
        dirs[program].mkdir()
        (h.bin / program).rename(dirs[program] / program)
    path = os.pathsep.join(
        [str(dirs["gh"]), str(dirs["docker"]), str(h.bin), os.environ.get("PATH", "")]
    )
    result = _runner(h, "install", PATH=path)
    assert result.returncode == 0, result.stdout + result.stderr
    doc = _plist(h)
    program = doc["ProgramArguments"]
    timeout = shutil.which("timeout", path=path) or shutil.which("gtimeout", path=path)
    want = []
    for d in (
        str(dirs["gh"]),
        str(dirs["docker"]),
        str(Path(timeout).parent),
        str(h.bin),  # orca
        str(Path(program[0]).parent),
        str(Path(program[program.index("--python") + 1]).parent),
        "/usr/bin",
        "/bin",
        "/usr/sbin",
        "/sbin",
    ):
        if d not in want:
            want.append(d)
    assert doc["EnvironmentVariables"]["PATH"] == ":".join(want)


def test_the_sources_declare_what_the_host_runner_needs() -> None:
    """event_queue.py host-programs, the question install and trial ask: stock-lab's
    source needs docker."""
    result = subprocess.run(
        [sys.executable, "-X", "utf8", str(OPS / "event_queue.py"), "host-programs"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == "docker\tstock_lab_events\n"


@pytest.mark.parametrize("how", ["stock-lab", "no-sources"])
def test_without_timeout_or_gtimeout_the_refusal_names_it(h: Harness, how: str) -> None:
    """PR #1517 review must-fix 1: the core's timeout is the last name, after the sources'
    programs; missing with gtimeout too, install and trial say so (as #1509 did), not a
    bash error about want[]."""
    if how == "no-sources":
        _sources(h, [])
    path = _without(h, "timeout", "gtimeout")
    for command in ("install", "trial"):
        result = _runner(h, command, PATH=path)
        assert result.returncode == 1, (command, result.stdout + result.stderr)
        assert "找不到 gtimeout" in result.stderr, result.stderr
        assert "unbound variable" not in result.stderr
        assert "gtimeout（事件來源" not in result.stderr
    assert not (h.home / "Library" / "LaunchAgents").exists()
    assert h.calls("launchctl") == []


def test_a_host_with_gtimeout_alone_puts_its_directory_in_the_path(h: Harness) -> None:
    """#1514 決定 7623212061: coordinator_lib.sh defines timeout() on a host with gtimeout
    alone (MacPorts); the agent's PATH has gtimeout's directory and no ".", which the
    function's name made before."""
    real = shutil.which("timeout")
    assert real, "the test needs a timeout to wrap"
    path = _without(h, "timeout", "gtimeout")
    gt = h.root / "macports-bin"
    gt.mkdir()
    (gt / "gtimeout").write_text(
        f'#!/bin/sh\nexec "{real}" "$@"\n', encoding="utf-8", newline="\n"
    )
    (gt / "gtimeout").chmod(0o755)
    result = _runner(h, "install", PATH=f"{path}{os.pathsep}{gt}")
    assert result.returncode == 0, result.stdout + result.stderr
    dirs = _plist(h)["EnvironmentVariables"]["PATH"].split(":")
    assert "." not in dirs and "" not in dirs
    assert str(gt) in dirs
    assert dirs.index(str(gt)) == 1  # timeout's place: after gh's and docker's (h.bin)
