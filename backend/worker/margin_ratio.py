"""Margin ratio adjustments of the research database (Issue #1374).

``worker.cli margin-ratio backfill`` writes ``margin_ratio_adjustments``, the
regulator's cuts of a security's margin ratio (降低融資比率、提高融券保證金成數),
from the two sources #1369 chose (report 7505675776 section 1, decision
7505776146; docs/DATA_SOURCES.md 融資成數):

- **TWSE** ``BFIB9U`` (調整融資融券成數股票資訊), one request a quarter from
  2011Q1 (the 2009 and 2010 answers have no dates nor values).  An answer lists
  every adjustment in effect at some time of the period asked.  Its 編號 is the
  answer's own count, one 編號 a listing of the stock's state when one
  adjustment started or ended: a row per reason (原因, 起日, 恢復日, 降低融資比率,
  提高融券保證金成數) and a last ``累計：`` row.  One adjustment, one row: a
  (code, reason, 起日) of a reason row with an 起日 (``entry_key`` hashes the
  three).  Every listing of it, of every quarter asked, is kept in
  ``detail_json.seen`` (編號, its two values, 恢復日, the 累計 row): the values
  are those of the first listing (where it started), ``resume_date`` the one
  the latest listing giving one published (quarter, then 編號); two different
  恢復日 are both kept (``resume_conflict``) and counted.  A later answer giving
  the 恢復日 updates the row.  A 編號 with no date at all (some of 2011) is a
  row of its own keyed by its content, ``start_date`` NULL (``undated``).
- **TPEx**: 0 requests.  The 備註 of the margin balance report, stored code by
  code in ``margin_lists.members_json``, read in its three layouts
  (``tpex_note``): 2007-06-01..2011-01-13 ``$`` and the reason letters (an
  adjustment, how many 成 unknown: NULL); 2011-01-14 on one digit (融資 cut);
  2014-04-18 on two digits (融資 cut, 融券 raise).  The flags ``O``, ``@``,
  ``X``, ``%``, ``*`` and ``!`` are no adjustment and are not kept.  A note of
  none of these layouts (a reason letter without ``$`` or a digit, an ``E``, a
  third number) is not read: its run is a row with ``readable`` False and the
  note.  Days a code shows one adjustment in a row make one row: the note of
  D is the state of the next session (report: 表明成交日次一營業日股票融資融券狀況),
  so ``start_date`` is the list date after the first list showing it and
  ``resume_date`` the list date after the first list without it (a list
  without the code too); NULL when that list is not stored yet.  The TPEx rows
  are rebuilt on every run (rows no longer made are deleted).

Requests: at least ``REQUEST_INTERVAL_SECONDS`` apart on a host, none in the
quiet hours of ``trading_notices.seconds_to_wait`` (Taipei 21:15..23:30 and ten
minutes around the even hours: the run waits); a quarter whose request fails
(``sources.fetch_json`` itself retries a 5xx up to 3 times, so a 504 is up to
3 HTTP requests) is not asked again in the run, ``ABORT_AFTER_FAILURES`` failed
requests in a row stop the run, ``max_requests`` stops it after that many.

Each quarter is one ``ingestion_runs`` row (request key
``margin_ratio:twse:<YYYYQn>``): the manifest.  A quarter answered after it
ended is not asked again; the quarter still running (and one last asked before
it ended) is.  ``reapply`` sends no request: it rereads the stored answer of
every quarter that has one.  ``dry_run`` only reports what would be asked.
Only on the research database (``quarterly_xbrl.research_refusal``), holding
maintenance mode (``worker.cli``, not with ``--dry-run``).
"""

from __future__ import annotations

import bisect
import hashlib
import json
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import urlencode

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import (
    IngestionRun,
    Instrument,
    MarginList,
    MarginRatioAdjustment,
    RawPayload,
)
from worker import pipeline, sources
from worker.quarterly_xbrl import research_refusal
from worker.sources import OfficialDataError
from worker.trading_notices import read_raw, seconds_to_wait
from worker.valuation_backfill import TAIPEI

