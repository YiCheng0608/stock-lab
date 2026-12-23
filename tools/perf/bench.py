#!/usr/bin/env python3
"""Serial API benchmark, timing-log summary and version regression check (#1662, #1668). Usage: docs/ops/PERF_TIMING.md.

Standard library only; runs on the host against a test project's web port. `run` refuses the production ports (the compose
defaults 8080 and 8000 and whatever stock-lab-web-1 / stock-lab-api-1 publish, read with `docker port`).

  run        Replays a fixed request list (requests.json) serially in rounds. Each round runs --cold-command
             (e.g. restart the test project's api), waits for --ready-path, then sends every request twice in a row:
             the first is the "first" visit, the second the "revisit" (with If-None-Match when the first had an
             ETag). With --overlap-command the same rounds are repeated while that command (a read load on the
             same DB copy) runs. Writes samples.jsonl, summary.json and summary.md to --out; besides each request,
             each page of requests.json's ``pages`` gets its readable time (#1666 AC-4: the slowest of the page's
             requests in the same round and visit). Then, after --cold-command again and --idle-command, the requests
             of ``parallel_page`` are sent all at once, as a browser does (#1794: visit "parallel"). Like regress, it checks the host before and after every round
             (#1730): other containers running (production's services, --project's own and, in the overlap rounds,
             --overlap-container aside) are waited for, a round that ends under load is measured again, and past
             --load-wait minutes it exits 5 without a summary.
  summarize  Reads the api's ``api_timing`` lines and the web container's ``proxy_timing`` lines (docker compose
             logs; any prefix before the JSON is skipped) and tabulates them by route, or by bench scenario and
             request with --samples. The same table serves natural traffic (docs/ops/PERF_TIMING.md).
  compare    Judges a candidate's summary.json against a baseline's with the trend's rule (backend/app/perf_compare.py:
             P95 and median both above 1.20x and by more than 50 ms, or one more error; under 30 successful
             samples not judged).
             Exit 1 regressed, 3 nothing could be judged, 0 otherwise. Report only: it never stops a deploy.
  regress    The pre-deploy check (#1668): extracts the baseline and the candidate git ref (git archive), builds their
             api and web in a test project on the project's DB copy and runs the first, revisit and parallel visits
             without overlap (the parallel page after tools/perf/idle.py), then `compare`. When both refs have the same migration head the two versions take turns in
             blocks of 5 rounds (ABBA, #1699), else the baseline's rounds come first. Before and after every round
             it checks that no other container runs (production's services and its own project aside), waits up to
             --load-wait minutes, else exits 5. Writes regress-<candidate>.json.
  rejudge    Judges a regress output directory's stored samples.jsonl again with the current rule and rewrites its
             regress-<candidate>.json and .md (or writes them to --out), keeping the run's labels, order and load
             (#1726). No docker. Same exit codes as compare.

Percentiles are nearest-rank: P95 of 30 samples is the 29th smallest.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import shlex
import statistics
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
# The trend's percentile and regression rule, one definition for the API and this tool (standard library only).
sys.path.insert(0, str(REPO / "backend"))
from app import perf_compare  # noqa: E402

DEFAULT_REQUESTS = HERE / "requests.json"
VISITS = ("first", "revisit")
# #1794: the requests of requests.json's ``parallel_page`` sent at once, as a browser opening the page does.
PARALLEL = "parallel"
ALL_VISITS = (*VISITS, PARALLEL)
VISIT_LABEL = {"first": "首次", "revisit": "回訪", PARALLEL: "整頁並行"}
OVERLAPS = ("no", "yes")
# The production project's published ports (docker-compose.yml defaults) and the containers they are read from:
# ``run`` refuses a --base-url on any of them (母單 #1661 共通規則 1: no benchmark against production).
PRODUCTION_DEFAULT_PORTS = (8080, 8000)
PRODUCTION_CONTAINERS = (("stock-lab-web-1", 8080), ("stock-lab-api-1", 8000))


percentile = perf_compare.percentile


def _round(value, digits=1):
    return None if value is None else round(value, digits)


def stats(values):
    return {
        "median": _round(statistics.median(values)) if values else None,
        "p95": _round(percentile(values, 0.95)),
    }


def _request_file(path):
    body = json.loads(Path(path).read_text(encoding="utf-8"))
    # A bare list is the #1662 shape: requests only, no pages.
    return body if isinstance(body, dict) else {"requests": body, "pages": {}}


def load_requests(path):
    items = _request_file(path)["requests"]
    names = [item["name"] for item in items]
    if len(set(names)) != len(names) or not all(
        item["path"].startswith("/api/") for item in items
    ):
        raise SystemExit("%s: names must be unique and paths start with /api/" % path)
    return items


def load_pages(path):
    """``{page: [request name, ...]}``: the requests a page sends when it opens (#1666 AC-4)."""
    pages = _request_file(path).get("pages") or {}
    names = {item["name"] for item in load_requests(path)}
    for page, members in pages.items():
        if not members or not set(members) <= names:
            raise SystemExit(
                "%s: page %s must name requests of the list" % (path, page)
            )
    return pages


def load_parallel_page(path):
    """The page whose requests are also sent all at once (#1794), or None (a file without ``parallel_page``)."""
    page = _request_file(path).get("parallel_page")
    if page is not None and page not in load_pages(path):
        raise SystemExit("%s: parallel_page %r is not one of pages" % (path, page))
    return page


def parallel_requests(requests, pages, page):
    """The page's requests in its own order; none when ``--only`` left one of them out."""
    by_name = {item["name"]: item for item in requests}
    members = pages.get(page) or []
    if not all(name in by_name for name in members):
        return []
    return [by_name[name] for name in members]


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
        for visit in ALL_VISITS:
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


def summarize_pages(samples, pages):
    """Each page's readable time per round: the slowest of its requests' totals (#1666 AC-4).

    A round counts only when every request of the page has its sample there (``--only`` may leave some out); the
    round is an error when one of them is, else cancelled when one is, and only ok rounds give the median and P95.
    """
    rows = []
    for overlap in OVERLAPS:
        for visit in ALL_VISITS:
            for page, members in pages.items():
                rounds = {}
                for s in samples:
                    if (
                        s["overlap"] == overlap
                        and s["visit"] == visit
                        and s["name"] in members
                    ):
                        rounds.setdefault(s["round"], {})[s["name"]] = s
                complete = [r for r in rounds.values() if set(r) == set(members)]
                if not complete:
                    continue
                outcomes = []
                readable = []
                for group in complete:
                    kinds = {s["outcome"] for s in group.values()}
                    outcome = (
                        "error"
                        if "error" in kinds
                        else "cancelled"
                        if "cancelled" in kinds
                        else "ok"
                    )
                    outcomes.append(outcome)
                    if outcome == "ok":
                        readable.append(max(s["total_ms"] for s in group.values()))
                rows.append(
                    {
                        "overlap": overlap,
                        "visit": visit,
                        "page": page,
                        "requests": len(members),
                        "n": len(complete),
                        "total_ms": stats(readable),
                        "errors": outcomes.count("error"),
                        "cancelled": outcomes.count("cancelled"),
                    }
                )
    return rows


def page_markdown(rows):
    out = [
        "",
        "| 排程重疊 | 造訪 | 頁面 | 請求數 | 樣本 | 可讀時間中位數 ms | 可讀時間 P95 ms | 錯誤率 | 取消率 |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in rows:
        out.append(
            "| %s | %s | %s | %d | %d | %s | %s | %d/%d | %d/%d |"
            % (
                "重疊" if r["overlap"] == "yes" else "不重疊",
                VISIT_LABEL[r["visit"]],
                r["page"],
                r["requests"],
                r["n"],
                r["total_ms"]["median"],
                r["total_ms"]["p95"],
                r["errors"],
                r["n"],
                r["cancelled"],
                r["n"],
            )
        )
    return "\n".join(out) + "\n"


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
                VISIT_LABEL[r["visit"]],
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


def measure_round(base_url, requests, round_no, overlap, visits, opts):
    """One round: --cold-command, wait for the ready path, then every request twice (first visit, revisit).

    OPTS carries ``cold_command``, ``ready_path``, ``ready_timeout`` and ``timeout``. The request order rotates with
    the round number. Returns the samples of the wanted VISITS.
    """
    if opts.cold_command:
        shell(opts.cold_command)
    wait_ready(base_url, opts.ready_path, opts.ready_timeout)
    samples = []
    shift = (round_no - 1) % len(requests)
    for item in requests[shift:] + requests[:shift]:
        etag = None
        for visit in VISITS:
            headers = {"If-None-Match": etag} if etag else {}
            sample = fetch(base_url, item["path"], opts.timeout, headers)
            etag = sample.pop("etag", None) or etag
            if visit not in visits:
                continue
            sample.update(
                overlap=overlap, visit=visit, round=round_no, name=item["name"]
            )
            samples.append(sample)
    return samples


def measure_parallel(base_url, requests, round_no, overlap, opts):
    """One page opened by a browser (#1794): --cold-command, the ready path, --idle-command, then REQUESTS at once.

    Each request has its own thread and connection, released together; its total therefore includes what it waited for
    the others. OPTS is measure_round's plus ``idle_command`` (what makes the api look left alone for a while, e.g.
    tools/perf/idle.py; it runs last because the restart and the ready checks read files of their own).
    """
    if opts.cold_command:
        shell(opts.cold_command)
    wait_ready(base_url, opts.ready_path, opts.ready_timeout)
    if opts.idle_command:
        shell(opts.idle_command)
    barrier = threading.Barrier(len(requests))

    def send(item):
        barrier.wait()
        return fetch(base_url, item["path"], opts.timeout)

    with ThreadPoolExecutor(max_workers=len(requests)) as pool:
        samples = list(pool.map(send, requests))
    for item, sample in zip(requests, samples):
        sample.pop("etag", None)
        sample.update(overlap=overlap, visit=PARALLEL, round=round_no, name=item["name"])  # fmt: skip
    return samples


def measure_visits(base_url, requests, together, round_no, overlap, visits, opts):
    """A round's serial visits, then the parallel page (TOGETHER, its requests; empty: none), each from its own cold."""
    samples = []
    serial = [visit for visit in visits if visit in VISITS]
    if serial:
        samples += measure_round(base_url, requests, round_no, overlap, serial, opts)
    if PARALLEL in visits and together:
        samples += measure_parallel(base_url, together, round_no, overlap, opts)
    return samples


def write_run_files(out, samples, requests, pages, meta, header, load=None):
    """summary.json and summary.md of one benchmark (samples.jsonl is the caller's); returns the summary.

    LOAD (a LoadGate record) is ``run``'s (#1730); a regress side has none, its load is in regress-<name>.json.
    """
    rows = summarize_samples(samples, requests)
    page_rows = summarize_pages(samples, pages)
    summary = {"meta": meta, "rows": rows, "pages": page_rows}
    if load is not None:
        summary["load"] = load
    (out / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    md = markdown(rows, header) + (page_markdown(page_rows) if page_rows else "")
    (out / "summary.md").write_text(md, encoding="utf-8")
    return summary, md


def run_header(
    base_url, rounds, cold_command, overlap_command, started_at, finished_at, note
):
    header = [
        "- 基準：`%s`，每情境 %d 輪串行，%s～%s（UTC）"
        % (base_url, rounds, started_at, finished_at),
        "- 每輪前：`%s`" % (cold_command or "（無）"),
        "- 排程重疊的負載：`%s`" % (overlap_command or "（無）"),
    ]
    if note:
        header.append("- 備註：%s" % note)
    return header


def parallel_line(page, idle_command):
    return "- 整頁並行：`%s` 的請求同時送，送出前：`%s`" % (
        page,
        idle_command or "（無）",
    )


def run(args, ports=None, gate=None):
    refusal = project_refusal(args.project) or production_refusal(
        args.base_url, production_ports() if ports is None else ports
    )
    if refusal:
        print("bench.py: refused: " + refusal, file=sys.stderr)
        raise SystemExit(2)
    requests = load_requests(args.requests)
    pages = load_pages(args.requests)
    if args.only:
        wanted = set(args.only.split(","))
        requests = [item for item in requests if item["name"] in wanted]
        if not requests:
            raise SystemExit("--only matched no request name")
    overlaps = args.overlap.split(",")
    visits = args.visits.split(",")
    if not set(overlaps) <= set(OVERLAPS) or not set(visits) <= set(ALL_VISITS):
        raise SystemExit(
            "--overlap takes no,yes; --visits takes first,revisit,parallel"
        )
    parallel_page = load_parallel_page(args.requests)
    together = parallel_requests(requests, pages, parallel_page)
    if visits == [PARALLEL] and not together:
        raise SystemExit("--visits parallel needs every request of the parallel_page")
    if "yes" in overlaps and not args.overlap_command:
        raise SystemExit("--overlap yes needs --overlap-command")
    gate = gate or LoadGate(args.project, args.load_wait * 60.0)
    read_load = args.overlap_container or args.project + "-read-load"
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    samples_path = out / "samples.jsonl"
    started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    samples = []
    # Before anything runs, the read load included (one left from an earlier run is load, though it carries the
    # project's label): same limit; past it, exit 5 without a summary (#1730).
    gate.denied = (read_load,)
    gate.before("start", 0)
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
            # The read load is the overlap rounds' own load, not another task's; in the other rounds it is load.
            gate.allowed, gate.denied = (
                ((read_load,), ()) if overlap == "yes" else ((), (read_load,))
            )
            try:
                for round_no in range(1, args.rounds + 1):
                    discarded = False
                    while True:
                        gate.before(overlap, round_no, discarded)
                        kept = measure_visits(
                            args.base_url, requests, together, round_no, overlap,
                            visits, args,
                        )  # fmt: skip
                        if gate.after(overlap, round_no):
                            break
                        discarded = True
                    for sample in kept:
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
                gate.allowed, gate.denied = (), (read_load,)
                if load is not None:
                    _stop(load)
                    if args.overlap_stop_command:
                        subprocess.run(
                            args.overlap_stop_command, shell=True, check=False
                        )
    finished_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    meta = {
        "base_url": args.base_url,
        "project": args.project,
        "rounds": args.rounds,
        "cold_command": args.cold_command,
        "idle_command": args.idle_command,
        "parallel_page": parallel_page,
        "overlap_command": args.overlap_command,
        "note": args.note,
        "started_at": started_at,
        "finished_at": finished_at,
        "requests": requests,
        "pages": pages,
    }
    header = run_header(
        args.base_url, args.rounds, args.cold_command, args.overlap_command,
        started_at, finished_at, args.note,
    )  # fmt: skip
    if together and PARALLEL in visits:
        header.append(parallel_line(parallel_page, args.idle_command))
    load = gate.record()
    header.append(load_line(load))
    summary, md = write_run_files(
        out, samples, requests, pages, meta, header, load=load
    )
    sys.stdout.write(md)
    return summary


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


COMPARE_EXIT = {
    perf_compare.REGRESSED: 1,
    perf_compare.INSUFFICIENT: 3,
    perf_compare.OK: 0,
}
# compare / regress could not reach a verdict (a ref, build, api or file failed): never 1, which means 退化.
EXIT_TOOL_FAILED = 4
# regress builds each side under its own image tag, so the two never leave an untagged image; docs/ops/PERF_TIMING.md
# 版本退化檢查 says how to remove them.
REGRESS_TAGS = {"baseline": "regress-baseline", "candidate": "regress-candidate"}
# regress-<version>.json: 2 adds ``format``, ``order`` and ``load`` (#1699); a file without ``format`` is 1.
REGRESS_FORMAT = 2
VERDICT_LABEL = {
    perf_compare.REGRESSED: "退化",
    perf_compare.INSUFFICIENT: "樣本不足",
    perf_compare.OK: "通過",
}


def _side(row):
    if row is None:
        return None
    n = row["n"]
    return {
        "n": n,
        "ok": n - row["errors"] - row["cancelled"],
        "p95": row["total_ms"]["p95"],
        "median": row["total_ms"]["median"],
        "errors": row["errors"],
    }


def _judged(baseline_rows, candidate_rows, label):
    before = {(r["overlap"], r["visit"], r[label]): r for r in baseline_rows}
    out = []
    for row in candidate_rows:
        key = (row["overlap"], row["visit"], row[label])
        previous, current = _side(before.get(key)), _side(row)
        result = perf_compare.judge(previous, current)
        out.append(
            {
                "overlap": row["overlap"],
                "visit": row["visit"],
                label: row[label],
                "baseline": previous,
                "candidate": current,
                **result,
            }
        )
    return out


def compare_summaries(baseline, candidate):
    """The verdict of CANDIDATE's summary.json against BASELINE's: every request and page row, then the whole.

    The whole is ``regressed`` when one row is, ``insufficient`` when no row could be judged, else ``ok``.
    """
    requests = _judged(baseline.get("rows") or [], candidate.get("rows") or [], "name")
    pages = _judged(baseline.get("pages") or [], candidate.get("pages") or [], "page")
    verdicts = {r["verdict"] for r in requests + pages}
    if perf_compare.REGRESSED in verdicts:
        verdict = perf_compare.REGRESSED
    elif perf_compare.OK in verdicts:
        verdict = perf_compare.OK
    else:
        verdict = perf_compare.INSUFFICIENT
    return {
        "verdict": verdict,
        "rule": {
            "ratio": perf_compare.RATIO,
            "min_delta_ms": perf_compare.MIN_DELTA_MS,
            "min_extra_errors": perf_compare.MIN_EXTRA_ERRORS,
            "min_samples": perf_compare.MIN_SAMPLES,
            "statistics": list(perf_compare.STATISTICS),
        },
        "pages": pages,
        "requests": requests,
    }


def compare_markdown(result, baseline_label, candidate_label, header_lines=()):
    out = [
        "- 退化檢查：%s 對 %s，結論 **%s**（P95 與中位數都超過前一版 %.2f 倍且多超過 %g ms，或錯誤多 %d 個以上；成功樣本少於 %d 不判）"
        % (
            candidate_label,
            baseline_label,
            VERDICT_LABEL[result["verdict"]],
            perf_compare.RATIO,
            perf_compare.MIN_DELTA_MS,
            perf_compare.MIN_EXTRA_ERRORS,
            perf_compare.MIN_SAMPLES,
        ),
        *header_lines,
        "",
        "| 類別 | 排程重疊 | 造訪 | 名稱 | 前一版中位數 ms | 新版中位數 ms | 前一版 P95 ms | 新版 P95 ms | 前一版錯誤 | 新版錯誤 | 結論 |",
        "| --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for kind, label, rows in (
        ("頁面", "page", result["pages"]),
        ("請求", "name", result["requests"]),
    ):
        for r in rows:
            before, after = r["baseline"] or {}, r["candidate"] or {}
            out.append(
                "| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |"
                % (
                    kind,
                    "重疊" if r["overlap"] == "yes" else "不重疊",
                    VISIT_LABEL[r["visit"]],
                    r[label],
                    before.get("median", "-"),
                    after.get("median", "-"),
                    before.get("p95", "-"),
                    after.get("p95", "-"),
                    before.get("errors", "-"),
                    after.get("errors", "-"),
                    VERDICT_LABEL[r["verdict"]],
                )
            )
    return "\n".join(out) + "\n"


def _read_summary(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def compare(args):
    result = compare_summaries(
        _read_summary(args.baseline), _read_summary(args.candidate)
    )
    body = {
        "baseline": args.baseline_label or str(args.baseline),
        "candidate": args.candidate_label or str(args.candidate),
        "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "data_date": args.data_date,
        **result,
    }
    if args.out:
        Path(args.out).write_text(
            json.dumps(body, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    sys.stdout.write(compare_markdown(result, body["baseline"], body["candidate"]))
    return COMPARE_EXIT[result["verdict"]]


# --- regress: the pre-deploy check ------------------------------------------------------------------------------------

PRODUCTION_PROJECT = "stock-lab"


def project_refusal(project):
    """Why PROJECT must not be used for the check, or None: only a test project (``t<n>``/``task-<n>``...)."""
    if project == PRODUCTION_PROJECT or not (
        project.startswith("t")
        and project[1:2].isdigit()
        or project.startswith("task-")
    ):
        return (
            "--project %r is not a test project (t<n> or task-<n>); the check never runs on production"
            % project
        )
    return None


def _git(*argv):
    return subprocess.run(
        ["git", "-C", str(REPO), *argv],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def extract(ref, directory):
    """The tree of REF in DIRECTORY (git archive; no worktree, no checkout); returns its commit."""
    sha = _git("rev-parse", "--verify", ref + "^{commit}")
    directory.mkdir(parents=True, exist_ok=False)
    archive = subprocess.Popen(
        ["git", "-C", str(REPO), "archive", "--format=tar", sha], stdout=subprocess.PIPE
    )
    subprocess.run(
        ["tar", "-x", "-C", str(directory)], stdin=archive.stdout, check=True
    )
    archive.stdout.close()
    if archive.wait() != 0:
        raise SystemExit("git archive %s failed" % ref)
    return sha


def _compose(project, source, env, *argv):
    return subprocess.run(
        [
            "docker",
            "compose",
            "-p",
            project,
            "--project-directory",
            str(source),
            "-f",
            str(source / "docker-compose.yml"),
            *argv,
        ],
        check=True,
        env=env,
    )


# --- #1699: host load and the interleaved order ------------------------------------------------------------------------

# Exit code of a regress that measured nothing because other containers kept running past --load-wait (not 1 = 退化,
# not 4 = tool failed): docs/ops/PERF_TIMING.md 版本退化檢查.
EXIT_HOST_LOADED = 5
LOAD_POLL_S = 30.0
# The interleaved order: blocks of this many rounds, baseline candidate candidate baseline (ABBA) repeated.
BLOCK_ROUNDS = 5
ABBA = ("baseline", "candidate", "candidate", "baseline")
_PS_FORMAT = '{{.Names}}\t{{.Label "com.docker.compose.project"}}\t{{.Label "com.docker.compose.oneoff"}}'


def docker_ps(runner=subprocess.run):
    """``(name, compose project, oneoff)`` of every running container; a failing ``docker ps`` raises SystemExit."""
    try:
        done = runner(
            ["docker", "ps", "--format", _PS_FORMAT],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        raise SystemExit("docker ps failed, host load unknown: %s" % error)
    if done.returncode != 0:
        raise SystemExit(
            "docker ps failed (%s), host load unknown: %s"
            % (done.returncode, (done.stderr or "").strip())
        )
    rows = []
    for line in (done.stdout or "").splitlines():
        if line.strip():
            name, project, oneoff = (line.split("\t") + ["", ""])[:3]
            rows.append((name.strip(), project.strip(), oneoff.strip()))
    return rows


def foreign_containers(rows, project, allowed=(), denied=()):
    """The running containers that are load for the check: all but production's services, PROJECT's own and ALLOWED.

    Production's api, web and scheduler run through both versions alike, so they are left out, but only when all
    three marks hold (compose project ``stock-lab``, ``oneoff`` exactly ``False``, name ``stock-lab-…``): a research
    container run from the backend image inherits the image's ``stock-lab`` project label without ``oneoff=False``,
    and production's own ``compose run`` containers are ``oneoff=True``; both are load. ALLOWED are names that are
    not load whatever their labels, DENIED names that are load whatever their labels, ahead of the own-project rule:
    ``run``'s read load (#1730) is a ``docker run`` of PROJECT's backend image, so it carries PROJECT's label and its
    name starts with ``<project>-``; it is allowed in the overlap rounds and denied in all the others.
    """
    load = []
    for name, label_project, oneoff in rows:
        production = (
            label_project == PRODUCTION_PROJECT
            and oneoff == "False"
            and name.startswith(PRODUCTION_PROJECT + "-")
        )
        own = label_project == project and name.startswith(
            (project + "-", project + "_")
        )
        if name in denied or not (production or own or name in allowed):
            load.append(name)
    return sorted(load)


class LoadGate:
    """Checks the host before and after every round of a regress or run; waits while other containers run (#1699).

    Waiting counts against ``limit_s`` over the whole check; past it, exit EXIT_HOST_LOADED. A round after which load
    was found is discarded by the caller and measured again once the host is clear. ``allowed`` and ``denied`` (names,
    see foreign_containers) can be set between rounds: ``run`` allows its read-load container in the overlap rounds and
    denies it in the others (#1730).
    """

    def __init__(
        self,
        project,
        limit_s,
        ps=None,
        sleep=time.sleep,
        clock=time.monotonic,
        loadavg=None,
    ):
        self.project = project
        self.limit_s = limit_s
        self.ps = ps or docker_ps
        self.sleep = sleep
        self.clock = clock
        self.loadavg = loadavg or _loadavg_1m
        self.allowed = ()
        self.denied = ()
        self.waited_s = 0.0
        self.waits = []
        self.loadavgs = []
        self._pending = None
        self._round_started = clock()

    def _foreign(self):
        return foreign_containers(self.ps(), self.project, self.allowed, self.denied)

    def _give_up(self, spent, load):
        self.waited_s = spent
        print(
            "bench.py: host loaded, no verdict (exit %d): waited %.0f s (limit %.0f s); load: %s"
            % (EXIT_HOST_LOADED, spent, self.limit_s, ", ".join(load) or "-"),
            file=sys.stderr,
            flush=True,
        )
        raise SystemExit(EXIT_HOST_LOADED)

    def before(self, side, round_no, discarded=False):
        """Returns when no other container runs; records the wait (and the discarded round) when there was one.

        Only time spent with load counts as waiting (review 7891099996): the polls while other containers run, and
        a discarded round's own time (``after``), so a load that keeps coming back mid-round is bounded too. A clear
        host costs nothing but the ``docker ps``, which is not counted. ROUND_NO 0 is the check before the builds:
        no loadavg is recorded for it.
        """
        pending = self._pending if discarded else None
        self._pending = None
        seen = set(pending["containers"]) if pending else set()
        if pending and self.waited_s >= self.limit_s:
            self._give_up(self.waited_s, sorted(seen))
        started = None
        while True:
            load = self._foreign()
            if not load:
                break
            if started is None:
                started = self.clock()
            seen.update(load)
            spent = self.waited_s + (self.clock() - started)
            if spent >= self.limit_s:
                self._give_up(spent, load)
            print(
                "bench.py: %s round %d waits for other containers: %s"
                % (side, round_no, ", ".join(load)),
                file=sys.stderr,
                flush=True,
            )
            self.sleep(LOAD_POLL_S)
        seconds = 0.0 if started is None else self.clock() - started
        self.waited_s += seconds
        if seen or discarded:
            self.waits.append(
                {
                    "side": side,
                    "round": round_no,
                    "containers": sorted(seen),
                    "seconds": round(
                        seconds + (pending["seconds"] if pending else 0.0), 1
                    ),
                    "discarded": discarded,
                }
            )
        if round_no:
            self.loadavgs.append(
                {"side": side, "round": round_no, "loadavg_1m": self.loadavg()}
            )
        self._round_started = self.clock()

    def after(self, side, round_no):
        """False (the round is to be discarded) when another container ran by the round's end.

        The containers and the round's time are kept for the next ``before(..., discarded=True)``; the time counts
        against the limit at once.
        """
        load = self._foreign()
        if load:
            seconds = self.clock() - self._round_started
            self.waited_s += seconds
            self._pending = {"containers": load, "seconds": seconds}
            print(
                "bench.py: %s round %d discarded, other containers ran: %s"
                % (side, round_no, ", ".join(load)),
                file=sys.stderr,
                flush=True,
            )
        return not load

    def record(self):
        return {
            "wait_limit_min": round(self.limit_s / 60.0, 1),
            "waited_s": round(self.waited_s, 1),
            "waits": self.waits,
            "loadavg": self.loadavgs,
        }


def _loadavg_1m():
    try:
        return round(os.getloadavg()[0], 2)
    except (AttributeError, OSError):
        return None


def migration_head(source):
    """The last of ``REVISIONS`` in SOURCE's backend/app/migration_revisions.py, or None when it cannot be read."""
    import ast

    try:
        tree = ast.parse(
            (source / "backend/app/migration_revisions.py").read_text(encoding="utf-8")
        )
    except (OSError, SyntaxError, ValueError):
        return None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "REVISIONS" for t in node.targets
        ):
            try:
                revisions = ast.literal_eval(node.value)
            except ValueError:
                return None
            return revisions[-1] if revisions else None
    return None


def interleaved_plan(rounds, block=BLOCK_ROUNDS):
    """ABBA blocks of BLOCK rounds until each side has ROUNDS: ``[{"side", "rounds"}, ...]``."""
    left = {"baseline": rounds, "candidate": rounds}
    plan = []
    index = 0
    while any(left.values()):
        side = ABBA[index % len(ABBA)]
        index += 1
        take = min(block, left[side])
        if take:
            plan.append({"side": side, "rounds": take})
            left[side] -= take
    return plan


ORDER_TEXT = {
    "interleaved": "交錯（ABBA，每段 %d 輪）" % BLOCK_ROUNDS,
    "migration": "先後量（新版有 migration，結果可能受量測時段的主機條件影響）",
    "head_unknown": "先後量（讀不到 migration 版本，結果可能受量測時段的主機條件影響）",
}


def order_line(order):
    return (
        "- 量法："
        + ORDER_TEXT[
            "interleaved" if order["mode"] == "interleaved" else order["reason"]
        ]
    )


def load_line(load):
    if not load["waited_s"] and not load["waits"]:
        return "- 負載：沒等過"
    names = sorted({name for wait in load["waits"] for name in wait["containers"]})
    discarded = sum(1 for wait in load["waits"] if wait["discarded"])
    return "- 負載：等過 %.1f 分鐘（容器 %s%s）" % (
        load["waited_s"] / 60.0,
        "、".join(names) or "-",
        "；丟掉重量 %d 輪" % discarded if discarded else "",
    )


# --- regress ---------------------------------------------------------------------------------------------------------


def regress(args, ports=None, runner=None, gate=None):
    """Bench the baseline and the candidate ref on the same test project and DB copy, interleaved; compare them."""
    ports = production_ports() if ports is None else ports
    refusal = project_refusal(args.project)
    for port in (args.web_port, args.api_port):
        refusal = refusal or production_refusal("http://127.0.0.1:%d" % port, ports)
    if refusal:
        print("bench.py: refused: " + refusal, file=sys.stderr)
        raise SystemExit(2)
    gate = gate or LoadGate(args.project, args.load_wait * 60.0)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="regress-", dir=out))
    try:
        summaries, labels, order = _regress_sides(args, work, out, ports, runner, gate)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return _regress_result(args, out, summaries, labels, order, gate.record())


def idle_command(project):
    """tools/perf/idle.py of this checkout run in PROJECT's api container (over stdin: the older ref may lack it)."""
    return "docker exec -i %s-api-1 python - < %s" % (
        project,
        shlex.quote(str(HERE / "idle.py")),
    )


class _Side:
    """One ref of the check: its extracted source, compose env and samples."""

    def __init__(self, name, ref, args, work):
        self.name = name
        self.source = work / name
        self.sha = extract(ref, self.source)
        self.label = (getattr(args, name + "_label") or ref) + "@" + self.sha[:12]
        self.env = dict(
            os.environ,
            STOCK_GIT_HEAD=self.sha,
            STOCK_PERF_TIMING="on",
            # Else a round's last requests may find answers computed ahead, and a slower computation goes unseen (#1794).
            STOCK_HOME_PREWARM="off",
            WEB_PORT=str(args.web_port),
            API_PORT=str(args.api_port),
            STOCK_RELEASE_TAG=REGRESS_TAGS[name],
        )
        self.samples = []
        self.rounds = 0
        self.started_at = None
        self.finished_at = None


def _regress_sides(args, work, out, ports, runner, gate):
    compose = runner or _compose
    requests = load_requests(args.requests)
    pages = load_pages(args.requests)
    if args.only:
        wanted = set(args.only.split(","))
        requests = [item for item in requests if item["name"] in wanted]
        if not requests:
            raise SystemExit("--only matched no request name")
    parallel_page = load_parallel_page(args.requests)
    together = parallel_requests(requests, pages, parallel_page)
    sides = {
        name: _Side(name, getattr(args, name), args, work)
        for name in ("baseline", "candidate")
    }
    heads = {name: migration_head(side.source) for name, side in sides.items()}
    if heads["baseline"] and heads["baseline"] == heads["candidate"]:
        order = {"mode": "interleaved", "reason": None, "block_rounds": BLOCK_ROUNDS,
                 "sequence": interleaved_plan(args.rounds)}  # fmt: skip
    else:
        # An older head's api refuses a newer DB: the candidate's init-db comes after all the baseline's rounds.
        reason = (
            "migration" if heads["baseline"] and heads["candidate"] else "head_unknown"
        )
        order = {"mode": "sequential", "reason": reason, "block_rounds": None,
                 "sequence": [{"side": "baseline", "rounds": args.rounds},
                              {"side": "candidate", "rounds": args.rounds}]}  # fmt: skip
    base_url = "http://127.0.0.1:%d" % args.web_port
    opts = argparse.Namespace(
        cold_command="docker restart %s-api-1 >/dev/null" % args.project,
        idle_command=idle_command(args.project),
        ready_path="/api/health",
        ready_timeout=args.ready_timeout,
        timeout=args.timeout,
    )

    def init_db(side):
        if args.init_db in (side.name, "both"):
            compose(args.project, side.source, side.env, "run", "--rm", "--no-deps",
                    "api", "python", "-m", "worker.cli", "init-db")  # fmt: skip

    def measure(side, count):
        for _ in range(count):
            side.rounds += 1
            discarded = False
            while True:
                gate.before(side.name, side.rounds, discarded)
                samples = measure_visits(
                    base_url, requests, together, side.rounds, "no", ALL_VISITS, opts
                )
                if gate.after(side.name, side.rounds):
                    break
                discarded = True
            side.samples.extend(samples)
            side.finished_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            print("%s round %d/%d done" % (side.name, side.rounds, args.rounds),
                  file=sys.stderr, flush=True)  # fmt: skip

    def up(side):
        if side.started_at is None:
            side.started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        compose(
            args.project, side.source, side.env, "up", "-d", "--no-build", "api", "web"
        )

    # The host is checked before anything is built (review 7891099996): a build and init-db under load are what the
    # wait is for too. Same limit; past it, exit 5 without building.
    gate.before("start", 0)
    if order["mode"] == "interleaved":
        # Both images first, then the copy's migrations (the heads are equal), then the blocks swap the containers.
        for side in sides.values():
            compose(args.project, side.source, side.env, "build", "api", "web")
        for side in sides.values():
            init_db(side)
        current = None
        try:
            for block in order["sequence"]:
                side = sides[block["side"]]
                if side is not current:
                    up(side)
                    current = side
                measure(side, block["rounds"])
        finally:
            if current is not None:
                compose(args.project, current.source, current.env, "stop", "api", "web")
    else:
        for side in sides.values():
            compose(args.project, side.source, side.env, "build", "api", "web")
            init_db(side)
            up(side)
            try:
                measure(side, args.rounds)
            finally:
                compose(args.project, side.source, side.env, "stop", "api", "web")
    summaries = {}
    for name, side in sides.items():
        side_out = out / name
        side_out.mkdir(parents=True, exist_ok=True)
        with (side_out / "samples.jsonl").open("w", encoding="utf-8") as sink:
            for sample in side.samples:
                sink.write(json.dumps(sample, ensure_ascii=False) + "\n")
        # Each side's own span (review 7891099996): sequential, the baseline's ends before the candidate's starts.
        finished_at = side.finished_at
        note = "%s %s; data date %s; order %s" % (
            name,
            side.label,
            args.data_date or "-",
            order["mode"],
        )
        meta = {
            "base_url": base_url, "rounds": args.rounds, "cold_command": opts.cold_command,
            "idle_command": opts.idle_command, "parallel_page": parallel_page,
            "overlap_command": None, "note": note, "started_at": side.started_at,
            "finished_at": finished_at, "requests": requests, "pages": pages,
        }  # fmt: skip
        header = run_header(base_url, args.rounds, opts.cold_command, None,
                            side.started_at, finished_at, note)  # fmt: skip
        if together:
            header.append(parallel_line(parallel_page, opts.idle_command))
        summaries[name], _ = write_run_files(
            side_out, side.samples, requests, pages, meta, header
        )
    return summaries, {name: side.label for name, side in sides.items()}, order


def _regress_result(args, out, summaries, labels, order, load):
    result = compare_summaries(summaries["baseline"], summaries["candidate"])
    body = {
        "format": REGRESS_FORMAT,
        "baseline": labels["baseline"],
        "candidate": labels["candidate"],
        "finished_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "data_date": args.data_date,
        "project": args.project,
        "rounds": args.rounds,
        "order": order,
        "load": load,
        **result,
    }
    name = (args.candidate_label or args.candidate).replace("/", "-")
    return write_regress_files(out, name, body)


def write_regress_files(out, name, body):
    """regress-<name>.json and .md in OUT from BODY (a result of compare_summaries plus the run's fields); the exit."""
    path = Path(out) / ("regress-%s.json" % name)
    path.write_text(
        json.dumps(body, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    # A format-1 file (before #1699) has neither order nor load.
    header = []
    if isinstance(body.get("order"), dict):
        header.append(order_line(body["order"]))
    if isinstance(body.get("load"), dict):
        header.append(load_line(body["load"]))
    md = compare_markdown(body, body["baseline"], body["candidate"], header)
    (Path(out) / ("regress-%s.md" % name)).write_text(md, encoding="utf-8")
    sys.stdout.write(md)
    print("bench.py: wrote %s" % path, file=sys.stderr)
    return COMPARE_EXIT[body["verdict"]]


def _stored_summary(side_dir):
    """A regress side's summary recomputed from its samples.jsonl, with the request list and pages of its summary.json."""
    meta = _read_summary(side_dir / "summary.json")["meta"]
    samples = read_samples(side_dir / "samples.jsonl")
    return {
        "rows": summarize_samples(samples, meta["requests"]),
        "pages": summarize_pages(samples, meta.get("pages") or {}),
    }


def read_samples(path):
    with Path(path).open(encoding="utf-8") as lines:
        return [json.loads(line) for line in lines if line.strip()]


def rejudge(args):
    """Judge a regress directory's stored samples again with today's rule (#1726): no docker, no new samples.

    Reads DIR/baseline and DIR/candidate (samples.jsonl and summary.json) and DIR's regress-<name>.json, keeps that
    file's labels, data date, order and load, and writes regress-<name>.json and .md to --out (default DIR).
    """
    directory = Path(args.dir)
    found = sorted(directory.glob("regress-*.json"))
    if len(found) != 1:
        raise SystemExit(
            "%s: expected one regress-*.json, found %d" % (directory, len(found))
        )
    previous = json.loads(found[0].read_text(encoding="utf-8"))
    result = compare_summaries(
        _stored_summary(directory / "baseline"),
        _stored_summary(directory / "candidate"),
    )
    body = {
        key: value
        for key, value in previous.items()
        if key not in ("verdict", "rule", "pages", "requests")
    }
    body["rejudged_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    body.update(result)
    out = Path(args.out) if args.out else directory
    out.mkdir(parents=True, exist_ok=True)
    return write_regress_files(out, found[0].stem[len("regress-") :], body)


def _verdict_command(command, args):
    """COMMAND's exit code; a failure before a verdict is EXIT_TOOL_FAILED, not Python's 1 (= 退化)."""
    try:
        return command(args)
    except SystemExit as stop:
        if stop.code is None or isinstance(stop.code, int):
            return stop.code or 0  # a refusal's 2
        message = str(stop.code)
    # TypeError / AttributeError: a stored file of the wrong shape (rejudge reads old ones, #1726 review 7905751827),
    # e.g. a regress-*.json that is a list, a null meta or a null total_ms.
    except (
        subprocess.CalledProcessError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
    ) as error:
        message = "%s: %s" % (type(error).__name__, error)
    print(
        "bench.py: %s failed, no verdict (exit %d): %s"
        % (args.command, EXIT_TOOL_FAILED, message),
        file=sys.stderr,
    )
    return EXIT_TOOL_FAILED


COMMANDS = {"compare": compare, "regress": regress, "rejudge": rejudge}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("run", help="serial benchmark against a test project")
    p.add_argument("--base-url", required=True, help="e.g. http://127.0.0.1:18080")
    p.add_argument(
        "--project",
        required=True,
        help="the test compose project (task-<n>) behind --base-url: its own containers are not load",
    )
    p.add_argument("--requests", default=str(DEFAULT_REQUESTS))
    p.add_argument("--only", help="comma-separated request names")
    p.add_argument("--rounds", type=int, default=30)
    p.add_argument("--visits", default=",".join(ALL_VISITS))
    p.add_argument("--overlap", default="no,yes")
    p.add_argument(
        "--cold-command",
        help="shell command before each round's serial visits, and again before its parallel page",
    )
    p.add_argument(
        "--idle-command",
        help="shell command right before the parallel page's requests (tools/perf/idle.py)",
    )
    p.add_argument(
        "--overlap-command", help="shell command run during the overlap rounds"
    )
    p.add_argument(
        "--overlap-stop-command",
        help="shell command after the overlap rounds (e.g. remove the load container)",
    )
    p.add_argument("--overlap-warmup", type=float, default=5.0)
    p.add_argument(
        "--overlap-container",
        help="the container --overlap-command runs, not load in the overlap rounds (default <project>-read-load)",
    )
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
    c = sub.add_parser(
        "compare", help="judge a candidate summary.json against a baseline"
    )
    c.add_argument(
        "--baseline", required=True, help="the previous version's summary.json"
    )
    c.add_argument("--candidate", required=True, help="the new version's summary.json")
    c.add_argument("--baseline-label")
    c.add_argument("--candidate-label")
    c.add_argument("--data-date", help="the DB copy's source_latest_trading_date")
    c.add_argument("--out", help="write the result JSON here (regress-<version>.json)")
    r = sub.add_parser(
        "regress",
        help="pre-deploy check: bench two git refs on a test project, compare",
    )
    r.add_argument(
        "--project",
        required=True,
        help="test compose project (task-<n>), with the DB copy in its volume",
    )
    r.add_argument(
        "--baseline", required=True, help="git ref of the previous version (its tag)"
    )
    r.add_argument("--candidate", required=True, help="git ref of the new version")
    r.add_argument("--baseline-label")
    r.add_argument(
        "--candidate-label",
        help="the version name in regress-<name>.json (default the ref)",
    )
    r.add_argument("--web-port", type=int, required=True)
    r.add_argument("--api-port", type=int, required=True)
    r.add_argument("--requests", default=str(DEFAULT_REQUESTS))
    r.add_argument("--only", help="comma-separated request names")
    r.add_argument("--rounds", type=int, default=30)
    r.add_argument("--ready-timeout", type=float, default=180.0)
    r.add_argument("--timeout", type=float, default=300.0)
    r.add_argument("--data-date", help="the DB copy's source_latest_trading_date")
    r.add_argument(
        "--init-db",
        choices=("candidate", "both", "none"),
        default="candidate",
        help="run init-db on the copy before that side's rounds (default: the candidate's, for its migrations)",
    )
    for parser_ in (p, r):
        parser_.add_argument(
            "--load-wait",
            type=float,
            default=30.0,
            help="minutes to wait in all while other containers run before giving up with exit 5 (0: give up at once)",
        )
    r.add_argument("--out", required=True)
    j = sub.add_parser(
        "rejudge",
        help="judge a regress output directory's stored samples again (no docker)",
    )
    j.add_argument(
        "--dir",
        required=True,
        help="a regress --out: baseline/, candidate/ and one regress-<name>.json",
    )
    j.add_argument(
        "--out", help="write regress-<name>.json and .md here (default --dir)"
    )
    args = parser.parse_args(argv)
    if args.command in ("run", "regress") and args.rounds < 1:
        parser.error("--rounds must be at least 1")
    if args.command in ("run", "regress") and args.load_wait < 0:
        parser.error("--load-wait must not be negative")
    if args.command == "run":
        try:
            run(args)
        except (subprocess.CalledProcessError, OSError) as error:
            # e.g. --cold-command failing: one line like regress's, not a traceback (#1730 review 7906732172)
            print(
                "bench.py: run failed: %s: %s" % (type(error).__name__, error),
                file=sys.stderr,
            )
            sys.exit(1)
    elif args.command in COMMANDS:
        sys.exit(_verdict_command(COMMANDS[args.command], args))
    else:
        summarize(args)


if __name__ == "__main__":
    main()
