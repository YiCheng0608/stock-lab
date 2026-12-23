"""智慧局專利公告公報 into the research database (Issue #1522).

Each issue's ``patent.xml`` of ``ftps://ftp.tipo.gov.tw/`` (implicit TLS, port
990, anonymous; 2013-01, 卷 40 期 1, on), only the grants with a Taiwan
applicant, into ``patent_grants`` (#1450 回報 7580317417 第 1、6 節, 決定
7580581816; the user's conditions in #1 7582403216: the research database
only, never shown or passed on, the files never in the repo).  ``index.xml``
lacks the 公告日, the application date and the kind (#1522 回報 7631754471).

Three commands, so the download never holds the research database (as
``fundamentals xbrl-fetch``／``xbrl-apply``):

- ``fetch`` asks the host and writes files only: each issue's file is stored as
  a raw capture (``<RAW_DIR>/tipo/<Y/m/d>/<sha256>.json``, kept as ``.json.gz``;
  a JSON wrapper of the file's text, its byte count and SHA-256), and the
  directory (``--dir``) gets ``manifest.json`` (per issue: the FTP path, the
  size the server states, its MDTM, the file's and the capture's SHA-256, the
  capture's path, when) and ``requests.jsonl`` (every command: time, command,
  path, reply, bytes, seconds).  A file is whole only when the bytes received
  equal the server's ``SIZE``: the server ends a whole transfer with ``426`` now
  and then (#1522 決定 7631951729), so the reply is logged, not trusted.  A
  file short of its size is a failure: not stored, asked again by the next run.
  An issue in the manifest whose capture is there is never asked again.
- ``name-map`` writes the name map (a JSON file beside the manifest, never in
  the repo), with no request: see ``build_name_map``.
- ``apply`` reads the stored captures (0 requests) into ``patent_grants``, one
  ``ingestion_runs`` row an issue (``patent_gazette:<卷期>``); a written issue
  is ``unchanged``.  ``--rematch`` gives the written rows the map's companies
  again (after the map changed), with no raw read.  An issue fetched again with
  other content (``fetch --recheck``) is compared with the written rows; the
  differences are listed, the written rows are never overwritten.

Requests: at least ``REQUEST_INTERVAL_SECONDS`` apart on the one host, none in
the quiet times (Taipei 21:15～23:30 and 10 minutes around every even hour,
``sbl_daytrade_backfill.quiet_wait_seconds``); a download starts only when the
next ``RETR_LOOKAHEAD`` is outside them too.  A failed request, a file cut
short and a file whole but not valid each count a failure; only an issue
stored (or a directory listed) resets the count, and ``ABORT_AFTER_FAILURES``
in a row stop the run (``aborted``), as does free space under
``MIN_FREE_BYTES`` where the captures go.  Only on the research database
(``quarterly_xbrl.research_refusal``); ``apply`` holds maintenance mode.

``available_date`` (決定第 6 項): the second TWSE session after the 公告日
(the file is dated the day after; the hour is not known), NULL until the
research DB knows it, filled by a later ``apply`` with no request.
"""

from __future__ import annotations

import ftplib
import gzip
import hashlib
import heapq
import html
import io
import json
import os
import re
import shutil
import socket
import ssl
import sys
import time
import unicodedata
import zipfile
from collections import Counter, defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Protocol
from xml.etree import ElementTree

from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

from app import config
from app.clock import utcnow
from app.models import (
    IngestionRun,
    Instrument,
    MarketBar,
    PatentGrant,
    RawPayload,
    XbrlInvestee,
    XbrlMainlandInvestee,
)
from app.raw_paths import payload_file, raw_file_exists, read_raw_bytes
from worker import sources
from worker.quarterly_xbrl import research_refusal
from worker.sbl_daytrade_backfill import _taipei, quiet_wait_seconds

HOST = "ftp.tipo.gov.tw"
PORT = 990
SOURCE = "tipo_patent_gazette"
RAW_SOURCE = "tipo"  # raw_payloads.source and the raw directory
RUN_TYPE = "patent_gazette"
REQUEST_KEY = "patent_gazette:{label}"
FIRST_VOLUME = 40  # 2013, the first issue with patent.xml
# 卷 40～44 (2013～2017) sit under /ftp/; from 卷 45 under the 民國 year.
OLD_LAYOUT_LAST_VOLUME = 44
# The gazette comes out on the 1st, 11th and 21st of each month: 36 issues a
# volume (the 民國 year directories list 36, #1450).
ISSUES_PER_VOLUME = 36
VOLUME_TO_AD = 1973  # 卷 43 is 2016
VOLUME_TO_ROC = 62  # 卷 43 is 民國 105
ROC_OFFSET = 1911
REQUEST_INTERVAL_SECONDS = 3.5
ABORT_AFTER_FAILURES = 5
# A wait longer than this closes the connection first; the next request connects.
IDLE_RECONNECT_SECONDS = 60
SOCKET_TIMEOUT_SECONDS = 120.0
RETR_MAX_SECONDS = 30 * 60
# A file takes about 2 minutes at 240 KB/s; one starts only when this much time
# after it is outside the quiet times too.
RETR_LOOKAHEAD = timedelta(minutes=10)
MAX_FILE_BYTES = 200 * 1024 * 1024
MIN_FREE_BYTES = 5 * 1024**3
READ_CHUNK = 64 * 1024
MANIFEST = "manifest.json"
REQUEST_LOG = "requests.jsonl"
NAME_MAP = "name_map.json"
PARTIAL = ".partial"
AVAILABLE_RULE = "second_session_after_announce"
TAIWAN = "TW"
MAX_LISTED = 50
_ISSUE_DIR = re.compile(r"PatentIsuRegSpecXMLB_(\d{3})(\d{3})$")


def default_dir() -> Path:
    return Path(config.DATA_DIR) / "patent_gazette"


class GazetteError(sources.OfficialDataError):
    """A file of the source that does not read; nothing of it is written."""


class Refused(ValueError):
    """Arguments or a database the run refuses."""


# --- issues and paths ----------------------------------------------------------------


def label_of(volume: int, issue: int) -> str:
    return f"{volume:03d}{issue:03d}"


def parse_label(label: str) -> tuple[int, int]:
    if not re.fullmatch(r"\d{6}", label or ""):
        raise Refused(f"{label!r} is not a 卷期 like 043016")
    volume, issue = int(label[:3]), int(label[3:])
    if volume < FIRST_VOLUME or issue < 1:
        raise Refused(f"{label}: the first issue is {label_of(FIRST_VOLUME, 1)}")
    return volume, issue


def volume_of_year(year: int) -> int:
    return year - VOLUME_TO_AD


def issue_dir(volume: int, issue: int) -> str:
    name = f"PatentIsuRegSpecXMLB_{label_of(volume, issue)}"
    if volume <= OLD_LAYOUT_LAST_VOLUME:
        return f"/ftp/{name}"
    return f"/PatentIsuRegSpecXMLB/{volume + VOLUME_TO_ROC}/{name}"


def file_path(volume: int, issue: int) -> str:
    return f"{issue_dir(volume, issue)}/patent.xml"


def file_url(path: str) -> str:
    return f"ftps://{HOST}{path}"


def old_layout_issues(first_volume: int, last_volume: int) -> list[str]:
    """The labels of the /ftp/ layout's volumes in range, ``ISSUES_PER_VOLUME``
    each: /ftp holds far more than the gazette and is not listed (its NLST gave
    nothing in 120 s, 2026-12-12)."""

    return [
        label_of(volume, issue)
        for volume in range(first_volume, min(last_volume, OLD_LAYOUT_LAST_VOLUME) + 1)
        for issue in range(1, ISSUES_PER_VOLUME + 1)
    ]


def listing_dirs(first_volume: int, last_volume: int) -> list[tuple[str, str]]:
    """[(key, directory)] whose names list the issues of the volumes (民國 year
    layout only: see ``old_layout_issues``)."""

    dirs: list[tuple[str, str]] = []
    for volume in range(max(first_volume, OLD_LAYOUT_LAST_VOLUME + 1), last_volume + 1):
        roc = volume + VOLUME_TO_ROC
        dirs.append((str(roc), f"/PatentIsuRegSpecXMLB/{roc}"))
    return dirs


_LIST_LINE = re.compile(
    r"^(?P<type>[-dl])[-rwxsStT]{9}[+.@]?\s+\d+\s+\S+\s+\S+\s+\d+"
    r"\s+[A-Z][a-z]{2}\s+\d{1,2}\s+(?:\d{1,2}:\d{2}|\d{4})\s(?P<name>.+)$"
)


def names_of_listing(lines: Iterable[str]) -> list[str]:
    """The names of a Unix ``LIST``: directories, links (the name before
    `` -> ``) and files; ``.`` and ``..`` left out.  GazetteError on a line
    of another form, so a listing not read is never taken for an empty one.

    ``NLST`` answers the 民國 year directories that hold real directories
    (107～111) with nothing at all, and only those holding links (112) with
    names (2026-12-12): ``LIST`` shows both."""

    names: list[str] = []
    for line in lines:
        line = line.rstrip("\r\n")
        if not line.strip() or re.fullmatch(r"total \d+", line.strip()):
            continue
        match = _LIST_LINE.match(line)
        if match is None:
            raise GazetteError(f"a LIST line not read: {line[:120]!r}")
        name = match.group("name")
        if match.group("type") == "l":
            name = name.split(" -> ", 1)[0]
        if name not in (".", ".."):
            names.append(name)
    return names


def issues_listed(names: Iterable[str]) -> list[str]:
    found = set()
    for name in names:
        match = _ISSUE_DIR.search(name.rstrip("/").rsplit("/", 1)[-1])
        if match:
            found.add(match.group(1) + match.group(2))
    return sorted(found)


# --- the file ------------------------------------------------------------------------


@dataclass(frozen=True)
class Applicant:
    seq: int
    name_zh: str | None
    name_en: str | None
    country: str | None


@dataclass(frozen=True)
class Grant:
    volume: int
    issue: int
    kind: str | None
    certificate_number: str
    announce_date: date | None
    application_number: str | None
    application_date: date | None
    ipc_main: str | None
    patent_citations: int | None
    other_citations: int | None
    applicants: tuple[Applicant, ...]
    # sha256 of the whole record with its application number taken out: what
    # tells two records of one certificate apart beyond the parsed fields
    # (title, drawings, inventors, agents, Locarno …); not compared.
    content: str | None = field(default=None, compare=False)

    @property
    def has_taiwan(self) -> bool:
        return any(a.country == TAIWAN for a in self.applicants)


@dataclass
class ParsedIssue:
    total_count: int | None
    grants: list[Grant] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    # records dropped by check_issue as another record of a kept certificate;
    # of those, the ones whose content beyond the parsed fields differs, and
    # the ones whose application date or applicant English name differs
    duplicates: int = 0
    duplicates_other_content: int = 0
    duplicates_fields_differ: int = 0


def _clean(text: str | None) -> str | None:
    if text is None:
        return None
    text = re.sub(r"\s+", " ", text).strip()
    return text or None


