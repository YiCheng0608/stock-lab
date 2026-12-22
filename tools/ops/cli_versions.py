"""The Claude Code and Codex versions of this host and of the scheduler container (#1740).

The scheduled jobs run the CLIs of the backend image; which model an alias such as
``sonnet`` means depends on the CLI's version, so an image takes the host's (the host's CLIs
update themselves). deploy.sh reads the host's here and passes them to the build; patrol.sh
prints both, marked when they differ. On the host only ``--version`` is run, in the container
only files are read: no login is read.

  cli_versions.py host claude|codex   the host's version, such as 2.1.354, on stdout; exit 1
                                      with the reason on stderr when the CLI is missing,
                                      fails, takes over HOST_TIMEOUT seconds or prints
                                      anything but its known form; the reason has the path
                                      the CLI was found at
  cli_versions.py patrol              one line for patrol.sh; always exit 0: what cannot be
                                      read is printed as 讀不到 with the reason

patrol reads the running scheduler of the production project, found as stock_lab_events.py
does (with its test hooks): the version in each CLI's installed package.json, so no CLI is
started beside a running job, and deploy.json's ``cli_versions``. A CLI whose version was
given to deploy.sh as an option is pinned on purpose: it is printed so, and is not a reason
to deploy again, which without the option would undo the pin. No record: as if not pinned.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

HOST_TIMEOUT = 30.0
# patrol waits less: a docker or CLI that hangs costs it one unread line, not minutes.
PATROL_HOST_TIMEOUT = 10.0
PATROL_DOCKER_TIMEOUT = 5.0
VERSION = r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?"
# CLI -> the whole line its --version prints: "2.1.354 (Claude Code)", "codex-cli 0.179.0".
LINES = {
    "claude": re.compile(rf"({VERSION}) \(Claude Code\)", re.ASCII),
    "codex": re.compile(rf"codex-cli ({VERSION})", re.ASCII),
}
MODULES = "/usr/local/lib/node_modules"  # npm's global directory in backend/Dockerfile
PACKAGES = {
    "claude": f"{MODULES}/@anthropic-ai/claude-code/package.json",
    "codex": f"{MODULES}/@openai/codex/package.json",
}
RECORD = "/data/logs/deploy.json"
# CLI -> (its key in the record's cli_versions, the option of deploy.sh that pins it).
PINS = {
    "claude": ("claude_code", "--claude-code-version"),
    "codex": ("codex", "--codex-version"),
}
# One exec for all: each file after a line "=== <path>"; one that is missing is empty.
IN_CONTAINER = (
    f"for f in {' '.join(PACKAGES.values())} {RECORD}; do "
    'printf "\\n=== %s\\n" "$f"; cat "$f" 2>/dev/null; done; exit 0'
)


def parse(cli: str, text: str) -> str | None:
    """The version in the one line of TEXT that has CLI's form; None without one."""
    found = [
        m.group(1)
        for line in text.splitlines()
        if (m := LINES[cli].fullmatch(line.strip()))
    ]
    return found[0] if len(found) == 1 else None


def host(cli: str, limit: float = HOST_TIMEOUT) -> str:
    """The version of CLI on this host's PATH; RuntimeError with the reason."""
    # which: subprocess alone does not find npm's claude.cmd on Windows.
    path = shutil.which(cli)
    if path is None:
        raise RuntimeError(f"PATH 上找不到 {cli}")
    try:
        done = subprocess.run(
            [path, "--version"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=limit,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{cli} --version 逾時（{limit:g} 秒；{path}）") from None
    except OSError as e:
        raise RuntimeError(f"{cli} 無法執行：{e}（{path}）") from None
    if done.returncode != 0:
        raise RuntimeError(f"{cli} --version 失敗（exit {done.returncode}；{path}）")
    text = done.stdout.decode("utf-8", errors="replace")
    version = parse(cli, text)
    if version is None:
        shown = " ".join(text.split())[:80] or "沒有輸出"
        raise RuntimeError(f"{cli} --version 的格式不對（{shown}；{path}）")
    return version


def _field(text: str, *keys: str) -> str | None:
    """The string at KEYS of the JSON object TEXT; None when it is not there."""
    try:
        value = json.loads(text)
        for key in keys:
            value = value[key]
    except (ValueError, KeyError, TypeError):
        return None
    return value if isinstance(value, str) else None


def container() -> tuple[dict[str, str | None], set[str]]:
    """The versions installed in the running scheduler container (None: not readable) and
    the CLIs its deployment pinned; RuntimeError when the container cannot be asked."""
    # Imported here: deploy.sh only needs host().
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import stock_lab_events as source

    os.environ.setdefault("STOCK_EVENTS_DOCKER_TIMEOUT", f"{PATROL_DOCKER_TIMEOUT:g}")
    text = source._docker("exec", source._container(), "sh", "-c", IN_CONTAINER)
    files: dict[str, str] = {}
    for part in re.split(r"^=== ", text, flags=re.MULTILINE)[1:]:
        path, _, body = part.partition("\n")
        files[path.strip()] = body
    versions = {}
    for cli, path in PACKAGES.items():
        version = _field(files.get(path, ""), "version")
        known = version and re.fullmatch(VERSION, version, re.ASCII)
        versions[cli] = version if known else None
    record = files.get(RECORD, "")
    pinned = {
        cli
        for cli, (key, _) in PINS.items()
        if _field(record, "cli_versions", key, "source") == "option"
    }
    return versions, pinned


def patrol_line() -> str:
    unread: list[str] = []
    inside: dict[str, str | None] = dict.fromkeys(LINES)
    pinned: set[str] = set()
    try:
        inside, pinned = container()
        unread += [
            f"容器的 {cli} 套件 package.json 讀不出版本"
            for cli in LINES
            if not inside[cli]
        ]
    except Exception as e:  # noqa: BLE001 - patrol prints this line whatever went wrong
        unread.append(f"容器：{e}")
    parts, differ = [], []
    for cli in LINES:
        try:
            here = host(cli, PATROL_HOST_TIMEOUT)
        except RuntimeError as e:
            here = None
            unread.append(f"主機：{e}")
        there = inside[cli]
        if here and there and here != there and cli not in pinned:
            differ.append(cli)
        note = "（指定版本，部署時用選項）" if cli in pinned else ""
        parts.append(f"{cli} 容器 {there or '讀不到'}{note}／主機 {here or '讀不到'}")
    line = f"CLI 版本：{'；'.join(parts)}"
    if differ:
        # Deploying again for one CLI keeps the other's pin only with its option.
        keep = " ".join(
            f"{PINS[cli][1]} {inside[cli] or '<X.Y.Z>'}"
            for cli in LINES
            if cli in pinned
        )
        line += (
            f"；{'、'.join(differ)} 不一致：以目前的 tag 重跑 deploy.sh"
            + (f"（帶 {keep} 保留指定版本）" if keep else "")
            + " 會換成主機的版本（docs/RELEASE.md「CLI 版本」）"
        )
    if unread:
        line += f"（{'；'.join(unread)}）"
    return " ".join(line.split())


def main(argv: list[str]) -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", newline="\n")
    if argv == ["patrol"]:
        print(patrol_line())
        return 0
    if len(argv) == 2 and argv[0] == "host" and argv[1] in LINES:
        try:
            print(host(argv[1]))
        except RuntimeError as e:
            print(e, file=sys.stderr)
            return 1
        return 0
    print("usage: cli_versions.py host claude|codex | patrol", file=sys.stderr)
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
