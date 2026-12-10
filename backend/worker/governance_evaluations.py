"""Corporate governance evaluation results of the research database (Issue #1447).

公司治理評鑑 of the TWSE 公司治理中心 (``cgc.twse.com.tw``), 第 1 屆 (受評年 2014)
on, into ``governance_evaluations`` (#1430 回報 7572752599 第 1、5 節, 決定
7572806451; the user's conditions in #1 7573363626: the research database only,
never shown or passed on, the files never in the repo).

1. The list pages: ``POST LIST_URL`` with ``tab=form1&year=<受評年>`` answers that
   year's files and the two newest editions'; without parameters (``latest``) only
   the two newest.  Each edition is a ``<h1>第 N 屆(YYY年)公司治理評鑑</h1>`` and a
   table; its 「評鑑結果暨評鑑程序說明」 row links the result PDF
   (``/static/<YYYYMMDD>/<id>_<name>.pdf``).  The latest page is asked on every
   run; a year's page only while its edition is not written.
2. One PDF an edition, read with ``pypdf`` (plain text).  From 陸、評鑑結果公布名單:
   the 上市 and 上櫃 bands (``【評鑑結果列為…】``) and the 不列入受評 lists, and from
   柒 (第 5 屆 on) the industry and market-value groups (``GROUPS``), whose bands
   mix both markets.  Each line of a list is 代號 and 簡稱 pairs; a name the PDF
   wraps (``-KY``, ``-創``) goes on with the next line's leading words.
3. A row a company, band and group: ``status`` ``rated`` with the band as
   ``(pct_from, pct_to]`` (前 5% is 0..5, 6%至20% is 5..20) or ``excluded``
   (不列入受評, no band).  The 第 1 and 第 2 屆 published only the top 20% and 50%:
   the companies below have no row and ``published_to_pct`` says how far the
   edition went, never a lowest band.  A group row's ``market`` is the one its
   code has in the 上市／上櫃 lists (NULL when it is in neither).

Counts: each band's heading (or 第 1、2 屆's 「以下名單計上市公司 N 家、上櫃公司 M
家」) is compared with the rows read; a difference is listed (``mismatches``), not
a failure.  A heading, a date or a line that does not read, a code twice in one
list or a PDF of another edition fails the edition; nothing of it is written.

Dates: ``cover_date`` is the PDF's 中華民國 date, ``path_date`` the ``/static/``
date of its link; ``data_as_of`` is the later of the two and ``available_date``
the first TWSE session after it in the research DB (#1430 決定第 4 點: the hour of
publication is not known).  ``instrument_id`` is the instrument of the code with
a bar from 1 January of the 受評年 up to ``available_date``, on the row's market
first (``TWSE`` for 上市, ``TPEx`` for 上櫃), then on the other; NULL and counted
(``unmatched``) when none.

Manifest: one ``ingestion_runs`` row a list page (``governance_evaluations:list:
<year>``, ``…:list:latest``) and an edition (``…:edition:<n>``).  An edition
written from the PDF the list still links is not asked again; ``reapply``
rereads every written edition's raw with no request.  The raw of each answer is
a JSON wrapper of its bytes with their sha256 (``tip_notices.wrap_body``).

Requests: at least ``REQUEST_INTERVAL_SECONDS`` apart, one try each (no retry),
none in the quiet times of ``sbl_daytrade_backfill.quiet_wait_seconds``;
``ABORT_AFTER_FAILURES`` failed requests in a row stop the run.  Only on the
research database (``quarterly_xbrl.research_refusal``), holding maintenance
mode (``worker.cli``).
"""

from __future__ import annotations

import hashlib
import html
import io
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlencode

from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

from app.clock import utcnow
from app.models import (
    GovernanceEvaluation,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
)
from worker import pipeline, sources
from worker.quarterly_xbrl import research_refusal
from worker.sbl_daytrade_backfill import (
    BAR_TYPES,
    _taipei,
    quiet_wait_seconds,
    read_raw,
)
from worker.sources import OfficialDataError
from worker.tip_notices import unwrap_body, wrap_body

HOST = "https://cgc.twse.com.tw"
LIST_URL = f"{HOST}/evaluationCorp/listCh"
SOURCE = "cgc_governance_evaluation"
RAW_SOURCE = "cgc"  # raw_payloads.source and the raw directory
FIRST_EDITION = 1
# 第 n 屆 rates the year FIRST_YEAR + n - 1 (第 1 屆 103年 = 2014).
FIRST_YEAR = 2014
RUN_TYPE = "governance_evaluations"
REQUEST_KEY = "governance_evaluations:{key}"
REQUEST_INTERVAL_SECONDS = 3.5
REQUEST_TIMEOUT_SECONDS = 60.0
ABORT_AFTER_FAILURES = 3
MAX_LISTED = 200

