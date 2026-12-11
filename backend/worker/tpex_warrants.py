"""TPEx warrants of the research database: each warrant's underlying and life,
and each underlying's daily warrant trading (Issue #1443).

``worker.cli warrants backfill`` rereads the stored TPEx ``dailyQuotes``
captures (``sources.TPEX_HISTORY_API``, no request) from ``FIRST_DATE``: the
「上櫃股票行情」 table has the warrants' rows too (code ``7`` and five digits
or letters, ``P``／``U`` a put), which the bar parser never keeps (#1428 回報
7572003319 第 1 節).  A capture whose file is not in this volume (2024-09-30
onwards) is read from ``--fallback-raw-dir`` (the production volume's ``raw``,
read-only), as ``valuation_backfill.read_raw`` finds it.

- **A warrant** (``warrants``) is a code from the day it is first listed to
  the last day it is: a code listed on a session that was not on the session
  before (the last earlier capture with warrant rows) starts a new warrant, so
  a reused code is two warrants (``symbol``, ``first_date``).  A code back
  under the name of its last warrant (its underlying suspended a few days, say)
  is that warrant, continued: the name has the issuer and serials.  The name, kind
  and units issued are those of the first day.  A warrant already on the
  capture before ``FIRST_DATE`` has ``listed_before`` (its first day is the
  range's, not its listing).
- **The underlying** (``RULE_VERSION``): a name of 2016-07 on is 「標的簡稱＋
  發行商＋2 碼＋購／售／牛／熊／展＋2 碼」(``NAME_PATTERN``); one before (「永豐U8」)
  names no underlying (``old_name_format``).  The issuer is the body's last 2
  characters (``ISSUER_LENGTH``), the short name the rest, which may be cut
  (凌陽創新 is 「凌陽創」).  It is looked up in the day's TPEx and TWSE names (the
  capture's other rows, the names of then; the TWSE quote capture the day's
  TWSE bars cite, whose old ``MI_INDEX`` pages give today's names, so a TWSE
  underlying renamed since is not found or, its old name another's now, found
  wrong; a 「-KY」 name also without it): the name equal to it
  (``name_equal``), else the one name starting with it (``name_prefix``).  No
  name of the day being or starting with it, the current ``tpex_warrant_issue`` table (one request, kept as raw; a
  rerun reads it back) gives the code: a warrant there of the same 標的＋發行商
  (``issue_name``), else the underlying name there equal to it or the one
  starting with it (``issue_underlying``).  Two codes, of the day's names or
  of the issue table, are ``ambiguous_name`` (never a guess: today's table does
  not pick one of the day's two).  The code is the
  instrument whose bars span the day (either exchange); none or two is
  ``no_instrument``／``ambiguous_instrument``, nothing ``no_name_match``:
  ``instrument_id`` NULL and the reason kept.  ``underlying_name`` is the short
  name.  v1 (#1443) took the longest name the body starts with leaving 2 or
  more characters, so a cut short name fell to a shorter name (凌陽) and its
  rest counted as the issuer: ``--reapply`` deletes the rows of another rule
  version and reads every day again.
- **A day** (``warrant_underlying_daily``): per underlying, the calls' and
  puts' count, units traded (成交股數), amount, new listings and units issued
  (發行股數), from that day's rows, on the instrument of the underlying's code
  with that day's bar (after a transfer, the new exchange's); a value a row
  does not give makes its sum NULL.  Bull and bear warrants (牛／熊／展) are only
  in ``warrants``.  No buyer or seller side.

The days are read in order.  Each is one ``ingestion_runs`` row (``RUN_TYPE``,
request key ``tpex_warrants:<date>``) and one commit, so a stopped run resumes
at the first day not ``success`` and a rerun writes nothing.  A capture that
does not read (its file, its SHA-256, its layout or date) fails the day and
stops the run there: nothing of it is written and no later day is read, since a
later day's warrants continue the day before's.

Only on the research database (``quarterly_xbrl.research_refusal``), holding
maintenance mode (``worker.cli``).
"""

from __future__ import annotations

import re
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable

from sqlalchemy import func, inspect, select, update
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import (
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
    Warrant,
    WarrantUnderlyingDaily,
)
from worker import pipeline, sources
from worker.instrument_repair import _names
from worker.quarterly_xbrl import research_refusal
from worker.sbl_daytrade_backfill import _taipei, quiet_wait_seconds
from worker.sources import TPEX_API, TPEX_HISTORY_API, OfficialDataError
from worker.valuation_backfill import read_raw

FIRST_DATE = date(2016, 7, 1)
SOURCE = "tpex_dailyquotes_warrant"
EXCHANGE = "TPEx"
RULE_VERSION = "tpex_warrants_v2"
RUN_TYPE = "tpex_warrants_day"
REQUEST_KEY = "tpex_warrants:{day}"
ISSUE_ENDPOINT = f"{TPEX_API}/tpex_warrant_issue"
ISSUE_RAW_SOURCE = "tpex"
ISSUE_RUN_TYPE = "tpex_warrant_issue"
ISSUE_REQUEST_KEY = "tpex_warrants:issue"
MAX_LISTED = 20
PROGRESS_EVERY = 100
# How far back the capture before FIRST_DATE is looked for.
PRIMING_DAYS = 31
# A TWSE quote capture of fewer names than this is counted
# (``days_with_few_twse_names``): a whole one has some 900 or more.
FEW_TWSE_NAMES = 500