def parse_date(text: str | None) -> date | None:
    """A date of the file: 民國 ``105/06/01`` or ``1050601``, or AD ``20160601``;
    None when blank or not a date."""

    text = (text or "").strip()
    if not text:
        return None
    match = re.fullmatch(r"(\d{2,3})/(\d{1,2})/(\d{1,2})", text)
    if match:
        year, month, day = (int(g) for g in match.groups())
        year += ROC_OFFSET
    elif re.fullmatch(r"\d{8}", text):
        year, month, day = int(text[:4]), int(text[4:6]), int(text[6:])
    elif re.fullmatch(r"\d{7}", text):
        year, month, day = int(text[:3]) + ROC_OFFSET, int(text[3:5]), int(text[5:])
    else:
        return None
    try:
        return date(year, month, day)
    except ValueError:
        return None


def _name(
    addressbook: ElementTree.Element | None,
    tag: str,
    parts: tuple[str, ...],
    separator: str,
) -> str | None:
    if addressbook is None:
        return None
    element = addressbook.find(tag)
    if element is None:
        return None
    joined = separator.join(
        t for t in (_clean(element.findtext(p)) for p in parts) if t is not None
    )
    return _clean(joined)


def _count(grant: ElementTree.Element, holder: str, item: str) -> int | None:
    """How many ``item`` the grant's ``holder`` lists; None without a ``holder``
    (the file does not say there is none)."""

    holders = list(grant.iter(holder))
    if not holders:
        return None
    return sum(len(h.findall(item)) for h in holders)


def _int(text: str | None) -> int | None:
    text = (text or "").strip()
    return int(text) if text.isdigit() else None


def parse_grant(element: ElementTree.Element) -> Grant:
    data = element.find("tw-bibliographic-data-grant")
    if data is None:
        raise GazetteError("a grant without tw-bibliographic-data-grant")
    volume = _int(data.findtext("volno"))
    issue = _int(data.findtext("isuno"))
    certificate = _clean(
        data.findtext("certificate-number/document-id/doc-number")
    ) or _clean(data.findtext("publication-reference/document-id/doc-number"))
    if volume is None or issue is None or certificate is None:
        raise GazetteError("a grant without 卷、期 or 證書號")
    applicants = []
    for position, item in enumerate(data.findall("parties/applicants/applicant"), 1):
        book = item.find("addressbook")
        applicants.append(
            Applicant(
                _int(item.get("sequence")) or position,
                _name(book, "chinese-name", ("last-name", "first-name"), ""),
                _name(
                    book,
                    "english-name",
                    ("last-name", "first-name", "middle-name"),
                    " ",
                ),
                _clean(book.findtext("english-country")) if book is not None else None,
            )
        )
    number = data.find("application-reference/document-id/doc-number")
    application_number = _clean(number.text) if number is not None else None
    # The tail (text after the record) is not of the record, and iterparse
    # may not have read it yet.
    tail, element.tail = element.tail, None
    if number is not None:
        text, number.text = number.text, None
    whole = ElementTree.tostring(element, encoding="utf-8")
    element.tail = tail
    if number is not None:
        number.text = text
    if application_number:
        # Drawings sit under a directory named for the application number.
        whole = whole.replace(application_number.encode("utf-8"), b"")
    return Grant(
        volume=volume,
        issue=issue,
        kind=_clean(data.findtext("kindcode")),
        certificate_number=certificate,
        announce_date=parse_date(
            data.findtext("publication-reference/document-id/date")
        ),
        application_number=application_number,
        application_date=parse_date(
            data.findtext("application-reference/document-id/date")
        ),
        ipc_main=_clean(data.findtext("classification-ipc/main-classification")),
        patent_citations=_count(element, "refs", "ref"),
        other_citations=_count(element, "orefs", "oref"),
        applicants=tuple(applicants),
        content=hashlib.sha256(whole).hexdigest(),
    )


def parse_issue(data: bytes) -> ParsedIssue:
    """Every grant of a ``patent.xml``; GazetteError when it does not read whole."""

    if b"<!ENTITY" in data[: 64 * 1024]:
        raise GazetteError("the file declares an entity")
    parsed = ParsedIssue(None)
    try:
        for event, element in ElementTree.iterparse(
            io.BytesIO(data), events=("start", "end")
        ):
            if event == "start":
                if element.tag == "tw-patent-grants":
                    parsed.total_count = _int(element.get("total-count"))
                continue
            if element.tag == "tw-patent-grant":
                parsed.grants.append(parse_grant(element))
                element.clear()
    except ElementTree.ParseError as exc:
        raise GazetteError(f"the file does not read as XML: {exc}") from exc
    if parsed.total_count is None:
        raise GazetteError("the file states no total-count")
    if parsed.total_count != len(parsed.grants):
        raise GazetteError(
            f"total-count {parsed.total_count} but {len(parsed.grants)} grants"
        )
    return parsed


def _loose_fields(first: Grant, grant: Grant) -> list[str] | None:
    """The fields a record of ``first``'s certificate differs in that still
    leave it the same grant (application date, applicants' English names), or
    None when it differs in another parsed field."""

    if len(grant.applicants) != len(first.applicants):
        return None
    differ = []
    if grant.application_date != first.application_date:
        differ.append("application date")
    if any(a.name_en != b.name_en for a, b in zip(grant.applicants, first.applicants)):
        differ.append("applicant English name")
    same = replace(
        grant,
        application_number=first.application_number,
        application_date=first.application_date,
        applicants=tuple(
            replace(a, name_en=b.name_en)
            for a, b in zip(grant.applicants, first.applicants)
        ),
    )
    return differ if same == first else None


def check_issue(parsed: ParsedIssue, volume: int, issue: int) -> date:
    """The issue's 公告日; GazetteError when a grant is of another issue, two
    records share a certificate and differ in a parsed field other than those
    below, or no grant has a 公告日.

    Records of one certificate are one grant (the table's key is the
    certificate and the applicant's seq) when every parsed field (``Grant``:
    kind, 公告日, application date, IPC, citation counts, applicants in order)
    is the same but the application number, the application date and the
    applicants' English names: the first in the file is kept (one with an
    application number before one without), the others dropped, counted in
    ``duplicates`` and noted in ``problems``, one of three ways:

    - the application number alone differs, the rest of the record too
      (``Grant.content``): the note ends with the kept application;
    - the rest of the record differs (title, drawings, inventors, agents,
      Locarno; not compared): ``; other content differs``, counted in
      ``duplicates_other_content``.  卷 40 第 1 期: application numbers ending
      U01 and U02, the 8 drawings of other sizes;
    - the application date or an applicant's English name differs too:
      ``; differs in <fields>``, counted in ``duplicates_fields_differ``.
      卷 40 第 9、14、17、24 期: 2 to 10 applications of one design
      certificate (040017's ten: U02～U11), filed on other days, some with
      the applicant's English name written another way; the table has the
      kept record's date and names.

    Records with another number of applicants always fail."""

    seen: dict[str, int] = {}
    kept: list[Grant] = []
    days: Counter[date] = Counter()
    for grant in parsed.grants:
        if (grant.volume, grant.issue) != (volume, issue):
            raise GazetteError(
                f"{grant.certificate_number} is of 卷 {grant.volume} 期 {grant.issue}"
            )
        at = seen.get(grant.certificate_number)
        if at is not None:
            first = kept[at]
            differ = _loose_fields(first, grant)
            if differ is None:
                raise GazetteError(f"{grant.certificate_number} twice")
            if first.application_number is None and grant.application_number:
                kept[at], grant = grant, first
            note = (
                f"{grant.certificate_number} again with application"
                f" {grant.application_number}; kept {kept[at].application_number}"
            )
            parsed.duplicates += 1
            if differ:
                note += f"; differs in {', '.join(differ)}"
                parsed.duplicates_fields_differ += 1
            elif grant.content != kept[at].content:
                note += "; other content differs"
                parsed.duplicates_other_content += 1
            parsed.problems.append(note)
            continue
        seen[grant.certificate_number] = len(kept)
        kept.append(grant)
        if grant.announce_date is not None:
            days[grant.announce_date] += 1
    parsed.grants[:] = kept
    if not days:
        raise GazetteError("no grant has a 公告日")
    if len(days) > 1:
        parsed.problems.append(f"{len(days)} 公告日 in one issue: {sorted(days)}")
    return days.most_common(1)[0][0]


# --- the raw capture -----------------------------------------------------------------


def wrap_file(url: str, body: bytes) -> dict[str, Any]:
    """The raw capture of a file: its text (UTF-8) with its byte count and SHA-256."""

    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise GazetteError("the file is not UTF-8") from exc
    return {
        "url": url,
        "bytes": len(body),
        "sha256": hashlib.sha256(body).hexdigest(),
        "text": text,
    }


def unwrap_file(content: bytes) -> bytes:
    try:
        payload = json.loads(content)
    except ValueError as exc:
        raise GazetteError("the raw capture is not JSON") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("text"), str):
        raise GazetteError("the raw capture is not a wrapped file")
    body = payload["text"].encode("utf-8")
    if hashlib.sha256(body).hexdigest() != payload.get("sha256"):
        raise GazetteError("the raw capture's file is not its SHA-256")
    return body


def read_capture(payload_path: str, payload_sha256: str) -> bytes:
    """The file of a stored capture, both SHA-256 checked."""

    try:
        content = read_raw_bytes(payload_path)
    except OSError as exc:
        raise GazetteError(f"the raw capture is missing: {payload_path}") from exc
    if hashlib.sha256(content).hexdigest() != payload_sha256:
        raise GazetteError(f"the raw capture is not its SHA-256: {payload_path}")
    return unwrap_file(content)


# --- the manifest --------------------------------------------------------------------


def read_manifest(directory: Path) -> dict[str, Any]:
    path = directory / MANIFEST
    if not path.exists():
        return {"issues": {}, "listings": {}}
    stored = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(stored, dict) or not isinstance(stored.get("issues"), dict):
        raise Refused(f"{path} is not a manifest")
    stored.setdefault("listings", {})
    return stored


def write_manifest(directory: Path, manifest: dict[str, Any]) -> None:
    path = directory / MANIFEST
    temporary = path.with_name(f".{MANIFEST}.tmp-{os.getpid()}")
    temporary.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1, sort_keys=True),
        encoding="utf-8",
    )
    os.replace(temporary, path)


def stored_whole(entry: dict[str, Any] | None) -> bool:
    return bool(entry) and raw_file_exists(payload_file(entry.get("payload_path")))


# --- the FTPS client -----------------------------------------------------------------


@dataclass
class Retrieved:
    bytes: int
    reply: str  # the server's last reply (226, or 426 for a whole file now and then)
    note: str | None = None


class Client(Protocol):
    def connect(self) -> str: ...

    def names(self, path: str) -> list[str]: ...

    def size(self, path: str) -> int: ...

    def mdtm(self, path: str) -> str | None: ...

    def retrieve(
        self, path: str, target: Path, limit: int, deadline: float
    ) -> Retrieved: ...

    def close(self) -> None: ...


