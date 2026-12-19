#!/usr/bin/env python3
"""Serial API benchmark and timing-log summary (#1662). Usage and fields: docs/ops/PERF_TIMING.md.

Standard library only; runs on the host against a test project's web port. `run` refuses the production ports (the compose
defaults 8080 and 8000 and whatever stock-lab-web-1 / stock-lab-api-1 publish, read with `docker port`).

  run        Replays a fixed request list (requests.json) serially in rounds. Each round runs --cold-command
             (e.g. restart the test project's api), waits for --ready-path, then sends every request twice in a row:
             the first is the "first" visit, the second the "revisit" (with If-None-Match when the first had an
             ETag). With --overlap-command the same rounds are repeated while that command (a read load on the
             same DB copy) runs. Writes samples.jsonl, summary.json and summary.md to --out.
  summarize  Reads the api's ``api_timing`` lines and the web container's ``proxy_timing`` lines (docker compose
             logs; any prefix before the JSON is skipped) and tabulates them by route, or by bench scenario and
             request with --samples. The same table serves natural traffic (docs/ops/PERF_TIMING.md).

Percentiles are nearest-rank: P95 of 30 samples is the 29th smallest.
"""

from __future__ import annotations

import argparse
import http.client
import json
import math
import statistics
import subprocess
import sys
import time
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEFAULT_REQUESTS = HERE / "requests.json"
VISITS = ("first", "revisit")
OVERLAPS = ("no", "yes")
# The production project's published ports (docker-compose.yml defaults) and the containers they are read from:
# ``run`` refuses a --base-url on any of them (母單 #1661 共通規則 1: no benchmark against production).
PRODUCTION_DEFAULT_PORTS = (8080, 8000)
PRODUCTION_CONTAINERS = (("stock-lab-web-1", 8080), ("stock-lab-api-1", 8000))


def percentile(values, fraction):
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(1, math.ceil(fraction * len(ordered))) - 1]


def _round(value, digits=1):
    return None if value is None else round(value, digits)


def stats(values):
    return {
        "median": _round(statistics.median(values)) if values else None,
        "p95": _round(percentile(values, 0.95)),
    }


def load_requests(path):
    items = json.loads(Path(path).read_text(encoding="utf-8"))
    names = [item["name"] for item in items]
    if len(set(names)) != len(names) or not all(
        item["path"].startswith("/api/") for item in items
    ):
        raise SystemExit("%s: names must be unique and paths start with /api/" % path)
    return items


def fetch(base, path, timeout, headers=None):
    """One GET; times to the status line (ttfb) and to the last body byte (total)."""
    url = urllib.parse.urlsplit(base)
    conn_class = (
        http.client.HTTPSConnection
        if url.scheme == "https"
        else http.client.HTTPConnection
    )
    sample = {"status": None, "ttfb_ms": None, "total_ms": None, "bytes": 0}
    started = time.perf_counter()
    conn = conn_class(url.hostname, url.port, timeout=timeout)
    try:
        conn.request("GET", path, headers=dict(headers or {}, Connection="close"))
        response = conn.getresponse()
        sample["ttfb_ms"] = (time.perf_counter() - started) * 1000
        body = response.read()
        sample["total_ms"] = (time.perf_counter() - started) * 1000
        sample.update(
            status=response.status,
            bytes=len(body),
            rid=response.getheader("X-Request-Id"),
            etag=response.getheader("ETag"),
            outcome="ok" if 200 <= response.status < 400 else "error",
        )
    except TimeoutError:
        sample.update(outcome="cancelled", error="timeout after %ss" % timeout)
    except (OSError, http.client.HTTPException) as exc:
        sample.update(outcome="error", error="%s: %s" % (type(exc).__name__, exc))
    finally:
        conn.close()
    if sample["total_ms"] is None:
        sample["total_ms"] = (time.perf_counter() - started) * 1000
    return sample


