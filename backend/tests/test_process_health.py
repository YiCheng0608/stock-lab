"""The daily process check (#1762): tools/ops/process_health.py, its limits, and how
monitor.sh and event_queue.py use it. gh, orca and ps are answered by a fake here."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from test_coordinator_scripts import OPS, Harness, h  # noqa: F401  (h: fixture)
from test_event_monitor import (  # noqa: F401  (mon: fixture)
    _ids,
    _log_lines,
    _monitor,
    _resident,
    _stop,
    _wait_for,
    mon,
)

sys.path.insert(0, str(OPS))
import process_health as tool  # noqa: E402

TAIPEI = timezone(timedelta(hours=8))
NINE = datetime(2026, 12, 23, 9, 0, tzinfo=TAIPEI)
AT = NINE.timestamp()
LIMITS = {
    "waiting": 24,
    "coordinators": 1,
    "restored_tabs": 1,
    "disk": 0,
    "ci_minutes": 12,
    "ci_cancelled": 20,
    "handoffs": 15,
    "schedule_overlap": 0,
}


def ago(hours: float) -> str:
    return tool.iso(AT - hours * 3600)


class World:
    """Everything the checks read, all of it fine until a test says otherwise."""

    def __init__(self, root: Path, monkeypatch) -> None:
        self.logs = root / "logs"
        self.home = root / "home"
        self.sessions = self.home / ".claude" / "sessions"
        self.orca_log = self.home / tool.ORCA_LOG
        for d in (self.logs, self.sessions, self.orca_log.parent):
            d.mkdir(parents=True)
        self.calls: list[tuple] = []
        self.fail: set[str] = set()
        self.runs = [self.run("success", 9)] * 6 + [self.run("cancelled", 1)] * 3
        self.automations = [self.automation("清理", 20, 30)]
        self.processes: dict[int, str] = {}
        self.write("coordinator-heartbeat.json", {"session_id": "now"})
        self.session("now")
        self.retire("old", 5)
        self.commit(id="c1", issue=7, at=ago(2))
        self.disk(20, 20)
        self.tabs(0)
        monkeypatch.setattr(tool, "call", self.call)
        monkeypatch.setattr(tool.Path, "home", lambda: self.home)
        monkeypatch.delenv("CLAUDE_CONFIG_DIR", raising=False)

    def call(self, *args: str, **env: str) -> str:
        self.calls.append(args)
        if args[0] in self.fail:
            raise tool.Unread(f"{args[0]} 失敗")
        if args[0] == "gh":
            return json.dumps({"workflow_runs": self.runs})
        if args[0] == "ps":
            return "".join(f"{p:5} {t}\n" for p, t in self.processes.items())
        return json.dumps({"result": {"automations": self.automations}})

    def write(self, name: str, doc) -> None:
        (self.logs / name).write_text(json.dumps(doc) + "\n", encoding="utf-8")

    def add(self, name: str, row: dict) -> None:
        with open(self.logs / name, "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

    def run(self, conclusion: str, minutes: int) -> dict:
        end = tool.iso(AT - 3600 + minutes * 60)
        times = {"run_started_at": ago(1), "updated_at": end}
        return {"conclusion": conclusion, **times}

    def automation(self, name, hour, minute, **more) -> dict:
        rule = f"FREQ=DAILY;BYHOUR={hour};BYMINUTE={minute}"
        base = {"name": name, "rrule": rule, "timezone": "Asia/Taipei", "enabled": True}
        return {**base, **more}

    def session(self, name: str) -> None:
        pid = 100 + len(self.processes)
        start = "Tue Dec 22 19:34:13 2026"
        self.processes[pid] = start
        doc = {"sessionId": name, "procStart": start}
        (self.sessions / f"{pid}.json").write_text(json.dumps(doc), encoding="utf-8")

    def retire(self, name: str, hours: float) -> None:
        row = {"session_id": name, "retired_at": ago(hours)}
        self.add("retired-coordinators.jsonl", row)

    def commit(self, **fields) -> None:
        row = {"type": "add", "due": None, "text": "做完", "url": "", **fields}
        self.add("commitments.jsonl", row)

    def disk(self, host, docker, hours: float = 4) -> None:
        def row(free, least):
            return {"free": free and free * 10**9, "min_gb": least}

        after = {"host": row(host, 15), "docker": row(docker, 12)}
        self.write("disk-guard.json", {"at": ago(hours), "after": after})

    def tabs(self, count: int, hours: float = 3) -> None:
        rows = [{"ts": ago(hours), "event": "ready"}]
        rows += [{"ts": ago(hours), "declaredIntent": "automatic-restore"}] * count
        text = "".join(json.dumps(r) + "\n" for r in rows)
        self.orca_log.write_text(text, encoding="utf-8")

    def daily(self, at: float = AT, **limits) -> dict:
        return tool.daily(self.logs, at, "orca", {**LIMITS, **limits})

    def result(self, name: str) -> dict:
        return next(r for r in self.daily()["results"] if r["check"] == name)


@pytest.fixture
def world(tmp_path: Path, monkeypatch) -> World:
    return World(tmp_path, monkeypatch)


def _weekly_done(w: World) -> None:
    w.add(tool.WEEKLY, {"type": "run", "at": ago(24)})


# --- every check: over tells, not over does not, unread says so --------------------------

OVER = {
    "waiting": lambda w: w.commit(id="c2", issue=8, at=ago(25)),
    "coordinators": lambda w: w.session("old"),
    "restored_tabs": lambda w: w.tabs(4),
    "disk": lambda w: w.disk(11.2, 20),
    "ci_minutes": lambda w: setattr(w, "runs", [w.run("success", 15)] * 6),
    "ci_cancelled": lambda w: w.runs.extend([w.run("cancelled", 1)] * 18),
    "handoffs": lambda w: [w.retire(f"s{i}", 3) for i in range(15)],
    "schedule_overlap": lambda w: w.automations.append(w.automation("排查", 22, 0)),
}
UNREAD = {
    "waiting": lambda w: (w.logs / "commitments.jsonl").unlink(),
    "coordinators": lambda w: w.fail.add("ps"),
    "restored_tabs": lambda w: w.orca_log.unlink(),
    "disk": lambda w: (w.logs / "disk-guard.json").unlink(),
    "ci_minutes": lambda w: w.fail.add("gh"),
    "ci_cancelled": lambda w: w.fail.add("gh"),
    "handoffs": lambda w: (w.logs / "retired-coordinators.jsonl").unlink(),
    "schedule_overlap": lambda w: w.fail.add("orca"),
}


def test_the_checks_are_the_ones_with_limits() -> None:
    config = json.loads((OPS / "workflow.json").read_text("utf-8"))
    assert list(config["process_health"]["limits"]) == list(tool.CHECKS)
    assert set(OVER) == set(UNREAD) == set(tool.CHECKS) == set(LIMITS)


def test_nothing_over_tells_nothing(world: World) -> None:
    _weekly_done(world)
    row = world.daily()
    assert {r["check"]: r["state"] for r in row["results"]} == dict.fromkeys(
        LIMITS, "ok"
    )
    assert row["alert"] is None


@pytest.mark.parametrize("name", OVER)
def test_over_the_limit_tells(world: World, name: str) -> None:
    _weekly_done(world)
    assert world.result(name)["state"] == "ok"
    OVER[name](world)
    row = world.daily()
    found = next(r for r in row["results"] if r["check"] == name)
    assert found["state"] == "over" and found["value"] > LIMITS[name]
    assert found["text"] in row["alert"]["summary"]
    assert f"上限 {LIMITS[name]}" in row["alert"]["summary"]


@pytest.mark.parametrize("name", UNREAD)
def test_unread_is_said_and_is_neither_fine_nor_over(world: World, name: str) -> None:
    _weekly_done(world)
    UNREAD[name](world)
    row = world.daily()
    found = next(r for r in row["results"] if r["check"] == name)
    assert found["state"] == "unread" and found["value"] is None
    assert f"{name} 讀不到" in row["alert"]["summary"]


def test_a_null_limit_turns_a_check_off(world: World) -> None:
    row = world.daily(handoffs=None)
    assert "handoffs" not in [r["check"] for r in row["results"]]


def test_the_calls_of_a_day(world: World) -> None:
    world.daily()
    assert sorted(c[0] for c in world.calls) == ["gh", "orca", "ps"]
    gh = next(c for c in world.calls if c[0] == "gh")
    assert "per_page=100" in gh[2] and f"created=>={ago(24)}" in gh[2]


# --- the edges of single checks ----------------------------------------------------------


@pytest.mark.parametrize(
    ("fields", "over"),
    [
        ({}, True),
        ({"wait_reason": "source"}, False),
        ({"after": ["#99"]}, False),  # still open, as far as is known here
        ({"after": ["c1"]}, False),
        ({"after": ["c0"]}, True),  # kept: nothing left to wait for
        ({"due": ago(-1)}, True),
        ({"due": ago(25), "wait_reason": "hardware"}, True),  # past due that long
        ({"due": ago(23), "wait_reason": "hardware"}, False),
    ],
)
def test_what_is_a_wait_with_no_reason(world: World, fields: dict, over: bool) -> None:
    world.commit(id="c0", issue=6, at=ago(30))
    world.add("commitments.jsonl", {"type": "done", "id": "c0", "at": ago(1)})
    world.commit(id="c2", issue=8, at=ago(48), **fields)
    row = world.result("waiting")
    assert row["items"] == (["#8"] if over else [])


def test_a_postponed_commitment_waits_since_the_first(world: World) -> None:
    """#1664, #1668: put off day by day, each new line only hours old."""
    world.commit(id="c2", issue=8, at=ago(60))
    world.commit(id="c3", issue=8, at=ago(30), replaces=["c2"])
    world.commit(id="c4", issue=8, at=ago(1), replaces=["c3"])
    row = world.result("waiting")
    assert row["items"] == ["#8"] and row["value"] == 60