class _ImplicitFTPS(ftplib.FTP_TLS):
    """FTP over a TLS connection from the first byte (port 990)."""

    def connect(self, host="", port=0, timeout=-999, source_address=None):
        self.host, self.port = host, port
        if timeout != -999:
            self.timeout = timeout
        raw = socket.create_connection((host, port), self.timeout)
        self.af = raw.family
        self.sock = self.context.wrap_socket(raw, server_hostname=host)
        self.file = self.sock.makefile("r", encoding=self.encoding)
        self.welcome = self.getresp()
        return self.welcome

    def ntransfercmd(self, cmd, rest=None):
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            # The data connection resumes the control one's TLS session.
            conn = self.context.wrap_socket(
                conn, server_hostname=self.host, session=self.sock.session
            )
        return conn, size


class FtpsClient:
    """The host's FTPS, verified with its own root (``sources.host_ca_context``)."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        self.ftp: _ImplicitFTPS | None = None

    def connect(self) -> str:
        self.close()
        context = sources.host_ca_context(HOST)
        if context is None:
            raise GazetteError(f"no CA file for {HOST}")
        ftp = _ImplicitFTPS(context=context, timeout=SOCKET_TIMEOUT_SECONDS)
        welcome = ftp.connect(HOST, PORT)
        ftp.login()
        ftp.prot_p()
        self.ftp = ftp
        return welcome

    def _ftp(self) -> _ImplicitFTPS:
        if self.ftp is None:
            raise GazetteError("not connected")
        return self.ftp

    def names(self, path: str) -> list[str]:
        lines: list[str] = []
        self._ftp().retrlines(f"LIST {path}", lines.append)
        return names_of_listing(lines)

    def size(self, path: str) -> int:
        size = self._ftp().size(path)
        if size is None:
            raise GazetteError(f"SIZE {path} answered nothing")
        return int(size)

    def mdtm(self, path: str) -> str | None:
        try:
            reply = self._ftp().sendcmd(f"MDTM {path}")
        except ftplib.error_perm:
            return None
        return reply[4:].strip() if reply.startswith("213") else None

    def retrieve(
        self, path: str, target: Path, limit: int, deadline: float
    ) -> Retrieved:
        ftp = self._ftp()
        ftp.voidcmd("TYPE I")
        conn = ftp.transfercmd(f"RETR {path}")
        received = 0
        note = None
        try:
            with target.open("wb") as handle:
                while True:
                    try:
                        chunk = conn.recv(READ_CHUNK)
                    except ssl.SSLEOFError:
                        note = "data connection closed without TLS close_notify"
                        break
                    if not chunk:
                        break
                    received += len(chunk)
                    if received > limit:
                        raise GazetteError(f"{path} is over {limit} bytes")
                    if self.clock() > deadline:
                        raise GazetteError(f"{path} took over {RETR_MAX_SECONDS} s")
                    handle.write(chunk)
                handle.flush()
                os.fsync(handle.fileno())
            try:
                if isinstance(conn, ssl.SSLSocket):
                    conn.unwrap()
            except (OSError, ValueError):
                note = note or "the data connection's TLS did not close cleanly"
        finally:
            conn.close()
        try:
            reply = ftp.voidresp()
        except ftplib.Error as exc:
            reply = str(exc)
        return Retrieved(received, reply.strip()[:120], note)

    def close(self) -> None:
        if self.ftp is not None:
            try:
                self.ftp.quit()
            except (OSError, EOFError, ftplib.Error):
                self.ftp.close()
            self.ftp = None


# --- pacing --------------------------------------------------------------------------


class Pacer:
    """At least ``interval`` seconds between two requests, outside the quiet
    times; a download also needs ``lookahead`` after its start outside them."""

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

    def quiet_wait(self, lookahead: timedelta) -> float:
        moment = self.now()
        wait = quiet_wait_seconds(moment)
        if wait <= 0 and lookahead:
            ahead = quiet_wait_seconds(moment + lookahead)
            if ahead > 0:
                # Until the quiet time the transfer would run into is over.
                wait = ahead + lookahead.total_seconds()
        return wait

    def before(self, lookahead: timedelta = timedelta(0)) -> None:
        while True:
            wait = self.quiet_wait(lookahead)
            if wait > 0:
                self.sleep(wait)
                self.waited += wait
                continue
            gap = 0.0
            if self.last is not None:
                gap = self.interval - (self.monotonic() - self.last)
            if gap <= 0:
                break
            # The interval may run into a quiet time: look again after it.
            self.sleep(gap)
        self.last = self.monotonic()

    def done(self) -> None:
        # The interval counts from the end of a long transfer, not its start.
        self.last = self.monotonic()


# --- fetch ---------------------------------------------------------------------------


class _Stop(Exception):
    pass


def aware(now: Callable[[], datetime]) -> Callable[[], datetime]:
    """NOW as an aware clock: ``app.clock.utcnow`` is naive UTC, never local."""

    def moment() -> datetime:
        value = now()
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)

    return moment


def fetch(
    directory: Path,
    *,
    first_year: int | None = None,
    last_year: int | None = None,
    issues: list[str] | None = None,
    recheck: bool = False,
    max_requests: int | None = None,
    client: Client | None = None,
    now: Callable[[], datetime] = utcnow,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
    free_bytes: Callable[[Path], int] = lambda p: shutil.disk_usage(p).free,
) -> dict[str, Any]:
    """Download the issues' ``patent.xml`` as raw captures; see the module doc."""

    if max_requests is not None and max_requests < 1:
        raise Refused("--max-requests must be 1 or more")
    now = aware(now)
    today = _taipei(now()).date()
    first_volume = volume_of_year(first_year) if first_year else FIRST_VOLUME
    last_volume = volume_of_year(last_year) if last_year else volume_of_year(today.year)
    if first_volume < FIRST_VOLUME:
        raise Refused(f"--first-year must be {FIRST_VOLUME + VOLUME_TO_AD} or later")
    if last_volume < first_volume:
        raise Refused("--last-year is before --first-year")
    wanted_labels = sorted({label_of(*parse_label(x)) for x in issues or []})
    directory.mkdir(parents=True, exist_ok=True)
    manifest = read_manifest(directory)
    client = client or FtpsClient(monotonic)
    pacer = Pacer(now, sleep, monotonic)
    log_path = directory / REQUEST_LOG
    state = {"requests": 0, "failures": 0, "connected": False}
    aborted: str | None = None
    result: dict[str, Any] = {
        "listed": {},
        "enumerated": 0,
        "downloaded": [],
        "kept": 0,
        "failed": {},
        "rechecked": 0,
        "revised": [],
        "bytes": 0,
        "duplicates": 0,
        "duplicates_other_content": 0,
        "duplicates_fields_differ": 0,
        "requests_by_command": Counter(),
    }

    def log(command: str, path: str, started: float, **extra: Any) -> None:
        record = {
            "at": now().astimezone(timezone.utc).isoformat(),
            "command": command,
            "path": path,
            "seconds": round(monotonic() - started, 2),
            **extra,
        }
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def failed_once() -> None:
        # Failures count until an issue is stored (or a directory listed): a
        # request that works on the way (CONNECT, SIZE) resets nothing, so a
        # host that cuts every file short stops the run (decision 7631951729).
        nonlocal aborted
        state["failures"] += 1
        if state["failures"] >= ABORT_AFTER_FAILURES:
            aborted = f"{state['failures']} failed requests in a row"

    def request(command: str, path: str, call: Callable[[], Any], **pace: Any) -> Any:
        nonlocal aborted
        if max_requests is not None and state["requests"] >= max_requests:
            aborted = f"--max-requests {max_requests} reached"
            raise _Stop
        if command != "CONNECT":
            lookahead = pace.get("lookahead", timedelta(0))
            if (
                state["connected"]
                and pacer.quiet_wait(lookahead) > IDLE_RECONNECT_SECONDS
            ):
                # The host drops a connection idle that long (421 Connection
                # timed out, 2026-12-12): close it now, connect after the wait.
                client.close()
                state["connected"] = False
            if not state["connected"]:
                request("CONNECT", f"{HOST}:{PORT}", client.connect, **pace)
                state["connected"] = True
        pacer.before(**pace)
        state["requests"] += 1
        result["requests_by_command"][command] += 1
        started = monotonic()
        try:
            answer = call()
        except Exception as exc:  # the host's failure, never a crash
            log(command, path, started, ok=False, error=str(exc)[:200])
            failed_once()
            # The connection may be gone, or hold the reply of a transfer
            # left half read (over the size or time limit): the next request
            # connects again.
            client.close()
            state["connected"] = False
            raise GazetteError(f"{command} {path}: {exc}") from exc
        finally:
            pacer.done()
        extra = (
            {"bytes": answer.bytes, "reply": answer.reply, "note": answer.note}
            if isinstance(answer, Retrieved)
            else {}
        )
        log(command, path, started, ok=True, **extra)
        return answer

    def listed_issues() -> list[str]:
        found: list[str] = []
        listings = manifest["listings"]
        dirs = listing_dirs(first_volume, last_volume)
        found += old_layout_issues(first_volume, last_volume)
        result["enumerated"] = len(found)
        newest = max((k for k in listings if k != "ftp"), default=None)
        for key, path in dirs:
            stored = listings.get(key)
            current = int(key) >= volume_of_year(today.year) + VOLUME_TO_ROC
            # A past year stored with no issue (NLST before 2026-12-12) is
            # listed again.
            if stored is None or current or key == newest or not stored["issues"]:
                try:
                    names = request("LIST", path, lambda p=path: client.names(p))
                except GazetteError as exc:
                    result["failed"][f"listing {key}"] = str(exc)[:300]
                    if aborted:
                        raise _Stop from exc
                    continue
                issues = issues_listed(names)
                if not issues and not current:
                    # A past year has its 36 issues: none listed is a listing
                    # not read, not a year without issues. Not stored, so the
                    # next run lists it again.
                    result["failed"][f"listing {key}"] = f"{path} lists no issue"
                    result["listed"][key] = 0
                    if listings.pop(key, None) is not None:
                        write_manifest(directory, manifest)
                    continue
                stored = {
                    "at": now().astimezone(timezone.utc).isoformat(),
                    "issues": issues,
                }
                listings[key] = stored
                write_manifest(directory, manifest)
                state["failures"] = 0
            result["listed"][key] = len(stored["issues"])
            found += [
                x for x in stored["issues"] if first_volume <= int(x[:3]) <= last_volume
            ]
        return sorted(set(found))

    def download(label: str, path: str) -> dict[str, Any]:
        nonlocal aborted
        volume, issue = parse_label(label)
        free = free_bytes(sources.RAW_DIR)
        if free < MIN_FREE_BYTES:
            aborted = f"free space {free} bytes under {MIN_FREE_BYTES}"
            raise _Stop
        size = request("SIZE", path, lambda: client.size(path))
        mdtm = request("MDTM", path, lambda: client.mdtm(path))
        if size > MAX_FILE_BYTES:
            raise GazetteError(f"{path} is {size} bytes, over {MAX_FILE_BYTES}")
        partial = directory / PARTIAL
        fetched_at = now()
        got = request(
            "RETR",
            path,
            lambda: client.retrieve(
                path, partial, MAX_FILE_BYTES, monotonic() + RETR_MAX_SECONDS
            ),
            lookahead=RETR_LOOKAHEAD,
        )
        try:
            if got.bytes != size:
                failed_once()
                raise GazetteError(
                    f"{path}: {got.bytes} bytes received, SIZE {size} (reply {got.reply})"
                )
            body = partial.read_bytes()
        finally:
            partial.unlink(missing_ok=True)
        parsed = parse_issue(body)
        announce = check_issue(parsed, volume, issue)
        url = file_url(path)
        captured = sources.capture_payload(
            RAW_SOURCE,
            url,
            wrap_file(url, body),
            announce.isoformat(),
            collected_at=fetched_at,
        )
        result["bytes"] += len(body)
        result["duplicates"] += parsed.duplicates
        result["duplicates_other_content"] += parsed.duplicates_other_content
        result["duplicates_fields_differ"] += parsed.duplicates_fields_differ
        return {
            "path": path,
            "url": url,
            "size": size,
            "mdtm": mdtm,
            "reply": got.reply,
            "note": got.note,
            "file_sha256": hashlib.sha256(body).hexdigest(),
            "payload_path": str(captured.payload_path),
            "payload_sha256": captured.sha256,
            "fetched_at": fetched_at.astimezone(timezone.utc).isoformat(),
            "announce_date": announce.isoformat(),
            "grants": len(parsed.grants),
            "taiwan_grants": sum(1 for g in parsed.grants if g.has_taiwan),
            "duplicates": parsed.duplicates,
            "duplicates_other_content": parsed.duplicates_other_content,
            "duplicates_fields_differ": parsed.duplicates_fields_differ,
            "problems": parsed.problems[:MAX_LISTED],
        }

    try:
        labels = wanted_labels or listed_issues()
        for label in labels:
            volume, issue = parse_label(label)
            path = file_path(volume, issue)
            entry = manifest["issues"].get(label)
            counted = state["failures"]
            try:
                if stored_whole(entry):
                    if not recheck:
                        result["kept"] += 1
                        continue
                    result["rechecked"] += 1
                    size = request("SIZE", path, lambda p=path: client.size(p))
                    mdtm = request("MDTM", path, lambda p=path: client.mdtm(p))
                    known = [entry] + entry.get("revisions", [])
                    if any(k["size"] == size and k["mdtm"] == mdtm for k in known):
                        result["kept"] += 1
                        state["failures"] = 0
                        continue
                    revision = download(label, path)
                    if revision["file_sha256"] in {k["file_sha256"] for k in known}:
                        result["kept"] += 1
                        state["failures"] = 0
                        continue
                    entry.setdefault("revisions", []).append(revision)
                    result["revised"].append(label)
                else:
                    manifest["issues"][label] = download(label, path)
                    result["downloaded"].append(label)
                write_manifest(directory, manifest)
                state["failures"] = 0
            except GazetteError as exc:
                result["failed"][label] = str(exc)[:300]
                if state["failures"] == counted:
                    # A file whole but not valid (no request failed): counts too.
                    failed_once()
                if aborted:
                    break
    except _Stop:
        pass
    except GazetteError as exc:
        result["failed"]["listing"] = str(exc)[:300]
    finally:
        client.close()
    result["requests_by_command"] = dict(result["requests_by_command"])
    status = "partial" if result["failed"] or aborted else "success"
    return {
        "status": status,
        "requests": state["requests"],
        "aborted": aborted,
        "waited_seconds": round(pacer.waited, 1),
        "directory": str(directory),
        **result,
        "failed": dict(list(result["failed"].items())[:MAX_LISTED]),
        "failed_count": len(result["failed"]),
    }