QUOTE_TITLE = "上櫃股票行情"
MANAGED_TITLE = "管理股票"
CODE, NAME, VOLUME, AMOUNT, ISSUED = (
    "代號",
    "名稱",
    "成交股數",
    "成交金額(元)",
    "發行股數",
)
REQUIRED_FIELDS = (CODE, NAME, VOLUME, AMOUNT, ISSUED)
NULL_CELLS = frozenset({"", "-", "--", "---"})
KY_SUFFIX = "-KY"
WARRANT_CODE = re.compile(r"7\d{4}[0-9A-Z]")
NAME_PATTERN = re.compile(
    r"(?P<body>.+?)(?P<serial>[0-9A-Z]{2})(?P<kind>[購售牛熊展])(?P<seq>[0-9A-Z]{2})"
)
KIND_OF_NAME = {"購": "call", "售": "put", "牛": "bull", "熊": "bear"}
# 展 (an extendable bull／bear) and an old-format name: the code's last character.
KIND_OF_CODE = {
    "P": "put",
    "U": "put",
    "C": "bull",
    "X": "bull",
    "B": "bear",
    "Y": "bear",
}
ISSUE_FIELDS = ("Code", "Name", "UnderlyingStockCode", "UnderlyingStock")
REASONS = (
    "old_name_format",
    "no_name_match",
    "ambiguous_name",
    "no_instrument",
    "ambiguous_instrument",
)
METHODS = ("name_equal", "name_prefix", "issue_name", "issue_underlying")


class LayoutError(OfficialDataError):
    """A capture this does not read; nothing of its day is written."""


class Refused(ValueError):
    """The command's arguments or database do not allow the run.

    ``details``: what was already done (``replaced`` after ``--reapply``), put
    in the refusal's output.
    """

    def __init__(self, message: str, **details: Any) -> None:
        super().__init__(message)
        self.details = details


def fetch_official(endpoint: str) -> Any:
    return sources.fetch_json(endpoint)


# --- the capture ----------------------------------------------------------------


def _text(cell: Any) -> str:
    if cell is None:
        return ""
    if isinstance(cell, bool):
        raise LayoutError(f"unreadable value {cell!r}")
    return str(cell).strip()


def whole(cell: Any) -> int | None:
    """A non-negative whole number with thousands commas; blank or ``-`` is None."""

    text = _text(cell).replace(",", "")
    if text in NULL_CELLS:
        return None
    if not text.isdigit():
        raise LayoutError(f"unreadable whole number {cell!r}")
    return int(text)


def _roc_day(value: Any) -> date | None:
    match = re.fullmatch(r"(\d{2,3})/(\d{1,2})/(\d{1,2})", _text(value))
    if not match:
        return None
    try:
        return date(int(match[1]) + 1911, int(match[2]), int(match[3]))
    except ValueError:
        return None


def kind_of(code: str, kind_char: str | None) -> str | None:
    """call／put／bull／bear: the name's 購／售／牛／熊, else the code's last character."""

    if kind_char in KIND_OF_NAME:
        return KIND_OF_NAME[kind_char]
    last = code[-1:]
    if last.isdigit():
        return None if kind_char == "展" else "call"
    return KIND_OF_CODE.get(last)


@dataclass(frozen=True)
class WarrantRow:
    code: str
    name: str
    volume: int | None
    amount: int | None
    issued: int | None


@dataclass(frozen=True)
class Quotes:
    warrants: list[WarrantRow]
    # The other rows (stocks, ETFs ...): code -> name.
    names: dict[str, str]
    fields: tuple[str, ...]


def parse_quotes(payload: Any, day: date) -> Quotes:
    """The day's warrant rows and other names; LayoutError when it does not read."""

    if not isinstance(payload, dict):
        raise LayoutError("the answer is not a JSON object")
    if str(payload.get("stat") or "").lower() != "ok":
        raise LayoutError(f"stat {payload.get('stat')!r}")
    if str(payload.get("date") or "") != day.strftime("%Y%m%d"):
        raise LayoutError(f"reported date {payload.get('date')!r} is not {day}")
    tables = payload.get("tables")
    if not isinstance(tables, list):
        raise LayoutError("the answer has no tables")
    quote = [t for t in tables if isinstance(t, dict) and t.get("title") == QUOTE_TITLE]
    managed = [
        t for t in tables if isinstance(t, dict) and t.get("title") == MANAGED_TITLE
    ]
    if len(quote) != 1:
        raise LayoutError(f"{len(quote)} {QUOTE_TITLE} tables, expected 1")
    if len(managed) > 1:
        raise LayoutError(f"{len(managed)} {MANAGED_TITLE} tables, expected 0 or 1")
    data = quote[0].get("data")
    if not isinstance(data, list):
        raise LayoutError(f"{QUOTE_TITLE} has no rows list")
    if data and _roc_day(quote[0].get("date")) != day:
        raise LayoutError(f"table date {quote[0].get('date')!r} is not {day}")
    count = quote[0].get("totalCount")
    if count is not None and count != len(data):
        raise LayoutError(f"totalCount {count!r} but {len(data)} rows")
    warrants: list[WarrantRow] = []
    names: dict[str, str] = {}
    seen: set[str] = set()
    fields: tuple[str, ...] = ()
    for table in [quote[0], *managed]:
        rows = table.get("data")
        if not isinstance(rows, list):
            raise LayoutError(f"{table.get('title')} has no rows list")
        if not rows:
            continue
        columns = table.get("fields")
        if not isinstance(columns, list) or any(
            columns.count(name) != 1 for name in REQUIRED_FIELDS
        ):
            raise LayoutError(f"unknown columns {columns!r}")
        if table is quote[0]:
            fields = tuple(str(name) for name in columns)
        at = {name: columns.index(name) for name in REQUIRED_FIELDS}
        for row in rows:
            if not isinstance(row, list) or len(row) != len(columns):
                raise LayoutError(f"a row does not match the columns: {row!r}")
            code = _text(row[at[CODE]])
            name = _text(row[at[NAME]])
            if not code or not name:
                raise LayoutError(f"a row without a code or name: {row!r}")
            if code in seen:
                raise LayoutError(f"code {code} is listed twice")
            seen.add(code)
            if not WARRANT_CODE.fullmatch(code):
                names[code] = name
                continue
            if len(name) > 60:
                raise LayoutError(f"unreadable name {row!r}")
            warrants.append(
                WarrantRow(
                    code=code,
                    name=name,
                    volume=whole(row[at[VOLUME]]),
                    amount=whole(row[at[AMOUNT]]),
                    issued=whole(row[at[ISSUED]]),
                )
            )
    return Quotes(warrants=warrants, names=names, fields=fields)


