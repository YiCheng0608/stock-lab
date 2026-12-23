"""The AI list job: ``python -m worker.cli ai-list`` (Issue #1145, docs/spec/ai_list.md).

Each trading day at 08:21 Taipei, serve runs ``ai-list --trigger scheduler`` at the
same time as ``premarket-ai`` (neither waits for the other): it makes the input
of the day with nothing after 08:15 (``worker.ai_list_input``), calls ``claude
-p`` once with ``ai_list_reading.PROMPT_VERSION`` (sonnet), checks the answer and
adds the day's rows (``worker.ai_list_reading``).  The version is the hold list
``ai_hold_v1`` (#1230) since the day it was deployed; ``ai_list_v1`` (#1145) ran
before.  Only made and stored here; ``app.ai_list.view`` reads it for the page
and the message.

- **When**: 08:21 to 08:45 for a scheduled run (``in_run_window``);
  outside it ``skipped reason=too_late``.  Serve catches a missed start up inside
  the window (``day_done``).
- **Once a day**: a run that finds the day's ``done`` row makes no call
  (``skipped reason=already_done``); after a ``failed`` or ``rejected`` row it
  reads again and adds the next ``sequence``.  A row is never changed.
- **Limit**: 12 minutes (``TIME_LIMIT_MINUTES``); no call starts with less than
  the CLI's 300 seconds left.  Serve's backstop adds 5 minutes.
- **Challengers**: after the champion's rows are committed (or its
  ``already_done``), each of ``ai_list_reading.CHALLENGER_VERSIONS`` in turn reads
  the champion's input with more, under the same deadline, once a day as the
  champion, and adds its own run, raw and ``role=challenger`` row: ``ai_hold_v2``
  (#1619) with valuation, securities lending and day trading
  (``ai_list_input.with_activity``), then ``ai_hold_v3`` (#1741) with those and the
  quarterly statements (``ai_list_input.with_statements``).  They are logged as
  ``--- challenger`` lines only: whatever one does, the ``--- result`` line and the
  exit are the champion's and the next one still runs; an error is caught and
  logged.
- **Quant plus AI review** (#1686, ``worker.quant_review``): after the
  challengers, under the same deadline, the champion's version reads the
  champion's input with only the first ten tier-5 names of T's stored evening
  pool as its candidates and adds a ``role=quant_review`` row; never shown nor
  pushed, logged as ``--- quant_review`` lines only, as the challenger.
- **Late challengers** (#1792, ``LATE_CHALLENGER_VERSIONS``): last, by the
  challengers' rules, ``ai_hold_v4``: v3's input with the ADRs
  (``ai_list_input.with_adr``).  No candidate with an ADR, or none with usable data:
  ``skipped reason=no_adr_candidate``／``no_adr_data``, no call and no row.
- **Skips**: a closed day ``non_trading_day``; maintenance mode ``maintenance``
  (read at the start and again right before writing); less free memory than
  ``--min-free-memory-gb`` ``low_memory``; the lock busy ``already_running``.

The record is the day's log ``<logs>/ai-list-YYYYMMDD.log``: ``===== start``,
``--- `` lines of the input and the reading, one ``--- result status=…`` line and
``===== end exit=N``; kept 90 days.  Exit 0 for done and skipped, 1 for failed
and rejected.  The lock ``<data>/locks/ai_list.lock`` is no other job's.
``--dry-run`` makes the input and calls the CLI as a run would, then prints the
result and writes nothing (no row, no raw, no log); ``--dump DIR`` also writes
the input and the answer there.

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
from typing import Callable

from . import agent_provider as agent
from . import job, notify

# premarket-ai's clock (--now, else now; another --date at its 08:21) and token
# words: the same 08:21 run.
from .premarket_ai import _clock, _tokens, _utc_naive

LOCK = "ai_list"
LOG_PREFIX = "ai-list"
RUN_TIME = (8, 21)
WINDOW_END = (8, 45)
TIME_LIMIT_MINUTES = 12.0
LOG_RETENTION_DAYS = 90
MIN_FREE_MEMORY_GB = 1.0
DONE = "done"
FAILED = "failed"
SKIPPED = "skipped"
# ai_list_reading's roles, here as serve imports this module (standard library only).
CHAMPION = "champion"
CHALLENGER = "challenger"
DONE_RESULTS = (
    DONE,
    "skipped reason=already_done",
    "skipped reason=non_trading_day",
)
RESULT_LINE = re.compile(r"^--- result status=(\S+)(?: reason=(\S+))?")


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


def in_run_window(moment: datetime) -> bool:
    """Between RUN_TIME and WINDOW_END Taipei: when a scheduled run reads."""

    return RUN_TIME <= (moment.hour, moment.minute) < WINDOW_END


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="組輸入並真的呼叫一次 LLM CLI、核對，只印出結果，不寫 DB、raw 與日誌",
    )
    parser.add_argument("--dump", help="只給 --dry-run：把輸入與 AI 回應寫進這個目錄")
    parser.add_argument(
        "--date", help="判讀的台北交易日 YYYY-MM-DD（預設 --now 的台北日）"
    )
    parser.add_argument(
        "--now",
        help="時間注入（serve 的 --now）：ISO 8601，沒有時區時為台北時間；預設現在",
    )
    parser.add_argument(
        "--trigger",
        choices=job.TRIGGERS,
        default="manual",
        help=(
            "scheduler 只在台北 08:21～08:45 判讀，其他時刻記 skipped reason=too_late"
            "（預設 manual）"
        ),
    )
    parser.add_argument("--log-dir", help="日誌目錄；預設 <資料目錄>/logs")
    parser.add_argument(
        "--min-free-memory-gb",
        type=float,
        default=MIN_FREE_MEMORY_GB,
        help=f"可用記憶體低於此值就記 skipped reason=low_memory（預設 {MIN_FREE_MEMORY_GB:g}）",
    )
    agent.add_cli_argument(parser)


def argument_problem(args: argparse.Namespace) -> str | None:
    if args.date:
        try:
            date.fromisoformat(args.date)
        except ValueError:
            return f"--date must be YYYY-MM-DD, got {args.date!r}"
    if args.now:
        try:
            datetime.fromisoformat(args.now)
        except ValueError:
            return f"--now must be an ISO 8601 time, got {args.now!r}"
    if args.dump and not args.dry_run:
        return "--dump applies only with --dry-run"
    if not 0 <= args.min_free_memory_gb <= 1024:
        return "--min-free-memory-gb must be between 0 and 1024"
    return None


def _session():
    from app.db import SessionLocal

    return SessionLocal()


def outcome_line(outcome, snapshot) -> str:
    """``status=… reason=…`` and the reading's numbers, for the log."""

    parts = [f"status={outcome.status}"]
    if outcome.reason:
        parts.append(f"reason={outcome.reason}")
    parts += [
        f"session_date={snapshot.session_date.isoformat()}",
        f"list_date={snapshot.list_date.isoformat()}",
        f"pool_phase={snapshot.pool_phase}",
        f"stocks={len(snapshot.stocks)}",
        f"prompt_version={outcome.prompt_version}",
        f"model={outcome.llm_model or 'none'}",
        f"attempts={len(outcome.attempts)}",
        f"seconds={round(outcome.duration_ms / 1000)}",
        _tokens(outcome.usage),
    ]
    if outcome.output is not None and outcome.status == DONE:
        parts.append(f"stance={outcome.output['market']['stance']}")
        parts.append(f"picks={len(outcome.output['picks'])}")
        parts.append(f"levels_passed={outcome.checks.get('picks_passed', 0)}")
    if outcome.error and outcome.status != DONE:
        parts.append(f"detail={json.dumps(outcome.error[:200], ensure_ascii=False)}")
    return " ".join(parts)


