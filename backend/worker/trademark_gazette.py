"""智慧局商標註冊案公報 into the research database (Issue #1748).

Each issue's ``RegContent.xml`` of ``ftps://ftp.tipo.gov.tw/`` (2011-09, 卷 38
期 17, on; two issues a month), only the registrations with an owner at a Taiwan
address, into ``trademark_registrations`` (#1549 回報 7644961006 第 3 節, 決定
7645027679; the user's conditions in #1 7941424857: the research database only,
never shown or passed on, the files never in the repo).

The host, its TLS, the pacing, the quiet times, the raw capture and the name map
are those of ``worker.patent_gazette``; what differs:

- The issues are not enumerated: one HTTP request a run (``LISTING_URL``) gives
  every issue's FTP directory.
- The file has no 卷期 of its own: the 公告日 the 卷期 stands for
  (``announce_day``) must be the ``SDate`` of most of its registrations.
- **A person's name is never kept.**  ``parse_case`` drops the names of an owner
  that does not end as a company's (``company_names``) before anything else
  sees them, so no row, count, log line or error can hold one.  Such an owner
  has no row either, only a count: the 註冊號 leads to the person in the public
  register (#1748 決定 7949401421), so a problem or an error gives the number
  of a registration only when a company owns it (``Case.shown``).  The raw
  capture is the file as published.

``fetch`` writes files only (raw captures, ``manifest.json``,
``requests.jsonl``); ``apply`` reads them (0 requests) into the table, one
``ingestion_runs`` row an issue (``trademark_gazette:<卷期>``).  A stored issue
is not asked again and a written one is not written again.  ``apply --rematch``
gives the written rows the map's companies again after the map changed.

``available_date``: the second TWSE session after the 公告日, NULL until the
research DB knows it, filled by a later ``apply`` with no request.
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import time
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit
from xml.etree import ElementTree

import httpx
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app import config
from app.clock import utcnow
from app.models import IngestionRun, TrademarkRegistration
from worker import patent_gazette as pg
from worker import sources
from worker.patent_gazette import GazetteError, Refused
from worker.quarterly_xbrl import research_refusal

SOURCE = "tipo_trademark_gazette"
RUN_TYPE = "trademark_gazette"
REQUEST_KEY = "trademark_gazette:{label}"
DATASET = "TrademarkRegXMLB"
LISTING_URL = (
    "https://cloud.tipo.gov.tw/S220/opdata/api/opendata/bulletin/detail"
    f"?openDataSetDirName={DATASET}"
)
# Says nothing of the user or the project.
USER_AGENT = "Mozilla/5.0 (compatible; data-client/1.0)"
LISTING_TIMEOUT_SECONDS = 60.0
FILE_NAME = "RegContent.xml"
FIRST_ISSUE = (38, 17)  # 2011-09-01
ISSUES_PER_VOLUME = 24  # the 1st and the 16th of each month
# A file is about 6 MB, 25 seconds at 240 KB/s.
RETR_LOOKAHEAD = timedelta(minutes=5)
MAX_FILE_BYTES = 50 * 1024 * 1024
MAX_LISTED = 50


def default_dir() -> Path:
    return Path(config.DATA_DIR) / "trademark_gazette"


# --- issues --------------------------------------------------------------------------


def parse_label(label: str) -> tuple[int, int]:
    if not re.fullmatch(r"\d{6}", label or ""):
        raise Refused(f"{label!r} is not a 卷期 like 041011")
    volume, issue = int(label[:3]), int(label[3:])
    if (volume, issue) < FIRST_ISSUE or not 1 <= issue <= ISSUES_PER_VOLUME:
        raise Refused(f"{label} is no issue: the first is {pg.label_of(*FIRST_ISSUE)}")
    return volume, issue


def year_of(label: str) -> int:
    return int(label[:3]) + pg.VOLUME_TO_AD


def announce_day(volume: int, issue: int) -> date:
    """The 公告日 of a 卷期: 期 1 is January 1st, 期 2 January 16th, 期 3 February 1st."""

    return date(volume + pg.VOLUME_TO_AD, (issue + 1) // 2, 1 if issue % 2 else 16)


def read_listing(payload: Any) -> dict[str, str]:
    """{卷期: FTP path of its ``RegContent.xml``} of the ``bulletin/detail`` answer;
    GazetteError when an entry does not read, so none is lost silently."""

    items = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(items, list) or not items:
        raise GazetteError("the listing has no data")
    found: dict[str, str] = {}
    for item in items:
        name = str(item.get("dirName") or "") if isinstance(item, dict) else ""
        link = urlsplit(str(item.get("ftpLink") or "")) if name else None
        match = re.fullmatch(rf"{DATASET}_(\d{{6}})", name)
        if (
            match is None
            or link is None
            or (link.scheme, link.hostname) != ("ftps", pg.HOST)
            or not re.fullmatch(rf"(?:/\w+)+/{name}/?", link.path)
        ):
            raise GazetteError(f"a listing entry not read: {name[:60]!r}")
        label = match.group(1)
        if label in found:
            raise GazetteError(f"{label} is listed twice")
        try:
            parse_label(label)
        except Refused as exc:
            raise GazetteError(str(exc)) from exc
        found[label] = f"{link.path.rstrip('/')}/{FILE_NAME}"
    return dict(sorted(found.items()))


def missing_issues(labels: list[str]) -> list[str]:
    """The 卷期 between the first issue and the newest listed that are not listed."""

    if not labels:
        return []
    newest = max(labels)
    every = (
        pg.label_of(volume, issue)
        for volume in range(FIRST_ISSUE[0], int(newest[:3]) + 1)
        for issue in range(1, ISSUES_PER_VOLUME + 1)
        if (volume, issue) >= FIRST_ISSUE
    )
    return sorted({x for x in every if x <= newest} - set(labels))


def get_listing() -> Any:
    response = httpx.get(
        LISTING_URL,
        timeout=LISTING_TIMEOUT_SECONDS,
        headers={"User-Agent": USER_AGENT},
    )
    response.raise_for_status()
    return response.json()


# --- the owner -----------------------------------------------------------------------

# The counties and cities, also as they were before 2010 and 2014.
COUNTIES = (
    "臺北市 新北市 桃園市 臺中市 臺南市 高雄市 基隆市 新竹市 嘉義市 新竹縣 苗栗縣 "
    "彰化縣 南投縣 雲林縣 嘉義縣 屏東縣 宜蘭縣 花蓮縣 臺東縣 澎湖縣 金門縣 連江縣 "
    "臺北縣 桃園縣 臺中縣 臺南縣 高雄縣"
).split()
# Cities of a county, written without it now and then (彰化市, 屏東市: 2014, 2018).
COUNTY_CITIES = (
    "竹北市 苗栗市 頭份市 彰化市 員林市 南投市 斗六市 太保市 朴子市 屏東市 宜蘭市 "
    "花蓮市 臺東市 馬公市 板橋市 三重市 中和市 永和市 新莊市 新店市 土城市 蘆洲市 "
    "樹林市 汐止市 中壢市 平鎮市 八德市 楊梅市 豐原市 大里市 太平市 永康市 鳳山市"
).split()
TAIWAN_REGIONS = (*COUNTIES, *COUNTY_CITIES, "臺灣", "中華民國")
_SHORT_REGION = re.compile(r"[\u3400-\u9fff]{1,20}")
_PLACE = re.compile(r"[市縣鄉鎮區]$")


def region_of(address: str | None) -> tuple[str | None, bool]:
    """(region, whether it is Taiwan's) of an owner's address: the county or city
    alone, whatever follows it; else the country as written.  An address of any
    other form (longer than a country's name) gives no region: it may be a home."""

    text = re.sub(r"\s+", "", unicodedata.normalize("NFKC", address or ""))
    text = text.replace("台", "臺")
    for region in TAIWAN_REGIONS:
        if text.startswith(region):
            return region, True
    return (text if _SHORT_REGION.fullmatch(text) else None), False


# A company's name ends in 公司 (有限公司, 股份有限公司, 分公司 ...); one written in
# Latin letters ends in one of these.  A bare "CO" is left out: it is a surname.
_ENGLISH_COMPANY = re.compile(
    r"\b(?:LTD|LIMITED|INC|INCORPORATED|INCORPORATION|CORP|CORPORATION|COMPANY"
    r"|LLC|LLP|PLC|GMBH)[\s.,)]*$",
    re.IGNORECASE,
)
# "<a person>即<a business>", or two owners in one name: may hold a person's.
# ``normalize`` has made the full-width forms half-width.
_MAY_NAME_A_PERSON = re.compile(r"^.{2,}即|[、;/]")
# "<a person>和<a company>": 及, 與 and 和 are in many companies' own names, so only
# after what reads as a person's name, a surname and one or two characters.
_SURNAMES = (
    "陳林黃張李王吳劉蔡楊許鄭謝郭洪曾邱廖賴周徐蘇葉莊呂江何蕭羅高潘簡朱鍾彭游詹胡施"
    "沈余趙盧梁顏柯孫魏翁戴范宋方鄧杜傅侯曹溫薛丁馬蔣唐卓藍馮姚石董紀歐程連古汪湯姜"
    "田康鄒白涂尤巫韓龔嚴袁鐘黎金阮陸倪夏童邵柳錢史安"
)
_PERSON_AND = re.compile(rf"^[{_SURNAMES}][\u3400-\u9fff]{{1,2}}[及與和]")
_BARE_SUFFIX = re.compile(r"(?:股份)?(?:有限)?公司")


def is_company(name: str | None) -> bool:
    if not name:
        return False
    plain = pg.normalize(name)
    if _MAY_NAME_A_PERSON.search(plain) or _PERSON_AND.match(plain):
        return False
    if plain.isascii():
        return bool(_ENGLISH_COMPANY.search(unicodedata.normalize("NFKC", name)))
    # A comma parts two owners too, but not in "CO., LTD." above.
    return (
        plain.endswith("公司")
        and "," not in plain
        and not _BARE_SUFFIX.fullmatch(plain)
    )


def company_names(
    zh: str | None, en: str | None
) -> tuple[str | None, str | None, bool]:
    """(Chinese name, English name, withheld) to keep of an owner.  The Chinese
    name decides (the English one when there is no Chinese one); an English name
    is kept only when it ends as a company's itself.  ``withheld``: the owner has
    a name and it is not kept."""

    zh, en = pg._clean(zh), pg._clean(en)
    if not is_company(zh or en):
        return None, None, bool(zh or en)
    return zh, en if is_company(en) else None, False


# --- the file ------------------------------------------------------------------------


@dataclass(frozen=True)
class Owner:
    seq: int
    name_zh: str | None  # a company's only
    name_en: str | None
    region: str | None
    taiwan: bool
    withheld: bool  # has a name that is not a company's
    withheld_company_word: bool  # and 公司 is in it: a company's perhaps
    no_address: bool

    @property
    def company(self) -> bool:
        return bool(self.name_zh or self.name_en)


@dataclass(frozen=True)
class Case:
    register_number: str
    application_number: str | None
    filing_date: date | None
    start_date: date | None  # SDate
    mark_type: str | None
    service_mark: bool | None
    classes: tuple[str, ...]
    owners: tuple[Owner, ...]

    @property
    def has_taiwan(self) -> bool:
        return any(o.taiwan for o in self.owners)

    @property
    def shown(self) -> str:
        """The 註冊號 when a company is an owner; else it may lead to a person."""

        if any(o.company for o in self.owners):
            return self.register_number
        return "a registration with no company owner"


@dataclass
class ParsedIssue:
    cases: list[Case] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    duplicates: int = 0
    other_dates: int = 0  # cases whose SDate is not the issue's


def parse_date(text: str | None) -> date | None:
    """民國 ``103.06.01``; None when blank or not a date."""

    return pg.parse_date((text or "").replace(".", "/"))


_FLAGS = {"true": True, "1": True, "false": False, "0": False}


def parse_owner(element: ElementTree.Element, seq: int) -> Owner:
    raw_zh, address = element.findtext("AChinese"), element.findtext("Address")
    zh, en, withheld = company_names(raw_zh, element.findtext("AEnglish"))
    region, taiwan = region_of(address)
    return Owner(
        seq=seq,
        name_zh=zh,
        name_en=en,
        region=region,
        taiwan=taiwan,
        withheld=withheld,
        withheld_company_word=withheld and "公司" in pg.normalize(raw_zh),
        no_address=not (address or "").strip(),
    )


def parse_case(element: ElementTree.Element) -> Case:
    number = pg._clean(element.findtext("RegisterNo"))
    if number is None:
        raise GazetteError("a registration without RegisterNo")
    classes: list[str] = []
    for item in element.findall("RegContentClassification"):
        text = pg._clean(item.findtext("Class"))
        if text and text not in classes:
            classes.append(text)
    return Case(
        register_number=number,
        application_number=pg._clean(element.findtext("CaseNo")),
        filing_date=parse_date(element.findtext("Filing_Date")),
        start_date=parse_date(element.findtext("SDate")),
        mark_type=pg._clean(element.findtext("Mark_Type")),
        service_mark=_FLAGS.get(
            (element.findtext("ServiceMark") or "").strip().lower()
        ),
        classes=tuple(classes),
        owners=tuple(
            parse_owner(item, seq)
            for seq, item in enumerate(element.findall("RegContentOwner"), 1)
        ),
    )


def parse_issue(data: bytes, volume: int, issue: int) -> ParsedIssue:
    """Every registration of a ``RegContent.xml``.

    GazetteError when it does not read whole, its count is not ``total-count``,
    most of its ``SDate`` are not the 卷期's 公告日 (a file of another issue), or
    two records of one 註冊號 differ.  A record written twice alike is one."""

    if b"<!ENTITY" in data[: 64 * 1024]:
        raise GazetteError("the file declares an entity")
    total: int | None = None
    cases: list[Case] = []
    try:
        for event, element in ElementTree.iterparse(
            io.BytesIO(data), events=("start", "end")
        ):
            if event == "start":
                if element.tag == "RegContentList":
                    total = pg._int(element.get("total-count"))
            elif element.tag == "RegContent":
                cases.append(parse_case(element))
                element.clear()
    except ElementTree.ParseError as exc:
        raise GazetteError(f"the file does not read as XML: {exc}") from exc
    if total is None:
        raise GazetteError("the file states no total-count")
    if total != len(cases):
        raise GazetteError(f"total-count {total} but {len(cases)} registrations")
    expected = announce_day(volume, issue)
    days = Counter(c.start_date for c in cases)
    if not days or days.most_common(1)[0][0] != expected:
        found = days.most_common(1)[0][0] if days else None
        raise GazetteError(f"SDate {found}, not the issue's {expected}")
    parsed = ParsedIssue()
    seen: dict[str, Case] = {}
    for case in cases:
        first = seen.get(case.register_number)
        if first is not None:
            if first != case:
                raise GazetteError(f"{case.shown} twice")
            parsed.duplicates += 1
            parsed.problems.append(f"{case.shown} again, alike")
            continue
        seen[case.register_number] = case
        parsed.cases.append(case)
        if case.start_date != expected:
            parsed.other_dates += 1
            parsed.problems.append(f"{case.shown}: SDate {case.start_date}")
    return parsed


def issue_counts(parsed: ParsedIssue) -> dict[str, Any]:
    """The counts of a file no row shows, for the manifest and the run's metadata."""

    owners = [o for c in parsed.cases for o in c.owners]
    return {
        "cases": len(parsed.cases),
        "taiwan_cases": sum(1 for c in parsed.cases if c.has_taiwan),
        "duplicates": parsed.duplicates,
        "other_dates": parsed.other_dates,
        # Not taken as Taiwan's: a Taiwan company among them is lost.
        "no_address_owners": sum(1 for o in owners if o.no_address),
        "no_address_companies": sum(1 for o in owners if o.no_address and o.company),
        # An address of no form this code knows ("TAIWAN", a street): not Taiwan's.
        "unread_addresses": sum(1 for o in owners if not o.no_address and not o.region),
        "withheld_company_word": sum(1 for o in owners if o.withheld_company_word),
        # Places of no county this code knows: Taiwan's perhaps.
        "unread_places": dict(
            Counter(
                o.region
                for o in owners
                if o.region and not o.taiwan and _PLACE.search(o.region)
            ).most_common(20)
        ),
        "problems": parsed.problems[:MAX_LISTED],
    }


# --- fetch ---------------------------------------------------------------------------


class _Stop(Exception):
    pass


class _Run:
    """The requests of one ``fetch``: paced, logged, counted, stopped."""

    def __init__(
        self,
        directory: Path,
        client: pg.Client,
        max_requests: int | None,
        now: Callable[[], datetime],
        sleep: Callable[[float], None],
        monotonic: Callable[[], float],
    ) -> None:
        self.log_path = directory / pg.REQUEST_LOG
        self.client, self.max_requests = client, max_requests
        self.now, self.monotonic = now, monotonic
        self.pacer = pg.Pacer(now, sleep, monotonic)
        self.connected = False
        self.failures = 0
        self.commands: Counter[str] = Counter()
        self.aborted: str | None = None

    def failed(self) -> None:
        """A failure; only a stored issue (or a listing read) resets the count."""

        self.failures += 1
        if self.failures >= pg.ABORT_AFTER_FAILURES:
            self.aborted = f"{self.failures} failures in a row"

    def _log(self, command: str, path: str, started: float, **extra: Any) -> None:
        record = {
            "at": self.now().astimezone(timezone.utc).isoformat(),
            "command": command,
            "path": path,
            "seconds": round(self.monotonic() - started, 2),
            **extra,
        }
        with self.log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def send(
        self,
        command: str,
        path: str,
        call: Callable[[], Any],
        lookahead: timedelta = timedelta(0),
    ) -> Any:
        if self.max_requests is not None and self.commands.total() >= self.max_requests:
            self.aborted = f"--max-requests {self.max_requests} reached"
            raise _Stop
        self.pacer.before(lookahead)
        self.commands[command] += 1
        started = self.monotonic()
        try:
            answer = call()
        except Exception as exc:  # the host's failure, never a crash
            self._log(command, path, started, ok=False, error=str(exc)[:200])
            self.failed()
            self.close()
            raise GazetteError(f"{command} {path}: {exc}") from exc
        finally:
            self.pacer.done()
        extra = (
            {"bytes": answer.bytes, "reply": answer.reply, "note": answer.note}
            if isinstance(answer, pg.Retrieved)
            else {}
        )
        self._log(command, path, started, ok=True, **extra)
        return answer

    def ftp(
        self,
        command: str,
        path: str,
        call: Callable[[], Any],
        lookahead: timedelta = timedelta(0),
    ) -> Any:
        if (
            self.connected
            and self.pacer.quiet_wait(lookahead) > pg.IDLE_RECONNECT_SECONDS
        ):
            # The host drops a connection idle that long: connect after the wait.
            self.close()
        if not self.connected:
            self.send("CONNECT", f"{pg.HOST}:{pg.PORT}", self.client.connect, lookahead)
            self.connected = True
        return self.send(command, path, call, lookahead)

    def close(self) -> None:
        self.client.close()
        self.connected = False


def _download(
    run: _Run,
    directory: Path,
    label: str,
    path: str,
    free_bytes: Callable[[Path], int],
) -> dict[str, Any]:
    """The manifest entry of an issue, its file stored as a raw capture."""

    free = free_bytes(sources.RAW_DIR)
    if free < pg.MIN_FREE_BYTES:
        run.aborted = f"free space {free} bytes under {pg.MIN_FREE_BYTES}"
        raise _Stop
    size = run.ftp("SIZE", path, lambda: run.client.size(path))
    if size > MAX_FILE_BYTES:
        raise GazetteError(f"{path} is {size} bytes, over {MAX_FILE_BYTES}")
    mdtm = run.ftp("MDTM", path, lambda: run.client.mdtm(path))
    partial = directory / pg.PARTIAL
    fetched_at = run.now()
    try:
        got = run.ftp(
            "RETR",
            path,
            lambda: run.client.retrieve(
                path, partial, MAX_FILE_BYTES, run.monotonic() + pg.RETR_MAX_SECONDS
            ),
            RETR_LOOKAHEAD,
        )
        # The bytes received say whether it is whole, not the reply (#1522 決定
        # 7631951729).
        if got.bytes != size:
            raise GazetteError(
                f"{path}: {got.bytes} bytes received, SIZE {size} (reply {got.reply})"
            )
        body = partial.read_bytes()
    finally:
        partial.unlink(missing_ok=True)
    volume, issue = parse_label(label)
    parsed = parse_issue(body, volume, issue)
    announce = announce_day(volume, issue)
    url = pg.file_url(path)
    captured = sources.capture_payload(
        pg.RAW_SOURCE,
        url,
        pg.wrap_file(url, body),
        announce.isoformat(),
        collected_at=fetched_at,
    )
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
        **issue_counts(parsed),
    }


def fetch(
    directory: Path,
    *,
    first_year: int | None = None,
    last_year: int | None = None,
    issues: list[str] | None = None,
    max_requests: int | None = None,
    client: pg.Client | None = None,
    listing: Callable[[], Any] = get_listing,
    now: Callable[[], datetime] = utcnow,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
    free_bytes: Callable[[Path], int] = lambda p: shutil.disk_usage(p).free,
) -> dict[str, Any]:
    """Store the listed issues' ``RegContent.xml``; see the module doc."""

    if max_requests is not None and max_requests < 1:
        raise Refused("--max-requests must be 1 or more")
    if first_year and last_year and last_year < first_year:
        raise Refused("--last-year is before --first-year")
    asked = {pg.label_of(*parse_label(x)) for x in issues or []}
    directory.mkdir(parents=True, exist_ok=True)
    manifest = pg.read_manifest(directory)
    stored = manifest["issues"]
    run = _Run(
        directory,
        client or pg.FtpsClient(monotonic),
        max_requests,
        pg.aware(now),
        sleep,
        monotonic,
    )
    downloaded: list[str] = []
    failed: dict[str, str] = {}
    listed: dict[str, str] = {}
    kept = size = 0
    try:
        try:
            listed = read_listing(run.send("GET", LISTING_URL, listing))
        except GazetteError as exc:
            failed["listing"] = str(exc)[:300]
        for label in sorted(asked - set(listed)) if listed else ():
            failed[label] = "not in the listing"
        for label, path in listed.items():
            if asked and label not in asked:
                continue
            if not (first_year or 0) <= year_of(label) <= (last_year or 9999):
                continue
            if pg.stored_whole(stored.get(label)):
                kept += 1
                continue
            before = run.failures
            try:
                stored[label] = _download(run, directory, label, path, free_bytes)
            except GazetteError as exc:
                failed[label] = str(exc)[:300]
                if run.failures == before:
                    # No request failed: the file is short or not valid.
                    run.failed()
                if run.aborted:
                    break
                continue
            pg.write_manifest(directory, manifest)
            run.failures = 0
            downloaded.append(label)
            size += stored[label]["size"]
    except _Stop:
        pass
    finally:
        run.close()
    return {
        "status": "partial" if failed or run.aborted else "success",
        "requests": run.commands.total(),
        "requests_by_command": dict(run.commands),
        "aborted": run.aborted,
        "waited_seconds": round(run.pacer.waited, 1),
        "directory": str(directory),
        "listed": len(listed),
        "listed_by_year": {
            str(y): n for y, n in sorted(Counter(map(year_of, listed)).items())
        },
        "missing_in_listing": missing_issues(list(listed))[:MAX_LISTED],
        "downloaded": len(downloaded),
        "kept": kept,
        "bytes": size,
        "stored_by_year": {
            str(y): n for y, n in sorted(Counter(map(year_of, stored)).items())
        },
        "with_problems": [x for x in sorted(stored) if stored[x]["problems"]][
            :MAX_LISTED
        ],
        "failed": dict(list(failed.items())[:MAX_LISTED]),
        "failed_count": len(failed),
    }


# --- apply ---------------------------------------------------------------------------

ROW_OUTCOMES = ("matched", "subsidiary", "ambiguous", "unmatched", "no_instrument")
OUTCOMES = (*ROW_OUTCOMES, "withheld", "no_name")  # the last two have no row


def rows_of(parsed: ParsedIssue) -> dict[tuple[str, int], tuple[Owner, dict[str, Any]]]:
    """{(註冊號, owner seq): (owner, the file's values)} of the companies among the
    owners of the Taiwan registrations; ``seq`` stays the place in the file."""

    return {
        (case.register_number, owner.seq): (
            owner,
            {
                "application_number": case.application_number,
                "filing_date": case.filing_date,
                "mark_type": case.mark_type,
                "service_mark": case.service_mark,
                "class_count": len(case.classes) or None,
                "classes": ",".join(case.classes) or None,
                "owner_count": len(case.owners),
                "owner_name_zh": owner.name_zh,
                "owner_name_en": owner.name_en,
                "owner_region": owner.region,
            },
        )
        for case in parsed.cases
        if case.has_taiwan
        for owner in case.owners
        if owner.company
    }


def match_values(
    names: pg.NameMap, instruments: pg.Instruments, name: str | None, day: date
) -> tuple[dict[str, Any], str]:
    match, outcome = pg.match_of(names, instruments, name, day)
    return {
        "instrument_id": match.instrument_id,
        "parent_instrument_id": match.parent_instrument_id,
        "match_method": match.method,
        "match_basis": match.basis,
    }, outcome


def _set(row: TrademarkRegistration, values: dict[str, Any]) -> bool:
    changed = {k: v for k, v in values.items() if getattr(row, k) != v}
    for name, value in changed.items():
        setattr(row, name, value)
    return bool(changed)


def _issue_run(db: Session, label: str) -> IngestionRun | None:
    return db.scalar(
        select(IngestionRun).where(
            IngestionRun.request_key == REQUEST_KEY.format(label=label)
        )
    )


def _new_run(db: Session, label: str) -> IngestionRun:
    announce = announce_day(*parse_label(label))
    run = IngestionRun(
        run_type=RUN_TYPE,
        source=SOURCE,
        run_date=announce,
        status="running",
        request_key=REQUEST_KEY.format(label=label),
        data_as_of=announce.isoformat(),
        metadata_json={},
    )
    db.add(run)
    db.flush()
    return run


class _Writer:
    def __init__(self, db: Session, names: pg.NameMap) -> None:
        self.db, self.names = db, names
        self.instruments = pg.Instruments(db)
        self.sessions: dict[date, date | None] = {}

    def write(self, label: str, entry: dict[str, Any]) -> dict[str, Any]:
        """One issue's rows and its run, in one commit; the run's counts."""

        db = self.db
        volume, issue = parse_label(label)
        body = pg.read_capture(entry["payload_path"], entry["payload_sha256"])
        parsed = parse_issue(body, volume, issue)
        announce = announce_day(volume, issue)
        available = pg.available_of(db, announce, self.sessions)
        run = _issue_run(db, label) or _new_run(db, label)
        raw = pg._raw_row(db, run, entry)
        shared = {
            "announce_date": announce,
            "available_date": available,
            "available_rule": pg.AVAILABLE_RULE,
            "source": SOURCE,
            "raw_payload_id": raw.id,
            "data_as_of": announce,
            "collected_at": datetime.fromisoformat(entry["fetched_at"])
            .astimezone(timezone.utc)
            .replace(tzinfo=None),
        }
        existing = {
            (r.register_number, r.owner_seq): r
            for r in db.scalars(
                select(TrademarkRegistration).filter_by(volume=volume, issue=issue)
            )
        }
        wanted = rows_of(parsed)
        counts = Counter(
            "withheld" if owner.withheld else "no_name"
            for case in parsed.cases
            if case.has_taiwan
            for owner in case.owners
            if not owner.company
        )
        for key, (owner, values) in wanted.items():
            matched, outcome = match_values(
                self.names, self.instruments, owner.name_zh, announce
            )
            counts[outcome] += 1
            values = {**values, **matched, **shared}
            row = existing.pop(key, None)
            if row is None:
                db.add(
                    TrademarkRegistration(
                        volume=volume,
                        issue=issue,
                        register_number=key[0],
                        owner_seq=key[1],
                        **values,
                    )
                )
                counts["inserted"] += 1
            else:
                counts["updated" if _set(row, values) else "unchanged"] += 1
        for row in existing.values():
            db.delete(row)
            counts["removed"] += 1
        run.status = "success"
        run.error = None
        run.records = len(wanted)
        run.finished_at = utcnow()
        metadata = {
            "raw_payload_id": raw.id,
            "payload_sha256": entry["payload_sha256"],
            "file_sha256": entry["file_sha256"],
            "url": entry["url"],
            "mdtm": entry.get("mdtm"),
            "announce_date": announce.isoformat(),
            "rows": len(wanted),
            "pending_available": available is None,
            **issue_counts(parsed),
            **{k: counts[k] for k in OUTCOMES},
        }
        run.metadata_json = metadata
        db.commit()
        return {
            **metadata,
            **{k: counts[k] for k in ("inserted", "updated", "removed", "unchanged")},
        }


def rematch_rows(
    db: Session,
    names: pg.NameMap,
    first_year: int | None = None,
    last_year: int | None = None,
) -> int:
    """The map's companies again on the written rows, and each issue's counts of
    them in its run; how many rows changed."""

    instruments = pg.Instruments(db)
    query = select(TrademarkRegistration)
    if first_year:
        query = query.where(
            TrademarkRegistration.announce_date >= date(first_year, 1, 1)
        )
    if last_year:
        query = query.where(
            TrademarkRegistration.announce_date <= date(last_year, 12, 31)
        )
    changed = 0
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    for row in db.scalars(query.execution_options(yield_per=5000)):
        values, outcome = match_values(
            names, instruments, row.owner_name_zh, row.announce_date
        )
        changed += _set(row, values)
        counts[pg.label_of(row.volume, row.issue)][outcome] += 1
    for label, found in counts.items():
        run = _issue_run(db, label)
        if run is not None:
            run.metadata_json = {
                **(run.metadata_json or {}),
                **{k: found[k] for k in ROW_OUTCOMES},
            }
    db.commit()
    return changed


def apply(
    db: Session,
    directory: Path,
    *,
    name_map: Path | None = None,
    first_year: int | None = None,
    last_year: int | None = None,
    rematch: bool = False,
) -> dict[str, Any]:
    """Write the manifest's issues into ``trademark_registrations`` (0 requests)."""

    if not inspect(db.get_bind()).has_table(TrademarkRegistration.__tablename__):
        raise Refused("trademark_registrations is missing: run init-db first")
    map_path = name_map or pg.default_dir() / pg.NAME_MAP
    if not map_path.exists():
        raise Refused(f"{map_path} is missing: run patent-gazette name-map first")
    names = pg.NameMap.load(map_path)
    issues = {
        label: entry
        for label, entry in sorted(pg.read_manifest(directory)["issues"].items())
        if (first_year or 0) <= year_of(label) <= (last_year or 9999)
    }
    writer = _Writer(db, names)
    started = time.monotonic()
    totals: Counter[str] = Counter()
    years: dict[int, Counter[str]] = defaultdict(Counter)
    failed: dict[str, str] = {}
    pending: list[str] = []
    for label, entry in issues.items():
        run = _issue_run(db, label)
        metadata = (run.metadata_json or {}) if run else {}
        if run is not None and run.status == "success":
            if metadata.get("payload_sha256") != entry["payload_sha256"]:
                failed[label] = "the written issue's capture is not the manifest's"
                continue
            if not metadata.get("pending_available"):
                totals["done_before"] += 1
                continue
        try:
            counts = writer.write(label, entry)
        except GazetteError as exc:
            db.rollback()
            failed[label] = str(exc)[:300]
            run = _issue_run(db, label) or _new_run(db, label)
            if run.status != "success":
                run.status, run.error = "failed", str(exc)[:300]
                run.finished_at = utcnow()
            db.commit()
            continue
        if counts["pending_available"]:
            pending.append(label)
        for key in ("inserted", "updated", "removed", "unchanged"):
            totals[key] += counts[key]
        years[year_of(label)]["issues"] += 1
        for key in ("cases", "taiwan_cases", "rows", *OUTCOMES):
            years[year_of(label)][key] += counts[key]
    if rematch:
        totals["rematched"] = rematch_rows(db, names, first_year, last_year)
    return {
        "status": "partial" if failed else "success",
        "requests": 0,
        "issues": len(issues),
        **{
            key: totals[key]
            for key in ("done_before", "inserted", "updated", "removed", "unchanged")
        },
        **({"rematched": totals["rematched"]} if rematch else {}),
        "changed": totals["inserted"] + totals["updated"] + totals["removed"],
        "years": {str(y): dict(c) for y, c in sorted(years.items())},
        "pending_available": pending[:MAX_LISTED],
        # Every issue has some: none means the addresses did not read.
        "no_taiwan_cases": [x for x, e in issues.items() if not e["taiwan_cases"]][
            :MAX_LISTED
        ],
        "failed": dict(list(failed.items())[:MAX_LISTED]),
        "failed_count": len(failed),
        "duration_seconds": round(time.monotonic() - started, 1),
    }


# --- commands ------------------------------------------------------------------------


def run_fetch(
    directory: str | None, *, db_path: Path | None = None, **options: Any
) -> dict[str, Any]:
    """``worker.cli trademark-gazette fetch``: refused off the research DB."""

    refused = research_refusal(db_path)
    if refused is not None:
        return {"status": "refused", "error": refused}
    try:
        return fetch(Path(directory) if directory else default_dir(), **options)
    except Refused as exc:
        return {"status": "refused", "error": str(exc)}


def run_apply(
    directory: str | None,
    *,
    name_map: str | None = None,
    db_path: Path | None = None,
    **options: Any,
) -> dict[str, Any]:
    """``worker.cli trademark-gazette apply``: refused off the research DB."""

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
                **options,
            )
        except Refused as exc:
            db.rollback()
            return {"status": "refused", "error": str(exc)}