def parse_issue(payload: Any) -> list[dict[str, str]]:
    """The rows of ``tpex_warrant_issue``; LayoutError when it does not read."""

    if not isinstance(payload, list) or not payload:
        raise LayoutError("tpex_warrant_issue is not a non-empty list")
    rows = []
    for row in payload:
        if not isinstance(row, dict) or any(key not in row for key in ISSUE_FIELDS):
            raise LayoutError(
                f"a tpex_warrant_issue row without {ISSUE_FIELDS}: {row!r}"
            )
        rows.append({key: _text(row[key]) for key in ISSUE_FIELDS})
    return rows


# --- the underlying --------------------------------------------------------------


def split_name(name: str) -> tuple[str, str] | None:
    """(標的簡稱＋發行商, 購／售／牛／熊／展) of a 2016-07-on name; None for an old one."""

    match = NAME_PATTERN.fullmatch(name)
    if match is None:
        return None
    return match["body"], match["kind"]


# The issuer is the body's last 2 characters (2016-07 to 2026-11, the 126,627
# new-format warrants of the research DB: 21 issuers, all of 2, #1480).
ISSUER_LENGTH = 2
# Those 21: a new warrant's last 2 characters not among them are counted
# (``unknown_issuers``), so a later capture breaking the rule shows; the rule
# is not changed by it.
KNOWN_ISSUERS = frozenset(
    {
        "元大", "凱基", "群益", "永豐", "國票", "統一", "元富", "國泰", "富邦",
        "中信", "兆豐", "台新", "康和", "麥證", "日盛", "第一", "永昌", "玉山",
        "亞東", "宏遠", "合庫",
    }
)  # fmt: skip


def short_name(body: str) -> str | None:
    """The underlying's short name: BODY less its issuer; None when nothing is left."""

    return body[:-ISSUER_LENGTH] if len(body) > ISSUER_LENGTH else None


def name_codes(short: str, names: dict[str, Any]) -> tuple[set[Any], str] | None:
    """(the codes, method) of the name equal to SHORT, else of the names it starts.

    A warrant's short name may be cut (凌陽創新 is 「凌陽創」), so a name only
    starting with it is the next look; another name equal to a shorter part
    (凌陽) is not.  None when no name is or starts with it.
    """

    if short in names:
        return set(names[short]), "name_equal"
    codes = {
        code
        for name, items in names.items()
        if name.startswith(short)
        for code in items
    }
    return (codes, "name_prefix") if codes else None


@dataclass(frozen=True)
class Resolution:
    instrument_id: int | None
    symbol: str | None
    short_name: str | None
    method: str | None
    reason: str | None


class Spans:
    """(exchange, code) -> the instruments with bars and their first and last bar."""

    def __init__(self, db: Session) -> None:
        self.by_code: dict[str, list[tuple[int, str, date, date]]] = defaultdict(list)
        for instrument_id, exchange, symbol, first, last in db.execute(
            select(
                Instrument.id,
                Instrument.exchange,
                Instrument.symbol,
                func.min(MarketBar.trading_date),
                func.max(MarketBar.trading_date),
            )
            .join(MarketBar, MarketBar.instrument_id == Instrument.id)
            .where(Instrument.exchange.in_(("TWSE", "TPEx")))
            .group_by(Instrument.id)
        ):
            self.by_code[symbol].append(
                (instrument_id, exchange, _as_day(first), _as_day(last))
            )

    def find(
        self, code: str, day: date, exchange: str | None = None
    ) -> tuple[int | None, str | None]:
        """(instrument id, reason): the one whose bars span DAY."""

        inside = [
            span[0]
            for span in self.by_code.get(code, [])
            if (exchange is None or span[1] == exchange) and span[2] <= day <= span[3]
        ]
        if len(inside) == 1:
            return inside[0], None
        return None, "no_instrument" if not inside else "ambiguous_instrument"


