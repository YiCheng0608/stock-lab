"""Commodity and energy prices of the research database (Issue #1559).

Two sources, never merged (#1555 回報 7646316061 第 1.1、1.2、3 節, 決定
7646474781; the user's conditions in #1 7646562862: the research database
only, never shown or passed on, the files never in the repo, the production
database the empty table and no schedule, and EIA named as the source):

* ``eia_spot``: the daily spot prices of U.S. Energy Information
  Administration's history files (``hist_xls``): WTI Cushing (``RWTC``), Brent
  (``RBRTE``) and Henry Hub (``RNGWHHD``).  Public domain; "Source: U.S. Energy
  Information Administration".  Sheet 2 ("Data 1") has a ``Sourcekey`` row, a
  ``Date`` row, then a day a row: the date as a spreadsheet serial and the
  price; a day with no price (Henry Hub 2018-01-05) is a row with the date
  only.
* ``dgbas_import_price``: 行政院主計總處's 進口物價基本分類指數 (按 HS, monthly),
  the 新台幣 (``pr0302a1m``) and the 美元 (``pr0301a1m``) files, 政府資料開放授權
  條款 第 1 版.  An ``<Obs>`` an item, month and type; only the 原始值 (the index)
  is kept, the 年增率 follows from it.  The series code is the currency and the
  item as the file names it without the base (``TWD:27能源礦產品``), the base in
  ``unit``.

A cell with no number is NULL with ``value_status`` ``blank``, never 0; a
negative price is kept (WTI 2020-04-20).  A text that is not a number fails
the file: nothing of it is written.

Versions (``vintage``): a row is one value of a series' period as known from a
day, the Taipei date its file was collected.  A value that has not changed
adds no row; a changed one adds a row of the new day and leaves the old one.
The first run's rows all have its day: the files carry only their latest
version, so the history before it is **not point-in-time**.  A file of the
same sha256 as the last stored one is not stored again.

Dates (``available_date``, the first day a study may use the value, known after
that TWSE session's close; ``available_rule`` names the rule):

* ``eia_wednesday_release``: the value of day D is released on the first
  Wednesday after D (U.S. Eastern, the files' ``Release Date``), late Taipei
  that night: the first TWSE session after that Wednesday.
* ``dgbas_after_10th_next_month``: the index of month M, the first TWSE
  session after the 10th of M + 1 (the release day not found, #1555 2.2).
* ``after_revision``: a changed value of a later day is not dated before the
  first session after the day it came, nor before its rule's date.

The sessions are the research DB's bars, else the stored calendar
(``io_tables.session_after``); NULL while neither knows it (before 2004 in the
research DB, or a session not yet known), filled by a later run with no row
added.

Manifest: one ``ingestion_runs`` row a file a day
(``commodity_prices:<file>:<Taipei date>``): a file stored that day is not
asked again.  ``reapply`` rereads the last stored raw of every file with no
request.  Requests: only the five URLs of ``FILES``, at least
``REQUEST_INTERVAL_SECONDS`` apart, one try each, none in the quiet times
(``governance_evaluations.Pacer``); ``ABORT_AFTER_FAILURES`` failed requests in
a row stop the run.  Each request is a line of the request log (Taipei time,
status, bytes, content type, URL).  Only on the research database
(``quarterly_xbrl.research_refusal``), holding maintenance mode (``worker.cli``).
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

from sqlalchemy import inspect, insert, select
from sqlalchemy.orm import Session

from app import config
from app.clock import utcnow
from app.models import CommodityPrice, IngestionRun, RawPayload
from worker import pipeline, sources
from worker.governance_evaluations import Pacer
from worker.io_tables import session_after
from worker.occupation_survey import read_xls
from worker.quarterly_xbrl import research_refusal
from worker.sbl_daytrade_backfill import read_raw
from worker.sources import OfficialDataError
from worker.tip_notices import unwrap_body, wrap_body

TAIPEI = ZoneInfo("Asia/Taipei")

EIA = "eia_spot"
DGBAS = "dgbas_import_price"
SOURCES = (EIA, DGBAS)
RUN_TYPE = "commodity_prices"
REQUEST_KEY = "commodity_prices:{key}:{day}"
# #1559 任務: a host at least 3.5 seconds apart.
REQUEST_INTERVAL_SECONDS = 3.6
REQUEST_TIMEOUT_SECONDS = 120.0
ABORT_AFTER_FAILURES = 3
MAX_FILE_BYTES = 64 * 1024 * 1024
USER_AGENT = "stock-lab-research/1.0"

VALUE = "value"
BLANK = "blank"

EIA_RULE = "eia_wednesday_release"
DGBAS_RULE = "dgbas_after_10th_next_month"
REVISION_RULE = "after_revision"

_DGBAS_DIR = "https://ws.dgbas.gov.tw/001/Upload/461/relfile/11525"


@dataclass(frozen=True)
class SourceFile:
    key: str
    url: str
    source: str
    raw_source: str  # raw_payloads.source and the raw directory
    series_code: str | None = None  # EIA: the file's Sourcekey
    series_name: str | None = None
    unit: str | None = None
    currency: str = "USD"


FILES = (
    SourceFile(
        "eia_rwtc",
        "https://www.eia.gov/dnav/pet/hist_xls/RWTCd.xls",
        EIA,
        "eia",
        "RWTC",
        "Cushing, OK WTI Spot Price FOB",
        "Dollars per Barrel",
    ),
    SourceFile(
        "eia_rbrte",
        "https://www.eia.gov/dnav/pet/hist_xls/RBRTEd.xls",
        EIA,
        "eia",
        "RBRTE",
        "Europe Brent Spot Price FOB",
        "Dollars per Barrel",
    ),
    SourceFile(
        "eia_rngwhhd",
        "https://www.eia.gov/dnav/ng/hist_xls/RNGWHHDd.xls",
        EIA,
        "eia",
        "RNGWHHD",
        "Henry Hub Natural Gas Spot Price",
        "Dollars per Million Btu",
    ),
    SourceFile(
        "dgbas_pr0302a1m",
        f"{_DGBAS_DIR}/230548/pr0302a1m.xml",
        DGBAS,
        "dgbas",
        currency="TWD",
    ),
    SourceFile(
        "dgbas_pr0301a1m",
        f"{_DGBAS_DIR}/230547/pr0301a1m.xml",
        DGBAS,
        "dgbas",
        currency="USD",
    ),
)
FILE_KEYS = tuple(f.key for f in FILES)
_BY_URL = {f.url: f for f in FILES}
CURRENCY_NAMES = {"TWD": "新台幣", "USD": "美元"}

OLE_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


class CommodityFileError(OfficialDataError):
    """A file of a source that does not read; nothing of it is written."""


class Refused(ValueError):
    """Arguments or a database the run refuses."""


def refused_url(url: str) -> str | None:
    """Why the run must not ask ``url``; None for the five files only."""

    return None if url in _BY_URL else f"{url}: not one of the files of FILES"


# --- the files ----------------------------------------------------------------------


@dataclass(frozen=True)
class Observation:
    series_code: str
    series_name: str
    unit: str
    currency: str
    frequency: str  # D or M
    period: str  # YYYY-MM-DD or YYYY-MM
    value: float | None
    value_status: str


@dataclass(frozen=True)
class ParsedFile:
    observations: list[Observation]
    release_date: str | None = None  # EIA: the files' Release Date


_NUMBER = re.compile(r"^-?\d+(\.\d+)?$")
EXCEL_EPOCH = date(1899, 12, 30)


def number(text: str, where: str) -> tuple[float | None, str]:
    """A cell's value and status: blank, or a finite number; else the file fails."""

    text = text.strip()
    if not text:
        return None, BLANK
    if not _NUMBER.match(text):
        raise CommodityFileError(f"{where}: {text!r} is not a number")
    value = float(text)
    if not math.isfinite(value):
        raise CommodityFileError(f"{where}: {text!r} is not finite")
    return value, VALUE


