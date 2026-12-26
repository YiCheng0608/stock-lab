"""The workflow tools' settings (#1433): tools/ops/workflow.json, read by every tool.

What each key means, its default and its environment variable: docs/ops/WORKFLOW_CONFIG.md.
The file is the one beside this module (the repository the tool runs from), never one in
the current directory. An environment variable named in ENV wins over the file's value.

Python tools: ``require()`` (the file's values; a file that cannot be read or lacks a
key exits 2 with the path and the reason on stderr), ``get(key)`` (environment first),
``data_dir()``, ``repo()``, ``repo_url()``, ``event_sources()``, ``outbound_checks()``. A key of OPTIONAL may be
left out of the file (its default then). A key of DOCKER (#1503) never stops a tool: a
missing or bad one is None and ``docker_error`` says why, and the Docker deletes of
close_task.sh and sweep.sh are off (coordinator_lib.sh docker_config_problem). The bash loader (workflow_config.sh) runs
``python workflow_config.py shell``: one ``wf_<key>=<value>`` line per key, quoted for
eval, the file's values only (bash applies the environment itself, so $HOME stays as
Git Bash spells it). Python 3.8 or later: the hook's loader may find an older Python
than the tools' 3.12.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shlex
import sys
from pathlib import Path

CONFIG = Path(__file__).resolve().with_name("workflow.json")

# fullmatch: "$" would also take a trailing newline, which workflow_config.cjs refuses.
_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")
_TIME = re.compile(r"([01]\d|2[0-3]):([0-5]\d)")


def _name(value) -> bool:
    return isinstance(value, str) and bool(_NAME.fullmatch(value))


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip()) and "\n" not in value


def _integer(value) -> bool:
    """A whole number, 3.0 included, as Number.isInteger in workflow_config.cjs (JSON
    cannot tell 3 from 3.0 there); never a bool, NaN or infinity."""
    if isinstance(value, bool):
        return False
    return isinstance(value, int) or (isinstance(value, float) and value.is_integer())


def _positive(value) -> bool:
    return _integer(value) and value > 0


def _port(value) -> bool:
    return _integer(value) and 0 < value < 65536


def _window(value) -> bool:
    return (
        isinstance(value, list)
        and len(value) == 2
        and all(isinstance(v, str) and _TIME.fullmatch(v) for v in value)
        and value[0] < value[1]
    )


_DISK_GB = (
    "host_min_gb",
    "docker_min_gb",
    "dispatch_host_min_gb",
    "dispatch_docker_min_gb",
)
_DISK_KEYS = {*_DISK_GB, "daily_at", "quiet"}


def _disk_guard(value) -> bool:
    """disk_guard.py's limits (GB), daily time and windows to stay out of (#1760).
    anonymous_volumes is not checked: disk_guard.py deletes those only for "delete", and
    takes anything else, or no key, as "list"; a slip there must not stop every tool."""
    return (
        isinstance(value, dict)
        and set(value) - {"anonymous_volumes"} == _DISK_KEYS
        and all(_positive(value[k]) for k in _DISK_GB)
        and isinstance(value["daily_at"], str)
        and bool(_TIME.fullmatch(value["daily_at"]))
        and isinstance(value["quiet"], list)
        and all(_window(w) for w in value["quiet"])
    )


# process_health.py's checks (#1762): each one's limit, or null when it does not run.
_HEALTH_LIMITS = {
    "waiting",
    "coordinators",
    "restored_tabs",
    "disk",
    "ci_minutes",
    "ci_cancelled",
    "handoffs",
    "schedule_overlap",
}


def _process_health(value) -> bool:
    """The daily check's time and limits, and the weekly check's cap on new Issues."""
    return (
        isinstance(value, dict)
        and set(value) == {"daily_at", "weekly_issues", "limits"}
        and isinstance(value["daily_at"], str)
        and bool(_TIME.fullmatch(value["daily_at"]))
        and _positive(value["weekly_issues"])
        and isinstance(value["limits"], dict)
        and set(value["limits"]) == _HEALTH_LIMITS
        and all(v is None or (_integer(v) and v >= 0) for v in value["limits"].values())
    )


_MODULE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _module_or_none(value) -> bool:
    """One module name, or None (JSON null) for none: guard_rules' tools/ops/<name>.cjs,
    ci_rules' tools/ci/<name>.py (#1514)."""
    return value is None or (isinstance(value, str) and bool(_MODULE.fullmatch(value)))


_BOT = re.compile(r"bot:[A-Za-z0-9][A-Za-z0-9_.-]*")


def _bot_or_none(value) -> bool:
    """An Orca bot's address, or None (JSON null) for none (close_notify.py, #1918)."""
    return value is None or (isinstance(value, str) and bool(_BOT.fullmatch(value)))


