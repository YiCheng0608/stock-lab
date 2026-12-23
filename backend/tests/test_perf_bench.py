"""tools/perf/bench.py (#1662): nearest-rank percentiles, the sample table, and the timing-log summary."""

from __future__ import annotations

import importlib.util
import json
import os
import shlex
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def _load(name):
    spec = importlib.util.spec_from_file_location(
        "perf_" + name, ROOT / "tools/perf" / (name + ".py")
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


bench = _load("bench")
idle = _load("idle")


def test_percentile_is_nearest_rank():
    values = list(range(1, 31))  # 1..30
    assert bench.percentile(values, 0.95) == 29
    assert bench.percentile([5.0], 0.95) == 5.0
    assert bench.percentile([], 0.95) is None


def test_request_list_is_valid():
    items = bench.load_requests(bench.DEFAULT_REQUESTS)
    names = {item["name"] for item in items}
    assert {"dashboard", "stocks-30", "ai-list-short", "stock-page"} <= names
    assert any("page_size=30" in item["path"] for item in items)


def test_sample_rows_count_errors_and_cancels_apart():
    requests = [{"name": "a", "path": "/api/a"}]
    samples = [
        {
            "overlap": "no",
            "visit": "first",
            "name": "a",
            "outcome": "ok",
            "total_ms": t,
            "ttfb_ms": t,
        }
        for t in (10.0, 20.0, 30.0)
    ] + [
        {
            "overlap": "no",
            "visit": "first",
            "name": "a",
            "outcome": "error",
            "total_ms": 5.0,
            "ttfb_ms": 5.0,
        },
        {
            "overlap": "no",
            "visit": "first",
            "name": "a",
            "outcome": "cancelled",
            "total_ms": 60000.0,
            "ttfb_ms": None,
        },
    ]
    (row,) = bench.summarize_samples(samples, requests)
    assert row["n"] == 5 and row["errors"] == 1 and row["cancelled"] == 1
    assert row["total_ms"] == {"median": 20.0, "p95": 30.0}  # only the ok samples
    assert "| 不重疊 | 首次 | a | 5 | 20.0 | 30.0 |" in bench.markdown([row], [])


def test_summarize_joins_api_and_proxy_lines(tmp_path, capsys):
    rid = "0123456789abcdef0123456789abcdef"
    api = {
        "kind": "api_timing",
        "v": 1,
        "ts": "2026-12-19T11:00:00.000+00:00",
        "rid": rid,
        "method": "GET",
        "route": "/api/stocks/{exchange}/{symbol}",
        "status": 200,
        "outcome": "ok",
        "ttfb_ms": 40.0,
        "total_ms": 41.0,
        "sql_count": 12,
        "sql_ms": 30.0,
        "cache": None,
    }
    proxy = {
        "kind": "proxy_timing",
        "rid": rid,
        "upstream_s": "0.043",
        "request_s": "0.045",
    }
    api_log = tmp_path / "api.log"
    api_log.write_text("INFO: started\n" + json.dumps(api) + "\n", encoding="utf-8")
    web_log = tmp_path / "web.log"
    web_log.write_text("web-1  | " + json.dumps(proxy) + "\n", encoding="utf-8")
    bench.main(["summarize", "--api-log", str(api_log), "--proxy-log", str(web_log)])
    out = capsys.readouterr().out
    assert (
        "| GET /api/stocks/{exchange}/{symbol} | 1 | 41.0 | 41.0 | 40.0 | 12 | 30.0 | 43.0 | 45.0 | 0 | 0 | - |"
        in out
    )
    assert "樣本少於 30" in out


def test_run_refuses_production_ports(tmp_path, capsys):
    ports = {8080, 8000, 18080}
    for url in ("http://127.0.0.1:8080", "http://localhost:18080", "http://127.0.0.1"):
        args = bench.argparse.Namespace(base_url=url, project="task-1662")
        try:
            bench.run(args, ports=ports | {80})
        except SystemExit as exc:
            assert exc.code == 2
        else:
            raise AssertionError("not refused: " + url)
        assert "production port" in capsys.readouterr().err
    assert bench.production_refusal("http://127.0.0.1:18662", ports) is None
    assert "not http" in bench.production_refusal("127.0.0.1:18662", ports)


def test_production_ports_read_docker_and_keep_the_defaults():
    calls = []

    class Done:
        def __init__(self, stdout):
            self.stdout = stdout

    def runner(argv, **_kw):
        calls.append(argv)
        if argv[2] == "stock-lab-web-1":
            return Done("127.0.0.1:18080\n[::1]:18080\n")
        raise OSError("docker not running")

    assert bench.production_ports(runner) == {8080, 8000, 18080}
    assert [c[2] for c in calls] == ["stock-lab-web-1", "stock-lab-api-1"]


# --- #1668: pages, compare, regress ------------------------------------------------------------------------------------


def test_pages_name_requests_of_the_list():
    pages = bench.load_pages(bench.DEFAULT_REQUESTS)
    assert pages["home"] == [
        "data-date",
        "home-summary",
        "home-holdings",
        "ai-list-short",
        "candidates-latest",
        "themes-industry-5",
    ]
    assert pages["stocks"] == ["data-date", "stocks-30"]
    # #1723: the market page reads the home summary, not the dashboard, and the TAIEX daily K.
    assert pages["market"] == ["data-date", "home-summary", "taiex-bars"]


def test_a_bare_list_still_loads_without_pages(tmp_path):
    path = tmp_path / "r.json"
    path.write_text('[{"name": "a", "path": "/api/a"}]')
    assert bench.load_requests(path) == [{"name": "a", "path": "/api/a"}]
    assert bench.load_pages(path) == {}


def test_a_page_naming_an_unknown_request_is_refused(tmp_path):
    path = tmp_path / "r.json"
    path.write_text(
        '{"requests": [{"name": "a", "path": "/api/a"}], "pages": {"p": ["a", "b"]}}'
    )
    try:
        bench.load_pages(path)
    except SystemExit as exc:
        assert "page p" in str(exc)
    else:
        raise AssertionError("not refused")


def _sample(round_no, name, total, outcome="ok", visit="first"):
    return {
        "overlap": "no",
        "visit": visit,
        "round": round_no,
        "name": name,
        "outcome": outcome,
        "total_ms": total,
        "ttfb_ms": total,
    }


def test_a_pages_readable_time_is_its_slowest_request_in_the_round():
    pages = {"stocks": ["data-date", "stocks-30"]}
    samples = [
        _sample(1, "data-date", 5.0),
        _sample(1, "stocks-30", 800.0),
        _sample(2, "data-date", 900.0),
        _sample(2, "stocks-30", 100.0),
        # round 3: one request failed, the round is an error, not a readable time
        _sample(3, "data-date", 5.0),
        _sample(3, "stocks-30", 50.0, outcome="error"),
        # round 4: incomplete (only one request ran): not counted
        _sample(4, "data-date", 1.0),
        # another visit is its own row
        _sample(1, "data-date", 2.0, visit="revisit"),
        _sample(1, "stocks-30", 3.0, visit="revisit"),
    ]
    rows = bench.summarize_pages(samples, pages)
    first = next(r for r in rows if r["visit"] == "first")
    assert (first["n"], first["errors"], first["cancelled"]) == (3, 1, 0)
    assert first["total_ms"]["median"] == 850.0
    revisit = next(r for r in rows if r["visit"] == "revisit")
    assert revisit["n"] == 1 and revisit["total_ms"]["median"] == 3.0


def _summary(p95_by_name, n=30, errors=0, page_p95=None):
    rows = [
        {
            "overlap": "no",
            "visit": "first",
            "name": name,
            "n": n,
            "total_ms": {"median": p95, "p95": p95},
            "ttfb_ms": {"median": p95, "p95": p95},
            "errors": errors,
            "cancelled": 0,
        }
        for name, p95 in p95_by_name.items()
    ]
    pages = (
        []
        if page_p95 is None
        else [
            {
                "overlap": "no",
                "visit": "first",
                "page": "home",
                "requests": 6,
                "n": n,
                "total_ms": {"median": page_p95, "p95": page_p95},
                "errors": errors,
                "cancelled": 0,
            }
        ]
    )
    return {"rows": rows, "pages": pages}


def test_compare_flags_a_slowed_request_and_its_page():
    base = _summary({"data-date": 20.0, "stocks-30": 1000.0}, page_p95=600.0)
    slow = _summary({"data-date": 320.0, "stocks-30": 1010.0}, page_p95=900.0)
    result = bench.compare_summaries(base, slow)
    assert result["verdict"] == "regressed"
    verdicts = {r["name"]: r["verdict"] for r in result["requests"]}
    assert verdicts == {"data-date": "regressed", "stocks-30": "ok"}
    assert result["pages"][0]["verdict"] == "regressed"
    assert bench.compare_summaries(base, base)["verdict"] == "ok"
    few = _summary({"data-date": 20.0}, n=10)
    assert bench.compare_summaries(few, few)["verdict"] == "insufficient"


def test_compare_cli_exit_codes_and_result_file(tmp_path, capsys):
    base = tmp_path / "base.json"
    slow = tmp_path / "slow.json"
    base.write_text(json.dumps(_summary({"data-date": 20.0})))
    slow.write_text(json.dumps(_summary({"data-date": 400.0})))
    out = tmp_path / "regress-v2.json"
    for candidate, code in ((slow, 1), (base, 0)):
        with pytest.raises(SystemExit) as exc:
            bench.main(["compare", "--baseline", str(base), "--candidate", str(candidate), "--out", str(out),
                        "--baseline-label", "v1", "--candidate-label", "v2"])  # fmt: skip
        assert exc.value.code == code
        body = json.loads(out.read_text())
        assert body["baseline"] == "v1" and body["candidate"] == "v2"
        assert body["verdict"] == ("regressed" if code else "ok")
    assert "退化檢查" in capsys.readouterr().out


def test_a_compare_that_cannot_read_its_input_is_a_tool_failure_not_a_regression(
    tmp_path, capsys
):
    base = tmp_path / "base.json"
    base.write_text(json.dumps(_summary({"data-date": 20.0})))
    broken = tmp_path / "broken.json"
    broken.write_text("{not json")
    for candidate in (tmp_path / "missing.json", broken):
        with pytest.raises(SystemExit) as exc:
            bench.main(["compare", "--baseline", str(base), "--candidate", str(candidate)])  # fmt: skip
        assert exc.value.code == bench.EXIT_TOOL_FAILED == 4
        assert "no verdict" in capsys.readouterr().err


def test_regress_refuses_production_and_non_test_projects(tmp_path, capsys):
    for project in ("stock-lab", "prod", "lab-1668"):
        assert bench.project_refusal(project)
    for project in ("task-1668", "t1668"):
        assert bench.project_refusal(project) is None
    cases = (
        ("stock-lab", 18668, 18669, "not a test project"),
        ("task-1668", 8080, 18669, "production port"),
        ("task-1668", 18668, 8000, "production port"),
    )
    for project, web, api, message in cases:
        args = bench.argparse.Namespace(project=project, web_port=web, api_port=api)
        with pytest.raises(SystemExit) as exc:
            bench.regress(args, ports={8080, 8000})
        assert exc.value.code == 2
        assert message in capsys.readouterr().err


def _regress_args(tmp_path, **extra):
    values = dict(
        project="task-1668", baseline="v1", candidate="v2", baseline_label=None, candidate_label=None,
        web_port=18668, api_port=18669, requests=str(bench.DEFAULT_REQUESTS), only="data-date", rounds=30,
        ready_timeout=1.0, timeout=1.0, data_date="2026-12-18", init_db="candidate", load_wait=30.0,
        out=str(tmp_path / "out"),
    )  # fmt: skip
    values.update(extra)
    return bench.argparse.Namespace(**values)


# --- #1699: host load, interleaved order -------------------------------------------------------------------------------

PRODUCTION_PS = [
    ("stock-lab-api-1", "stock-lab", "False"),
    ("stock-lab-web-1", "stock-lab", "False"),
    ("stock-lab-scheduler-1", "stock-lab", "False"),
]
RESEARCH = (
    "research-1697-grid",
    "stock-lab",
    "",
)  # docker run of the backend image: its labels, no oneoff


class FakeClock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


def _gate(ps_outputs, limit_s=1800.0, project="task-1668", tick=0.0, log=None):
    """A LoadGate whose docker ps returns PS_OUTPUTS in turn (the last one from then on); each docker ps takes TICK
    seconds of the fake clock and, with LOG, appends ``("ps", foreign container names)`` there."""
    clock = FakeClock()
    outputs = list(ps_outputs)

    def ps():
        clock.now += tick
        rows = outputs.pop(0) if len(outputs) > 1 else outputs[0]
        if log is not None:
            log.append(("ps", bench.foreign_containers(rows, project)))
        return rows

    gate = bench.LoadGate(
        project, limit_s, ps=ps, sleep=clock.sleep, clock=clock, loadavg=lambda: 1.5
    )
    return gate, clock


def test_load_is_every_container_but_productions_services_and_the_own_project():
    rows = PRODUCTION_PS + [
        RESEARCH,
        ("stock-lab-api-run-1a2b", "stock-lab", "True"),  # production's compose run
        ("task-1609-api-run-9f", "task-1609", "True"),  # another task's tests
        ("task-1668-api-1", "task-1668", "False"),
        ("task-1668-api-run-init", "task-1668", "True"),
        ("impostor", "stock-lab", "False"),
        ("task-16689-api-1", "task-16689", "False"),
    ]
    assert bench.foreign_containers(rows, "task-1668") == [
        "impostor",
        "research-1697-grid",
        "stock-lab-api-run-1a2b",
        "task-1609-api-run-9f",
        "task-16689-api-1",
    ]
    assert bench.foreign_containers(PRODUCTION_PS, "task-1668") == []


def test_docker_ps_reads_names_and_labels_and_a_failure_is_no_verdict():
    def runner(argv, **_kw):
        assert argv[:3] == ["docker", "ps", "--format"]
        return bench.subprocess.CompletedProcess(
            argv,
            0,
            "stock-lab-api-1\tstock-lab\tFalse\nresearch-1697-grid\tstock-lab\t\n\n",
            "",
        )

    assert bench.docker_ps(runner) == [
        ("stock-lab-api-1", "stock-lab", "False"),
        ("research-1697-grid", "stock-lab", ""),
    ]

    def broken(argv, **_kw):
        return bench.subprocess.CompletedProcess(
            argv, 1, "", "Cannot connect to the Docker daemon"
        )

    with pytest.raises(SystemExit) as exc:
        bench.docker_ps(broken)
    assert "host load unknown" in str(exc.value.code)


def test_the_gate_waits_while_other_containers_run_and_records_it(capsys):
    loaded = PRODUCTION_PS + [RESEARCH]
    gate, clock = _gate([loaded, loaded, PRODUCTION_PS])
    gate.before("baseline", 1)
    assert clock.now == 2 * bench.LOAD_POLL_S
    assert gate.after("baseline", 1)
    gate.before("baseline", 2)
    record = gate.record()
    assert record["waited_s"] == 60.0 and record["wait_limit_min"] == 30.0
    assert record["waits"] == [
        {"side": "baseline", "round": 1, "containers": ["research-1697-grid"], "seconds": 60.0, "discarded": False}
    ]  # fmt: skip
    assert [a["round"] for a in record["loadavg"]] == [1, 2]
    assert "research-1697-grid" in capsys.readouterr().err


def test_the_gate_gives_up_past_the_limit_with_exit_5(capsys):
    gate, clock = _gate([PRODUCTION_PS + [RESEARCH]], limit_s=90.0)
    with pytest.raises(SystemExit) as exc:
        gate.before("candidate", 3)
    assert exc.value.code == bench.EXIT_HOST_LOADED == 5
    assert clock.now == 90.0
    err = capsys.readouterr().err
    assert "research-1697-grid" in err and "exit 5" in err
    # --load-wait 0 refuses at once
    gate, clock = _gate([PRODUCTION_PS + [RESEARCH]], limit_s=0.0)
    with pytest.raises(SystemExit):
        gate.before("baseline", 1)
    assert clock.now == 0.0


def test_the_interleaved_plan_is_abba_blocks_of_5():
    plan = bench.interleaved_plan(30)
    assert [b["side"][0] for b in plan] == list("bccbbccbbccb")
    assert {b["rounds"] for b in plan} == {5}
    for rounds in (1, 7, 12, 30):
        plan = bench.interleaved_plan(rounds)
        for side in ("baseline", "candidate"):
            assert sum(b["rounds"] for b in plan if b["side"] == side) == rounds
    assert bench.interleaved_plan(7) == [
        {"side": "baseline", "rounds": 5},
        {"side": "candidate", "rounds": 5},
        {"side": "candidate", "rounds": 2},
        {"side": "baseline", "rounds": 2},
    ]


def _fake_regress(
    monkeypatch,
    heads=("0081_perf_rollups", "0081_perf_rollups"),
    fail_side=None,
    slow="candidate",
):
    """extract writes each ref's migration head; the runner records compose calls; measure_round answers for the side
    that was last brought up (data-date 20 ms, or 400 ms on SLOW)."""
    calls = []
    state = {"up": None}

    def extract(ref, directory):
        (directory / "backend/app").mkdir(parents=True)
        (directory / "docker-compose.yml").write_text("")
        head = heads[0 if ref == "v1" else 1]
        if head is not None:
            (directory / "backend/app/migration_revisions.py").write_text(
                'REVISIONS = (\n    "0001_schema_v1",\n    # a comment\n    "%s",\n)\n'
                % head
            )
        return {"v1": "a" * 40, "v2": "b" * 40}[ref]

    def runner(project, source, env, *argv):
        calls.append(
            (
                source.name,
                env["STOCK_RELEASE_TAG"],
                env["STOCK_GIT_HEAD"][:1],
                argv[0],
                argv[-1],
            )
        )
        if argv[0] == "up":
            state["up"] = source.name

    def measure_round(base_url, requests, round_no, overlap, visits, opts):
        side = state["up"]
        calls.append((side, "round", round_no))
        if side == fail_side:
            raise SystemExit("http://127.0.0.1:18668/api/health not ready within 1s")
        total = 400.0 if side == slow else 20.0
        return [_sample(round_no, "data-date", total, visit=v) for v in visits]

    monkeypatch.setattr(bench, "extract", extract)
    monkeypatch.setattr(bench, "measure_round", measure_round)
    return calls, runner


def _compose_calls(calls):
    return [c for c in calls if c[1] != "round"]


def _rounds(calls):
    """``[(side, rounds in a row), ...]``."""
    out = []
    for side, kind, *_ in calls:
        if kind != "round":
            continue
        if out and out[-1][0] == side:
            out[-1][1] += 1
        else:
            out.append([side, 1])
    return [tuple(x) for x in out]


def test_regress_with_the_same_head_interleaves_the_versions(
    monkeypatch, tmp_path, capsys
):
    calls, runner = _fake_regress(monkeypatch)
    args = _regress_args(tmp_path)
    gate, _ = _gate([PRODUCTION_PS])
    assert bench.regress(args, ports={8080, 8000}, runner=runner, gate=gate) == 1
    compose = _compose_calls(calls)
    assert compose[:3] == [
        ("baseline", "regress-baseline", "a", "build", "web"),
        ("candidate", "regress-candidate", "b", "build", "web"),
        ("candidate", "regress-candidate", "b", "run", "init-db"),
    ]
    ups = [c[0] for c in compose if c[3] == "up"]
    assert ups == [
        "baseline",
        "candidate",
        "baseline",
        "candidate",
        "baseline",
        "candidate",
        "baseline",
    ]
    assert compose[-1] == ("baseline", "regress-baseline", "a", "stop", "web")
    assert _rounds(calls) == [("baseline", 5), ("candidate", 10), ("baseline", 10), ("candidate", 10),
                              ("baseline", 10), ("candidate", 10), ("baseline", 5)]  # fmt: skip
    out = Path(args.out)
    body = json.loads((out / "regress-v2.json").read_text())
    assert body["format"] == 2 and body["verdict"] == "regressed"
    assert body["order"]["mode"] == "interleaved" and body["order"]["reason"] is None
    assert body["order"]["block_rounds"] == 5 and len(body["order"]["sequence"]) == 12
    assert body["load"]["waited_s"] == 0 and body["load"]["waits"] == []
    assert len(body["load"]["loadavg"]) == 60
    for side in ("baseline", "candidate"):
        summary = json.loads((out / side / "summary.json").read_text())
        assert {r["n"] for r in summary["rows"]} == {30}
        rounds = [
            json.loads(line)["round"]
            for line in (out / side / "samples.jsonl").read_text().splitlines()
        ]
        assert sorted(set(rounds)) == list(range(1, 31))
    md = (out / "regress-v2.md").read_text()
    assert "- 量法：交錯（ABBA，每段 5 輪）" in md and "- 負載：沒等過" in md
    # the extracted sources (regress-* temp dir) are removed
    assert sorted(p.name for p in out.iterdir() if p.is_dir()) == [
        "baseline",
        "candidate",
    ]
    capsys.readouterr()


def test_regress_with_a_new_migration_runs_the_baseline_first_and_says_so(
    monkeypatch, tmp_path, capsys
):
    calls, runner = _fake_regress(
        monkeypatch, heads=("0080_notify_sends", "0081_perf_rollups")
    )
    args = _regress_args(tmp_path)
    gate, _ = _gate([PRODUCTION_PS])
    assert bench.regress(args, ports={8080, 8000}, runner=runner, gate=gate) == 1
    assert _compose_calls(calls) == [
        ("baseline", "regress-baseline", "a", "build", "web"),
        ("baseline", "regress-baseline", "a", "up", "web"),
        ("baseline", "regress-baseline", "a", "stop", "web"),
        ("candidate", "regress-candidate", "b", "build", "web"),
        # only the candidate's migrations run on the copy, after all the baseline's rounds
        ("candidate", "regress-candidate", "b", "run", "init-db"),
        ("candidate", "regress-candidate", "b", "up", "web"),
        ("candidate", "regress-candidate", "b", "stop", "web"),
    ]
    assert _rounds(calls) == [("baseline", 30), ("candidate", 30)]
    out = Path(args.out)
    body = json.loads((out / "regress-v2.json").read_text())
    assert (body["baseline"], body["candidate"], body["verdict"]) == (
        "v1@" + "a" * 12,
        "v2@" + "b" * 12,
        "regressed",
    )
    assert body["order"] == {
        "mode": "sequential", "reason": "migration", "block_rounds": None,
        "sequence": [{"side": "baseline", "rounds": 30}, {"side": "candidate", "rounds": 30}],
    }  # fmt: skip
    assert "- 量法：先後量（新版有 migration" in (out / "regress-v2.md").read_text()
    capsys.readouterr()


def test_regress_without_a_readable_head_is_sequential(monkeypatch, tmp_path, capsys):
    calls, runner = _fake_regress(
        monkeypatch, heads=(None, "0081_perf_rollups"), slow=None
    )
    args = _regress_args(tmp_path, rounds=2)
    gate, _ = _gate([PRODUCTION_PS])
    bench.regress(args, ports={8080, 8000}, runner=runner, gate=gate)
    body = json.loads((Path(args.out) / "regress-v2.json").read_text())
    assert (body["order"]["mode"], body["order"]["reason"]) == (
        "sequential",
        "head_unknown",
    )
    assert _rounds(calls) == [("baseline", 2), ("candidate", 2)]
    assert (
        "- 量法：先後量（讀不到 migration 版本"
        in (Path(args.out) / "regress-v2.md").read_text()
    )
    capsys.readouterr()


def test_a_round_that_ends_under_load_is_discarded_and_measured_again(
    monkeypatch, tmp_path, capsys
):
    calls, runner = _fake_regress(monkeypatch, slow=None)
    args = _regress_args(tmp_path, rounds=2)
    loaded = PRODUCTION_PS + [("task-1609-api-run-9f", "task-1609", "True")]
    # before the builds clear; round 1: clear before, loaded after (discarded); then one poll loaded, then clear
    gate, clock = _gate([PRODUCTION_PS, PRODUCTION_PS, loaded, loaded, PRODUCTION_PS])
    assert (
        bench.regress(args, ports={8080, 8000}, runner=runner, gate=gate) == 3
    )  # 2 rounds: insufficient
    assert [c[2] for c in calls if c[1] == "round"][:2] == [
        1,
        1,
    ]  # baseline round 1 twice
    out = Path(args.out)
    body = json.loads((out / "regress-v2.json").read_text())
    assert body["load"]["waits"] == [
        {"side": "baseline", "round": 1, "containers": ["task-1609-api-run-9f"], "seconds": 30.0, "discarded": True}
    ]  # fmt: skip
    assert body["load"]["waited_s"] == 30.0
    baseline = json.loads((out / "baseline" / "summary.json").read_text())
    assert {r["n"] for r in baseline["rows"]} == {
        2
    }  # the discarded round's samples are not kept
    assert (
        "- 負載：等過 0.5 分鐘（容器 task-1609-api-run-9f；丟掉重量 1 輪）"
        in (out / "regress-v2.md").read_text()
    )
    capsys.readouterr()


def test_a_regress_that_waits_past_the_limit_exits_5_stops_and_writes_no_result(
    monkeypatch, tmp_path, capsys
):
    calls, runner = _fake_regress(monkeypatch)
    args = _regress_args(tmp_path)
    gate, _ = _gate([PRODUCTION_PS + [RESEARCH]], limit_s=600.0)
    code = bench._verdict_command(
        lambda a: bench.regress(a, ports={8080, 8000}, runner=runner, gate=gate),
        bench.argparse.Namespace(command="regress", **vars(args)),
    )
    assert code == bench.EXIT_HOST_LOADED
    assert calls == []  # loaded from the start: not even a build
    assert "research-1697-grid" in capsys.readouterr().err
    assert [p for p in Path(args.out).iterdir() if p.name.startswith("regress-")] == []


def test_a_clear_host_never_counts_as_waiting_even_though_docker_ps_takes_time(
    monkeypatch, tmp_path, capsys
):
    """Review 7891099996 must-fix 1: each docker ps takes 0.2 s and nothing else runs: no wait at all."""
    calls, runner = _fake_regress(monkeypatch)
    args = _regress_args(tmp_path)
    gate, clock = _gate([PRODUCTION_PS], tick=0.2)
    bench.regress(args, ports={8080, 8000}, runner=runner, gate=gate)
    assert clock.now > 20  # 121 docker ps
    body = json.loads((Path(args.out) / "regress-v2.json").read_text())
    assert body["load"]["waited_s"] == 0 and body["load"]["waits"] == []
    assert "- 負載：沒等過" in (Path(args.out) / "regress-v2.md").read_text()
    capsys.readouterr()


def test_nothing_is_built_while_other_containers_run_at_the_start(
    monkeypatch, tmp_path, capsys
):
    """Review 7891099996 must-fix 2: the host is checked before the first build, with the same limit."""
    calls, runner = _fake_regress(monkeypatch, slow=None)
    args = _regress_args(tmp_path, rounds=1)
    gate, _ = _gate([PRODUCTION_PS + [RESEARCH]] * 3 + [PRODUCTION_PS], log=calls)
    bench.regress(args, ports={8080, 8000}, runner=runner, gate=gate)
    first_build = next(i for i, c in enumerate(calls) if c[3:4] == ("build",))
    last_loaded = max(i for i, c in enumerate(calls) if c[0] == "ps" and c[1])
    assert last_loaded < first_build
    body = json.loads((Path(args.out) / "regress-v2.json").read_text())
    assert body["load"]["waits"] == [
        {"side": "start", "round": 0, "containers": ["research-1697-grid"], "seconds": 90.0, "discarded": False}
    ]  # fmt: skip
    assert [a["side"] for a in body["load"]["loadavg"]] == ["baseline", "candidate"]
    capsys.readouterr()


def test_a_discarded_round_keeps_its_containers_and_counts_its_time(capsys):
    """Review 7891099996 suggestions 1 and 2: the load seen after a round is recorded even when it is gone by the
    next check, and the discarded round's time counts against the limit, so a load coming back mid-round is bounded."""
    loaded = PRODUCTION_PS + [("task-1609-api-run-9f", "task-1609", "True")]
    gate, clock = _gate(
        [PRODUCTION_PS, loaded, PRODUCTION_PS, loaded, PRODUCTION_PS, loaded],
        limit_s=120.0,
    )
    gate.before("baseline", 1)
    clock.now += 50  # the round
    assert not gate.after("baseline", 1)
    gate.before("baseline", 1, discarded=True)  # the load is already gone
    assert gate.record()["waits"] == [
        {"side": "baseline", "round": 1, "containers": ["task-1609-api-run-9f"], "seconds": 50.0, "discarded": True}
    ]  # fmt: skip
    assert gate.waited_s == 50.0
    clock.now += 50
    assert not gate.after("baseline", 1)  # 100 s
    gate.before("baseline", 1, discarded=True)
    clock.now += 50
    assert not gate.after("baseline", 1)  # 150 s, past the 120 s limit
    with pytest.raises(SystemExit) as exc:
        gate.before("baseline", 1, discarded=True)
    assert exc.value.code == bench.EXIT_HOST_LOADED
    capsys.readouterr()
    # --load-wait 0 on a clear host measures
    gate, _ = _gate([PRODUCTION_PS], limit_s=0.0)
    gate.before("baseline", 1)
    assert gate.after("baseline", 1)


def test_a_sequential_sides_span_is_its_own(monkeypatch, tmp_path, capsys):
    """Review 7891099996 suggestion 4: the baseline's finished_at is when its own rounds ended."""
    calls, runner = _fake_regress(
        monkeypatch, heads=("0080_notify_sends", "0081_perf_rollups")
    )
    stamps = iter("2026-12-21T01:%02d:00+00:00" % m for m in range(60))

    class Stamp:
        @staticmethod
        def isoformat(timespec=None):
            return next(stamps)

    class Clock:
        @staticmethod
        def now(tz=None):
            return Stamp

    monkeypatch.setattr(bench, "datetime", Clock)
    args = _regress_args(tmp_path, rounds=2)
    gate, _ = _gate([PRODUCTION_PS])
    bench.regress(args, ports={8080, 8000}, runner=runner, gate=gate)
    out = Path(args.out)
    base = json.loads((out / "baseline" / "summary.json").read_text())["meta"]
    cand = json.loads((out / "candidate" / "summary.json").read_text())["meta"]
    assert (
        base["started_at"]
        < base["finished_at"]
        < cand["started_at"]
        < cand["finished_at"]
    )
    capsys.readouterr()


def test_a_regress_whose_api_never_gets_ready_stops_it_and_exits_4_not_1(
    monkeypatch, tmp_path, capsys
):
    calls, runner = _fake_regress(
        monkeypatch,
        heads=("0080_notify_sends", "0081_perf_rollups"),
        fail_side="baseline",
    )
    args = _regress_args(tmp_path)
    gate, _ = _gate([PRODUCTION_PS])
    code = bench._verdict_command(
        lambda a: bench.regress(a, ports={8080, 8000}, runner=runner, gate=gate),
        bench.argparse.Namespace(command="regress", **vars(args)),
    )
    assert code == bench.EXIT_TOOL_FAILED
    assert calls[-1] == ("baseline", "regress-baseline", "a", "stop", "web")
    assert not any(side == "candidate" for side, *_ in calls)
    assert "not ready" in capsys.readouterr().err
    assert [p for p in Path(args.out).iterdir() if p.name.startswith("regress-")] == []


def test_load_wait_must_not_be_negative(capsys):
    with pytest.raises(SystemExit) as exc:
        bench.main(["regress", "--project", "task-1668", "--baseline", "v1", "--candidate", "v2", "--web-port", "1",
                    "--api-port", "2", "--out", "x", "--load-wait", "-1"])  # fmt: skip
    assert exc.value.code == 2
    assert "--load-wait" in capsys.readouterr().err


# --- #1730: run waits for other containers too -------------------------------------------------------------------------

OTHER_TASK = (
    "task-1724-api-run-3c",
    "task-1724",
    "True",
)  # another task's tests (#1723 AC-3, run2-load.log)
# run's own --overlap-command: a docker run of the project's backend image, which carries the project's compose label
# (review 7906732172: docker image inspect task-1726-backend:latest), so by its label and name it is the project's own
READ_LOAD = ("task-1730-read-load", "task-1730", "")


def _run_args(tmp_path, **extra):
    values = dict(
        base_url="http://127.0.0.1:18730", project="task-1730", requests=str(bench.DEFAULT_REQUESTS),
        only="data-date", rounds=2, visits="first,revisit", overlap="no", cold_command=None,
        overlap_command=None, overlap_stop_command=None, overlap_warmup=0.0, overlap_container=None,
        ready_path="/api/health", ready_timeout=1.0, timeout=1.0, idle_command=None, note="", load_wait=30.0,
        out=str(tmp_path / "out"),
    )  # fmt: skip
    values.update(extra)
    return bench.argparse.Namespace(**values)


def _fake_rounds(monkeypatch, log):
    """measure_round records ``("round", overlap, round)`` in LOG and answers 20 ms for each wanted visit."""

    def measure_round(base_url, requests, round_no, overlap, visits, opts):
        log.append(("round", overlap, round_no))
        return [
            dict(_sample(round_no, item["name"], 20.0, visit=visit), overlap=overlap)
            for item in requests
            for visit in visits
        ]

    monkeypatch.setattr(bench, "measure_round", measure_round)


def test_a_run_round_that_ends_under_another_tasks_load_is_measured_again(
    monkeypatch, tmp_path, capsys
):
    """#1723 AC-3: another task's tests start in the middle of round 1. The round is discarded and measured again
    once they are gone; summary.json and summary.md say so."""
    log = []
    _fake_rounds(monkeypatch, log)
    loaded = PRODUCTION_PS + [OTHER_TASK]
    # start clear; round 1: clear before, loaded after (discarded), one poll loaded, then clear from then on
    gate, _ = _gate(
        [PRODUCTION_PS, PRODUCTION_PS, loaded, loaded, PRODUCTION_PS],
        project="task-1730",
        log=log,
    )
    args = _run_args(tmp_path)
    bench.run(args, ports={8080, 8000}, gate=gate)
    assert [c[2] for c in log if c[0] == "round"] == [1, 1, 2]
    out = Path(args.out)
    summary = json.loads((out / "summary.json").read_text())
    assert summary["load"]["waits"] == [
        {"side": "no", "round": 1, "containers": ["task-1724-api-run-3c"], "seconds": 30.0, "discarded": True}
    ]  # fmt: skip
    assert summary["load"]["waited_s"] == 30.0
    assert [a["round"] for a in summary["load"]["loadavg"]] == [1, 1, 2]
    assert {r["n"] for r in summary["rows"]} == {
        2
    }  # the discarded round's samples are not kept
    samples = [
        json.loads(line) for line in (out / "samples.jsonl").read_text().splitlines()
    ]
    assert sorted(s["round"] for s in samples) == [1, 1, 2, 2]
    md = (out / "summary.md").read_text()
    assert "- 負載：等過 0.5 分鐘（容器 task-1724-api-run-3c；丟掉重量 1 輪）" in md
    assert "round 1 discarded" in capsys.readouterr().err


def test_a_run_on_a_clear_host_says_it_never_waited(monkeypatch, tmp_path, capsys):
    log = []
    _fake_rounds(monkeypatch, log)
    gate, _ = _gate([PRODUCTION_PS], project="task-1730", tick=0.2)
    args = _run_args(tmp_path)
    bench.run(args, ports={8080, 8000}, gate=gate)
    summary = json.loads((Path(args.out) / "summary.json").read_text())
    assert summary["load"]["waited_s"] == 0 and summary["load"]["waits"] == []
    assert summary["meta"]["project"] == "task-1730"
    assert "- 負載：沒等過" in (Path(args.out) / "summary.md").read_text()
    capsys.readouterr()


def test_run_does_not_wait_for_its_own_read_load_in_the_overlap_rounds(
    monkeypatch, tmp_path, capsys
):
    """The --overlap-command container is the overlap rounds' own load: no wait while it runs, in any round."""
    log = []
    _fake_rounds(monkeypatch, log)
    # clear at the start and around the 3 non-overlap rounds (7 docker ps); the read load runs from then on
    gate, _ = _gate(
        [PRODUCTION_PS] * 7 + [PRODUCTION_PS + [READ_LOAD]], project="task-1730"
    )
    args = _run_args(tmp_path, overlap="no,yes", overlap_command="sleep 30", rounds=3)
    bench.run(args, ports={8080, 8000}, gate=gate)
    assert [c[1:] for c in log] == [
        ("no", 1), ("no", 2), ("no", 3), ("yes", 1), ("yes", 2), ("yes", 3)
    ]  # fmt: skip
    summary = json.loads((Path(args.out) / "summary.json").read_text())
    assert summary["load"]["waits"] == [] and summary["load"]["waited_s"] == 0
    assert gate.allowed == () and gate.denied == ("task-1730-read-load",)
    # --overlap-container names another container
    gate, _ = _gate(
        [PRODUCTION_PS, PRODUCTION_PS + [("bench-reader", "", "")]], project="task-1730"
    )
    args = _run_args(
        tmp_path, overlap="yes", overlap_command="sleep 30", overlap_container="bench-reader"
    )  # fmt: skip
    bench.run(args, ports={8080, 8000}, gate=gate)
    assert gate.record()["waits"] == []
    capsys.readouterr()


def test_a_read_load_left_running_outside_the_overlap_rounds_is_load(
    monkeypatch, tmp_path, capsys
):
    """A read load still running outside the overlap rounds (an earlier run's) loads them like any other container,
    though its label and name are the project's (review 7906732172): at the start, and mid-round in the non-overlap
    rounds, where the round is discarded and measured again."""
    log = []
    _fake_rounds(monkeypatch, log)
    gate, _ = _gate([PRODUCTION_PS + [READ_LOAD]], project="task-1730", limit_s=60.0)
    with pytest.raises(SystemExit) as exc:
        bench.run(_run_args(tmp_path), ports={8080, 8000}, gate=gate)
    assert exc.value.code == bench.EXIT_HOST_LOADED
    assert log == []
    assert "task-1730-read-load" in capsys.readouterr().err
    # start and round 1 clear, then it shows up by the end of round 1 and is gone by the next check
    log = []
    _fake_rounds(monkeypatch, log)
    gate, _ = _gate(
        [PRODUCTION_PS, PRODUCTION_PS, PRODUCTION_PS + [READ_LOAD], PRODUCTION_PS],
        project="task-1730",
    )
    args = _run_args(tmp_path, rounds=1)
    bench.run(args, ports={8080, 8000}, gate=gate)
    assert [c[2] for c in log] == [1, 1]
    summary = json.loads((Path(args.out) / "summary.json").read_text())
    assert summary["load"]["waits"] == [
        {"side": "no", "round": 1, "containers": ["task-1730-read-load"], "seconds": 0.0, "discarded": True}
    ]  # fmt: skip
    capsys.readouterr()


def test_run_fails_in_one_line_when_a_command_fails(monkeypatch, tmp_path, capsys):
    """Review 7906732172 suggestion 1: a failing --cold-command is one line and exit 1, not a traceback."""

    def run(args):
        raise bench.subprocess.CalledProcessError(1, "docker restart task-1730-api-1")

    monkeypatch.setattr(bench, "run", run)
    with pytest.raises(SystemExit) as exc:
        bench.main(
            [
                "run",
                "--base-url",
                "http://127.0.0.1:18730",
                "--project",
                "task-1730",
                "--out",
                "x",
            ]
        )
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "bench.py: run failed: CalledProcessError" in err and "Traceback" not in err


def test_a_run_that_waits_past_the_limit_exits_5_and_writes_no_summary(
    monkeypatch, tmp_path, capsys
):
    log = []
    _fake_rounds(monkeypatch, log)
    loaded = PRODUCTION_PS + [OTHER_TASK]
    # round 1 kept; round 2 ends under load and the load stays
    gate, _ = _gate([PRODUCTION_PS] * 3 + [loaded], project="task-1730", limit_s=300.0)
    args = _run_args(tmp_path, rounds=3)
    with pytest.raises(SystemExit) as exc:
        bench.run(args, ports={8080, 8000}, gate=gate)
    assert exc.value.code == bench.EXIT_HOST_LOADED
    out = Path(args.out)
    assert not (out / "summary.json").exists() and not (out / "summary.md").exists()
    err = capsys.readouterr().err
    assert "task-1724-api-run-3c" in err and "exit 5" in err


def test_run_refuses_a_project_that_is_not_a_test_project(tmp_path, capsys):
    for project in ("stock-lab", "research"):
        with pytest.raises(SystemExit) as exc:
            bench.run(_run_args(tmp_path, project=project), ports={8080, 8000})
        assert exc.value.code == 2
        assert "not a test project" in capsys.readouterr().err


def test_run_takes_project_and_load_wait(capsys):
    with pytest.raises(SystemExit) as exc:
        bench.main(["run", "--base-url", "http://127.0.0.1:18730", "--out", "x"])
    assert exc.value.code == 2 and "--project" in capsys.readouterr().err
    with pytest.raises(SystemExit) as exc:
        bench.main(["run", "--base-url", "http://127.0.0.1:18730", "--project", "task-1730", "--out", "x",
                    "--load-wait", "-1"])  # fmt: skip
    assert exc.value.code == 2 and "--load-wait" in capsys.readouterr().err


# --- #1726: the P95 and the median both have to cross -----------------------------------------------------------------

FIXTURE_2026_12_21 = (
    Path(__file__).resolve().parent / "fixtures/perf_regress/samples_2026-12-21.json"
)


def _judged_side(values, errors=0):
    stats = bench.perf_compare.summary(values)
    return {"ok": stats["n"], "p95": stats["p95"], "median": stats["median"], "errors": errors}  # fmt: skip


def _old_rule(before, after):
    """The rule before #1726: the P95 alone (kept here to show the fixture's flagged rows are the ones it fired on)."""
    return after["p95"] > before["p95"] * 1.2 and after["p95"] - before["p95"] > 50


def test_the_2026_12_21_outliers_no_longer_regress():
    rows = json.loads(FIXTURE_2026_12_21.read_text(encoding="utf-8"))["rows"]
    flagged = [r for r in rows if r["stored"] == "flagged"]
    assert len(flagged) == 7 and len(rows) > len(flagged)
    for row in rows:
        before, after = _judged_side(row["baseline"]), _judged_side(row["candidate"])
        assert _old_rule(before, after) == (row["stored"] == "flagged"), row["name"]
        result = bench.perf_compare.judge(before, after)
        assert result == {"verdict": "ok", "reasons": []}, (row["run"], row["name"])


def test_a_whole_slowdown_still_regresses_and_errors_are_judged_as_before():
    rows = json.loads(FIXTURE_2026_12_21.read_text(encoding="utf-8"))["rows"]
    for row in rows:
        before = _judged_side(row["baseline"])
        slower = _judged_side([v * 1.3 + 60 for v in row["baseline"]])
        assert bench.perf_compare.judge(before, slower) == {"verdict": "regressed", "reasons": ["p95"]}  # fmt: skip
        erring = _judged_side(row["baseline"], errors=1)
        assert bench.perf_compare.judge(before, erring) == {"verdict": "regressed", "reasons": ["errors"]}  # fmt: skip


def test_a_median_that_crosses_without_the_p95_is_not_a_regression():
    base = [100.0] * 15 + [900.0] * 15  # median 500, P95 900
    after = [100.0] * 10 + [900.0] * 20  # median 900 (+400 ms, 1.8x), P95 still 900
    before, now = _judged_side(base), _judged_side(after)
    assert now["median"] > before["median"] * 1.2 and now["p95"] == before["p95"]
    assert bench.perf_compare.judge(before, now)["verdict"] == "ok"


def _write_regress_dir(directory, candidate_ms, stored_verdict="regressed"):
    # a page of two requests: its readable time is the slower one per round, here data-date's
    requests = [
        {"name": "data-date", "path": "/api/data-date"},
        {"name": "health", "path": "/api/health"},
    ]
    pages = {"home": ["data-date", "health"]}
    for side, values in (
        ("baseline", [100.0 + i for i in range(30)]),
        ("candidate", candidate_ms),
    ):
        (directory / side).mkdir(parents=True)
        lines = [
            json.dumps({"status": 200, "ttfb_ms": v, "total_ms": v, "outcome": "ok", "overlap": "no",
                        "visit": "first", "round": i + 1, "name": name})
            for i, value in enumerate(values)
            for name, v in (("data-date", value), ("health", 5.0))
        ]  # fmt: skip
        (directory / side / "samples.jsonl").write_text("\n".join(lines) + "\n")
        (directory / side / "summary.json").write_text(
            json.dumps({"meta": {"requests": requests, "pages": pages}})
        )
    order = {
        "mode": "sequential",
        "reason": "migration",
        "block_rounds": None,
        "sequence": [],
    }
    load = {"wait_limit_min": 30.0, "waited_s": 0.0, "waits": [], "loadavg": []}
    stored = {"format": 2, "baseline": "v1@aaa", "candidate": "v2@bbb", "finished_at": "2026-12-21T04:00:00+00:00",
              "data_date": "2026-12-18", "project": "task-1", "rounds": 30, "order": order, "load": load,
              "verdict": stored_verdict, "rule": {"ratio": 1.2}, "pages": [], "requests": []}  # fmt: skip
    (directory / "regress-v2.json").write_text(json.dumps(stored))
    return stored


def test_rejudge_writes_a_new_verdict_from_the_stored_samples(tmp_path, capsys):
    run = tmp_path / "run"
    # one outlier: the stored verdict was 退化, the samples say otherwise
    stored = _write_regress_dir(run, [100.0 + i for i in range(28)] + [400.0, 900.0])
    before = (run / "regress-v2.json").read_text()
    with pytest.raises(SystemExit) as exc:
        bench.main(["rejudge", "--dir", str(run), "--out", str(tmp_path / "again")])
    assert exc.value.code == 0
    assert (run / "regress-v2.json").read_text() == before  # --out leaves the run alone
    body = json.loads((tmp_path / "again/regress-v2.json").read_text())
    assert body["verdict"] == "ok" and body["rejudged_at"]
    for key in (
        "format",
        "baseline",
        "candidate",
        "finished_at",
        "data_date",
        "project",
        "order",
        "load",
    ):
        assert body[key] == stored[key]
    assert body["rule"]["statistics"] == ["p95", "median"]
    rows = {row["name"]: row for row in body["requests"]}
    assert set(rows) == {"data-date", "health"}
    row = rows["data-date"]
    assert row["candidate"]["p95"] == 400.0 and row["candidate"]["median"] == 114.5
    # the page's readable time is judged from the same rounds
    (page,) = body["pages"]
    assert page["page"] == "home" and page["candidate"]["n"] == 30
    assert page["candidate"]["p95"] == 400.0 and page["candidate"]["median"] == 114.5
    assert page["verdict"] == "ok"
    md = (tmp_path / "again/regress-v2.md").read_text()
    assert (
        "先後量（新版有 migration" in md and "| 前一版中位數 ms | 新版中位數 ms |" in md
    )
    capsys.readouterr()


def test_rejudge_rewrites_in_place_and_keeps_the_exit_codes(tmp_path, capsys):
    run = tmp_path / "run"
    _write_regress_dir(
        run, [(100.0 + i) * 1.3 + 60 for i in range(30)], stored_verdict="ok"
    )
    with pytest.raises(SystemExit) as exc:
        bench.main(["rejudge", "--dir", str(run)])
    assert exc.value.code == 1
    body = json.loads((run / "regress-v2.json").read_text())
    assert body["verdict"] == "regressed" and body["pages"][0]["verdict"] == "regressed"
    assert "**退化**" in (run / "regress-v2.md").read_text()
    with pytest.raises(SystemExit) as exc:
        bench.main(["rejudge", "--dir", str(tmp_path / "missing")])
    assert exc.value.code == bench.EXIT_TOOL_FAILED
    assert "expected one regress-*.json" in capsys.readouterr().err


def _broken_regress_file(run):
    (run / "regress-v2.json").write_text("[]")


def _null_meta(run):
    (run / "candidate/summary.json").write_text(json.dumps({"meta": None}))


def _null_total(run):
    path = run / "candidate/samples.jsonl"
    first, *rest = path.read_text().splitlines()
    path.write_text(
        "\n".join([json.dumps({**json.loads(first), "total_ms": None}), *rest]) + "\n"
    )


@pytest.mark.parametrize("damage", [_broken_regress_file, _null_meta, _null_total])
def test_rejudge_of_a_broken_file_is_a_tool_failure_not_a_regression(
    tmp_path, capsys, damage
):
    # review 7905751827: AttributeError / TypeError from an old file must not exit 1 (= 退化)
    run = tmp_path / "run"
    _write_regress_dir(run, [100.0 + i for i in range(30)])
    damage(run)
    with pytest.raises(SystemExit) as exc:
        bench.main(["rejudge", "--dir", str(run), "--out", str(tmp_path / "again")])
    assert exc.value.code == bench.EXIT_TOOL_FAILED == 4
    assert "no verdict" in capsys.readouterr().err
    assert not (tmp_path / "again").exists()


# --- #1794: the page opened as a browser does, all its requests at once ------------------------------------------------

HOME = bench.load_pages(bench.DEFAULT_REQUESTS)["home"]


class _SlowHome(BaseHTTPRequestHandler):
    """Answers /api/health at once and everything else after ``delay_s``; ``peak`` is the most requests in flight."""

    delay_s = 0.05
    lock = threading.Lock()
    flying = 0
    peak = 0

    def do_GET(self):
        cls = type(self)
        if self.path != "/api/health":
            with cls.lock:
                cls.flying += 1
                cls.peak = max(cls.peak, cls.flying)
            time.sleep(cls.delay_s)
            with cls.lock:
                cls.flying -= 1
        self.send_response(200)
        self.send_header("Content-Length", "2")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *_args):
        pass