def parse_eia(spec: SourceFile, body: bytes) -> ParsedFile:
    """The days of an EIA history file, checked against its Sourcekey."""

    if not body.startswith(OLE_MAGIC):
        raise CommodityFileError(f"{spec.url}: not an xls file: {body[:8]!r}")
    sheets = read_xls(body)
    if len(sheets) < 2:
        raise CommodityFileError(f"{spec.url}: no Data 1 sheet")
    release = None
    for row in sheets[0]:
        cells = [c.strip() for c in row]
        if "Release Date:" in cells:
            at = cells.index("Release Date:")
            release = cells[at + 1] if at + 1 < len(cells) else None
    data = sheets[1]
    head = {row[0].strip(): row[1:] for row in data[:3] if row and row[0].strip()}
    key = (head.get("Sourcekey") or [""])[0].strip()
    if key != spec.series_code:
        raise CommodityFileError(
            f"{spec.url}: Sourcekey {key!r}, not {spec.series_code}"
        )
    title = (head.get("Date") or [""])[0].strip()
    if title != f"{spec.series_name} ({spec.unit})":
        raise CommodityFileError(f"{spec.url}: the series is {title!r}")
    seen: set[str] = set()
    out: list[Observation] = []
    for index, row in enumerate(data[3:], start=4):
        if not row or not any(cell.strip() for cell in row):
            continue
        serial = row[0].strip()
        if not re.fullmatch(r"\d+", serial):
            raise CommodityFileError(f"{spec.url} row {index}: date {serial!r}")
        day = (EXCEL_EPOCH + timedelta(days=int(serial))).isoformat()
        if day in seen:
            raise CommodityFileError(f"{spec.url}: {day} twice")
        seen.add(day)
        value, status = number(row[1] if len(row) > 1 else "", f"{spec.url} {day}")
        out.append(
            Observation(
                spec.series_code or "",
                spec.series_name or "",
                spec.unit or "",
                spec.currency,
                "D",
                day,
                value,
                status,
            )
        )
    if not out:
        raise CommodityFileError(f"{spec.url}: no day")
    return ParsedFile(out, release)