class IssueTable:
    """The current ``tpex_warrant_issue``: 標的＋發行商 and 標的名稱 to the 標的代號."""

    def __init__(self, rows: Iterable[dict[str, str]]) -> None:
        bodies: dict[str, set[str]] = defaultdict(set)
        underlying: dict[str, set[str]] = defaultdict(set)
        for row in rows:
            code = row["UnderlyingStockCode"]
            if not code:
                continue
            split = split_name(row["Name"])
            if split is not None:
                bodies[split[0]].add(code)
            if row["UnderlyingStock"]:
                underlying[row["UnderlyingStock"]].add(code)
        self.bodies = dict(bodies)
        self.underlying = dict(underlying)

    def find(self, body: str, short: str) -> tuple[set[str], str | None]:
        """(the codes, method): a warrant of the same 標的＋發行商 (``issue_name``),
        else the 標的名稱 equal to SHORT or starting with it (``issue_underlying``);
        (empty, None) when nothing gives one."""

        codes = self.bodies.get(body)
        if codes:
            return set(codes), "issue_name"
        found = name_codes(short, self.underlying)
        if found is not None:
            return found[0], "issue_underlying"
        return set(), None


def resolve(
    name: str,
    day: date,
    day_names: dict[str, list[tuple[str, str]]],
    spans: Spans,
    issue: IssueTable | None,
) -> Resolution:
    """The underlying of a warrant first listed on DAY under NAME.

    DAY_NAMES: a security name of the day -> its (exchange, code) pairs.  The
    day's name equal to the short name, else the one name starting with it;
    the issue table only when no name of the day is or starts with it.  Two
    codes (of the day's names, or of the issue table) are ``ambiguous_name``:
    the issue table is of today and tells which code has warrants now, not
    which a warrant of then was on, so it never picks one of the day's two.
    """

    split = split_name(name)
    if split is None:
        return Resolution(None, None, None, None, "old_name_format")
    body = split[0]
    short = short_name(body)
    if short is None:
        return Resolution(None, None, None, None, "no_name_match")
    found = name_codes(short, day_names)
    if found is not None:
        pairs, method = found
        if len(pairs) != 1:
            return Resolution(None, None, short, method, "ambiguous_name")
        exchange, code = next(iter(pairs))
        instrument_id, reason = spans.find(code, day, exchange)
        return Resolution(instrument_id, code, short, method, reason)
    if issue is not None:
        codes, method = issue.find(body, short)
        if len(codes) > 1:
            return Resolution(None, None, short, method, "ambiguous_name")
        if codes:
            code = next(iter(codes))
            instrument_id, reason = spans.find(code, day)
            return Resolution(instrument_id, code, short, method, reason)
    return Resolution(None, None, None, None, "no_name_match")


def _as_day(value: Any) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


# --- the database ----------------------------------------------------------------


def _run(
    db: Session, key: str, run_type: str, day: date, source: str = SOURCE
) -> IngestionRun:
    run = db.scalar(select(IngestionRun).where(IngestionRun.request_key == key))
    if run is None:
        run = IngestionRun(
            run_type=run_type,
            source=source,
            run_date=day,
            status="running",
            request_key=key,
            data_as_of=day.isoformat(),
            metadata_json={},
        )
        db.add(run)
        db.flush()
    return run


def stored_captures(
    db: Session, first: date, last: date
) -> list[tuple[date, RawPayload]]:
    """The dailyQuotes capture of each day (the latest collected when several)."""

    by_day: dict[date, RawPayload] = {}
    for raw in db.scalars(
        select(RawPayload)
        .where(
            RawPayload.endpoint == TPEX_HISTORY_API,
            RawPayload.data_as_of >= first.isoformat(),
            RawPayload.data_as_of < (last + timedelta(days=1)).isoformat(),
        )
        .order_by(RawPayload.data_as_of, RawPayload.collected_at, RawPayload.id)
    ):
        by_day[_as_day(raw.data_as_of)] = raw
    return sorted(by_day.items())


def _twse_capture(db: Session, day: date) -> int | None:
    """The TWSE quote capture most of the day's TWSE bars cite."""

    row = db.execute(
        select(MarketBar.raw_payload_id, func.count())
        .join(Instrument, Instrument.id == MarketBar.instrument_id)
        .where(
            MarketBar.trading_date == day,
            Instrument.exchange == "TWSE",
            MarketBar.raw_payload_id.is_not(None),
        )
        .group_by(MarketBar.raw_payload_id)
        .order_by(func.count().desc(), MarketBar.raw_payload_id)
        .limit(1)
    ).first()
    return None if row is None else row[0]


class _Reader:
    """Reads captures, counting what (``quotes``, ``twse``, ``issue``) was read where."""

    def __init__(self, fallback: Path | None) -> None:
        self.fallback = fallback
        self.read: Counter[tuple[str, str]] = Counter()

    def __call__(self, raw: RawPayload, what: str = "quotes") -> Any:
        # This volume's file first; read from the fallback only when it is not
        # whole here (missing, or not its SHA-256), so the count says where.
        try:
            payload = read_raw(raw)
        except OfficialDataError:
            if self.fallback is None:
                raise
            payload = read_raw(raw, self.fallback)
            self.read[(what, "fallback")] += 1
            return payload
        self.read[(what, "volume")] += 1
        return payload

    def counts(self, what: str) -> dict[str, int]:
        return {where: self.read[(what, where)] for where in ("volume", "fallback")}


