"""The Claude Code and Codex versions of this host and of the scheduler container (#1740).

The scheduled jobs run the CLIs of the backend image; which model an alias such as
``sonnet`` means depends on the CLI's version, so an image takes the host's (the host's CLIs
update themselves). deploy.sh reads the host's here and passes them to the build; patrol.sh
prints both, marked when they differ. Only ``--version`` is run: no login is read.

  cli_versions.py host claude|codex   the host's version, such as 2.1.354, on stdout; exit 1
                                      with the reason on stderr when the CLI is missing,
                                      fails, takes over HOST_TIMEOUT seconds or prints
                                      anything but its known form
  cli_versions.py patrol              one line for patrol.sh; always exit 0: what cannot be
                                      read is printed as 讀不到 with the reason

The container is the production project's running scheduler and every docker call has a time
limit, both stock_lab_events.py's (with its test hooks).
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

HOST_TIMEOUT = 30.0
VERSION = r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?"
# CLI -> the whole line its --version prints: "2.1.354 (Claude Code)", "codex-cli 0.179.0".
LINES = {
    "claude": re.compile(rf"({VERSION}) \(Claude Code\)", re.ASCII),
    "codex": re.compile(rf"codex-cli ({VERSION})", re.ASCII),
}
# One exec for both: a CLI that is missing or fails leaves the other's line readable.
IN_CONTAINER = "claude --version; codex --version; exit 0"


def parse(cli: str, text: str) -> str | None:
    """The version in the one line of TEXT that has CLI's form; None without one."""
    found = [
        m.group(1)
        for line in text.splitlines()
        if (m := LINES[cli].fullmatch(line.strip()))
    ]
    return found[0] if len(found) == 1 else None


def host(cli: str) -> str:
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
            timeout=HOST_TIMEOUT,
        )
    except subprocess.TimeoutExpired:
        raise RuntimeError(f"{cli} --version 逾時（{HOST_TIMEOUT:g} 秒）") from None
    except OSError as e:
        raise RuntimeError(f"{cli} 無法執行：{e}") from None
    if done.returncode != 0:
        raise RuntimeError(f"{cli} --version 失敗（exit {done.returncode}）")
    text = done.stdout.decode("utf-8", errors="replace")
    version = parse(cli, text)
    if version is None:
        shown = " ".join(text.split())[:80] or "沒有輸出"
        raise RuntimeError(f"{cli} --version 的格式不對（{shown}）")
    return version


def container() -> dict[str, str | None]:
    """The versions in the running scheduler container (None: not in its answer);
    RuntimeError when the container cannot be asked."""
    # Imported here: deploy.sh only needs host().
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import stock_lab_events as source

    text = source._docker("exec", source._container(), "sh", "-c", IN_CONTAINER)
    return {cli: parse(cli, text) for cli in LINES}


def patrol_line() -> str:
    unread: list[str] = []
    try:
        inside = container()
        unread += [
            f"容器的 {cli} --version 讀不出版本" for cli in LINES if not inside[cli]
        ]
    except Exception as e:  # noqa: BLE001 - patrol prints this line whatever went wrong
        inside = dict.fromkeys(LINES)
        unread.append(f"容器：{e}")
    parts, differ = [], False
    for cli in LINES:
        try:
            here = host(cli)
        except RuntimeError as e:
            here = None
            unread.append(f"主機：{e}")
        there = inside[cli]
        differ = differ or bool(here and there and here != there)
        parts.append(f"{cli} 容器 {there or '讀不到'}／主機 {here or '讀不到'}")
    line = f"CLI 版本：{'；'.join(parts)}"
    if differ:
        line += "；不一致：以目前的 tag 重跑 deploy.sh 會換成主機的版本（docs/RELEASE.md「CLI 版本」）"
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