def test_a_damaged_commitments_file_is_unread(world: World) -> None:
    with open(world.logs / "commitments.jsonl", "a", encoding="utf-8") as f:
        f.write("{half\n")
    assert world.result("waiting")["state"] == "unread"


def test_a_coordinator_being_replaced_is_not_a_second_one(world: World) -> None:
    world.add("events-done.jsonl", {"type": "done", "session_id": "before"})
    world.session("before")
    world.session("engineer")  # in no coordinator's file
    assert world.result("coordinators")["value"] == 2
    world.write("handoff-before.json", {})
    assert world.result("coordinators")["value"] == 1
    world.retire("before", 1)  # retired, and still there or back
    assert world.result("coordinators")["value"] == 2


def test_a_session_file_of_an_ended_process_does_not_count(world: World) -> None:
    world.session("old")
    world.processes[101] = "Wed Dec 23 08:00:00 2026"  # the pid is another's now
    assert world.result("coordinators")["value"] == 1


def test_tabs_opened_again_one_by_one_or_long_ago_are_fine(world: World) -> None:
    world.tabs(1)
    assert world.result("restored_tabs")["value"] == 1
    world.tabs(10, hours=25)
    assert world.result("restored_tabs")["value"] == 0


def test_a_disk_report_that_stopped_is_unread(world: World) -> None:
    world.disk(20, 20, hours=27)
    assert world.result("disk")["state"] == "unread"
    world.disk(None, 20)
    assert world.result("disk")["state"] == "unread"
    world.disk(11, None)  # one number is enough to be low; the other is said too
    row = world.result("disk")
    assert row["state"] == "over" and row["value"] == 1
    assert "主機 11.0 GB" in row["text"] and "Docker 的可用空間讀不到" in row["text"]