def _issue_table(
    db: Session,
    fetch: Callable[[str], Any],
    now: Callable[[], datetime],
    sleep: Callable[[float], None],
    reader: _Reader,
) -> tuple[IssueTable, RawPayload, int]:
    """The issue table: the stored capture, or one request (kept as raw)."""

    today = _taipei(now()).date()
    # Its source is the raw's (``tpex``), as the request is TPEx's.
    run = _run(db, ISSUE_REQUEST_KEY, ISSUE_RUN_TYPE, today, ISSUE_RAW_SOURCE)
    raw_id = (run.metadata_json or {}).get("raw_payload_id")
    if run.status == "success" and raw_id is not None:
        raw = db.get(RawPayload, raw_id)
        if raw is None:
            raise Refused(f"the stored tpex_warrant_issue raw payload {raw_id} is gone")
        try:
            return IssueTable(parse_issue(reader(raw, "issue"))), raw, 0
        except OfficialDataError as exc:
            raise Refused(
                f"the stored tpex_warrant_issue does not read: {exc}"
            ) from exc
    wait = quiet_wait_seconds(now())
    if wait > 0:
        sleep(wait)
    try:
        payload = fetch(ISSUE_ENDPOINT)
    except Exception as exc:  # the source's failure, never a crash
        run.status = "failed"
        run.error = f"request failed: {exc}"
        run.finished_at = utcnow()
        db.commit()
        raise Refused(f"tpex_warrant_issue request failed: {exc}") from exc
    captured = sources.capture_payload(
        ISSUE_RAW_SOURCE, ISSUE_ENDPOINT, payload, today.isoformat()
    )
    raw = pipeline._upsert_raw_payload(db, run, captured)
    try:
        rows = parse_issue(payload)
    except OfficialDataError as exc:
        run.status = "failed"
        run.error = str(exc)
        run.finished_at = utcnow()
        run.metadata_json = {"raw_payload_id": raw.id, "error": str(exc)}
        db.commit()
        raise Refused(f"tpex_warrant_issue does not read: {exc}") from exc
    run.status = "success"
    run.error = None
    run.records = len(rows)
    run.finished_at = utcnow()
    run.metadata_json = {
        "raw_payload_id": raw.id,
        "rows": len(rows),
        "sha256": raw.sha256,
    }
    db.commit()
    return IssueTable(rows), raw, 1


@dataclass
class _Active:
    """A warrant listed on the warrant day before."""

    id: int
    name: str
    kind: str | None
    instrument_id: int | None
    method: str | None
    # The underlying's code: each day's row goes to the instrument of this code
    # that has that day's bar (a transfer to TWSE moves it), see write_day.
    symbol: str | None


def _active(warrant: Warrant) -> _Active:
    return _Active(
        warrant.id,
        warrant.name,
        warrant.kind,
        warrant.instrument_id,
        warrant.match_method,
        warrant.underlying_symbol if warrant.instrument_id is not None else None,
    )


def _last_of_code(db: Session, code: str) -> Warrant | None:
    return db.scalar(
        select(Warrant)
        .where(
            Warrant.exchange == EXCHANGE,
            Warrant.symbol == code,
            Warrant.source == SOURCE,
        )
        .order_by(Warrant.first_date.desc())
        .limit(1)
    )


def _day_names(
    db: Session, day: date, quotes: Quotes, reader: _Reader, cache: dict[int, dict]
) -> tuple[dict[str, list[tuple[str, str]]], int | None]:
    """Name -> (exchange, code) of the day's TPEx and TWSE securities."""

    names: dict[str, list[tuple[str, str]]] = defaultdict(list)

    def add(exchange: str, code: str, name: str) -> None:
        names[name].append((exchange, code))
        # 「譜瑞-KY」 is 「譜瑞」 in its warrants' names.
        if name.endswith(KY_SUFFIX) and len(name) > len(KY_SUFFIX):
            names[name[: -len(KY_SUFFIX)]].append((exchange, code))

    for code, name in quotes.names.items():
        add(EXCHANGE, code, name)
    raw_id = _twse_capture(db, day)
    if raw_id is not None:
        if raw_id not in cache:
            raw = db.get(RawPayload, raw_id)
            if raw is None:
                raise LayoutError(f"TWSE quote raw payload {raw_id} is gone")
            payload = reader(raw, "twse")
            try:
                read = _names(payload)
            except (AttributeError, KeyError, TypeError, ValueError) as exc:
                raise LayoutError(f"TWSE quote raw payload {raw_id}: {exc!r}") from exc
            cache.clear()
            cache[raw_id] = read
        for code, name in cache[raw_id].items():
            add("TWSE", code, name)
    return names, raw_id


