"""Board decisions on dividends and capital reductions of the research DB (Issue #1273).

``worker.cli decisions backfill`` rereads the stored MOPS ``t05st02`` lists (the
date-scoped material-information list ``worker.mops_events`` asks, one per query
date) and keeps each announcement whose 主旨 is a board decision on a dividend
or a capital reduction in ``corporate_decisions``: one announcement a row, its
發言日期 and 發言時間, the 主旨 as written and the ``kind`` the subject rules
give (``classify``, ``RULE_VERSION``).  #1270 chose this (report 7430706606,
decision 7430745258): the stored lists keep the delisted companies' rows,
marked ``pub`` (``marketKind`` is the market of the day of the query, not of
the announcement), which ``worker.mops_events`` drops.

Sends no request.  A capture whose file is not in this volume (the seed rows,
2026-08-03 onwards) is read from ``--fallback-raw-dir`` (the production
volume's ``raw`` mounted read-only), as ``trade-count reread`` reads it.

- **Rows**: the key is ``(symbol, announced_date, announced_time,
  serial_number)``.  An announcement of the evening is in two lists (its day's
  and the next day's): the earliest query date keeps it (``query_date``,
  ``raw_payload_id`` of the first capture of that date holding it).  A
  correction, adjustment or cancellation is a row of its own (``amendment``);
  the row it amends stays.
- **Instrument**: the code and the 發言日期 within an instrument's bars
  (``stock``／``ipo``, any exchange: the old board's instrument before a
  transfer), ``SLACK_DAYS`` either side when no range holds it; the ranges of
  ``tools/research/bar_exclusions.json``'s ``code_reuse`` entries get no
  instrument (``code_reuse``).  Rows without one are kept with
  ``instrument_id`` NULL and counted (``unmatched``, ``ambiguous``).
- **Manifest**: one ``ingestion_runs`` row a query date (``RUN_TYPE``, request
  key ``board_decisions:<YYYY-MM-DD>``), one commit each, so a stopped run
  resumes.  A date already ``success`` is skipped unless ``reapply``; a rerun
  of the same dates leaves the rows as they are (``changed`` 0).
- **Nothing guessed**: a capture not ``code`` 200 (other than 406
  查無相符資料, an empty list), without the known columns, with a row not
  dated the query date or the day before, without ``marketKind`` or an integer
  ``serialNumber``, or whose file is not its SHA-256 fails its
  whole query date: nothing of the date is written.  A capture whose file is in
  neither volume is left out when another capture of the date reads
  (``missing_captures``); none readable fails the date.

Only on the research database (``quarterly_xbrl.research_refusal``), holding
maintenance mode (``worker.cli``).
"""

from __future__ import annotations

import json
import re
import sys
import time
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import CorporateDecision
from worker.quarterly_xbrl import research_refusal
from worker.sources import OfficialDataError

# The raw walk and the instrument matching are shared with ``events reread``
# (#1277); the names stay importable from here.
from worker.t05st02_raw import (  # noqa: F401
    EMPTY_CODE,
    EMPTY_MESSAGE,
    EXCLUSIONS_PATH,
    EXPECTED_TITLES,
    INSTRUMENT_TYPES,
    MAX_LISTED,
    SLACK_DAYS,
    SOURCE,
    ListKey,
    ListRow,
    Matcher,
    Reuse,
    Span,
    gaps,
    load_reuse,
    parse_list,
    read_day,
    stored_captures,
    unit_run,
)

RUN_TYPE = "board_decisions_day"
REQUEST_KEY = "board_decisions:{day}"


# --- the subject rules (#1270 classify.py; docs/DATA_SOURCES.md) ----------------