MARKETS = {"上市": "sii", "上櫃": "otc"}
EXCHANGES = {"sii": "TWSE", "otc": "TPEx"}
MARKET_GROUP = "market"
# 柒、評鑑結果公布名單－依產業別 (第 5 屆 on), the heading without spaces and a last 別.
GROUPS = {
    "金融保險類": "financial",
    "市值100億元以上之電子類": "cap100_electronics",
    "市值100億元以上之非金融電子類": "cap100_non_electronics",
    "市值50億元以上至100億元類": "cap50_100",
    "市值未達50億元類": "cap_under50",
}
RATED, EXCLUDED = "rated", "excluded"


class EvaluationError(OfficialDataError):
    """A list page or result PDF that does not read; nothing of it is written."""


class Refused(ValueError):
    """The command's arguments or database do not allow the run."""


# --- the list pages ---------------------------------------------------------------


@dataclass(frozen=True)
class ListedEdition:
    edition: int
    eval_year: int
    path: str  # the PDF's /static/... path as linked
    path_date: date


_EDITION_H1 = re.compile(
    r"<h1[^>]*>\s*第\s*(\d{1,2})\s*屆\s*[(（]\s*(\d{2,3})\s*年\s*[)）]\s*"
    r"公司治理評鑑\s*</h1>"
)
_ROW = re.compile(r"<tr[^>]*>(.*?)</tr>", re.S)
_CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
_HREF = re.compile(r'href="([^"]+)"')
_STATIC = re.compile(r"^/static/(\d{8})/[^/]+\.pdf$", re.I)
_TAG = re.compile(r"<[^>]+>")


def _cell_text(fragment: str) -> str:
    return re.sub(r"\s+", "", html.unescape(_TAG.sub("", fragment)))


def parse_list(page: str) -> dict[int, ListedEdition]:
    """{edition: its result PDF} of the editions the page lists with one."""

    found: dict[int, ListedEdition] = {}
    heads = list(_EDITION_H1.finditer(page))
    for position, head in enumerate(heads):
        end = heads[position + 1].start() if position + 1 < len(heads) else len(page)
        section = page[head.end() : end]
        links = []
        for row in _ROW.findall(section):
            cells = _CELL.findall(row)
            if len(cells) < 2 or "評鑑結果" not in _cell_text(cells[1]):
                continue
            links.extend(
                html.unescape(href)
                for href in _HREF.findall(row)
                if href.lower().endswith(".pdf")
            )
        edition = int(head.group(1))
        if not links:
            continue  # results not out yet
        if len(set(links)) > 1:
            raise EvaluationError(f"第 {edition} 屆 links {len(set(links))} results")
        match = _STATIC.match(links[0])
        if match is None:
            raise EvaluationError(f"第 {edition} 屆's link does not read: {links[0]}")
        try:
            path_date = datetime.strptime(match.group(1), "%Y%m%d").date()
        except ValueError as exc:
            raise EvaluationError(f"第 {edition} 屆's link date: {links[0]}") from exc
        listed = ListedEdition(edition, int(head.group(2)) + 1911, links[0], path_date)
        if found.get(edition, listed) != listed:
            raise EvaluationError(f"第 {edition} 屆 is listed twice, differently")
        found[edition] = listed
    return found


# --- the result PDF ---------------------------------------------------------------


def pdf_text(data: bytes) -> list[str]:
    """The plain text of each page."""

    import pypdf

    if not data.startswith(b"%PDF"):
        raise EvaluationError(f"the answer is not a PDF: {data[:8]!r}")
    try:
        reader = pypdf.PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise EvaluationError("the PDF is encrypted")
        return [page.extract_text() or "" for page in reader.pages]
    except EvaluationError:
        raise
    except Exception as exc:  # a damaged file of the source, never a crash
        raise EvaluationError(f"unreadable PDF: {exc}") from exc


@dataclass
class Entry:
    group: str
    market: str | None
    status: str
    pct_from: int | None
    pct_to: int | None
    symbol: str
    name: str


@dataclass
class ParsedEdition:
    cover_date: date
    entries: list[Entry]
    # (group, market or None, band label): the count the PDF writes.
    expected: dict[tuple[str, str | None, str], int] = field(default_factory=dict)


_DIGITS = "零一二三四五六七八九"
_CHINESE_NUMBER = re.compile(r"^(?:([一二三四五六七八九])?十)?([一二三四五六七八九])?$")


def chinese_number(text: str) -> int:
    """一 to 九十九 (百 is 100); ValueError otherwise."""

    if text == "一百":
        return 100
    match = _CHINESE_NUMBER.match(text)
    if not text or match is None:
        raise ValueError(text)
    tens, ones = match.groups()
    value = _DIGITS.index(ones) if ones else 0
    if "十" in text:
        value += 10 * (_DIGITS.index(tens) if tens else 1)
    return value