def _modules(value) -> bool:
    """A list of Python module names (tools/ops/<name>.py), none twice; may be empty."""
    return (
        isinstance(value, list)
        and all(isinstance(v, str) and _MODULE.fullmatch(v) for v in value)
        and len(set(value)) == len(value)
    )


# key: (check, what a good value is)
KEYS = {
    "github_owner": (_name, "GitHub 帳號名（英數、_ . -）"),
    "github_repo": (_name, "repo 名（英數、_ . -）"),
    "project_number": (_positive, "正整數"),
    "governance_issue": (_positive, "正整數"),
    "coordinator_mark": (_text, "單行、非空的字串"),
    "data_dir_name": (_name, "目錄名（英數、_ . -）"),
    "release_dir_name": (_name, "目錄名（英數、_ . -）"),
    "slots": (_positive, "正整數"),
    "daily_window": (_window, '["HH:MM", "HH:MM"]，開始早於結束'),
    "wake_listener_port": (_port, "1～65535 的整數"),
    "wake_service": (_name, "服務名（英數、_ . -）"),
    "governance_body_limit": (_positive, "正整數（位元組）"),
    "event_sources": (
        _modules,
        "模組名的陣列（tools/ops 底下的 Python 模組，不重複，可空）",
    ),
    "outbound_checks": (
        _modules,
        "模組名的陣列（tools/ops 底下的 .py 與 .cjs 模組，不重複，可空）",
    ),
    "close_notify_to": (_bot_or_none, "bot:<名稱>（英數、_ . -）或 null"),
    "guard_rules": (_module_or_none, "模組名（tools/ops 底下的 .cjs 模組）或 null"),
    "ci_rules": (_module_or_none, "模組名（tools/ci 底下的 Python 模組）或 null"),
    "disk_guard": (
        _disk_guard,
        '{"host_min_gb"、"docker_min_gb"、"dispatch_host_min_gb"、'
        '"dispatch_docker_min_gb": 正整數, "daily_at": "HH:MM", '
        '"quiet": [["HH:MM", "HH:MM"], …]}（這些鍵都要；另可有 anonymous_volumes，沒有別的鍵）',
    ),
    "process_health": (
        _process_health,
        '{"daily_at": "HH:MM", "weekly_issues": 正整數, "limits": {每項檢查: '
        "0 以上的整數，或 null 表示不檢查}}（鍵都要，沒有別的鍵）",
    ),
}
_PROJECT = re.compile(r"[a-z0-9][a-z0-9_-]*")
_PREFIX = re.compile(r"[A-Za-z][A-Za-z_.-]*")


def _compose_project(value) -> bool:
    return isinstance(value, str) and bool(_PROJECT.fullmatch(value))


def _prefixes(value) -> bool:
    """Literal prefixes, no digit in one (the Issue number comes right after) and no
    pattern: a name still has to be <prefix><digits>, then - _ . or the end."""
    return (
        isinstance(value, list)
        and len(value) > 0
        and all(isinstance(v, str) and _PREFIX.fullmatch(v) for v in value)
        and len(set(value)) == len(value)
    )


# The Docker cleanup's keys (#1503; close_task.sh and sweep.sh through coordinator_lib.sh).
# A file without one, or with a bad one, is still read: the key is None, docker_error has
# the reason, and the tools delete no Docker resource (they never delete more for it).
DOCKER = {
    "compose_project": (
        _compose_project,
        "compose project 名（小寫英數開頭，只含小寫英數、_ -）",
    ),
    "task_prefixes": (
        _prefixes,
        "任務資源名稱前綴的陣列（英文字母開頭，只含英文字母與 _ . -，至少一個、不重複）",
    ),
}

# Keys a file may leave out: their value then (#1460, #1465). Only Python uses
# event_sources (event_queue.py); outbound.py and the hook (agent_guard.cjs) read
# outbound_checks. guard_rules (#1499) is required: only the hook reads it, and a file
# without it cannot be read, so a lost line never turns the hook's docker rules off (null
# does). ci_rules (#1514) is required the same way: only tools/ci/checks.py reads it, and a
# lost line stops every CI mode instead of turning the project's rules off. The shell
# output leaves these four out, close_notify_to (#1918, null when left out), and disk_guard (#1760) and process_health (#1762), which only
# Python reads.
OPTIONAL = {"event_sources": [], "outbound_checks": [], "close_notify_to": None}
NOT_IN_SHELL = (*OPTIONAL, "guard_rules", "ci_rules", "disk_guard", "process_health")
# Environment variables that win over a key (the same in workflow_config.sh and .cjs).
ENV = {
    "wake_listener_port": "WAKE_LISTENER_PORT",
    "governance_body_limit": "STOCK_GOVERNANCE_BODY_LIMIT",
}
# Paths made of a key: the variable wins, else $HOME/<key's value>.
PATH_ENV = {
    "data_dir_name": "STOCK_DATA_DIR",
    "release_dir_name": "STOCK_RELEASE_DIR",
}


