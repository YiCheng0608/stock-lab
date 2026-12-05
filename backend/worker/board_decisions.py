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
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import (
    CorporateDecision,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
)
from app.raw_paths import legacy_relative, payload_file, raw_dir
from worker.mops_events import MOPS_EVENT_LIST_ENDPOINT, RAW_SOURCE
from worker.quarterly_xbrl import research_refusal
from worker.sources import OfficialDataError, parse_roc_date
from worker.valuation_backfill import read_raw

SOURCE = "mops_t05st02"
RUN_TYPE = "board_decisions_day"
REQUEST_KEY = "board_decisions:{day}"
EXPECTED_TITLES = ("發言日期", "發言時間", "公司代號", "公司名稱", "主旨")
EMPTY_CODE = 406
EMPTY_MESSAGE = "查無相符資料"
INSTRUMENT_TYPES = ("stock", "ipo")
# An announcement up to this many days outside an instrument's bars still goes
# to it when no instrument's bars hold its date (a decision a few days before
# the first bar or after the last).
SLACK_DAYS = 7
MAX_LISTED = 20
EXCLUSIONS_PATH = (
    Path(__file__).resolve().parents[2] / "tools" / "research" / "bar_exclusions.json"
)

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


# --- the stored list ----------------------------------------------------------------


@dataclass(frozen=True)
class ListRow:
    symbol: str
    announced_date: date
    announced_time: str
    serial_number: int
    title: str
    market_kind: str

    @property
    def key(self) -> tuple[str, date, str, int]:
        return (
            self.symbol,
            self.announced_date,
            self.announced_time,
            self.serial_number,
        )


def _clock(value: Any) -> str | None:
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    if len(digits) not in {5, 6}:
        return None
    digits = digits.zfill(6)
    return f"{digits[:2]}:{digits[2:4]}:{digits[4:]}"


def parse_list(payload: Any, query_date: date) -> list[ListRow]:
    """Every row of one stored ``t05st02`` answer, all markets; raise when it
    cannot be trusted.  406 查無相符資料 is an empty list."""

    day = query_date.isoformat()
    if not isinstance(payload, dict):
        raise OfficialDataError(f"t05st02 {day}: the capture is not an object")
    if payload.get("code") == EMPTY_CODE and payload.get("message") == EMPTY_MESSAGE:
        return []
    if payload.get("code") != 200:
        raise OfficialDataError(
            f"t05st02 {day}: code={payload.get('code')!r} "
            f"message={payload.get('message')!r}"
        )
    result = payload.get("result")
    rows = result.get("data") if isinstance(result, dict) else None
    titles = result.get("titles") if isinstance(result, dict) else None
    if not isinstance(rows, list) or not isinstance(titles, list):
        raise OfficialDataError(f"t05st02 {day}: no result table")
    names = tuple(
        str(item.get("main")) if isinstance(item, dict) else "" for item in titles
    )
    if names[: len(EXPECTED_TITLES)] != EXPECTED_TITLES:
        raise OfficialDataError(f"t05st02 {day}: columns changed: {names!r}")
    allowed = {query_date, query_date - timedelta(days=1)}
    parsed = []
    for row in rows:
        if not isinstance(row, list) or len(row) < 6 or not isinstance(row[5], dict):
            raise OfficialDataError(f"t05st02 {day}: a malformed row")
        parameters = row[5].get("parameters")
        if not isinstance(parameters, dict):
            raise OfficialDataError(f"t05st02 {day}: a row without parameters")
        market = parameters.get("marketKind")
        serial = parameters.get("serialNumber")
        if not market:
            raise OfficialDataError(f"t05st02 {day}: a row without marketKind")
        if isinstance(serial, bool) or not isinstance(serial, int):
            raise OfficialDataError(
                f"t05st02 {day}: serialNumber {serial!r} is not an integer"
            )
        try:
            announced = parse_roc_date(row[0])
        except (OfficialDataError, ValueError, TypeError) as exc:
            raise OfficialDataError(f"t05st02 {day}: 發言日期 {row[0]!r}") from exc
        if announced not in allowed:
            raise OfficialDataError(f"t05st02 {day}: 發言日期 {row[0]!r}")
        clock = _clock(row[1])
        symbol = str(row[2] or "").strip()
        title = str(row[4] or "")
        if clock is None:
            raise OfficialDataError(f"t05st02 {day}: 發言時間 {row[1]!r}")
        if not symbol or not title.strip():
            raise OfficialDataError(f"t05st02 {day}: a row without code or subject")
        parsed.append(ListRow(symbol, announced, clock, serial, title, str(market)))
    return parsed


