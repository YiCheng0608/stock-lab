"""collect's valuation, securities lending and day trade step (Issue #1616).

After a snapshot collect (the day's own, not catchup or backfill) is committed,
six official tables go into the production database, the same tables the research
backfills write (``valuation_daily``, ``securities_lending_daily``,
``day_trade_daily``):

- ``twse-pb`` / ``tpex-pb``: TWSE ``BWIBBU_d``, TPEx ``peQryDate`` (本益比、殖利率、
  股價淨值比).  The website endpoints, not the OpenAPI ``BWIBBU_ALL`` /
  ``tpex_mainboard_peratio_analysis``: the TWSE OpenAPI blanks a 0.00 yield and
  neither has 財報年/季 nor a date parameter (#1616 AC-2 7834423385).
- ``twse-sbl`` / ``tpex-sbl``: TWSE ``TWT93U``, TPEx ``margin/sbl`` (借券賣出).
- ``twse-daytrade`` / ``tpex-daytrade``: TWSE ``TWTB4U``, TPEx ``intraday/stat``
  (當日沖銷交易).

Requests, parsers and writers are the backfills' own (``worker.valuation_backfill``,
``worker.sbl_daytrade_backfill``); so are the rows' ``source`` and the rules: a code
the table does not list has no row, ``-`` and blank are NULL, 0 stays 0, a row goes
only to an instrument with a bar that day.

Which sessions (``Step.refetch``: asked on every collect, T first; ``Step.retry``:
earlier sessions asked only while their run is not a success), the sessions being
the days with a bar of the exchange up to the collect day:

- valuation: T, and T-1 again while it has no success (the exchanges do not revise
  it).
- lending: T and T-1.  TWT93U is updated at about 20:30 and 22:30; the 21:30 collect
  reads the first update of T, the next day's collect the second one as T-1.
- day trades: T, T-1 and T-2: the exchanges revise a day until T+2.

Each feed and session is one ``ingestion_runs`` row (``RUN_TYPE``, request key
``valuation_sbl_collect:<feed>:<date>``) that keeps every attempt: its time, URL,
outcome and raw payload.  A refetch that differs updates the rows in place (the
unique key is instrument, date and source, never a second row), row by row: a row
whose values changed points to the new capture and each changed value is listed
(``value_revision_rows``, with the codes added or removed); a row whose values did
not change keeps its capture and ``collected_at``.
A failed request, an answer that does not read (``LayoutError``) or one without
data (``no_data``: the exchange has nothing for the day yet) writes nothing and is
the run's status; rows an earlier attempt wrote stay (status ``partial``).  Nothing
here fails the collect: its status and warnings are decided before this runs.

Requests go one at a time, at least ``REQUEST_INTERVAL_SECONDS`` apart on a host
(on top of ``sources.fetch_json``'s own spacing): 12 a day, 14 while T-1 has no
valuation.  After a failed request a host is not asked again in the run (its other
feeds are ``failed``, not sent): ``fetch_json`` already retried it, and a host down
after the collect would hold the daily for minutes.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Callable
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import IngestionRun
from worker import pipeline, sources
from worker import sbl_daytrade_backfill as sbl
from worker import valuation_backfill as valuation

RUN_TYPE = "valuation_sbl_collect"
REQUEST_KEY = "valuation_sbl_collect:{feed}:{day}"
REQUEST_INTERVAL_SECONDS = 3.5
# Sessions are looked for this far back from the collect day.
SESSION_LOOKBACK_DAYS = 30
MAX_ATTEMPTS_KEPT = 10
MAX_REVISIONS_KEPT = 200
# TWSE's answer for a day it has nothing of (「很抱歉，沒有符合條件的資料!」);
# TPEx answers ``ok`` with empty tables instead.
NO_DATA_MARKS = ("沒有符合條件", "查無資料")


@dataclass(frozen=True)
class Step:
    name: str
    exchange: str
    table: type
    source: str
    raw_source: str
    parse: Callable[[Any, date], dict[str, dict[str, Any]]]
    request: Callable[[date], tuple[str, str, dict[str, str] | None]]
    write: Callable[..., dict[str, Any]]
    refetch: int
    retry: int


def _valuation_step(name: str) -> Step:
    feed = valuation.FEEDS[name]
    source = valuation.SOURCES[name]
    return Step(
        name=name,
        exchange=feed.exchange,
        table=feed.table,
        source=source,
        raw_source=feed.raw_source,
        parse=valuation.PARSERS[name],
        request=lambda day: valuation.request_of(name, day),
        write=lambda db, day, parsed, raw: valuation.write_rows(
            db, feed, source, day, parsed, raw
        ),
        refetch=1,
        retry=1,
    )


def _sbl_step(name: str, refetch: int) -> Step:
    feed = sbl.FEEDS[name]
    return Step(
        name=name,
        exchange=feed.exchange,
        table=feed.table,
        source=feed.source,
        raw_source=feed.raw_source,
        parse=sbl.PARSERS[name],
        request=lambda day: sbl.request_of(name, day),
        write=lambda db, day, parsed, raw: sbl.write_rows(db, feed, day, parsed, raw),
        refetch=refetch,
        retry=0,
    )


# TWSE and TPEx alternate, so neither host waits on itself more than it must.
STEPS: dict[str, Step] = {
    step.name: step
    for step in (
        _valuation_step("twse-pb"),
        _valuation_step("tpex-pb"),
        _sbl_step("twse-sbl", 2),
        _sbl_step("tpex-sbl", 2),
        _sbl_step("twse-daytrade", 3),
        _sbl_step("tpex-daytrade", 3),
    )
}


def fetch_official(name: str, day: date) -> Any:
    """The answer of one feed and session (the backfills' requests)."""

    method, url, form = STEPS[name].request(day)
    if method == "POST":
        return sources.fetch_json(url.split("?")[0], method="POST", data=form)
    return sources.fetch_json(url)


def no_data(payload: Any) -> bool:
    """Whether the answer says the exchange has nothing of the day (yet)."""

    if not isinstance(payload, dict):
        return False
    stat = str(payload.get("stat") or "").strip()
    if stat.lower() != "ok":
        return any(mark in stat for mark in NO_DATA_MARKS)
    tables = payload.get("tables")
    if isinstance(tables, list) and tables:
        return all(
            isinstance(table, dict) and not table.get("data") for table in tables
        )
    return "data" in payload and not payload.get("data")


# --- planning -------------------------------------------------------------------


def plan(
    db: Session, score_date: date, steps: dict[str, Step] = STEPS
) -> list[tuple[date, Step]]:
    """The (session, step) pairs to ask, newest session first."""

    sessions: dict[str, list[date]] = {}
    for exchange in {step.exchange for step in steps.values()}:
        known = sbl._sessions(
            db,
            exchange,
            score_date - timedelta(days=SESSION_LOOKBACK_DAYS),
            score_date,
        )
        sessions[exchange] = known[::-1]
    wanted: list[tuple[int, date, Step]] = []
    for order, step in enumerate(steps.values()):
        recent = sessions[step.exchange]
        if not recent or recent[0] != score_date:
            # The exchange has no bar on the collect day: nothing of it is asked.
            continue
        for at, day in enumerate(recent[: step.refetch + step.retry]):
            if at >= step.refetch:
                run = _run(db, step.name, day, create=False)
                if run is not None and run.status == "success":
                    continue
            wanted.append((at, day, step))
    wanted.sort(key=lambda item: (item[0], list(steps).index(item[2].name)))
    return [(day, step) for _at, day, step in wanted]


def _run(
    db: Session, name: str, day: date, *, create: bool = True
) -> IngestionRun | None:
    key = REQUEST_KEY.format(feed=name, day=day.isoformat())
    run = db.scalar(select(IngestionRun).where(IngestionRun.request_key == key))
    if run is None and create:
        run = IngestionRun(
            run_type=RUN_TYPE,
            source=name,
            run_date=day,
            status="running",
            records=0,
            request_key=key,
            data_as_of=day.isoformat(),
            metadata_json={},
        )
        db.add(run)
        db.flush()
    return run


# --- one feed and session -------------------------------------------------------


def _values(db: Session, step: Step, day: date) -> dict[int, dict[str, Any]]:
    model = step.table
    names = [
        column.key
        for column in model.__table__.columns
        if column.key
        not in {
            "id",
            "instrument_id",
            "trading_date",
            "source",
            "data_as_of",
            "raw_payload_id",
            "collected_at",
        }
    ]
    return {
        row.instrument_id: {name: getattr(row, name) for name in names}
        for row in db.scalars(
            select(model).where(model.trading_date == day, model.source == step.source)
        )
    }


def _revisions(
    before: dict[int, dict[str, Any]],
    after: dict[int, dict[str, Any]],
    symbols: dict[int, str],
) -> list[dict[str, Any]]:
    changes: list[dict[str, Any]] = []
    for instrument_id in sorted(set(before) | set(after)):
        old, new = before.get(instrument_id), after.get(instrument_id)
        if old is None or new is None:
            changes.append(
                {
                    "symbol": symbols.get(instrument_id),
                    "change": "added" if old is None else "removed",
                }
            )
            continue
        fields = {
            name: [old[name], new[name]] for name in new if old[name] != new[name]
        }
        if fields:
            changes.append(
                {"symbol": symbols.get(instrument_id), "change": "revised", **fields}
            )
    return changes


def _ask(
    db: Session,
    step: Step,
    day: date,
    run: IngestionRun,
    fetch: Callable[[str, date], Any],
) -> dict[str, Any]:
    """Ask one feed and session and write it; the attempt (never raises).

    The capture is committed before it is read, so an answer that does not read
    stays for a look; the rows are written in a savepoint, all or none.
    """

    method, url, _form = step.request(day)
    attempt: dict[str, Any] = {
        "at": utcnow().isoformat(timespec="seconds"),
        "method": method,
        "url": url,
    }
    try:
        payload = fetch(step.name, day)
    except Exception as exc:  # the source's failure, never the collect's
        return {**attempt, "status": "failed", "error": f"request failed: {exc}"}
    try:
        captured = sources.capture_payload(
            step.raw_source, url, payload, day.isoformat()
        )
        raw = pipeline._upsert_raw_payload(db, run, captured)
        db.commit()
    except Exception as exc:
        db.rollback()
        return {**attempt, "status": "failed", "error": f"{type(exc).__name__}: {exc}"}
    attempt["raw_payload_id"] = raw.id
    if no_data(payload):
        return {**attempt, "status": "no_data"}
    try:
        with db.begin_nested():
            parsed = step.parse(payload, day)
            barred = sbl._barred(db, step.exchange, day)
            before = _values(db, step, day)
            captures = _captures(db, step, day)
            written = step.write(db, day, parsed, raw)
            db.flush()
            after = _values(db, step, day)
            # Row by row, as the chips refetch does (SCHEDULING 三大法人): a row
            # whose values did not change keeps the capture it had, so its
            # collected_at stays the time it was first seen.
            kept = [
                instrument_id
                for instrument_id in after
                if instrument_id in before
                and after[instrument_id] == before[instrument_id]
            ]
            _restore_captures(db, step, day, {i: captures[i] for i in kept})
            db.flush()
            written = {
                **written,
                "updated": len(after) - len(kept) - written["inserted"],
                "unchanged": len(kept),
            }
    except Exception as exc:
        return {**attempt, "status": "failed", "error": f"{type(exc).__name__}: {exc}"}
    symbols = {instrument_id: code for code, instrument_id in barred.items()}
    return {
        **attempt,
        "status": "success",
        "written": written,
        "revisions": _revisions(before, after, symbols) if before else [],
    }


def _captures(db: Session, step: Step, day: date) -> dict[int, tuple[int, Any]]:
    model = step.table
    return {
        row.instrument_id: (row.raw_payload_id, row.collected_at)
        for row in db.scalars(
            select(model).where(model.trading_date == day, model.source == step.source)
        )
    }


def _restore_captures(
    db: Session, step: Step, day: date, captures: dict[int, tuple[int, Any]]
) -> None:
    if not captures:
        return
    model = step.table
    for row in db.scalars(
        select(model).where(
            model.trading_date == day,
            model.source == step.source,
            model.instrument_id.in_(list(captures)),
        )
    ):
        row.raw_payload_id, row.collected_at = captures[row.instrument_id]


def _record(
    db: Session, run: IngestionRun, step: Step, attempt: dict[str, Any]
) -> dict[str, Any]:
    """Store the attempt on its run; the summary line of it."""

    metadata = dict(run.metadata_json or {})
    attempts = [*metadata.get("attempts", []), _attempt_line(attempt)]
    metadata["attempts"] = attempts[-MAX_ATTEMPTS_KEPT:]
    metadata["source"] = step.source
    status = attempt["status"]
    had_rows = metadata.get("raw_payload_id") is not None
    if status == "success":
        written = attempt["written"]
        revisions = [
            change for change in attempt["revisions"] if change["change"] == "revised"
        ]
        metadata.update(written)
        if written["inserted"] or written["updated"] or not had_rows:
            # The latest capture that wrote a row of the day.
            metadata["raw_payload_id"] = attempt["raw_payload_id"]
        # Revised values only; value_revision_rows also lists the codes added to
        # or removed from the day.
        metadata["value_revisions"] = int(metadata.get("value_revisions", 0)) + len(
            revisions
        )
        metadata["value_revision_rows"] = (
            [*metadata.get("value_revision_rows", []), *attempt["revisions"]]
        )[:MAX_REVISIONS_KEPT]
        run.status = "success"
        run.error = None
        run.records = written["written"]
        line_extra = {
            "written": written["written"],
            "inserted": written["inserted"],
            "updated": written["updated"],
            "removed": written["removed"],
            "unchanged": written["unchanged"],
            "revised": len(revisions),
        }
    else:
        error = attempt.get("error") or "the exchange has no data of the day"
        # Rows an earlier attempt wrote stay as they were.
        run.status = "partial" if had_rows else status
        run.error = error
        line_extra = {"error": error}
    run.metadata_json = metadata
    run.finished_at = utcnow()
    db.commit()
    return {
        "date": run.run_date.isoformat(),
        "status": status,
        "run_status": run.status,
        "run_id": run.id,
        **line_extra,
    }


def _attempt_line(attempt: dict[str, Any]) -> dict[str, Any]:
    line = {
        key: attempt[key]
        for key in ("at", "method", "url", "status", "raw_payload_id", "error")
        if key in attempt
    }
    if attempt["status"] == "success":
        written = attempt["written"]
        line.update(
            {
                key: written[key]
                for key in ("written", "inserted", "updated", "removed", "unchanged")
            }
        )
        line["revised"] = sum(
            1 for change in attempt["revisions"] if change["change"] == "revised"
        )
    return line


# --- the step ---------------------------------------------------------------------


def collect_valuation_sbl(
    db: Session,
    score_date: date,
    *,
    fetch: Callable[[str, date], Any] = fetch_official,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
    steps: dict[str, Step] = STEPS,
) -> dict[str, Any]:
    """Ask and write the planned feeds and sessions of ``score_date``; a summary."""

    started = monotonic()
    pairs = plan(db, score_date, steps)
    db.commit()  # no read transaction stays open while the exchanges answer
    last: dict[str, float] = {}
    feeds: dict[str, list[dict[str, Any]]] = {name: [] for name in steps}
    requests = 0
    # A host whose request failed (after fetch_json's own retries) is not asked
    # again in this run: the next day's refetch of T-1 and T-2 asks again.
    failed_hosts: set[str] = set()
    for day, step in pairs:
        run = _run(db, step.name, day)
        db.commit()  # the run outlives an attempt rolled back
        host = urlsplit(step.request(day)[1]).hostname or ""
        if host in failed_hosts:
            method, url, _form = step.request(day)
            attempt = {
                "at": utcnow().isoformat(timespec="seconds"),
                "method": method,
                "url": url,
                "status": "failed",
                "error": f"not sent: a request to {host} failed earlier in this run",
            }
            feeds[step.name].append(_record(db, run, step, attempt))
            continue
        if host in last:
            wait = REQUEST_INTERVAL_SECONDS - (monotonic() - last[host])
            if wait > 0:
                sleep(wait)
        requests += 1
        try:
            attempt = _ask(db, step, day, run, fetch)
        finally:
            last[host] = monotonic()
        if str(attempt.get("error", "")).startswith("request failed"):
            failed_hosts.add(host)
        feeds[step.name].append(_record(db, run, step, attempt))
    lines = [line for items in feeds.values() for line in items]
    if not lines:
        status = "not_requested"
    elif all(line["status"] == "success" for line in lines):
        status = "success"
    elif any(line["status"] == "success" for line in lines):
        status = "partial"
    else:
        status = "failed"
    return {
        "status": status,
        "date": score_date.isoformat(),
        "requests": requests,
        "duration_seconds": round(monotonic() - started, 1),
        "feeds": {name: items for name, items in feeds.items() if items},
    }


def collect_step(
    db: Session,
    run: IngestionRun,
    fetch: Callable[[str, date], Any] | None,
    score_date: date,
    *,
    enabled: bool,
) -> dict[str, Any]:
    """collect's call: the summary, also kept in the collect run's metadata.

    Non-core and after the collect is committed: a failure is recorded there and
    never changes the collect's status.  No fetch (an adapter on fixture feeds) or a
    collect that is not of a session asks nothing.
    """

    if not enabled or fetch is None:
        return {}
    try:
        result = collect_valuation_sbl(db, score_date, fetch=fetch)
    except Exception as exc:
        db.rollback()
        result = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}
    try:
        stored = db.get(IngestionRun, run.id)
        if stored is not None:
            stored.metadata_json = {
                **(stored.metadata_json or {}),
                "valuation_sbl": result,
            }
            db.commit()
    except Exception as exc:
        db.rollback()
        result = {**result, "metadata_error": f"{type(exc).__name__}: {exc}"}
    return result
