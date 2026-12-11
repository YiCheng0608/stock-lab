"""Keep codebase-memory's runtime files out of macOS's tmp_cleaner (Issue #1477).

/usr/libexec/tmp_cleaner runs at 0:00 and deletes the regular files under /tmp whose atime,
mtime and ctime are all more than 3 days old. codebase-memory 0.10.8 keeps its daemon's
flock files in /private/tmp/cbm-daemon-<uid>/ and never touches their times, so a cohort
lock deleted under a running daemon leaves that daemon "pre-cohort/unknown" and the master
index steps refused (#1469). tools/ops/cbm_lock_touch.sh `touch -c`es the regular files
that are already there: no file created or deleted, the inode kept, sockets and symlinks
left alone (the engine checks a socket's ctime; a symlink's target is not ours).

Only temporary directories are used: CBM_RUNTIME_DIR points the script at one, the files'
atime/mtime are set into the past with os.utime, and HOME and launchctl are fakes for
install/uninstall. The real /private/tmp/cbm-daemon-* is never read.
"""

from __future__ import annotations

import os
import plistlib
import socket
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "ops" / "cbm_lock_touch.sh"
LABEL = "com.stock-lab.cbm-lock-touch"

pytestmark = pytest.mark.skipif(os.name == "nt", reason="a macOS host tool; POSIX sh")

# Ten days ago: older than tmp_cleaner's 3 days on both atime and mtime.
OLD = time.time() - 10 * 86400

# The regular files codebase-memory 0.10.8 keeps there (strings of the binary; upstream
# src/daemon/version_cohort.c, src/daemon/ipc.c, src/foundation/lock_registry.c).
REGULAR = (
    "cbm-version-cohort-admission-v1.lock",
    "cbm-version-cohort-daemon-v1.lock",
    "cbm-version-cohort-lifetime-v1.lock",
    "cbm-version-cohort-maintenance-v1.lock",
    "cbm-c888acc3ae367a1e.lock",
    "cbm-c888acc3ae367a1e.lifetime.lock",
    "cbm-c888acc3ae367a1e.startup-v2.lock",
    "cbm-c888acc3ae367a1e.sock.identity",
    "cbm-0ea9ebaa.turn",
    "cbm-0ea9ebaa.rw",
)


def _run(env: dict[str, str], *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["sh", str(SCRIPT), *args],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def _env(tmp_path: Path, **extra: str) -> dict[str, str]:
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(tmp_path / "home"),
        "CBM_RUNTIME_DIR": str(tmp_path / "tmp"),
        "LC_ALL": "C",
    }
    env.update(extra)
    return env


def _runtime(tmp_path: Path) -> Path:
    runtime = tmp_path / "tmp" / f"cbm-daemon-{os.getuid()}"
    runtime.mkdir(parents=True, mode=0o700)
    return runtime


def _old_file(path: Path, content: bytes = b"") -> os.stat_result:
    path.write_bytes(content)
    path.chmod(0o600)
    os.utime(path, (OLD, OLD))
    return path.stat()


def _unix_socket(directory: Path, name: str) -> socket.socket:
    # Bound by a relative name: the pytest tmp path can be longer than sun_path allows.
    here = os.getcwd()
    os.chdir(directory)
    try:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.bind(name)
    finally:
        os.chdir(here)
    return sock


def test_touches_every_regular_file_in_place(tmp_path):
    runtime = _runtime(tmp_path)
    before = {name: _old_file(runtime / name) for name in REGULAR}
    payload = b'{"pid":30895,"build":"1d5b7925"}'
    before["cbm-version-cohort-lifetime-v1.lock"] = _old_file(
        runtime / "cbm-version-cohort-lifetime-v1.lock", payload
    )
    start = time.time() - 5

    result = _run(_env(tmp_path))

    assert result.returncode == 0, result.stderr
    for name, old in before.items():
        new = (runtime / name).stat()
        assert new.st_ino == old.st_ino, name
        assert new.st_mtime >= start and new.st_atime >= start, name
        assert (new.st_mode & 0o7777) == 0o600 and new.st_nlink == 1, name
        assert f"touched {name} inode={old.st_ino}" in result.stdout
    assert (runtime / "cbm-version-cohort-lifetime-v1.lock").read_bytes() == payload
    assert (runtime / "cbm-version-cohort-admission-v1.lock").read_bytes() == b""
    assert sorted(p.name for p in runtime.iterdir()) == sorted(REGULAR)
    assert (
        f"done dir={runtime} touched={len(REGULAR)} skipped=0 failed=0" in result.stdout
    )