def write_day(
    db: Session,
    day: date,
    raw: RawPayload,
    quotes: Quotes,
    active: dict[str, _Active],
    listed_before: set[str],
    names: dict[str, list[tuple[str, str]]],
    spans: Spans,
    issue: IssueTable | None,
) -> tuple[dict[str, Any], dict[str, _Active]]:
    """Write the day's warrants and underlying rows; (counts, the day's active)."""

    today: dict[str, _Active] = {}
    continued: list[int] = []
    new_codes: set[str] = set()
    returned = 0
    methods: Counter[str] = Counter()
    reasons: Counter[str] = Counter()
    unknown: Counter[str] = Counter()
    for row in quotes.warrants:
        held = active.get(row.code)
        if held is None:
            # Not on the warrant day before but listed before under the same
            # name (its underlying suspended, say): the same warrant, back.  A
            # name has the issuer and its serials, so another name is another
            # warrant on a reused code.
            before = _last_of_code(db, row.code)
            if before is not None and before.name == row.name:
                held = _active(before)
                returned += 1
        if held is not None:
            continued.append(held.id)
            today[row.code] = held
            continue
        split = split_name(row.name)
        if split is not None and split[0][-ISSUER_LENGTH:] not in KNOWN_ISSUERS:
            unknown[split[0][-ISSUER_LENGTH:]] += 1
        found = resolve(row.name, day, names, spans, issue)
        if found.instrument_id is not None:
            methods[found.method or ""] += 1
        else:
            reasons[found.reason or ""] += 1
        warrant = Warrant(
            exchange=EXCHANGE,
            symbol=row.code,
            name=row.name,
            first_date=day,
            last_date=day,
            listed_before=row.code in listed_before,
            kind=kind_of(row.code, split[1] if split else None),
            instrument_id=found.instrument_id,
            underlying_symbol=found.symbol,
            underlying_name=found.short_name,
            match_method=found.method if found.instrument_id is not None else None,
            unmatched_reason=found.reason,
            rule_version=RULE_VERSION,
            issued_units=row.issued,
            source=SOURCE,
            raw_payload_id=raw.id,
        )
        db.add(warrant)
        db.flush()
        if not warrant.listed_before:
            new_codes.add(row.code)
        today[row.code] = _active(warrant)
    for start in range(0, len(continued), 500):
        db.execute(
            update(Warrant)
            .where(Warrant.id.in_(continued[start : start + 500]))
            .values(last_date=day)
        )

    # The underlyings' day.
    db.query(WarrantUnderlyingDaily).filter(
        WarrantUnderlyingDaily.trade_date == day,
        WarrantUnderlyingDaily.source == SOURCE,
    ).delete(synchronize_session=False)
    sums: dict[int, dict[str, int | None]] = defaultdict(dict)
    matched: Counter[str] = Counter()
    by_kind: Counter[str] = Counter()
    today_of: dict[str, int | None] = {}
    moved = 0
    missing: Counter[str] = Counter()
    for row in quotes.warrants:
        held = today[row.code]
        by_kind[held.kind or "unknown"] += 1
        if held.instrument_id is None:
            continue
        matched[held.method or ""] += 1
        if held.kind not in ("call", "put"):
            continue
        # The underlying's instrument with today's bar: after a transfer
        # (TPEx -> TWSE) not the one of the warrant's first day.  None or two,
        # the first day's.
        instrument_id = held.instrument_id
        if held.symbol is not None:
            if held.symbol not in today_of:
                today_of[held.symbol] = spans.find(held.symbol, day)[0]
            instrument_id = today_of[held.symbol] or held.instrument_id
        if instrument_id != held.instrument_id:
            moved += 1
        side = sums[instrument_id]
        for name, value in (
            ("count", 1),
            ("new", int(row.code in new_codes)),
            ("volume", row.volume),
            ("amount", row.amount),
            ("issued_units", row.issued),
        ):
            key = f"{held.kind}_{name}"
            if value is None:
                # Not given ("---"): the sum is not known, so NULL, not a 0.
                missing[name] += 1
                side[key] = None
            elif key not in side:
                side[key] = value
            elif side[key] is not None:
                side[key] += value
    for instrument_id, side in sorted(sums.items()):
        db.add(
            WarrantUnderlyingDaily(
                instrument_id=instrument_id,
                trade_date=day,
                **{
                    f"{kind}_{name}": side.get(f"{kind}_{name}", 0)
                    for kind in ("call", "put")
                    for name in ("count", "volume", "amount", "new", "issued_units")
                },
                source=SOURCE,
                rule_version=RULE_VERSION,
                data_as_of=day,
                raw_payload_id=raw.id,
            )
        )
    new_warrants = len(today) - len(continued)
    return {
        "warrant_rows": len(quotes.warrants),
        "continued": len(continued),
        # Of continued: not on the warrant day before, back under the same name.
        "returned": returned,
        "new_warrants": new_warrants,
        "new_listings": len(new_codes),
        "listed_before": new_warrants - len(new_codes),
        "matched_rows": sum(matched.values()),
        # The day's rows whose warrant has an underlying, by how it was found.
        "matched_rows_by_method": {name: matched[name] for name in METHODS},
        # Call／put rows summed on another instrument than the warrant's (a
        # transfer), and values not given (their sums NULL).
        "moved_rows": moved,
        "missing_values": dict(sorted(missing.items())),
        "by_kind": dict(sorted(by_kind.items())),
        "new_by_method": {name: methods[name] for name in METHODS},
        "new_by_reason": {name: reasons[name] for name in REASONS},
        # New warrants' last 2 characters not a known issuer (KNOWN_ISSUERS).
        "unknown_issuers": dict(sorted(unknown.items())),
        "underlyings": len(sums),
        "inserted": new_warrants + len(sums),
    }, today


def _progress(done: int, total: int, started: float) -> None:
    print(
        f'{{"done": {done}, "of": {total}, '
        f'"seconds": {round(time.monotonic() - started, 1)}}}',
        file=sys.stderr,
        flush=True,
    )


