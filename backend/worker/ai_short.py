"""The AI short list job: ``python -m worker.cli ai-short`` (Issue #1231, docs/spec/ai_short.md).

Each trading day at 08:21 Taipei, serve runs ``ai-short --trigger scheduler`` at
the same time as ``premarket-ai`` and ``ai-list`` (the hold list); none waits
for another.  It makes the input of the day from the short pool with nothing
after 08:15 (``worker.ai_short_input``), calls ``claude -p`` once with
``ai_short_v1`` (sonnet), checks the answer and adds the day's rows with
``list_kind=short`` (``worker.ai_short_reading``).  Only made and stored here;
the page and the message read it from #1232 on.

The run is ``worker.ai_list``'s (#1145) with its own names: the window 08:21 to
08:45 for a scheduled run (``skipped reason=too_late`` outside it), once a day
(``already_done``; a failed or rejected run is read again under the next
``sequence``), 12 minutes, no call with less than the CLI's 300 seconds left,
the skips ``non_trading_day``, ``maintenance`` (at the start and right before
writing), ``low_memory`` and ``already_running``, and ``--dry-run``/``--dump``.
A day without a short pool evening run is ``failed reason=no_short_pool`` with
no call.

The record is the day's log ``<logs>/ai-short-YYYYMMDD.log`` (the lines of
``ai-list``'s, kept 90 days); exit 0 for done and skipped, 1 for failed and
rejected.  The ``--- input`` line and the ``--- champion`` and ``--- result``
lines carry ``free_mb=``, the container's available memory before and after
the call (``unknown`` when it cannot be read; #1223 Q8).  The lock
``<data>/locks/ai_short.lock`` is no other job's.

Only the standard library at the top: serve imports the log reading here.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import date, datetime
from pathlib import Path

from . import agent_provider as agent
from . import ai_list, job
from .ai_list import DONE, FAILED, SKIPPED, outcome_line
from .premarket_ai import _utc_naive

LOCK = "ai_short"
LOG_PREFIX = "ai-short"
JOB_NAME = "ai-short"
RUN_TIME = ai_list.RUN_TIME
WINDOW_END = ai_list.WINDOW_END
TIME_LIMIT_MINUTES = ai_list.TIME_LIMIT_MINUTES
LOG_RETENTION_DAYS = ai_list.LOG_RETENTION_DAYS
MIN_FREE_MEMORY_GB = ai_list.MIN_FREE_MEMORY_GB
DONE_RESULTS = ai_list.DONE_RESULTS
RESULT_LINE = re.compile(r"^--- result status=(\S+)(?: reason=(\S+))?")
NO_SHORT_POOL = "no_short_pool"

in_run_window = ai_list.in_run_window
add_arguments = ai_list.add_arguments
argument_problem = ai_list.argument_problem


def log_path(log_dir: Path, day: date) -> Path:
    return log_dir / f"{LOG_PREFIX}-{day:%Y%m%d}.log"


def day_results(log_dir: Path, day: date) -> list[str]:
    """The day's ``--- result`` lines as ``status`` or ``skipped reason=<reason>``."""

    try:
        text = log_path(log_dir, day).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    results = []
    for line in text.splitlines():
        match = RESULT_LINE.match(line)
        if match:
            status, reason = match.groups()
            results.append(f"{status} reason={reason}" if status == SKIPPED else status)
    return results


def day_done(log_dir: Path, day: date) -> bool:
    return any(result in DONE_RESULTS for result in day_results(log_dir, day))


