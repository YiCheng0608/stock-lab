"""The pr job of .github/workflows/pr.yml: checks.py pr on the pull request as it is now (#1758).

pr.yml runs on every pull_request event, ci.yml only when the code or the base may have
changed, so an edited body or a label reruns nothing but this job. Two things follow:

* The body and the labels are read from the API when the job runs, not from the event. Two
  events close together (a PR opened, then labeled) start two runs that may end in either
  order; both judge the same current text, so whichever check GitHub takes as the newest of
  the name `pr` is right, and neither run has to cancel the other.
* Changing the PR's base branch is an `edited` event too, and the head commit keeps its
  `required` from the run against the old base. That run says nothing about the new one, so
  the job is red until ci.yml has started a run on this head after the change.

Only the standard library: the job has no setup-python.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

CHECKS = Path(__file__).with_name("checks.py")
CI_WORKFLOW = "ci.yml"
PAGE = 100


def get(path: str, attempts: int = 3):
    """The API's answer for a path of this repository; a failure is tried again, then raised."""
    url = (
        f"{os.environ['GITHUB_API_URL']}/repos/{os.environ['GITHUB_REPOSITORY']}/{path}"
    )
    headers = {
        "Authorization": f"Bearer {os.environ['TOKEN']}",
        "Accept": "application/vnd.github+json",
    }
    for left in range(attempts - 1, -1, -1):
        try:
            request = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.load(response)
        except (OSError, ValueError):
            if not left:
                raise
            time.sleep(float(os.environ.get("PR_LIVE_RETRY_SECONDS", "3")))


def base_changed_at(number: int) -> str | None:
    """When the PR's base branch was last changed, or None."""
    changed, page = [], 1
    while True:
        events = get(f"issues/{number}/events?per_page={PAGE}&page={page}")
        changed += [
            e["created_at"]
            for e in events
            if e["event"] in ("base_ref_changed", "automatic_base_change_succeeded")
        ]
        if len(events) < PAGE:
            return max(changed, default=None)
        page += 1


def stale_base(number: int, head: str) -> str | None:
    """Why the full run of this head does not count for the PR's base, or None."""
    changed = base_changed_at(number)
    if changed is None:
        return None
    runs = get(
        f"actions/workflows/{CI_WORKFLOW}/runs"
        f"?event=pull_request&head_sha={head}&per_page={PAGE}"
    )["workflow_runs"]
    # ISO times of one format compare as text. With no run there is no `required` either.
    newest = max((r["created_at"] for r in runs), default=None)
    if newest is None or newest >= changed:
        return None
    return (
        f"the base branch was changed at {changed}, after the newest full run of this head "
        f"({newest}): close and reopen the PR, or push a commit, to run CI against it"
    )


def main() -> int:
    number = int(os.environ["PR_NUMBER"])
    pull = get(f"pulls/{number}")
    base = subprocess.check_output(
        ["git", "rev-parse", f"refs/remotes/origin/{pull['base']['ref']}"], text=True
    ).strip()
    env = {
        **os.environ,
        "PR_BODY": pull["body"] or "",
        "PR_LABELS": json.dumps([label["name"] for label in pull["labels"]]),
    }
    # The token is for the reads above only.
    del env["TOKEN"]
    code = subprocess.run(
        [sys.executable, "-B", str(CHECKS), "pr", "--base", base], env=env
    ).returncode
    # The head of the event, not the live one: this check is on that commit.
    problem = stale_base(number, os.environ["HEAD_SHA"])
    if problem:
        print(f"base: {problem}", file=sys.stderr)
        return 1
    return code


if __name__ == "__main__":
    sys.exit(main())
