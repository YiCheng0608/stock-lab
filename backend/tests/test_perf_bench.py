"""tools/perf/bench.py (#1662): nearest-rank percentiles, the sample table, and the timing-log summary."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "perf_bench", ROOT / "tools/perf/bench.py"
)
bench = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bench)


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
        args = bench.argparse.Namespace(base_url=url)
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
        ready_timeout=1.0, timeout=1.0, data_date="2026-12-18", init_db="candidate", out=str(tmp_path / "out"),
    )  # fmt: skip
    values.update(extra)
    return bench.argparse.Namespace(**values)


def _fake_regress(monkeypatch, tmp_path, fail_run=None):
    calls = []

    def extract(ref, directory):
        directory.mkdir(parents=True)
        (directory / "docker-compose.yml").write_text("")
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

    def run(args, ports=None):
        side = Path(args.out).name
        calls.append((side, "run"))
        if side == fail_run:
            raise SystemExit("http://127.0.0.1:18668/api/health not ready within 1s")
        return _summary({"data-date": 20.0 if side == "baseline" else 400.0})

    monkeypatch.setattr(bench, "extract", extract)
    monkeypatch.setattr(bench, "run", run)
    return calls, runner


def test_regress_runs_the_baseline_then_the_candidate_and_removes_the_sources(
    monkeypatch, tmp_path, capsys
):
    calls, runner = _fake_regress(monkeypatch, tmp_path)
    args = _regress_args(tmp_path)
    assert bench.regress(args, ports={8080, 8000}, runner=runner) == 1
    assert calls == [
        ("baseline", "regress-baseline", "a", "build", "web"),
        ("baseline", "regress-baseline", "a", "up", "web"),
        ("baseline", "run"),
        ("baseline", "regress-baseline", "a", "stop", "web"),
        ("candidate", "regress-candidate", "b", "build", "web"),
        # only the candidate's migrations run on the copy
        ("candidate", "regress-candidate", "b", "run", "init-db"),
        ("candidate", "regress-candidate", "b", "up", "web"),
        ("candidate", "run"),
        ("candidate", "regress-candidate", "b", "stop", "web"),
    ]
    out = Path(args.out)
    body = json.loads((out / "regress-v2.json").read_text())
    assert (body["baseline"], body["candidate"], body["verdict"]) == (
        "v1@" + "a" * 12,
        "v2@" + "b" * 12,
        "regressed",
    )
    # the extracted sources (regress-* temp dir) are removed
    assert [p.name for p in out.iterdir() if p.is_dir()] == []
    capsys.readouterr()


def test_a_regress_whose_api_never_gets_ready_stops_it_and_exits_4_not_1(
    monkeypatch, tmp_path, capsys
):
    calls, runner = _fake_regress(monkeypatch, tmp_path, fail_run="baseline")
    args = _regress_args(tmp_path)
    code = bench._verdict_command(
        lambda a: bench.regress(a, ports={8080, 8000}, runner=runner),
        bench.argparse.Namespace(command="regress", **vars(args)),
    )
    assert code == bench.EXIT_TOOL_FAILED
    assert calls[-1] == ("baseline", "regress-baseline", "a", "stop", "web")
    assert not any(side == "candidate" for side, *_ in calls)
    assert "not ready" in capsys.readouterr().err
    assert [p for p in Path(args.out).iterdir() if p.name.startswith("regress-")] == []