def test_leaves_sockets_symlinks_and_other_names_alone(tmp_path):
    runtime = _runtime(tmp_path)
    _old_file(runtime / "cbm-version-cohort-daemon-v1.lock")
    sock = _unix_socket(runtime, "cbm-c888acc3ae367a1e.sock")
    try:
        sock_before = (runtime / "cbm-c888acc3ae367a1e.sock").stat()
        outside = tmp_path / "outside.lock"
        outside_before = _old_file(outside)
        (runtime / "cbm-elsewhere.lock").symlink_to(outside)
        other_before = _old_file(runtime / "not-cbm.lock")
        time.sleep(1.1)

        result = _run(_env(tmp_path))

        assert result.returncode == 0, result.stderr
        sock_after = (runtime / "cbm-c888acc3ae367a1e.sock").stat()
        assert sock_after.st_ctime_ns == sock_before.st_ctime_ns
        assert sock_after.st_mtime_ns == sock_before.st_mtime_ns
        assert outside.stat().st_mtime_ns == outside_before.st_mtime_ns
        assert (runtime / "not-cbm.lock").stat().st_mtime_ns == other_before.st_mtime_ns
        assert "skipped cbm-c888acc3ae367a1e.sock (not a regular file)" in result.stdout
        assert "skipped cbm-elsewhere.lock (not a regular file)" in result.stdout
        assert "not-cbm" not in result.stdout
        assert f"done dir={runtime} touched=1 skipped=2 failed=0" in result.stdout
    finally:
        sock.close()


def test_a_missing_runtime_dir_is_not_created(tmp_path):
    result = _run(_env(tmp_path))

    assert result.returncode == 0, result.stderr
    runtime = tmp_path / "tmp" / f"cbm-daemon-{os.getuid()}"
    assert f"no runtime dir {runtime}" in result.stdout
    assert not (tmp_path / "tmp").exists()


def test_an_empty_runtime_dir_touches_nothing(tmp_path):
    runtime = _runtime(tmp_path)

    result = _run(_env(tmp_path))

    assert result.returncode == 0, result.stderr
    assert list(runtime.iterdir()) == []
    assert f"done dir={runtime} touched=0 skipped=0 failed=0" in result.stdout


def test_defaults_to_private_tmp_without_cbm_runtime_dir(tmp_path):
    env = _env(tmp_path)
    del env["CBM_RUNTIME_DIR"]

    result = _run(env, "--print-dir")

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == f"/private/tmp/cbm-daemon-{os.getuid()}"


def test_an_unknown_argument_fails_without_touching(tmp_path):
    runtime = _runtime(tmp_path)
    old = _old_file(runtime / "cbm-version-cohort-daemon-v1.lock")

    result = _run(_env(tmp_path), "--bogus")

    assert result.returncode == 2
    assert "usage" in result.stderr
    assert (
        runtime / "cbm-version-cohort-daemon-v1.lock"
    ).stat().st_mtime_ns == old.st_mtime_ns


FAKE_LAUNCHCTL = """#!/bin/sh
printf '%s\\n' "$*" >>"$FAKE_DIR/launchctl.log"
case "$1" in
  bootout) exit "${FAKE_BOOTOUT_RC:-0}" ;;
  bootstrap) exit "${FAKE_BOOTSTRAP_RC:-0}" ;;
esac
exit 0
"""


def _fake_bin(tmp_path: Path, **extra: str) -> dict[str, str]:
    fake = tmp_path / "fake"
    fake.mkdir()
    launchctl = fake / "launchctl"
    launchctl.write_text(FAKE_LAUNCHCTL)
    launchctl.chmod(0o755)
    return _env(
        tmp_path,
        PATH=f"{fake}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        FAKE_DIR=str(fake),
        **extra,
    )


