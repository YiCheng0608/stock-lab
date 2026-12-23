"""US patents (PatentsView's final release) into the research database (#1747).

The release of 2024-12-31 (granted patents, 1976 on) as it stands on Zenodo,
record 15783125, CC BY 4.0: the patents with an assignee in Taiwan or one that
is a listed company by name, their CPC subclasses, what they cite (with the
cited patents' subclasses) and what cites them (#1641 decision 7839132690; the
user's conditions in #1 7941424857: the research database only, never shown or
passed on, the files never in the repo).

- ``fetch`` asks Zenodo and writes files only (``--dir``): the record's file
  list once, then the six ``FILES``, a request each.  A file is whole only when
  its size and MD5 are the record's; ``manifest.json`` keeps the DOI, the
  record, each file's size, MD5, SHA-256 and when, ``requests.jsonl`` every
  request.  A file cut short stays as ``.part`` and the next run asks for the
  rest (Range).  The first failure stops the run: nothing is asked twice.
- ``name-map`` writes ``us_name_map.json`` (0 requests): 智慧局's English
  applicant names of the rows of ``patent_grants`` matched to a company, for
  the days ``name_map.json`` gives the Chinese name (``build_us_map``).  With
  the files there it first reads each one's header, and also writes ``us_name_review.json``, what the map would
  match, for the review before anything is written.
- ``apply`` reads the zips as streams (never unpacked to disk) into
  ``us_patents``, ``us_patent_assignees``, ``us_patent_classes`` and
  ``us_patent_citations``: one ``ingestion_runs`` row, written with the same
  files and map is ``unchanged``; a run cut short starts over.
  ``--rematch`` gives the written assignees another map's companies (0
  requests, no zip read): see ``rematch``.
- ``drop-zips`` deletes the zips once the tables hold what the run wrote.  The
  manifest keeps them as dropped: ``fetch`` asks again only with ``--again``.

Requests: ``REQUEST_INTERVAL_SECONDS`` apart, none in the quiet times (Taipei
21:15～23:30, 10 minutes around every even hour).  A download may run over an
even hour, never into 21:15: it starts only if it would end before (at
``ASSUMED_RATE``), and is cut there otherwise.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
import shutil
import sys
import time
import unicodedata
import zipfile
from array import array
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from operator import itemgetter
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator

from sqlalchemy import delete, func, inspect, select, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session, aliased

from app import config
from app.clock import utcnow
from app.models import (
    IngestionRun,
    Instrument,
    MarketBar,
    PatentGrant,
    RawPayload,
    UsPatent,
    UsPatentAssignee,
    UsPatentCitation,
    UsPatentClass,
)
from worker import sources
from worker.patent_gazette import (
    TAIWAN,
    Instruments,
    Match,
    NameEntry,
    NameMap,
    Pacer,
    Refused,
    available_of,
    aware,
    entry_of,
    manual_items,
    match_of,
)
from worker.quarterly_xbrl import research_refusal
from worker.sbl_daytrade_backfill import QUIET_END, QUIET_START, _taipei

RECORD = "15783125"
DOI = "10.5281/zenodo.15783125"
LICENSE = "CC-BY-4.0"
BASE_URL = f"https://zenodo.org/api/records/{RECORD}/files"
SOURCE = "patentsview_zenodo_20241231"
RAW_SOURCE = "patentsview"
RUN_TYPE = "us_patents"
REQUEST_KEY = f"us_patents:{RECORD}"
RELEASE_DATE = date(2024, 12, 31)

LOCATIONS = "g_location_disambiguated.tsv.zip"
PATENTS = "g_patent.tsv.zip"
ASSIGNEES = "g_assignee_disambiguated.tsv.zip"
CITATIONS = "g_us_patent_citation.tsv.zip"
CPC_CURRENT = "g_cpc_current.tsv.zip"
CPC_AT_ISSUE = "g_cpc_at_issue.tsv.zip"
# The smallest first: a wrong path or answer shows before the 2 GB one.
FILES = (LOCATIONS, PATENTS, CPC_AT_ISSUE, ASSIGNEES, CPC_CURRENT, CITATIONS)

# Every column a file is read for.
COLUMNS = {
    LOCATIONS: ("location_id", "disambig_country"),
    PATENTS: ("patent_id", "patent_type", "patent_date", "withdrawn"),
    ASSIGNEES: (
        "patent_id",
        "assignee_sequence",
        "assignee_id",
        "disambig_assignee_organization",
        "assignee_type",
        "location_id",
    ),
    CITATIONS: ("patent_id", "citation_patent_id", "citation_category"),
    CPC_CURRENT: ("patent_id", "cpc_sequence", "cpc_subclass"),
    CPC_AT_ISSUE: ("patent_id", "cpc_sequence", "cpc_subclass"),
}

# Never this project's name (the host learns nothing of who asks).
USER_AGENT = "python-httpx"
REQUEST_INTERVAL_SECONDS = 10.0
CONNECT_TIMEOUT_SECONDS = 60.0
READ_CHUNK = 1024 * 1024
CHECK_EVERY_BYTES = 64 * 1024 * 1024
ASSUMED_RATE = 200 * 1024  # bytes a second; 270 KB/s measured 2026-12-18
# Free space: to start a whole fetch (what is already here counts), and always.
START_FREE_BYTES = 9 * 1024**3
MIN_FREE_BYTES = 5 * 1024**3

MANIFEST = "manifest.json"
REQUEST_LOG = "requests.jsonl"
NAME_MAP = "us_name_map.json"
REVIEW = "us_name_review.json"
AVAILABLE_RULE = "second_session_after_grant"
BEFORE_RULE = "before_first_session"
SCHEME = "cpc_current"
BASIS = "patent_grants"
# A key this short is another company's abroad as often as not (MPI, TCI, DFI):
# it matches an assignee in Taiwan only.
SHORT_KEY = 4
# Where a company's own name is taken for the company: Taiwan, no country, and
# the places its rows are filed from.  Elsewhere (US, JP ...) a name like a
# listed company's is another company's more often than not, some decades older
# (#1747 decision 7961656987).  Its subsidiaries match in every country.
SELF_COUNTRIES = frozenset({TAIWAN, None, "CN", "HK", "KY", "VG", "SG"})
BATCH = 50_000
CACHE_KIB = 400_000
TABLES = (UsPatent, UsPatentAssignee, UsPatentClass, UsPatentCitation)

Log = Callable[[str], None]


class UsPatentError(sources.OfficialDataError):
    """A file or an answer that is not what the source says it is."""


def default_dir() -> Path:
    return Path(config.DATA_DIR) / "us_patents"


def _quiet_log(_message: str) -> None:
    return None


def stderr_log() -> Log:
    started = time.monotonic()

    def log(message: str) -> None:
        print(
            f"[{time.monotonic() - started:8.1f}s] {message}",
            file=sys.stderr,
            flush=True,
        )

    return log


# --- the manifest --------------------------------------------------------------------


def read_manifest(directory: Path) -> dict[str, Any]:
    path = directory / MANIFEST
    if not path.exists():
        return {
            "record": RECORD,
            "doi": DOI,
            "license": LICENSE,
            "listing": {},
            "files": {},
        }
    stored = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(stored, dict) or stored.get("record") != RECORD:
        raise Refused(f"{path} is not a manifest of record {RECORD}")
    return stored


def write_json(path: Path, data: Any) -> None:
    temporary = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    temporary.write_text(
        json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    os.replace(temporary, path)


def zip_here(directory: Path, name: str, entry: dict[str, Any] | None) -> bool:
    path = directory / name
    return bool(entry) and path.is_file() and path.stat().st_size == entry["size"]


def file_url(name: str) -> str:
    return f"{BASE_URL}/{name}/content"


def parse_listing(data: Any) -> dict[str, dict[str, Any]]:
    """{file name: size and md5} of the record's file list."""

    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        raise UsPatentError("the record's file list has no entries")
    found = {}
    for item in entries:
        name, size, checksum = (item.get(k) for k in ("key", "size", "checksum"))
        if name in FILES:
            if not isinstance(size, int) or not re.fullmatch(
                r"md5:[0-9a-f]{32}", str(checksum)
            ):
                raise UsPatentError(f"{name}: no size or md5 in the file list")
            found[name] = {"size": size, "md5": checksum.removeprefix("md5:")}
    missing = [name for name in FILES if name not in found]
    if missing:
        raise UsPatentError(f"the record does not list {missing}")
    return found