class ConfigError(Exception):
    """The settings file cannot be used; str() names the file and the reason."""


def load(path: Path | str | None = None) -> dict:
    """The file's values, checked: every key of KEYS with a good value. Keys starting
    with $ are notes and skipped; any other unknown key is an error (a misspelt key would
    otherwise leave the right one missing without saying why)."""
    file = Path(path) if path is not None else CONFIG
    try:
        text = file.read_text(encoding="utf-8")
    except OSError as e:
        raise ConfigError(f"{file}：讀不到（{e.strerror or e}）") from None
    try:
        data = json.loads(text)
    except ValueError as e:
        raise ConfigError(f"{file}：不是有效的 JSON（{e}）") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{file}：最外層要是物件")
    data = {**copy.deepcopy(OPTIONAL), **data}
    missing = [k for k in KEYS if k not in data]
    if missing:
        raise ConfigError(f"{file}：缺鍵 {'、'.join(missing)}")
    unknown = [
        k for k in data if k not in KEYS and k not in DOCKER and not k.startswith("$")
    ]
    if unknown:
        raise ConfigError(f"{file}：不認得的鍵 {'、'.join(unknown)}")
    for key, (check, want) in KEYS.items():
        if not check(data[key]):
            raise ConfigError(
                f"{file}：{key} 要是{want}：{json.dumps(data[key], ensure_ascii=False)}"
            )
    # 3.0 becomes 3, so that the shell sees "3".
    values = {k: int(data[k]) if _integer(data[k]) else data[k] for k in KEYS}
    problems = []
    for key, (check, want) in DOCKER.items():
        if key not in data:
            problems.append(f"缺鍵 {key}")
        elif not check(data[key]):
            problems.append(
                f"{key} 要是{want}：{json.dumps(data[key], ensure_ascii=False)}"
            )
        values[key] = data[key] if key in data and check(data[key]) else None
    values["docker_error"] = f"{file}：{'；'.join(problems)}" if problems else ""
    return values


_CACHE: dict | None = None


def require() -> dict:
    """load() of this repository's file, once; a tool that cannot have it stops here
    (exit 2, the path and the reason on stderr)."""
    global _CACHE
    if _CACHE is None:
        try:
            _CACHE = load()
        except ConfigError as e:
            print(f"workflow_config: 流程設定讀不到：{e}", file=sys.stderr)
            raise SystemExit(2) from None
    return _CACHE


def get(key: str, environ=None):
    """The key's value: its ENV variable when set and not empty, else the file's."""
    env = os.environ if environ is None else environ
    name = ENV.get(key)
    raw = env.get(name) if name else None
    if raw:
        check, want = KEYS[key]
        try:
            value = int(raw)
        except ValueError:
            value = None
        if value is None or not check(value):
            raise ConfigError(f"環境變數 {name} 要是{want}：{raw}")
        return value
    return require()[key]


def _home_path(key: str, environ=None) -> Path:
    env = os.environ if environ is None else environ
    raw = env.get(PATH_ENV[key])
    if raw:
        return Path(raw)
    return Path.home() / require()[key]


def data_dir(environ=None) -> Path:
    """$STOCK_DATA_DIR, else $HOME/<data_dir_name>."""
    return _home_path("data_dir_name", environ)


def repo() -> str:
    """owner/name, as gh --repo takes it."""
    c = require()
    return f"{c['github_owner']}/{c['github_repo']}"


def repo_url() -> str:
    return f"https://github.com/{repo()}"


def event_sources() -> list[str]:
    """The project's event source modules event_queue.py loads (#1460); [] when none."""
    return list(require()["event_sources"])


def outbound_checks() -> list[str]:
    """The project's outbound content checks outbound.py loads (#1465); [] when none."""
    return list(require()["outbound_checks"])


def shell(values: dict) -> str:
    lines = []
    for key, value in values.items():
        if key in NOT_IN_SHELL:
            continue
        if key == "task_prefixes":
            lines.append(f"wf_{key}={shlex.quote(' '.join(value or []))}")
        elif key == "compose_project":
            lines.append(f"wf_{key}={shlex.quote(value or '')}")
        elif key == "daily_window":
            lines.append(f"wf_daily_start={shlex.quote(value[0])}")
            lines.append(f"wf_daily_end={shlex.quote(value[1])}")
        else:
            lines.append(f"wf_{key}={shlex.quote(str(value))}")
    return "\n".join(lines) + "\n"


def main(argv: list[str]) -> int:
    if argv != ["shell"]:
        print("usage: workflow_config.py shell", file=sys.stderr)
        return 64
    # wf_load evals this output: no CRLF from a Windows Python (as coordinator_json.py).
    sys.stdout.reconfigure(newline="\n")
    try:
        values = load()
    except ConfigError as e:
        print(f"workflow_config: 流程設定讀不到：{e}", file=sys.stderr)
        return 2
    sys.stdout.write(shell(values))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