# --- the name map --------------------------------------------------------------------


# Variant characters one side writes for the other's (#1572): only pairs seen in
# the research DB to keep a company's grants unmatched, one character for one.
VARIANTS = {
    "啓": "啟",
    "峯": "峰",
    "爲": "為",
    "敍": "敘",
    "双": "雙",
    "宝": "寶",
    "羣": "群",
}
_VARIANTS = str.maketrans(VARIANTS)
MAINLAND_PREFIX = "大陸商"


def normalize(name: str | None) -> str:
    """A name as the map compares it: NFKC (full-width to half-width), no
    whitespace, 臺 as 台, "(股)公司" as 股份有限公司, "&#20870;" as its character,
    each character of ``VARIANTS`` as its pair, and no leading 大陸商."""

    text = unicodedata.normalize("NFKC", html.unescape(name or ""))
    # The listing writes 股份有限公司 short: "(股)公司".
    text = re.sub(r"\s+", "", text).replace("臺", "台").translate(_VARIANTS)
    # The gazette writes a mainland applicant "大陸商<name>", the filings
    # "<name>" (#1572): only this fixed prefix, at the start.
    text = text.removeprefix(MAINLAND_PREFIX)
    return text.replace("(股)公司", "股份有限公司")


@dataclass(frozen=True)
class NameEntry:
    name: str
    symbol: str
    valid_from: date | None
    valid_to: date | None
    method: str  # exact or manual
    relation: str  # self or subsidiary
    basis: str

    def covers(self, day: date) -> bool:
        return (self.valid_from is None or self.valid_from <= day) and (
            self.valid_to is None or day <= self.valid_to
        )

    def to_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "symbol": self.symbol,
            "valid_from": self.valid_from.isoformat() if self.valid_from else None,
            "valid_to": self.valid_to.isoformat() if self.valid_to else None,
            "method": self.method,
            "relation": self.relation,
            "basis": self.basis,
        }


def _day(text: Any) -> date | None:
    return date.fromisoformat(text) if text else None


def entry_of(item: dict[str, Any], method: str | None = None) -> NameEntry:
    relation = item.get("relation", "self")
    if relation not in {"self", "subsidiary"}:
        raise Refused(f"relation {relation!r} is not self or subsidiary")
    method = method or item.get("method")
    if method not in {"exact", "manual"}:
        raise Refused(f"method {method!r} is not exact or manual")
    name = normalize(item.get("name"))
    symbol = str(item.get("symbol") or "").strip()
    if not name or not symbol:
        raise Refused(f"an entry without a name or symbol: {item}")
    return NameEntry(
        name,
        symbol,
        _day(item.get("valid_from")),
        _day(item.get("valid_to")),
        method,
        relation,
        item.get("basis") or method,
    )


class NameMap:
    # How a name is written as a key of the map (``us_patents`` has its own).
    key: Callable[[str | None], str] = staticmethod(normalize)

    def __init__(self, entries: Iterable[NameEntry]) -> None:
        self.by_name: dict[str, list[NameEntry]] = defaultdict(list)
        for entry in entries:
            self.by_name[entry.name].append(entry)

    @classmethod
    def load(cls, path: Path) -> NameMap:
        data = json.loads(path.read_text(encoding="utf-8"))
        return cls(entry_of(item) for item in data["entries"])

    def match(self, name: str | None, day: date) -> NameEntry | None | str:
        """The entry of NAME on DAY; None when not in the map, ``"ambiguous"``
        when entries of two companies cover the day.  A company's own name
        wins over a subsidiary's."""

        found = [e for e in self.by_name.get(self.key(name), []) if e.covers(day)]
        if not found:
            return None
        own = [e for e in found if e.relation == "self"]
        found = own or found
        if len({(e.symbol, e.relation) for e in found}) > 1:
            return "ambiguous"
        # The manual entry wins over an exact one of the same company.
        return sorted(found, key=lambda e: (e.method != "manual", e.basis))[0]


STOCK_TYPES = ("stock", "ipo")


class Instruments:
    """A symbol's instrument on a day: the one whose bars span it, else the
    nearest (a symbol on both exchanges after a transfer)."""

    def __init__(self, db: Session) -> None:
        self.db = db
        self.by_symbol: dict[str, list[tuple[int, date | None, date | None]]] = {}

    def spans(self, symbol: str) -> list[tuple[int, date | None, date | None]]:
        if symbol not in self.by_symbol:
            ids = self.db.scalars(
                select(Instrument.id).where(
                    Instrument.symbol == symbol,
                    Instrument.instrument_type.in_(STOCK_TYPES),
                )
            ).all()
            spans = {i: (None, None) for i in ids}
            if len(ids) > 1:
                for i, low, high in self.db.execute(
                    select(
                        MarketBar.instrument_id,
                        func.min(MarketBar.trading_date),
                        func.max(MarketBar.trading_date),
                    )
                    .where(MarketBar.instrument_id.in_(ids))
                    .group_by(MarketBar.instrument_id)
                ):
                    spans[i] = (low, high)
            self.by_symbol[symbol] = [(i, *spans[i]) for i in sorted(ids)]
        return self.by_symbol[symbol]

    def on(self, symbol: str, day: date) -> int | None:
        spans = self.spans(symbol)
        if len(spans) <= 1:
            return spans[0][0] if spans else None

        def distance(span: tuple[int, date | None, date | None]) -> int:
            _id, low, high = span
            if low is None or high is None:
                return 10**6
            if low <= day <= high:
                return 0
            return min(abs((low - day).days), abs((day - high).days))

        return min(spans, key=lambda s: (distance(s), s[0]))[0]


# A filing's own name (#1851): the addressee of its auditors' report ("XXX股份有限公司
# 公鑒"), else the company whose balance sheet the report opens with
# ("XXX股份有限公司及子公司民國…合併資產負債表"), else the one its notes call 本公司
# ("XXX股份有限公司(以下簡稱本公司)").  Never another company a note abbreviates:
# those are its subsidiaries too.
_CDATA = re.compile(r"<!\[CDATA\[|\]\]>")
# A tag parts two texts: "|" is no name character.
_TAGS = re.compile(r"<[^>]{0,2000}>")
# Han (with the extensions: rare characters of names) and Latin letters; a
# name may hold parentheses after its first character, "(開曼)".
_HAN = "\u3400-\u4dbf\u4e00-\u9fff\U00020000-\U0003134f"
_NAME_CHARS = f"{_HAN}A-Za-z"
_SUFFIX = "(?:股份)?有限公司"
_ADDRESSED = re.compile(r"公鑒")
_OWN = re.compile(r"以下(?:簡|統|合|均)?稱為?[「『\"“'‘]?本(?:公司|行)(?!及)")
_NOTED = re.compile(r"\(以下簡?稱|及其?子公司")
_OPENING = re.compile(r"及其?子公司(?:民國|西元)[^|。]{4,50}資產負債表")
# The longest run of name characters ending in the suffix right before a place.
_ANCHORED = re.compile(rf"([{_NAME_CHARS}()]{{2,80}}?{_SUFFIX})$")
_ENDS = re.compile(rf"{_SUFFIX}$")
# What stands between the name and the place: whom of the company the report
# addresses, its English or former name.
_TAILS = (
    re.compile(r"(?:全體)?(?:董事會?|股東會?)(?:[及暨、](?:全體)?股東)?$"),
    re.compile(r"[及暨]其?(?:全部)?子公司$"),
    re.compile(r"\([^()]*(?:\([^()]*\)[^()]*)*\)$"),
    re.compile(r"\([^()]*(?:\([^()]*\)[^()]*)*$"),
    re.compile(r"[,、]?(?:原名|舊名|前身)[為:]?[^,()|。]{2,60}$"),
)
# "甲公司(原名:乙公司,以下…": a parenthesis not closed after a name.
_OPEN = re.compile(r"(?<=有限公司)\([^()]*(?:\([^()]*\)[^()]*)*$")
# What sticks before the name once the whitespace is gone; the auditors' own
# names may follow their firm's, so 事務所 does not say where the name starts.
_HEADINGS = re.compile(
    r"^.*(?:報告(?:書|內容)?|前言|公鑑|母公司(?:\(本公司\))?|查核意見|核閱結論|公司沿革|此致|名稱?為|更名為|"
    r"改名為|變更為|改制為|有限公司(?:及其?子公司)?(?=.))|^號"
)
_MEMBER = re.compile(
    r"tifrs-fr\d-m\d-\w+-(?:cr|ir|er)-([0-9A-Z]{4,6})-(\d{4})Q([1-4])\."
)
FILING_READ_LIMIT = 2 * 1024 * 1024
HEAD_VERSION = 1
# A name with a character lost ("?" in the file) may leave no more than these.
_GENERIC = re.compile(r"(?:科技|國際|控股|實業|工業|企業|電子|投資|建設)+")