_ITEM = re.compile(r"^(.+?)\s*\(\s*指數基期\s*[：:]\s*(.+?)\s*\)$")
_MONTH = re.compile(r"^(\d{4})M(\d{2})$")
ORIGINAL = "原始值"


def parse_dgbas(spec: SourceFile, body: bytes) -> ParsedFile:
    """The 原始值 of every item and month of a 進口物價 XML."""

    try:
        root = ElementTree.fromstring(body)
    except ElementTree.ParseError as exc:
        raise CommodityFileError(f"{spec.url}: not XML: {exc}") from exc
    if root.tag != "DataSet":
        raise CommodityFileError(f"{spec.url}: the root is {root.tag}")
    title = root.get("Tab_NAME") or ""
    # The 新台幣 file writes 新臺幣.
    expected = f"({CURRENCY_NAMES[spec.currency]}計價)"
    if "進口物價" not in title or expected not in title.replace("臺", "台"):
        raise CommodityFileError(f"{spec.url}: the table is {title!r}")
    seen: set[tuple[str, str]] = set()
    out: list[Observation] = []
    for obs in root.iter("Obs"):

        def text(tag: str) -> str:
            found = obs.find(tag)
            return (found.text or "").strip() if found is not None else ""

        if text("TYPE") != ORIGINAL:
            continue
        item, period, freq = text("Item"), text("TIME_PERIOD"), text("FREQ")
        if freq != "M":
            raise CommodityFileError(f"{spec.url}: {item} {period} is FREQ {freq!r}")
        named = _ITEM.match(item)
        if named is None:
            raise CommodityFileError(f"{spec.url}: item {item!r} names no base")
        month = _MONTH.match(period)
        if month is None or not 1 <= int(month.group(2)) <= 12:
            raise CommodityFileError(f"{spec.url}: {item} period {period!r}")
        name, base = named.group(1), named.group(2)
        code = f"{spec.currency}:{name}"
        key = (code, period)
        if key in seen:
            raise CommodityFileError(f"{spec.url}: {code} {period} twice")
        seen.add(key)
        value, status = number(text("Item_VALUE"), f"{spec.url} {code} {period}")
        out.append(
            Observation(
                code,
                f"{name}（{CURRENCY_NAMES[spec.currency]}計價）",
                f"指數({base})",
                spec.currency,
                "M",
                f"{month.group(1)}-{month.group(2)}",
                value,
                status,
            )
        )
    if not out:
        raise CommodityFileError(f"{spec.url}: no 原始值")
    return ParsedFile(out)