def test_a_few_ci_runs_are_not_judged(world: World) -> None:
    world.runs = [world.run("success", 40)] * 4
    row = world.result("ci_minutes")
    assert row["state"] == "ok" and "不到 5 次不判" in row["text"]


@pytest.mark.parametrize(
    ("change", "state"),
    [
        ({"enabled": False}, "ok"),
        ({"rrule": "FREQ=HOURLY"}, "unread"),
        ({"timezone": "UTC"}, "unread"),
        ({}, "over"),
    ],
)
def test_automations_whose_time_is_not_known(world: World, change, state) -> None:
    world.automations.append(world.automation("排查", 22, 0, **change))
    assert world.result("schedule_overlap")["state"] == state


@pytest.mark.parametrize(
    ("rule", "times"),
    [
        ("0 8,13,19 * * *", []),
        ("20 8 * * *", ["08:20"]),
        ("*/15 22 * * *", ["22:00", "22:15", "22:30", "22:45"]),
        ("0 21-22 * * *", ["22:00"]),
        ("30 8-18/2 * * 1-5", ["08:30"]),
        ("30 9-19/2 * * *", []),
        ("20 * * * *", ["08:20", "21:20", "22:20", "23:20"]),
    ],
)
def test_a_cron_automation_is_read(world: World, rule, times) -> None:
    world.automations.append(world.automation("排查", 0, 0, rrule=rule))
    row = world.result("schedule_overlap")
    assert row["state"] == ("over" if times else "ok") and row["value"] == len(times)
    assert all(f"「排查」{t}（" in row["text"] for t in times)