# --- fetch ---------------------------------------------------------------------------


class Host:
    """Zenodo over HTTPS; a redirect is an answer, not followed."""

    def _client(self):
        import httpx

        return httpx.Client(
            timeout=CONNECT_TIMEOUT_SECONDS,
            headers={"User-Agent": USER_AGENT, "Accept-Encoding": "identity"},
        )

    def listing(self) -> Any:
        with self._client() as client:
            response = client.get(BASE_URL)
            if response.status_code != 200:
                raise UsPatentError(f"HTTP {response.status_code}")
            return response.json()

    def download(self, url: str, start: int) -> Iterator[bytes]:
        """The file from byte START; UsPatentError unless the answer is that."""

        headers = {"Range": f"bytes={start}-"} if start else {}
        with (
            self._client() as client,
            client.stream("GET", url, headers=headers) as response,
        ):
            if response.status_code != (206 if start else 200):
                raise UsPatentError(f"HTTP {response.status_code}")
            given = response.headers.get("Content-Range", "")
            if start and not given.startswith(f"bytes {start}-"):
                raise UsPatentError(f"Content-Range {given!r}, asked from {start}")
            yield from response.iter_bytes(READ_CHUNK)


def daily_wait(moment: datetime, seconds: float) -> float:
    """Seconds to wait so that SECONDS of transfer do not run into Taipei
    ``QUIET_START``; 0 when they end before it."""

    local = _taipei(moment)
    start, end = (
        local.replace(hour=t.hour, minute=t.minute, second=0, microsecond=0)
        for t in (QUIET_START, QUIET_END)
    )
    if local < end and local + timedelta(seconds=seconds) > start:
        return (end - local).total_seconds()
    return 0.0


def fetch(
    directory: Path,
    *,
    again: bool = False,
    host: Any = None,
    now: Callable[[], datetime] = utcnow,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
    free_bytes: Callable[[Path], int] = lambda p: shutil.disk_usage(p).free,
    log: Log = _quiet_log,
) -> dict[str, Any]:
    """Download the files of the record that are not here; see the module doc."""

    now = aware(now)
    directory.mkdir(parents=True, exist_ok=True)
    manifest = read_manifest(directory)
    host = host or Host()
    pacer = Pacer(now, sleep, monotonic, REQUEST_INTERVAL_SECONDS)
    files = manifest["files"]
    result: dict[str, Any] = {
        "requests": 0,
        "downloaded": [],
        "kept": [],
        "dropped": [],
        "bytes": 0,
        "failed": {},
        "directory": str(directory),
    }
    wanted = []
    for name in FILES:
        entry = files.get(name)
        if zip_here(directory, name, entry):
            result["kept"].append(name)
        elif entry and entry.get("dropped_at") and not again:
            result["dropped"].append(name)
        else:
            wanted.append(name)

    def record(url: str, started: float, **extra: Any) -> None:
        line = {
            "at": now().isoformat(),
            "url": url,
            "seconds": round(monotonic() - started, 1),
            **extra,
        }
        with (directory / REQUEST_LOG).open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(line, ensure_ascii=False) + "\n")

    def list_files() -> None:
        pacer.before()
        started = monotonic()
        result["requests"] += 1
        try:
            manifest["listing"] = parse_listing(host.listing())
        except Exception as exc:
            record(BASE_URL, started, ok=False, error=str(exc)[:200])
            raise
        finally:
            pacer.done()
        record(BASE_URL, started, ok=True)
        write_json(directory / MANIFEST, manifest)

    def download(name: str) -> None:
        expected = manifest["listing"][name]
        url = file_url(name)
        part = directory / f"{name}.part"
        md5, sha256 = hashlib.md5(usedforsecurity=False), hashlib.sha256()
        held = part.stat().st_size if part.exists() else 0
        if held >= expected["size"]:
            part.unlink()
            held = 0
        if held:
            with part.open("rb") as handle:
                while chunk := handle.read(READ_CHUNK):
                    md5.update(chunk)
                    sha256.update(chunk)
        while True:
            wait = daily_wait(now(), (expected["size"] - held) / ASSUMED_RATE)
            if wait > 0:
                log(f"{name}: waits {wait:.0f} s for the daily run's time to pass")
                sleep(wait)
            pacer.before()
            if daily_wait(now(), (expected["size"] - held) / ASSUMED_RATE) <= 0:
                break
        log(f"{name}: from byte {held} of {expected['size']}")
        started = monotonic()
        result["requests"] += 1
        received = unchecked = 0
        try:
            with part.open("ab") as handle:
                for chunk in host.download(url, held):
                    handle.write(chunk)
                    md5.update(chunk)
                    sha256.update(chunk)
                    received += len(chunk)
                    unchecked += len(chunk)
                    if held + received > expected["size"]:
                        raise UsPatentError("more bytes than the record's size")
                    if unchecked >= CHECK_EVERY_BYTES:
                        unchecked = 0
                        if free_bytes(directory) < MIN_FREE_BYTES:
                            raise UsPatentError("free space under 5 GiB")
                        if daily_wait(now(), 0) > 0:
                            raise UsPatentError("ran into Taipei 21:15")
                handle.flush()
                os.fsync(handle.fileno())
            if held + received != expected["size"]:
                raise UsPatentError(
                    f"{held + received} bytes of {expected['size']} received"
                )
            if md5.hexdigest() != expected["md5"]:
                part.unlink()
                raise UsPatentError("the MD5 is not the record's")
        except Exception as exc:
            if part.exists() and part.stat().st_size > expected["size"]:
                part.unlink()
            record(
                url,
                started,
                ok=False,
                start=held,
                bytes=received,
                error=str(exc)[:200],
            )
            raise
        finally:
            pacer.done()
            result["bytes"] += received
        record(url, started, ok=True, start=held, bytes=received)
        os.replace(part, directory / name)
        files[name] = {
            "url": url,
            "doi": DOI,
            "record": RECORD,
            **expected,
            "sha256": sha256.hexdigest(),
            "fetched_at": now().isoformat(),
        }
        write_json(directory / MANIFEST, manifest)
        result["downloaded"].append(name)

    here = sum(p.stat().st_size for p in directory.glob("*.zip*"))
    try:
        if wanted:
            free = free_bytes(directory)
            if free < max(START_FREE_BYTES - here, MIN_FREE_BYTES):
                result["failed"]["disk"] = f"free space {free} bytes is too little"
            else:
                if not manifest["listing"]:
                    current = "listing"
                    list_files()
                for current in wanted:
                    download(current)
    except Exception as exc:  # the host's failure, never a crash or a retry
        result["failed"][current] = str(exc)[:300]
    return {
        "status": "partial" if result["failed"] else "success",
        "waited_seconds": round(pacer.waited, 1),
        **result,
    }