def challenger_input_line(snapshot, base, version: str) -> str:
    """A challenger's ``--- challenger input`` line: its version, its hash, the
    champion input's it was made from, each table's latest session per exchange
    and, with the quarterly statements (#1741), the stocks by quarter and those
    each of its gap items names."""

    lists = snapshot.payload.get("activity_lists", {})
    dates = " ".join(
        f"{table}="
        + ",".join(
            f"{exchange}:{entry['date'] or 'none'}"
            for exchange, entry in sorted(lists[table].items())
        )
        for table in sorted(lists)
    )
    gaps = sum(1 for gap in snapshot.payload["input_gaps"] if "exchange" in gap)
    statements = ""
    quarters = snapshot.payload.get("statement_quarters")
    if quarters is not None:
        lacking = {"quarterly_statements": 0, "roe": 0, "cash_flow": 0}
        for gap in snapshot.payload["input_gaps"]:
            if gap["item"] in lacking:
                lacking[gap["item"]] += len(gap["symbols"])
        statements = (
            " statements="
            + (",".join(f"{key}:{count}" for key, count in quarters.items()) or "none")
            + " statement_gaps="
            + ",".join(f"{key}:{count}" for key, count in lacking.items())
        )
    adrs = [item["adr"] for item in snapshot.payload["candidates"] if "adr" in item]
    if adrs:  # each ADR's latest session, or why it has none (#1792)
        statements += " adr=" + ",".join(
            f"{facts['symbol']}:{facts.get('us_date') or facts['status']}"
            for facts in adrs
        )
    return (
        f"--- {CHALLENGER} input prompt_version={version}"
        f" session_date={snapshot.session_date.isoformat()}"
        f" list_date={snapshot.list_date.isoformat()} {dates} activity_gaps={gaps}"
        f"{statements}"
        f" base_input_hash={base.hash} input_hash={snapshot.hash}"
    )