RULE_VERSION = "board_decision_v1"
KINDS = (
    "dividend",
    "no_dividend",
    "capital_reduction_cash",
    "capital_reduction_loss",
    "capital_reduction_other",
    "treasury_cancel",
    "rsa_cancel",
    "amendment",
)
BOARD = "董事會"
DECIDED = ("決議", "通過", "擬議")
DIVIDEND_WORDS = (
    "股利",
    "盈餘分配",
    "盈餘分派",
    "配息",
    "配股",
    "分派股息",
    "分配股息",
)
NO_DIVIDEND = (
    "不分派",
    "不發放",
    "不分配",
    "不配發",
    "不配息",
    "無盈餘可分配",
    "不擬分派",
)
REDUCTION = "減資"
# A correction, adjustment or cancellation of an announced decision.
AMENDMENT_WORDS = (
    "更正",
    "補充",
    "取消",
    "撤銷",
    "調整",
    "修正",
    "變更",
    "延後",
    "暫停",
)
# "Adjusting the capital structure" is the purpose of a reduction, not a change
# to a decision (1524 2020-03-17, 8033 2020-05-12, #1280 review): taken out
# before the amendment words are looked for.
NOT_AMENDMENT = ("調整股本結構", "調整資本結構", "資本結構調整", "股本結構調整")
# Subjects that are not the board's decision on the company's own dividend.
DIVIDEND_OTHER_TOPICS = (
    "基準日",
    "酬勞",
    "子公司",
    "特別股",
    "員工",
    "債",
    "受益",
    "息票",
    "停止過戶",
    "發放日",
    "除權",
    "除息",
    "配息率",
    "配股率",
    "說明",
    "澄清",
    "媒體",
    "報導",
    "代",
)
# Subjects that are not the board's decision on the company's own reduction.
REDUCTION_OTHER_TOPICS = (
    "基準日",
    "變更登記",
    "債權人",
    "完成",
    "子公司",
    "換發",
    "停止過戶",
    "說明",
    "澄清",
    "媒體",
    "報導",
    "代",
    "金管會",
    "申報生效",
    "核准",
    "股東會",
)
_SPACE = re.compile(r"\s+")


def _normalised(title: str | None) -> str:
    return _SPACE.sub("", title or "")


def _has(text: str, words: Iterable[str]) -> bool:
    return any(word in text for word in words)


def _amends(text: str) -> bool:
    for phrase in NOT_AMENDMENT:
        text = text.replace(phrase, "")
    return _has(text, AMENDMENT_WORDS)


def _reduction_kind(text: str) -> str:
    if "限制員工" in text or "員工權利" in text:
        return "rsa_cancel"
    if "庫藏" in text:
        return "treasury_cancel"
    if "彌補" in text or "虧損" in text:
        return "capital_reduction_loss"
    if "現金" in text or "退還" in text:
        return "capital_reduction_cash"
    return "capital_reduction_other"


def classify(title: str | None) -> str | None:
    """The ``kind`` of a 主旨, or None when it is not a board decision kept here.

    Whitespace is removed first.  A board decision is 董事會 with 決議, 通過 or
    擬議.  With 減資 it is a reduction; else with a dividend word a dividend
    (``no_dividend`` when it says it pays none).  A decision with an amendment
    word is ``amendment``.  A subject with a topic word of another matter (the
    record date, employees' pay, a subsidiary, a bond, an explanation of a
    report...) is not kept.  Free-format subjects (before 2013) go the same
    way; one that does not say 董事會 and 決議／通過／擬議 is not kept.
    """

    text = _normalised(title)
    if BOARD not in text or not _has(text, DECIDED):
        return None
    if REDUCTION in text:
        if _has(text, REDUCTION_OTHER_TOPICS):
            return None
        if _amends(text):
            return "amendment"
        return _reduction_kind(text)
    if not _has(text, DIVIDEND_WORDS):
        return None
    if _has(text, DIVIDEND_OTHER_TOPICS):
        return None
    if _amends(text):
        return "amendment"
    return "no_dividend" if _has(text, NO_DIVIDEND) else "dividend"