def _named(name: str) -> bool:
    """A company's name, not a bare suffix ("股份有限公司") nor the auditors'."""

    stem = re.sub(rf"{_SUFFIX}$", "", name)
    stem = stem.removesuffix("股份")
    return (
        len(stem) >= 2
        and not _GENERIC.fullmatch(stem)
        and "會計師" not in name
        and "事務所" not in name
        # Not from a note's number on: "(一)甲公司", "一)甲公司".
        and name[0] not in "()"
        and name.count("(") == name.count(")")
    )


def _bounded(flat: str, name: str) -> dict[str, int]:
    """{ending of NAME: how often it stands in the text with no name character
    before it}, the ones seen."""

    core = re.sub(rf"{_SUFFIX}$", "", name)[-2:] + _ENDS.search(name).group()
    counts: Counter[str] = Counter()
    at = flat.find(core)
    while at >= 0:
        end = at + len(core)
        length = len(core)
        while True:
            start = end - length
            before = flat[start - 1] if start > 0 else "|"
            if not re.match(f"[{_NAME_CHARS}]", before):
                counts[name[-length:]] += 1
            if length >= len(name) or before != name[-length - 1]:
                break
            length += 1
        at = flat.find(core, at + 1)
    return dict(counts)


def _before(text: str) -> str | None:
    """The run of name characters ending in 有限公司 that TEXT ends with, past what
    stands between a name and the place (``_TAILS``)."""

    text = _OPEN.sub("", text).rstrip("(,、:;")
    while not _ENDS.search(text):
        for tail in _TAILS:
            cut = tail.sub("", text)
            if cut != text:
                text = cut.rstrip("(,、:;")
                break
        else:
            return None
    # "甲公司,原名乙公司(以下…": the name is the first.
    former = _TAILS[-1].sub("", text)
    if former != text and _ENDS.search(former):
        text = former
    match = _ANCHORED.search(text)
    return match.group(1) if match else None


def filing_head(text: str) -> dict[str, Any]:
    """What a filing's text says of its company's name, enough to choose again
    without the text: the texts before each ``公鑒`` (``addressed``) and before
    each "以下簡稱本公司" (``own``), each company a note abbreviates with its count
    and surroundings where first seen (``notes``: a name only where the report
    opens with it), and how often each possible name stands free in the text
    (``bounded``)."""

    text = html.unescape(_TAGS.sub("|", _CDATA.sub("", text)))
    flat = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text))
    addressed, own = (
        [
            flat[max(0, m.start() - 160) : m.end() + 12]
            for m in list(pattern.finditer(flat))[:8]
        ]
        for pattern in (_ADDRESSED, _OWN)
    )
    notes: dict[str, list[Any]] = {}
    for anchor in _NOTED.finditer(flat):
        start = anchor.start()
        match = _ANCHORED.search(flat, max(0, start - 100), start)
        if not match:
            continue
        if match.group(1) in notes:
            notes[match.group(1)][0] += 1
        else:
            around = flat[max(0, match.start() - 60) : anchor.end() + 60]
            notes[match.group(1)] = [1, around]
    head = {"addressed": addressed, "own": own, "notes": notes, "bounded": {}}
    for name in {n for n, _k, _e in _head_runs(head)} | set(notes):
        head["bounded"] |= _bounded(flat, name)
    return head


HEAD_KINDS = ("addressed", "opening", "own")


def _head_runs(head: dict[str, Any]) -> list[tuple[str, str, bool]]:
    """[(run of characters ending in a name, of ``HEAD_KINDS``, whether the
    report's own text starts with it)]."""

    runs = []
    for kind, pattern in (("addressed", _ADDRESSED), ("own", _OWN)):
        for text in head[kind]:
            before = text[: [m.start() for m in pattern.finditer(text)][-1]]
            if run := _before(before):
                edge = before[: before.rindex(run)][-1:] == "|"
                runs.append((run, kind, edge and kind == "addressed"))
    for run, (_count, around) in head["notes"].items():
        if match := re.search(re.escape(run) + _OPENING.pattern, around):
            starts = around[: match.start()][-1:] == "|"
            runs.append((run, "opening", starts))
    return runs


def head_names(head: dict[str, Any]) -> dict[str, str]:
    """{of ``HEAD_KINDS``: the company's full name there} of a ``filing_head``,
    in that order; no place without a Chinese name (an English one)."""

    names: dict[str, Counter[str]] = {kind: Counter() for kind in HEAD_KINDS}
    for run, kind, starts in _head_runs(head):
        cut = re.sub(r"^\([一二三四五六七八九十]+\)", "", _HEADINGS.sub("", run))
        if cut != run and _named(cut):  # the heading says where it starts
            names[kind][cut] += 1
            continue
        if starts and _named(run):
            names[kind][run] += 1
            continue
        # The longest that stands free twice: the most frequent may be a
        # subsidiary's, the end of the company's ("開曼甲公司", "甲公司"), and one
        # seen once has something stuck to it ("NO.123CA甲公司").
        free = [
            (head["bounded"][run[i:]], run[i:])
            for i in range(len(run))
            if head["bounded"].get(run[i:]) and _named(run[i:])
        ]
        if free:
            twice = [name for count, name in free if count > 1]
            names[kind][twice[0] if twice else free[0][1]] += 1
    return {
        kind: normalize(found.most_common(1)[0][0])
        for kind, found in names.items()
        if found
    }


def head_name(head: dict[str, Any]) -> tuple[str | None, str | None]:
    """(the company's full name, of ``HEAD_KINDS``): the first place's."""

    for kind, name in head_names(head).items():
        return name, kind
    return None, None


def _glyph_lost(head: dict[str, Any], name: str) -> bool:
    """Whether NAME stands after a "?": the file lost the rare character it
    starts with."""

    arounds = [around for _count, around in head["notes"].values()]
    return any(
        f"?{name}" in normalize(text)
        for text in (*head["addressed"], *head["own"], *arounds)
    )


def filing_name(text: str) -> str | None:
    """The company's full name a filing's text gives."""

    return head_name(filing_head(text))[0]


def quarter_bounds(year: int, quarter: int) -> tuple[date, date]:
    start = date(year, 3 * quarter - 2, 1)
    following = date(year + (quarter == 4), (3 * quarter) % 12 + 1, 1)
    return start, following - timedelta(days=1)


def archive_heads(
    db: Session,
    symbols: set[str],
    log: Callable[[str], None] = lambda _m: None,
    part: tuple[int, int] = (1, 1),
) -> Iterator[dict[str, Any]]:
    """The ``filing_head`` of each member of the stored XBRL archives
    (``raw_payloads`` of ``mops_tifrs``), 0 requests, each member read once up to
    ``FILING_READ_LIMIT``; ``part`` (k, n): every n-th archive from the k-th."""

    rows = db.scalars(
        select(RawPayload)
        .where(RawPayload.source == "mops_tifrs")
        .order_by(RawPayload.data_as_of, RawPayload.id)
    ).all()
    for row in rows[part[0] - 1 :: part[1]]:
        try:
            archive = zipfile.ZipFile(io.BytesIO(read_raw_bytes(row.payload_path)))
        except (OSError, zipfile.BadZipFile) as exc:
            log(f"archive {row.id} does not read: {exc}")
            continue
        count = 0
        with archive:
            for member in sorted(archive.namelist()):
                match = _MEMBER.match(member.rsplit("/", 1)[-1])
                if not match or match.group(1) not in symbols:
                    continue
                with archive.open(member) as handle:
                    seen = handle.read(FILING_READ_LIMIT)
                count += 1
                yield {
                    "symbol": match.group(1),
                    "year": int(match.group(2)),
                    "quarter": int(match.group(3)),
                    "raw_payload_id": row.id,
                    "data_as_of": str(row.data_as_of),
                    "member": member,
                    **filing_head(seen.decode("utf-8", "ignore")),
                }
        log(f"archive {row.data_as_of}: {count} filings")


def write_heads(path: Path, heads: Iterable[dict[str, Any]]) -> int:
    """The heads as gzipped JSON lines, the last line their count."""

    temporary = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with gzip.open(temporary, "wt", encoding="utf-8", compresslevel=5) as out:
        for head in heads:
            out.write(json.dumps(head, ensure_ascii=False) + "\n")
            count += 1
        out.write(json.dumps({"version": HEAD_VERSION, "filings": count}) + "\n")
    os.replace(temporary, path)
    return count


def _heads_of(path: Path) -> Iterator[dict[str, Any]]:
    count, last = 0, None
    with gzip.open(path, "rt", encoding="utf-8") as lines:
        for line in lines:
            if last is not None:
                yield last
                count += 1
            last = json.loads(line)
    if last != {"version": HEAD_VERSION, "filings": count}:
        raise Refused(f"{path} is cut short or of another version")


def read_heads(paths: Iterable[Path]) -> Iterator[dict[str, Any]]:
    """The heads of the files of ``write_heads`` in the archives' order, read as
    they are asked for."""

    def key(head: dict[str, Any]) -> tuple[str, int, str]:
        return head["data_as_of"], head["raw_payload_id"], head["member"]

    before = None
    for head in heapq.merge(*(_heads_of(p) for p in paths), key=key):
        if key(head) == before:
            raise Refused("a filing is in the heads twice")
        before = key(head)
        yield head