def _start_state(
    db: Session, first: date, reader: _Reader
) -> tuple[dict[str, _Active], set[str]]:
    """(the active warrants, the codes listed before FIRST) to start from."""

    last = db.scalar(
        select(func.max(Warrant.last_date)).where(Warrant.source == SOURCE)
    )
    if last is not None:
        active = {
            warrant.symbol: _active(warrant)
            for warrant in db.scalars(
                select(Warrant).where(
                    Warrant.source == SOURCE, Warrant.last_date == _as_day(last)
                )
            )
        }
        return active, set()
    # A fresh start: the warrants of the last capture before FIRST were listed
    # before it.
    for day, raw in reversed(
        stored_captures(
            db, first - timedelta(days=PRIMING_DAYS), first - timedelta(days=1)
        )
    ):
        quotes = parse_quotes(reader(raw), day)
        if quotes.warrants:
            return {}, {row.code for row in quotes.warrants}
    return {}, set()


def _other_versions(db: Session) -> dict[str, dict[str, int]]:
    """Table -> {rule version: rows} of this source's rows not of RULE_VERSION."""

    found: dict[str, dict[str, int]] = {}
    for model in (Warrant, WarrantUnderlyingDaily):
        counts = dict(
            db.execute(
                select(model.rule_version, func.count())
                .where(model.source == SOURCE, model.rule_version != RULE_VERSION)
                .group_by(model.rule_version)
                .order_by(model.rule_version)
            ).all()
        )
        if counts:
            found[model.__tablename__] = counts
    return found


def _replace(db: Session) -> dict[str, Any]:
    """Delete the rows of other rule versions and mark every day to read again.

    One commit: the day rows (``ingestion_runs``) stay, ``replaced`` and not
    ``success``, so the run reads every day from the first; the
    ``tpex_warrant_issue`` row stays and is read back (no request).
    """

    replaced: dict[str, Any] = dict(_other_versions(db))
    for model in (WarrantUnderlyingDaily, Warrant):
        db.query(model).filter(
            model.source == SOURCE, model.rule_version != RULE_VERSION
        ).delete(synchronize_session=False)
    # A day read under the old rule has its rows gone: all are read again.
    replaced["day_runs"] = (
        db.query(IngestionRun)
        .filter(IngestionRun.run_type == RUN_TYPE)
        .update(
            {
                IngestionRun.status: "replaced",
                IngestionRun.error: None,
                IngestionRun.records: 0,
                IngestionRun.metadata_json: {"replaced_by": RULE_VERSION},
            },
            synchronize_session=False,
        )
    )
    db.commit()
    return replaced