def _write_day(
    db: Session,
    day: date,
    rows: dict[ListKey, tuple[ListRow, int]],
    matcher: Matcher,
) -> dict[str, Any]:
    wanted: dict[tuple[str, date, str, int], dict[str, Any]] = {}
    matched_how: dict[tuple[str, date, str, int], str] = {}
    for key, (row, raw_id) in rows.items():
        kind = classify(row.title)
        if kind is None:
            continue
        instrument_id, matched_how[key] = matcher.match(row.symbol, row.announced_date)
        wanted[key] = {
            "instrument_id": instrument_id,
            "symbol": row.symbol,
            "announced_date": row.announced_date,
            "announced_time": row.announced_time,
            "serial_number": row.serial_number,
            "kind": kind,
            "title": row.title,
            "market_kind_at_query": row.market_kind,
            "query_date": day,
            "raw_payload_id": raw_id,
            "source": SOURCE,
            "rule_version": RULE_VERSION,
        }
    # Rows this date holds, and the rows of other dates with a key of this one.
    held = {
        (row.symbol, row.announced_date, row.announced_time, row.serial_number): row
        for row in db.scalars(
            select(CorporateDecision).where(CorporateDecision.query_date == day)
        )
    }
    dates = {key[1] for key in wanted}
    others = {}
    if dates:
        for row in db.scalars(
            select(CorporateDecision).where(
                CorporateDecision.announced_date.in_(sorted(dates)),
                CorporateDecision.query_date != day,
            )
        ):
            others[
                (row.symbol, row.announced_date, row.announced_time, row.serial_number)
            ] = row
    counts: Counter[str] = Counter()
    # What this date holds after the write: a row an earlier list keeps is
    # counted there, never twice (#1280 review).
    kinds: Counter[str] = Counter()
    how: Counter[str] = Counter()
    unmatched: Counter[str] = Counter()
    for key, fields in wanted.items():
        row = held.get(key)
        if row is None and key in others:
            if others[key].query_date < day:
                # An earlier list has it: that date keeps it.
                counts["earlier_query"] += 1
                continue
            row = others[key]
        kinds[fields["kind"]] += 1
        how[matched_how[key]] += 1
        if matched_how[key] != "matched":
            unmatched[fields["symbol"]] += 1
        if row is None:
            db.add(CorporateDecision(**fields))
            counts["inserted"] += 1
        elif any(getattr(row, name) != value for name, value in fields.items()):
            for name, value in fields.items():
                setattr(row, name, value)
            counts["updated"] += 1
        else:
            counts["unchanged"] += 1
    for key, row in held.items():
        if key not in wanted:
            db.delete(row)
            counts["removed"] += 1
    return {
        "list_rows": len(rows),
        # The list's rows of a kind; ``kept`` those this date holds (without
        # ``earlier_query``).
        "classified": len(wanted),
        "kept": sum(kinds.values()),
        **{k: counts[k] for k in ("inserted", "updated", "removed", "unchanged")},
        "earlier_query": counts["earlier_query"],
        "kinds": dict(sorted(kinds.items())),
        "matched": how["matched"],
        "unmatched": how["unmatched"],
        "ambiguous": how["ambiguous"],
        "code_reuse": how["code_reuse"],
        "unmatched_codes": sorted(unmatched)[:MAX_LISTED],
    }


