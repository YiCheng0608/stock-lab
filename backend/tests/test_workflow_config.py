"""tools/ops/workflow.json and its three loaders (Issue #1433, docs/ops/WORKFLOW_CONFIG.md).

The loaders run from a copy in tmp_path (the file is found beside the loader, never in the
current directory), so a broken or missing file is tried without touching the checkout's.
AC-1: each loader reads the values, lets the environment win, and fails on a broken file
or a missing key. AC-3: the hooks (turn_hook.cjs, compact_hook.sh) go on without blocking
when the file is broken or gone; a tool (commit.sh, slots.py) exits non-zero naming it.
"""

from __future__ import annotations

import importlib.util
import io
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
OPS = ROOT / "tools" / "ops"
CONFIG = json.loads((OPS / "workflow.json").read_text(encoding="utf-8"))
BASH = shutil.which("bash")
NODE = shutil.which("node")
LOADERS = (
    "workflow.json",
    "workflow_config.py",
    "workflow_config.sh",
    "workflow_config.cjs",
)
SID = "aaaaaaaa-1111-4111-8111-111111111111"
# The environment variables a loader reads; a run starts without any of them.
ENV_NAMES = (
    "STOCK_DATA_DIR",
    "STOCK_RELEASE_DIR",
    "WAKE_LISTENER_PORT",
    "STOCK_WAKE_URL",
    "STOCK_GOVERNANCE_BODY_LIMIT",
)


def _env(tmp_path: Path, **extra: str) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in ENV_NAMES}
    env = {k: v for k, v in env.items() if not k.startswith(("CLAUDE_", "TURN_HOOK"))}
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    env.update(HOME=home.as_posix(), STOCK_PYTHON=Path(sys.executable).as_posix())
    env.update(extra)
    return env


def _ops(tmp_path: Path, *names: str) -> Path:
    ops = tmp_path / "repo" / "tools" / "ops"
    ops.mkdir(parents=True, exist_ok=True)
    for name in LOADERS + names:
        shutil.copyfile(OPS / name, ops / name)
    return ops


def _break(ops: Path, how: str) -> str:
    """Break the copy's workflow.json; the words the reason has."""
    path = ops / "workflow.json"
    if how == "missing":
        path.unlink()
        return "讀不到"
    if how == "bad-json":
        path.write_text('{"github_owner": "x",', encoding="utf-8")
        return "不是有效的 JSON"
    if how == "no-key":
        data = dict(CONFIG)
        del data["coordinator_mark"]
        path.write_text(json.dumps(data), encoding="utf-8")
        return "缺鍵 coordinator_mark"
    raise AssertionError(how)


BROKEN = ("missing", "bad-json", "no-key")