def backfill(
    db: Session,
    end: date | None = None,
    *,
    first: date = FIRST_DATE,
    fallback_raw_dir: str | None = None,
    reapply: bool = False,
    fetch: Callable[[str], Any] = fetch_official,
    now: Callable[[], datetime] = utcnow,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, Any]:
    for table in (Warrant.__tablename__, WarrantUnderlyingDaily.__tablename__):
        if not inspect(db.get_bind()).has_table(table):
            raise Refused(f"{table} is missing: run init-db first")
    fallback = Path(fallback_raw_dir) if fallback_raw_dir else None
    if fallback is not None and not fallback.is_dir():
        raise Refused(f"{fallback} is not a directory")
    last = end or date(9999, 12, 30)
    if last < first:
        raise Refused(f"--end is before {first}")
    started = time.monotonic()
    other = _other_versions(db)
    if other and not reapply:
        raise Refused(
            f"rows of another rule version {other}: rerun with --reapply to replace "
            f"them with {RULE_VERSION}"
        )
    if other:
        # Both versions (a v2 run resumed by an image without this check, say):
        # reading every day again would meet the current rows; not guessed.
        current = {
            model.__tablename__: db.scalar(
                select(func.count())
                .select_from(model)
                .where(model.source == SOURCE, model.rule_version == RULE_VERSION)
            )
            for model in (Warrant, WarrantUnderlyingDaily)
        }
        if any(current.values()):
            raise Refused(
                f"rows of {RULE_VERSION} {current} and of another rule version "
                f"{other}: not replaced"
            )
    replaced = _replace(db) if other else None
    reader = _Reader(fallback)
    captures = stored_captures(db, first, last)
    runs = {
        run.request_key: run.status
        for run in db.scalars(
            select(IngestionRun).where(IngestionRun.run_type == RUN_TYPE)
        )
    }
    status = [runs.get(REQUEST_KEY.format(day=day.isoformat())) for day, _ in captures]
    todo = next(
        (at for at, value in enumerate(status) if value != "success"), len(captures)
    )
    if any(value == "success" for value in status[todo:]):
        raise Refused(
            f"a day after {captures[todo][0]} is already read: the days are read in order"
        )
    counts: Counter[str] = Counter()
    by_method: Counter[str] = Counter()
    by_reason: Counter[str] = Counter()
    missing_values: Counter[str] = Counter()
    unknown_issuers: Counter[str] = Counter()
    failed: list[dict[str, str]] = []
    stopped = None
    requests = 0
    issue_raw = None
    if todo < len(captures):
        try:
            issue, issue_raw, requests = _issue_table(db, fetch, now, sleep, reader)
            try:
                active, listed_before = _start_state(db, first, reader)
            except OfficialDataError as exc:
                raise Refused(
                    f"the capture before {first} does not read: {exc}"
                ) from exc
        except Refused as exc:
            # The old rows are already gone: say so.
            raise Refused(str(exc), replaced=replaced) from exc
        spans = Spans(db)
        twse_cache: dict[int, dict] = {}
    for done, (day, raw) in enumerate(captures, start=1):
        if done % PROGRESS_EVERY == 0:
            _progress(done, len(captures), started)
        if done <= todo:
            counts["done_before"] += 1
            continue
        if stopped is not None:
            counts["not_read_after_stop"] += 1
            continue
        run = _run(db, REQUEST_KEY.format(day=day.isoformat()), RUN_TYPE, day)
        twse_raw_id = None
        twse_names = 0
        try:
            quotes = parse_quotes(reader(raw), day)
            if quotes.warrants:
                names, twse_raw_id = _day_names(db, day, quotes, reader, twse_cache)
                twse_names = len(twse_cache.get(twse_raw_id, ())) if twse_raw_id else 0
                written, today = write_day(
                    db, day, raw, quotes, active, listed_before, names, spans, issue
                )
            else:
                written, today = {"warrant_rows": 0, "inserted": 0}, active
        except OfficialDataError as exc:
            db.rollback()
            run = _run(db, REQUEST_KEY.format(day=day.isoformat()), RUN_TYPE, day)
            run.status = "failed"
            run.error = str(exc)
            run.finished_at = utcnow()
            run.metadata_json = {"raw_payload_id": raw.id, "error": str(exc)}
            db.commit()
            counts["failed"] += 1
            failed.append({"date": day.isoformat(), "error": str(exc)})
            stopped = {"date": day.isoformat(), "error": str(exc)}
            continue
        run.status = "success"
        run.error = None
        run.records = written["inserted"]
        run.finished_at = utcnow()
        run.metadata_json = {
            "raw_payload_id": raw.id,
            "twse_names_raw_payload_id": twse_raw_id,
            # The TWSE names read from it (0 would match no TWSE underlying).
            "twse_names": twse_names,
            "issue_raw_payload_id": issue_raw.id,
            "rule_version": RULE_VERSION,
            "fields": list(quotes.fields),
            **written,
        }
        db.commit()
        if quotes.warrants:
            active = today
            listed_before = set()
            counts["warrant_days"] += 1
            if twse_raw_id is None:
                counts["days_without_twse_names"] += 1
            elif twse_names < FEW_TWSE_NAMES:
                counts["days_with_few_twse_names"] += 1
            counts["returned"] += written["returned"]
            counts["moved_rows"] += written["moved_rows"]
            missing_values.update(written["missing_values"])
            by_method.update(written["new_by_method"])
            by_reason.update(written["new_by_reason"])
            unknown_issuers.update(written["unknown_issuers"])
            for name in (
                "warrant_rows",
                "matched_rows",
                "new_warrants",
                "new_listings",
                "listed_before",
                "inserted",
            ):
                counts[name] += written[name]
        else:
            counts["days_without_warrants"] += 1
        counts["success"] += 1
    return {
        "status": "partial" if counts["failed"] else "success",
        "start": first.isoformat(),
        "end": (captures[-1][0] if captures else last).isoformat(),
        "requests": requests,
        "rule_version": RULE_VERSION,
        # --reapply: the rows deleted, by table and rule version, and the day
        # rows marked to read again; None when there was nothing to replace.
        "replaced": replaced,
        "issue_raw_payload_id": None if issue_raw is None else issue_raw.id,
        "issue_sha256": None if issue_raw is None else issue_raw.sha256,
        "captures": len(captures),
        "done_before": counts["done_before"],
        "success": counts["success"],
        "failed": counts["failed"],
        "failed_days": failed[:MAX_LISTED],
        "stopped": stopped,
        "not_read_after_stop": counts["not_read_after_stop"],
        "warrant_days": counts["warrant_days"],
        "days_without_warrants": counts["days_without_warrants"],
        "days_without_twse_names": counts["days_without_twse_names"],
        "days_with_few_twse_names": counts["days_with_few_twse_names"],
        "returned": counts["returned"],
        "moved_rows": counts["moved_rows"],
        "missing_values": dict(sorted(missing_values.items())),
        "warrant_rows": counts["warrant_rows"],
        "matched_rows": counts["matched_rows"],
        "new_warrants": counts["new_warrants"],
        "new_listings": counts["new_listings"],
        "listed_before": counts["listed_before"],
        "new_by_method": {name: by_method[name] for name in METHODS},
        "new_by_reason": {name: by_reason[name] for name in REASONS},
        # New warrants whose last 2 characters are not a known issuer: the
        # rule's premise (ISSUER_LENGTH) to look at again; most first.
        "unknown_issuers": dict(unknown_issuers.most_common(MAX_LISTED)),
        "inserted": counts["inserted"],
        # dailyQuotes (the one before FIRST_DATE included), the TWSE quote
        # captures the names come from.
        "captures_read": reader.counts("quotes"),
        "twse_captures_read": reader.counts("twse"),
        "fallback_raw_dir": None if fallback is None else str(fallback),
        "duration_seconds": round(time.monotonic() - started, 1),
    }


def run_warrants_backfill(
    end: str | None = None,
    *,
    fallback_raw_dir: str | None = None,
    reapply: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """``worker.cli warrants backfill``: refused off the research DB."""

    refused = research_refusal(db_path)
    if refused is not None:
        return {"status": "refused", "error": refused}
    try:
        last = date.fromisoformat(end) if end else None
    except ValueError as exc:
        return {"status": "refused", "error": str(exc)}
    from app.db import SessionLocal

    with SessionLocal() as db:
        try:
            return backfill(
                db, last, fallback_raw_dir=fallback_raw_dir, reapply=reapply
            )
        except Refused as exc:
            db.rollback()
            return {"status": "refused", "error": str(exc), **exc.details}
