"""The stored MOPS ``t05st02`` lists of the research DB, reread (Issues #1273, #1277).

``worker.mops_events`` asks ``t05st02`` one query date at a time and keeps the
raw answer (``raw_payloads``, ``source`` mops).  ``decisions backfill``
(``worker.board_decisions``) and ``events reread`` (``worker.events_reread``)
read those answers again, sending no request; this module is what they share:

- **The list** (``parse_list``): every row, all markets.  ``marketKind`` is the
  market of the day of the query, not of the announcement: a delisted
  company's old announcements are ``pub`` (#1270, #1274).  A capture not
  ``code`` 200 (other than 406 查無相符資料, an empty list), without the known
  columns, with a row not dated the query date or the day before, without
  ``marketKind`` or an integer ``serialNumber`` cannot be trusted.
- **The captures of a date** (``stored_captures``, ``read_day``): a capture
  whose file is not in this volume (the seed rows, 2026-08-03 onwards) is read
  from the fallback directory (the production volume's ``raw`` mounted
  read-only), as ``trade-count reread`` reads it.  One whose file is in
  neither is left out when another capture of the date reads; none readable,
  a file that is not its SHA-256 or a list that cannot be trusted fails the
  date.
- **Instrument** (``Matcher``): the code and the 發言日期 within an
  instrument's bars (``stock``／``ipo``, any exchange: the old board's
  instrument before a transfer), ``slack_days`` either side when no range holds
  it; the ranges of ``tools/research/bar_exclusions.json``'s ``code_reuse``
  entries get no instrument (``code_reuse``).
- **Manifest** (``unit_run``): one ``ingestion_runs`` row a query date and
  command, so a stopped run resumes.
"""

from __future__ import annotations

import json
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import IngestionRun, Instrument, MarketBar, RawPayload
from app.raw_paths import legacy_relative, payload_file, raw_dir, raw_file_exists
from worker.mops_events import MOPS_EVENT_LIST_ENDPOINT, RAW_SOURCE
from worker.sources import OfficialDataError, parse_roc_date
from worker.valuation_backfill import read_raw

SOURCE = "mops_t05st02"
EXPECTED_TITLES = ("發言日期", "發言時間", "公司代號", "公司名稱", "主旨")
EMPTY_CODE = 406
EMPTY_MESSAGE = "查無相符資料"
INSTRUMENT_TYPES = ("stock", "ipo")
# An announcement up to this many days outside an instrument's bars still goes
# to it when no instrument's bars hold its date (a decision a few days before
# the first bar or after the last); ``Matcher(slack_days=...)``.
SLACK_DAYS = 7
MAX_LISTED = 20
EXCLUSIONS_PATH = (
    Path(__file__).resolve().parents[2] / "tools" / "research" / "bar_exclusions.json"
)

ListKey = tuple[str, date, str, int]


# --- the stored list ----------------------------------------------------------------


@dataclass(frozen=True)
class ListRow:
    symbol: str
    announced_date: date
    announced_time: str
    serial_number: int
    title: str
    market_kind: str
    # As listed, for the events' details (``worker.mops_events.parse_event_list``).
    company: str = field(default="", compare=False)
    announced_text: str = field(default="", compare=False)
    enter_date: Any = field(default=None, compare=False)

    @property
    def key(self) -> ListKey:
        return (
            self.symbol,
            self.announced_date,
            self.announced_time,
            self.serial_number,
        )


def list_clock(value: Any) -> str | None:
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
        clock = list_clock(row[1])
        symbol = str(row[2] or "").strip()
        title = str(row[4] or "")
        if clock is None:
            raise OfficialDataError(f"t05st02 {day}: 發言時間 {row[1]!r}")
        if not symbol or not title.strip():
            raise OfficialDataError(f"t05st02 {day}: a row without code or subject")
        parsed.append(
            ListRow(
                symbol,
                announced,
                clock,
                serial,
                title,
                str(market),
                company=str(row[3] or ""),
                announced_text=str(row[0]),
                enter_date=parameters.get("enterDate"),
            )
        )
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

    def __init__(
        self, db: Session, reuse: Iterable[Reuse], *, slack_days: int = SLACK_DAYS
    ) -> None:
        self.slack_days = slack_days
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
                Span(instrument_id, exchange, as_day(first), as_day(last))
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
            near = [span for span in spans if distance[span] <= self.slack_days]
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


def as_day(value: Any) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


# --- the run --------------------------------------------------------------------


def stored_captures(
    db: Session, start: date, end: date
) -> dict[date, list[RawPayload]]:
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


def unit_run(db: Session, day: date, run_type: str, request_key: str) -> IngestionRun:
    """The command's run of the query date (``request_key`` holds ``{day}``)."""

    key = request_key.format(day=day.isoformat())
    run = db.scalar(select(IngestionRun).where(IngestionRun.request_key == key))
    if run is None:
        run = IngestionRun(
            run_type=run_type,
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


def file_present(raw: RawPayload, fallback: Path | None) -> bool:
    """A file for the capture here or under FALLBACK (the paths ``read_raw`` tries)."""

    if not raw.payload_path:
        return False
    primary = payload_file(raw.payload_path)
    if raw_file_exists(primary):
        return True
    if fallback is None:
        return False
    relative: PurePosixPath | None = legacy_relative(raw.payload_path)
    if relative is None:
        try:
            relative = PurePosixPath(primary.relative_to(raw_dir()).as_posix())
        except ValueError:
            return False
    return raw_file_exists(fallback.joinpath(*relative.parts))


def read_day(
    captures: list[RawPayload],
    day: date,
    fallback: Path | None,
    read: Counter[str],
    missing: list[int],
) -> dict[ListKey, tuple[ListRow, int]]:
    """The date's rows, each with the first capture holding it.

    A capture whose file is in neither volume is left out (its id goes to
    ``missing``) when another capture of the date reads: the lists of a date are
    asked again later and hold what an earlier one did (2023-11-22: the two
    readable of three are the same 173 rows, #1280).  None readable fails the date;
    a file that is there but not its SHA-256, or a list that cannot be trusted,
    fails it too.
    """

    rows: dict[ListKey, tuple[ListRow, int]] = {}
    absent = []
    for raw in captures:
        if not file_present(raw, fallback):
            absent.append(raw.id)
            continue
        from_volume = raw_file_exists(payload_file(raw.payload_path))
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


def gaps(days: list[date], start: date, end: date) -> list[dict[str, Any]]:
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


def progress(month: str, values: dict[str, Any], started: float) -> None:
    """One line a month on stderr; stdout keeps the one JSON result."""

    print(
        json.dumps(
            {"month": month, **values, "seconds": round(time.monotonic() - started, 1)}
        ),
        file=sys.stderr,
        flush=True,
    )