class _Run:
    def __init__(
        self,
        args: argparse.Namespace,
        runner: Callable | None = None,
        out=None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.args = args
        self.moment = _clock(args)
        self.today = date.fromisoformat(args.date) if args.date else self.moment.date()
        self.data_dir = job.resolve_data_dir(None)
        self.log_dir = Path(os.path.abspath(args.log_dir or self.data_dir / "logs"))
        self.runner = runner
        self.out = out or sys.stdout
        self.clock = clock
        self.path = log_path(self.log_dir, self.today)
        self._made_again = None

    def log(self, text: str) -> None:
        if self.args.dry_run:
            print(text, file=self.out)
            return
        with open(self.path, "a", encoding="utf-8", newline="") as log:
            log.write(text + "\n")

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
                f"===== {started.isoformat()} start job=ai-list"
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
            f"ai-list {result} exit={code} log={self.path}", file=self.out, flush=True
        )
        return code

    def _skip(self) -> tuple[str | None, date | None]:
        with _session() as db:
            if not notify.is_trading_day(db, self.today):
                return f"status={SKIPPED} reason=non_trading_day", None
            if self.args.trigger == "scheduler" and not in_run_window(self.moment):
                return (
                    f"status={SKIPPED} reason=too_late at={self.moment.strftime('%H:%M')}",
                    None,
                )
            return None, notify.previous_session(db, self.today)

    def _run(self, locked: bool) -> tuple[int, str]:
        if not locked:
            return 0, f"status={SKIPPED} reason=already_running"
        if not self.args.dry_run and job.maintenance_state(self.data_dir):
            return 0, f"status={SKIPPED} reason=maintenance"
        free_mb = job.free_memory_mb()
        if free_mb is not None and free_mb < self.args.min_free_memory_gb * 1024:
            return 0, f"status={SKIPPED} reason=low_memory free_mb={free_mb}"
        skip, list_date = self._skip()
        if skip:
            return 0, skip
        if self.args.llm_cli:
            os.environ[agent.cli_env()] = self.args.llm_cli
        from . import ai_list_reading
        from .news_llm import preflight

        with _session() as db:
            stored = ai_list_reading.done_reading(db, self.today)
            base = None
            if stored is not None:
                code, line = (
                    0,
                    (
                        f"status={SKIPPED} reason=already_done"
                        f" session_date={self.today.isoformat()} reading_id={stored.id}"
                    ),
                )
            else:
                profile = ai_list_reading.PROFILES[ai_list_reading.PROMPT_VERSION]
                base = self._build(db, list_date, profile)
                self._log_input(base)
                command, problem = preflight()
                db.rollback()
                outcome = self._read(base, profile.version, CHAMPION, command, problem)
                line = outcome_line(outcome, base)
                self.log(f"--- {outcome.role} {line}")
                if not self.args.dry_run and job.maintenance_state(self.data_dir):
                    db.rollback()
                    return 0, f"status={SKIPPED} reason=maintenance after_calls=yes"
                self._keep(db, base, outcome)
                code = 0 if outcome.status == DONE else 1
            # After the champion's rows are committed: nothing here changes them,
            # the exit or the result line (#1619 AC-2, #1686 AC-2).
            self._challengers(db, list_date, base, stored)
            self._quant_review(db, list_date, base)
            self._late_challengers(db, list_date, base, stored)
        return code, line

    def _reading(self):
        """The reading module of this job's list (worker.ai_short overrides it)."""

        from . import ai_list_reading

        return ai_list_reading

    def _new_capture(self):
        from . import ai_list_reading

        return ai_list_reading.AiListCapture()

    def _outcome_line(self, outcome, snapshot) -> str:
        return outcome_line(outcome, snapshot)

    def _stored_line(self, reading) -> str:
        return (
            f"stored reading_id={reading.id} sequence={reading.sequence}"
            f" input_hash={reading.input_hash}"
        )

    def _no_call(self, snapshot) -> tuple[str, str] | None:
        """(reason, error) of an input no call is made on (the short list's)."""

        return None

    def _build(self, db, list_date, profile):
        from . import ai_list_input

        return ai_list_input.build(
            db,
            self.today,
            list_date,
            _utc_naive(self.moment),
            fact_version=profile.fact_version,
            hold_inputs=profile.hold_inputs,
        )

    def _read(self, snapshot, version, role, command, problem, no_call=None):
        """VERSION's outcome under ROLE: no call when the CLI preflight failed.  No
        database write until the call is over (as premarket-ai, #1051 review
        7194545794): the raw files are written as they come, their rows with the
        reading."""

        from . import ai_list_reading
        from .news_llm import run_claude_cli
        from .premarket_reading import Outcome

        self.capture = None if self.args.dry_run else self._new_capture()
        if no_call is not None or problem:
            reason, error = no_call or (problem.split(":", 1)[0], problem)
            return Outcome(
                role=role,
                prompt_version=version,
                prompt_sha256=ai_list_reading._sha256(
                    ai_list_reading.prompt_text(version)
                ),
                status=FAILED,
                reason=reason,
                error=error,
                output=None,
                checks={},
            )
        return self._reading().read(
            snapshot,
            command,
            self.runner or run_claude_cli,
            version=version,
            role=role,
            deadline=self.deadline,
            clock=self.clock,
            capture=self.capture,
        )

    def _keep(self, db, snapshot, outcome) -> None:
        """Print a dry run's outcome; else add its run, raw and rows and commit."""

        from app.models import IngestionRun

        module = self._reading()
        if self.args.dry_run:
            self._log_picks(outcome)
            self._dump(snapshot, outcome)
            return
        run = IngestionRun(
            run_type=module.RUN_TYPE,
            source=f"{agent.PROVIDER}_cli",
            run_date=self.today,
            status="running",
            started_at=self.started_at,
            data_as_of=snapshot.cutoff_at.isoformat(),
            metadata_json={},
        )
        db.add(run)
        db.flush()
        self.capture.store_rows(db, run)
        reading = module.store(
            db,
            snapshot,
            outcome,
            trigger=self.args.trigger,
            ingestion_run_id=run.id,
        )
        prefix = "" if outcome.role == CHAMPION else f"{outcome.role} "
        # Two versions share the challenger's role: its line says which one.
        suffix = (
            f" prompt_version={outcome.prompt_version}"
            if outcome.role == CHALLENGER
            else ""
        )
        self.log(f"--- {prefix}{self._stored_line(reading)}{suffix}")
        self._log_picks(outcome)
        run.status = "success" if outcome.status == DONE else "failed"
        run.records = 1
        run.error = outcome.error if outcome.status != DONE else None
        run.metadata_json = {
            "reading": {
                "prompt_version": outcome.prompt_version,
                "role": outcome.role,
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

    def _base_again(self, db, list_date):
        """The champion's input made again when it was done earlier: once a run, for
        the challengers and the review."""

        from . import ai_list_reading

        if self._made_again is None:
            profile = ai_list_reading.PROFILES[self._reading().PROMPT_VERSION]
            self._made_again = self._build(db, list_date, profile)
        return self._made_again

    def _challengers(self, db, list_date, base, champion) -> None:
        """Each challenger version in turn, each on its own (#1741): one's outcome
        or error does not keep the next from running."""

        for version in self._reading().CHALLENGER_VERSIONS:
            self._challenger(db, list_date, base, champion, version)

    def _late_challengers(self, db, list_date, base, champion) -> None:
        """The challengers after the review (#1792), by the same rules."""

        for version in self._reading().LATE_CHALLENGER_VERSIONS:
            self._challenger(db, list_date, base, champion, version)

    def _challenger(self, db, list_date, base, champion, version) -> None:
        """The challenger VERSION (#1619) on BASE, the champion's input of this run,
        with what its profile adds.  When the champion was done earlier (CHAMPION,
        its row) the input is made again and must be the one it read
        (``input_hash``): a later moment can pick another pool round, so a different
        one is ``skipped reason=input_changed`` with no call and no row.
        Its outcome is logged as ``--- challenger`` lines only; any error is caught
        here."""

        from . import ai_list_input, ai_list_reading
        from .news_llm import preflight

        try:
            stored = ai_list_reading.done_reading(db, self.today, version, CHALLENGER)
            if stored is not None:
                self.log(
                    f"--- {CHALLENGER} status={SKIPPED} reason=already_done"
                    f" prompt_version={version} reading_id={stored.id}"
                )
                return
            if base is None:
                base = self._base_again(db, list_date)
                if base.hash != champion.input_hash:
                    db.rollback()
                    self.log(
                        f"--- {CHALLENGER} status={SKIPPED} reason=input_changed"
                        f" prompt_version={version}"
                        f" champion_input_hash={champion.input_hash[:12]}"
                        f" input_hash={base.hash[:12]}"
                    )
                    return
            profile = ai_list_reading.PROFILES[version]
            snapshot = base
            if profile.activity_inputs:
                snapshot = ai_list_input.with_activity(db, snapshot)
            if profile.statement_inputs:
                short = profile.list_kind == ai_list_reading.SHORT
                snapshot = ai_list_input.with_statements(
                    db, snapshot, "短線池" if short else "候選池"
                )
            if profile.adr_inputs:
                snapshot = ai_list_input.with_adr(db, snapshot)
            self.log(challenger_input_line(snapshot, base, version))
            skip = ai_list_input.adr_no_call(snapshot) if profile.adr_inputs else None
            if skip:
                db.rollback()
                self.log(
                    f"--- {CHALLENGER} status={SKIPPED} reason={skip}"
                    f" prompt_version={version}"
                )
                return
            command, problem = preflight()
            db.rollback()
            outcome = self._read(
                snapshot,
                version,
                CHALLENGER,
                command,
                problem,
                no_call=self._no_call(snapshot),
            )
            self.log(f"--- {CHALLENGER} {self._outcome_line(outcome, snapshot)}")
            if not self.args.dry_run and job.maintenance_state(self.data_dir):
                db.rollback()
                self.log(
                    f"--- {CHALLENGER} not_stored reason=maintenance"
                    f" prompt_version={version}"
                )
                return
            self._keep(db, snapshot, outcome)
        except Exception as exc:  # the champion's outcome stands
            db.rollback()
            self.log(
                f"--- {CHALLENGER} status={FAILED} reason=error:{type(exc).__name__}"
                f" prompt_version={version}"
                f" detail={json.dumps(str(exc)[:200], ensure_ascii=False)}"
            )

    def _quant_review(self, db, list_date, base) -> None:
        """The quant plus AI review (#1686) after the challengers, under the same
        deadline: the champion's version on the champion's input BASE (made again
        when the champion was done earlier) with only the first ten of the pure
        quant order as its candidates (``worker.quant_review``).  Logged as
        ``--- quant_review`` lines only; any error is caught here."""

        from . import quant_review

        if not quant_review.ENABLED:
            return
        role = quant_review.ROLE
        try:
            from . import ai_list_reading
            from .news_llm import preflight

            version = self._reading().PROMPT_VERSION
            profile = ai_list_reading.PROFILES[version]
            stored = quant_review.done_reading(db, self.today, version)
            if stored is not None:
                self.log(
                    f"--- {role} status={SKIPPED} reason=already_done"
                    f" prompt_version={version} reading_id={stored.id}"
                )
                return
            if base is None:
                base = self._base_again(db, list_date)
            chosen = quant_review.selection(db, profile.list_kind, list_date)
            snapshot, no_call = quant_review.review_input(base, chosen)
            self.log(quant_review.input_line(snapshot, chosen, base))
            command, problem = preflight()
            db.rollback()
            outcome = self._read(
                snapshot, version, role, command, problem, no_call=no_call
            )
            quant_review.settle(outcome, snapshot.session_date)
            outcome.checks = {
                **outcome.checks,
                role: quant_review.record(chosen, base),
            }
            self.log(f"--- {role} {self._outcome_line(outcome, snapshot)}")
            if not self.args.dry_run and job.maintenance_state(self.data_dir):
                db.rollback()
                self.log(f"--- {role} not_stored reason=maintenance")
                return
            self._keep(db, snapshot, outcome)
        except Exception as exc:  # the champion's outcome stands
            db.rollback()
            self.log(
                f"--- {role} status={FAILED} reason=error:{type(exc).__name__}"
                f" detail={json.dumps(str(exc)[:200], ensure_ascii=False)}"
            )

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
            f" rule_list={payload['pool']['today_list_count']}"
            f" market_news={len(payload['market_news'])}"
            f" level_facts_missing={missing}"
            f" input_hash={snapshot.hash}"
        )

    def _log_picks(self, outcome) -> None:
        if outcome.status != DONE or outcome.output is None:
            return
        for pick in sorted(outcome.output["picks"], key=lambda item: item["rank"]):
            result = outcome.checks["picks"][pick["symbol"]]
            problems = ",".join(sorted({p["check"] for p in result["problems"]}))
            self.log(
                f"--- pick rank={pick['rank']} symbol={pick['symbol']}"
                f" setup={pick['method']['setup']}"
                f" basis={','.join(pick['method']['basis'])}"
                f" confidence={pick['method']['confidence']}"
                f" levels={result['status']} risk_reward={result['risk_reward']}"
                + (f" problems={problems}" if problems else "")
            )

    def _dump(self, snapshot, outcome) -> None:
        if not self.args.dump:
            return
        folder = Path(self.args.dump)
        folder.mkdir(parents=True, exist_ok=True)
        name = "input.json"
        if outcome.role == CHALLENGER:  # more than one version (#1741)
            name = f"input-{outcome.role}-{outcome.prompt_version}.json"
        elif outcome.role != CHAMPION:
            name = f"input-{outcome.role}.json"
        (folder / name).write_text(
            json.dumps(snapshot.payload, ensure_ascii=False, indent=1), encoding="utf-8"
        )
        (folder / f"{outcome.role}-{outcome.prompt_version}.json").write_text(
            json.dumps(
                {
                    "status": outcome.status,
                    "reason": outcome.reason,
                    "error": outcome.error,
                    "llm_model": outcome.llm_model,
                    "attempts": outcome.attempts,
                    "duration_ms": outcome.duration_ms,
                    "usage": outcome.usage,
                    "checks": outcome.checks,
                    "output": outcome.output,
                },
                ensure_ascii=False,
                indent=1,
            ),
            encoding="utf-8",
        )

    def _remove_old_logs(self) -> None:
        cutoff = time.time() - LOG_RETENTION_DAYS * 86400
        for path in self.log_dir.glob(f"{LOG_PREFIX}-*.log"):
            try:
                if path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink()
            except OSError:
                pass


def run(args: argparse.Namespace) -> int:
    """``worker.cli ai-list``."""

    problem = job.platform_problem("worker.ai_list")
    if problem and not args.dry_run:
        print(problem, file=sys.stderr)
        return job.PLATFORM_EXIT
    return _Run(args).run()
