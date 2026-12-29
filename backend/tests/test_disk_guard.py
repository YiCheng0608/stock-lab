"""The disk space line and the automatic cleanup (#1760): tools/ops/disk_guard.py and .sh,
and how patrol.sh, monitor.sh and event_queue.py use them. A fake docker (its state is a
JSON file its deletes change) and a fake df answer; the clock is DISK_GUARD_NOW."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_coordinator_scripts import (
    OPS,
    Harness,
    _patrol,
    h,  # noqa: F401  (fixture)
    patrol,  # noqa: F401  (fixture)
)
from test_event_monitor import (  # noqa: F401  (mon: fixture)
    _ids,
    _log_lines,
    _monitor,
    _resident,
    _sends,
    _stop,
    _wait_for,
    mon,
)
from test_coordinator_scripts import (  # noqa: F401  (dispatch: fixture)
    _dispatch,
    _git_subcommands,
    _task_file,
    dispatch,
)

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the fakes are POSIX scripts")

TAIPEI = timezone(timedelta(hours=8))
NOON = datetime(2026, 12, 23, 12, 0, tzinfo=TAIPEI)
OLD, NEW = NOON - timedelta(hours=25), NOON - timedelta(hours=23)
ZERO = "0001-01-01T00:00:00Z"
GB = 10**9
NAMES = r"^(t|task-)([0-9]+)([-_.]|$)"
ANON = {"com.docker.volume.anonymous": ""}

FAKE_DOCKER = r"""
import json, os, re, sys, time
from pathlib import Path
def docker(args, fake, print):
    with open(fake / "guard_docker.log", "a") as f:
        f.write(" ".join(args) + "\n")
    path = fake / "guard_docker.json"
    s = json.loads(path.read_text())
    for prefix in s["fail"]:
        if " ".join(args).startswith(prefix):
            sys.exit("Cannot connect to the Docker daemon")
    def save():
        path.write_text(json.dumps(s))
    def field(row, name):
        for part in name.strip(".").split("."):
            row = row[part]
        return json.dumps(row)
    def inspect(rows, key):
        fields = re.findall(r"json (\S+?)}}", args[args.index("--format") + 1])
        wanted = args[args.index("--format") + 2:]
        for row in rows:
            if row[key] in wanted:
                print("\t".join(field(row, x) for x in fields))
    if args[:2] == ["ps", "-aq"]:
        print("\n".join(c["Id"] for c in s["containers"]))
    elif args[0] == "ps":
        service = next(a for a in args if "compose.service=" in a).split("=")[-1]
        print(service if service in s["running"] else "")
    elif args[0] == "exec" and "sh" in args:
        if s["db_sizes"] is None:
            sys.exit("stat: No such file")
        print("\n".join(map(str, s["db_sizes"])))
    elif args[0] == "exec":
        print("Filesystem 1024-blocks Used Available Capacity Mounted on")
        print("overlay 64618496 1 %d 83%% /" % (s["docker_free"] // 1024))
    elif args[:2] == ["container", "inspect"]:
        inspect(s["containers"], "Id")
    elif args[0] == "images":
        print("\n".join(i["Id"] for i in s["images"]))
    elif args[:2] == ["image", "inspect"]:
        inspect(s["images"], "Id")
    elif args[:2] == ["volume", "ls"]:
        print("\n".join(v["Name"] for v in s["volumes"]))
    elif args[:2] == ["volume", "inspect"]:
        inspect(s["volumes"], "Name")
    elif args[:3] == ["buildx", "history", "ls"]:
        for status in s["builds"]:
            print(json.dumps({"status": status}))
    elif args[:2] == ["system", "df"]:
        print(json.dumps(s["usage"]))
    elif args[0] == "rm":
        s["containers"] = [c for c in s["containers"] if c["Name"] != "/" + args[1]]
        save()
    elif args[0] == "rmi":
        for i in s["images"]:
            i["RepoTags"] = [t for t in i["RepoTags"] if t != args[1]]
        save()
    elif args[:2] == ["volume", "rm"]:
        s["volumes"] = [v for v in s["volumes"] if v["Name"] != args[2]]
        save()
    elif args[:2] == ["builder", "prune"]:
        time.sleep(s["prune_seconds"])
        s["docker_free"] += s["prune_frees"]
        save()
    else:
        sys.exit("fake docker: " + " ".join(args))
if __name__ == "__main__":
    docker(sys.argv[1:], Path(os.environ["FAKE_DIR"]), print)
"""
FAKE_DF = r"""
import json, os, sys
from pathlib import Path
def df(fake, print):
    s = json.loads((fake / "guard_docker.json").read_text())
    if s["host_free"] is None:
        sys.exit("df: no")
    print("Filesystem 1024-blocks Used Available Capacity iused ifree %iused Mounted on")
    print("/dev/disk1s1 118181844 1 %d 89%% 541454 119898040 0%% /System/Volumes/Data"
          % (s["host_free"] // 1024))
if __name__ == "__main__":
    df(Path(os.environ["FAKE_DIR"]), print)
"""


def _container(name, state="running", ended=ZERO, image="python:3.12", volumes=()):
    return {
        "Id": f"id-{name}",
        "Name": f"/{name}",
        "State": {"Status": state, "FinishedAt": _at(ended)},
        "Image": f"sha-{image}",
        "Config": {"Image": image},
        "Mounts": [{"Type": "volume", "Name": v} for v in volumes]
        + [{"Type": "bind", "Source": "/x"}],
    }


def _at(value) -> str:
    return value if isinstance(value, str) else value.isoformat()


def _image(ref, created=OLD, tagged=None, more=()):
    return {
        "Id": f"sha-{ref}",
        "RepoTags": [ref, *more],
        "Created": _at(created),
        "Metadata": {"LastTagTime": _at(tagged or created)},
    }


def _volume(name, created=OLD, labels=None):
    return {"Name": name, "CreatedAt": _at(created), "Labels": labels}


def _state() -> dict:
    return {
        "host_free": 100 * GB,
        "docker_free": 7 * GB,  # below a dispatch's 8: all of the build cache goes
        "running": ["scheduler", "api"],
        "prune_frees": 5 * GB,
        "prune_seconds": 0,
        "fail": [],
        "db_sizes": [5 * GB, GB // 2],
        "builds": ["Completed", "Error"],
        "containers": [
            _container("stock-lab-scheduler-1", image="stock-lab-backend:v2"),
            _container(
                "research-9-fetch", image="t9-research:a", volumes=["b" * 64, "stock"]
            ),
            _container("research-8-old", "exited", OLD, "task-8-research:x"),
            _container("research-7-new", "exited", NEW),
            _container("research-6-created", "created"),
            _container("user-db", "exited", OLD, "postgres:16", ["c" * 64]),
            _container("pytest-run", "exited", NEW, "task-5-backend"),
        ],
        "images": [
            _image("stock-lab-backend:v2"),
            _image("stock-lab-backend:v1"),
            _image("python:3.12"),
            _image("task-10-backend:latest"),
            _image("stock-lab-web:t11-a"),
            _image("task-8-research:x"),  # its container goes first
            _image("t9-research:a"),  # a running container's
            _image("task-5-backend:latest"),  # a stopped container's
            _image("task-12-backend:latest", created=NEW),
            _image("task-13-backend:latest", created=OLD, tagged=NEW),
            _image("task-14-backend:latest", tagged=ZERO),
            _image("t15tool:latest"),
        ],
        "volumes": [
            _volume("a" * 64, labels=ANON),
            _volume("b" * 64, labels=ANON),
            _volume("c" * 64, labels=ANON),
            _volume("d" * 64, NEW, ANON),
            _volume("e" * 64),  # no label: not known to be anonymous
            _volume("f" * 64, "?", ANON),
            _volume("stock-lab-research", labels=ANON),
            _volume("stock-lab-data"),
            _volume("task-10_db", NOON - timedelta(hours=13)),
            _volume("task-12_db", NOON - timedelta(hours=11)),
        ],
        "usage": {
            "Volumes": [
                {"Name": "stock-lab-research", "Size": "28.16GB"},
                {"Name": "task-10_db", "Size": "900MB"},
                {"Name": "task-12_db", "Size": "6.1GB"},
                {"Name": "stock-lab-data", "Size": "6.8GB"},
            ],
            "Images": [
                {"Repository": "task-12-backend", "Tag": "latest"}
                | {"UniqueSize": "2.76GB"},
                {"Repository": "python", "Tag": "3.12", "UniqueSize": "178.1MB"},
            ],
            "Containers": [
                {"Names": "user-db", "Size": "3.5MB (virtual 3GB)"},
            ],
            "BuildCache": [{"Size": "114MB", "Shared": "false"}],
        },
    }


# The same fakes for disk_guard.py in this process.
FAKES: dict = {"__name__": "fakes"}
exec(FAKE_DOCKER, FAKES)
exec(FAKE_DF, FAKES)
sys.path.insert(0, str(OPS))
import disk_guard as tool  # noqa: E402

REMOVED = [
    "removed:container:research-8-old",
    "removed:image:task-10-backend:latest",
    "removed:image:stock-lab-web:t11-a",
    "removed:image:task-8-research:x",
    f"removed:volume:{'a' * 64}",
    "removed:build_cache",
]
DELETES = ("rm ", "rmi ", "volume rm", "builder prune", "image prune", "system prune")


# coordinator_lib.sh's task_owners when every task image of _state() is this project's.
OWNED = (5, 8, 9, 10, 11, 12, 13, 14)
OWNERS = " ".join(f"{n}=ours" for n in OWNED)


class Guard:
    def __init__(self, root: Path, logs: Path | None = None):
        # workflow.json's anonymous_volumes for main(); "file": as the repository has it
        self.anonymous: object = "file"
        self.fake, self.bin = root / "fake", root / "bin"
        self.logs = logs or root / "logs"
        for d in (self.fake, self.bin, self.logs):
            d.mkdir(parents=True, exist_ok=True)
        for name, body in (("docker", FAKE_DOCKER), ("df", FAKE_DF)):
            path = self.bin / name
            path.write_text(f"#!{sys.executable}\n{body}", encoding="utf-8")
            path.chmod(0o755)
        self.set(**_state())

    def state(self) -> dict:
        path = self.fake / "guard_docker.json"
        return json.loads(path.read_text()) if path.exists() else {}

    def set(self, **change) -> None:
        text = json.dumps({**self.state(), **change})
        (self.fake / "guard_docker.json").write_text(text)

    def start(self, *args: str, at: datetime = NOON) -> subprocess.Popen:
        env = {k: v for k, v in os.environ.items() if not k.startswith("STOCK_")}
        env.update(
            PATH=f"{self.bin}{os.pathsep}{env['PATH']}",
            FAKE_DIR=str(self.fake),
            DISK_GUARD_NOW=str(at.timestamp()),
        )
        command, *rest = args
        return subprocess.Popen(
            [sys.executable, "-X", "utf8", str(OPS / "disk_guard.py")]
            + [command, str(self.logs), *rest],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
        )

    def main(self, *args: str, at: datetime = NOON) -> tuple[int, str]:
        """disk_guard.py in this process, its commands answered by the fakes here (the
        shell scripts' tests below run the real ones)."""

        def call(*argv: str, limit: float = 0) -> str:
            lines: list[str] = []
            try:
                if argv[0] == "df":
                    FAKES["df"](self.fake, lines.append)
                else:
                    FAKES["docker"](list(argv[1:]), self.fake, lines.append)
            except SystemExit as e:
                raise tool.Unread(f"{' '.join(argv[:2])} 失敗：{e.code}") from None
            return "".join(f"{x}\n" for x in lines)

        raw = io.BytesIO()
        command, *rest = args
        # As disk_guard.sh when every task of the images is this project's (#1973).
        if command != "patrol" and "--owners" not in rest:
            rest += ["--owners", OWNERS]
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(tool, "call", call)
            if self.anonymous != "file":
                config = dict(tool.workflow_config.require())
                config["disk_guard"] = {**config["disk_guard"]}
                config["disk_guard"].pop("anonymous_volumes", None)
                if self.anonymous != "no key":
                    config["disk_guard"]["anonymous_volumes"] = self.anonymous
                patch.setattr(tool.workflow_config, "require", lambda: config)
            patch.setattr(tool, "now", at.timestamp)
            patch.setattr(sys, "stdout", io.TextIOWrapper(raw, "utf-8"))
            patch.setattr(sys, "stderr", io.TextIOWrapper(io.BytesIO(), "utf-8"))
            code = tool.main([command, str(self.logs), *rest])
            sys.stdout.flush()
            return code, raw.getvalue().decode("utf-8")

    def run(self, *args: str, at: datetime = NOON) -> str:
        code, out = self.main(*args, at=at)
        assert code == 0, out
        return out

    def tick(self, at: datetime = NOON) -> str:
        return self.run("tick", "--names", NAMES, at=at)

    def deletes(self) -> list[str]:
        path = self.fake / "guard_docker.log"
        lines = path.read_text().splitlines() if path.exists() else []
        return [x for x in lines if x.startswith(DELETES)]

    def report(self) -> dict:
        return json.loads((self.logs / "disk-guard.json").read_text("utf-8"))


@pytest.fixture
def guard(tmp_path) -> Guard:
    return Guard(tmp_path)


# --- AC-1: what goes and what stays ------------------------------------------------------


def test_below_the_limit_the_four_kinds_go_and_the_rest_stays(guard: Guard) -> None:
    """With the repository's workflow.json: unused anonymous volumes go too (#1790)."""
    before = guard.state()
    assert "reason=low removed=6 alert=0" in guard.tick()
    steps = guard.report()["steps"]
    assert [s for s in steps if s.startswith("removed:")] == REMOVED
    assert not [s for s in steps if s.startswith(("failed:", "skipped:"))]
    assert "kept:image:t9-research:a:in_use" in steps
    assert "kept:image:task-5-backend:latest:in_use" in steps
    assert "kept:image:task-12-backend:latest:recent" in steps
    assert "kept:image:task-13-backend:latest:recent" in steps
    assert "kept:image:task-14-backend:latest:time_unreadable" in steps
    assert f"kept:volume:{'b' * 64}:in_use" in steps
    assert f"kept:volume:{'c' * 64}:in_use" in steps  # by a stopped container
    assert f"kept:volume:{'d' * 64}:recent" in steps
    assert f"kept:volume:{'f' * 64}:time_unreadable" in steps
    # Nothing but the six was asked for, and none with force.
    assert guard.deletes() == [
        "rm research-8-old",
        "rmi task-10-backend:latest",
        "rmi stock-lab-web:t11-a",
        "rmi task-8-research:x",
        f"volume rm {'a' * 64}",
        "builder prune -f --all",
    ]
    after = guard.state()
    named = {v["Name"] for v in before["volumes"]} - {"a" * 64}
    assert {v["Name"] for v in after["volumes"]} == named
    assert len(after["containers"]) == len(before["containers"]) - 1


@pytest.mark.parametrize(
    ("fail", "left"),
    [
        ("ps -aq", 0),
        ("container inspect", 0),
        ("images", 3),  # the container, the anonymous volume, the build cache
        ("image inspect", 3),
        ("volume ls", 5),
        ("volume inspect", 5),
        ("buildx history", 5),
    ],
)
def test_what_cannot_be_read_deletes_nothing_it_decides(
    guard: Guard, fail: str, left: int
) -> None:
    guard.set(fail=[fail])
    guard.tick()
    assert len(guard.deletes()) == left, guard.deletes()
    assert [s for s in guard.report()["steps"] if s.startswith("skipped:")]


def test_a_running_build_keeps_the_build_cache(guard: Guard) -> None:
    guard.set(builds=["Completed", "Running"])
    guard.tick()
    assert "kept:build_cache:build_running" in guard.report()["steps"]
    assert not [d for d in guard.deletes() if d.startswith("builder")]


def test_a_delete_docker_refuses_is_a_step_and_the_rest_goes_on(guard: Guard) -> None:
    guard.set(fail=["rmi task-10-backend", "rm research-8-old"])
    guard.tick()
    steps = guard.report()["steps"]
    assert [s for s in steps if s.startswith("failed:image:task-10-backend:latest:")]
    # Its container is still there, so the image it uses is too.
    assert "kept:image:task-8-research:x:in_use" in steps
    assert "removed:build_cache" in steps


def test_without_good_docker_settings_nothing_is_deleted(guard: Guard) -> None:
    guard.run("tick", "--names", NAMES, "--problem", "缺鍵 task_prefixes")
    guard.run("run", "--names", "")
    assert guard.deletes() == []
    assert guard.report()["steps"][0].startswith("skipped:docker:config:")


@pytest.mark.parametrize("value", ["no key", "list", "刪", "Delete", None, True])
def test_anonymous_volumes_are_only_listed_unless_told_to_delete(
    guard: Guard, value
) -> None:
    guard.anonymous = value
    state = guard.state()
    state["usage"]["Volumes"].append({"Name": "a" * 64, "Size": "140MB"})
    guard.set(usage=state["usage"], prune_frees=0)
    guard.tick()
    assert not [d for d in guard.deletes() if d.startswith("volume")]
    assert len(guard.deletes()) == 5  # the other kinds go all the same
    report = guard.report()
    assert f"kept:volume:{'a' * 64}:list_only" in report["steps"]
    # The unused one alone: not one in use, a new one or a named one.
    found = [x["name"] for x in report["listed"] if x.get("anonymous")]
    assert found == ["a" * 64]
    assert "沒人用的匿名 volume 1 個共 0.1 GB" in report["alert"]["summary"]
    assert "沒人用的匿名 volume 1 個共 0.1 GB" in guard.main("patrol")[1]


def test_dry_run_lists_and_changes_nothing(guard: Guard) -> None:
    before = guard.state()
    report = json.loads(guard.run("run", "--names", NAMES, "--dry-run"))
    would = [s for s in report["steps"] if s.startswith("would_remove:")]
    assert would == [s.replace("removed:", "would_remove:") for s in REMOVED]
    assert guard.deletes() == [] and guard.state() == before
    assert not (guard.logs / "disk-guard.json").exists()


# --- AC-2: when --------------------------------------------------------------------------


def _taipei(hour: int, minute: int = 0, day: int = 23) -> datetime:
    return datetime(2026, 12, day, hour, minute, tzinfo=TAIPEI)


def test_above_the_limits_it_cleans_once_a_day(guard: Guard) -> None:
    guard.set(docker_free=50 * GB)
    assert guard.tick(_taipei(4, 20)) == ""
    assert guard.deletes() == []
    assert "reason=daily" in guard.tick(_taipei(4, 30))
    # The daily run keeps the build cache used in the last day.
    assert guard.deletes()[-1] == "builder prune -f --all --filter until=24h"
    n = len(guard.deletes())
    for at in (_taipei(4, 40), _taipei(12), _taipei(23, 59), _taipei(4, 0, day=24)):
        assert guard.tick(at) == ""
    assert len(guard.deletes()) == n
    assert "reason=daily" in guard.tick(_taipei(4, 30, day=24))


def test_a_day_without_docker_is_tried_again(guard: Guard) -> None:
    guard.set(docker_free=50 * GB, fail=["ps -aq"])
    guard.tick(_taipei(4, 30))
    guard.set(fail=[])
    assert guard.tick(_taipei(7, 0)) == ""
    assert "reason=daily" in guard.tick(_taipei(7, 30))


@pytest.mark.parametrize(
    ("at", "cleans"),
    [
        ((7, 59), True),
        ((8, 0), False),  # a prune started now could reach 08:15
        ((8, 15), False),
        ((8, 50), False),
        ((8, 51), True),
        ((20, 30), False),  # Orca's own daily sweep
        ((20, 59), True),
        ((21, 0), False),
        ((23, 30), False),
        ((23, 31), True),
    ],
)
def test_nothing_is_cleaned_in_the_windows(guard: Guard, at, cleans: bool) -> None:
    guard.tick(_taipei(*at))
    assert bool(guard.deletes()) is cleans
    code, _ = guard.main("run", "--names", NAMES, at=_taipei(*at))
    assert code == (0 if cleans else 3)
    assert bool(guard.deletes()) is cleans


def test_two_triggers_at_once_clean_once(guard: Guard) -> None:
    guard.set(prune_seconds=1.5)
    both = [guard.start("tick", "--names", NAMES) for _ in range(2)]
    outs = [p.communicate(timeout=60)[0] for p in both]
    assert sorted(bool(o) for o in outs) == [False, True], outs
    assert sum(d.startswith("builder") for d in guard.deletes()) == 1


def test_a_dispatch_beside_a_tick_does_not_clean_again(guard: Guard) -> None:
    guard.set(prune_seconds=2)
    tick = guard.start("tick", "--names", NAMES)
    _wait_for(lambda: any(d.startswith("builder") for d in guard.deletes()), 120)
    need = guard.start("need", "--names", NAMES)
    out, err = need.communicate(timeout=60)
    tick.communicate(timeout=60)
    assert need.returncode == 0, out + err
    assert sum(d.startswith("builder") for d in guard.deletes()) == 1
    assert guard.report()["reason"] == "low"


def test_between_the_limits_only_the_old_build_cache_goes(guard: Guard) -> None:
    guard.set(docker_free=10 * GB, prune_frees=0)
    guard.tick()
    assert guard.deletes()[-1] == "builder prune -f --all --filter until=24h"


def test_below_the_limit_the_next_run_is_three_hours_later(guard: Guard) -> None:
    guard.set(prune_frees=0)
    assert guard.tick() and not guard.tick(NOON + timedelta(minutes=179))
    assert guard.tick(NOON + timedelta(minutes=180))


# --- the lists and the event ----------------------------------------------------------------


def test_old_db_copies_and_large_things_are_listed(guard: Guard) -> None:
    guard.tick()
    listed = {x["name"]: x for x in guard.report()["listed"]}
    # task-12_db is a copy under 12 hours old: over 1 GB, but not listed yet.
    assert set(listed) == {
        "stock-lab-research",
        "stock-lab-data",
        "task-12-backend:latest",
        "task-10_db",
    }
    assert listed["task-10_db"]["issue"] == 10 and listed["task-10_db"]["hours"] == 13
    assert listed["stock-lab-research"]["issue"] is None
    names = [x["name"] for x in guard.report()["largest"]]
    assert names[:3] == ["stock-lab-research", "stock-lab-data", "task-12_db"]
    assert len(names) == 5


def test_still_low_wakes_the_coordinator_once(mon: Harness) -> None:  # noqa: F811
    guard = Guard(mon.root / "guard", mon.data / "logs")
    guard.set(prune_frees=0, host_free=12 * GB)
    # The monitor's clock (test_coordinator_scripts.NOW) is 2026-10-25 20:00 in Taipei.
    at = datetime(2026, 10, 25, 19, 59, tzinfo=TAIPEI)
    assert "alert=1" in guard.tick(at)
    _monitor(mon)
    found = [i for i in _ids(mon) if i.startswith("disk_low:")]
    assert found == ["disk_low:2026-10-25T11:59:00Z"]
    event = next(
        json.loads(x)
        for x in (guard.logs / "events.jsonl").read_text("utf-8").splitlines()
        if '"disk_low"' in x
    )
    assert event["tier"] == "now"
    assert "主機可用 12.0 GB（門檻 15，低於門檻）" in event["summary"]
    assert "stock-lab-research 28.2 GB、stock-lab-data 6.8 GB" in event["summary"]
    assert len(_sends(mon)) == 1
    # The next run, still low, keeps the alert for 12 hours: no second event.
    alert = guard.report()["alert"]
    assert guard.tick(at + timedelta(hours=4))
    assert guard.report()["alert"] == alert
    _monitor(mon, at=int(at.timestamp()) + 5 * 3600)
    assert [i for i in _ids(mon) if i.startswith("disk_low:")] == found
    assert guard.tick(at + timedelta(hours=13))
    assert guard.report()["alert"]["id"] != alert["id"]


def test_enough_after_the_cleanup_is_no_event(mon: Harness) -> None:  # noqa: F811
    guard = Guard(mon.root / "guard", mon.data / "logs")
    guard.tick()
    assert guard.report()["alert"] is None
    _monitor(mon)
    assert not [i for i in _ids(mon) if i.startswith("disk_low:")]


# --- monitor.sh and patrol.sh ------------------------------------------------------------


def _install(h: Harness) -> Guard:  # noqa: F811
    """The scripts and the fakes in the sandbox the shell scripts run in."""
    guard = Guard(h.root / "guard", h.data / "logs")
    for name in ("disk_guard.py", "disk_guard.sh"):
        (h.ops / name).write_bytes((OPS / name).read_bytes())
    for name in ("docker", "df"):
        text = (guard.bin / name).read_text("utf-8")
        text = text.replace('os.environ["FAKE_DIR"]', repr(str(guard.fake)))
        (h.bin / name).write_text(text, encoding="utf-8")
        (h.bin / name).chmod(0o755)
    for n in OWNED:  # what says they are this project's (#1973)
        _task_file(h, n)
    return guard


def test_the_resident_monitor_cleans_and_goes_on_polling(mon: Harness) -> None:  # noqa: F811
    guard = _install(mon)
    mon.orca_worktrees()  # whole, with no other project's task (#1948)
    proc = _resident(mon, MONITOR_SLEEP="0.2", DISK_GUARD_NOW=str(NOON.timestamp()))
    try:
        _wait_for(lambda: _log_lines(mon, "disk_guard"), 120)
        _wait_for(lambda: len(_log_lines(mon, "poll")) >= 3, 120)
    finally:
        _stop(proc)
    lines = _log_lines(mon, "disk_guard")
    assert len(lines) == 1 and "reason=low removed=6" in lines[0], lines
    _six_and_one_volume(guard)


@pytest.mark.parametrize("args", [("--once",), ("--once", "--record-only")])
def test_one_poll_of_a_backup_monitor_cleans_nothing(
    mon: Harness,  # noqa: F811
    args: tuple,
) -> None:
    guard = _install(mon)
    result = mon.run("monitor.sh", *args, DISK_GUARD_NOW=str(NOON.timestamp()))
    assert result.returncode == 0, result.stderr
    time.sleep(0.5)
    assert guard.deletes() == []


def _six_and_one_volume(guard: Guard) -> None:
    """The shell entries read the repository's workflow.json: of the volumes, the unused
    anonymous one alone goes."""
    assert len(guard.deletes()) == 6
    volumes = [d for d in guard.deletes() if d.startswith("volume")]
    assert volumes == [f"volume rm {'a' * 64}"]


def _disk_lines(h: Harness) -> list[str]:  # noqa: F811
    result = _patrol(h)
    assert result.returncode == 0, result.stdout + result.stderr
    lines = result.stdout.splitlines()
    first = next(i for i, x in enumerate(lines) if x.startswith("磁碟："))
    return lines[first : first + 2]


def test_patrol_prints_the_free_space(patrol: Harness) -> None:  # noqa: F811
    _install(patrol).set(docker_free=20 * GB)
    assert _disk_lines(patrol)[0] == (
        "磁碟：主機可用 100.0 GB（門檻 15）；Docker 可用 20.0 GB（門檻 12）"
        "；還沒有自動清理的紀錄"
    )


def test_patrol_marks_a_number_below_its_limit(patrol: Harness) -> None:  # noqa: F811
    guard = _install(patrol)
    usage = guard.state()["usage"]
    usage["Volumes"].append({"Name": "a" * 64, "Size": "140MB"})  # deleted: not listed
    guard.set(host_free=11.4 * GB, prune_frees=0, usage=usage)
    guard.tick()
    line, listed = _disk_lines(patrol)
    assert line == (
        "磁碟：主機可用 11.4 GB（門檻 15，低於門檻）；Docker 可用 7.0 GB（門檻 12，低於門檻）"
        "；上次清理 台北 12-23 12:00，刪 6 項"
    )
    assert listed == (
        "  只列不刪（那時的大小）：task-12-backend:latest 2.8 GB（#12）、"
        "task-10_db 0.9 GB（#10，13 小時）"
    )


def test_patrol_says_what_it_could_not_read(patrol: Harness) -> None:  # noqa: F811
    _install(patrol).set(host_free=None, running=[])
    line = _disk_lines(patrol)[0]
    assert "主機讀不到（df -kP 失敗（exit 1）：df: no）" in line
    assert "Docker 讀不到（stock-lab 的 scheduler 與 api 容器都沒在跑）" in line
    assert "低於門檻" not in line


def test_the_shell_entry_passes_the_task_names(h: Harness) -> None:  # noqa: F811
    guard = _install(h)
    result = h.run("disk_guard.sh", "run", DISK_GUARD_NOW=str(NOON.timestamp()))
    assert result.returncode == 0, result.stderr
    steps = json.loads(result.stdout)["steps"]
    assert [s for s in steps if s.startswith("removed:")] == REMOVED
    _six_and_one_volume(guard)
    assert h.run("disk_guard.sh", "tick", "--dry-run").returncode == 64
    # A bad Docker key: as close_task.sh and sweep.sh, no delete.
    config = json.loads((h.ops / "workflow.json").read_text("utf-8"))
    del config["task_prefixes"]
    (h.ops / "workflow.json").write_text(json.dumps(config), encoding="utf-8")
    n = len(guard.deletes())
    result = h.run("disk_guard.sh", "run", DISK_GUARD_NOW=str(NOON.timestamp()))
    assert "缺鍵 task_prefixes" in json.loads(result.stdout)["steps"][0]
    assert len(guard.deletes()) == n


def _shell_run(h: Harness) -> list[str]:  # noqa: F811
    result = h.run("disk_guard.sh", "run", DISK_GUARD_NOW=str(NOON.timestamp()))
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)["steps"]


def test_an_image_another_project_may_own_stays(h: Harness) -> None:  # noqa: F811
    """#1948: another repo has a worktree of its own Issue 10, and ~/t11's task file is
    another project's: the images of 10 and 11 stay with the reason, that of 8 goes."""
    guard = _install(h)
    h.orca_worktrees(("repo-other", "/x/task-10-dev", "task/10-dev"))
    _task_file(h, 11, "YiCheng0608/workflow")
    steps = _shell_run(h)
    assert "kept:image:task-10-backend:latest:other_project" in steps
    assert "kept:image:stock-lab-web:t11-a:other_project" in steps
    assert [d for d in guard.deletes() if d.startswith("rmi")] == [
        "rmi task-8-research:x"
    ]


@pytest.mark.parametrize("how", ["fails", "hangs"])
def test_without_orcas_list_every_task_image_stays(h: Harness, how: str) -> None:  # noqa: F811
    """#1948: Orca's list not read, or not in time: no task's image goes; the research
    container, the anonymous volume and the build cache go as ever."""
    guard = _install(h)
    if how == "fails":
        h.answer("orca_worktree_list", {"ok": False, "error": {"code": "x"}})
    else:
        h.write("orca_worktree_list.hook", "sleep 60\n")
    started = time.monotonic()
    steps = _shell_run(h)
    assert time.monotonic() - started < 45
    assert "kept:image:task-10-backend:latest:other_projects_unreadable" in steps
    assert guard.deletes() == [
        "rm research-8-old",
        f"volume rm {'a' * 64}",
        "builder prune -f --all",
    ]


@pytest.mark.parametrize(
    ("file", "worktree", "why"),
    [
        ("YiCheng0608/stock-lab", False, None),
        (None, True, None),
        (None, False, "no_task_file"),
        ("both", True, "both_projects"),
        ("nothing", False, "no_task_link"),
        ("unreadable", True, "task_file_unreadable"),
    ],
)
def test_an_image_goes_only_with_evidence_that_it_is_ours(
    h: Harness,  # noqa: F811
    file: str | None,
    worktree: bool,
    why: str | None,
) -> None:
    """#1973 AC-3: the same judgement as sweep.sh and close_task.sh (not_ours): the task file
    or a worktree of this repo; else the image stays with their reason."""
    guard = _install(h)
    path = _task_file(h, 10, "YiCheng0608/workflow" if file == "both" else file or "x")
    if file == "both":
        other = path.read_text("utf-8")
        path.write_text(f"{other}{other.replace('workflow', 'stock-lab')}", "utf-8")
    elif file == "nothing":
        path.write_text("#10", encoding="utf-8")
    elif file in (None, "unreadable"):
        path.unlink()
        path.mkdir() if file else path.parent.rmdir()
    if worktree:
        h.write(
            "git_worktrees.txt",
            f"worktree {h.repo.as_posix()}\nHEAD {'a' * 40}\n\n"
            f"worktree /x/task-10-a\nHEAD {'a' * 40}\nbranch refs/heads/task/10-a\n\n",
        )
    steps = _shell_run(h)
    if why:
        assert f"kept:image:task-10-backend:latest:{why}" in steps, steps
        assert "rmi task-10-backend:latest" not in guard.deletes()
    else:
        assert "removed:image:task-10-backend:latest" in steps, steps
    assert "removed:image:stock-lab-web:t11-a" in steps


@pytest.mark.parametrize("owners", ["", " ", "?", "10=ours x", "10", "none"])
def test_no_answer_about_the_owners_is_not_ours(guard: Guard, owners: str) -> None:
    """PR #1949 review 1: nothing at all is what a subshell of disk_guard.sh that was killed
    prints: every task image stays. #1973: with "none" too, as nothing says they are ours."""
    guard.run("tick", "--names", NAMES, "--owners", owners)
    assert not [d for d in guard.deletes() if d.startswith("rmi")]
    why = "no_task_file" if owners == "none" else "other_projects_unreadable"
    assert f"kept:image:task-10-backend:latest:{why}" in guard.report()["steps"]
    assert "removed:build_cache" in guard.report()["steps"]


# --- AC-5: space before a copy and before a dispatch -----------------------------------------

COPY = ("need", "--names", NAMES, "--copy-of", "/data/stock.db")


def _need(guard: Guard, *args: str, at: datetime = NOON) -> tuple[int, str]:
    code, out = guard.main(*args, at=at)
    return code, out.strip()


def test_a_copy_with_room_cleans_nothing(guard: Guard) -> None:
    # 5.5 GB and the margin of 2; the limits (12 GB) are not a copy's.
    guard.set(docker_free=8 * GB)
    assert _need(guard, *COPY)[0] == 0
    assert guard.deletes() == []


def test_a_copy_without_room_cleans_first(guard: Guard) -> None:
    guard.set(docker_free=5 * GB)
    code, out = _need(guard, *COPY)
    assert code == 0 and "（已清理，刪 6 項）" in out
    assert guard.report()["reason"] == "need"


def test_a_copy_still_without_room_is_refused(guard: Guard) -> None:
    guard.set(docker_free=5 * GB, prune_frees=0)
    code, out = _need(guard, *COPY)
    assert code == 1 and len(guard.deletes()) == 6
    assert (
        "磁碟空間不夠（已清理，刪 6 項）：Docker 可用 5.0 GB，要 7.5 GB，還差 2.5 GB；"
        "Docker 內最大的占用：stock-lab-research 28.2 GB、" in out
    )
    # A copy to a directory of the host needs the host's space.
    assert _need(guard, *COPY, "--to", "host")[0] == 0
    guard.set(host_free=7 * GB)
    code, out = _need(guard, *COPY, "--to", "host")
    assert code == 1 and "主機可用 7.0 GB，要 7.5 GB，還差 0.5 GB" in out


def test_a_copy_without_room_in_a_window_is_refused_uncleaned(guard: Guard) -> None:
    guard.set(docker_free=5 * GB)
    code, out = _need(guard, *COPY, at=_taipei(22))
    assert code == 1 and "不清理的時段" in out and "還差 2.5 GB" in out
    assert guard.deletes() == []


@pytest.mark.parametrize("change", [{"db_sizes": None}, {"running": []}])
def test_a_copy_is_refused_when_the_space_cannot_be_read(guard: Guard, change) -> None:
    guard.set(**change)
    code, out = _need(guard, *COPY)
    assert code == 1 and "量不到" in out
    assert guard.deletes() == []


def test_the_api_answers_while_the_scheduler_is_stopped(guard: Guard) -> None:
    guard.set(docker_free=8 * GB, running=["api"])
    assert _need(guard, *COPY)[0] == 0


def test_a_dispatch_between_the_limits_cleans_once_and_goes_on(guard: Guard) -> None:
    guard.set(host_free=12.9 * GB, docker_free=20 * GB)
    code, out = _need(guard, "need", "--names", NAMES)
    assert code == 0 and "已清理" in out and "低於門檻" in out
    n = len(guard.deletes())
    assert guard.deletes()[-1].endswith("until=24h")
    code, out = _need(guard, "need", "--names", NAMES, at=NOON + timedelta(hours=1))
    assert code == 0 and "已清理" not in out and len(guard.deletes()) == n


def test_a_failure_is_not_a_refusal(guard: Guard) -> None:
    (guard.logs / "disk-guard.lock").mkdir()  # the lock file cannot be opened
    assert _need(guard, "need", "--names", NAMES)[0] == 2


def _dispatched(h: Harness) -> tuple[subprocess.CompletedProcess, list[str]]:  # noqa: F811
    result = h.run(
        "dispatch.sh",
        "282",
        "dryrun",
        "--task-file",
        (h.root / "task.md").as_posix(),
        DISK_GUARD_NOW=str(NOON.timestamp()),
    )
    made = [c for c in h.calls("orca") if c.startswith(("worktree create", "terminal"))]
    return result, made


@pytest.fixture
def task(dispatch: Harness) -> Harness:  # noqa: F811
    (dispatch.root / "task.md").write_text("任務\n", encoding="utf-8")
    return dispatch


def test_dispatch_without_space_cleans_and_makes_nothing(task: Harness) -> None:
    guard = _install(task)
    guard.set(prune_frees=0)
    result, made = _dispatched(task)
    assert result.returncode == 1, result.stdout + result.stderr
    line = json.loads(result.stdout.strip().splitlines()[-1])
    assert "Docker 可用 7.0 GB，要 8.0 GB，還差 1.0 GB" in line["error"]
    assert "stock-lab-research 28.2 GB" in line["error"]
    _six_and_one_volume(guard)
    assert made == [] and line["worktree"] == ""
    assert not {"fetch", "branch", "worktree"} & set(_git_subcommands(task))


def test_dispatch_goes_on_when_the_cleanup_made_room(task: Harness) -> None:
    guard = _install(task)
    result, made = _dispatched(task)
    assert result.returncode == 0, result.stdout + result.stderr
    _six_and_one_volume(guard)
    assert made


def test_dispatch_goes_on_when_the_space_cannot_be_read(task: Harness) -> None:
    guard = _install(task)
    guard.set(host_free=None, running=[])
    result, made = _dispatched(task)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "主機讀不到" in result.stderr and "Docker 讀不到" in result.stderr
    assert made and guard.deletes() == []


def test_dispatch_between_the_limits_goes_on(task: Harness) -> None:
    guard = _install(task)
    guard.set(docker_free=10 * GB, prune_frees=0)
    result, made = _dispatched(task)
    assert result.returncode == 0, result.stdout + result.stderr
    _six_and_one_volume(guard)
    assert made


def test_dispatch_goes_on_when_the_check_fails(task: Harness) -> None:
    guard = _install(task)
    (guard.logs / "disk-guard.lock").mkdir()
    result, made = _dispatched(task)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "沒有檢查" in result.stderr and made


def _copy_tool(monkeypatch, tmp_path: Path, free: list, cleaned: list):
    """copy_db.py with FREE as the answers of disk_usage, a cleanup noted in CLEANED."""
    spec = importlib.util.spec_from_file_location("_copy_db_room", OPS / "copy_db.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)

    def usage(path):
        value = free.pop(0)
        if isinstance(value, OSError):
            raise value
        return SimpleNamespace(free=value)

    def run(args, **kwargs):
        cleaned.append(args)
        doc = {"largest": [{"name": "stock-lab-research", "bytes": 28 * GB}]}
        return SimpleNamespace(stdout=json.dumps(doc).encode())

    monkeypatch.setattr(tool, "shutil", SimpleNamespace(disk_usage=usage))
    monkeypatch.setattr(tool.subprocess, "run", run)
    src = tmp_path / "src" / "stock.db"
    src.parent.mkdir()
    with contextlib.closing(sqlite3.connect(src)) as c:
        c.execute("CREATE TABLE t (x)")
    return tool, ["--src", str(src), "--dest", str(tmp_path / "out")]


def test_copy_db_cleans_then_copies(monkeypatch, tmp_path) -> None:
    cleaned: list = []
    copier, args = _copy_tool(monkeypatch, tmp_path, [GB, 3 * GB], cleaned)
    assert copier.main(args) == 0
    assert cleaned == [["bash", str(OPS / "disk_guard.sh"), "run"]]
    assert (tmp_path / "out" / "stock.db").is_file()


@pytest.mark.parametrize("alone", [False, True])
def test_copy_db_without_room_leaves_nothing(
    monkeypatch, tmp_path, capsys, alone: bool
) -> None:
    cleaned: list = []
    copier, args = _copy_tool(monkeypatch, tmp_path, [GB, GB], cleaned)
    if alone:  # mounted alone into a container
        monkeypatch.setattr(copier, "GUARD", tmp_path / "none.sh")
    assert copier.main(args) == 1
    err = capsys.readouterr().err
    assert "1.0 GB free, 2.0 GB needed, 1.0 GB short" in err
    assert ("disk_guard.sh need" if alone else "stock-lab-research 28.0 GB") in err
    assert len(cleaned) == (0 if alone else 1)
    assert not (tmp_path / "out").exists()


def test_copy_db_refuses_when_the_room_cannot_be_read(
    monkeypatch, tmp_path, capsys
) -> None:
    copier, args = _copy_tool(monkeypatch, tmp_path, [OSError("no statfs")], [])
    assert copier.main(args) == 1
    assert "cannot read the free space" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()