def edition_name(edition: int) -> str:
    """第 n 屆 as written in 第 1、2 屆's title (一 to 九十九)."""

    tens, ones = divmod(edition, 10)
    text = ("" if tens < 2 else _DIGITS[tens]) + ("十" if tens else "")
    return text + (_DIGITS[ones] if ones else "")


_COVER = re.compile(r"中華民國\s*(\d{2,3})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
_PART_MARKET = re.compile(r"^陸、評鑑結果公布名單")
_PART_GROUP = re.compile(r"^柒、評鑑結果公布名單")
_PART_END = re.compile(r"^[捌玖拾]、")
_ORDINAL = re.compile(r"^[一二三四五六七八九十]+、\s*(.+)$")
_BAND_NEW = re.compile(
    r"^【評鑑結果列為(?:前\s*(\d+)\s*%|(\d+)\s*%?\s*[至~～]\s*(\d+)\s*%)，"
    r"計\s*(\d+)\s*家(上市櫃|上市|上櫃)公司】$"
)
_EXCLUDED_NEW = re.compile(r"^【不列入受評計\s*(\d+)\s*家(上市|上櫃)公司】$")
_BAND_OLD = re.compile(r"^【評鑑結果列為前百分之(\S+?)(?:至前百分之(\S+?))?之公司】$")
_EXCLUDED_OLD = "【不列入受評公司】"
_OLD_COUNTS = re.compile(r"上市公司\s*(\d+)\s*家\s*、\s*上櫃公司\s*(\d+)\s*家")
_CODE = re.compile(r"^\d{4}[A-Z]?$")
_COLUMNS = re.compile(r"^(?:代號\s*簡\s*稱\s*)+$")
_PAGE_NUMBER = re.compile(r"^\d{1,3}$")
# What may go on a wrapped name: no digits, no prose punctuation.
_FRAGMENT = re.compile(r"^[^\d\s，。、：:；;（）()]{1,12}$")


def _flat(line: str) -> str:
    return re.sub(r"\s+", "", line)


def parse_edition(pages: list[str], edition: int, eval_year: int) -> ParsedEdition:
    """The edition's rows; EvaluationError when the PDF does not read as one."""

    if not pages:
        raise EvaluationError("the PDF has no pages")
    first = _flat(pages[0])
    titles = (f"第{edition_name(edition)}屆", f"{eval_year - 1911}年度")
    if not any(title in first for title in titles) or "評鑑結果" not in first:
        raise EvaluationError(f"page 1 is not the 第 {edition} 屆 results")
    cover = _COVER.search(pages[0])
    if cover is None:
        raise EvaluationError("page 1 has no 中華民國 date")
    try:
        cover_date = date(
            int(cover.group(1)) + 1911, int(cover.group(2)), int(cover.group(3))
        )
    except ValueError as exc:
        raise EvaluationError(
            f"the cover date does not read: {cover.group(0)}"
        ) from exc

    parsed = ParsedEdition(cover_date, [])
    part: str | None = None
    group = MARKET_GROUP
    market: str | None = None
    band: tuple[str, int | None, int | None, str] | None = (
        None  # status, from, to, label
    )
    old_counts: list[str] | None = None  # 第 1、2 屆: the lines before the lists
    last: Entry | None = None
    seen: set[tuple[str, str | None, str]] = set()

    def count(label: str, market_: str | None, value: int) -> None:
        key = (group, market_, label)
        if key in parsed.expected:
            raise EvaluationError(f"band {label} of {group} {market_} twice")
        parsed.expected[key] = value

    def close_old_counts() -> None:
        nonlocal old_counts
        if old_counts is None or band is None:
            return
        match = _OLD_COUNTS.search("".join(old_counts))
        if match is None:
            raise EvaluationError(f"band {band[3]} has no 上市／上櫃 counts")
        count(band[3], "sii", int(match.group(1)))
        count(band[3], "otc", int(match.group(2)))
        old_counts = None

    lines = [line.strip() for page in pages for line in page.splitlines()]
    for line in lines:
        flat = _flat(line)
        if part is None:
            if _PART_MARKET.match(flat):
                part = MARKET_GROUP
            continue
        if _PART_END.match(flat):
            break
        if not flat or _COLUMNS.match(flat) or _PAGE_NUMBER.match(flat):
            continue
        if _PART_GROUP.match(flat):
            close_old_counts()
            part, group, market, band, last = "group", "", None, None, None
            continue
        ordinal = _ORDINAL.match(flat)
        if ordinal and not _CODE.match(line.split()[0]):
            close_old_counts()
            name = ordinal.group(1)
            if part == MARKET_GROUP:
                found = {"上市公司": "sii", "上櫃公司": "otc"}.get(name)
                if found is None:
                    raise EvaluationError(f"unknown market heading {line!r}")
                market = found
            else:
                key = GROUPS.get(name.removesuffix("別"))
                if key is None:
                    raise EvaluationError(f"unknown group heading {line!r}")
                group, market = key, None
            band, last = None, None
            continue
        if flat.startswith("【"):
            close_old_counts()
            last = None
            if part != MARKET_GROUP and flat.startswith("【不列入"):
                raise EvaluationError(f"不列入受評 in a group: {line!r}")
            new = _BAND_NEW.match(flat)
            excluded_new = _EXCLUDED_NEW.match(flat)
            old = _BAND_OLD.match(flat)
            try:
                if new:
                    low = int(new.group(2)) - 1 if new.group(2) else 0
                    high = int(new.group(3) or new.group(1))
                    band = (RATED, low, high, f"{low}-{high}")
                    written = MARKETS.get(new.group(5))
                    if part == MARKET_GROUP and written != market:
                        raise EvaluationError(f"{line!r} under {market}")
                    if part != MARKET_GROUP and new.group(5) != "上市櫃":
                        raise EvaluationError(f"{line!r} in a group")
                    count(band[3], written, int(new.group(4)))
                elif excluded_new:
                    if MARKETS[excluded_new.group(2)] != market:
                        raise EvaluationError(f"{line!r} under {market}")
                    band = (EXCLUDED, None, None, EXCLUDED)
                    count(EXCLUDED, market, int(excluded_new.group(1)))
                elif old:
                    low = chinese_number(old.group(1))
                    high = chinese_number(old.group(2)) if old.group(2) else None
                    pct = (low - 1, high) if high is not None else (0, low)
                    band = (RATED, *pct, f"{pct[0]}-{pct[1]}")
                    market, old_counts = None, []
                elif flat == _EXCLUDED_OLD:
                    band = (EXCLUDED, None, None, EXCLUDED)
                    market, old_counts = None, []
                else:
                    raise EvaluationError(f"unknown heading {line!r}")
            except ValueError as exc:
                raise EvaluationError(f"unknown heading {line!r}") from exc
            if band[0] == RATED and not 0 <= band[1] < band[2] <= 100:
                raise EvaluationError(f"band {line!r} does not read")
            continue
        if band is None:
            if part == "group" and not group:
                raise EvaluationError(f"a line before the first group: {line!r}")
            last = None
            continue
        if flat in {"上市公司", "上櫃公司"} and part == MARKET_GROUP:
            # 第 1、2 屆: the market of the list below.
            close_old_counts()
            market, last = MARKETS[flat[:2]], None
            continue
        if old_counts is not None:
            old_counts.append(flat)
            continue
        tokens = line.split()
        lead: list[str] = []
        while tokens and not _CODE.match(tokens[0]):
            lead.append(tokens.pop(0))
        if lead:
            if last is None or not all(_FRAGMENT.match(word) for word in lead):
                if tokens:
                    raise EvaluationError(f"a list line does not read: {line!r}")
                last = None  # prose between lists
                continue
            last.name += "".join(lead)
        if not tokens:
            continue
        if part == MARKET_GROUP and market is None:
            raise EvaluationError(f"a list without a market: {line!r}")
        for token in tokens:
            if _CODE.match(token):
                key = (group, market, token)
                if key in seen:
                    raise EvaluationError(f"{token} twice in {group} {market}")
                seen.add(key)
                last = Entry(group, market, band[0], band[1], band[2], token, "")
                parsed.entries.append(last)
            elif last is not None:
                last.name += token
    close_old_counts()
    if part is None:
        raise EvaluationError("no 陸、評鑑結果公布名單")
    if not any(entry.status == RATED for entry in parsed.entries):
        raise EvaluationError("no rated company read")
    for entry in parsed.entries:
        entry.name = entry.name[:120]
    return parsed


def label_of(entry: Entry) -> str:
    if entry.status == EXCLUDED:
        return EXCLUDED
    return f"{entry.pct_from}-{entry.pct_to}"


def compare_counts(parsed: ParsedEdition) -> list[dict[str, Any]]:
    """The bands whose rows read differ from the count the PDF writes."""

    read = Counter(
        (
            entry.group,
            entry.market if entry.group == MARKET_GROUP else None,
            label_of(entry),
        )
        for entry in parsed.entries
    )
    differences = []
    for key in sorted(
        set(read) | set(parsed.expected), key=lambda k: (k[0], k[1] or "", k[2])
    ):
        written = parsed.expected.get(key)
        if read.get(key, 0) != written:
            group, market, label = key
            differences.append(
                {
                    "group": group,
                    "market": market,
                    "band": label,
                    "written": written,
                    "read": read.get(key, 0),
                }
            )
    return differences


def published_to(parsed: ParsedEdition) -> dict[str, int]:
    """{group: the lowest band's bottom the edition published}."""

    bottom: dict[str, int] = {}
    for entry in parsed.entries:
        if entry.status == RATED:
            bottom[entry.group] = max(bottom.get(entry.group, 0), entry.pct_to or 0)
    return bottom


# --- the database -----------------------------------------------------------------


def first_session_after(db: Session, day: date) -> date | None:
    """The first TWSE session after ``day`` in the database (within 30 days)."""

    return db.scalar(
        select(func.min(MarketBar.trading_date))
        .join(Instrument, Instrument.id == MarketBar.instrument_id)
        .where(
            Instrument.exchange == "TWSE",
            Instrument.instrument_type.in_(BAR_TYPES),
            MarketBar.trading_date > day,
            MarketBar.trading_date <= day + timedelta(days=30),
        )
    )


def instruments_of(
    db: Session, symbols: set[str], start: date, end: date
) -> dict[tuple[str, str], int]:
    """{(code, exchange): id} of the instruments with a bar from start to end; of
    two with one code and exchange, the one with the later bar."""

    rows = db.execute(
        select(
            Instrument.symbol,
            Instrument.exchange,
            Instrument.id,
            func.max(MarketBar.trading_date),
        )
        .join(MarketBar, MarketBar.instrument_id == Instrument.id)
        .where(
            Instrument.symbol.in_(sorted(symbols)),
            Instrument.instrument_type.in_(BAR_TYPES),
            MarketBar.trading_date >= start,
            MarketBar.trading_date <= end,
        )
        .group_by(Instrument.id)
    ).all()
    found: dict[tuple[str, str], tuple[date, int]] = {}
    for symbol, exchange, instrument_id, last in rows:
        key = (symbol, exchange)
        if key not in found or found[key] < (last, instrument_id):
            found[key] = (last, instrument_id)
    return {key: value[1] for key, value in found.items()}


def write_edition(
    db: Session,
    listed: ListedEdition,
    parsed: ParsedEdition,
    raw: RawPayload,
) -> dict[str, Any]:
    """Make the edition's rows the parsed ones; the counts."""

    data_as_of = max(parsed.cover_date, listed.path_date)
    available = first_session_after(db, data_as_of)
    if available is None:
        raise EvaluationError(f"no TWSE session after {data_as_of} in the database")
    markets = {
        entry.symbol: entry.market
        for entry in parsed.entries
        if entry.group == MARKET_GROUP and entry.status == RATED
    }
    instruments = instruments_of(
        db,
        {entry.symbol for entry in parsed.entries},
        date(listed.eval_year, 1, 1),
        available,
    )
    scope = published_to(parsed)
    wanted: dict[tuple[str, str | None, str], dict[str, Any]] = {}
    unmatched: set[str] = set()
    for entry in parsed.entries:
        market = (
            entry.market if entry.group == MARKET_GROUP else markets.get(entry.symbol)
        )
        exchanges = [EXCHANGES[market]] if market else []
        exchanges += [name for name in ("TWSE", "TPEx") if name not in exchanges]
        instrument_id = next(
            (
                instruments[(entry.symbol, name)]
                for name in exchanges
                if (entry.symbol, name) in instruments
            ),
            None,
        )
        if instrument_id is None:
            unmatched.add(entry.symbol)
        wanted[(entry.group, market, entry.symbol)] = {
            "eval_year": listed.eval_year,
            "instrument_id": instrument_id,
            "name_in_source": entry.name or None,
            "status": entry.status,
            "pct_from": entry.pct_from,
            "pct_to": entry.pct_to,
            "published_to_pct": scope.get(entry.group),
            "cover_date": parsed.cover_date,
            "path_date": listed.path_date,
            "available_date": available,
            "source": SOURCE,
            "data_as_of": data_as_of,
            "raw_payload_id": raw.id,
            "collected_at": raw.collected_at,
        }
    counts: Counter[str] = Counter()
    kept: dict[tuple[str, str | None, str], GovernanceEvaluation] = {}
    for row in db.scalars(
        select(GovernanceEvaluation).where(
            GovernanceEvaluation.edition == listed.edition
        )
    ):
        key = (row.group_name, row.market, row.symbol)
        if key in wanted and key not in kept:
            kept[key] = row
        else:
            db.delete(row)
            counts["removed"] += 1
    if counts["removed"]:
        db.flush()
    for key, values in wanted.items():
        row = kept.get(key)
        if row is None:
            group, market, symbol = key
            db.add(
                GovernanceEvaluation(
                    edition=listed.edition,
                    group_name=group,
                    market=market,
                    symbol=symbol,
                    **values,
                )
            )
            counts["inserted"] += 1
        elif any(getattr(row, name) != value for name, value in values.items()):
            for name, value in values.items():
                setattr(row, name, value)
            counts["updated"] += 1
        else:
            counts["unchanged"] += 1
    statuses = Counter((key[0], values["status"]) for key, values in wanted.items())
    return {
        "rows": len(wanted),
        "rated": sum(
            n for (g, s), n in statuses.items() if g == MARKET_GROUP and s == RATED
        ),
        "excluded": statuses[(MARKET_GROUP, EXCLUDED)],
        "group_rows": sum(n for (g, _s), n in statuses.items() if g != MARKET_GROUP),
        "published_to_pct": dict(sorted(scope.items())),
        "cover_date": parsed.cover_date.isoformat(),
        "path_date": listed.path_date.isoformat(),
        "available_date": available.isoformat(),
        "inserted": counts["inserted"],
        "updated": counts["updated"],
        "removed": counts["removed"],
        "unchanged": counts["unchanged"],
        # Codes without an instrument, once each.
        "unmatched": len(unmatched),
        "unmatched_codes": sorted(unmatched)[:MAX_LISTED],
    }


def _run(db: Session, key: str, run_date: date) -> IngestionRun:
    request_key = REQUEST_KEY.format(key=key)
    run = db.scalar(select(IngestionRun).where(IngestionRun.request_key == request_key))
    if run is None:
        run = IngestionRun(
            run_type=RUN_TYPE,
            source=SOURCE,
            run_date=run_date,
            status="running",
            request_key=request_key,
            data_as_of=run_date.isoformat(),
            metadata_json={},
        )
        db.add(run)
        # Committed: a failure later rolls back the rows, never the manifest.
        db.commit()
    return run


def _existing_run(db: Session, key: str) -> IngestionRun | None:
    return db.scalar(
        select(IngestionRun).where(
            IngestionRun.request_key == REQUEST_KEY.format(key=key)
        )
    )


def _stored_raw(db: Session, run: IngestionRun | None) -> RawPayload | None:
    raw_id = (run.metadata_json or {}).get("raw_payload_id") if run else None
    return db.get(RawPayload, raw_id) if raw_id is not None else None


def _fail(
    db: Session, run: IngestionRun, error: str, raw: RawPayload | None, **extra: Any
) -> None:
    run.status = "failed"
    run.error = error
    run.finished_at = utcnow()
    metadata = {**(run.metadata_json or {}), **extra, "error": error}
    if raw is not None:
        metadata["raw_payload_id"] = raw.id
    run.metadata_json = metadata
    db.commit()


# --- requests ---------------------------------------------------------------------


def list_request(year: int | None) -> tuple[str, dict[str, str] | None]:
    """(the endpoint kept in raw_payloads, the form posted) of a list page."""

    if year is None:
        return f"{LIST_URL} POST", None
    form = {"tab": "form1", "year": str(year), "_action_listCh": "搜尋"}
    return f"{LIST_URL} POST {urlencode(form)}", form


def file_url(path: str) -> str:
    return HOST + quote(path, safe="/()-_.")


def fetch_official(method: str, url: str, form: dict[str, str] | None = None) -> bytes:
    """One try of ``method`` (``form`` posted when given); the body of a 200."""

    import httpx

    try:
        response = httpx.request(
            method,
            url,
            data=form,
            headers={"User-Agent": "taiwan-stock-research/0.1"},
            timeout=REQUEST_TIMEOUT_SECONDS,
            verify=sources.official_tls_verify(url),
        )
    except httpx.HTTPError as exc:
        raise OfficialDataError(
            f"{url}: {sources.transport_failure_detail(exc)}"
        ) from exc
    if response.status_code != 200:
        raise OfficialDataError(f"{url} answered {response.status_code}")
    return response.content


class Pacer:
    """At least ``interval`` seconds between two requests, outside the quiet times."""

    def __init__(
        self,
        now: Callable[[], datetime],
        sleep: Callable[[float], None],
        monotonic: Callable[[], float],
        interval: float = REQUEST_INTERVAL_SECONDS,
    ) -> None:
        self.now, self.sleep, self.monotonic = now, sleep, monotonic
        self.interval = interval
        self.last: float | None = None
        self.waited = 0.0

    def before(self) -> None:
        while True:
            wait = quiet_wait_seconds(self.now())
            if wait <= 0:
                break
            self.sleep(wait)
            self.waited += wait
        if self.last is not None:
            gap = self.interval - (self.monotonic() - self.last)
            if gap > 0:
                self.sleep(gap)
        self.last = self.monotonic()


# --- the run ----------------------------------------------------------------------


def require_table(db: Session) -> None:
    if not inspect(db.get_bind()).has_table(GovernanceEvaluation.__tablename__):
        raise Refused("governance_evaluations is missing: run init-db first")


def _decode(body: bytes) -> str:
    try:
        return body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise EvaluationError("the list page is not UTF-8") from exc


def backfill(
    db: Session,
    first: int | None = None,
    last: int | None = None,
    *,
    reapply: bool = False,
    max_requests: int | None = None,
    fetch: Callable[..., bytes] = fetch_official,
    now: Callable[[], datetime] = utcnow,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> dict[str, Any]:
    if max_requests is not None and max_requests < 1:
        raise Refused("--max-requests must be 1 or more")
    if first is not None and first < FIRST_EDITION:
        raise Refused(f"--first-edition must be {FIRST_EDITION} or more")
    if first is not None and last is not None and last < first:
        raise Refused("--last-edition is before --first-edition")
    require_table(db)
    started = time.monotonic()
    pacer = Pacer(now, sleep, monotonic)
    requests = 0
    failures_in_a_row = 0
    aborted: str | None = None
    counts: dict[str, Any] = {
        "lists_requested": 0,
        "lists_reread": 0,
        "lists_failed": [],
        "editions": {},
        "done_before": 0,
        "requested": 0,
        "reapplied": 0,
        "success": 0,
        "failed": 0,
        "failed_editions": [],
        "not_listed": [],
        "rows": 0,
        "inserted": 0,
        "updated": 0,
        "removed": 0,
        "unchanged": 0,
        "unmatched": 0,
        "unmatched_codes": set(),
        "mismatches": [],
    }

    class Stop(Exception):
        pass

    def request(method: str, url: str, form: dict[str, str] | None = None) -> bytes:
        nonlocal requests, failures_in_a_row, aborted
        if max_requests is not None and requests >= max_requests:
            aborted = f"--max-requests {max_requests} reached"
            raise Stop
        pacer.before()
        requests += 1
        try:
            body = fetch(method, url, form)
        except Exception as exc:  # the source's failure, never a crash
            failures_in_a_row += 1
            if failures_in_a_row >= ABORT_AFTER_FAILURES:
                aborted = f"{failures_in_a_row} failed requests in a row"
            raise OfficialDataError(f"request failed: {exc}") from exc
        failures_in_a_row = 0
        return body

    def list_page(year: int | None) -> dict[int, ListedEdition]:
        """The editions a list page links; a year's page asked once."""

        key = f"list:{year or 'latest'}"
        # A year's page is that 受評年's; the latest page is of the day it is asked.
        run = _run(db, key, date(year, 1, 1) if year else _taipei(now()).date())
        raw = _stored_raw(db, run)
        endpoint, form = list_request(year)
        try:
            if year is not None and run.status == "success" and raw is not None:
                counts["lists_reread"] += 1
                body = unwrap_body(read_raw(raw))
            else:
                counts["lists_requested"] += 1
                raw = None
                body = request("POST", LIST_URL, form)
                captured = sources.capture_payload(
                    RAW_SOURCE,
                    endpoint,
                    wrap_body(endpoint, body),
                    str(year) if year else None,
                )
                raw = pipeline._upsert_raw_payload(db, run, captured)
                db.commit()
            listed = parse_list(_decode(body))
            if year is None and not listed:
                # A redesign, a renamed evaluation or a 200 maintenance page: never
                # a success that asks nothing.
                raise EvaluationError("the latest page lists no edition with results")
        except OfficialDataError as exc:
            db.rollback()
            _fail(db, run, str(exc), raw)
            counts["lists_failed"].append({"page": key, "error": str(exc)})
            if aborted:
                raise Stop from exc
            return {}
        run.status = "success"
        run.error = None
        run.records = len(listed)
        run.finished_at = utcnow()
        run.metadata_json = {
            "raw_payload_id": raw.id,
            "editions": {str(n): item.path for n, item in sorted(listed.items())},
        }
        db.commit()
        return listed

    def edition_done(edition: int) -> IngestionRun | None:
        run = _existing_run(db, f"edition:{edition}")
        return run if run is not None and run.status == "success" else None

    def write(
        edition: int, listed: ListedEdition, raw: RawPayload, body: bytes
    ) -> None:
        parsed = parse_edition(pdf_text(body), edition, listed.eval_year)
        written = write_edition(db, listed, parsed, raw)
        mismatches = compare_counts(parsed)
        run = _run(db, f"edition:{edition}", listed.path_date)
        run.status = "success"
        run.error = None
        run.records = written["rows"]
        run.finished_at = utcnow()
        run.metadata_json = {
            "raw_payload_id": raw.id,
            "source": SOURCE,
            "path": listed.path,
            "eval_year": listed.eval_year,
            # The PDF's own sha256 (raw.sha256 is the JSON wrapper's).
            "pdf_sha256": hashlib.sha256(body).hexdigest(),
            "mismatches": mismatches,
            **written,
        }
        db.commit()
        counts["success"] += 1
        counts["editions"][edition] = {
            key: written[key]
            for key in (
                "rows",
                "rated",
                "excluded",
                "group_rows",
                "published_to_pct",
                "available_date",
                "inserted",
                "updated",
                "removed",
                "unmatched",
            )
        }
        for key in ("rows", "inserted", "updated", "removed", "unchanged", "unmatched"):
            counts[key] += written[key]
        counts["unmatched_codes"].update(written["unmatched_codes"])
        for item in mismatches:
            counts["mismatches"].append({"edition": edition, **item})

    def failed(
        edition: int, run: IngestionRun, exc: Exception, raw: RawPayload | None
    ) -> None:
        db.rollback()
        _fail(db, run, str(exc), raw)
        counts["failed"] += 1
        counts["failed_editions"].append({"edition": edition, "error": str(exc)})

    try:
        if reapply:
            runs = db.scalars(
                select(IngestionRun).where(
                    IngestionRun.run_type == RUN_TYPE,
                    IngestionRun.request_key.like(REQUEST_KEY.format(key="edition:%")),
                    IngestionRun.status == "success",
                )
            ).all()
            for run in sorted(runs, key=lambda r: int(r.request_key.rsplit(":", 1)[1])):
                edition = int(run.request_key.rsplit(":", 1)[1])
                if edition < (first or FIRST_EDITION) or edition > (last or edition):
                    continue
                metadata = run.metadata_json or {}
                raw = _stored_raw(db, run)
                try:
                    if raw is None:
                        raise EvaluationError("the written edition has no raw payload")
                    match = _STATIC.match(metadata.get("path") or "")
                    if match is None:
                        raise EvaluationError("the written edition has no path")
                    listed = ListedEdition(
                        edition,
                        int(metadata["eval_year"]),
                        metadata["path"],
                        datetime.strptime(match.group(1), "%Y%m%d").date(),
                    )
                    counts["reapplied"] += 1
                    write(edition, listed, raw, unwrap_body(read_raw(raw)))
                except OfficialDataError as exc:
                    failed(edition, run, exc, raw)
        else:
            listed = list_page(None)
            newest = max(listed, default=0)
            wanted = range(first or FIRST_EDITION, (last or newest) + 1)
            for edition in wanted:
                done = edition_done(edition)
                item = listed.get(edition)
                if done is not None and (
                    item is None or (done.metadata_json or {}).get("path") == item.path
                ):
                    # Written, and the latest page links the same PDF (or no longer
                    # lists the edition: a year's page is final).
                    counts["done_before"] += 1
                    continue
                if item is None:
                    # Only the editions not known yet: the latest page's links of
                    # the newest editions win over a year page's (maybe stored) ones.
                    for number, found in list_page(FIRST_YEAR + edition - 1).items():
                        listed.setdefault(number, found)
                    item = listed.get(edition)
                if item is None:
                    counts["not_listed"].append(edition)
                    continue
                run = _run(db, f"edition:{edition}", item.path_date)
                raw = None
                try:
                    counts["requested"] += 1
                    url = file_url(item.path)
                    body = request("GET", url)
                    if not body.startswith(b"%PDF"):
                        # An error page with a 200: not stored, asked again.
                        raise EvaluationError(f"the answer is not a PDF: {body[:8]!r}")
                    captured = sources.capture_payload(
                        RAW_SOURCE,
                        url,
                        wrap_body(url, body),
                        item.path_date.isoformat(),
                    )
                    raw = pipeline._upsert_raw_payload(db, run, captured)
                    db.commit()
                    write(edition, item, raw, body)
                except OfficialDataError as exc:
                    failed(edition, run, exc, raw)
                    if aborted:
                        break
    except Stop:
        db.rollback()
    counts["changed"] = counts["inserted"] + counts["updated"] + counts["removed"]
    counts["unmatched_codes"] = sorted(counts["unmatched_codes"])[:MAX_LISTED]
    counts["waited_seconds"] = round(pacer.waited, 1)
    failures = (
        counts["failed"] + len(counts["lists_failed"]) + len(counts["not_listed"])
    )
    return {
        "status": "partial" if failures or aborted else "success",
        "requests": requests,
        "aborted": aborted,
        **counts,
        "duration_seconds": round(time.monotonic() - started, 1),
    }


def run_governance_backfill(
    first: int | None = None,
    last: int | None = None,
    *,
    reapply: bool = False,
    max_requests: int | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """``worker.cli governance-evaluations backfill``: refused off the research DB."""

    refused = research_refusal(db_path)
    if refused is not None:
        return {"status": "refused", "error": refused}
    from app.db import SessionLocal

    with SessionLocal() as db:
        try:
            return backfill(db, first, last, reapply=reapply, max_requests=max_requests)
        except Refused as exc:
            db.rollback()
            return {"status": "refused", "error": str(exc)}