def test_install_copies_the_script_and_loads_the_agent(tmp_path):
    env = _fake_bin(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    env["FAKE_BOOTOUT_RC"] = "3"  # not loaded yet: bootout fails and install goes on

    result = _run(env, "install")

    assert result.returncode == 0, result.stderr
    copy = home / ".local" / "share" / "stock-lab" / "cbm_lock_touch.sh"
    assert copy.read_bytes() == SCRIPT.read_bytes()
    assert os.access(copy, os.X_OK)
    plist_path = home / "Library" / "LaunchAgents" / f"{LABEL}.plist"
    with plist_path.open("rb") as fh:
        plist = plistlib.load(fh)
    assert plist["Label"] == LABEL
    assert plist["ProgramArguments"] == ["/bin/sh", str(copy)]
    assert plist["RunAtLoad"] is True
    assert plist["StartCalendarInterval"] == [
        {"Hour": 12, "Minute": 0},
        {"Hour": 23, "Minute": 45},
    ]
    log = str(home / "Library" / "Logs" / "stock-lab" / "cbm-lock-touch.log")
    assert plist["StandardOutPath"] == log and plist["StandardErrorPath"] == log
    assert (home / "Library" / "Logs" / "stock-lab").is_dir()
    assert "CBM_RUNTIME_DIR" not in plist.get("EnvironmentVariables", {})
    uid = os.getuid()
    calls = (tmp_path / "fake" / "launchctl.log").read_text().splitlines()
    assert calls == [f"bootout gui/{uid}/{LABEL}", f"bootstrap gui/{uid} {plist_path}"]


def test_install_twice_replaces_the_loaded_agent(tmp_path):
    env = _fake_bin(tmp_path)
    (tmp_path / "home").mkdir()
    assert _run(env, "install").returncode == 0

    result = _run(env, "install")

    assert result.returncode == 0, result.stderr
    calls = (tmp_path / "fake" / "launchctl.log").read_text().splitlines()
    assert [c.split()[0] for c in calls] == [
        "bootout",
        "bootstrap",
        "bootout",
        "bootstrap",
    ]


def test_uninstall_unloads_and_removes_only_its_own_files(tmp_path):
    env = _fake_bin(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    assert _run(env, "install").returncode == 0
    runtime = _runtime(tmp_path)
    lock = _old_file(runtime / "cbm-version-cohort-daemon-v1.lock")
    (tmp_path / "fake" / "launchctl.log").unlink()

    result = _run(env, "uninstall")

    assert result.returncode == 0, result.stderr
    assert not (home / "Library" / "LaunchAgents" / f"{LABEL}.plist").exists()
    assert not (home / ".local" / "share" / "stock-lab" / "cbm_lock_touch.sh").exists()
    assert (runtime / "cbm-version-cohort-daemon-v1.lock").stat().st_ino == lock.st_ino
    calls = (tmp_path / "fake" / "launchctl.log").read_text().splitlines()
    assert calls == [f"bootout gui/{os.getuid()}/{LABEL}"]


def test_a_file_not_owned_is_skipped_with_its_own_reason():
    # A test cannot create a file it does not own without root, and `[ -O ]` is a shell
    # builtin no fake on PATH replaces; so the reason and its order are read off the script.
    text = SCRIPT.read_text()
    assert 'echo "skipped $name (not owned)"' in text
    assert text.index('[ ! -O "$path" ]') > text.index('[ ! -f "$path" ]')


# A fake touch first on PATH, for the failure paths of the real one.
FAKE_TOUCH = """#!/bin/sh
for last; do :; done
case "$FAKE_TOUCH_MODE" in
  fail) echo "touch: $last: Operation not permitted" >&2; exit 1 ;;
  replace) : >"$last.new"; chmod 600 "$last.new"; mv -f "$last.new" "$last" ;;
  remove) rm -f "$last" ;;
esac
exit 0
"""


def _fake_touch(tmp_path: Path, mode: str) -> dict[str, str]:
    fake = tmp_path / "faketouch"
    fake.mkdir()
    touch = fake / "touch"
    touch.write_text(FAKE_TOUCH)
    touch.chmod(0o755)
    return _env(
        tmp_path,
        PATH=f"{fake}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        FAKE_TOUCH_MODE=mode,
    )


def test_an_inode_changed_by_the_touch_fails(tmp_path):
    runtime = _runtime(tmp_path)
    old = _old_file(runtime / "cbm-version-cohort-daemon-v1.lock")

    result = _run(_fake_touch(tmp_path, "replace"))

    new = (runtime / "cbm-version-cohort-daemon-v1.lock").stat().st_ino
    assert new != old.st_ino
    assert result.returncode == 1
    line = f"failed cbm-version-cohort-daemon-v1.lock (inode {old.st_ino} -> {new})"
    assert line in result.stdout
    assert f"done dir={runtime} touched=0 skipped=0 failed=1" in result.stdout


def test_a_failed_touch_fails(tmp_path):
    runtime = _runtime(tmp_path)
    _old_file(runtime / "cbm-version-cohort-daemon-v1.lock")

    result = _run(_fake_touch(tmp_path, "fail"))

    assert result.returncode == 1
    assert "failed cbm-version-cohort-daemon-v1.lock (touch)" in result.stdout
    assert "Operation not permitted" in result.stderr
    assert f"done dir={runtime} touched=0 skipped=0 failed=1" in result.stdout


def test_a_file_gone_before_the_touch_is_not_a_failure(tmp_path):
    runtime = _runtime(tmp_path)
    _old_file(runtime / "cbm-version-cohort-daemon-v1.lock")

    result = _run(_fake_touch(tmp_path, "remove"))

    assert result.returncode == 0, result.stdout
    assert "gone cbm-version-cohort-daemon-v1.lock" in result.stdout
    assert f"done dir={runtime} touched=0 skipped=0 failed=0" in result.stdout
    assert list(runtime.iterdir()) == []


def test_a_symlinked_runtime_dir_is_not_followed(tmp_path):
    target = tmp_path / "elsewhere"
    target.mkdir(mode=0o700)
    old = _old_file(target / "cbm-version-cohort-daemon-v1.lock")
    (tmp_path / "tmp").mkdir()
    runtime = tmp_path / "tmp" / f"cbm-daemon-{os.getuid()}"
    runtime.symlink_to(target)

    result = _run(_env(tmp_path))

    assert result.returncode == 0, result.stderr
    assert f"no runtime dir {runtime}" in result.stdout
    after = (target / "cbm-version-cohort-daemon-v1.lock").stat()
    assert after.st_mtime_ns == old.st_mtime_ns


def test_a_failed_bootstrap_fails_the_install(tmp_path):
    env = _fake_bin(tmp_path)
    (tmp_path / "home").mkdir()
    env["FAKE_BOOTSTRAP_RC"] = "5"

    result = _run(env, "install")

    assert result.returncode == 1
    plist = tmp_path / "home" / "Library" / "LaunchAgents" / f"{LABEL}.plist"
    assert (
        f"launchctl bootstrap gui/{os.getuid()} {plist} failed; run install again"
        in (result.stderr)
    )
    assert "installed" not in result.stdout


@pytest.mark.parametrize("command", ["install", "uninstall"])
def test_an_empty_home_is_refused(tmp_path, command):
    env = _fake_bin(tmp_path, HOME="")

    result = _run(env, command)

    assert result.returncode == 2
    assert f"HOME is empty; refusing to {command}" in result.stderr
    assert not (tmp_path / "fake" / "launchctl.log").exists()


def _ops_copy(tmp_path: Path, change: dict | None) -> Path:
    """The script beside a copy of the workflow settings (change applied; None removes
    the file), so install names its agent after that copy's github_repo (#1514)."""
    import json
    import shutil

    ops = tmp_path / "repo" / "tools" / "ops"
    ops.mkdir(parents=True)
    for name in ("cbm_lock_touch.sh", "workflow_config.py", "workflow.json"):
        shutil.copyfile(ROOT / "tools" / "ops" / name, ops / name)
    if change is None:
        (ops / "workflow.json").unlink()
    else:
        data = json.loads((ops / "workflow.json").read_text(encoding="utf-8"))
        data.update(change)
        (ops / "workflow.json").write_text(json.dumps(data), encoding="utf-8")
    return ops / "cbm_lock_touch.sh"


def test_the_names_come_from_github_repo(tmp_path):
    """#1514: the label, the copy's directory and the log's are named after the
    settings' github_repo; stock-lab's are the ones above (LABEL), another repo's its own."""
    script = _ops_copy(tmp_path, {"github_repo": "other-repo"})
    env = _fake_bin(tmp_path)
    home = tmp_path / "home"
    home.mkdir()

    result = subprocess.run(
        ["sh", str(script), "install"], env=env, capture_output=True, text=True
    )

    assert result.returncode == 0, result.stderr
    label = "com.other-repo.cbm-lock-touch"
    plist_path = home / "Library" / "LaunchAgents" / f"{label}.plist"
    with plist_path.open("rb") as fh:
        plist = plistlib.load(fh)
    copy = home / ".local" / "share" / "other-repo" / "cbm_lock_touch.sh"
    assert plist["Label"] == label and plist["ProgramArguments"] == [
        "/bin/sh",
        str(copy),
    ]
    assert copy.is_file()
    log = str(home / "Library" / "Logs" / "other-repo" / "cbm-lock-touch.log")
    assert plist["StandardOutPath"] == log
    assert not (home / ".local" / "share" / "stock-lab").exists()
    result = subprocess.run(
        ["sh", str(script), "uninstall"], env=env, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr
    assert not plist_path.exists() and not copy.exists()
    calls = (tmp_path / "fake" / "launchctl.log").read_text().splitlines()
    assert calls[-1] == f"bootout gui/{os.getuid()}/{label}"


@pytest.mark.parametrize("command", ["install", "uninstall"])
def test_settings_it_cannot_read_stop_install_and_uninstall(tmp_path, command):
    script = _ops_copy(tmp_path, None)
    env = _fake_bin(tmp_path)
    (tmp_path / "home").mkdir()

    result = subprocess.run(
        ["sh", str(script), command], env=env, capture_output=True, text=True
    )

    assert result.returncode == 2
    assert "流程設定讀不到" in result.stderr and "workflow.json" in result.stderr
    assert f"refusing to {command}" in result.stderr
    assert not (tmp_path / "fake" / "launchctl.log").exists()
    assert not list((tmp_path / "home").rglob("*"))