def backfill(
    db: Session,
    start: date,
    end: date,
    *,
    reapply: bool = False,
    fallback_raw_dir: str | None = None,
    reuse: Iterable[Reuse] | None = None,
) -> dict[str, Any]:
    if end < start:
        raise ValueError("--end is before --start")
    fallback = Path(fallback_raw_dir) if fallback_raw_dir else None
    if fallback is not None and not fallback.is_dir():
        raise ValueError(f"{fallback} is not a directory")
    if not inspect(db.get_bind()).has_table(CorporateDecision.__tablename__):
        raise ValueError(f"{CorporateDecision.__tablename__} is missing: run init-db")
    started = time.monotonic()
    matcher = Matcher(db, load_reuse() if reuse is None else reuse)
    by_day = stored_captures(db, start, end)
    totals: Counter[str] = Counter()
    kinds: Counter[str] = Counter()
    by_year: dict[str, Counter[str]] = defaultdict(Counter)
    read: Counter[str] = Counter()
    failed: list[dict[str, str]] = []
    missing_listed: list[dict[str, Any]] = []
    month = None
    for day in sorted(by_day):
        if month is not None and day.strftime("%Y-%m") != month:
            _progress(month, totals, started)
        month = day.strftime("%Y-%m")
        totals["days"] += 1
        run = unit_run(db, day, RUN_TYPE, REQUEST_KEY)
        if run.status == "success" and not reapply:
            totals["done_before"] += 1
            db.commit()
            continue
        captures = by_day[day]
        absent: list[int] = []
        try:
            rows = read_day(captures, day, fallback, read, absent)
        except OfficialDataError as exc:
            db.rollback()
            run = unit_run(db, day, RUN_TYPE, REQUEST_KEY)
            run.status = "failed"
            run.error = str(exc)
            run.finished_at = utcnow()
            run.metadata_json = {
                "raw_payload_ids": [raw.id for raw in captures],
                "error": str(exc),
            }
            db.commit()
            totals["failed"] += 1
            if len(failed) < MAX_LISTED:
                failed.append({"query_date": day.isoformat(), "error": str(exc)})
            continue
        written = _write_day(db, day, rows, matcher)
        run.status = "success"
        run.error = None
        run.records = written["kept"]
        run.finished_at = utcnow()
        if absent:
            totals["missing_captures"] += len(absent)
            if len(missing_listed) < MAX_LISTED:
                missing_listed.append(
                    {"query_date": day.isoformat(), "raw_payload_ids": absent}
                )
        run.metadata_json = {
            "raw_payload_ids": [raw.id for raw in captures],
            "missing_raw_payload_ids": absent,
            "source": SOURCE,
            "rule_version": RULE_VERSION,
            **written,
        }
        db.commit()
        totals["success"] += 1
        if not rows:
            totals["empty_days"] += 1
        for key in (
            "list_rows",
            "classified",
            "kept",
            "inserted",
            "updated",
            "removed",
            "unchanged",
            "earlier_query",
            "matched",
            "unmatched",
            "ambiguous",
            "code_reuse",
        ):
            totals[key] += written[key]
        kinds.update(written["kinds"])
        by_year[str(day.year)].update(written["kinds"])
    if month is not None:
        _progress(month, totals, started)
    changed = totals["inserted"] + totals["updated"] + totals["removed"]
    return {
        "status": "partial" if totals["failed"] else "success",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "requests": 0,
        "reapply": reapply,
        "rule_version": RULE_VERSION,
        "days": totals["days"],
        "done_before": totals["done_before"],
        "success": totals["success"],
        "failed": totals["failed"],
        "failed_days": failed,
        "empty_days": totals["empty_days"],
        "days_without_capture": (end - start).days + 1 - len(by_day),
        "longest_gaps": gaps(sorted(by_day), start, end),
        "list_rows": totals["list_rows"],
        "classified": totals["classified"],
        "kept": totals["kept"],
        "inserted": totals["inserted"],
        "updated": totals["updated"],
        "removed": totals["removed"],
        "unchanged": totals["unchanged"],
        "earlier_query": totals["earlier_query"],
        "changed": changed,
        "kinds": dict(sorted(kinds.items())),
        "kinds_by_query_year": {
            year: dict(sorted(counts.items()))
            for year, counts in sorted(by_year.items())
        },
        "matched": totals["matched"],
        "unmatched": totals["unmatched"],
        "ambiguous": totals["ambiguous"],
        "code_reuse": totals["code_reuse"],
        "captures_read": {"volume": read["volume"], "fallback": read["fallback"]},
        "missing_captures": totals["missing_captures"],
        "missing_capture_days": missing_listed,
        "fallback_raw_dir": None if fallback is None else str(fallback),
        "duration_seconds": round(time.monotonic() - started, 1),
    }


def _progress(month: str, totals: Counter[str], started: float) -> None:
    # One line a month on stderr; stdout keeps the one JSON result.
    print(
        json.dumps(
            {
                "month": month,
                "days": totals["days"],
                "kept": totals["kept"],
                "failed": totals["failed"],
                "seconds": round(time.monotonic() - started, 1),
            }
        ),
        file=sys.stderr,
        flush=True,
    )


def run_decisions_backfill(
    start: str,
    end: str,
    *,
    reapply: bool = False,
    fallback_raw_dir: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """``worker.cli decisions backfill``: refused (exit 2) off the research DB."""

    from app.db import SessionLocal

    refused = research_refusal(db_path)
    if refused is not None:
        return {"status": "refused", "error": refused}
    try:
        first, last = date.fromisoformat(start), date.fromisoformat(end)
    except ValueError as exc:
        return {"status": "failed", "error": str(exc)}
    with SessionLocal() as db:
        try:
            return backfill(
                db, first, last, reapply=reapply, fallback_raw_dir=fallback_raw_dir
            )
        except ValueError as exc:
            db.rollback()
            return {"status": "failed", "error": str(exc)}