# --- the name map --------------------------------------------------------------------


_SUFFIXES = frozenset(
    "CO COMPANY CORP CORPORATION INC INCORPORATED LTD LIMITED LLC PLC GMBH AG SA"
    " BRANCH".split()
)


@lru_cache(maxsize=200_000)
def english_key(name: str | None) -> str:
    """An English company name as the map compares it: upper case, & as AND, no
    punctuation, no closing legal form (CO, LTD, CORP, INC ...), no leading
    THE, and no spaces (E-INK, E INK and EINK are one)."""

    text = unicodedata.normalize("NFKC", name or "").upper().replace("&", " AND ")
    words = re.sub(r"[^A-Z0-9]", " ", text).split()
    while words and words[-1] in _SUFFIXES:
        words.pop()
    if words[:1] == ["THE"]:
        words = words[1:]
    return "".join(words)


class UsNameMap(NameMap):
    key = staticmethod(english_key)

    def __init__(self, entries: Iterable[NameEntry], taiwan_only: Iterable[str]):
        super().__init__(entries)
        self.taiwan_only = frozenset(taiwan_only)

    @classmethod
    def of(cls, data: dict[str, Any]) -> UsNameMap:
        return cls((entry_of(i) for i in data["entries"]), data["taiwan_only"])

    def knows(self, name: str | None, country: str | None) -> bool:
        """Whether an assignee of NAME in COUNTRY may match on some day."""

        key = english_key(name)
        return key in self.by_name and (
            country == TAIWAN or key not in self.taiwan_only
        )


def map_digest(data: dict[str, Any]) -> str:
    kept = {k: data[k] for k in ("entries", "taiwan_only")}
    return hashlib.sha256(json.dumps(kept, sort_keys=True).encode()).hexdigest()


def _merged(
    spans: Iterable[tuple[date | None, date | None]],
) -> list[tuple[date | None, date | None]]:
    """The spans joined where they touch; None is open."""

    joined: list[list[date]] = []
    for low, high in sorted((a or date.min, b or date.max) for a, b in spans):
        if joined and (
            joined[-1][1] == date.max or low <= joined[-1][1] + timedelta(days=1)
        ):
            joined[-1][1] = max(joined[-1][1], high)
        else:
            joined.append([low, high])
    return [
        (None if a == date.min else a, None if b == date.max else b) for a, b in joined
    ]


def build_us_map(
    db: Session, chinese: NameMap, manual: Path | None = None
) -> dict[str, Any]:
    """The English name map and its counts.

    The bridge is ``patent_grants``: a row matched to a company has 智慧局's
    English name of the applicant beside the Chinese one.  The English name is
    that company's (or its subsidiary's) for the days ``name_map.json`` gives
    the Chinese name to it, of every Chinese name it stood beside.  A name of
    two companies on a day matches neither.  ``manual``: the ``us_patents``
    section of the manual file (``exclude`` drops the bridge's entries of a
    name, ``taiwan_only`` keeps a name to assignees in Taiwan)."""

    own, parent = aliased(Instrument), aliased(Instrument)
    rows = db.execute(
        select(
            PatentGrant.applicant_name_en,
            PatentGrant.applicant_name_zh,
            own.symbol,
            parent.symbol,
            func.min(PatentGrant.announce_date),
            func.max(PatentGrant.announce_date),
        )
        .outerjoin(own, own.id == PatentGrant.instrument_id)
        .outerjoin(parent, parent.id == PatentGrant.parent_instrument_id)
        .where(
            PatentGrant.match_method.is_not(None),
            PatentGrant.applicant_name_en.is_not(None),
        )
        .group_by(
            PatentGrant.applicant_name_en,
            PatentGrant.applicant_name_zh,
            own.symbol,
            parent.symbol,
        )
    ).all()
    counts: Counter[str] = Counter(bridge_names=len(rows))
    spans: dict[tuple[str, str, str], list] = defaultdict(list)
    for english, name, symbol, parent_symbol, first, last in rows:
        key = english_key(english)
        if len(key) < 2:
            counts["bridge_names_empty"] += 1
            continue
        relation = "self" if symbol else "subsidiary"
        company = symbol or parent_symbol
        held = [
            (e.valid_from, e.valid_to)
            for e in chinese.by_name.get(chinese.key(name), [])
            if e.symbol == company
            and e.relation == relation
            and (e.valid_from or date.min) <= last
            and first <= (e.valid_to or date.max)
        ]
        if not held:
            counts["bridge_names_not_in_map"] += 1
            continue
        spans[(key, company, relation)] += held
    entries = [
        NameEntry(key, symbol, low, high, "exact", relation, BASIS)
        for (key, symbol, relation), held in sorted(spans.items())
        for low, high in _merged(held)
    ]
    hand: list[NameEntry] = []
    excluded: set[str] = set()
    taiwan_only: set[str] = set()
    for item in manual_items(manual, "us_patents") if manual else []:
        key = english_key(item.get("name"))
        if not key:
            raise Refused(f"a manual entry without a name: {item}")
        if item.get("exclude"):
            excluded.add(key)
        elif item.get("taiwan_only"):
            taiwan_only.add(key)
        else:
            hand.append(entry_of({**item, "name": key, "basis": "manual"}, "manual"))
    known = set(
        db.scalars(
            select(Instrument.symbol).where(
                Instrument.symbol.in_({e.symbol for e in hand})
            )
        )
    )
    if unknown := sorted({e.symbol for e in hand} - known):
        raise Refused(f"manual entries of symbols not in the database: {unknown}")
    entries = [e for e in entries if e.name not in excluded] + hand
    taiwan_only |= {e.name for e in entries if len(e.name) <= SHORT_KEY} - {
        e.name for e in hand
    }
    owners: dict[str, set[str]] = defaultdict(set)
    for entry in entries:
        if entry.relation == "self":
            owners[entry.name].add(entry.symbol)
    kinds = Counter(f"{e.method}/{e.relation}" for e in entries)
    return {
        "version": 1,
        "generated_at": utcnow().isoformat(),
        "counts": {
            **counts,
            "entries": len(entries),
            "by_kind": dict(sorted(kinds.items())),
            "names": len({e.name for e in entries}),
            "symbols_named": len({e.symbol for e in entries if e.relation == "self"}),
            "parents_named": len({e.symbol for e in entries if e.relation != "self"}),
            "excluded_names": len(excluded),
            "taiwan_only_names": len(taiwan_only),
            "names_of_two_companies": sum(len(s) > 1 for s in owners.values()),
        },
        "names_of_two_companies": {
            k: sorted(s) for k, s in sorted(owners.items()) if len(s) > 1
        },
        "taiwan_only": sorted(taiwan_only),
        "entries": [e.to_json() for e in entries],
    }