BFIB9U_ENDPOINT = "https://www.twse.com.tw/rwd/zh/marginTrading/BFIB9U"
SOURCES = {"TWSE": "twse_bfib9u", "TPEx": "tpex_margin_note"}
FEEDS = ("twse", "tpex")
RUN_TYPE = "margin_ratio_backfill"
REQUEST_KEY = "margin_ratio:twse:{quarter}"
REQUEST_INTERVAL_SECONDS = 3.5
ABORT_AFTER_FAILURES = 5
MAX_LISTED = 200
# docs/DATA_SOURCES.md 各來源最早可得: BFIB9U dates from 2011 (2009, 2010 blank).
FIRST_QUARTER = date(2011, 1, 1)
FIELDS = [
    "編號",
    "證券代號",
    "證券名稱",
    "調整成數原因",
    "調整成數起日",
    "恢復日",
    "降低融資比率",
    "提高融券保證金成數",
]
REASONS = (
    "股價波動過度劇烈",
    "成交量過度異常",
    "股權過度集中",
    "監視第二次處置",
    "TDR兌回異常",
    "監視業務督導會報決議處置增加調整成數",
)
CUMULATIVE = "累計："
_ROC_DOT_DATE = re.compile(r"(\d{2,3})\.(\d{1,2})\.(\d{1,2})")
_DIGITS = re.compile(r"\d+")

# TPEx 備註 (docs/DATA_SOURCES.md 融資成數): the layouts by list date.
TPEX_FIRST_DAY = date(2007, 6, 1)  # 2007-04-23..05-31 is all "0"
TPEX_ONE_DIGIT = date(2011, 1, 14)
TPEX_TWO_DIGITS = date(2014, 4, 18)
TPEX_LETTERS = {
    "A": "股價波動過度劇烈",
    "B": "股權過度集中",
    "C": "成交量過度異常",
    "D": "監視第二次處置",
}
# The note without its spaces: the adjustment mark ($, or the digits), then
# 融資 (O stop, @ allotment), 融券 (X stop, % allotment), *, the reason letters
# in order, and ! (停止買賣).
_NOTE = re.compile(r"(?P<mark>\$|\d+)?[O@]?[X%]?\*?(?P<letters>A?B?C?D?)!?")


class Refused(ValueError):
    """The arguments ask for nothing this may run: nothing is requested."""


# --- quarters ---------------------------------------------------------------------------