# --- instruments ----------------------------------------------------------------


@dataclass(frozen=True)
class Reuse:
    """A ``code_reuse`` range of ``bar_exclusions.json``: no instrument there."""

    exchange: str
    symbol: str
    first: date | None
    last: date
    old_company_last: date


def load_reuse(path: Path = EXCLUSIONS_PATH) -> tuple[Reuse, ...]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("version") != 1:
        raise ValueError(f"{path}: version {data.get('version')!r}, expected 1")
    out = []
    for entry in data["entries"]:
        if entry.get("reason") != "code_reuse":
            continue
        first = entry.get("first")
        out.append(
            Reuse(
                entry["exchange"],
                entry["symbol"],
                date.fromisoformat(first) if first else None,
                date.fromisoformat(entry["last"]),
                date.fromisoformat(entry["old_company_last"]),
            )
        )
    return tuple(out)


@dataclass(frozen=True)
class Span:
    instrument_id: int
    exchange: str
    first: date
    last: date


class Matcher:
    """Code and date to an instrument (``match``)."""

    def __init__(self, db: Session, reuse: Iterable[Reuse]) -> None:
        self.spans: dict[str, list[Span]] = defaultdict(list)
        for instrument_id, exchange, symbol, first, last in db.execute(
            select(
                Instrument.id,
                Instrument.exchange,
                Instrument.symbol,
                func.min(MarketBar.trading_date),
                func.max(MarketBar.trading_date),
            )
            .join(MarketBar, MarketBar.instrument_id == Instrument.id)
            .where(Instrument.instrument_type.in_(INSTRUMENT_TYPES))
            .group_by(Instrument.id)
        ):
            self.spans[symbol].append(
                Span(instrument_id, exchange, _day(first), _day(last))
            )
        # A code_reuse range applies when the database holds the old company:
        # a bar of the instrument on or before old_company_last (as
        # tools/research/research_report.excluded_ranges).
        self.reuse: dict[int, list[tuple[date, date]]] = defaultdict(list)
        for item in reuse:
            for span in self.spans.get(item.symbol, []):
                if span.exchange == item.exchange and span.first <= (
                    item.old_company_last
                ):
                    self.reuse[span.instrument_id].append(
                        (item.first or date.min, item.last)
                    )

    def match(self, symbol: str, day: date) -> tuple[int | None, str]:
        """(instrument id, how): ``matched``, ``code_reuse``, ``ambiguous`` or
        ``unmatched``."""

        spans = self.spans.get(symbol, [])
        inside = [span for span in spans if span.first <= day <= span.last]
        if not inside:
            distance = {
                span: (span.first - day).days
                if day < span.first
                else ((day - span.last).days)
                for span in spans
            }
            near = [span for span in spans if distance[span] <= SLACK_DAYS]
            if near:
                closest = min(distance[span] for span in near)
                inside = [span for span in near if distance[span] == closest]
        if not inside:
            return None, "unmatched"
        if len(inside) > 1:
            return None, "ambiguous"
        span = inside[0]
        if any(
            first <= day <= last
            for first, last in self.reuse.get(span.instrument_id, [])
        ):
            return None, "code_reuse"
        return span.instrument_id, "matched"


def _day(value: Any) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


# --- the run --------------------------------------------------------------------


