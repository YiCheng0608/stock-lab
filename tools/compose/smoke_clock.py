"""The deploy smoke's scheduler clock (#1531).

tools/compose/deploy_smoke.sh runs a real scheduler (``worker.cli serve``) so that a
deploy finds jobs to hold their locks for. On the real clock its triggers fired during
the smoke: the 21:30 daily took the daily lock before step 2's test job, news on an even
hour and the watchdog at :15 and :45 held their locks as step 2b's deploy asked for them,
and the deploy was refused for that instead (four times, #1531). So the smoke's throwaway
origin starts the scheduler with ``--now`` at QUIET_NOW, which serve already has: its
clock starts there each time a deploy recreates it, and no trigger fires within
QUIET_MINUTES of it (backend/tests/test_deploy_smoke_clock.py reads serve's triggers).

QUIET_NOW is a Monday past 21:30, so ``missed_daily`` would still run a daily as serve
starts: the smoke's seed marks QUIET_DAY's daily done, as it did today's before.

    python tools/compose/smoke_clock.py rewrite <docker-compose.yml>   # in place
    python tools/compose/smoke_clock.py day                            # QUIET_DAY
    python tools/compose/smoke_clock.py now                            # QUIET_NOW

deploy.sh runs on the host clock; the smoke gives it QUIET_NOW too (DEPLOY_NOW, #1618), so a
CI run in the morning window of a trading day is not refused for that.
"""

from __future__ import annotations

import sys
from pathlib import Path

# Monday 22:16 Taipei: after the 21:30 daily and the 22:15 watchdog, before the 22:45
# watchdog, the 23:00 daily and the 00:00 news; the us job, the morning jobs and their
# catch-ups do not run on a Monday evening.
QUIET_NOW = "2026-12-14T22:16:00+08:00"
QUIET_DAY = QUIET_NOW[:10]
# The longest a smoke's scheduler may live without a trigger: the CI deploy smoke takes
# under a minute, a run by hand that builds its images some minutes.
QUIET_MINUTES = 25
SERVE = '["python", "-m", "worker.cli", "serve"]'
QUIET_SERVE = f'["python", "-m", "worker.cli", "serve", "--now", "{QUIET_NOW}"]'


def rewrite(text: str) -> str:
    """TEXT, docker-compose.yml, with the scheduler's serve on QUIET_NOW."""

    line = f"    command: {SERVE}\n"
    if text.count(line) != 1:
        raise ValueError(
            f"docker-compose.yml: want the scheduler's command once as {line.strip()!r}, "
            f"found it {text.count(line)} times (tools/compose/smoke_clock.py SERVE, #1531)"
        )
    return text.replace(line, f"    command: {QUIET_SERVE}\n")


def main(argv: list[str]) -> int:
    if argv == ["day"]:
        print(QUIET_DAY)
        return 0
    if argv == ["now"]:
        print(QUIET_NOW)
        return 0
    if len(argv) == 2 and argv[0] == "rewrite":
        path = Path(argv[1])
        try:
            text = rewrite(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            print(f"smoke_clock: {exc}", file=sys.stderr)
            return 1
        path.write_text(text, encoding="utf-8", newline="")
        return 0
    print(
        "usage: smoke_clock.py rewrite <docker-compose.yml> | day | now",
        file=sys.stderr,
    )
    return 64


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