@pytest.fixture
def slow_home():
    handler = type("Handler", (_SlowHome,), {"lock": threading.Lock()})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield "http://127.0.0.1:%d" % server.server_port, handler
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def _opts(**extra):
    values = dict(cold_command=None, idle_command=None, ready_path="/api/health", ready_timeout=5.0, timeout=5.0)  # fmt: skip
    values.update(extra)
    return bench.argparse.Namespace(**values)


def test_the_parallel_page_sends_every_request_at_once_after_the_idle_command(
    slow_home, tmp_path
):
    base_url, handler = slow_home
    log = tmp_path / "order"
    requests = bench.load_requests(bench.DEFAULT_REQUESTS)
    together = bench.parallel_requests(requests, {"home": HOME}, "home")
    assert [item["name"] for item in together] == HOME
    opts = _opts(
        cold_command="echo cold >> '%s'" % log, idle_command="echo idle >> '%s'" % log
    )
    samples = bench.measure_parallel(base_url, together, 3, "no", opts)
    assert log.read_text().split() == ["cold", "idle"]
    assert handler.peak == len(HOME)
    assert {(s["visit"], s["round"], s["overlap"], s["outcome"]) for s in samples} == {
        ("parallel", 3, "no", "ok")
    }
    assert [s["name"] for s in samples] == HOME
    (page,) = bench.summarize_pages(samples, {"home": HOME})
    assert page["visit"] == "parallel" and page["requests"] == len(HOME)
    assert page["total_ms"]["median"] == round(max(s["total_ms"] for s in samples), 1)