def quarter_of(day: date) -> date:
    return date(day.year, 3 * ((day.month - 1) // 3) + 1, 1)


def quarter_end(quarter: date) -> date:
    month = quarter.month + 3
    year = quarter.year + (month > 12)
    return date(year, (month - 1) % 12 + 1, 1) - timedelta(days=1)


def quarter_label(quarter: date) -> str:
    return f"{quarter.year}Q{(quarter.month - 1) // 3 + 1}"


def parse_quarter(text: str) -> date:
    match = re.fullmatch(r"(\d{4})Q([1-4])", text.strip().upper())
    if match is None:
        raise Refused(f"{text!r} is not a quarter YYYYQn")
    return date(int(match.group(1)), 3 * int(match.group(2)) - 2, 1)


def quarters(first: date, last: date) -> list[date]:
    result, quarter = [], first
    while quarter <= last:
        result.append(quarter)
        quarter = quarter_end(quarter) + timedelta(days=1)
    return result


def request_url(quarter: date, today: date) -> str:
    end = min(quarter_end(quarter), today)
    query = urlencode(
        {
            "startDate": f"{quarter:%Y%m%d}",
            "endDate": f"{end:%Y%m%d}",
            "sortType": "ALL",
            "stockNo": "",
            "selectType": "全部",
            "response": "json",
        }
    )
    return f"{BFIB9U_ENDPOINT}?{query}"


# --- TWSE -------------------------------------------------------------------------------


def roc_dot_date(text: Any) -> date | None:
    """A 民國 ``YYY.MM.DD``; None when blank; raises otherwise."""

    value = str(text if text is not None else "").strip()
    if not value:
        return None
    match = _ROC_DOT_DATE.fullmatch(value)
    if match is None:
        raise OfficialDataError(f"date {text!r} is not a 民國 date")
    year, month, day = (int(part) for part in match.groups())
    try:
        return date(year + 1911, month, day)
    except ValueError as exc:
        raise OfficialDataError(f"date {text!r} is not a date") from exc


def tenths(text: Any, *, cumulative: bool = False) -> int | None:
    """A value in 成: None when blank; raises when it is not a whole number."""

    value = str(text if text is not None else "").strip()
    if cumulative and value:
        # 2011's answers leave the 融資 cell of the 累計 row empty.
        if not value.startswith(CUMULATIVE):
            raise OfficialDataError(f"累計 cell {text!r} lacks {CUMULATIVE}")
        value = value[len(CUMULATIVE) :].strip()
    if not value:
        return None
    if not _DIGITS.fullmatch(value):
        raise OfficialDataError(f"value {text!r} is not a number of 成")
    return int(value)


@dataclass
class Entry:
    """One 編號 of a BFIB9U answer, read."""

    symbol: str
    name: str
    rows: list[list[Any]]  # [reason, 起日, 恢復日, 融資, 融券] (ISO dates)
    financing_cut: int | None  # the 累計 row
    short_margin_raise: int | None
    number: int  # the answer's own count, its order of publication

    @property
    def dated(self) -> bool:
        return any(row[1] for row in self.rows)

    @property
    def listing_key(self) -> str:
        """The key of a 編號 without any date (2011): its whole content."""

        return _hash(
            [self.symbol, self.rows, [self.financing_cut, self.short_margin_raise]]
        )


def adjustment_key(symbol: str, reason: str, start: str) -> str:
    """The key of one adjustment: the code, the reason and its 起日."""

    return _hash([symbol, reason, start])


def _hash(content: Any) -> str:
    text = json.dumps(content, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_bfib9u(payload: Any) -> list[Entry]:
    """The 編號 of a BFIB9U answer; raises on any row of another layout."""

    if not isinstance(payload, dict):
        raise OfficialDataError("BFIB9U answer is not an object")
    stat = str(payload.get("stat") or "").strip()
    if stat != "OK":
        if "沒有符合條件" in stat:
            return []
        raise OfficialDataError(f"BFIB9U stat {stat!r}")
    rows = payload.get("data")
    if rows == [] or (rows is None and "fields" not in payload):
        return []
    fields = payload.get("fields")
    if [str(name).strip() for name in fields or []] != FIELDS:
        raise OfficialDataError(f"BFIB9U fields {fields!r}")
    if not isinstance(rows, list):
        raise OfficialDataError("BFIB9U data is not a list")
    entries: list[Entry] = []
    current: list[list[Any]] = []
    for row in rows:
        if not isinstance(row, list) or len(row) != len(FIELDS):
            raise OfficialDataError(f"BFIB9U row is malformed: {row!r}")
        current.append(row)
        if _cumulative_row(row):
            entries.append(_entry(current))
            current = []
    if current:
        raise OfficialDataError(f"BFIB9U 編號 {current[0][0]!r} has no 累計 row")
    return entries


def _cumulative_row(row: list[Any]) -> bool:
    return str(row[3]).strip() == "" and any(
        str(cell).strip().startswith(CUMULATIVE) for cell in row[6:8]
    )


def _entry(rows: list[list[Any]]) -> Entry:
    number, code, name = rows[0][0], str(rows[0][1]).strip(), str(rows[0][2]).strip()
    if not code:
        raise OfficialDataError(f"BFIB9U 編號 {number!r} has no code")
    read: list[list[Any]] = []
    for row in rows[:-1]:
        if row[0] != number or str(row[1]).strip() != code:
            raise OfficialDataError(f"BFIB9U 編號 {number!r} mixes rows: {row!r}")
        reason = str(row[3]).strip()
        if reason not in REASONS:
            raise OfficialDataError(f"BFIB9U reason {reason!r} is not known")
        start, resume = roc_dot_date(row[4]), roc_dot_date(row[5])
        if start is None and resume is not None:
            raise OfficialDataError(f"BFIB9U 編號 {number!r}: a 恢復日 without 起日")
        read.append(
            [
                reason,
                start.isoformat() if start else None,
                resume.isoformat() if resume else None,
                tenths(row[6]),
                tenths(row[7]),
            ]
        )
    last = rows[-1]
    if last[0] != number or str(last[1]).strip() != code:
        raise OfficialDataError(f"BFIB9U 編號 {number!r} mixes rows: {last!r}")
    if not read:
        raise OfficialDataError(f"BFIB9U 編號 {number!r} has no reason row")
    if str(last[4]).strip() or str(last[5]).strip():
        raise OfficialDataError(f"BFIB9U 累計 row of {number!r} has a date")
    return Entry(
        symbol=code,
        name=name,
        rows=read,
        financing_cut=tenths(last[6], cumulative=True),
        short_margin_raise=tenths(last[7], cumulative=True),
        number=_number(number),
    )


def _number(value: Any) -> int:
    text = str(value).strip()
    if not text.isdigit():
        raise OfficialDataError(f"BFIB9U 編號 {value!r} is not a number")
    return int(text)


def fetch_official(endpoint: str) -> Any:
    return sources.fetch_json(endpoint)


# --- TPEx -------------------------------------------------------------------------------


@dataclass(frozen=True)
class Note:
    """The adjustment a TPEx 備註 tells; None of ``tpex_note`` is none."""

    readable: bool
    financing_cut: int | None = None
    short_margin_raise: int | None = None
    reasons: tuple[str, ...] = ()
    text: str = ""

    @property
    def state(self) -> tuple[Any, ...]:
        """What makes two days one run (the flags are left out)."""

        if not self.readable:
            return (False, self.text)
        return (True, self.financing_cut, self.short_margin_raise, self.reasons)


def tpex_note(note: str, day: date) -> Note | None:
    """The adjustment of ``note`` on list date ``day``; None when it has none."""

    text = re.sub(r"\s+", "", note or "")
    unreadable = Note(readable=False, text=(note or "").strip())
    match = _NOTE.fullmatch(text)
    if match is None:
        return unreadable
    mark, letters = match.group("mark"), match.group("letters")
    if mark is None:
        # No adjustment mark: flags only is none; a reason letter alone is no
        # known layout.
        return unreadable if letters else None
    reasons = tuple(TPEX_LETTERS[letter] for letter in letters)
    if day < TPEX_ONE_DIGIT:
        return Note(True, None, None, reasons) if mark == "$" else unreadable
    digits = 1 if day < TPEX_TWO_DIGITS else 2
    if mark == "$" or len(mark) != digits or int(mark[0]) == 0:
        return unreadable
    return Note(
        True,
        int(mark[0]),
        int(mark[1]) if digits == 2 else None,
        reasons,
    )


@dataclass
class Run:
    symbol: str
    note: Note
    first: date
    last: date
    raw_payload_id: int
    collected_at: datetime
    days: int = 1
    ended: date | None = None  # the first list date without it


def tpex_runs(
    lists: Iterable[tuple[date, dict[str, str], int, datetime]],
    counts: Counter[str] | None = None,
) -> tuple[list[Run], list[date]]:
    """The runs of the lists ``(date, members, raw id, collected_at)`` (in date
    order) and every list date."""

    counts = counts if counts is not None else Counter()
    days: list[date] = []
    open_runs: dict[str, Run] = {}
    runs: list[Run] = []
    for day, members, raw_payload_id, collected_at in lists:
        days.append(day)
        if day < TPEX_FIRST_DAY:
            continue
        seen: dict[str, Note] = {}
        for code, text in (members or {}).items():
            note = tpex_note(text, day)
            if note is None:
                continue
            seen[code] = note
            counts["days_readable" if note.readable else "days_unreadable"] += 1
        for code in list(open_runs):
            run = open_runs[code]
            note = seen.get(code)
            if note is not None and note.state == run.note.state:
                run.last = day
                run.days += 1
                seen.pop(code)
            else:
                run.ended = day
                del open_runs[code]
        for code, note in seen.items():
            run = Run(code, note, day, day, raw_payload_id, collected_at)
            open_runs[code] = run
            runs.append(run)
    return runs, days


def _next_day(days: list[date], day: date) -> date | None:
    index = bisect.bisect_right(days, day)
    return days[index] if index < len(days) else None


def tpex_fields(run: Run, days: list[date]) -> dict[str, Any]:
    note = run.note
    return {
        "exchange": "TPEx",
        "symbol": run.symbol,
        "name": None,
        "start_date": _next_day(days, run.first),
        "resume_date": _next_day(days, run.ended) if run.ended else None,
        "financing_cut": note.financing_cut,
        "short_margin_raise": note.short_margin_raise,
        "reasons_json": list(note.reasons),
        "readable": note.readable,
        "detail_json": {
            "first_list_date": run.first.isoformat(),
            "last_list_date": run.last.isoformat(),
            "ended_list_date": run.ended.isoformat() if run.ended else None,
            "list_days": run.days,
            **({} if note.readable else {"note": note.text}),
        },
        "source": SOURCES["TPEx"],
        "data_as_of": run.ended or days[-1],
        "raw_payload_id": run.raw_payload_id,
        "collected_at": run.collected_at,
    }


# --- writing ----------------------------------------------------------------------------

# What an undated TWSE row keeps from its first answer (the evidence of it).
FIRST_SEEN = ("name", "data_as_of", "raw_payload_id", "collected_at")
MAX_CONFLICTS = 50


def _apply(
    db: Session,
    stored: MarginRatioAdjustment | None,
    key: str,
    fields: dict[str, Any],
    *,
    keep: tuple[str, ...] = (),
) -> tuple[str, MarginRatioAdjustment]:
    """Make the row of ``key`` ``fields`` (``keep`` stays as first written)."""

    if stored is None:
        row = MarginRatioAdjustment(entry_key=key, **fields)
        db.add(row)
        return "inserted", row
    changed = {
        name: value
        for name, value in fields.items()
        if name not in keep and getattr(stored, name) != value
    }
    for name, value in changed.items():
        setattr(stored, name, value)
    return ("updated" if changed else "unchanged"), stored


def _instruments(db: Session, exchange: str) -> dict[str, int]:
    return {
        symbol: instrument_id
        for instrument_id, symbol in db.execute(
            select(Instrument.id, Instrument.symbol).where(
                Instrument.exchange == exchange
            )
        )
    }


@dataclass
class Answer:
    """One stored BFIB9U answer: its quarter, data date and raw."""

    quarter: str
    data_as_of: date
    raw: RawPayload


def adjustment_fields(
    symbol: str, reason: str, start: str, seen: dict[str, Any]
) -> dict[str, Any]:
    """A row's fields from every listing ``seen`` of it (quarter -> answer and
    listings).  Two 恢復日 of one adjustment are both kept in
    ``detail_json.resume_conflict``.

    Listings are in order of publication: quarter, then 編號.  The values are
    the reason row's on the first listing (where it started); ``resume_date``
    is the one the last listing giving one published; the raw and data date
    are of that listing's answer (of the first one without a 恢復日)."""

    order = [
        (quarter, listing)
        for quarter in sorted(seen)
        for listing in sorted(seen[quarter]["listings"], key=lambda item: item[0])
    ]
    _first_quarter, first = order[0]
    resumes = [(quarter, listing[3]) for quarter, listing in order if listing[3]]
    resume_quarter, resume = resumes[-1] if resumes else (order[0][0], None)
    distinct = sorted({value for _quarter, value in resumes})
    answer = seen[resume_quarter]
    fields = {
        "exchange": "TWSE",
        "symbol": symbol,
        "name": seen[order[0][0]]["name"] or None,
        "start_date": date.fromisoformat(start),
        "resume_date": date.fromisoformat(resume) if resume else None,
        "financing_cut": first[1],
        "short_margin_raise": first[2],
        "reasons_json": [reason],
        "readable": True,
        # Per quarter: [編號, 融資, 融券, 恢復日, 累計融資, 累計融券] of each listing.
        "detail_json": {
            "seen": seen,
            **({"resume_conflict": distinct} if len(distinct) > 1 else {}),
        },
        "source": SOURCES["TWSE"],
        "data_as_of": date.fromisoformat(answer["end"]),
        "raw_payload_id": answer["raw"],
        "collected_at": datetime.fromisoformat(answer["collected_at"]),
    }
    return fields


def write_twse(
    db: Session,
    entries: list[Entry],
    answer: Answer,
    instruments: dict[str, int],
    stored: dict[str, MarginRatioAdjustment],
) -> Counter[str]:
    """Write one answer: a row a (code, reason, 起日); an undated 編號 a row of
    its own.  Each row keeps every listing of it by quarter (``seen``); this
    answer replaces its quarter's."""

    counts: Counter[str] = Counter()
    listings: dict[str, dict[str, Any]] = {}
    undated: dict[str, Entry] = {}
    for entry in entries:
        counts["entries"] += 1
        if not entry.dated:
            undated.setdefault(entry.listing_key, entry)
            continue
        for reason, start, resume, financing, short in entry.rows:
            if not start:
                continue
            counts["reason_rows"] += 1
            key = adjustment_key(entry.symbol, reason, start)
            item = listings.setdefault(
                key,
                {"symbol": entry.symbol, "reason": reason, "start": start, "rows": []},
            )
            item["rows"].append(
                [
                    entry.number,
                    financing,
                    short,
                    resume,
                    entry.financing_cut,
                    entry.short_margin_raise,
                ]
            )
            item.setdefault("name", entry.name)
    this_answer = {
        "end": answer.data_as_of.isoformat(),
        "raw": answer.raw.id,
        "collected_at": answer.raw.collected_at.isoformat(),
    }
    for key, item in listings.items():
        row = stored.get(key)
        seen = dict((row.detail_json or {}).get("seen", {})) if row else {}
        seen[answer.quarter] = {
            **this_answer,
            "name": item["name"],
            "listings": item["rows"],
        }
        fields = adjustment_fields(item["symbol"], item["reason"], item["start"], seen)
        fields["instrument_id"] = instruments.get(item["symbol"])
        result, stored[key] = _apply(db, row, key, fields)
        counts[result] += 1
    for key, entry in undated.items():
        counts["undated"] += 1
        fields = {
            "exchange": "TWSE",
            "instrument_id": instruments.get(entry.symbol),
            "symbol": entry.symbol,
            "name": entry.name or None,
            "start_date": None,
            "resume_date": None,
            "financing_cut": entry.financing_cut,
            "short_margin_raise": entry.short_margin_raise,
            "reasons_json": [],
            "readable": True,
            "detail_json": {
                "rows": entry.rows,
                "cumulative": [entry.financing_cut, entry.short_margin_raise],
            },
            "source": SOURCES["TWSE"],
            "data_as_of": answer.data_as_of,
            "raw_payload_id": answer.raw.id,
            "collected_at": answer.raw.collected_at,
        }
        result, stored[key] = _apply(db, stored.get(key), key, fields, keep=FIRST_SEEN)
        counts[result] += 1
    return counts


# --- the backfill -----------------------------------------------------------------------


def _taipei_day(moment: datetime) -> date:
    aware = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    return aware.astimezone(TAIPEI).date()


def _unit_run(db: Session, quarter: date, *, create: bool) -> IngestionRun | None:
    key = REQUEST_KEY.format(quarter=quarter_label(quarter))
    run = db.scalar(select(IngestionRun).where(IngestionRun.request_key == key))
    if run is None and create:
        run = IngestionRun(
            run_type=RUN_TYPE,
            source=SOURCES["TWSE"],
            run_date=quarter,
            status="running",
            request_key=key,
            data_as_of=quarter_label(quarter),
            metadata_json={},
        )
        db.add(run)
        db.flush()
    return run


def _done(run: IngestionRun | None, quarter: date) -> bool:
    """A quarter not to ask again: answered after it ended."""

    if run is None or run.status != "success":
        return False
    asked = (run.metadata_json or {}).get("asked_on")
    return bool(asked) and date.fromisoformat(asked) > quarter_end(quarter)


@dataclass
class _Twse:
    quarters: int = 0
    done_before: int = 0
    requested: int = 0
    reapplied: int = 0
    not_answered: int = 0
    success: int = 0
    failed: int = 0
    failed_quarters: list[dict[str, Any]] = field(default_factory=list)
    planned: list[str] = field(default_factory=list)
    counts: Counter[str] = field(default_factory=Counter)


def backfill_twse(
    db: Session,
    first: date,
    last: date,
    *,
    reapply: bool,
    dry_run: bool,
    max_requests: int | None,
    fetch: Callable[[str], Any],
    now: Callable[[], datetime],
    sleep: Callable[[float], None],
) -> tuple[dict[str, Any], int, str | None]:
    state = _Twse()
    instruments = _instruments(db, "TWSE")
    stored = {
        row.entry_key: row
        for row in db.scalars(
            select(MarginRatioAdjustment).where(
                MarginRatioAdjustment.source == SOURCES["TWSE"]
            )
        )
    }
    unmatched: Counter[str] = Counter()
    requests = 0
    failures_in_a_row = 0
    stopped: str | None = None
    today = _taipei_day(now())
    for quarter in quarters(first, last):
        label = quarter_label(quarter)
        state.quarters += 1
        run = _unit_run(db, quarter, create=False)
        if not reapply and _done(run, quarter):
            state.done_before += 1
            continue
        stored_raw = (run.metadata_json or {}).get("raw_payload_id") if run else None
        if reapply and stored_raw is None:
            state.not_answered += 1
            continue
        if dry_run:
            state.planned.append(label)
            continue
        if not reapply and max_requests is not None and requests >= max_requests:
            stopped = f"--max-requests {max_requests} reached"
            break
        url = request_url(quarter, today)
        end = min(quarter_end(quarter), today)
        run = _unit_run(db, quarter, create=True)
        raw: RawPayload | None = None
        asked_on: str | None = None
        try:
            if reapply:
                state.reapplied += 1
                raw = db.get(RawPayload, stored_raw)
                if raw is None:
                    raise OfficialDataError("the stored quarter has no raw payload")
                asked_on = (run.metadata_json or {}).get("asked_on")
                payload = read_raw(raw)
                data_as_of = date.fromisoformat(raw.data_as_of)
            else:
                while (wait := seconds_to_wait(now())) > 0:
                    sleep(wait)
                requests += 1
                state.requested += 1
                try:
                    payload = fetch(url)
                except Exception as exc:  # the source's failure, never a crash
                    failures_in_a_row += 1
                    raise OfficialDataError(f"request failed: {exc}") from exc
                failures_in_a_row = 0
                asked_on = _taipei_day(now()).isoformat()
                data_as_of = end
                captured = sources.capture_payload(
                    "twse", url, payload, end.isoformat()
                )
                raw = pipeline._upsert_raw_payload(db, run, captured)
                db.commit()  # the answer is kept even when it does not read
            entries = parse_bfib9u(payload)
            counts = write_twse(
                db,
                entries,
                Answer(label, data_as_of, raw),
                instruments,
                stored,
            )
        except OfficialDataError as exc:
            db.rollback()
            run = _unit_run(db, quarter, create=True)
            run.status = "failed"
            run.error = str(exc)
            run.finished_at = utcnow()
            metadata = {**(run.metadata_json or {}), "error": str(exc)}
            if raw is not None and raw.id is not None:
                metadata["raw_payload_id"] = raw.id
            if asked_on:
                metadata["asked_on"] = asked_on
            run.metadata_json = metadata
            db.commit()
            state.failed += 1
            if len(state.failed_quarters) < MAX_LISTED:
                state.failed_quarters.append({"quarter": label, "error": str(exc)})
            if failures_in_a_row >= ABORT_AFTER_FAILURES:
                stopped = f"{failures_in_a_row} failed requests in a row"
                break
            continue
        for entry in entries:
            if entry.symbol not in instruments:
                unmatched[entry.symbol] += 1
        run.status = "success"
        run.error = None
        run.records = counts["inserted"] + counts["updated"]
        run.finished_at = utcnow()
        run.metadata_json = {
            "raw_payload_id": raw.id,
            "asked_on": asked_on,
            "end": end.isoformat() if not reapply else raw.data_as_of,
            **dict(counts),
        }
        db.commit()
        state.success += 1
        state.counts.update(counts)
    result = {
        "quarters": state.quarters,
        "done_before": state.done_before,
        "requested": state.requested,
        "reapplied": state.reapplied,
        "not_answered": state.not_answered,
        "success": state.success,
        "failed": state.failed,
        "failed_quarters": state.failed_quarters,
        **({"planned": state.planned} if dry_run else {}),
        **{
            name: state.counts.get(name, 0)
            for name in (
                "entries",
                "reason_rows",
                "inserted",
                "updated",
                "unchanged",
                "undated",
            )
        },
        **_conflicts(stored.values()),
        "unmatched": len(unmatched),
        "unmatched_codes": sorted(unmatched)[:MAX_LISTED],
    }
    return result, requests, stopped


def _conflicts(rows: Iterable[MarginRatioAdjustment]) -> dict[str, Any]:
    """The TWSE rows (all stored, not only this run's) with two 恢復日."""

    found = [
        {
            "symbol": row.symbol,
            "reason": (row.reasons_json or [None])[0],
            "start": row.start_date.isoformat() if row.start_date else None,
            "resumes": (row.detail_json or {})["resume_conflict"],
        }
        for row in rows
        if "resume_conflict" in (row.detail_json or {})
    ]
    found.sort(key=lambda item: (item["symbol"], item["start"] or ""))
    return {"resume_conflicts": len(found), "conflicts": found[:MAX_CONFLICTS]}


def backfill_tpex(db: Session, *, dry_run: bool) -> dict[str, Any]:
    counts: Counter[str] = Counter()
    query = (
        select(
            MarginList.trading_date,
            MarginList.members_json,
            MarginList.raw_payload_id,
            MarginList.collected_at,
        )
        .where(MarginList.exchange == "TPEx")
        .order_by(MarginList.trading_date)
    )
    if dry_run:
        first = db.scalar(query.with_only_columns(MarginList.trading_date).limit(1))
        last = db.scalar(
            select(MarginList.trading_date)
            .where(MarginList.exchange == "TPEx")
            .order_by(MarginList.trading_date.desc())
            .limit(1)
        )
        return {
            "requests": 0,
            "lists": [
                first.isoformat() if first else None,
                last.isoformat() if last else None,
            ],
        }
    runs, days = tpex_runs(db.execute(query.execution_options(yield_per=200)), counts)
    instruments = _instruments(db, "TPEx")
    stored = {
        row.entry_key: row
        for row in db.scalars(
            select(MarginRatioAdjustment).where(
                MarginRatioAdjustment.source == SOURCES["TPEx"]
            )
        )
    }
    wanted: set[str] = set()
    unmatched: set[str] = set()
    notes: Counter[str] = Counter()
    for run in runs:
        key = f"{run.symbol}:{run.first.isoformat()}"
        wanted.add(key)
        fields = tpex_fields(run, days)
        fields["instrument_id"] = instruments.get(run.symbol)
        if fields["instrument_id"] is None:
            unmatched.add(run.symbol)
        if not run.note.readable:
            counts["unreadable"] += 1
            notes[run.note.text] += 1
        elif run.note.financing_cut is None:
            counts["no_value"] += 1
        if run.ended is None:
            counts["open"] += 1
        counts[_apply(db, stored.get(key), key, fields)[0]] += 1
    for key, row in stored.items():
        if key not in wanted:
            db.delete(row)
            counts["removed"] += 1
    db.commit()
    return {
        "requests": 0,
        "lists": [
            days[0].isoformat() if days else None,
            days[-1].isoformat() if days else None,
        ],
        "list_days": len(days),
        "runs": len(runs),
        **{
            name: counts.get(name, 0)
            for name in (
                "inserted",
                "updated",
                "unchanged",
                "removed",
                "open",
                "no_value",
                "unreadable",
                "days_readable",
                "days_unreadable",
            )
        },
        "unreadable_notes": dict(notes.most_common(MAX_LISTED)),
        "unmatched": len(unmatched),
        "unmatched_codes": sorted(unmatched)[:MAX_LISTED],
    }


def backfill(
    db: Session,
    first: date | None = None,
    last: date | None = None,
    *,
    feeds: list[str] | None = None,
    reapply: bool = False,
    dry_run: bool = False,
    max_requests: int | None = None,
    fetch: Callable[[str], Any] = fetch_official,
    now: Callable[[], datetime] = utcnow,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    names = feeds or list(FEEDS)
    unknown = [name for name in names if name not in FEEDS]
    if unknown:
        raise Refused(f"unknown feeds {unknown}; known: {list(FEEDS)}")
    first = first or FIRST_QUARTER
    last = last or quarter_of(_taipei_day(now()))
    if first < FIRST_QUARTER:
        raise Refused(f"--from is before {quarter_label(FIRST_QUARTER)} (no dates)")
    if last < first:
        raise Refused("--to is before --from")
    if last > quarter_of(_taipei_day(now())):
        raise Refused("--to is after this quarter")
    if max_requests is not None and max_requests < 1:
        raise Refused("--max-requests is below 1")
    for table in ("margin_ratio_adjustments", "margin_lists"):
        if not inspect(db.get_bind()).has_table(table):
            raise ValueError(f"{table} is missing: run init-db first")
    started = time.monotonic()
    outcome: dict[str, Any] = {
        "status": "success",
        "dry_run": dry_run,
        "range": [quarter_label(first), quarter_label(last)],
        "requests": 0,
        "stopped": None,
    }
    if "twse" in names:
        twse, requests, stopped = backfill_twse(
            db,
            first,
            last,
            reapply=reapply,
            dry_run=dry_run,
            max_requests=max_requests,
            fetch=fetch,
            now=now,
            sleep=sleep,
        )
        outcome.update(twse=twse, requests=requests, stopped=stopped)
        if dry_run:
            outcome["planned_requests"] = len(twse["planned"])
        if twse["failed"] or stopped:
            outcome["status"] = "partial"
    if "tpex" in names:
        print('{"tpex": "reading margin_lists"}', file=sys.stderr, flush=True)
        outcome["tpex"] = backfill_tpex(db, dry_run=dry_run)
    if dry_run:
        outcome["status"] = "dry_run"
    outcome["duration_seconds"] = round(time.monotonic() - started, 1)
    return outcome


def run_margin_ratio_backfill(
    first: str | None = None,
    last: str | None = None,
    *,
    feeds: list[str] | None = None,
    reapply: bool = False,
    dry_run: bool = False,
    max_requests: int | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """``worker.cli margin-ratio backfill``: refused (exit 2) off the research DB."""

    refused = research_refusal(db_path)
    if refused is not None:
        return {"status": "refused", "error": refused}
    try:
        start = parse_quarter(first) if first else None
        end = parse_quarter(last) if last else None
    except Refused as exc:
        return {"status": "refused", "error": str(exc)}
    from app.db import SessionLocal

    previous = sources.set_minimum_host_interval(REQUEST_INTERVAL_SECONDS)
    try:
        with SessionLocal() as db:
            try:
                return backfill(
                    db,
                    start,
                    end,
                    feeds=feeds,
                    reapply=reapply,
                    dry_run=dry_run,
                    max_requests=max_requests,
                )
            except Refused as exc:
                return {"status": "refused", "error": str(exc)}
            except ValueError as exc:
                db.rollback()
                return {"status": "failed", "error": str(exc)}
    finally:
        sources.set_minimum_host_interval(previous)