def _module(ops: Path):
    spec = importlib.util.spec_from_file_location(
        "_workflow_config_copy", ops / "workflow_config.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# --- AC-1: Python ----------------------------------------------------------------------


def test_python_loader_reads_the_file_beside_it(tmp_path: Path, monkeypatch) -> None:
    ops = _ops(tmp_path)
    monkeypatch.chdir(tmp_path)  # not the current directory's file
    wc = _module(ops)
    values = wc.load()
    assert values == {
        **{k: v for k, v in CONFIG.items() if not k.startswith("$")},
        "docker_error": "",
    }
    assert set(values) == {*wc.KEYS, *wc.DOCKER, "docker_error"}
    assert wc.repo() == f"{CONFIG['github_owner']}/{CONFIG['github_repo']}"
    assert wc.repo_url() == f"https://github.com/{wc.repo()}"
    env = {"HOME": str(tmp_path)}
    assert wc.get("wake_listener_port", env) == CONFIG["wake_listener_port"]
    assert wc.get("governance_body_limit", env) == CONFIG["governance_body_limit"]


def test_python_loader_environment_first(tmp_path: Path) -> None:
    wc = _module(_ops(tmp_path))
    env = {
        "WAKE_LISTENER_PORT": "50001",
        "STOCK_GOVERNANCE_BODY_LIMIT": "999",
        "STOCK_DATA_DIR": str(tmp_path / "d"),
    }
    assert wc.get("wake_listener_port", env) == 50001
    assert wc.get("governance_body_limit", env) == 999
    assert wc.data_dir(env) == tmp_path / "d"
    # Empty is unset, as ${VAR:-} in bash.
    assert (
        wc.get("wake_listener_port", {"WAKE_LISTENER_PORT": ""})
        == (CONFIG["wake_listener_port"])
    )
    assert wc.data_dir({"STOCK_DATA_DIR": ""}) == Path.home() / CONFIG["data_dir_name"]
    with pytest.raises(wc.ConfigError, match="WAKE_LISTENER_PORT"):
        wc.get("wake_listener_port", {"WAKE_LISTENER_PORT": "port"})


@pytest.mark.parametrize("how", BROKEN)
def test_python_loader_broken_file(tmp_path: Path, how: str) -> None:
    ops = _ops(tmp_path)
    reason = _break(ops, how)
    wc = _module(ops)
    with pytest.raises(wc.ConfigError) as e:
        wc.load()
    assert str(ops / "workflow.json") in str(e.value) and reason in str(e.value)
    # The CLI the bash loader runs: exit 2, the path and the reason on stderr.
    run = subprocess.run(
        [sys.executable, "-X", "utf8", str(ops / "workflow_config.py"), "shell"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert run.returncode == 2 and run.stdout == ""
    assert str(ops / "workflow.json") in run.stderr and reason in run.stderr


@pytest.mark.parametrize(
    ("key", "value", "reason"),
    [
        ("slots", 0, "slots 要是正整數"),
        ("slots", "3", "slots 要是正整數"),
        ("wake_listener_port", 70000, "wake_listener_port"),
        ("daily_window", ["23:30", "21:30"], "daily_window"),
        ("slots", True, "slots 要是正整數"),
        ("slots", 2.5, "slots 要是正整數"),
        ("github_owner", "a/b", "github_owner"),
        # "$" would take the trailing newline; the Node loader refuses it.
        ("github_owner", "owner\n", "github_owner"),
        ("daily_window", ["21:30", "23:30\n"], "daily_window"),
        ("coordinator_mark", "", "coordinator_mark"),
    ],
)
def test_python_loader_bad_values(tmp_path: Path, key, value, reason) -> None:
    ops = _ops(tmp_path)
    data = {**CONFIG, key: value}
    (ops / "workflow.json").write_text(json.dumps(data), encoding="utf-8")
    wc = _module(ops)
    with pytest.raises(wc.ConfigError, match=reason):
        wc.load()


DISK = CONFIG["disk_guard"]


@pytest.mark.parametrize(
    "value",
    [
        None,
        {k: v for k, v in DISK.items() if k != "quiet"},
        {**DISK, "extra": 1},
        {**DISK, "host_min_gb": 0},
        {**DISK, "docker_min_gb": "12"},
        {**DISK, "dispatch_host_min_gb": 0},
        {k: v for k, v in DISK.items() if k != "dispatch_docker_min_gb"},
        {**DISK, "daily_at": "4:30"},
        {**DISK, "quiet": [["08:50", "08:15"]]},
        {**DISK, "quiet": "08:15"},
    ],
)
def test_both_loaders_refuse_a_bad_disk_guard(tmp_path: Path, value) -> None:
    """#1760: the cleanup's limits and hours, checked alike by Python and Node."""
    ops = _ops(tmp_path)
    data = {**CONFIG, "disk_guard": value}
    (ops / "workflow.json").write_text(json.dumps(data), encoding="utf-8")
    wc = _module(ops)
    with pytest.raises(wc.ConfigError, match="disk_guard 要是"):
        wc.load()
    if NODE is not None:
        run = _node(ops, "wc.load();", _env(tmp_path))
        assert run.returncode != 0 and "disk_guard 要是" in run.stderr


@pytest.mark.parametrize("value", ["list", "delete", "刪", None, 1])
def test_both_loaders_take_any_anonymous_volumes(tmp_path: Path, value) -> None:
    """#1760: only disk_guard.py reads it, and takes what it does not know as "list"."""
    ops = _ops(tmp_path)
    data = {**CONFIG, "disk_guard": {**DISK, "anonymous_volumes": value}}
    (ops / "workflow.json").write_text(json.dumps(data), encoding="utf-8")
    assert _module(ops).load()["disk_guard"]["anonymous_volumes"] == value
    if NODE is not None:
        run = _node(ops, "wc.load();", _env(tmp_path))
        assert run.returncode == 0, run.stderr


HEALTH = CONFIG["process_health"]
LIMITS = HEALTH["limits"]


@pytest.mark.parametrize(
    ("value", "good"),
    [
        (HEALTH, True),
        ({**HEALTH, "limits": {**LIMITS, "handoffs": None}}, True),
        ({**HEALTH, "limits": {**LIMITS, "disk": 0}}, True),
        (None, False),
        ({k: v for k, v in HEALTH.items() if k != "daily_at"}, False),
        ({**HEALTH, "extra": 1}, False),
        ({**HEALTH, "daily_at": "9:00"}, False),
        ({**HEALTH, "weekly_issues": 0}, False),
        ({**HEALTH, "limits": []}, False),
        ({**HEALTH, "limits": {k: LIMITS[k] for k in LIMITS if k != "disk"}}, False),
        ({**HEALTH, "limits": {**LIMITS, "extra": 1}}, False),
        ({**HEALTH, "limits": {**LIMITS, "waiting": -1}}, False),
        ({**HEALTH, "limits": {**LIMITS, "waiting": "24"}}, False),
        ({**HEALTH, "limits": {**LIMITS, "waiting": True}}, False),
        ({**HEALTH, "limits": {**LIMITS, "waiting": 1.5}}, False),
    ],
)
def test_both_loaders_judge_process_health_alike(tmp_path: Path, value, good) -> None:
    """#1762: the limits of the daily check; null turns one off, a lost key is refused."""
    ops = _ops(tmp_path)
    data = {**CONFIG, "process_health": value}
    (ops / "workflow.json").write_text(json.dumps(data), encoding="utf-8")
    if good:
        assert _module(ops).load()["process_health"] == value
    else:
        wc = _module(ops)
        with pytest.raises(wc.ConfigError, match="process_health 要是"):
            wc.load()
    if NODE is not None:
        run = _node(ops, "wc.load();", _env(tmp_path))
        assert (run.returncode == 0) is good, run.stderr
        assert good or "process_health 要是" in run.stderr


@pytest.mark.parametrize(
    ("value", "good"),
    [
        (None, True),
        ("bot:GPT-assistant", True),
        ("bot:a_b.c-1", True),
        ("", False),
        ("bot:", False),
        ("bot:-x", False),
        ("bot:a b", False),
        ("bot:a\n", False),
        ("Bot:a", False),
        ("GPT-assistant", False),
        ("term_1", False),
        ("run:1", False),
        (1, False),
        (False, False),
        (["bot:a"], False),
    ],
)
def test_both_loaders_judge_close_notify_to_alike(tmp_path: Path, value, good) -> None:
    """#1918: null or a bot's address, nothing else."""
    ops = _ops(tmp_path)
    data = {**CONFIG, "close_notify_to": value}
    (ops / "workflow.json").write_text(json.dumps(data), encoding="utf-8")
    if good:
        assert _module(ops).load()["close_notify_to"] == value
    else:
        wc = _module(ops)
        with pytest.raises(wc.ConfigError, match="close_notify_to 要是"):
            wc.load()
    if NODE is not None:
        run = _node(ops, "wc.load();", _env(tmp_path))
        assert (run.returncode == 0) is good, run.stderr
        assert good or "close_notify_to 要是" in run.stderr


def test_close_notify_to_left_out_is_null(tmp_path: Path) -> None:
    ops = _ops(tmp_path)
    data = {k: v for k, v in CONFIG.items() if k != "close_notify_to"}
    (ops / "workflow.json").write_text(json.dumps(data), encoding="utf-8")
    assert _module(ops).load()["close_notify_to"] is None
    if NODE is not None:
        code = "process.stdout.write(String(wc.load().close_notify_to));"
        run = _node(ops, code, _env(tmp_path))
        assert run.stdout == "null", run.stderr


def test_python_loader_takes_a_whole_float_as_node_does(tmp_path: Path) -> None:
    # JSON 3.0 is 3 to JSON.parse; the Python loader takes it too, and gives 3.
    ops = _ops(tmp_path)
    text = json.dumps(CONFIG).replace(f'"slots": {CONFIG["slots"]}', '"slots": 3.0')
    (ops / "workflow.json").write_text(text, encoding="utf-8")
    values = _module(ops).load()
    assert values["slots"] == 3 and type(values["slots"]) is int
    if NODE is not None:
        run = _node(
            ops, "process.stdout.write(String(wc.load().slots));", _env(tmp_path)
        )
        assert run.stdout == "3", run.stderr


def test_python_loader_shell_output_has_no_cr(tmp_path: Path, monkeypatch) -> None:
    # A Windows Python's stdout writes "\n" as "\r\n"; wf_load evals the output, so the
    # CLI asks for "\n" itself. The stream below turns "\n" into "\r\n" on any system.
    wc = _module(_ops(tmp_path))
    raw = io.BytesIO()
    out = io.TextIOWrapper(raw, encoding="utf-8", newline="\r\n")
    monkeypatch.setattr(sys, "stdout", out)
    assert wc.main(["shell"]) == 0
    out.flush()
    monkeypatch.undo()
    text = raw.getvalue().decode("utf-8")
    assert "\r" not in text
    assert f"wf_github_owner={CONFIG['github_owner']}" in text.splitlines()


def test_python_loader_unknown_key(tmp_path: Path) -> None:
    ops = _ops(tmp_path)
    data = {**CONFIG, "slot": 4, "$note": "kept"}
    (ops / "workflow.json").write_text(json.dumps(data), encoding="utf-8")
    wc = _module(ops)
    with pytest.raises(wc.ConfigError, match="不認得的鍵 slot$"):
        wc.load()


# --- AC-1: bash ------------------------------------------------------------------------


def _bash(ops: Path, code: str, env: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        [BASH, "-c", f'. "$1/workflow_config.sh" && {code}', "bash", ops.as_posix()],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=str(ops.parent),
    )


SHOW = (
    'wf_load || exit $?; printf \'%s\\n\' "$wf_gh_repo" "$wf_project_number" '
    '"$wf_governance_issue" "$wf_coordinator_mark" "$wf_data_dir" "$wf_release_dir" '
    '"$wf_slots" "$wf_daily_start" "$wf_daily_end" "$wf_wake_listener_port" '
    '"$wf_wake_url" "$wf_wake_service" "$wf_governance_body_limit"'
)


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
def test_bash_loader_reads_the_file(tmp_path: Path) -> None:
    ops = _ops(tmp_path)
    env = _env(tmp_path)
    run = _bash(ops, SHOW, env)
    assert run.returncode == 0, run.stderr
    home = env["HOME"]
    assert run.stdout.splitlines() == [
        f"{CONFIG['github_owner']}/{CONFIG['github_repo']}",
        str(CONFIG["project_number"]),
        str(CONFIG["governance_issue"]),
        CONFIG["coordinator_mark"],
        f"{home}/{CONFIG['data_dir_name']}",
        f"{home}/{CONFIG['release_dir_name']}",
        str(CONFIG["slots"]),
        *CONFIG["daily_window"],
        str(CONFIG["wake_listener_port"]),
        f"http://host.docker.internal:{CONFIG['wake_listener_port']}/wake",
        CONFIG["wake_service"],
        str(CONFIG["governance_body_limit"]),
    ]


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
def test_bash_loader_environment_first(tmp_path: Path) -> None:
    ops = _ops(tmp_path)
    env = _env(
        tmp_path,
        STOCK_DATA_DIR="/d/data",
        STOCK_RELEASE_DIR="/d/release",
        WAKE_LISTENER_PORT="50001",
        STOCK_GOVERNANCE_BODY_LIMIT="999",
    )
    out = _bash(ops, SHOW, env).stdout.splitlines()
    assert out[4:6] == ["/d/data", "/d/release"]
    assert out[9] == "50001"
    # STOCK_WAKE_URL unset: the file's port, as listener_post always had (not the
    # listener's own WAKE_LISTENER_PORT).
    assert out[10] == f"http://host.docker.internal:{CONFIG['wake_listener_port']}/wake"
    assert out[12] == "999"
    env["STOCK_WAKE_URL"] = "http://h:1/wake"
    assert _bash(ops, SHOW, env).stdout.splitlines()[10] == "http://h:1/wake"


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
@pytest.mark.parametrize("how", BROKEN)
def test_bash_loader_broken_file(tmp_path: Path, how: str) -> None:
    ops = _ops(tmp_path)
    reason = _break(ops, how)
    run = _bash(
        ops, 'wf_load; rc=$?; echo "rc=$rc gh=${wf_gh_repo-unset}"', _env(tmp_path)
    )
    assert run.stdout.strip() == "rc=2 gh=unset"
    assert str(ops / "workflow.json") in run.stderr and reason in run.stderr


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
def test_bash_loader_drops_a_cr_from_the_python_output(tmp_path: Path) -> None:
    # A Python that still writes CRLF: no value may end in a CR.
    ops = _ops(tmp_path)
    crlf = tmp_path / "crlf-python"
    crlf.write_text(
        f'#!/bin/sh\n"{Path(sys.executable).as_posix()}" "$@" | awk \'{{printf "%s\\r\\n", $0}}\'\n',
        encoding="utf-8",
    )
    crlf.chmod(0o755)
    env = _env(tmp_path, STOCK_PYTHON=crlf.as_posix())
    run = _bash(ops, SHOW, env)
    assert run.returncode == 0, run.stderr
    assert "\r" not in run.stdout
    assert (
        run.stdout.splitlines()[0]
        == f"{CONFIG['github_owner']}/{CONFIG['github_repo']}"
    )


def _candidates(path: Path, function: str) -> list[str]:
    """The words of FUNCTION's 'for c in ...; do' list."""
    body = path.read_text(encoding="utf-8").split(f"{function}() {{", 1)[1]
    words = re.search(r"for c in (.*?); do", body, re.S).group(1)
    return words.replace("\\\n", " ").split()


def test_bash_loader_tries_every_python_find_python_tries() -> None:
    # The Windows host has its Python only at a runtime path (docs/ops/LOCAL.md 工具);
    # a candidate find_python has and wf_load lacks stops every tool on that host.
    lib = [
        c.replace('"$repo_root/', '"$wf_ops_dir/../../').replace(
            '"$HOME/', '"${HOME:-}/'
        )
        for c in _candidates(OPS / "coordinator_lib.sh", "find_python")
    ]
    loader = _candidates(OPS / "workflow_config.sh", "wf_load")
    missing = [c for c in lib if c not in loader]
    assert not missing, f"wf_load 少了 find_python 的候選：{missing}"


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
def test_bash_loader_without_python(tmp_path: Path) -> None:
    ops = _ops(tmp_path)
    env = _env(tmp_path, STOCK_PYTHON="/no/python", PATH=str(tmp_path / "empty"))
    run = subprocess.run(
        [
            BASH,
            "-c",
            '. "$1/workflow_config.sh" && wf_load; echo "rc=$?"',
            "bash",
            ops.as_posix(),
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )
    assert run.stdout.strip() == "rc=2"
    assert "找不到 3.8 以上的 Python" in run.stderr and "workflow.json" in run.stderr


# --- AC-1: Node ------------------------------------------------------------------------


def _node(ops: Path, code: str, env: dict) -> subprocess.CompletedProcess:
    script = f"const wc = require({json.dumps((ops / 'workflow_config.cjs').as_posix())});\n{code}"
    return subprocess.run(
        [NODE, "-e", script],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        cwd=str(ops.parent),
    )


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_node_loader_reads_the_file_and_environment_first(tmp_path: Path) -> None:
    ops = _ops(tmp_path)
    code = (
        "const v = wc.load(); process.stdout.write(JSON.stringify("
        "{v, data: wc.dataDir('/h')}));"
    )
    run = _node(ops, code, _env(tmp_path))
    assert run.returncode == 0, run.stderr
    out = json.loads(run.stdout)
    assert out["v"] == {
        **{k: v for k, v in CONFIG.items() if not k.startswith("$")},
        "docker_error": "",
    }
    assert out["data"] == f"/h/{CONFIG['data_dir_name']}"
    run = _node(ops, code, _env(tmp_path, STOCK_DATA_DIR="/d/data"))
    assert json.loads(run.stdout)["data"] == "/d/data"


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("how", BROKEN)
def test_node_loader_broken_file(tmp_path: Path, how: str) -> None:
    ops = _ops(tmp_path)
    reason = _break(ops, how)
    code = (
        "for (const f of [() => wc.load(), () => wc.dataDir('/h')]) {"
        " try { f(); console.log('ok'); } catch (e) { console.log(e.message); } }"
    )
    lines = _node(ops, code, _env(tmp_path)).stdout.splitlines()
    assert len(lines) == 2
    for line in lines:
        assert (ops / "workflow.json").as_posix() in line.replace("\\", "/")
        assert reason in line
    # With STOCK_DATA_DIR the file is not read at all.
    code = "console.log(wc.dataDir('/h'));"
    assert _node(ops, code, _env(tmp_path, STOCK_DATA_DIR="/d")).stdout.strip() == "/d"


# --- #1503: the Docker cleanup's keys never stop a tool -------------------------------

# (change, the key that is None, words of docker_error): a key left out, empty or bad.
DOCKER_BAD = [
    ({"compose_project": None}, "compose_project", "缺鍵 compose_project"),
    ({"task_prefixes": None}, "task_prefixes", "缺鍵 task_prefixes"),
    ({"compose_project": ""}, "compose_project", "compose_project 要是"),
    ({"compose_project": "Stock Lab"}, "compose_project", "compose_project 要是"),
    ({"task_prefixes": []}, "task_prefixes", "task_prefixes 要是"),
    ({"task_prefixes": [""]}, "task_prefixes", "task_prefixes 要是"),
    ({"task_prefixes": "t"}, "task_prefixes", "task_prefixes 要是"),
    # A pattern, a digit (the Issue number follows), twice the same.
    ({"task_prefixes": [".*"]}, "task_prefixes", "task_prefixes 要是"),
    ({"task_prefixes": ["t|task-"]}, "task_prefixes", "task_prefixes 要是"),
    ({"task_prefixes": ["t1"]}, "task_prefixes", "task_prefixes 要是"),
    ({"task_prefixes": ["t", "t"]}, "task_prefixes", "task_prefixes 要是"),
]


def _docker_config(ops: Path, change: dict) -> None:
    data = {**CONFIG, **change}
    for key, value in change.items():
        if value is None:
            del data[key]
    (ops / "workflow.json").write_text(json.dumps(data), encoding="utf-8")


@pytest.mark.parametrize(("change", "key", "reason"), DOCKER_BAD)
def test_loaders_read_a_file_with_bad_docker_keys(
    tmp_path: Path, change: dict, key: str, reason: str
) -> None:
    """The file is read; the key is None (null, empty in bash) and docker_error has the
    path and the reason, the same in all three loaders."""
    ops = _ops(tmp_path)
    _docker_config(ops, change)
    values = _module(ops).load()
    assert values[key] is None
    assert str(ops / "workflow.json") in values["docker_error"]
    assert reason in values["docker_error"]
    assert values["github_repo"] == CONFIG["github_repo"]
    if BASH is not None:
        show = (
            'wf_load || exit $?; printf \'%s\\n\' "$wf_gh_repo" "$wf_'
            + key
            + '" "$wf_docker_error"'
        )
        run = _bash(ops, show, _env(tmp_path))
        assert run.returncode == 0, run.stderr
        gh, value, error = run.stdout.splitlines()
        assert gh == f"{CONFIG['github_owner']}/{CONFIG['github_repo']}"
        assert value == "" and error == values["docker_error"]
    if NODE is not None:
        code = "process.stdout.write(JSON.stringify(wc.load()));"
        run = _node(ops, code, _env(tmp_path))
        assert run.returncode == 0, run.stderr
        out = json.loads(run.stdout)
        assert out[key] is None
        # The value as each language prints JSON ("t", "t" or "t","t"); the rest the same.
        assert (ops / "workflow.json").as_posix() in out["docker_error"].replace(
            "\\", "/"
        )
        assert reason in out["docker_error"]


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
def test_bash_loader_gives_the_docker_keys(tmp_path: Path) -> None:
    ops = _ops(tmp_path)
    _docker_config(ops, {"task_prefixes": ["t", "task-", "ci.run_"]})
    show = 'wf_load || exit $?; printf \'%s\\n\' "$wf_compose_project" "$wf_task_prefixes" "[$wf_docker_error]"'
    run = _bash(ops, show, _env(tmp_path))
    assert run.returncode == 0, run.stderr
    assert run.stdout.splitlines() == [
        CONFIG["compose_project"],
        "t task- ci.run_",
        "[]",
    ]


# --- AC-3: the hooks do not block; the tools stop ---------------------------------------


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize("how", ("missing", "bad-json", "no-loader"))
def test_turn_hook_goes_on_without_settings(tmp_path: Path, how: str) -> None:
    ops = _ops(tmp_path, "turn_hook.cjs")
    if how == "no-loader":
        (ops / "workflow_config.cjs").unlink()
    else:
        _break(ops, how)
    project = tmp_path / "wt"
    (project / ".git").mkdir(parents=True)
    (project / ".git" / "HEAD").write_text(
        "ref: refs/heads/task/1433-workflow-config\n", encoding="utf-8"
    )
    env = _env(tmp_path, CLAUDE_PROJECT_DIR=project.as_posix())
    # The default data directory exists: without the settings it is still not used.
    (Path(env["HOME"]) / CONFIG["data_dir_name"] / "logs").mkdir(parents=True)
    payload = {
        "session_id": SID,
        "transcript_path": (tmp_path / "none.jsonl").as_posix(),
        "cwd": project.as_posix(),
        "hook_event_name": "Stop",
        "stop_hook_active": False,
    }
    run = subprocess.run(
        [NODE, (ops / "turn_hook.cjs").as_posix()],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=60,
    )
    assert run.returncode == 0
    assert run.stdout == ""  # no block
    assert "turn_hook: 流程設定讀不到" in run.stderr
    assert not any((Path(env["HOME"]) / CONFIG["data_dir_name"] / "logs").iterdir())
    # With STOCK_DATA_DIR the settings are not needed, as in compact_hook.sh.
    data = tmp_path / "data"
    (data / "logs").mkdir(parents=True)
    env["STOCK_DATA_DIR"] = data.as_posix()
    run = subprocess.run(
        [NODE, (ops / "turn_hook.cjs").as_posix()],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=60,
    )
    assert run.returncode == 0
    assert "流程設定讀不到" not in run.stderr


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
@pytest.mark.parametrize("how", ("missing", "bad-json", "no-loader"))
def test_compact_hook_goes_on_without_settings(tmp_path: Path, how: str) -> None:
    ops = _ops(tmp_path, "compact_hook.sh")
    if how == "no-loader":
        (ops / "workflow_config.sh").unlink()
    else:
        _break(ops, how)
    env = _env(tmp_path)
    run = subprocess.run(
        [BASH, (ops / "compact_hook.sh").as_posix()],
        input=json.dumps({"session_id": SID, "trigger": "auto"}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=60,
    )
    assert run.returncode == 0
    # One warning line, with the path and the reason when the loader ran.
    assert len(run.stderr.splitlines()) == 1, run.stderr
    assert run.stderr.startswith("compact_hook: 流程設定讀不到，這次不記錄壓縮：")
    if how != "no-loader":
        assert str(ops / "workflow.json") in run.stderr
    assert not (Path(env["HOME"]) / CONFIG["data_dir_name"]).exists()


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
def test_compact_hook_reads_the_data_dir_name(tmp_path: Path) -> None:
    ops = _ops(tmp_path, "compact_hook.sh")
    env = _env(tmp_path, COMPACT_HOOK_NOW="1793361600")
    run = subprocess.run(
        [BASH, (ops / "compact_hook.sh").as_posix()],
        input=json.dumps({"session_id": SID, "trigger": "auto"}),
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=60,
    )
    assert run.returncode == 0, run.stderr
    count = Path(env["HOME"]) / CONFIG["data_dir_name"] / "logs" / "compactions"
    assert (count / f"{SID}.count").read_text(encoding="utf-8") == "1\n"


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
@pytest.mark.parametrize("how", BROKEN)
def test_tools_stop_on_broken_settings(tmp_path: Path, how: str) -> None:
    ops = _ops(
        tmp_path,
        "coordinator_lib.sh",
        "coordinator_json.py",
        "commitments.py",
        "commit.sh",
        "slots.py",
        "event_queue.py",
    )
    reason = _break(ops, how)
    data = tmp_path / "data"
    (data / "logs").mkdir(parents=True)
    env = _env(tmp_path, STOCK_DATA_DIR=data.as_posix())
    run = subprocess.run(
        [BASH, (ops / "commit.sh").as_posix(), "list"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=60,
    )
    assert run.returncode == 2 and run.stdout == ""
    assert str(ops / "workflow.json") in run.stderr and reason in run.stderr
    run = subprocess.run(
        [sys.executable, "-X", "utf8", (ops / "slots.py").as_posix()],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=60,
    )
    assert run.returncode == 2 and run.stdout == ""
    assert str(ops / "workflow.json") in run.stderr and reason in run.stderr


# --- #1514: ci_rules, the CI checks' project rules ------------------------------------


def _ci_rules(tmp_path: Path, change) -> tuple[Path, object]:
    ops = _ops(tmp_path)
    data = dict(CONFIG)
    change(data)
    (ops / "workflow.json").write_text(json.dumps(data), encoding="utf-8")
    return ops, _module(ops)


def _node_load(ops: Path, tmp_path: Path) -> str:
    code = (
        "try { process.stdout.write(JSON.stringify(wc.load().ci_rules)); }"
        " catch (e) { process.stdout.write('ERR ' + e.message); }"
    )
    return _node(ops, code, _env(tmp_path)).stdout


def test_the_loaders_read_ci_rules(tmp_path: Path) -> None:
    ops, wc = _ci_rules(tmp_path, lambda d: None)
    assert wc.load()["ci_rules"] == "stock_lab_checks"
    assert (ROOT / "tools" / "ci" / "stock_lab_checks.py").is_file()
    # The shell output leaves it out: bash has no use for it.
    assert "ci_rules" not in wc.shell(wc.load())
    if NODE is not None:
        assert json.loads(_node_load(ops, tmp_path)) == "stock_lab_checks"
    ops, wc = _ci_rules(tmp_path / "null", lambda d: d.update(ci_rules=None))
    assert wc.load()["ci_rules"] is None
    if NODE is not None:
        assert _node_load(ops, tmp_path) == "null"


def test_the_loaders_refuse_a_file_without_ci_rules(tmp_path: Path) -> None:
    """Required like guard_rules: a lost line stops the CI checks instead of turning
    stock-lab's rules off; only null turns them off."""
    ops, wc = _ci_rules(tmp_path, lambda d: d.pop("ci_rules"))
    with pytest.raises(wc.ConfigError, match="缺鍵 ci_rules"):
        wc.load()
    if NODE is not None:
        out = _node_load(ops, tmp_path)
        assert out.startswith("ERR ") and "缺鍵 ci_rules" in out


@pytest.mark.parametrize(
    "value",
    [["stock_lab_checks"], "stock-lab", "../x", "sub/x", "x.py", "", 1, False],
    ids=["list", "dash", "parent", "path", "suffix", "empty", "number", "false"],
)
def test_the_loaders_refuse_a_bad_ci_rules(tmp_path: Path, value) -> None:
    ops, wc = _ci_rules(tmp_path, lambda d: d.update(ci_rules=value))
    with pytest.raises(wc.ConfigError, match="ci_rules 要是模組名"):
        wc.load()
    if NODE is not None:
        out = _node_load(ops, tmp_path)
        assert out.startswith("ERR ") and "ci_rules 要是模組名" in out