def whole_heads(
    db: Session, heads: Iterable[dict[str, Any]]
) -> Iterator[dict[str, Any]]:
    """HEADS, refused at their end unless they are of the very archives the
    database has: a file of a part not given, an archive ``archive_heads`` could
    not read, one stored since."""

    seen = set()
    for head in heads:
        seen.add(head["raw_payload_id"])
        yield head
    stored = set(
        db.scalars(select(RawPayload.id).where(RawPayload.source == "mops_tifrs"))
    )
    if seen != stored:
        raise Refused(
            "the heads are not of the stored archives: no filing of raw payloads"
            f" {sorted(stored - seen)}, not stored {sorted(seen - stored)}"
        )


SLIP_QUARTERS = 3
# The home of a foreign company, which its full name may or may not start with.
# Never dropped alone: without it the name may be a subsidiary's.
_HOME = re.compile(r"^(?:英屬)?(?:(?:開曼|蓋曼|維京|百慕達)群島商|開曼|蓋曼|薩摩亞商)")


def _slip(name: str, other: str) -> bool:
    longer, shorter = sorted((name, other), key=len, reverse=True)
    extra = longer.removesuffix(shorter)
    return extra not in (longer, "") and not _HOME.fullmatch(extra)


Quarters = dict[tuple[int, int], str]


def filing_names(
    heads: Iterable[dict[str, Any]],
    symbols: set[str],
    listed: dict[str, str] | None = None,
) -> tuple[dict[str, Quarters], dict[str, Quarters]]:
    """({symbol: {(year, quarter): full name}}, the same of the names before
    有限公司 became 股份有限公司).

    Of a quarter's filings the first that gives a name.

    - A name whose first character the file lost (``_glyph_lost``) is the name
      one character longer the company has in another quarter or on today's
      list (``listed``), else none.
    - A name of at most ``SLIP_QUARTERS`` quarters that is another of the
      company's names with something stuck before it or its start lost, that
      other seen more than three times as often, is a slip of the file: that
      other name.  Not the name of the latest quarter: it may be a new one.
    - The notes may still call the company 甲有限公司 when the report is
      addressed to 甲股份有限公司: that quarter has both."""

    names: dict[str, Quarters] = defaultdict(dict)
    short: dict[str, Quarters] = defaultdict(dict)
    formers: dict[str, Quarters] = defaultdict(dict)
    for head in heads:
        symbol, quarter = head["symbol"], (head["year"], head["quarter"])
        if symbol not in symbols or quarter in names[symbol]:
            continue
        places = head_names(head)
        if not places:
            continue
        found = next(iter(places.values()))
        if _glyph_lost(head, found):
            short[symbol].setdefault(quarter, found)
            continue
        names[symbol][quarter] = found
        own = places.get("own", found)
        if own != found and own.replace("有限公司", "股份有限公司") == found:
            formers[symbol][quarter] = own
    for symbol, quarters in short.items():
        full = Counter(names[symbol].values())
        full[(listed or {}).get(symbol, "")] += 1
        for quarter, name in quarters.items():
            whole = [n for n in full if len(n) == len(name) + 1 and n.endswith(name)]
            if whole and quarter not in names[symbol]:
                names[symbol][quarter] = max(whole, key=lambda n: full[n])
    for quarters in names.values():
        seen = Counter(quarters.values())
        for name, count in seen.items():
            if count > SLIP_QUARTERS or name == quarters[max(quarters)]:
                continue
            others = [
                other
                for other, times in seen.items()
                if times > 3 * count and _slip(name, other)
            ]
            if others:
                right = max(others, key=lambda n: seen[n])
                for quarter in [q for q, n in quarters.items() if n == name]:
                    quarters[quarter] = right
    return {s: q for s, q in names.items() if q}, dict(formers)


def name_runs(
    quarters: dict[tuple[int, int], str],
) -> list[tuple[str, date | None, date | None]]:
    """[(name, valid_from, valid_to)] of a company's quarters: a run of one name
    from a quarter before its first (the report is filed after the quarter) to
    six months after its last; the first run has no start, the last no end."""

    runs: list[list[Any]] = []
    for key in sorted(quarters):
        name = quarters[key]
        if runs and runs[-1][0] == name:
            runs[-1][2] = key
        else:
            runs.append([name, key, key])
    result = []
    for index, (name, first, last) in enumerate(runs):
        start = None
        if index > 0:
            year, quarter = first
            start = quarter_bounds(
                *((year, quarter - 1) if quarter > 1 else (year - 1, 4))
            )[0]
        end = None
        if index < len(runs) - 1:
            end = quarter_bounds(*last)[1] + timedelta(days=183)
        result.append((name, start, end))
    return result


def listing_names(db: Session) -> tuple[dict[str, str], str | None]:
    """{symbol: full name} of today's TWSE and TPEx company lists, from their
    latest stored captures (0 requests), and the capture day."""

    found: dict[str, str] = {}
    days = []
    for endpoint, code, name in (
        (sources.TWSE_LISTED_ENDPOINT, "公司代號", "公司名稱"),
        (sources.TPEX_LISTED_ENDPOINT, "SecuritiesCompanyCode", "CompanyName"),
    ):
        row = db.scalar(
            select(RawPayload)
            .where(RawPayload.endpoint == endpoint)
            .order_by(RawPayload.collected_at.desc(), RawPayload.id.desc())
            .limit(1)
        )
        if row is None:
            raise Refused(f"no stored capture of {endpoint}")
        content = read_raw_bytes(row.payload_path)
        if hashlib.sha256(content).hexdigest() != row.sha256:
            raise Refused(f"raw payload {row.id} is not its SHA-256")
        days.append(row.collected_at.date().isoformat())
        for item in json.loads(content):
            symbol = str(item.get(code) or "").strip()
            full = normalize(item.get(name))
            if symbol and full:
                found[symbol] = full
    return found, min(days) if days else None


SUBSIDIARY_OWNERSHIP = 0.5


def subsidiary_entries(db: Session, symbols: dict[int, str]) -> list[NameEntry]:
    """Investees over half owned (Q4 ``xbrl_investees`` and the mainland China
    investees of ``xbrl_mainland_investees``, #1466; both file ``ownership`` as a
    ratio, 1.0 is 100%): a subsidiary name for the year of the report and six
    months after, ``investees`` and ``mainland_investees`` apart."""

    tables = (
        (
            "investees",
            XbrlInvestee,
            select(
                XbrlInvestee.instrument_id,
                XbrlInvestee.investee_name,
                XbrlInvestee.period_end,
            ).where(XbrlInvestee.ownership > SUBSIDIARY_OWNERSHIP),
        ),
        (
            "mainland_investees",
            XbrlMainlandInvestee,
            select(
                XbrlMainlandInvestee.instrument_id,
                XbrlMainlandInvestee.name,
                XbrlMainlandInvestee.period_end,
            ).where(
                XbrlMainlandInvestee.row_kind == "investee",
                XbrlMainlandInvestee.ownership > SUBSIDIARY_OWNERSHIP,
            ),
        ),
    )
    tables_present = inspect(db.get_bind())
    years: dict[tuple[str, str, str], set[int]] = defaultdict(set)
    for basis, model, query in tables:
        if not tables_present.has_table(model.__tablename__):
            continue
        for instrument_id, name, period_end in db.execute(query):
            symbol = symbols.get(instrument_id)
            full = normalize(name)
            if symbol and full.endswith("公司") and period_end is not None:
                years[(basis, full, symbol)].add(period_end.year)
    entries = []
    for (basis, name, symbol), held in sorted(years.items()):
        run: list[int] = []
        for year in sorted(held) + [None]:
            if run and (year is None or year != run[-1] + 1):
                entries.append(
                    NameEntry(
                        name,
                        symbol,
                        date(run[0], 1, 1),
                        date(run[-1], 12, 31) + timedelta(days=183),
                        "exact",
                        "subsidiary",
                        basis,
                    )
                )
                run = []
            if year is not None:
                run.append(year)
    return entries


def _own_investee(db: Session, instruments: list[int], entry: NameEntry) -> bool:
    """Whether the company lists a company of ENTRY's name among its investees,
    of any share, for a report whose days (``subsidiary_entries``) meet ENTRY's."""

    present = inspect(db.get_bind())
    for model, name in (
        (XbrlInvestee, XbrlInvestee.investee_name),
        (XbrlMainlandInvestee, XbrlMainlandInvestee.name),
    ):
        if not present.has_table(model.__tablename__):
            continue
        query = select(name, model.period_end).where(
            model.instrument_id.in_(instruments), model.period_end.is_not(None)
        )
        for found, end in db.execute(query):
            start = date(end.year, 1, 1)
            until = date(end.year, 12, 31) + timedelta(days=183)
            if (
                normalize(found) == entry.name
                and (entry.valid_from is None or entry.valid_from <= until)
                and (entry.valid_to is None or start <= entry.valid_to)
            ):
                return True
    return False


def manual_items(path: Path, section: str = "patent_grants") -> list[dict[str, Any]]:
    """The hand entries of the manual file: a JSON list is all ``patent_grants``;
    an object has a list for each section (``patent_grants``, ``us_patents``)."""

    data = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(data, list):
        data = {"patent_grants": data}
    if not isinstance(data, dict):
        raise Refused(f"{path} is not a manual file")
    return list(data.get(section) or [])


def _former_runs(
    formers: Quarters, quarters: Quarters
) -> list[tuple[str, date | None, date | None]]:
    """``name_runs`` of the names before 股份有限公司: each has an end, and no start
    when it is of the company's first quarter."""

    runs = []
    for name in dict.fromkeys(formers.values()):
        of = sorted(q for q, n in formers.items() if n == name)
        # Between two others, for a run's start and end.
        ends = {(1, 1): "", of[0]: name, of[-1]: name, (9000, 1): ""}
        _name, start, end = name_runs(ends)[1]
        runs.append((name, None if of[0] == min(quarters) else start, end))
    return runs


# An English name stuck before the Chinese one.
_LATIN = re.compile(r"^[A-Za-z0-9.,&'() -]+")
# "新名(原舊名)股份有限公司": the former name inside the new one.
_FORMER = re.compile(rf"\(原[^()]*\)(?={_SUFFIX}$)")


def _bare_names(name: str, own: set[str], today: str | None) -> set[str]:
    """The company's names NAME is with something added: the former name in
    brackets, an English name before one of OWN, 股份有限公司 after today's."""

    found = {_FORMER.sub("", name)}
    if (chinese := _LATIN.sub("", name)) in own:
        found.add(chinese)
    if name == f"{today}股份有限公司":
        found.add(name.removesuffix("股份有限公司"))
    return found - {name}