# --- the tables of the release ---------------------------------------------------------


def read_rows(
    directory: Path, name: str, columns: tuple[str, ...]
) -> Iterator[tuple[str, ...]]:
    """The COLUMNS of each row of a zip's TSV, read as a stream (the zip's CRC is
    checked at its end), two COLUMNS or more; UsPatentError when a column is
    missing or a row is cut."""

    try:
        with zipfile.ZipFile(directory / name) as archive:
            members = [m for m in archive.namelist() if m.endswith(".tsv")]
            if len(members) != 1:
                raise UsPatentError(f"{name} holds {archive.namelist()}")
            with archive.open(members[0]) as raw:
                text = io.TextIOWrapper(raw, encoding="utf-8", newline="")
                reader = csv.reader(text, delimiter="\t")
                header = next(reader, [])
                missing = [c for c in columns if c not in header]
                if missing:
                    raise UsPatentError(f"{name} has no column {missing}: {header}")
                # The citations are 150 million rows: itemgetter is the fast way.
                pick = itemgetter(*(header.index(c) for c in columns))
                width = len(header)
                for row in reader:
                    if len(row) != width:
                        raise UsPatentError(
                            f"{name} line {reader.line_num}: {len(row)} of {width} columns"
                        )
                    yield pick(row)
    except (OSError, zipfile.BadZipFile, csv.Error, UnicodeDecodeError) as exc:
        raise UsPatentError(f"{name} does not read: {exc}") from exc


def check_files(directory: Path, names: Iterable[str]) -> dict[str, dict[str, str]]:
    """{file: its first row's values} of the columns each file is read for;
    UsPatentError naming every file that lacks one, with its header."""

    first, problems = {}, []
    for name in names:
        columns = COLUMNS[name]
        try:
            row = next(read_rows(directory, name, columns), None)
            if row is None:
                raise UsPatentError(f"{name} has no row")
            first[name] = dict(zip(columns, row))
        except UsPatentError as exc:
            problems.append(str(exc))
    if problems:
        raise UsPatentError("; ".join(problems))
    return first


# Up to 19,999,999 (the release ends near 12.2 million): a longer number in the
# citations is a slip of the source and must not size an array.
_NUMBER = re.compile(r"([A-Z]*)(1[0-9]{7}|[1-9][0-9]{0,6})")