def wait_ready(base, path, timeout):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if fetch(base, path, 5).get("status") == 200:
            return
        time.sleep(0.5)
    raise SystemExit("%s%s not ready within %ss" % (base, path, timeout))


def shell(command):
    return subprocess.run(command, shell=True, check=True, stdout=subprocess.DEVNULL)


def summarize_samples(samples, requests):
    rows = []
    for overlap in OVERLAPS:
        for visit in VISITS:
            for item in requests:
                group = [
                    s
                    for s in samples
                    if s["overlap"] == overlap
                    and s["visit"] == visit
                    and s["name"] == item["name"]
                ]
                if not group:
                    continue
                ok = [s for s in group if s["outcome"] == "ok"]
                rows.append(
                    {
                        "overlap": overlap,
                        "visit": visit,
                        "name": item["name"],
                        "n": len(group),
                        "total_ms": stats([s["total_ms"] for s in ok]),
                        "ttfb_ms": stats([s["ttfb_ms"] for s in ok]),
                        "errors": sum(s["outcome"] == "error" for s in group),
                        "cancelled": sum(s["outcome"] == "cancelled" for s in group),
                    }
                )
    return rows


def markdown(rows, header_lines):
    out = list(header_lines) + [
        "",
        "| 排程重疊 | 造訪 | 請求 | 樣本 | 總耗時中位數 ms | 總耗時 P95 ms | 首位元組中位數 ms | 首位元組 P95 ms | 錯誤率 | 取消率 |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in rows:
        out.append(
            "| %s | %s | %s | %d | %s | %s | %s | %s | %d/%d | %d/%d |"
            % (
                "重疊" if r["overlap"] == "yes" else "不重疊",
                "首次" if r["visit"] == "first" else "回訪",
                r["name"],
                r["n"],
                r["total_ms"]["median"],
                r["total_ms"]["p95"],
                r["ttfb_ms"]["median"],
                r["ttfb_ms"]["p95"],
                r["errors"],
                r["n"],
                r["cancelled"],
                r["n"],
            )
        )
    return "\n".join(out) + "\n"


def production_ports(runner=subprocess.run):
    """The compose defaults plus the host ports the production containers publish (``docker port``) when readable."""
    ports = set(PRODUCTION_DEFAULT_PORTS)
    for container, port in PRODUCTION_CONTAINERS:
        try:
            out = runner(
                ["docker", "port", container, str(port)],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            ).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        for line in (out or "").splitlines():
            tail = line.rsplit(":", 1)[-1].strip()
            if tail.isdigit():
                ports.add(int(tail))
    return ports


def production_refusal(base_url, ports):
    """Why --base-url must not be benchmarked, or None."""
    url = urllib.parse.urlsplit(base_url)
    if url.scheme not in ("http", "https") or not url.hostname:
        return "--base-url %r is not http(s)://host:port" % base_url
    try:
        port = url.port or (443 if url.scheme == "https" else 80)
    except ValueError:
        return "--base-url %r has no valid port" % base_url
    if port in ports:
        return (
            "--base-url %s uses port %d, a production port (%s); benchmark a task project's copy instead"
            % (base_url, port, ", ".join(str(p) for p in sorted(ports)))
        )
    return None


def run(args, ports=None):
    refusal = production_refusal(
        args.base_url, production_ports() if ports is None else ports
    )
    if refusal:
        print("bench.py: refused: " + refusal, file=sys.stderr)
        raise SystemExit(2)
    requests = load_requests(args.requests)
    if args.only:
        wanted = set(args.only.split(","))
        requests = [item for item in requests if item["name"] in wanted]
        if not requests:
            raise SystemExit("--only matched no request name")
    overlaps = args.overlap.split(",")
    visits = args.visits.split(",")
    if not set(overlaps) <= set(OVERLAPS) or not set(visits) <= set(VISITS):
        raise SystemExit("--overlap takes no,yes; --visits takes first,revisit")
    if "yes" in overlaps and not args.overlap_command:
        raise SystemExit("--overlap yes needs --overlap-command")
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    samples_path = out / "samples.jsonl"
    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    samples = []
    with samples_path.open("w", encoding="utf-8") as sink:
        for overlap in overlaps:
            load = None
            if overlap == "yes":
                load = subprocess.Popen(
                    args.overlap_command,
                    shell=True,
                    stdout=subprocess.DEVNULL,
                    start_new_session=True,
                )
                time.sleep(args.overlap_warmup)
                if load.poll() is not None:
                    raise SystemExit(
                        "--overlap-command exited (%s) before the rounds"
                        % load.returncode
                    )
            try:
                for round_no in range(1, args.rounds + 1):
                    if args.cold_command:
                        shell(args.cold_command)
                    wait_ready(args.base_url, args.ready_path, args.ready_timeout)
                    shift = (round_no - 1) % len(requests)
                    for item in requests[shift:] + requests[:shift]:
                        etag = None
                        for visit in VISITS:
                            headers = {"If-None-Match": etag} if etag else {}
                            sample = fetch(
                                args.base_url, item["path"], args.timeout, headers
                            )
                            etag = sample.pop("etag", None) or etag
                            if visit not in visits:
                                continue
                            sample.update(
                                overlap=overlap,
                                visit=visit,
                                round=round_no,
                                name=item["name"],
                            )
                            samples.append(sample)
                            sink.write(json.dumps(sample, ensure_ascii=False) + "\n")
                            sink.flush()
                    print(
                        "overlap=%s round %d/%d done"
                        % (overlap, round_no, args.rounds),
                        file=sys.stderr,
                        flush=True,
                    )
            finally:
                if load is not None:
                    _stop(load)
                    if args.overlap_stop_command:
                        subprocess.run(
                            args.overlap_stop_command, shell=True, check=False
                        )
    rows = summarize_samples(samples, requests)
    finished_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    meta = {
        "base_url": args.base_url,
        "rounds": args.rounds,
        "cold_command": args.cold_command,
        "overlap_command": args.overlap_command,
        "note": args.note,
        "started_at": started_at,
        "finished_at": finished_at,
        "requests": requests,
    }
    (out / "summary.json").write_text(
        json.dumps({"meta": meta, "rows": rows}, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    header = [
        "- 基準：`%s`，每情境 %d 輪串行，%s～%s（UTC）"
        % (args.base_url, args.rounds, started_at, finished_at),
        "- 每輪前：`%s`" % (args.cold_command or "（無）"),
        "- 排程重疊的負載：`%s`" % (args.overlap_command or "（無）"),
    ]
    if args.note:
        header.append("- 備註：%s" % args.note)
    md = markdown(rows, header)
    (out / "summary.md").write_text(md, encoding="utf-8")
    sys.stdout.write(md)


def _stop(process):
    import os
    import signal

    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=30)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


def read_lines(paths, kind):
    records = []
    for path in paths or ():
        for line in (
            Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
        ):
            start = line.find("{")
            if start < 0:
                continue
            try:
                record = json.loads(line[start:])
            except ValueError:
                continue
            if isinstance(record, dict) and record.get("kind") == kind:
                records.append(record)
    return records


def _seconds_to_ms(value):
    """nginx's ``0.012`` (or ``0.010, 0.002`` after a retry; ``-`` without upstream) in ms."""
    try:
        return sum(float(part) for part in str(value).split(",")) * 1000
    except ValueError:
        return None


def summarize(args):
    api = read_lines(args.api_log, "api_timing")
    proxy = {r["rid"]: r for r in read_lines(args.proxy_log, "proxy_timing")}
    if args.samples:
        by_rid = {}
        for line in Path(args.samples).read_text(encoding="utf-8").splitlines():
            sample = json.loads(line)
            if sample.get("rid"):
                by_rid[sample["rid"]] = "%s/%s/%s" % (
                    sample["overlap"],
                    sample["visit"],
                    sample["name"],
                )
        api = [dict(r, group=by_rid[r["rid"]]) for r in api if r["rid"] in by_rid]
    else:
        api = [dict(r, group="%s %s" % (r["method"], r["route"])) for r in api]
    groups = {}
    for record in api:
        groups.setdefault(record["group"], []).append(record)
    lines = [
        "- api 紀錄 %d 筆、代理紀錄 %d 筆，%s～%s"
        % (
            len(api),
            len(proxy),
            min((r["ts"] for r in api), default="-"),
            max((r["ts"] for r in api), default="-"),
        ),
        "",
        "| 分組 | 樣本 | 總耗時中位數 ms | 總耗時 P95 ms | 首位元組中位數 ms | SQL 數中位數 | SQL 時間中位數 ms | 代理上游中位數 ms | 代理總耗時中位數 ms | 錯誤 | 取消 | 快取命中 |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for name in sorted(groups):
        records = groups[name]
        ok = [r for r in records if r["outcome"] == "ok"]
        upstream = [
            v
            for r in ok
            if r["rid"] in proxy
            for v in [_seconds_to_ms(proxy[r["rid"]]["upstream_s"])]
            if v is not None
        ]
        request = [
            v
            for r in ok
            if r["rid"] in proxy
            for v in [_seconds_to_ms(proxy[r["rid"]]["request_s"])]
            if v is not None
        ]
        cache = [r["cache"] for r in records if r["cache"] is not None]
        total = stats([r["total_ms"] for r in ok])
        median = lambda values: _round(statistics.median(values)) if values else None  # noqa: E731
        lines.append(
            "| %s | %d | %s | %s | %s | %s | %s | %s | %s | %d | %d | %s |"
            % (
                name,
                len(records),
                total["median"],
                total["p95"],
                median([r["ttfb_ms"] for r in ok if r["ttfb_ms"] is not None]),
                median([r["sql_count"] for r in ok]),
                median([r["sql_ms"] for r in ok]),
                median(upstream),
                median(request),
                sum(r["outcome"] == "error" for r in records),
                sum(r["outcome"] == "cancelled" for r in records),
                "%d/%d" % (sum(cache), len(cache)) if cache else "-",
            )
        )
    if len(api) < 30:
        lines.append("")
        lines.append("（樣本少於 30，中位數與 P95 只當單次數值看）")
    sys.stdout.write("\n".join(lines) + "\n")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("run", help="serial benchmark against a test project")
    p.add_argument("--base-url", required=True, help="e.g. http://127.0.0.1:18080")
    p.add_argument("--requests", default=str(DEFAULT_REQUESTS))
    p.add_argument("--only", help="comma-separated request names")
    p.add_argument("--rounds", type=int, default=30)
    p.add_argument("--visits", default="first,revisit")
    p.add_argument("--overlap", default="no,yes")
    p.add_argument("--cold-command", help="shell command before each round")
    p.add_argument(
        "--overlap-command", help="shell command run during the overlap rounds"
    )
    p.add_argument(
        "--overlap-stop-command",
        help="shell command after the overlap rounds (e.g. remove the load container)",
    )
    p.add_argument("--overlap-warmup", type=float, default=5.0)
    p.add_argument("--ready-path", default="/api/health")
    p.add_argument("--ready-timeout", type=float, default=180.0)
    p.add_argument(
        "--timeout",
        type=float,
        default=300.0,
        help="seconds; past it a sample is cancelled",
    )
    p.add_argument("--note", default="", help="data date, STOCK_GIT_HEAD, version")
    p.add_argument("--out", required=True)
    s = sub.add_parser("summarize", help="tabulate api_timing / proxy_timing lines")
    s.add_argument("--api-log", action="append", required=True)
    s.add_argument("--proxy-log", action="append")
    s.add_argument("--samples", help="a run's samples.jsonl: group by its scenarios")
    args = parser.parse_args(argv)
    if args.command == "run":
        if args.rounds < 1:
            parser.error("--rounds must be at least 1")
        run(args)
    else:
        summarize(args)


if __name__ == "__main__":
    main()
