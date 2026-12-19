"""tools/perf/bench.py (#1662): nearest-rank percentiles, the sample table, and the timing-log summary."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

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