class PatentValues:
    """A small number for each patent id (0 without one), an array for each kind
    of number (none, D, RE, PP ...): nine million patents in tens of MB."""

    def __init__(self, typecode: str) -> None:
        self.typecode = typecode
        self.arrays: dict[str, array] = {}
        self.others: dict[str, int] = {}

    def get(self, patent_id: str) -> int:
        match = _NUMBER.fullmatch(patent_id)
        if match is None:
            return self.others.get(patent_id, 0)
        values = self.arrays.get(match[1])
        number = int(match[2])
        return values[number] if values is not None and number < len(values) else 0

    def set(self, patent_id: str, value: int) -> None:
        match = _NUMBER.fullmatch(patent_id)
        if match is None:
            self.others[patent_id] = value
            return
        values = self.arrays.setdefault(match[1], array(self.typecode))
        number = int(match[2])
        if number >= len(values):
            grown = max(number + 1, len(values) * 5 // 4)
            values.frombytes(bytes((grown - len(values)) * values.itemsize))
        values[number] = value


EPOCH = date(1970, 1, 1)


@lru_cache(maxsize=10_000)
def _day_number(text: str) -> int:
    return (date.fromisoformat(text) - EPOCH).days


@lru_cache(maxsize=10_000)
def _day_of(number: int) -> date:
    return EPOCH + timedelta(days=number)


@dataclass
class Assignee:
    sequence: int
    assignee_id: str | None
    organization: str | None
    country: str | None
    assignee_type: str | None
    match: Match = field(default_factory=Match)
    outcome: str = "unmatched"


def match_assignee(
    names: UsNameMap,
    instruments: Instruments,
    organization: str | None,
    country: str | None,
    day: date,
) -> tuple[Match, str]:
    """An assignee's company on the grant date and how the name matched (a
    company itself only in ``SELF_COUNTRIES``)."""

    if not organization:
        return Match(), "person"
    if not names.knows(organization, country):
        return Match(), "unmatched"
    match, outcome = match_of(names, instruments, organization, day)
    if outcome == "unmatched":  # a name of the map, on another day
        return match, "out_of_period"
    if match.instrument_id and country not in SELF_COUNTRIES:
        return Match(), "foreign_name"
    return match, outcome


@dataclass
class Selection:
    """The patents to keep: their type and assignees, and every grant date."""

    dates: PatentValues
    types: dict[str, str | None]
    assignees: dict[str, list[Assignee]]
    counts: Counter[str]


def select_patents(
    directory: Path,
    names: UsNameMap,
    instruments: Instruments,
    log: Log = _quiet_log,
) -> Selection:
    """The patents with an assignee in Taiwan or matched on the grant date (a
    company itself only in ``SELF_COUNTRIES``)."""

    counts: Counter[str] = Counter()
    countries = {
        location: country or None
        for location, country in read_rows(directory, LOCATIONS, COLUMNS[LOCATIONS])
    }
    log(f"{len(countries)} locations")
    candidates: set[str] = set()
    for patent, organization, location in read_rows(
        directory,
        ASSIGNEES,
        ("patent_id", "disambig_assignee_organization", "location_id"),
    ):
        counts["file_assignee_rows"] += 1
        country = countries.get(location)
        if country == TAIWAN or names.knows(organization, country):
            candidates.add(patent)
    log(f"{counts['file_assignee_rows']} assignee rows, {len(candidates)} candidates")
    dates = PatentValues("H")
    types: dict[str, str | None] = {}
    for patent, kind, day, withdrawn in read_rows(directory, PATENTS, COLUMNS[PATENTS]):
        counts["file_patents"] += 1
        if withdrawn == "1":  # taken back before it was granted
            counts["file_withdrawn"] += 1
            if patent in candidates:
                counts["withdrawn_candidates"] += 1
            continue
        dates.set(patent, _day_number(day))
        if patent in candidates:
            types[patent] = kind or None
    counts["candidates_without_patent"] = (
        len(candidates) - len(types) - counts["withdrawn_candidates"]
    )
    log(f"{counts['file_patents']} patents")
    assignees: dict[str, list[Assignee]] = defaultdict(list)
    for patent, sequence, identity, organization, kind, location in read_rows(
        directory,
        ASSIGNEES,
        COLUMNS[ASSIGNEES],
    ):
        if patent not in types:
            continue
        country = countries.get(location)
        row = Assignee(
            int(sequence),
            identity or None,
            organization or None,
            country,
            kind or None,
        )
        if any(a.sequence == row.sequence for a in assignees[patent]):
            raise UsPatentError(f"{patent} assignee {sequence} twice")
        row.match, row.outcome = match_assignee(
            names, instruments, row.organization, country, _day_of(dates.get(patent))
        )
        counts["foreign_names_left_out"] += row.outcome == "foreign_name"
        assignees[patent].append(row)
    kept = {
        patent: sorted(rows, key=lambda a: a.sequence)
        for patent, rows in assignees.items()
        if any(a.country == TAIWAN or a.match.method for a in rows)
    }
    log(f"{len(kept)} patents kept")
    return Selection(dates, {p: types[p] for p in kept}, kept, counts)


def outcome_years(selection: Selection) -> dict[str, dict[str, int]]:
    return _years(
        (_day_of(selection.dates.get(patent)), rows)
        for patent, rows in selection.assignees.items()
    )


def _years(patents: Iterable[tuple[date, list[Assignee]]]) -> dict[str, dict[str, int]]:
    """By grant year: the patents and, of the assignee rows in Taiwan
    (``tw_``) and elsewhere (``foreign_``), how the name matched."""

    years: dict[int, Counter[str]] = defaultdict(Counter)
    for day, rows in patents:
        year = years[day.year]
        year["patents"] += 1
        year["tw_patents"] += any(a.country == TAIWAN for a in rows)
        for row in rows:
            if row.country == TAIWAN:
                year["tw_rows"] += 1
                year[f"tw_{row.outcome}"] += 1
            elif row.match.method:
                year[f"foreign_{row.outcome}"] += 1
    return {str(y): dict(c) for y, c in sorted(years.items())}


def review_of(selection: Selection, symbols: dict[int, str]) -> dict[str, Any]:
    """What to read before anything is written: the matched names, the ones
    outside Taiwan apart, and the names in Taiwan with no match, most first."""

    matched: Counter[tuple] = Counter()
    foreign: Counter[tuple] = Counter()
    unmatched: Counter[tuple] = Counter()
    for rows in selection.assignees.values():
        for row in rows:
            if row.match.method:
                company = row.match.instrument_id or row.match.parent_instrument_id
                counter = matched if row.country == TAIWAN else foreign
                counter[
                    (row.organization, row.country, symbols[company], row.outcome)
                ] += 1
            elif row.country == TAIWAN and row.organization:
                unmatched[(row.organization, row.outcome)] += 1
    return {
        "years": outcome_years(selection),
        "counts": dict(selection.counts),
        "matched": [[*k, n] for k, n in matched.most_common()],
        "matched_outside_taiwan": [[*k, n] for k, n in foreign.most_common()],
        "unmatched_in_taiwan": [[*k, n] for k, n in unmatched.most_common(1000)],
    }


# --- apply ---------------------------------------------------------------------------


def require_tables(db: Session) -> None:
    present = inspect(db.get_bind())
    for table in TABLES:
        if not present.has_table(table.__tablename__):
            raise Refused(f"{table.__tablename__} is missing: run init-db first")


def table_counts(db: Session) -> dict[str, int]:
    return {
        t.__tablename__: db.scalar(select(func.count()).select_from(t)) for t in TABLES
    }


def check_zips(directory: Path, manifest: dict[str, Any], log: Log) -> None:
    """Every zip is here with the manifest's size and SHA-256."""

    for name in FILES:
        entry = manifest["files"].get(name)
        if not zip_here(directory, name, entry):
            raise Refused(f"{name} is not in {directory}: run us-patents fetch first")
        with (directory / name).open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        if digest != entry["sha256"]:
            raise UsPatentError(f"{name} is not the manifest's SHA-256")
    log("the zips are the manifest's")


class Writer:
    """Rows of one table in batches; a row whose key is there is left out.
    ROOM is asked before each batch and raises when the disk is too full."""

    def __init__(self, db: Session, model: Any, room: Callable[[], None]) -> None:
        self.db = db
        self.room = room
        self.statement = insert(model.__table__).on_conflict_do_nothing()
        self.rows: list[dict[str, Any]] = []
        self.given = 0

    def add(self, **row: Any) -> None:
        self.rows.append(row)
        if len(self.rows) >= BATCH:
            self.flush()

    def flush(self) -> None:
        if self.rows:
            self.room()
            self.db.connection().execute(self.statement, self.rows)
            self.db.commit()
            self.given += len(self.rows)
            self.rows = []


def raw_ids(db: Session, run: IngestionRun, manifest: dict[str, Any]) -> dict[str, int]:
    """{file: raw_payloads id}: the raw capture is the file's manifest entry (its
    DOI, URL, size and checksums), the zip itself is not kept."""

    ids = {}
    for name in FILES:
        entry = {k: v for k, v in manifest["files"][name].items() if k != "dropped_at"}
        captured = sources.capture_payload(
            RAW_SOURCE,
            entry["url"],
            {"file": name, "license": LICENSE, **entry},
            RELEASE_DATE.isoformat(),
            collected_at=datetime.fromisoformat(entry["fetched_at"]),
        )
        row = db.scalar(
            select(RawPayload)
            .where(
                RawPayload.source == RAW_SOURCE,
                RawPayload.endpoint == entry["url"],
                RawPayload.sha256 == captured.sha256,
            )
            .limit(1)
        )
        if row is None:
            row = RawPayload(
                ingestion_run_id=run.id,
                source=RAW_SOURCE,
                endpoint=entry["url"],
                payload_path=str(captured.payload_path),
                sha256=captured.sha256,
                data_as_of=RELEASE_DATE.isoformat(),
                collected_at=datetime.fromisoformat(entry["fetched_at"])
                .astimezone(timezone.utc)
                .replace(tzinfo=None),
            )
            db.add(row)
            db.flush()
        ids[name] = row.id
    db.commit()
    return ids


def write_patents(
    db: Session, chosen: Selection, raws: dict[str, int], room: Callable[[], None]
) -> None:
    first_session = db.scalar(
        select(func.min(MarketBar.trading_date))
        .join(Instrument, Instrument.id == MarketBar.instrument_id)
        .where(Instrument.exchange == "TWSE", Instrument.instrument_type == "stock")
    )
    if first_session is None:
        raise Refused("the database has no TWSE session")
    sessions: dict[date, date | None] = {}
    patents = Writer(db, UsPatent, room)
    assignees = Writer(db, UsPatentAssignee, room)
    for patent in sorted(chosen.assignees):
        granted = _day_of(chosen.dates.get(patent))
        before = granted < first_session
        patents.add(
            patent_id=patent,
            patent_date=granted,
            patent_type=chosen.types[patent],
            available_date=None if before else available_of(db, granted, sessions),
            available_rule=BEFORE_RULE if before else AVAILABLE_RULE,
            source=SOURCE,
            raw_payload_id=raws[PATENTS],
            data_as_of=RELEASE_DATE,
        )
        for row in chosen.assignees[patent]:
            assignees.add(
                patent_id=patent,
                assignee_sequence=row.sequence,
                assignee_id=row.assignee_id,
                organization=row.organization,
                country=row.country,
                assignee_type=row.assignee_type,
                instrument_id=row.match.instrument_id,
                parent_instrument_id=row.match.parent_instrument_id,
                match_method=row.match.method,
                match_basis=row.match.basis,
                raw_payload_id=raws[ASSIGNEES],
            )
    patents.flush()
    assignees.flush()


def write_citations(
    db: Session,
    directory: Path,
    chosen: Selection,
    raw_id: int,
    counts: Counter[str],
    room: Callable[[], None],
) -> PatentValues:
    """The citations from and to the kept patents; which patents need classes."""

    kept = chosen.assignees
    wanted = PatentValues("B")
    for patent in kept:
        wanted.set(patent, 1)
    writer = Writer(db, UsPatentCitation, room)
    for citing, cited, category in read_rows(directory, CITATIONS, COLUMNS[CITATIONS]):
        counts["file_citations"] += 1
        backward, forward = citing in kept, cited in kept
        if not cited or not (backward or forward):
            continue
        day = chosen.dates.get(citing)
        if not day:  # withdrawn, or not in g_patent
            counts["citing_patent_without_date"] += 1
            continue
        if backward:
            wanted.set(cited, 1)
        counts["backward"] += backward
        counts["forward"] += forward
        writer.add(
            patent_id=citing,
            cited_patent_id=cited,
            citation_category=category or None,
            citing_date=_day_of(day),
            raw_payload_id=raw_id,
        )
    writer.flush()
    counts["citation_rows_given"] = writer.given
    return wanted


_SUBCLASS = re.compile(r"[A-HY][0-9]{2}[A-Z]")


def subclasses(
    directory: Path, name: str, wanted: Callable[[str], Any], counts: Counter[str]
) -> Iterator[tuple[str, dict[str, int]]]:
    """(patent, {CPC subclass: its first sequence}) for each run of rows of a
    wanted patent."""

    current: str | None = None
    found: dict[str, int] = {}
    for patent, sequence, code in read_rows(directory, name, COLUMNS[name]):
        if patent != current:
            if found:
                yield current, found
            current, found = patent, {}
            keep = wanted(patent)
        if not keep:
            continue
        if not _SUBCLASS.fullmatch(code):
            counts[f"unread_classes:{name}"] += 1
            continue
        number = int(sequence)
        found[code] = min(found.get(code, number), number)
    if found:
        yield current, found


def write_classes(
    db: Session,
    directory: Path,
    chosen: Selection,
    wanted: PatentValues,
    raw_id: int,
    counts: Counter[str],
    room: Callable[[], None],
) -> dict[str, dict[str, int]]:
    """The subclasses of the wanted patents; by grant year, of the kept patents
    classified both at issue and now, how many have another set now."""

    writer = Writer(db, UsPatentClass, room)
    now: dict[str, set[str]] = defaultdict(set)
    for patent, found in subclasses(directory, CPC_CURRENT, wanted.get, counts):
        for code, sequence in found.items():
            writer.add(
                patent_id=patent,
                scheme=SCHEME,
                class_code=sys.intern(code),
                sequence=sequence,
                raw_payload_id=raw_id,
            )
        if patent in chosen.assignees:
            now[patent].update(map(sys.intern, found))
    writer.flush()
    counts["class_rows_given"] = writer.given
    if not writer.given:
        raise UsPatentError(f"{CPC_CURRENT} gives no kept patent a subclass")
    then: dict[str, set[str]] = defaultdict(set)
    for patent, found in subclasses(
        directory, CPC_AT_ISSUE, chosen.assignees.__contains__, counts
    ):
        then[patent].update(map(sys.intern, found))
    if not then:
        raise UsPatentError(f"{CPC_AT_ISSUE} gives no kept patent a subclass")
    years: dict[int, Counter[str]] = defaultdict(Counter)
    for patent in chosen.assignees:
        year = years[_day_of(chosen.dates.get(patent)).year]
        year["with_current"] += patent in now
        year["with_at_issue"] += patent in then
        if patent in now and patent in then:
            year["with_both"] += 1
            year["reclassified"] += now[patent] != then[patent]
    return {str(y): dict(c) for y, c in sorted(years.items())}


def _file_digests(manifest: dict[str, Any]) -> dict[str, str]:
    return {n: manifest["files"][n]["sha256"] for n in FILES if n in manifest["files"]}


def load_map(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise Refused(f"{path} is missing: run us-patents name-map first")
    return json.loads(path.read_text(encoding="utf-8"))


def _find_run(db: Session) -> IngestionRun | None:
    return db.scalar(
        select(IngestionRun).where(IngestionRun.request_key == REQUEST_KEY)
    )


def apply(
    db: Session,
    directory: Path,
    *,
    replace: bool = False,
    free_bytes: Callable[[Path], int] = lambda p: shutil.disk_usage(p).free,
    log: Log = _quiet_log,
) -> dict[str, Any]:
    """Write the release's kept rows (0 requests); see the module doc."""

    started = time.monotonic()
    require_tables(db)
    manifest = read_manifest(directory)
    data = load_map(directory / NAME_MAP)
    inputs = {
        "files": _file_digests(manifest),
        "name_map": map_digest(data),
        "self_countries": sorted(c or "" for c in SELF_COUNTRIES),  # "": none
    }
    run = _find_run(db)
    if run is not None and run.status == "success" and not replace:
        metadata = run.metadata_json or {}
        if metadata.get("inputs") != inputs:
            raise Refused(
                "written from other files, another name map or other SELF_COUNTRIES:"
                " --rematch gives the rows the map's companies, --replace writes again"
            )
        if table_counts(db) != metadata["rows"]:
            raise Refused(
                "the tables do not hold what the run wrote: --replace writes again"
            )
        return {
            "status": "success",
            "requests": 0,
            "changed": 0,
            "unchanged": True,
            "rows": metadata["rows"],
        }

    def room() -> None:
        free = free_bytes(directory)
        if free < MIN_FREE_BYTES:
            raise UsPatentError(
                f"free space {free} bytes, under 5 GiB: run again with more"
            )

    room()
    check_zips(directory, manifest, log)
    check_files(directory, FILES)
    if run is None:
        run = IngestionRun(
            run_type=RUN_TYPE,
            source=SOURCE,
            run_date=RELEASE_DATE,
            request_key=REQUEST_KEY,
            data_as_of=RELEASE_DATE.isoformat(),
        )
        db.add(run)
    run.status = "running"
    run.error = None
    run.metadata_json = {"inputs": inputs}
    db.commit()
    try:
        # A run cut short left rows without an end: start from none.
        for model in TABLES:
            db.execute(delete(model))
        db.commit()
        db.connection().exec_driver_sql(f"PRAGMA cache_size=-{CACHE_KIB}")
        names = UsNameMap.of(data)
        chosen = select_patents(directory, names, Instruments(db), log)
        raws = raw_ids(db, run, manifest)
        write_patents(db, chosen, raws, room)
        log("patents and assignees written")
        counts = chosen.counts
        wanted = write_citations(db, directory, chosen, raws[CITATIONS], counts, room)
        log(f"{counts['file_citations']} citations read, {counts['backward']} backward")
        classes = write_classes(
            db, directory, chosen, wanted, raws[CPC_CURRENT], counts, room
        )
        log("classes written")
        rows = table_counts(db)
        counts["citation_rows_repeated"] = (
            counts["citation_rows_given"] - rows["us_patent_citations"]
        )
        counts["class_rows_repeated"] = (
            counts["class_rows_given"] - rows["us_patent_classes"]
        )
        run.metadata_json = {
            "inputs": inputs,
            "doi": DOI,
            "rows": rows,
            "counts": dict(counts),
            "years": outcome_years(chosen),
            "class_years": classes,
        }
        run.records = sum(rows.values())
        run.status = "success"
        run.finished_at = utcnow()
        db.commit()
    except Exception as exc:
        db.rollback()
        run = _find_run(db)
        run.status = "failed"
        run.error = str(exc)[:300]
        run.finished_at = utcnow()
        db.commit()
        if isinstance(exc, UsPatentError):
            return {"status": "failed", "requests": 0, "error": str(exc)[:300]}
        raise
    return {
        "status": "success",
        "requests": 0,
        "changed": sum(rows.values()),
        "unchanged": False,
        **{k: v for k, v in run.metadata_json.items() if k != "inputs"},
        "duration_seconds": round(time.monotonic() - started, 1),
    }


MATCH_FIELDS = (
    "instrument_id",
    "parent_instrument_id",
    "match_method",
    "match_basis",
)


def _source_digest(db: Session) -> str:
    """The SHA-256 of the assignees but for ``MATCH_FIELDS``."""

    table = UsPatentAssignee.__table__
    columns = [c for c in table.columns if c.name not in MATCH_FIELDS]
    digest = hashlib.sha256()
    query = select(*columns).order_by(*table.primary_key.columns)
    for row in db.execute(query):
        digest.update(json.dumps(list(row), ensure_ascii=False).encode())
    return digest.hexdigest()


def rematch(db: Session, directory: Path, *, dry_run: bool = False) -> dict[str, Any]:
    """The companies of ``us_name_map.json`` again on the written assignees, by
    ``apply``'s own rule: 0 requests, no zip read, no row more or less.

    The tables hold the patents with an assignee in Taiwan or matched when they
    were written: a patent of a company only the new map knows, with no
    assignee in Taiwan, is not there to match; one kept for a match that is
    gone stays, unmatched (``patents_left_unmatched``).  One transaction,
    committed only when the four tables' row counts and every other column of
    the assignees are as before; ``dry_run`` counts and writes nothing.  The
    run takes the new map's digest and the years'
    counts, so the next ``apply`` is ``unchanged``."""

    require_tables(db)
    data = load_map(directory / NAME_MAP)
    run = _find_run(db)
    metadata = dict(run.metadata_json or {}) if run is not None else {}
    if run is None or run.status != "success":
        raise Refused("us-patents apply has not written the tables")
    if table_counts(db) != metadata["rows"]:
        raise Refused("the tables do not hold what the run wrote")
    names, instruments = UsNameMap.of(data), Instruments(db)
    digest = _source_digest(db)
    rows = db.execute(
        select(
            UsPatentAssignee.patent_id,
            UsPatentAssignee.assignee_sequence,
            UsPatentAssignee.organization,
            UsPatentAssignee.country,
            UsPatent.patent_date,
            *(getattr(UsPatentAssignee, f) for f in MATCH_FIELDS),
        ).join(UsPatent, UsPatent.patent_id == UsPatentAssignee.patent_id)
    ).all()
    patents: dict[str, tuple[date, list[Assignee]]] = {}
    changed = []
    for patent, sequence, organization, country, day, *before in rows:
        match, outcome = match_assignee(names, instruments, organization, country, day)
        after = [match.instrument_id, match.parent_instrument_id]
        after += [match.method, match.basis]
        if after != before:
            changed.append(
                {
                    "patent_id": patent,
                    "assignee_sequence": sequence,
                    **dict(zip(MATCH_FIELDS, after)),
                }
            )
        found = Assignee(sequence, None, organization, country, None, match, outcome)
        patents.setdefault(patent, (day, []))[1].append(found)
    result = {
        "status": "success",
        "requests": 0,
        "dry_run": dry_run,
        "changed": 0,
        "rematched": len(changed),
        "patents_left_unmatched": sum(
            not any(a.country == TAIWAN or a.match.method for a in found)
            for _day, found in patents.values()
        ),
        "rows": metadata["rows"],
        "years": _years(patents.values()),
    }
    inputs = {
        **metadata["inputs"],
        "name_map": map_digest(data),
        "self_countries": sorted(c or "" for c in SELF_COUNTRIES),
    }
    if dry_run or (not changed and inputs == metadata["inputs"]):
        db.rollback()
        return result
    if changed:
        db.execute(update(UsPatentAssignee), changed)
        if table_counts(db) != metadata["rows"] or _source_digest(db) != digest:
            db.rollback()
            raise UsPatentError("more than the companies would change: rolled back")
    run.metadata_json = {
        **metadata,
        "inputs": inputs,
        "years": result["years"],
        "rematched": {
            "at": utcnow().isoformat(),
            "rows": len(changed),
            "name_map_before": metadata["inputs"]["name_map"],
            "patents_left_unmatched": result["patents_left_unmatched"],
        },
    }
    db.commit()
    return result


def drop_zips(db: Session, directory: Path) -> dict[str, Any]:
    """Delete the zips the tables were written from; refused unless they were."""

    require_tables(db)
    manifest = read_manifest(directory)
    run = _find_run(db)
    metadata = (run.metadata_json or {}) if run is not None else {}
    if run is None or run.status != "success":
        raise Refused("us-patents apply has not written these files")
    if metadata["inputs"]["files"] != _file_digests(manifest):
        raise Refused("the tables were written from other files")
    if table_counts(db) != metadata["rows"]:
        raise Refused("the tables do not hold what the run wrote")
    dropped, freed = [], 0
    for name in FILES:
        path = directory / name
        if path.exists():
            freed += path.stat().st_size
            manifest["files"][name]["dropped_at"] = utcnow().isoformat()
            write_json(directory / MANIFEST, manifest)
            path.unlink()
            dropped.append(name)
    return {"status": "success", "requests": 0, "dropped": dropped, "bytes": freed}


# --- the commands ----------------------------------------------------------------------


def _directory(directory: str | None) -> Path:
    return Path(directory) if directory else default_dir()


def run_fetch(
    directory: str | None, *, again: bool = False, db_path: Path | None = None
) -> dict[str, Any]:
    """``worker.cli us-patents fetch``: refused off the research DB."""

    refused = research_refusal(db_path)
    if refused is not None:
        return {"status": "refused", "error": refused}
    try:
        return fetch(_directory(directory), again=again, log=stderr_log())
    except Refused as exc:
        return {"status": "refused", "error": str(exc)}


def _with_db(
    db_path: Path | None, work: Callable[[Session], dict[str, Any]]
) -> dict[str, Any]:
    refused = research_refusal(db_path)
    if refused is not None:
        return {"status": "refused", "error": refused}
    from app.db import SessionLocal

    with SessionLocal() as db:
        try:
            return work(db)
        except Refused as exc:
            db.rollback()
            return {"status": "refused", "error": str(exc)}
        except UsPatentError as exc:
            db.rollback()
            return {"status": "failed", "error": str(exc)}


def write_name_map(
    db: Session,
    directory: Path,
    chinese: Path,
    manual: Path | None = None,
    log: Log = _quiet_log,
) -> dict[str, Any]:
    if not chinese.exists():
        raise Refused(f"{chinese} is missing: run patent-gazette name-map first")
    files = read_manifest(directory)["files"]
    here = [n for n in FILES if zip_here(directory, n, files.get(n))]
    # Before anything else: a column apply would miss shows here, not after
    # the merge (#1753 review).
    first_rows = check_files(directory, here)
    log(f"the headers of {len(here)} files read")
    built = build_us_map(db, NameMap.load(chinese), manual)
    directory.mkdir(parents=True, exist_ok=True)
    write_json(directory / NAME_MAP, built)
    result = {
        "status": "success",
        "requests": 0,
        "map": str(directory / NAME_MAP),
        "first_rows": first_rows,
        **built["counts"],
    }
    if {LOCATIONS, PATENTS, ASSIGNEES} <= set(here):
        chosen = select_patents(directory, UsNameMap.of(built), Instruments(db), log)
        symbols = dict(db.execute(select(Instrument.id, Instrument.symbol)).all())
        review = review_of(chosen, symbols)
        write_json(directory / REVIEW, review)
        result |= {"review": str(directory / REVIEW), "years": review["years"]}
    return result


def run_name_map(
    directory: str | None,
    *,
    manual: str | None = None,
    chinese: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    source = (
        Path(chinese)
        if chinese
        else Path(config.DATA_DIR) / "patent_gazette" / "name_map.json"
    )
    return _with_db(
        db_path,
        lambda db: write_name_map(
            db,
            _directory(directory),
            source,
            Path(manual) if manual else None,
            stderr_log(),
        ),
    )


def run_apply(
    directory: str | None,
    *,
    replace: bool = False,
    rematch_only: bool = False,
    dry_run: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any]:
    if replace and rematch_only:
        return {"status": "refused", "error": "--replace or --rematch, not both"}
    if dry_run and not rematch_only:
        return {"status": "refused", "error": "--dry-run goes with --rematch"}
    if rematch_only:
        return _with_db(
            db_path, lambda db: rematch(db, _directory(directory), dry_run=dry_run)
        )
    return _with_db(
        db_path,
        lambda db: apply(db, _directory(directory), replace=replace, log=stderr_log()),
    )


def run_drop_zips(
    directory: str | None, *, db_path: Path | None = None
) -> dict[str, Any]:
    return _with_db(db_path, lambda db: drop_zips(db, _directory(directory)))