def parse_file(spec: SourceFile, body: bytes) -> ParsedFile:
    return parse_eia(spec, body) if spec.source == EIA else parse_dgbas(spec, body)


# --- dates --------------------------------------------------------------------------


def eia_release_day(day: date) -> date:
    """The first Wednesday after ``day``."""

    ahead = (2 - day.weekday()) % 7
    return day + timedelta(days=ahead or 7)


def dgbas_rule_day(period: str) -> date:
    """The 10th of the month after ``period`` (YYYY-MM)."""

    year, month = int(period[:4]), int(period[5:7])
    return date(year + month // 12, month % 12 + 1, 10)


class Sessions:
    """The first TWSE session after a day, each day asked once."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.cache: dict[date, date | None] = {}

    def after(self, day: date) -> date | None:
        if day not in self.cache:
            self.cache[day] = session_after(self.db, day)
        return self.cache[day]


def rule_of(source: str) -> str:
    return EIA_RULE if source == EIA else DGBAS_RULE


def rule_date(sessions: Sessions, source: str, period: str) -> date | None:
    if source == EIA:
        return sessions.after(eia_release_day(date.fromisoformat(period)))
    return sessions.after(dgbas_rule_day(period))


def revision_date(
    sessions: Sessions, source: str, period: str, vintage: date
) -> date | None:
    """A changed value: not before its rule, nor before the day it came."""

    by_rule = rule_date(sessions, source, period)
    came = sessions.after(vintage)
    if by_rule is None or came is None:
        return None
    return max(by_rule, came)


def taipei(moment: datetime) -> datetime:
    """``moment`` in Taipei; a naive one is UTC (``app.clock.utcnow``), never
    the container's local time."""

    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(TAIPEI)


def vintage_of(raw: RawPayload) -> date:
    """The Taipei date ``raw`` was collected (``collected_at`` is naive UTC)."""

    return taipei(raw.collected_at).date()


# --- the database -------------------------------------------------------------------


def write_file(
    db: Session,
    spec: SourceFile,
    parsed: ParsedFile,
    raw: RawPayload,
    sessions: Sessions,
) -> dict[str, Any]:
    """Add the observations that are new or changed as of the raw's day; fill a
    date that has become known.  The counts."""

    vintage = vintage_of(raw)
    codes = sorted({o.series_code for o in parsed.observations})
    latest: dict[tuple[str, str], CommodityPrice] = {}
    for row in db.scalars(
        select(CommodityPrice).where(
            CommodityPrice.source == spec.source,
            CommodityPrice.series_code.in_(codes),
        )
    ):
        key = (row.series_code, row.period)
        if key not in latest or row.vintage > latest[key].vintage:
            latest[key] = row
    counts = dict.fromkeys(
        (
            "observations",
            "inserted",
            "revised",
            "unchanged",
            "same_day_changed",
            "older_than_stored",
            "dated",
            "pending_available",
            "blank",
        ),
        0,
    )
    new_rows: list[dict[str, Any]] = []
    for obs in parsed.observations:
        counts["observations"] += 1
        if obs.value_status == BLANK:
            counts["blank"] += 1
        key = (obs.series_code, obs.period)
        old = latest.get(key)
        same = (
            old is not None
            and old.value == obs.value
            and old.value_status == obs.value_status
        )
        if old is not None and same:
            counts["unchanged"] += 1
            if old.available_date is None:
                if old.available_rule == REVISION_RULE:
                    found = revision_date(
                        sessions, spec.source, obs.period, old.vintage
                    )
                else:
                    found = rule_date(sessions, spec.source, obs.period)
                if found is not None:
                    old.available_date = found
                    counts["dated"] += 1
                else:
                    counts["pending_available"] += 1
            continue
        if old is not None and vintage < old.vintage:
            # An older file read again after a newer one: it changes nothing.
            counts["older_than_stored"] += 1
            continue
        if old is not None and vintage == old.vintage:
            # Two files of one day: the day's value is the later file's.
            old.value, old.value_status = obs.value, obs.value_status
            old.raw_payload_id, old.collected_at = raw.id, raw.collected_at
            counts["same_day_changed"] += 1
            continue
        if old is None:
            rule = rule_of(spec.source)
            available = rule_date(sessions, spec.source, obs.period)
            counts["inserted"] += 1
        else:
            rule = REVISION_RULE
            available = revision_date(sessions, spec.source, obs.period, vintage)
            counts["revised"] += 1
        if available is None:
            counts["pending_available"] += 1
        new_rows.append(
            {
                "source": spec.source,
                "series_code": obs.series_code,
                "series_name": obs.series_name,
                "unit": obs.unit,
                "currency": obs.currency,
                "frequency": obs.frequency,
                "period": obs.period,
                "value": obs.value,
                "value_status": obs.value_status,
                "vintage": vintage,
                "available_date": available,
                "available_rule": rule,
                "raw_payload_id": raw.id,
                "collected_at": raw.collected_at,
            }
        )
    if new_rows:
        db.execute(insert(CommodityPrice), new_rows)
    counts["series"] = len(codes)
    counts["vintage"] = vintage.isoformat()
    counts["changed"] = (
        counts["inserted"] + counts["revised"] + counts["same_day_changed"]
    )
    return counts


def series_summary(parsed: ParsedFile) -> dict[str, dict[str, Any]]:
    """Each series' first and last period with a value, its observations, and
    its blank periods (up to ``MAX_LISTED``)."""

    out: dict[str, dict[str, Any]] = {}
    for obs in parsed.observations:
        entry = out.setdefault(
            obs.series_code,
            {"first": None, "last": None, "values": 0, "blank": [], "negative": []},
        )
        if obs.value_status == BLANK:
            if len(entry["blank"]) < MAX_LISTED:
                entry["blank"].append(obs.period)
            continue
        entry["values"] += 1
        entry["first"] = entry["first"] or obs.period
        entry["last"] = obs.period
        if obs.value is not None and obs.value < 0 and len(entry["negative"]) < 20:
            entry["negative"].append(obs.period)
    return out


MAX_LISTED = 200


# --- the run ------------------------------------------------------------------------


@dataclass(frozen=True)
class Answer:
    status: int
    body: bytes
    content_type: str = ""


def fetch_official(url: str) -> Answer:
    """One GET, no redirect followed; the status, body and content type."""

    import httpx

    why = refused_url(url)
    if why is not None:
        raise OfficialDataError(why)
    try:
        response = httpx.get(
            url,
            headers={"User-Agent": USER_AGENT},
            timeout=REQUEST_TIMEOUT_SECONDS,
            follow_redirects=False,
            verify=sources.official_tls_verify(url),
        )
    except httpx.HTTPError as exc:
        raise OfficialDataError(
            f"{url}: {sources.transport_failure_detail(exc)}"
        ) from exc
    return Answer(
        response.status_code, response.content, response.headers.get("content-type", "")
    )


def default_log() -> Path:
    return Path(config.DATA_DIR) / "commodity_prices" / "requests.log"


def require_table(db: Session) -> None:
    if not inspect(db.get_bind()).has_table(CommodityPrice.__tablename__):
        raise Refused(f"{CommodityPrice.__tablename__} is missing: run init-db first")


def _run(db: Session, key: str, day: date) -> IngestionRun:
    request_key = REQUEST_KEY.format(key=key, day=day.isoformat())
    run = db.scalar(select(IngestionRun).where(IngestionRun.request_key == request_key))
    if run is None:
        run = IngestionRun(
            run_type=RUN_TYPE,
            source=_by_key(key).source,
            run_date=day,
            status="running",
            request_key=request_key,
            data_as_of=day.isoformat(),
            metadata_json={},
        )
        db.add(run)
        # Committed: a failure later rolls back the rows, never the manifest.
        db.commit()
    return run


def _by_key(key: str) -> SourceFile:
    for spec in FILES:
        if spec.key == key:
            return spec
    raise Refused(f"unknown file {key!r}; one of {', '.join(FILE_KEYS)}")


def _finish(
    db: Session, run: IngestionRun, status: str, records: int, metadata: dict
) -> None:
    run.status = status
    run.error = metadata.get("error")
    run.records = records
    run.finished_at = utcnow()
    run.metadata_json = metadata
    db.commit()


def _last_stored(
    db: Session, spec: SourceFile
) -> tuple[IngestionRun, RawPayload] | None:
    """The latest successful run of a file that has a raw, and the raw."""

    runs = db.scalars(
        select(IngestionRun)
        .where(
            IngestionRun.run_type == RUN_TYPE,
            IngestionRun.request_key.like(f"commodity_prices:{spec.key}:%"),
            IngestionRun.status == "success",
        )
        .order_by(IngestionRun.run_date.desc(), IngestionRun.id.desc())
    )
    for run in runs:
        raw_id = (run.metadata_json or {}).get("raw_payload_id")
        raw = db.get(RawPayload, raw_id) if raw_id is not None else None
        if raw is not None:
            return run, raw
    return None


def body_of(raw: RawPayload) -> bytes:
    return unwrap_body(read_raw(raw))


def backfill(
    db: Session,
    *,
    files: list[str] | None = None,
    reapply: bool = False,
    max_requests: int | None = None,
    log_path: Path | None = None,
    fetch: Callable[[str], Answer] = fetch_official,
    now: Callable[[], datetime] = utcnow,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    """Each file of ``files`` (all by default): asked once a day, stored as raw
    unless its sha256 is the last stored one's, read and written.  ``reapply``:
    the last stored raw of each file again, no request."""

    if max_requests is not None and max_requests < 1:
        raise Refused("--max-requests must be 1 or more")
    specs = [_by_key(key) for key in files] if files else list(FILES)
    require_table(db)
    started = time.monotonic()
    log_path = log_path or default_log()
    pacer = Pacer(now, sleep, monotonic, REQUEST_INTERVAL_SECONDS)
    sessions = Sessions(db)
    requests = 0
    failures_in_a_row = 0
    aborted: str | None = None
    result: dict[str, Any] = {
        "files": {},
        "failed": [],
        "requested": 0,
        "stored": 0,
        "same_sha256": 0,
        "reused_today": 0,
        "reapplied": 0,
        "observations": 0,
        "inserted": 0,
        "revised": 0,
        "unchanged": 0,
        "same_day_changed": 0,
        "older_than_stored": 0,
        "dated": 0,
        "pending_available": 0,
    }

    def log(status: int, size: int, kind: str, url: str, error: str = "") -> None:
        stamp = taipei(now()).strftime("%Y-%m-%d %H:%M:%S")
        line = f"{stamp} {status:03d} {size} {kind or '-'} {url}"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(line + (f" {error}" if error else "") + "\n")

    def request(url: str) -> bytes:
        nonlocal requests, failures_in_a_row, aborted
        why = refused_url(url)
        if why is not None:
            raise CommodityFileError(why)  # never asked
        pacer.before()
        requests += 1
        try:
            answer = fetch(url)
        except Exception as exc:  # the source's failure, never a crash
            log(0, 0, "", url, str(exc).replace("\n", " "))
            failures_in_a_row += 1
            if failures_in_a_row >= ABORT_AFTER_FAILURES:
                aborted = f"{failures_in_a_row} failed requests in a row"
            raise OfficialDataError(f"request failed: {exc}") from exc
        log(answer.status, len(answer.body), answer.content_type, url)
        if answer.status != 200 or len(answer.body) > MAX_FILE_BYTES:
            failures_in_a_row += 1
            if failures_in_a_row >= ABORT_AFTER_FAILURES:
                aborted = f"{failures_in_a_row} failed requests in a row"
            raise OfficialDataError(
                f"{url} answered {answer.status} ({len(answer.body)} bytes)"
            )
        failures_in_a_row = 0
        return answer.body

    def write(spec: SourceFile, raw: RawPayload, run: IngestionRun | None) -> None:
        try:
            body = body_of(raw)
            parsed = parse_file(spec, body)
            counts = write_file(db, spec, parsed, raw, sessions)
        except OfficialDataError as exc:
            db.rollback()
            if run is not None:
                _finish(
                    db,
                    run,
                    "failed",
                    0,
                    {**(run.metadata_json or {}), "error": str(exc)},
                )
            result["failed"].append({"file": spec.key, "error": str(exc)})
            return
        db.commit()
        summary = series_summary(parsed)
        entry = {
            "raw_payload_id": raw.id,
            "file_sha256": hashlib.sha256(body).hexdigest(),
            "release_date": parsed.release_date,
            **counts,
        }
        if run is not None:
            _finish(
                db,
                run,
                "success",
                counts["changed"],
                {**(run.metadata_json or {}), **entry, "series_summary": summary},
            )
        result["files"][spec.key] = {**entry, "series": summary}
        for name in (
            "observations",
            "inserted",
            "revised",
            "unchanged",
            "same_day_changed",
            "older_than_stored",
            "dated",
            "pending_available",
        ):
            result[name] += counts[name]

    today = taipei(now()).date()
    for spec in specs:
        if aborted:
            break
        if reapply:
            stored = _last_stored(db, spec)
            if stored is None:
                result["failed"].append({"file": spec.key, "error": "no stored raw"})
                continue
            result["reapplied"] += 1
            write(spec, stored[1], None)
            continue
        run = db.scalar(
            select(IngestionRun).where(
                IngestionRun.request_key
                == REQUEST_KEY.format(key=spec.key, day=today.isoformat())
            )
        )
        metadata = (run.metadata_json or {}) if run is not None else {}
        ok = run is not None and run.status == "success"
        raw_id = metadata.get("raw_payload_id") if ok else None
        raw = db.get(RawPayload, raw_id) if raw_id is not None else None
        if raw is not None:
            # Asked today already: read again, no request.
            result["reused_today"] += 1
            write(spec, raw, run)
            continue
        if max_requests is not None and requests >= max_requests:
            # Before the manifest row: a stop leaves no run "running".
            aborted = f"--max-requests {max_requests} reached"
            break
        run = _run(db, spec.key, today)
        try:
            result["requested"] += 1
            body = request(spec.url)
            digest = hashlib.sha256(body).hexdigest()
            parse_file(spec, body)  # an error page with a 200 is not stored
            last = _last_stored(db, spec)
            if (
                last is not None
                and last[0].id != run.id
                and ((last[0].metadata_json or {}).get("file_sha256") == digest)
            ):
                raw = last[1]
                result["same_sha256"] += 1
                stored_now = False
            else:
                captured = sources.capture_payload(
                    spec.raw_source,
                    spec.url,
                    wrap_body(spec.url, body),
                    today.isoformat(),
                    collected_at=now(),
                )
                raw = pipeline._upsert_raw_payload(db, run, captured)
                db.commit()
                result["stored"] += 1
                stored_now = True
        except OfficialDataError as exc:
            db.rollback()
            _finish(db, run, "failed", 0, {"url": spec.url, "error": str(exc)})
            result["failed"].append({"file": spec.key, "error": str(exc)})
            continue
        run.metadata_json = {
            "url": spec.url,
            "raw_payload_id": raw.id,
            "file_sha256": digest,
            "bytes": len(body),
            "stored": stored_now,
        }
        db.commit()
        write(spec, raw, run)
    result["requests"] = requests
    result["aborted"] = aborted
    result["waited_seconds"] = round(pacer.waited, 1)
    result["request_log"] = str(log_path)
    result["changed"] = (
        result["inserted"] + result["revised"] + result["same_day_changed"]
    )
    result["status"] = "partial" if result["failed"] or aborted else "success"
    result["duration_seconds"] = round(time.monotonic() - started, 1)
    return result


def run_commodity_backfill(
    *,
    files: list[str] | None = None,
    reapply: bool = False,
    max_requests: int | None = None,
    log_path: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """``worker.cli commodity-prices backfill``: refused off the research DB."""

    refused = research_refusal(db_path)
    if refused is not None:
        return {"status": "refused", "error": refused}
    from app.db import SessionLocal

    with SessionLocal() as db:
        try:
            return backfill(
                db,
                files=files,
                reapply=reapply,
                max_requests=max_requests,
                log_path=Path(log_path) if log_path else None,
            )
        except Refused as exc:
            db.rollback()
            return {"status": "refused", "error": str(exc)}


# --- the map of the input-output tables' raw-material rows --------------------------

# tools/research/commodity_io_map.json (beside io_sector_map.json): each
# raw-material product row of the two editions of the input-output tables -> the
# import price series whose log changes, weighted, stand for its price.
IO_MAP = Path(__file__).resolve().parents[2] / "tools/research/commodity_io_map.json"
WEIGHT_TOLERANCE = 1e-9


def load_io_map(path: Path = IO_MAP) -> dict[str, dict[str, dict[str, float]]]:
    """{product set: {row code: {series code: weight}}}, checked: each row of a
    set is mapped, unmapped or another row, once, with a reason; the weights are
    positive and add up to 1; a series is of the map's source.  Raises
    ValueError when the map does not hold together."""

    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("source") != DGBAS:
        raise ValueError(f"the map's source is {data.get('source')!r}, not {DGBAS}")
    known = set(data["series"])
    for code, entry in data["series"].items():
        if not entry.get("reason"):
            raise ValueError(f"series {code} has no reason")
    result: dict[str, dict[str, dict[str, float]]] = {}
    for name, product_set in data["product_sets"].items():
        rows = product_set["rows"]
        mapped = product_set["mapped"]
        unmapped = product_set["unmapped"]
        others = product_set["other_rows"]["codes"]
        if not product_set["other_rows"].get("reason"):
            raise ValueError(f"{name}: other_rows has no reason")
        listed = [*mapped, *unmapped, *others]
        twice = sorted({c for c in listed if listed.count(c) > 1})
        if twice:
            raise ValueError(f"{name}: rows listed twice {twice}")
        if set(listed) != set(rows):
            missing = sorted(set(rows) - set(listed))
            extra = sorted(set(listed) - set(rows))
            raise ValueError(f"{name}: rows missing {missing}, not rows {extra}")
        out: dict[str, dict[str, float]] = {}
        for code, entry in mapped.items():
            if not entry.get("reason"):
                raise ValueError(f"{name} {code} has no reason")
            weights = entry["series"]
            unknown = sorted(set(weights) - known)
            if unknown:
                raise ValueError(f"{name} {code} names unknown series {unknown}")
            if not weights or any(w <= 0 for w in weights.values()):
                raise ValueError(f"{name} {code} has a weight that is not positive")
            if abs(sum(weights.values()) - 1) > WEIGHT_TOLERANCE:
                raise ValueError(f"{name} {code}'s weights do not add up to 1")
            out[code] = dict(weights)
        for code, entry in unmapped.items():
            if not entry.get("reason"):
                raise ValueError(f"{name} unmapped {code} has no reason")
        result[name] = out
    return result