class _Run(ai_list._Run):
    """``ai_list._Run`` under the short list's lock, log, input and version."""

    def __init__(self, args: argparse.Namespace, **kwargs) -> None:
        super().__init__(args, **kwargs)
        self.path = log_path(self.log_dir, self.today)

    def run(self) -> int:
        if not self.args.dry_run:
            self.log_dir.mkdir(parents=True, exist_ok=True)
        started = datetime.now(job.TAIPEI)
        self.started_at = _utc_naive(started)
        self.deadline = self.clock() + TIME_LIMIT_MINUTES * 60
        lock = job.FileLock(job.lock_path(self.data_dir, LOCK))
        locked = True if self.args.dry_run else lock.acquire()
        try:
            self.log(
                f"===== {started.isoformat()} start job={JOB_NAME}"
                f" trigger={self.args.trigger} date={self.today.isoformat()}"
                f" dry_run={self.args.dry_run}"
            )
            try:
                code, result = self._run(locked)
            except Exception as exc:  # logged as the day's failure
                code, result = (
                    1,
                    f"status={FAILED} reason=error:{type(exc).__name__} detail={exc}",
                )
            self.log(f"--- result {result}")
            finished = datetime.now(job.TAIPEI)
            self.log(
                f"===== {finished.isoformat()} end exit={code}"
                f" seconds={round((finished - started).total_seconds())}"
            )
        finally:
            if locked and not self.args.dry_run:
                lock.release()
            if not self.args.dry_run:
                self._remove_old_logs()
        print(
            f"{JOB_NAME} {result} exit={code} log={self.path}",
            file=self.out,
            flush=True,
        )
        return code

    def _run(self, locked: bool) -> tuple[int, str]:
        if not locked:
            return 0, f"status={SKIPPED} reason=already_running"
        if not self.args.dry_run and job.maintenance_state(self.data_dir):
            return 0, f"status={SKIPPED} reason=maintenance"
        free_mb = job.free_memory_mb()
        # The container's MemAvailable before the call (#1223 Q8, AC-4): the
        # three 08:21 jobs run in the same container.
        self.free_before = free_mb
        if free_mb is not None and free_mb < self.args.min_free_memory_gb * 1024:
            return 0, f"status={SKIPPED} reason=low_memory free_mb={free_mb}"
        skip, list_date = self._skip()
        if skip:
            return 0, skip
        if self.args.claude_cli:
            os.environ["STOCK_CLAUDE_CLI"] = self.args.claude_cli
        from app.models import IngestionRun

        from . import ai_short_input, ai_short_reading
        from .ai_list import _session
        from .news_llm import preflight, run_claude_cli

        with _session() as db:
            stored = ai_short_reading.done_reading(db, self.today)
            if stored is not None:
                return 0, (
                    f"status={SKIPPED} reason=already_done"
                    f" session_date={self.today.isoformat()} reading_id={stored.id}"
                )
            snapshot = ai_short_input.build(
                db, self.today, list_date, _utc_naive(self.moment)
            )
            self._log_input(snapshot)
            command, problem = preflight()
            capture = None if self.args.dry_run else ai_short_reading.AiShortCapture()
            db.rollback()
            if snapshot.pool_phase == ai_short_input.NO_POOL:
                outcome = ai_short_reading.failed(
                    NO_SHORT_POOL,
                    f"no short pool evening run on {snapshot.list_date.isoformat()}",
                )
            elif problem:
                outcome = ai_short_reading.failed(problem.split(":", 1)[0], problem)
            else:
                outcome = ai_short_reading.read(
                    snapshot,
                    command,
                    self.runner or run_claude_cli,
                    deadline=self.deadline,
                    clock=self.clock,
                    capture=capture,
                )
            line = outcome_line(outcome, snapshot)
            if outcome.status == DONE:
                over = outcome.checks.get("theme_over_limit") or []
                line += f" theme_over_limit={len(over)}"
            # And after it, whatever its outcome (AC-4).
            line += f" free_mb={_free_text(job.free_memory_mb())}"
            self.log(f"--- {outcome.role} {line}")
            if self.args.dry_run:
                self._log_picks(outcome)
                self._dump(snapshot, outcome)
            else:
                if job.maintenance_state(self.data_dir):
                    db.rollback()
                    return 0, f"status={SKIPPED} reason=maintenance after_calls=yes"
                run = IngestionRun(
                    run_type=ai_short_reading.RUN_TYPE,
                    source=f"{agent.PROVIDER}_cli",
                    run_date=self.today,
                    status="running",
                    started_at=self.started_at,
                    data_as_of=snapshot.cutoff_at.isoformat(),
                    metadata_json={},
                )
                db.add(run)
                db.flush()
                if capture is not None:
                    capture.store_rows(db, run)
                reading = ai_short_reading.store(
                    db,
                    snapshot,
                    outcome,
                    trigger=self.args.trigger,
                    ingestion_run_id=run.id,
                )
                self.log(
                    f"--- stored reading_id={reading.id} sequence={reading.sequence}"
                    f" list_kind={reading.list_kind} input_hash={reading.input_hash}"
                )
                self._log_picks(outcome)
                run.status = "success" if outcome.status == DONE else "failed"
                run.records = 1
                run.error = outcome.error if outcome.status != DONE else None
                run.metadata_json = {
                    "reading": {
                        "prompt_version": outcome.prompt_version,
                        "list_kind": reading.list_kind,
                        "status": outcome.status,
                        "reason": outcome.reason,
                        "attempts": len(outcome.attempts),
                        "duration_ms": outcome.duration_ms,
                        "usage": outcome.usage,
                        "model": outcome.llm_model,
                        "picks_passed": outcome.checks.get("picks_passed"),
                    }
                }
                run.finished_at = _utc_naive(datetime.now(job.TAIPEI))
                db.commit()
        return (0 if outcome.status == DONE else 1), line

    def _log_input(self, snapshot) -> None:
        payload = snapshot.payload
        missing = sum(
            1
            for item in payload["candidates"]
            if (item.get("level_facts") or {}).get("status") == "missing"
        )
        self.log(
            f"--- input session_date={payload['session_date']}"
            f" list_date={payload['list_date']} pool_phase={snapshot.pool_phase}"
            f" stocks={len(payload['candidates'])}"
            f" market_news={len(payload['market_news'])}"
            f" level_facts_missing={missing}"
            f" heat={payload['heat_lists']['theme_heat']['status']}"
            f" horizon_end={payload['horizon']['end']}"
            f" free_mb={_free_text(self.free_before)}"
            f" input_chars={len(json.dumps(payload, ensure_ascii=False))}"
            f" input_hash={snapshot.hash}"
        )

    def _remove_old_logs(self) -> None:
        cutoff = time.time() - LOG_RETENTION_DAYS * 86400
        for path in self.log_dir.glob(f"{LOG_PREFIX}-*.log"):
            try:
                if path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink()
            except OSError:
                pass


def _free_text(free_mb: int | None) -> str:
    return "unknown" if free_mb is None else str(free_mb)


def run(args: argparse.Namespace) -> int:
    """``worker.cli ai-short``."""

    problem = job.platform_problem("worker.ai_short")
    if problem and not args.dry_run:
        print(problem, file=sys.stderr)
        return job.PLATFORM_EXIT
    return _Run(args).run()