def _captures(db: Session, start: date, end: date) -> dict[date, list[RawPayload]]:
    rows = db.scalars(
        select(RawPayload)
        .where(
            RawPayload.source == RAW_SOURCE,
            RawPayload.endpoint == MOPS_EVENT_LIST_ENDPOINT,
            RawPayload.data_as_of >= start.isoformat(),
            RawPayload.data_as_of <= end.isoformat(),
        )
        .order_by(RawPayload.data_as_of, RawPayload.collected_at, RawPayload.id)
    ).all()
    out: dict[date, list[RawPayload]] = defaultdict(list)
    for raw in rows:
        out[date.fromisoformat(str(raw.data_as_of)[:10])].append(raw)
    return out


def _unit_run(db: Session, day: date) -> IngestionRun:
    key = REQUEST_KEY.format(day=day.isoformat())
    run = db.scalar(select(IngestionRun).where(IngestionRun.request_key == key))
    if run is None:
        run = IngestionRun(
            run_type=RUN_TYPE,
            source=SOURCE,
            run_date=day,
            status="running",
            request_key=key,
            data_as_of=day.isoformat(),
            metadata_json={},
        )
        db.add(run)
        db.flush()
    return run


def _file_present(raw: RawPayload, fallback: Path | None) -> bool:
    """A file for the capture here or under FALLBACK (the paths ``read_raw`` tries)."""

    if not raw.payload_path:
        return False
    primary = payload_file(raw.payload_path)
    if primary.is_file():
        return True
    if fallback is None:
        return False
    relative: PurePosixPath | None = legacy_relative(raw.payload_path)
    if relative is None:
        try:
            relative = PurePosixPath(primary.relative_to(raw_dir()).as_posix())
        except ValueError:
            return False
    return fallback.joinpath(*relative.parts).is_file()


def _read(
    captures: list[RawPayload],
    day: date,
    fallback: Path | None,
    read: Counter[str],
    missing: list[int],
) -> dict[tuple[str, date, str, int], tuple[ListRow, int]]:
    """The date's rows, each with the first capture holding it.

    A capture whose file is in neither volume is left out (its id goes to
    ``missing``) when another capture of the date reads: the lists of a date are
    asked again later and hold what an earlier one did (2023-11-22: the two
    readable of three are the same 173 rows, #1280).  None readable fails the date;
    a file that is there but not its SHA-256, or a list that cannot be trusted,
    fails it too.
    """

    rows: dict[tuple[str, date, str, int], tuple[ListRow, int]] = {}
    absent = []
    for raw in captures:
        if not _file_present(raw, fallback):
            absent.append(raw.id)
            continue
        from_volume = payload_file(raw.payload_path).is_file()
        payload = read_raw(raw, fallback)
        read["volume" if from_volume else "fallback"] += 1
        for row in parse_list(payload, day):
            rows.setdefault(row.key, (row, raw.id))
    if absent and len(absent) == len(captures):
        raise OfficialDataError(
            f"t05st02 {day.isoformat()}: no file of raw payloads {absent}"
        )
    missing.extend(absent)
    return rows


def _write_day(
    db: Session,
    day: date,
    rows: dict[tuple[str, date, str, int], tuple[ListRow, int]],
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


def _gaps(days: list[date], start: date, end: date) -> list[dict[str, Any]]:
    """The longest runs of calendar days without a capture, longest first."""

    runs = []
    previous = start - timedelta(days=1)
    for day in [*days, end + timedelta(days=1)]:
        if (day - previous).days > 1:
            first = previous + timedelta(days=1)
            last = day - timedelta(days=1)
            runs.append(
                {
                    "first": first.isoformat(),
                    "last": last.isoformat(),
                    "days": (last - first).days + 1,
                }
            )
        previous = day
    return sorted(runs, key=lambda item: (-item["days"], item["first"]))[:5]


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
    by_day = _captures(db, start, end)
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
        run = _unit_run(db, day)
        if run.status == "success" and not reapply:
            totals["done_before"] += 1
            db.commit()
            continue
        captures = by_day[day]
        absent: list[int] = []
        try:
            rows = _read(captures, day, fallback, read, absent)
        except OfficialDataError as exc:
            db.rollback()
            run = _unit_run(db, day)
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
        "longest_gaps": _gaps(sorted(by_day), start, end),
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