def test_the_minutes_of_a_cron_rule() -> None:
    assert tool.rrule_minutes("0 8,13,19 * * *") == [480, 780, 1140]
    assert tool.rrule_minutes("0-59/30 0,23 * * *") == [0, 30, 1380, 1410]


@pytest.mark.parametrize(
    "rule",
    [
        "60 8 * * *",
        "0 24 * * *",
        "0 8 * *",
        "0 0 8 * * *",
        "*/0 8 * * *",
        "0 10-8 * * *",
        "0 8, * * *",
        "0 -8 * * *",
        "0 8/2 * * *",
        "@daily",
        "",
    ],
)
def test_a_cron_rule_that_is_not_understood_is_unread(world: World, rule) -> None:
    world.automations.append(world.automation("排查", 0, 0, rrule=rule))
    row = world.result("schedule_overlap")
    assert row["state"] == "unread" and "排查" in row["text"]


def test_an_hourly_automation_is_read(world: World) -> None:
    rule = "FREQ=HOURLY;BYMINUTE=20"
    world.automations.append(world.automation("排查", 0, 0, rrule=rule))
    row = world.result("schedule_overlap")
    assert row["state"] == "over" and row["value"] == 4
    assert all(
        f"「排查」{t}（" in row["text"] for t in ("08:20", "21:20", "22:20", "23:20")
    )
    assert tool.rrule_minutes("FREQ=HOURLY;BYMINUTE=0,30") == list(range(0, 1440, 30))


@pytest.mark.parametrize(
    "rule",
    [
        "FREQ=HOURLY",
        "FREQ=HOURLY;BYMINUTE=",
        "FREQ=HOURLY;BYMINUTE=60",
        "FREQ=HOURLY;BYMINUTE=-1",
        "FREQ=HOURLY;INTERVAL=2;BYMINUTE=20",
        "FREQ=DAILY;BYMINUTE=20",
    ],
)
def test_an_hourly_rule_that_is_not_understood_is_unread(world: World, rule) -> None:
    world.automations.append(world.automation("排查", 0, 0, rrule=rule))
    row = world.result("schedule_overlap")
    assert row["state"] == "unread" and "排查" in row["text"]


ONCE = 1799139900000  # 2027-01-05 17:05 in Taipei, as Orca wrote it


@pytest.mark.parametrize("zone", ["Asia/Taipei", "UTC", "America/New_York"])
@pytest.mark.parametrize(
    ("hour", "minute", "hit"),
    [(17, 5, False), (21, 15, True), (8, 20, True), (8, 50, False)],
)
def test_a_one_time_automation_is_read(world: World, zone, hour, minute, hit) -> None:
    by = ONCE + ((hour - 17) * 60 + minute - 5) * 60_000
    once = {"rrule": None, "once": {"by": by}, "timezone": zone}
    world.automations.append(world.automation("核對", 0, 0, **once))
    row = world.result("schedule_overlap")
    assert row["state"] == ("over" if hit else "ok") and row["value"] == int(hit)
    assert (f"「核對」2027-01-05 {hour:02d}:{minute:02d}（" in row["text"]) is hit