def test_the_serial_visits_do_not_change_and_a_page_left_incomplete_is_not_sent(
    slow_home,
):
    base_url, handler = slow_home
    requests = [
        item
        for item in bench.load_requests(bench.DEFAULT_REQUESTS)
        if item["name"] in ("data-date", "home-summary")
    ]
    together = bench.parallel_requests(requests, {"home": HOME}, "home")
    assert together == []
    samples = bench.measure_visits(
        base_url, requests, together, 1, "no", bench.ALL_VISITS, _opts()
    )
    assert handler.peak == 1
    assert [s["visit"] for s in samples] == ["first", "revisit"] * 2


def test_parallel_page_must_be_a_page(tmp_path):
    path = tmp_path / "requests.json"
    body = {"requests": [{"name": "a", "path": "/api/a"}], "pages": {"p": ["a"]}}
    path.write_text(json.dumps(body))
    assert bench.load_parallel_page(path) is None
    path.write_text(json.dumps({**body, "parallel_page": "other"}))
    with pytest.raises(SystemExit):
        bench.load_parallel_page(path)


@pytest.mark.parametrize(
    ("candidate_extra_ms", "exit_code", "verdict"),
    [(0.0, 0, "ok"), (400.0, 1, "regressed")],
)
def test_regress_judges_the_parallel_page(
    monkeypatch, tmp_path, capsys, candidate_extra_ms, exit_code, verdict
):
    """#1794 AC-2: a version slow only when the page's requests come together fails, the same version passes; the
    serial visits alone would have passed both."""
    calls, record = _fake_regress(monkeypatch, slow=None)
    idle_commands = set()
    prewarm = set()

    def runner(project, source, env, *argv):
        prewarm.add(env.get("STOCK_HOME_PREWARM"))
        record(project, source, env, *argv)

    def measure_parallel(base_url, requests, round_no, overlap, opts):
        idle_commands.add(opts.idle_command)
        side = next(c[0] for c in reversed(calls) if c[1] == "round")
        extra = candidate_extra_ms if side == "candidate" else 0.0
        return [_sample(round_no, item["name"], 100.0 + extra + round_no, visit="parallel") for item in requests]  # fmt: skip

    monkeypatch.setattr(bench, "measure_parallel", measure_parallel)
    args = _regress_args(tmp_path, only=None)
    gate, _ = _gate([PRODUCTION_PS])
    assert (
        bench.regress(args, ports={8080, 8000}, runner=runner, gate=gate) == exit_code
    )
    body = json.loads((Path(args.out) / "regress-v2.json").read_text())
    assert body["verdict"] == verdict
    (home,) = [r for r in body["pages"] if r["visit"] == "parallel"]
    assert home["page"] == "home" and home["verdict"] == verdict
    assert home["baseline"]["ok"] == home["candidate"]["ok"] == 30
    assert {r["verdict"] for r in body["requests"] if r["visit"] != "parallel"} == {
        "ok"
    }
    # Answers computed ahead would hide a slower computation.
    assert prewarm == {"off"}
    (idle,) = idle_commands
    assert idle.startswith("docker exec -i task-1668-api-1 python - < ")
    assert Path(shlex.split(idle)[-1]).is_file()
    md = (Path(args.out) / "regress-v2.md").read_text()
    assert "| 頁面 | 不重疊 | 整頁並行 | home |" in md
    capsys.readouterr()


def test_idle_touch_moves_the_write_stamp_and_leaves_the_data(tmp_path):
    db = tmp_path / "stock.db"
    db.write_bytes(b"data")
    os.utime(db, (1, 1))
    assert idle.main(["--db", str(db), "--no-evict"]) == 0
    assert db.stat().st_mtime == 1
    assert idle.main(["--db", str(db), "--no-evict", "--touch"]) == 0
    assert db.stat().st_mtime > 1 and db.read_bytes() == b"data"


@pytest.mark.skipif(not hasattr(os, "posix_fadvise"), reason="Linux only")
def test_idle_evicts_and_names_a_missing_database(tmp_path, capsys):
    db = tmp_path / "stock.db"
    assert idle.main(["--db", str(db)]) == 1
    assert "no database" in capsys.readouterr().err
    db.write_bytes(b"data")
    assert idle.main(["--db", str(db)]) == 0
    assert db.read_bytes() == b"data"