def build_name_map(
    db: Session,
    manual: Path | None = None,
    log: Callable[[str], None] = lambda _m: None,
    heads: Iterable[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """The name map: entries and counts.

    - ``exact`` ``listing``: today's full name of each company on the TWSE and
      TPEx lists (their latest stored captures); no end, and no start unless
      the archives show the company under another name before.
    - ``exact`` ``xbrl``: each company's full name in its quarterly XBRL
      filings (``head_name``; ``heads`` when read before, else the archives), a
      run of quarters of one name dated as ``name_runs`` says: former names and
      delisted companies' names.
      Also the name before 股份有限公司 the notes still give (``filing_names``), and
      the company's name without what a filing adds to it (``_bare_names``), unless
      it is then an investee's of its own.
    - ``exact`` ``investees`` and ``mainland_investees`` (relation
      ``subsidiary``): investees and mainland China investees over half owned
      in a company's Q4 filing, by year.
    - ``manual``: the hand entries of ``manual`` (a JSON list of objects with
      ``name``, ``symbol``, ``valid_from``, ``valid_to``, ``relation``, ``note``;
      ``exclude: true`` drops every other entry of that name).

    Only symbols of stock instruments of the database.  A name of two
    companies on one day matches neither (``ambiguous``)."""

    instruments = db.execute(
        select(Instrument.id, Instrument.symbol, Instrument.status).where(
            Instrument.instrument_type.in_(STOCK_TYPES)
        )
    ).all()
    symbols = {i: s for i, s, _st in instruments}
    status: dict[str, set[str]] = defaultdict(set)
    for _i, symbol, state in instruments:
        status[symbol].add(state)
    known = set(symbols.values())
    listed, listing_day = listing_names(db)
    if heads is None:
        heads = whole_heads(db, archive_heads(db, known, log))
    filed, formers = filing_names(heads, known, listed)
    entries: list[NameEntry] = []
    # The latest filing name against today's list: how far the two sources agree.
    agree = Counter(
        filed[s][max(filed[s])] == listed[s]
        for s in sorted(known)
        if filed.get(s) and s in listed
    )
    for symbol in sorted(known):
        if symbol in formers:
            for name, start, end in _former_runs(formers[symbol], filed[symbol]):
                entries.append(
                    NameEntry(name, symbol, start, end, "exact", "self", "xbrl")
                )
        runs = name_runs(filed.get(symbol, {}))
        for name, start, end in runs:
            entries.append(NameEntry(name, symbol, start, end, "exact", "self", "xbrl"))
        today = listed.get(symbol)
        if today is not None:
            last = runs[-1] if runs else None
            if last is not None and last[0] == today:
                continue  # the latest filing name is today's
            start = None
            if last is not None:
                # After the last filing under the former name.
                entries[-1] = NameEntry(
                    last[0], symbol, last[1], None, "exact", "self", "xbrl"
                )
                ordered = sorted(filed[symbol])
                start = quarter_bounds(*ordered[-1])[0]
                if _HOME.sub("", last[0]) == _HOME.sub("", today):
                    start = last[1]  # one name, with and without the home
            entries.append(
                NameEntry(today, symbol, start, None, "exact", "self", "listing")
            )
    names_of: dict[str, set[str]] = defaultdict(set)
    for entry in entries:
        names_of[entry.symbol].add(entry.name)
    ids: dict[str, list[int]] = defaultdict(list)
    for instrument_id, symbol in symbols.items():
        ids[symbol].append(instrument_id)
    bare = [
        replace(entry, name=name)
        for entry in entries
        for name in sorted(
            _bare_names(entry.name, names_of[entry.symbol], listed.get(entry.symbol))
        )
    ]
    entries += [e for e in bare if not _own_investee(db, ids[e.symbol], e)]
    entries += subsidiary_entries(db, symbols)
    manual_entries: list[NameEntry] = []
    excluded: set[str] = set()
    if manual is not None:
        for item in manual_items(manual):
            if item.get("exclude"):
                excluded.add(normalize(item.get("name")))
                continue
            manual_entries.append(entry_of({**item, "basis": "manual"}, "manual"))
    entries = [e for e in entries if e.name not in excluded] + manual_entries
    unknown_symbols = sorted({e.symbol for e in manual_entries} - known)
    if unknown_symbols:
        raise Refused(
            f"manual entries of symbols not in the database: {unknown_symbols}"
        )
    named = {e.symbol for e in entries if e.relation == "self"}
    inactive = {s for s, states in status.items() if "active" not in states}
    counts = Counter((e.method, e.basis, e.relation) for e in entries)
    return {
        "version": 1,
        "generated_at": utcnow().isoformat(),
        "listing_captured": listing_day,
        "counts": {
            "entries": len(entries),
            "by_kind": {"/".join(k): v for k, v in sorted(counts.items())},
            "symbols": len(known),
            "symbols_named": len(named),
            "inactive_symbols": len(inactive),
            "inactive_named": len(inactive & named),
            "filing_symbols": len(filed),
            "filing_agrees_listing": agree[True],
            "filing_differs_listing": agree[False],
            "excluded_names": len(excluded),
        },
        # Symbols of instruments no longer listed that no source names.
        "inactive_unnamed": sorted(inactive - named),
        "entries": [e.to_json() for e in entries],
    }


# --- apply ---------------------------------------------------------------------------


def session_after(db: Session, day: date) -> date | None:
    from worker.io_tables import session_after as first_after

    return first_after(db, day)


def available_of(
    db: Session, announce: date, cache: dict[date, date | None]
) -> date | None:
    """The second TWSE session after the 公告日; None while unknown."""

    if announce not in cache:
        first = session_after(db, announce)
        cache[announce] = session_after(db, first) if first is not None else None
    return cache[announce]


@dataclass
class Match:
    instrument_id: int | None = None
    parent_instrument_id: int | None = None
    method: str | None = None
    basis: str | None = None


def match_of(
    names: NameMap | None, instruments: Instruments, name: str | None, day: date
) -> tuple[Match, str]:
    if names is None or not name:
        return Match(), "unmatched"
    entry = names.match(name, day)
    if entry is None:
        return Match(), "unmatched"
    if entry == "ambiguous":
        return Match(), "ambiguous"
    instrument = instruments.on(entry.symbol, day)
    if instrument is None:
        return Match(), "no_instrument"
    if entry.relation == "subsidiary":
        return Match(None, instrument, entry.method, entry.basis), "subsidiary"
    return Match(instrument, None, entry.method, entry.basis), "matched"


FILE_FIELDS = (
    "announce_date",
    "kind",
    "application_number",
    "application_date",
    "ipc_main",
    "patent_citations",
    "other_citations",
    "applicant_count",
    "applicant_name_zh",
    "applicant_name_en",
    "applicant_country",
)


def rows_of(
    parsed: ParsedIssue, announce: date
) -> dict[tuple[str, int], dict[str, Any]]:
    """{(certificate, applicant seq): the file's values} of the Taiwan grants."""

    rows: dict[tuple[str, int], dict[str, Any]] = {}
    for grant in parsed.grants:
        if not grant.has_taiwan:
            continue
        for applicant in grant.applicants:
            key = (grant.certificate_number, applicant.seq)
            if key in rows:
                raise GazetteError(
                    f"{grant.certificate_number} applicant {applicant.seq} twice"
                )
            rows[key] = {
                "announce_date": grant.announce_date or announce,
                "kind": grant.kind,
                "application_number": grant.application_number,
                "application_date": grant.application_date,
                "ipc_main": grant.ipc_main,
                "patent_citations": grant.patent_citations,
                "other_citations": grant.other_citations,
                "applicant_count": len(grant.applicants),
                "applicant_name_zh": applicant.name_zh,
                "applicant_name_en": applicant.name_en,
                "applicant_country": applicant.country,
            }
    return rows


def _raw_row(db: Session, run: IngestionRun, entry: dict[str, Any]) -> RawPayload:
    row = db.scalar(
        select(RawPayload)
        .where(
            RawPayload.source == RAW_SOURCE,
            RawPayload.endpoint == entry["url"],
            RawPayload.sha256 == entry["payload_sha256"],
        )
        .order_by(RawPayload.id)
        .limit(1)
    )
    if row is not None:
        return row
    row = RawPayload(
        ingestion_run_id=run.id,
        source=RAW_SOURCE,
        endpoint=entry["url"],
        payload_path=entry["payload_path"],
        sha256=entry["payload_sha256"],
        data_as_of=entry["announce_date"],
        collected_at=datetime.fromisoformat(entry["fetched_at"])
        .astimezone(timezone.utc)
        .replace(tzinfo=None),
    )
    db.add(row)
    db.flush()
    return row


def _run(db: Session, label: str, announce: date) -> IngestionRun:
    key = REQUEST_KEY.format(label=label)
    run = db.scalar(select(IngestionRun).where(IngestionRun.request_key == key))
    if run is None:
        run = IngestionRun(
            run_type=RUN_TYPE,
            source=SOURCE,
            run_date=announce,
            status="running",
            request_key=key,
            data_as_of=announce.isoformat(),
            metadata_json={},
        )
        db.add(run)
        db.commit()
    return run


def require_table(db: Session) -> None:
    if not inspect(db.get_bind()).has_table(PatentGrant.__tablename__):
        raise Refused("patent_grants is missing: run init-db first")


def apply(
    db: Session,
    directory: Path,
    *,
    name_map: Path | None = None,
    first_year: int | None = None,
    last_year: int | None = None,
    rematch: bool = False,
) -> dict[str, Any]:
    """Write the manifest's issues into ``patent_grants`` (0 requests)."""

    require_table(db)
    manifest = read_manifest(directory)
    map_path = name_map or directory / NAME_MAP
    if not map_path.exists():
        raise Refused(f"{map_path} is missing: run patent-gazette name-map first")
    names = NameMap.load(map_path)
    instruments = Instruments(db)
    sessions: dict[date, date | None] = {}
    started = time.monotonic()
    counts: Counter[str] = Counter()
    years: dict[int, Counter[str]] = defaultdict(Counter)
    failed: dict[str, str] = {}
    pending: list[str] = []
    revisions: dict[str, Any] = {}
    regenerated: list[str] = []

    def in_range(label: str) -> bool:
        year = int(label[:3]) + VOLUME_TO_AD
        return (first_year or 0) <= year <= (last_year or 9999)

    def write_issue(label: str, entry: dict[str, Any]) -> None:
        volume, issue = parse_label(label)
        body = read_capture(entry["payload_path"], entry["payload_sha256"])
        if hashlib.sha256(body).hexdigest() != entry["file_sha256"]:
            raise GazetteError("the capture's file is not the manifest's")
        parsed = parse_issue(body)
        announce = check_issue(parsed, volume, issue)
        run = _run(db, label, announce)
        raw = _raw_row(db, run, entry)
        wanted = rows_of(parsed, announce)
        existing = {
            (r.certificate_number, r.applicant_seq): r
            for r in db.scalars(
                select(PatentGrant).filter_by(volume=volume, issue=issue)
            )
        }
        issue_counts: Counter[str] = Counter()
        fetched = (
            datetime.fromisoformat(entry["fetched_at"])
            .astimezone(timezone.utc)
            .replace(tzinfo=None)
        )
        for key, values in wanted.items():
            day = values["announce_date"]
            match, outcome = match_of(
                names, instruments, values["applicant_name_zh"], day
            )
            issue_counts[outcome] += 1
            available = available_of(db, day, sessions)
            if available is None:
                issue_counts["pending_available"] += 1
            full = {
                **values,
                "instrument_id": match.instrument_id,
                "parent_instrument_id": match.parent_instrument_id,
                "match_method": match.method,
                "match_basis": match.basis,
                "available_date": available,
                "available_rule": AVAILABLE_RULE,
                "source": SOURCE,
                "raw_payload_id": raw.id,
                "data_as_of": announce,
                "collected_at": fetched,
            }
            row = existing.pop(key, None)
            if row is None:
                db.add(
                    PatentGrant(
                        volume=volume,
                        issue=issue,
                        certificate_number=key[0],
                        applicant_seq=key[1],
                        **full,
                    )
                )
                issue_counts["inserted"] += 1
            elif any(getattr(row, n) != v for n, v in full.items()):
                for n, v in full.items():
                    setattr(row, n, v)
                issue_counts["updated"] += 1
            else:
                issue_counts["unchanged"] += 1
        for row in existing.values():
            db.delete(row)
            issue_counts["removed"] += 1
        taiwan = sum(1 for g in parsed.grants if g.has_taiwan)
        run.status = "success"
        run.error = None
        run.records = len(wanted)
        run.finished_at = utcnow()
        run.metadata_json = {
            "raw_payload_id": raw.id,
            "payload_sha256": entry["payload_sha256"],
            "file_sha256": entry["file_sha256"],
            "url": entry["url"],
            "mdtm": entry.get("mdtm"),
            "announce_date": announce.isoformat(),
            "grants": len(parsed.grants),
            "taiwan_grants": taiwan,
            "rows": len(wanted),
            "duplicates": parsed.duplicates,
            "duplicates_other_content": parsed.duplicates_other_content,
            "duplicates_fields_differ": parsed.duplicates_fields_differ,
            "problems": parsed.problems[:MAX_LISTED],
            "pending_available": issue_counts["pending_available"],
            "compared_revisions": (run.metadata_json or {}).get(
                "compared_revisions", {}
            ),
            **{
                k: issue_counts[k]
                for k in (
                    "matched",
                    "subsidiary",
                    "ambiguous",
                    "unmatched",
                    "no_instrument",
                )
            },
        }
        db.commit()
        year = announce.year
        years[year]["issues"] += 1
        years[year]["grants"] += len(parsed.grants)
        years[year]["taiwan_grants"] += taiwan
        if parsed.duplicates:
            years[year]["duplicates"] += parsed.duplicates
            years[year]["duplicates_other_content"] += parsed.duplicates_other_content
            years[year]["duplicates_fields_differ"] += parsed.duplicates_fields_differ
        counts["duplicates"] += parsed.duplicates
        counts["duplicates_other_content"] += parsed.duplicates_other_content
        counts["duplicates_fields_differ"] += parsed.duplicates_fields_differ
        for key in ("inserted", "updated", "removed", "unchanged", "pending_available"):
            counts[key] += issue_counts[key]
        if issue_counts["pending_available"]:
            pending.append(label)

    def compare_revision(
        label: str, run: IngestionRun, revision: dict[str, Any]
    ) -> None:
        volume, issue = parse_label(label)
        metadata = dict(run.metadata_json or {})
        compared = dict(metadata.get("compared_revisions") or {})
        if revision["file_sha256"] in compared:
            revisions[label] = compared[revision["file_sha256"]]
            return
        body = read_capture(revision["payload_path"], revision["payload_sha256"])
        parsed = parse_issue(body)
        new = rows_of(parsed, check_issue(parsed, volume, issue))
        old = {
            (r.certificate_number, r.applicant_seq): {
                n: getattr(r, n) for n in FILE_FIELDS
            }
            for r in db.scalars(
                select(PatentGrant).filter_by(volume=volume, issue=issue)
            )
        }
        changed = [k for k in new if k in old and new[k] != old[k]]
        diff = {
            "mdtm": revision.get("mdtm"),
            "added": len(set(new) - set(old)),
            "removed": len(set(old) - set(new)),
            "changed": len(changed),
            "examples": [
                f"{c}#{s}" for c, s in sorted(set(new) ^ set(old) | set(changed))[:20]
            ],
        }
        compared[revision["file_sha256"]] = diff
        metadata["compared_revisions"] = compared
        run.metadata_json = metadata
        db.commit()
        revisions[label] = diff

    for label, entry in sorted(manifest["issues"].items()):
        if not in_range(label):
            continue
        key = REQUEST_KEY.format(label=label)
        run = db.scalar(select(IngestionRun).where(IngestionRun.request_key == key))
        metadata = (run.metadata_json or {}) if run else {}
        announce = date.fromisoformat(entry["announce_date"])
        if (
            entry.get("mdtm")
            and _mdtm_day(entry["mdtm"])
            and _mdtm_day(entry["mdtm"]) > announce + timedelta(days=60)
        ):
            regenerated.append(label)
        try:
            done = run is not None and run.status == "success"
            if done and metadata.get("payload_sha256") == entry["payload_sha256"]:
                if metadata.get("pending_available"):
                    counts["reread_pending"] += 1
                    write_issue(label, entry)
                else:
                    counts["done_before"] += 1
            elif done:
                raise GazetteError("the written issue's capture is not the manifest's")
            else:
                write_issue(label, entry)
            for revision in entry.get("revisions", []):
                compare_revision(label, run or _run(db, label, announce), revision)
        except (GazetteError, OSError) as exc:
            db.rollback()
            failed[label] = str(exc)[:300]
            run = _run(db, label, announce)
            if run.status != "success":
                run.status = "failed"
                run.error = str(exc)[:300]
                run.finished_at = utcnow()
                db.commit()
    if rematch:
        counts.update(rematch_rows(db, names, instruments, first_year, last_year))
    counts["changed"] = counts["inserted"] + counts["updated"] + counts["removed"]
    return {
        "status": "partial" if failed else "success",
        "requests": 0,
        "issues": len([x for x in manifest["issues"] if in_range(x)]),
        **dict(counts),
        "changed": counts["changed"],
        "years": {str(y): dict(c) for y, c in sorted(years.items())},
        "failed": dict(list(failed.items())[:MAX_LISTED]),
        "failed_count": len(failed),
        "pending_available": pending[:MAX_LISTED],
        "revisions": revisions,
        "regenerated_before_fetch": regenerated,
        # An issue with no Taiwan applicant writes no row: a way of writing the
        # country this code does not read would look the same, so list them.
        "no_taiwan_grants": sorted(
            label
            for label, entry in manifest["issues"].items()
            if in_range(label) and entry.get("taiwan_grants") == 0
        )[:MAX_LISTED],
        "duration_seconds": round(time.monotonic() - started, 1),
    }


def _mdtm_day(mdtm: str) -> date | None:
    try:
        return datetime.strptime(mdtm[:8], "%Y%m%d").date()
    except (TypeError, ValueError):
        return None


def rematch_rows(
    db: Session,
    names: NameMap,
    instruments: Instruments,
    first_year: int | None = None,
    last_year: int | None = None,
) -> Counter[str]:
    """The map's companies again on the written rows (no raw read)."""

    counts: Counter[str] = Counter()
    query = select(PatentGrant)
    if first_year:
        query = query.where(PatentGrant.announce_date >= date(first_year, 1, 1))
    if last_year:
        query = query.where(PatentGrant.announce_date <= date(last_year, 12, 31))
    for row in db.scalars(query.order_by(PatentGrant.id)):
        match, _outcome = match_of(
            names, instruments, row.applicant_name_zh, row.announce_date
        )
        values = {
            "instrument_id": match.instrument_id,
            "parent_instrument_id": match.parent_instrument_id,
            "match_method": match.method,
            "match_basis": match.basis,
        }
        if any(getattr(row, n) != v for n, v in values.items()):
            for n, v in values.items():
                setattr(row, n, v)
            counts["rematched"] += 1
    db.commit()
    return counts


# --- commands ------------------------------------------------------------------------


def run_fetch(
    directory: str | None,
    *,
    first_year: int | None = None,
    last_year: int | None = None,
    issues: list[str] | None = None,
    recheck: bool = False,
    max_requests: int | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """``worker.cli patent-gazette fetch``: refused off the research DB."""

    refused = research_refusal(db_path)
    if refused is not None:
        return {"status": "refused", "error": refused}
    try:
        return fetch(
            Path(directory) if directory else default_dir(),
            first_year=first_year,
            last_year=last_year,
            issues=issues,
            recheck=recheck,
            max_requests=max_requests,
        )
    except Refused as exc:
        return {"status": "refused", "error": str(exc)}


def run_name_map(
    directory: str | None,
    *,
    manual: str | None = None,
    out: str | None = None,
    heads: list[str] | None = None,
    heads_out: str | None = None,
    part: str | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """``worker.cli patent-gazette name-map``: with ``heads_out`` only the
    archives' ``filing_head`` lines (``part`` "k/n" of the archives), with
    ``heads`` the map from those files, no archive read (``whole_heads``)."""

    refused = research_refusal(db_path)
    if refused is not None:
        return {"status": "refused", "error": refused}
    from app.db import SessionLocal

    if heads_out:
        share = re.fullmatch(r"([1-9])/([1-9])", part or "1/1")
        if not share or int(share[1]) > int(share[2]) or heads:
            error = "--part is k/n, k up to n; --heads-out goes without --heads"
            return {"status": "refused", "error": error}
        with SessionLocal() as db:
            known = set(
                db.scalars(
                    select(Instrument.symbol).where(
                        Instrument.instrument_type.in_(STOCK_TYPES)
                    )
                )
            )
            unread: list[str] = []

            def log(message: str) -> None:
                print(message, file=sys.stderr, flush=True)
                if "does not read" in message:
                    unread.append(message)

            count = write_heads(
                Path(heads_out),
                archive_heads(db, known, log, (int(share[1]), int(share[2]))),
            )
        return {
            "status": "partial" if unread else "success",
            "requests": 0,
            "heads": heads_out,
            "filings": count,
            "unread": unread,
        }
    if part:
        return {"status": "refused", "error": "--part goes with --heads-out"}
    target = (
        Path(out)
        if out
        else (Path(directory) if directory else default_dir()) / NAME_MAP
    )
    with SessionLocal() as db:
        try:
            built = build_name_map(
                db,
                Path(manual) if manual else None,
                heads=whole_heads(db, read_heads(Path(p) for p in heads))
                if heads
                else None,
            )
        except Refused as exc:
            return {"status": "refused", "error": str(exc)}
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.tmp-{os.getpid()}")
    temporary.write_text(
        json.dumps(built, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    os.replace(temporary, target)
    return {
        "status": "success",
        "requests": 0,
        "map": str(target),
        **built["counts"],
        "inactive_unnamed": len(built["inactive_unnamed"]),
    }


def run_apply(
    directory: str | None,
    *,
    name_map: str | None = None,
    first_year: int | None = None,
    last_year: int | None = None,
    rematch: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any]:
    refused = research_refusal(db_path)
    if refused is not None:
        return {"status": "refused", "error": refused}
    from app.db import SessionLocal

    with SessionLocal() as db:
        try:
            return apply(
                db,
                Path(directory) if directory else default_dir(),
                name_map=Path(name_map) if name_map else None,
                first_year=first_year,
                last_year=last_year,
                rematch=rematch,
            )
        except Refused as exc:
            db.rollback()
            return {"status": "refused", "error": str(exc)}