@pytest.mark.parametrize(
    "once",
    [
        None,
        {},
        [ONCE],
        {"by": None},
        {"by": str(ONCE)},
        {"by": True},
        {"by": -ONCE},
        {"by": 0},
        {"by": ONCE // 1000},
        {"by": ONCE * 1000},
        {"by": 10**30},
        {"by": float("nan")},
    ],
)
def test_a_one_time_automation_with_no_sure_time_is_unread(world: World, once) -> None:
    world.automations.append(world.automation("核對", 0, 0, rrule=None, once=once))
    row = world.result("schedule_overlap")
    assert row["state"] == "unread" and "核對" in row["text"]


@pytest.mark.parametrize(
    ("change", "state"),
    [
        ({"on": [{"event": "slack.message"}]}, "unread"),
        ({"on": [{"event": "slack.message"}], "once": {}}, "unread"),
        ({"on": [{"event": "slack.message"}], "rrule": "0 17 * * *"}, "unread"),
        ({"on": []}, "ok"),
        ({"on": None}, "ok"),
    ],
)
def test_an_automation_an_event_may_start_is_unread(
    world: World, change, state
) -> None:
    once = {"rrule": None, "once": {"by": ONCE}, **change}
    world.automations.append(world.automation("核對", 0, 0, **once))
    row = world.result("schedule_overlap")
    assert row["state"] == state and ("核對" in row["text"]) is (state == "unread")


# --- once a day, and told once a week ------------------------------------------------------


def _next(w: World, days: int) -> dict:
    row = w.daily(AT + days * 86400)
    tool.append(w.logs / tool.HISTORY, row)
    return row


def test_the_same_trouble_is_told_again_after_a_week(world: World, monkeypatch) -> None:
    monkeypatch.setattr(tool, "weekly_due", lambda *a: False)
    world.commit(id="c2", issue=8, at=ago(25))
    for name in ("restored_tabs", "disk", "ci_minutes", "ci_cancelled"):
        monkeypatch.setitem(tool.CHECKS, name, lambda x, limit: (0, "", []))
    assert "#8" in _next(world, 0)["alert"]["summary"]
    # c1 is over a day old by now: news, told with all that wait.
    assert "#7" in _next(world, 1)["alert"]["summary"]
    assert [_next(world, d)["alert"] for d in range(2, 8)] == [None] * 6
    assert "#8" in _next(world, 8)["alert"]["summary"]


def test_the_weekly_check_is_asked_for_when_due(world: World) -> None:
    ask = "process_health.sh weekly"
    assert ask in world.daily()["alert"]["summary"]
    _weekly_done(world)
    assert world.daily()["alert"] is None
    assert not tool.weekly_due(world.logs, AT + 5 * 86400)
    assert tool.weekly_due(world.logs, AT + 6 * 86400)


def test_the_weekly_check_is_asked_for_every_day_until_done(world: World) -> None:
    """決定 7966003622: asked once only, a day with no coordinator would lose the week."""
    ask = "process_health.sh weekly"
    assert all(ask in _next(world, day)["alert"]["summary"] for day in range(5))
    world.add(tool.WEEKLY, {"type": "run", "at": tool.iso(AT + 5 * 86400)})
    assert not any(
        ask in str((_next(world, day)["alert"] or {}).get("summary"))
        for day in range(6, 12)
    )
    assert ask in _next(world, 12)["alert"]["summary"]


def _tick(w: World, monkeypatch, at: datetime) -> bool:
    before = len(tool.history(w.logs))
    monkeypatch.setenv("PROCESS_HEALTH_NOW", str(at.timestamp()))
    assert tool.main(["tick", str(w.logs)]) == 0
    return len(tool.history(w.logs)) > before


def test_a_tick_checks_once_a_day_after_its_time(world: World, monkeypatch) -> None:
    assert not _tick(world, monkeypatch, NINE - timedelta(minutes=1))
    assert _tick(world, monkeypatch, NINE)
    assert not _tick(world, monkeypatch, NINE + timedelta(hours=10))
    assert _tick(world, monkeypatch, NINE + timedelta(days=1, hours=3))


CUT = '{"text": "磁碟'.encode()[:-1]  # a full disk, inside a character


def test_a_history_cut_inside_a_character_still_works(world: World) -> None:
    for name in (tool.HISTORY, tool.WEEKLY):
        (world.logs / name).write_bytes(CUT)
    assert tool.weekly_due(world.logs, AT)
    assert _next(world, 0)["day"] == "2026-12-23"
    assert [r["day"] for r in tool.history(world.logs)] == ["2026-12-23"]


@pytest.mark.skipif(os.name == "nt", reason="RLIMIT_FSIZE is POSIX")
def test_a_line_that_does_not_fit_is_taken_back(world: World) -> None:
    path = world.logs / tool.HISTORY
    tool.append(path, {"n": 1})
    before = path.read_bytes()
    code = (
        "import resource, signal, sys; from pathlib import Path; import process_health\n"
        "signal.signal(signal.SIGXFSZ, signal.SIG_IGN)\n"
        "resource.setrlimit(resource.RLIMIT_FSIZE, (20, 20))\n"
        "process_health.append(Path(sys.argv[1]), {'text': '磁碟滿了' * 9})\n"
    )
    done = subprocess.run(
        [sys.executable, "-B", "-X", "utf8", "-c", code, str(path)],
        env={**os.environ, "PYTHONPATH": str(OPS)},
        capture_output=True,
        text=True,
    )
    assert done.returncode == 1 and "OSError" in done.stderr
    assert path.read_bytes() == before


def test_run_writes_nothing(world: World, monkeypatch, capsys) -> None:
    monkeypatch.setenv("PROCESS_HEALTH_NOW", str(AT))
    assert tool.main(["run", str(world.logs)]) == 0
    assert "[正常] 24 小時換手 1 次" in capsys.readouterr().out
    assert not (world.logs / tool.HISTORY).exists()


# --- the event and monitor.sh ---------------------------------------------------------------


def _history(logs: Path, at: str, alert) -> None:
    row = {"at": at, "day": at[:10], "results": [], "told": [], "alert": alert}
    tool.append(logs / tool.HISTORY, row)


def test_an_alert_is_one_event(mon: Harness) -> None:  # noqa: F811
    logs = mon.data / "logs"
    alert = {"id": "process_health:2026-10-25", "summary": "PR CI 中位數 15 分"}
    _history(logs, "2026-10-25T11:00:00Z", alert)  # an hour before the monitor's clock
    _monitor(mon)
    _monitor(mon)
    assert [i for i in _ids(mon) if i.startswith("process_health")] == [alert["id"]]
    rows = [
        json.loads(x) for x in (logs / "events.jsonl").read_text("utf-8").splitlines()
    ]
    event = next(r for r in rows if r.get("kind") == "process_health")
    assert event["tier"] == "batch" and event["summary"] == alert["summary"]


def test_a_history_cut_inside_a_character_does_not_stop_the_events(
    mon: Harness,  # noqa: F811
) -> None:
    (mon.data / "logs" / tool.HISTORY).write_bytes(CUT)
    _monitor(mon)
    assert "comment:9" in _ids(mon)


@pytest.mark.parametrize(
    ("at", "alert"),
    [
        ("2026-10-25T11:00:00Z", None),
        ("2026-10-24T11:00:00Z", {"id": "process_health:x", "summary": "舊的"}),
        ("2026-10-25T11:00:00Z", {"id": 3}),
    ],
)
def test_no_alert_an_old_one_or_a_bad_one_is_no_event(mon: Harness, at, alert) -> None:  # noqa: F811
    _history(mon.data / "logs", at, alert)
    _monitor(mon)
    assert not [i for i in _ids(mon) if i.startswith("process_health")]


@pytest.mark.skipif(os.name == "nt", reason="the fakes are POSIX scripts")
def test_the_resident_monitor_checks_once_and_goes_on_polling(mon: Harness) -> None:  # noqa: F811
    for name in ("process_health.py", "process_health.sh"):
        (mon.ops / name).write_bytes((OPS / name).read_bytes())
    proc = _resident(mon, MONITOR_SLEEP="0.2", PROCESS_HEALTH_NOW=str(AT))
    try:
        _wait_for(lambda: _log_lines(mon, "process_health"), 120)
        _wait_for(lambda: len(_log_lines(mon, "poll")) >= 3, 120)
    finally:
        _stop(proc)
    assert len(_log_lines(mon, "process_health")) == 1
    assert len(tool.history(mon.data / "logs")) == 1
