"""智慧局專利公告公報 into the research DB (Issue #1522).

The XML is made up in the shape of ``patent.xml`` (DTD A103.1.0) as read on
2026-12-12 (#1522 回報 7631754471): no name, number or count of the source is
in this file.  The expected values are counted by hand from ``issue_xml``.
"""

from __future__ import annotations

import gzip
import hashlib
import io
import json
import ssl
import zipfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import (
    IngestionRun,
    Instrument,
    MarketBar,
    PatentGrant,
    RawPayload,
    XbrlInvestee,
    XbrlMainlandInvestee,
)
from worker import patent_gazette as pg
from worker import sources

# Taipei 2026-12-12 11:00: outside the quiet times.
MORNING = datetime(2026, 12, 12, 3, 0, tzinfo=timezone.utc)
TAIPEI = timezone(timedelta(hours=8))
OLD = "043016"  # 卷 43 期 16: /ftp/ layout
NEW = "050016"  # 卷 50 期 16: the 民國 year layout


# --- the fixtures ------------------------------------------------------------------


def applicant(seq: int, zh: str, en: str, country: str, first: str = "") -> str:
    return f"""
          <applicant sequence="{seq}" app-type="applicant">
            <addressbook>
              <chinese-name name-type=""><last-name>{zh}</last-name><first-name>{first}</first-name></chinese-name>
              <english-name name-type=""><last-name>{en}</last-name><middle-name /><first-name /></english-name>
              <address></address>
              <english-country>{country}</english-country>
            </addressbook>
          </applicant>"""


def grant(
    cert: str,
    kind: str,
    applicants: str,
    *,
    volume: int = 43,
    issue: int = 16,
    published: str = "105/06/01",
    appl_date: str = "104/01/05",
    ipc: str | None = "H01L21/00",
    refs: int | None = None,
    orefs: int | None = None,
    appl: str | None = None,
    extra: str = "",
) -> str:
    appl = f"1{cert[1:]}" if appl is None else appl
    ipc_xml = (
        f'<classification-ipc><main-classification edition="x">{ipc}</main-classification>'
        "</classification-ipc>"
        if ipc
        else ""
    )
    refs_xml = (
        "<refs>"
        + "".join(
            f"<ref><country>US</country><doc-number>{n}</doc-number><kind></kind></ref>"
            for n in range(refs)
        )
        + "</refs>"
        if refs is not None
        else ""
    )
    orefs_xml = (
        "<orefs>" + "<oref>a paper</oref>" * orefs + "</orefs>"
        if orefs is not None
        else ""
    )
    return f"""
  <tw-patent-grant dtd-version="A103.1.0">
    <tw-bibliographic-data-grant>
      <volno>{volume}</volno>
      <isuno>{issue}</isuno>
      <kindcode>{kind}</kindcode>
      <publication-reference><document-id><doc-number>{cert}</doc-number><kind /><date>{published}</date></document-id></publication-reference>
      <certificate-number><document-id><doc-number>{cert}</doc-number><kind /><date /></document-id></certificate-number>
      <application-reference appl-type="invention"><document-id><doc-number>{appl}</doc-number><kind /><date>{appl_date}</date></document-id></application-reference>
      {ipc_xml}
      <parties><applicants>{applicants}
      </applicants></parties>
      {refs_xml}{orefs_xml}{extra}
    </tw-bibliographic-data-grant>
    <claims><claim>一種裝置。</claim></claims>
  </tw-patent-grant>"""


def issue_xml(grants: list[str], total: int | None = None) -> bytes:
    count = len(grants) if total is None else total
    return (
        '﻿<?xml version="1.0" encoding="utf-8"?>\n'
        '<!DOCTYPE tw-patent-grants SYSTEM "patent.dtd">\n'
        f'<tw-patent-grants total-count="{count}">{"".join(grants)}\n</tw-patent-grants>\n'
    ).encode("utf-8")


# Four grants: two applicants (Taiwan and US) with 2 refs and 1 oref; a Japanese
# applicant only (not kept); a design with no IPC, no citations and a blank
# application date; a former company name and a person.
ISSUE = issue_xml(
    [
        grant(
            "I500001",
            "B",
            applicant(1, "甲乙科技股份有限公司", "JIAYI TECH", "TW")
            + applicant(2, "外國公司", "FOREIGN CORP", "US"),
            refs=2,
            orefs=1,
        ),
        grant("M500002", "U", applicant(1, "日本會社", "NIHON KK", "JP")),
        grant(
            "D500003",
            "S",
            applicant(1, "丙丁子公司股份有限公司", "BINGDING", "TW"),
            ipc=None,
            appl_date="",
        ),
        grant(
            "I500004",
            "B",
            applicant(1, "戊己精密工業股份有限公司", "WUJI", "TW")
            + applicant(2, "王", "WANG, XIAOMING", "TW", first="小明"),
            refs=0,
        ),
    ]
)


class FakeClient:
    """The host: files by path, the size each states, the reply of a transfer."""

    def __init__(self, files: dict[str, bytes], listings=None) -> None:
        self.files = dict(files)
        self.sizes = {path: len(body) for path, body in files.items()}
        self.replies: dict[str, str] = {}
        self.short: dict[str, int] = {}
        self.listings = listings or {}
        self.calls: list[str] = []
        self.fail: set[str] = set()
        self.retr_raise: dict[str, Exception] = {}
        self.closed = 0

    def connect(self) -> str:
        self.calls.append("CONNECT")
        return "220 welcome"

    def names(self, path: str) -> list[str]:
        self.calls.append(f"LIST {path}")
        listing = self.listings[path]
        if isinstance(listing, Exception):
            raise listing
        return listing

    def size(self, path: str) -> int:
        self.calls.append(f"SIZE {path}")
        if path in self.fail:
            raise OSError("connection reset")
        return self.sizes[path]

    def mdtm(self, path: str) -> str | None:
        self.calls.append(f"MDTM {path}")
        return "20160602010203"

    def retrieve(self, path, target: Path, limit, deadline) -> pg.Retrieved:
        self.calls.append(f"RETR {path}")
        if path in self.retr_raise:
            raise self.retr_raise[path]
        body = self.files[path][: self.short.get(path, len(self.files[path]))]
        target.write_bytes(body)
        return pg.Retrieved(len(body), self.replies.get(path, "226 Transfer complete"))

    def close(self) -> None:
        self.closed += 1


class Clock:
    def __init__(self, start: datetime = MORNING) -> None:
        self.moment = start
        self.slept: list[float] = []
        self.tick = 0.0

    def now(self) -> datetime:
        return self.moment

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.moment += timedelta(seconds=seconds)
        self.tick += seconds

    def monotonic(self) -> float:
        return self.tick


def run_fetch(directory: Path, client: FakeClient, clock: Clock | None = None, **kw):
    clock = clock or Clock()
    return pg.fetch(
        directory,
        client=client,
        now=clock.now,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
        free_bytes=lambda _p: 50 * 1024**3,
        **kw,
    )


@pytest.fixture
def raw_dir(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    return tmp_path / "raw"


@pytest.fixture
def factory(tmp_path, raw_dir):
    engine = create_engine(f"sqlite:///{tmp_path / 'research.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    maker = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    yield maker
    engine.dispose()


def instrument(db, symbol: str, status: str = "active", exchange: str = "TWSE"):
    row = Instrument(
        market="TW",
        exchange=exchange,
        symbol=symbol,
        name=symbol,
        instrument_type="stock",
        status=status,
    )
    db.add(row)
    db.flush()
    return row


def bars(db, row: Instrument, days: list[date]) -> None:
    for day in days:
        db.add(
            MarketBar(
                instrument_id=row.id,
                trading_date=day,
                open=10,
                high=10,
                low=10,
                close=10,
                adj_close=10,
                volume=1,
                source="twse",
            )
        )
    db.flush()


# --- the file ----------------------------------------------------------------------


def test_parse_issue_by_hand():
    parsed = pg.parse_issue(ISSUE)
    assert parsed.total_count == 4
    first, japanese, design, last = parsed.grants
    assert (first.volume, first.issue, first.kind) == (43, 16, "B")
    assert first.announce_date == date(2016, 6, 1)
    assert first.application_number == "1500001"
    assert first.application_date == date(2015, 1, 5)
    assert first.ipc_main == "H01L21/00"
    assert (first.patent_citations, first.other_citations) == (2, 1)
    assert [(a.seq, a.name_zh, a.country) for a in first.applicants] == [
        (1, "甲乙科技股份有限公司", "TW"),
        (2, "外國公司", "US"),
    ]
    assert first.has_taiwan and not japanese.has_taiwan
    # A design: no IPC, no citation lists (NULL, never 0), no application date.
    assert design.ipc_main is None
    assert (design.patent_citations, design.other_citations) == (None, None)
    assert design.application_date is None
    # An empty <refs/> is 0; no <orefs> is NULL.
    assert (last.patent_citations, last.other_citations) == (0, None)
    assert last.applicants[1].name_zh == "王小明"
    assert last.applicants[1].name_en == "WANG, XIAOMING"
    assert pg.check_issue(parsed, 43, 16) == date(2016, 6, 1)


def test_rows_keep_every_applicant_of_taiwan_grants_only():
    parsed = pg.parse_issue(ISSUE)
    rows = pg.rows_of(parsed, date(2016, 6, 1))
    # 2 + 1 + 2 applicants of the three grants with a Taiwan applicant.
    assert sorted(rows) == [
        ("D500003", 1),
        ("I500001", 1),
        ("I500001", 2),
        ("I500004", 1),
        ("I500004", 2),
    ]
    assert rows[("I500001", 2)]["applicant_country"] == "US"
    assert rows[("I500001", 2)]["applicant_count"] == 2


@pytest.mark.parametrize(
    "text, expected",
    [
        ("105/06/01", date(2016, 6, 1)),
        ("96/12/13", date(2007, 12, 13)),
        ("1050601", date(2016, 6, 1)),
        ("20061213", date(2006, 12, 13)),
        ("", None),
        ("105/02/30", None),
        ("someday", None),
    ],
)
def test_parse_date(text, expected):
    assert pg.parse_date(text) == expected


def test_a_file_cut_short_or_with_a_wrong_count_does_not_read():
    with pytest.raises(pg.GazetteError, match="XML"):
        pg.parse_issue(ISSUE[: len(ISSUE) // 2])
    with pytest.raises(pg.GazetteError, match="total-count 5 but 1"):
        pg.parse_issue(issue_xml([grant("I1", "B", "")], total=5))
    entity = b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x "y">]><a/>'
    with pytest.raises(pg.GazetteError, match="entity"):
        pg.parse_issue(entity)


def test_a_grant_of_another_issue_or_twice_is_refused():
    other = pg.parse_issue(issue_xml([grant("I1", "B", "", issue=17)]))
    with pytest.raises(pg.GazetteError, match="期 17"):
        pg.check_issue(other, 43, 16)
    twice = pg.parse_issue(
        issue_xml([grant("I1", "B", ""), grant("I1", "B", "", ipc="H01L23/00")])
    )
    with pytest.raises(pg.GazetteError, match="I1 twice"):
        pg.check_issue(twice, 43, 16)
    # The application date and an English name may differ (see below); a
    # Chinese name, a country, one more applicant or another kind may not,
    # with the same application date or another.
    one = applicant(1, "甲", "A", "TW")
    for two in (
        applicant(1, "乙", "A", "TW"),
        applicant(1, "甲", "A", "JP"),
        one + applicant(2, "乙", "B", "US"),
    ):
        for filed in ("104/01/05", "104/01/06"):
            named = pg.parse_issue(
                issue_xml(
                    [
                        grant("D1", "S1", one, appl="1U01"),
                        grant("D1", "S1", two, appl="1U02", appl_date=filed),
                    ]
                )
            )
            with pytest.raises(pg.GazetteError, match="D1 twice"):
                pg.check_issue(named, 43, 16)
    kinds = pg.parse_issue(
        issue_xml(
            [grant("D1", "S1", "", appl="1U01"), grant("D1", "S2", "", appl="1U02")]
        )
    )
    with pytest.raises(pg.GazetteError, match="D1 twice"):
        pg.check_issue(kinds, 43, 16)


def test_applications_of_one_certificate_filed_on_other_days_are_one_grant():
    # 卷 40 第 17 期: one design certificate with 10 records, applications
    # U02～U11 filed on four days, eight writing the applicant's English name
    # another way; 第 9、14、24 期 alike with the date alone. Refused before.
    def design(appl: str, filed: str, en: str) -> str:
        return grant(
            "D500001",
            "S1",
            applicant(1, "甲乙科技股份有限公司", en, "TW"),
            ipc=None,
            appl=appl,
            appl_date=filed,
            extra=drawing(appl, 602),
        )

    parsed = pg.parse_issue(
        issue_xml(
            [
                design("100300001U02", "101/04/20", "JIAYI TECH"),
                design("100300001U03", "101/04/20", "JIAYI TECH"),
                design("100300001U04", "101/02/15", "JIAYI TECH CO."),
                design("100300001U05", "101/02/29", "JIAYI TECH"),
            ]
        )
    )
    assert pg.check_issue(parsed, 43, 16) == date(2016, 6, 1)
    [kept] = parsed.grants
    assert (kept.application_number, kept.application_date) == (
        "100300001U02",
        date(2012, 4, 20),
    )
    assert parsed.problems == [
        "D500001 again with application 100300001U03; kept 100300001U02",
        "D500001 again with application 100300001U04; kept 100300001U02;"
        " differs in application date, applicant English name",
        "D500001 again with application 100300001U05; kept 100300001U02;"
        " differs in application date",
    ]
    assert (
        parsed.duplicates,
        parsed.duplicates_other_content,
        parsed.duplicates_fields_differ,
    ) == (3, 0, 2)
    rows = pg.rows_of(parsed, date(2016, 6, 1))
    assert list(rows) == [("D500001", 1)]
    assert rows[("D500001", 1)]["application_date"] == date(2012, 4, 20)
    assert rows[("D500001", 1)]["applicant_name_en"] == "JIAYI TECH"


def drawing(appl: str, width: int) -> str:
    return f'<drawings><img file="{appl}/001.jpg" wi="{width}" he="615" /></drawings>'


def test_records_of_one_certificate_that_differ_in_the_application_are_one_grant():
    # 卷 40 第 1 期 has one design twice: application numbers ending U01 and
    # U02, every parsed field the same, the drawings (filed under each
    # application number) of other sizes. Before, the whole issue was refused.
    tw = applicant(1, "甲乙科技股份有限公司", "JIAYI TECH", "TW")

    def design(appl: str | None, width: int) -> str:
        return grant(
            "D500001",
            "S1",
            tw,
            ipc=None,
            appl=appl or "",
            extra=drawing(appl or "", width),
        )

    parsed = pg.parse_issue(
        issue_xml(
            [
                design("101300001U01", 602),
                design("101300001U02", 615),
                design("101300001U03", 602),
                grant("I500002", "B", tw, appl=""),
                grant("I500002", "B", tw),
            ]
        )
    )
    assert pg.check_issue(parsed, 43, 16) == date(2016, 6, 1)
    assert [(g.certificate_number, g.application_number) for g in parsed.grants] == [
        ("D500001", "101300001U01"),
        ("I500002", "1500002"),
    ]
    assert parsed.problems == [
        "D500001 again with application 101300001U02; kept 101300001U01;"
        " other content differs",
        "D500001 again with application 101300001U03; kept 101300001U01",
        # The one with an application number is kept over the one without.
        "I500002 again with application None; kept 1500002",
    ]
    assert (parsed.duplicates, parsed.duplicates_other_content) == (3, 1)
    rows = pg.rows_of(parsed, date(2016, 6, 1))
    assert sorted(rows) == [("D500001", 1), ("I500002", 1)]
    assert rows[("D500001", 1)]["application_number"] == "101300001U01"


def test_records_of_one_certificate_with_applicants_in_another_order_fail():
    one = applicant(1, "甲乙科技股份有限公司", "JIAYI TECH", "TW")
    two = applicant(2, "外國公司", "FOREIGN CORP", "US")
    swapped = applicant(1, "外國公司", "FOREIGN CORP", "US") + applicant(
        2, "甲乙科技股份有限公司", "JIAYI TECH", "TW"
    )
    parsed = pg.parse_issue(
        issue_xml(
            [
                grant("D1", "S1", one + two, appl="1U01"),
                grant("D1", "S1", swapped, appl="1U02"),
            ]
        )
    )
    with pytest.raises(pg.GazetteError, match="D1 twice"):
        pg.check_issue(parsed, 43, 16)


def test_paths_of_the_two_layouts():
    assert pg.file_path(43, 16) == "/ftp/PatentIsuRegSpecXMLB_043016/patent.xml"
    assert pg.file_path(44, 36) == "/ftp/PatentIsuRegSpecXMLB_044036/patent.xml"
    assert (
        pg.file_path(45, 1)
        == "/PatentIsuRegSpecXMLB/107/PatentIsuRegSpecXMLB_045001/patent.xml"
    )
    # /ftp/ is not listed: its volumes have 36 issues each.
    assert pg.listing_dirs(43, 46) == [
        ("107", "/PatentIsuRegSpecXMLB/107"),
        ("108", "/PatentIsuRegSpecXMLB/108"),
    ]
    assert pg.listing_dirs(50, 50) == [("112", "/PatentIsuRegSpecXMLB/112")]
    old = pg.old_layout_issues(43, 46)
    assert len(old) == 72 and old[0] == "043001" and old[-1] == "044036"
    assert pg.old_layout_issues(45, 50) == []
    first = pg.old_layout_issues(40, 41)
    assert len(first) == 72 and first[-1] == "041036"
    assert pg.volume_of_year(2013) == 40
    assert pg.issues_listed(
        [
            "/ftp/PatentIsuRegSpecXMLB_040001",
            "PatentIsuRegSpecXMLB_050036",
            "gtxt",
            "x_1",
        ]
    ) == ["040001", "050036"]


def test_the_capture_keeps_the_file_byte_for_byte():
    wrapped = pg.wrap_file("ftps://h/p", ISSUE)
    content = json.dumps(wrapped, ensure_ascii=False).encode("utf-8")
    assert pg.unwrap_file(content) == ISSUE
    with pytest.raises(pg.GazetteError):
        pg.wrap_file("ftps://h/p", b"\xff\xfe")


# --- TLS ---------------------------------------------------------------------------

RECORDED_SHA256 = (
    "6E:63:06:8C:8A:6B:42:2E:FF:A1:59:E9:83:A1:A6:82:"
    "44:38:48:EF:83:86:FE:E4:50:4A:AC:56:08:99:82:41"
)


def test_the_root_file_is_the_recorded_certificate():
    path = sources.HOST_CA_FILES["ftp.tipo.gov.tw"]
    text = path.read_text(encoding="ascii")
    pem = text[text.index("-----BEGIN CERTIFICATE-----") :]
    assert pem.count("BEGIN CERTIFICATE") == 1
    digest = hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest().upper()
    assert ":".join(digest[i : i + 2] for i in range(0, 64, 2)) == RECORDED_SHA256
    # The header records the same value and where the file came from.
    assert RECORDED_SHA256 in text
    assert "https://sslserver.twca.com.tw/cacert/cyber_rootg3_2026.crt" in text


def _subjects(context: ssl.SSLContext) -> set[str]:
    return {
        dict(part[0] for part in cert["subject"]).get("commonName", "")
        for cert in context.get_ca_certs()
    }


def test_only_the_ftp_host_trusts_the_twca_root():
    context = sources.host_ca_context("ftp.tipo.gov.tw")
    assert context is not None
    assert "TWCA CYBER Root CA G3" in _subjects(context)
    assert context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname
    assert context.verify_flags & ssl.VERIFY_X509_PARTIAL_CHAIN
    assert sources.official_tls_verify("ftps://ftp.tipo.gov.tw/x") is not True
    for url in (
        "https://cloud.tipo.gov.tw/S220/opdata",
        "https://openapi.twse.com.tw/v1/x",
        "https://mopsov.twse.com.tw/x",
    ):
        verify = sources.official_tls_verify(url)
        assert verify is True or "TWCA CYBER Root CA G3" not in _subjects(verify)
    assert sources.host_ca_context("cloud.tipo.gov.tw") is None


# --- fetch -------------------------------------------------------------------------


def test_fetch_stores_a_whole_file_even_with_426_and_asks_nothing_again(
    tmp_path, raw_dir
):
    path = pg.file_path(43, 16)
    client = FakeClient({path: ISSUE})
    client.replies[path] = "426 Connection closed; transfer aborted."
    result = run_fetch(tmp_path / "dir", client, issues=[OLD])
    assert result["status"] == "success", result
    assert result["downloaded"] == [OLD]
    assert result["requests"] == 4  # CONNECT, SIZE, MDTM, RETR
    entry = pg.read_manifest(tmp_path / "dir")["issues"][OLD]
    assert entry["reply"].startswith("426")
    assert entry["size"] == len(ISSUE)
    assert entry["file_sha256"] == hashlib.sha256(ISSUE).hexdigest()
    assert entry["grants"] == 4 and entry["taiwan_grants"] == 3
    assert entry["announce_date"] == "2016-06-01"
    stored = Path(entry["payload_path"])
    assert not stored.exists() and stored.with_name(stored.name + ".gz").exists()
    assert pg.read_capture(entry["payload_path"], entry["payload_sha256"]) == ISSUE
    log = [
        json.loads(line)
        for line in (tmp_path / "dir" / pg.REQUEST_LOG).read_text().splitlines()
    ]
    assert [r["command"] for r in log] == ["CONNECT", "SIZE", "MDTM", "RETR"]
    assert log[-1]["reply"].startswith("426") and log[-1]["bytes"] == len(ISSUE)
    again = run_fetch(tmp_path / "dir", FakeClient({}), issues=[OLD])
    assert (again["requests"], again["kept"], again["downloaded"]) == (0, 1, [])


def test_fetch_counts_a_short_file_as_a_failure_and_stores_nothing(tmp_path, raw_dir):
    path = pg.file_path(43, 16)
    client = FakeClient({path: ISSUE})
    client.short[path] = len(ISSUE) - 10
    result = run_fetch(tmp_path / "dir", client, issues=[OLD])
    assert result["status"] == "partial"
    assert OLD in result["failed"] and "SIZE" in result["failed"][OLD]
    assert pg.read_manifest(tmp_path / "dir")["issues"] == {}
    assert not (raw_dir / pg.RAW_SOURCE).exists()
    assert not (tmp_path / "dir" / pg.PARTIAL).exists()
    # The next run asks it again.
    client.short.clear()
    assert run_fetch(tmp_path / "dir", client, issues=[OLD])["downloaded"] == [OLD]


def test_fetch_lists_the_directories_then_each_issue(tmp_path, raw_dir):
    new_issue = issue_xml(
        [
            grant(
                "I600001",
                "B",
                applicant(1, "甲", "A", "TW"),
                volume=50,
                published="112/06/01",
            )
        ]
    )
    old_issues = {
        pg.file_path(v, n): issue_xml(
            [
                grant(
                    f"I5{v}{n:02d}",
                    "B",
                    applicant(1, "甲", "A", "TW"),
                    volume=v,
                    issue=n,
                )
            ]
        )
        for v in (43, 44)
        for n in range(1, 37)
    }
    client = FakeClient(
        {**old_issues, pg.file_path(50, 16): new_issue},
        listings={f"/PatentIsuRegSpecXMLB/{r}": [] for r in range(107, 116)},
    )
    client.listings["/PatentIsuRegSpecXMLB/112"] = [
        "PatentIsuRegSpecXMLB_050016",
        "other",
    ]
    result = run_fetch(tmp_path / "dir", client, first_year=2016, last_year=2023)
    # 107～111 list nothing: past years have issues, so each is a failure.
    assert result["status"] == "partial", result
    assert result["failed"] == {
        f"listing {r}": f"/PatentIsuRegSpecXMLB/{r} lists no issue"
        for r in range(107, 112)
    }
    assert [result["listed"][str(r)] for r in range(107, 113)] == [0] * 5 + [1]
    # 2016 and 2017 (卷 43, 44) are the /ftp/ layout: 36 issues each, counted
    # and not listed.
    assert not any(c.startswith("LIST /ftp") for c in client.calls)
    assert result["enumerated"] == 72
    old = [f"0{v}0{n:02d}" for v in (43, 44) for n in range(1, 37)]
    assert result["downloaded"] == old + [NEW]
    assert result["listed"]["112"] == 1
    assert pg.read_manifest(tmp_path / "dir")["issues"][NEW]["path"].startswith(
        "/PatentIsuRegSpecXMLB/112/"
    )
    # The years that listed nothing are not stored: a second run lists them
    # again, and the newest; nothing else is fetched.
    assert sorted(pg.read_manifest(tmp_path / "dir")["listings"]) == ["112"]
    client.calls.clear()
    again = run_fetch(tmp_path / "dir", client, first_year=2016, last_year=2023)
    assert again["downloaded"] == [] and again["kept"] == 73
    assert client.calls == ["CONNECT"] + [
        f"LIST /PatentIsuRegSpecXMLB/{r}" for r in range(107, 113)
    ]
    # Once they list their issues, only the newest is listed again.
    for r in range(107, 112):
        client.listings[f"/PatentIsuRegSpecXMLB/{r}"] = []
    client.listings["/PatentIsuRegSpecXMLB/111"] = ["PatentIsuRegSpecXMLB_049001"]
    client.files[pg.file_path(49, 1)] = issue_xml(
        [grant("I549001", "B", applicant(1, "甲", "A", "TW"), volume=49, issue=1)]
    )
    client.sizes[pg.file_path(49, 1)] = len(client.files[pg.file_path(49, 1)])
    third = run_fetch(tmp_path / "dir", client, first_year=2022, last_year=2023)
    assert third["status"] == "success", third
    assert third["downloaded"] == ["049001"]
    client.calls.clear()
    run_fetch(tmp_path / "dir", client, first_year=2022, last_year=2023)
    assert client.calls == ["CONNECT", "LIST /PatentIsuRegSpecXMLB/112"]


# The host's LIST of /PatentIsuRegSpecXMLB/107 (directories) and 112 (links),
# 2026-12-12; made up past the first lines.
LIST_107 = [
    "drwxrwxrwx 1503 pi       tipo        49152 Jan 19  2021 PatentIsuRegSpecXMLB_045001",
    "drwxrwxrwx 1622 pi       tipo        53248 Jan 19  2021 PatentIsuRegSpecXMLB_045002",
    "drwxr-xr-x    2 pi       tipo         4096 Jan 19  2021 .",
    "drwxr-xr-x    3 pi       tipo         4096 Jan 19  2021 ..",
]
LIST_112 = [
    "total 2",
    "lrwxrwxrwx   1 pi       tipo       122880 Jun  9  2026 PatentIsuRegSpecXMLB_050001"
    " -> /data/x/PatentIsuRegSpecXMLB_050001",
    "lrwxrwxrwx   1 pi       tipo       110592 Jun  9 14:11 PatentIsuRegSpecXMLB_050002",
    "-rw-r--r--   1 pi       tipo          512 Jun  9  2026 readme.txt",
]


def test_a_list_reads_directories_links_and_files():
    assert pg.names_of_listing(LIST_107) == [
        "PatentIsuRegSpecXMLB_045001",
        "PatentIsuRegSpecXMLB_045002",
    ]
    # A link is the name before " -> ", not its target.
    assert pg.names_of_listing(LIST_112) == [
        "PatentIsuRegSpecXMLB_050001",
        "PatentIsuRegSpecXMLB_050002",
        "readme.txt",
    ]
    assert pg.issues_listed(pg.names_of_listing(LIST_112)) == ["050001", "050002"]
    with pytest.raises(pg.GazetteError, match="LIST line not read"):
        pg.names_of_listing(LIST_107 + ["PatentIsuRegSpecXMLB_045003"])


def test_the_client_lists_with_list_not_nlst():
    class Ftp:
        def __init__(self):
            self.sent: list[str] = []

        def retrlines(self, command, callback):
            self.sent.append(command)
            for line in LIST_107:
                callback(line)
            return "226 Transfer complete."

        def nlst(self, path):
            raise AssertionError("NLST answers nothing for directories")

    client = pg.FtpsClient()
    client.ftp = Ftp()
    assert pg.issues_listed(client.names("/PatentIsuRegSpecXMLB/107")) == [
        "045001",
        "045002",
    ]
    assert client.ftp.sent == ["LIST /PatentIsuRegSpecXMLB/107"]


def test_a_past_year_stored_with_no_issue_is_listed_again(tmp_path, raw_dir):
    # The NLST of the run before stored 107 as listed with no issue.
    directory = tmp_path / "dir"
    directory.mkdir()
    pg.write_manifest(
        directory,
        {
            "issues": {},
            "listings": {
                "107": {"at": "2026-12-12T08:34:10+00:00", "issues": []},
                "108": {"at": "2026-12-12T08:34:17+00:00", "issues": ["046001"]},
            },
        },
    )
    body = issue_xml(
        [grant("I545001", "B", applicant(1, "甲", "A", "TW"), volume=45, issue=1)]
    )
    other = issue_xml(
        [grant("I546001", "B", applicant(1, "甲", "A", "TW"), volume=46, issue=1)]
    )
    client = FakeClient(
        {pg.file_path(45, 1): body, pg.file_path(46, 1): other},
        listings={
            "/PatentIsuRegSpecXMLB/107": ["PatentIsuRegSpecXMLB_045001"],
            "/PatentIsuRegSpecXMLB/108": ["PatentIsuRegSpecXMLB_046001"],
        },
    )
    result = run_fetch(directory, client, first_year=2018, last_year=2019)
    assert result["status"] == "success", result
    assert result["downloaded"] == ["045001", "046001"]
    # 107 (stored empty) and 108 (the newest) are listed.
    assert [c for c in client.calls if c.startswith("LIST")] == [
        "LIST /PatentIsuRegSpecXMLB/107",
        "LIST /PatentIsuRegSpecXMLB/108",
    ]
    assert pg.read_manifest(directory)["listings"]["107"]["issues"] == ["045001"]


def test_a_list_not_read_fails_that_year_and_the_others_go_on(tmp_path, raw_dir):
    body = issue_xml(
        [grant("I546001", "B", applicant(1, "甲", "A", "TW"), volume=46, issue=1)]
    )
    client = FakeClient(
        {pg.file_path(46, 1): body},
        listings={
            "/PatentIsuRegSpecXMLB/107": pg.GazetteError("a LIST line not read: 'x'"),
            "/PatentIsuRegSpecXMLB/108": ["PatentIsuRegSpecXMLB_046001"],
        },
    )
    result = run_fetch(tmp_path / "dir", client, first_year=2018, last_year=2019)
    assert result["status"] == "partial"
    assert "LIST line not read" in result["failed"]["listing 107"]
    assert result["downloaded"] == ["046001"]
    assert "107" not in pg.read_manifest(tmp_path / "dir")["listings"]


def test_a_rerun_of_the_ftp_layout_alone_sends_nothing(tmp_path, raw_dir):
    client = FakeClient(
        {
            pg.file_path(40, n): issue_xml(
                [
                    grant(
                        f"I540{n:02d}",
                        "B",
                        applicant(1, "甲", "A", "TW"),
                        volume=40,
                        issue=n,
                    )
                ]
            )
            for n in range(1, 37)
        }
    )
    first = run_fetch(tmp_path / "dir", client, first_year=2013, last_year=2013)
    assert first["status"] == "success" and first["enumerated"] == 36
    client.calls.clear()
    again = run_fetch(tmp_path / "dir", client, first_year=2013, last_year=2013)
    assert again["requests"] == 0 and again["kept"] == 36 and client.calls == []


def test_an_issue_counted_but_missing_is_asked_again_on_each_rerun(tmp_path, raw_dir):
    # Five missing issues of 卷 40: the first run goes past them (stored issues
    # between them reset the count); a rerun asks only them, five in a row,
    # and stops: the issues after them, not yet stored, are not reached.
    files = {
        pg.file_path(40, n): issue_xml(
            [
                grant(
                    f"I540{n:02d}",
                    "B",
                    applicant(1, "甲", "A", "TW"),
                    volume=40,
                    issue=n,
                )
            ]
        )
        for n in range(1, 37)
    }
    for n in (2, 4, 6, 8, 10):
        del files[pg.file_path(40, n)]
    client = FakeClient(files)
    first = run_fetch(tmp_path / "dir", client, first_year=2013, last_year=2013)
    assert first["aborted"] is None and len(first["downloaded"]) == 31
    manifest = pg.read_manifest(tmp_path / "dir")
    del manifest["issues"]["040036"]  # not yet stored, as after an interruption
    pg.write_manifest(tmp_path / "dir", manifest)
    again = run_fetch(tmp_path / "dir", client, first_year=2013, last_year=2013)
    assert again["aborted"] == "5 failed requests in a row"
    assert "040036" not in again["downloaded"]


def test_fetch_waits_out_the_quiet_times_and_paces_requests(tmp_path, raw_dir):
    # Taipei 21:10: the download would run into 21:15, so it waits to 23:30.
    clock = Clock(datetime(2026, 12, 12, 13, 10, tzinfo=timezone.utc))
    path = pg.file_path(43, 16)
    result = run_fetch(tmp_path / "dir", FakeClient({path: ISSUE}), clock, issues=[OLD])
    assert result["status"] == "success"
    log = [
        json.loads(line)
        for line in (tmp_path / "dir" / pg.REQUEST_LOG).read_text().splitlines()
    ]
    retr = datetime.fromisoformat(log[-1]["at"]).astimezone(TAIPEI)
    assert (retr.hour, retr.minute) >= (23, 30)
    assert result["waited_seconds"] > 2 * 3600
    # Requests after the first are 3.5 s apart at least.
    times = [datetime.fromisoformat(r["at"]) for r in log]
    assert all(b - a >= timedelta(seconds=3.5) for a, b in zip(times, times[1:]))


def test_a_long_wait_closes_the_connection_and_connects_after_it(tmp_path, raw_dir):
    # Taipei 11:45: the download would run into 11:50-12:10. The host drops an
    # idle connection (421), so it closes before the wait and connects after.
    clock = Clock(datetime(2026, 12, 12, 3, 45, tzinfo=timezone.utc))
    path = pg.file_path(43, 16)
    client = FakeClient({path: ISSUE})
    closed: list[int] = []
    client.close = lambda: closed.append(len(client.calls))
    result = run_fetch(tmp_path / "dir", client, clock, issues=[OLD])
    assert result["status"] == "success"
    assert client.calls == [
        "CONNECT",
        f"SIZE {path}",
        f"MDTM {path}",
        "CONNECT",
        f"RETR {path}",
    ]
    assert 3 in closed  # closed after MDTM, before the wait
    log = [
        json.loads(line)
        for line in (tmp_path / "dir" / pg.REQUEST_LOG).read_text().splitlines()
    ]
    connect, retr = (
        datetime.fromisoformat(r["at"]).astimezone(TAIPEI) for r in log[-2:]
    )
    assert (connect.hour, connect.minute) >= (12, 10)
    assert retr - connect < timedelta(seconds=10)


SEVEN = [f"0430{n:02d}" for n in range(1, 8)]


def seven_issues() -> FakeClient:
    # Issues 1 to 7 of 卷 43, each whole and valid: a Taiwan grant of its own.
    return FakeClient(
        {
            pg.file_path(43, n): issue_xml(
                [
                    grant(
                        f"I50000{n}",
                        "B",
                        applicant(1, "甲乙科技股份有限公司", "J", "TW"),
                        issue=n,
                    )
                ]
            )
            for n in range(1, 8)
        }
    )


def test_seven_valid_issues_are_all_stored(tmp_path, raw_dir):
    result = run_fetch(tmp_path / "dir", seven_issues(), issues=SEVEN)
    assert result["status"] == "success" and result["downloaded"] == SEVEN


def test_seven_files_cut_short_stop_after_the_fifth(tmp_path, raw_dir):
    # SIZE and MDTM work every time; a file cut short each time is still a host
    # that fails: the run stops, the sixth issue gets no RETR (decision 7631951729).
    client = seven_issues()
    client.short = {path: 100 for path in client.files}
    result = run_fetch(tmp_path / "dir", client, issues=SEVEN)
    assert result["aborted"] == "5 failed requests in a row"
    assert result["failed_count"] == 5
    assert sum(c.startswith("RETR") for c in client.calls) == 5
    assert not any(pg.file_path(43, 6) in c for c in client.calls)
    assert not (tmp_path / "raw").exists()


def test_seven_transfers_broken_stop_after_the_fifth(tmp_path, raw_dir):
    client = seven_issues()
    client.retr_raise = {
        path: OSError("data connection reset") for path in client.files
    }
    result = run_fetch(tmp_path / "dir", client, issues=SEVEN)
    assert result["aborted"] == "5 failed requests in a row"
    assert sum(c.startswith("RETR") for c in client.calls) == 5
    # Each broken transfer closes the connection: the next issue connects again.
    assert client.calls.count("CONNECT") == 5


def test_files_that_do_not_read_count_too(tmp_path, raw_dir):
    client = FakeClient({pg.file_path(43, int(x[3:])): b"<not xml" for x in SEVEN})
    result = run_fetch(tmp_path / "dir", client, issues=SEVEN)
    assert result["aborted"] == "5 failed requests in a row"
    assert sum(c.startswith("RETR") for c in client.calls) == 5


def test_a_stored_issue_resets_the_count(tmp_path, raw_dir):
    client = seven_issues()
    # Four short, one whole, two short: never five in a row.
    client.short = {pg.file_path(43, n): 100 for n in (1, 2, 3, 4, 6, 7)}
    result = run_fetch(tmp_path / "dir", client, issues=SEVEN)
    assert result["aborted"] is None
    assert result["downloaded"] == ["043005"]
    assert result["failed_count"] == 6


def test_a_transfer_over_the_limit_closes_the_connection(tmp_path, raw_dir):
    client = seven_issues()
    first = pg.file_path(43, 1)
    client.retr_raise = {first: pg.GazetteError(f"{first} is over 1 bytes")}
    result = run_fetch(tmp_path / "dir", client, issues=SEVEN[:2])
    assert result["downloaded"] == ["043002"]
    # Its reply is left unread: the next issue starts on a new connection.
    assert client.calls.count("CONNECT") == 2 and client.closed >= 1


def test_the_quiet_time_is_looked_at_again_after_the_interval():
    # Taipei 21:14:58: the interval of 3.5 s runs into 21:15.
    clock = Clock(datetime(2026, 12, 12, 13, 14, 58, tzinfo=timezone.utc))
    pacer = pg.Pacer(clock.now, clock.sleep, clock.monotonic)
    pacer.before()
    pacer.done()
    pacer.before()
    sent = clock.moment.astimezone(TAIPEI)
    assert (sent.hour, sent.minute) >= (23, 30)


def test_fetch_stops_after_five_failures_in_a_row(tmp_path, raw_dir):
    labels = [f"0430{n:02d}" for n in range(1, 8)]
    client = FakeClient({pg.file_path(43, int(x[3:])): ISSUE for x in labels})
    client.fail = {pg.file_path(43, int(x[3:])) for x in labels}
    result = run_fetch(tmp_path / "dir", client, issues=labels)
    assert result["status"] == "partial"
    assert result["aborted"] == "5 failed requests in a row"
    assert result["failed_count"] == 5


def test_fetch_stops_at_max_requests_and_on_little_free_space(tmp_path, raw_dir):
    path = pg.file_path(43, 16)
    result = run_fetch(
        tmp_path / "a", FakeClient({path: ISSUE}), issues=[OLD], max_requests=2
    )
    assert result["aborted"] == "--max-requests 2 reached"
    assert result["requests"] == 2 and result["status"] == "partial"
    clock = Clock()
    low = pg.fetch(
        tmp_path / "b",
        client=FakeClient({path: ISSUE}),
        issues=[OLD],
        now=clock.now,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
        free_bytes=lambda _p: 4 * 1024**3,
    )
    assert low["aborted"].startswith("free space") and low["requests"] == 0


def test_refused_off_the_research_db(tmp_path):
    (tmp_path / "stock.db").write_bytes(b"")
    result = pg.run_fetch(str(tmp_path / "d"), db_path=tmp_path / "stock.db")
    assert result["status"] == "refused"
    assert pg.run_apply(None, db_path=tmp_path / "stock.db")["status"] == "refused"
    assert pg.run_name_map(None, db_path=tmp_path / "stock.db")["status"] == "refused"


# --- the name map ------------------------------------------------------------------


def test_filing_name_reads_the_auditors_addressee():
    xml = "<a><![CDATA[戊己精密工業股份有限公司  公鑒:\n\n 戊\n己精密工業股份有限公司及子公司民國]]></a>"
    assert pg.filing_name(xml) == "戊己精密工業股份有限公司"
    html = "<p>甲乙科技股份有限公司　公鑒：</p><p>XX聯合會計師事務所</p>"
    assert pg.filing_name(html) == "甲乙科技股份有限公司"
    assert pg.filing_name("<p>沒有抬頭</p>") is None
    # Whitespace gone, the auditors' names stick before the addressee.
    stuck = (
        "<a><![CDATA[2013-05-08 聯合會計師事務所 張三 李四 台中商業銀行股份有限公司 公鑒:"
        "\n台中商業銀行股份有限公司(以下簡稱本行)]]></a>"
    )
    assert pg.filing_name(stuck) == "台中商業銀行股份有限公司"
    heading = "<p>查核意見\n昱台國際股份有限公司 公鑒：</p><p>昱台國際股份有限公司</p>"
    assert pg.filing_name(heading) == "昱台國際股份有限公司"
    # Parentheses belong to the name; a bare suffix is no name.
    assert pg.filing_name("<p>富林塑膠工業(開曼)控股股份有限公司 公鑒：</p>") == (
        "富林塑膠工業(開曼)控股股份有限公司"
    )
    assert pg.filing_name("<p>XX事務所 股份有限公司 公鑒：</p>") is None
    # A rare character written as an entity is that character.
    assert (
        pg.filing_name("<p>&#20870;星科技股份有限公司 公鑒：</p>")
        == "\u5186星科技股份有限公司"
    )
    # The addressee wins over the history note; with none, a note's name seen
    # once (a sentence running into it) is no name.
    note = "<p>本公司之母公司讚譽國際有限公司(以下簡稱讚譽)</p>"
    assert pg.filing_name(note) is None
    assert (
        pg.filing_name(note + "<p>亞德客股份有限公司 公鑒：</p>")
        == "亞德客股份有限公司"
    )
    twice = "<p>甲乙銀行股份有限公司(以下簡稱本行)</p><p>甲乙銀行股份有限公司</p>"
    assert pg.filing_name(twice) == "甲乙銀行股份有限公司"


# #1851: a note's abbreviation of a subsidiary, twice more in the text.
SUBSIDIARY_NOTE = (
    "<p>(二)子公司甲子電子(杭州)有限公司(以下簡稱甲子杭州)設立於杭州</p>"
    "<p>甲子電子(杭州)有限公司</p><p>甲子電子(杭州)有限公司</p>"
)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        # An English addressee and an English 本公司: no Chinese name, never the
        # subsidiary's.
        ("<p>ALPHA CORP. 公鑒：</p><p>ALPHA CORP.(以下簡稱本公司)</p>", None),
        # The English or the former name, or 及子公司, between name and 公鑒.
        (
            "<p>會計師查核報告 甲母股份有限公司（ALPHA CO., LTD.） 公鑒：</p>",
            "甲母股份有限公司",
        ),
        (
            "<p>甲母股份有限公司（原名：乙母股份有限公司）及子公司 公鑒：</p>",
            "甲母股份有限公司",
        ),
        ("<p>甲母股份有限公司 董事會及股東 公鑒：</p>", "甲母股份有限公司"),
        # The note's number "(一)" is no part of the name.
        (
            "<p>會計師查核報告甲母股份有限公司 公鑒：</p>"
            "<p>(一)甲母股份有限公司(以下簡稱本公司)</p>",
            "甲母股份有限公司",
        ),
        # The end of the name is a subsidiary's name, seen more often.
        (
            "<p>會計師查核報告開曼東甲股份有限公司 公鑒：</p>"
            "<p>開曼東甲股份有限公司(以下簡稱「本公司」)</p>"
            "<p>東甲股份有限公司</p><p>東甲股份有限公司</p>"
            "<p>東甲股份有限公司</p><p>東甲股份有限公司</p>",
            "開曼東甲股份有限公司",
        ),
        # No addressee: the company the notes call 本公司.
        ("<p>(一)甲母股份有限公司(以下稱「本公司」)於</p>", "甲母股份有限公司"),
        (
            "<p>甲母股份有限公司(ALPHA CO., LTD.,以下簡稱為本公司)於</p>",
            "甲母股份有限公司",
        ),
        (
            "<p>甲母股份有限公司(原名:乙母股份有限公司,以下簡稱本公司)</p>",
            "甲母股份有限公司",
        ),
        (
            "<p>甲母股份有限公司,原名乙母股份有限公司,(以下稱「本公司」)</p>",
            "甲母股份有限公司",
        ),
        (
            "<p>一○八年經股東會決議更名為甲母股份有限公司(以下稱「本公司」)</p>",
            "甲母股份有限公司",
        ),
        # Neither: the report opens with the company's balance sheet; its word
        # goes before the notes', where a former name may still stand.
        (
            "<p>甲母股份有限公司及子公司民國一○三年六月三十日之合併資產負債表</p>"
            "<p>甲舊股份有限公司(以下簡稱本公司)</p>",
            "甲母股份有限公司",
        ),
        (
            "<p>甲母股份有限公司 公鑑：甲母股份有限公司及其子公司"
            "民國104年3月31日之合併資產負債表</p>",
            "甲母股份有限公司",
        ),
        # The number of the report ends in letters.
        (
            "<p>核閱報告書NO.00111021CA甲母股份有限公司董事會公鑒：</p>"
            "<p>甲母股份有限公司</p><p>甲母股份有限公司</p>",
            "甲母股份有限公司",
        ),
        # A character of the name lost: what is left is no name.
        ("<p>甲?科技股份有限公司 公鑒：</p>", None),
        # Only the subsidiaries are named.
        ("<p>本公司及子公司(以下簡稱本集團)</p>", None),
    ],
)
def test_a_subsidiary_in_the_notes_is_never_the_company(text, expected):
    assert pg.filing_name(text + SUBSIDIARY_NOTE) == expected


def test_build_name_map_keeps_subsidiaries_out_and_former_names_in(factory, tmp_path):
    """#1851: four companies through the whole map: a -KY whose filings name only
    subsidiaries, one turned into a holding company whose old name went to a
    subsidiary, one renamed, and one whose addressee has its English name."""

    def report(name: str) -> str:
        return f"<p>會計師查核報告 {name} 公鑒：</p>{SUBSIDIARY_NOTE}"

    member = "tifrs-fr1-m1-ci-cr-{}-{}.html".format
    with factory() as db:
        first = instrument(db, "1111")
        second = instrument(db, "2222")
        instrument(db, "3333")
        instrument(db, "4444", status="delisted")
        _capture(
            db,
            sources.TWSE_LISTED_ENDPOINT,
            [
                {"公司代號": "1111", "公司名稱": "開曼甲母股份有限公司"},
                {"公司代號": "2222", "公司名稱": "乙實業控股股份有限公司"},
                {"公司代號": "3333", "公司名稱": "丙新名股份有限公司"},
            ],
        )
        _capture(db, sources.TPEX_LISTED_ENDPOINT, [])
        _archive(
            db,
            tmp_path,
            {
                member("1111", "2015Q4"): report("ALPHA CORP."),
                member("1111", "2018Q4"): report("ALPHA CORP."),
                member("2222", "2015Q4"): report("乙實業股份有限公司"),
                member("2222", "2018Q4"): report("乙實業控股股份有限公司"),
                member("3333", "2015Q4"): report("丙舊名股份有限公司"),
                member("3333", "2018Q4"): report("丙新名股份有限公司"),
                member("4444", "2015Q4"): report("丁母股份有限公司(DELTA INC.)"),
            },
        )
        _note_rows(
            db,
            [
                (
                    XbrlMainlandInvestee,
                    first,
                    "甲子電子(杭州)有限公司",
                    1.0,
                    2015,
                    "investee",
                ),
                (XbrlInvestee, second, "乙實業股份有限公司", 1.0, 2018, None),
            ],
        )
        db.commit()
        built = pg.build_name_map(db)
    names = pg.NameMap(pg.entry_of(e) for e in built["entries"])

    def found(name: str, day: date):
        entry = names.match(name, day)
        return entry and (entry.symbol, entry.relation)

    before, after = date(2016, 6, 1), date(2019, 6, 1)
    # The subsidiary is a subsidiary, the listing's name the company.
    assert found("甲子電子(杭州)有限公司", before) == ("1111", "subsidiary")
    assert found("開曼甲母股份有限公司", before) == ("1111", "self")
    # The old name is the company's until the change, a subsidiary's after.
    assert found("乙實業股份有限公司", before) == ("2222", "self")
    assert found("乙實業股份有限公司", after) == ("2222", "subsidiary")
    assert found("乙實業控股股份有限公司", after) == ("2222", "self")
    # A rename: both names, each in its time.
    assert found("丙舊名股份有限公司", before) == ("3333", "self")
    assert found("丙新名股份有限公司", after) == ("3333", "self")
    assert found("丁母股份有限公司", before) == ("4444", "self")


def _named_quarters(*names: str) -> list[dict]:
    """The heads of one company's quarters from 2015Q1, each naming NAMES in turn."""

    return [
        {
            "symbol": "1111",
            "year": 2015 + at // 4,
            "quarter": at % 4 + 1,
            **pg.filing_head(f"<p>{name} 公鑒：</p>"),
        }
        for at, name in enumerate(names)
    ]


def test_a_slip_of_a_few_quarters_is_the_companys_usual_name():
    def names(*given: str) -> list[str]:
        found = pg.filing_names(_named_quarters(*given), {"1111"})[0]["1111"]
        return [found[q] for q in sorted(found)]

    usual = "和甲建設股份有限公司"
    # A character stuck before it, its first one lost: once in eight quarters.
    assert names(*[usual] * 6, "和" + usual, usual) == [usual] * 8
    assert names(usual[1:], *[usual] * 7) == [usual] * 8
    # A name of the latest quarters may be a rename to a part of the old one.
    for quarters in (1, 2, 3):
        renamed = names(*[usual] * 13, *[usual[1:]] * quarters)
        assert renamed == [usual] * 13 + [usual[1:]] * quarters
    # A rename stays, however short; so does an end seen more than a slip.
    assert names("乙丙建設股份有限公司", *[usual] * 7)[0] == "乙丙建設股份有限公司"
    assert names(*[usual[1:]] * 4, *[usual] * 13)[0] == usual[1:]
    # The home may be all that parts a -KY from its subsidiary: never dropped.
    home = "英屬開曼群島商" + usual
    assert names(*[usual] * 4, home, *[usual] * 3)[4] == home
    # Three times as often is not more than three times.
    stuck = "和" + usual
    assert names(usual, stuck, *[usual] * 2)[1] == stuck
    assert names(usual, stuck, *[usual] * 3)[1] == usual


def _self_entries(factory, listed: str, heads: list[dict]) -> set[tuple]:
    with factory() as db:
        instrument(db, "1111")
        listing = [{"公司代號": "1111", "公司名稱": listed}]
        _capture(db, sources.TWSE_LISTED_ENDPOINT, listing)
        _capture(db, sources.TPEX_LISTED_ENDPOINT, [])
        db.commit()
        built = pg.build_name_map(db, heads=heads)
    return {(e["name"], e["valid_from"], e["valid_to"]) for e in built["entries"]}


@pytest.mark.parametrize("whole", [0, 3])
def test_a_name_whose_first_character_the_file_lost(factory, whole):
    # A few quarters whole, then "?" for the rare character: the whole name's,
    # from today's list when no quarter has it.
    name = "円星科技股份有限公司"
    heads = _named_quarters(*[name] * whole, *["?" + name[1:]] * 8)
    assert _self_entries(factory, name, heads) == {(name, None, None)}
    # Known nowhere: no name rather than the rest of one.
    assert pg.filing_names(heads[whole:], {"1111"}) == ({}, {})


def test_the_notes_name_before_the_company_was_limited_by_shares(factory):
    name, former = "甲設計股份有限公司", "甲設計有限公司"
    heads = _named_quarters(*[name] * 6)
    note = f"<p>{name} 公鑒：</p><p>{former}（以下稱「本公司」）設立於台北市。</p>"
    heads[0] |= pg.filing_head(note)
    assert _self_entries(factory, name, heads) == {
        (name, None, None),
        (former, None, "2015-09-30"),
    }
    # Another company of the notes stays out, whatever the form.
    other = note.replace(former, "乙設計有限公司")
    heads[0] |= pg.filing_head(other)
    assert pg.filing_names(heads, {"1111"})[1] == {}


def test_a_name_with_the_english_one_stuck_before_it(factory):
    name = "臻鼎科技控股股份有限公司"
    stuck = "ZhenDingTechnologyHoldingLimited" + name
    assert _self_entries(factory, name, _named_quarters(*[stuck] * 8)) == {
        (stuck, None, None),
        (name, None, None),
        (name, "2016-10-01", None),  # today's list
    }


def test_a_new_name_with_the_former_one_in_brackets(factory):
    former, name = "丙舊名股份有限公司", "丙新名股份有限公司"
    both = "丙新名(原丙舊名)股份有限公司"
    heads = _named_quarters(*[former] * 4, *[both] * 4, *[name] * 4)
    days = ("2015-10-01", "2017-07-02")
    assert _self_entries(factory, name, heads) == {
        (former, None, "2016-07-01"),
        (both, *days),
        (name, *days),
        (name, "2016-10-01", None),
    }
    # A place in brackets is part of the name.
    place = "丙控股(開曼)股份有限公司"
    assert pg._bare_names(place, {place}, place) == set()


def test_an_english_name_the_notes_end_in_chinese(factory):
    name = "AppliedCodeCorporation"
    heads = _named_quarters(*[name + "股份有限公司"] * 8)
    found = _self_entries(factory, name, heads)
    assert (name, None, None) in found
    # Not when today's list has another name.
    assert pg._bare_names(name + "股份有限公司", set(), "OtherInc.") == set()


def test_the_rest_of_a_latin_name_is_no_name_unless_it_is_the_companys(factory):
    heads = _named_quarters(*["ABC光電股份有限公司"] * 8)
    assert _self_entries(factory, "ABC光電股份有限公司", heads) == {
        ("ABC光電股份有限公司", None, None)
    }


def test_the_listing_without_the_home_dates_as_the_filings_name(factory, tmp_path):
    with factory() as db:
        instrument(db, "1111")
        listing = [{"公司代號": "1111", "公司名稱": "甲母股份有限公司"}]
        _capture(db, sources.TWSE_LISTED_ENDPOINT, listing)
        _capture(db, sources.TPEX_LISTED_ENDPOINT, [])
        db.commit()
        heads = _named_quarters(*["英屬開曼群島商甲母股份有限公司"] * 8)
        built = pg.build_name_map(db, heads=heads)
    assert {(e["name"], e["valid_from"]) for e in built["entries"]} == {
        ("英屬開曼群島商甲母股份有限公司", None),
        ("甲母股份有限公司", None),
    }


def test_the_map_from_stored_heads_is_the_archives_map(factory, tmp_path):
    # Two archives in two parts, the later one first: no archive read again.
    with factory() as db:
        instrument(db, "1111")
        instrument(db, "2222")
        listing = [{"公司代號": "1111", "公司名稱": "甲新名股份有限公司"}]
        _capture(db, sources.TWSE_LISTED_ENDPOINT, listing)
        _capture(db, sources.TPEX_LISTED_ENDPOINT, [])
        for quarter, name in (("2015Q4", "甲舊名"), ("2018Q4", "甲新名")):
            members = {
                f"tifrs-fr1-m1-ci-cr-{symbol}-{quarter}.html": (
                    f"<p>{name}{end}股份有限公司 公鑒：</p>"
                )
                for symbol, end in (("1111", ""), ("2222", "二"), ("9999", "三"))
            }
            _archive(db, tmp_path, members)
        db.commit()
        built = pg.build_name_map(db)
        paths = [tmp_path / "heads-1.jsonl.gz", tmp_path / "heads-2.jsonl.gz"]
        known = {"1111", "2222"}
        counts = [
            pg.write_heads(path, pg.archive_heads(db, known, part=(k, 2)))
            for k, path in enumerate(paths, 1)
        ]
        assert counts == [2, 2]
        again = pg.build_name_map(db, heads=pg.read_heads(paths[::-1]))
    assert len(built["entries"]) == 4
    assert again["entries"] == built["entries"]
    with pytest.raises(pg.Refused, match="twice"):
        list(pg.read_heads([paths[0], paths[0]]))


@pytest.mark.parametrize(
    "lack", ["a part not given", "an archive not read", "no heads, one not read"]
)
def test_heads_of_other_archives_than_the_stored_write_no_map(
    factory, tmp_path, monkeypatch, lack
):
    monkeypatch.setattr(pg, "research_refusal", lambda _p: None)
    monkeypatch.setattr("app.db.SessionLocal", factory)
    with factory() as db:
        instrument(db, "1111")
        _capture(db, sources.TWSE_LISTED_ENDPOINT, [])
        _capture(db, sources.TPEX_LISTED_ENDPOINT, [])
        for quarter, name in (("2015Q4", "甲舊名"), ("2018Q4", "甲新名")):
            member = f"tifrs-fr1-m1-ci-cr-1111-{quarter}.html"
            _archive(db, tmp_path, {member: f"<p>{name}股份有限公司 公鑒：</p>"})
        db.commit()
        stored = db.execute(
            select(RawPayload.id, RawPayload.payload_path)
            .where(RawPayload.source == "mops_tifrs")
            .order_by(RawPayload.id)
        ).all()
    paths = [str(tmp_path / f"heads-{k}.jsonl.gz") for k in (1, 2)]

    def write(k: int) -> str:
        done = pg.run_name_map(None, heads_out=paths[k - 1], part=f"{k}/2")
        return done["status"]

    assert [write(1), write(2)] == ["success", "success"]
    target = tmp_path / "map" / pg.NAME_MAP
    whole = pg.run_name_map(str(target.parent), heads=paths)
    assert (whole["status"], whole["entries"]) == ("success", 2)
    before = target.read_bytes()
    given: list[str] | None = paths
    if lack == "a part not given":
        given = paths[:1]
    else:
        Path(stored[1].payload_path).unlink()
        assert write(2) == "partial"
    if lack == "no heads, one not read":
        given = None  # the archives themselves
    refused = pg.run_name_map(str(target.parent), heads=given)
    assert refused["status"] == "refused"
    assert f"no filing of raw payloads [{stored[1].id}]" in refused["error"]
    assert target.read_bytes() == before


def test_heads_cut_short_are_refused(tmp_path):
    path = tmp_path / "heads.jsonl.gz"
    pg.write_heads(path, [])
    assert list(pg.read_heads([path])) == []
    with gzip.open(path, "wt", encoding="utf-8") as out:
        out.write('{"symbol": "1111"}\n')
    with pytest.raises(pg.Refused, match="cut short"):
        list(pg.read_heads([path]))


def test_normalize_unifies_the_listings_short_forms():
    assert pg.normalize("中福國際(股)公司") == pg.normalize("中福國際股份有限公司")
    assert pg.normalize("邁&#33834;科技　股份有限公司") == "邁\u842a科技股份有限公司"
    assert pg.normalize("臺灣ＡＢＣ") == "台灣ABC"


def test_normalize_unifies_the_variant_characters():
    # The gazette writes 啓 where the filings write 啟 (#1572): the whole name is
    # the same on both sides, and the map matches it.
    assert pg.normalize("甲啓科技股份有限公司") == pg.normalize("甲啟科技股份有限公司")
    assert pg.normalize("乙峯電子(股)公司") == "乙峰電子股份有限公司"
    for variant, standard in pg.VARIANTS.items():
        assert pg.normalize(f"甲{variant}公司") == pg.normalize(f"甲{standard}公司")
    names = pg.NameMap(
        [
            pg.entry_of({"name": "甲啟科技股份有限公司", "symbol": "1111"}, "exact"),
            pg.entry_of({"name": "丙裡仁股份有限公司", "symbol": "2222"}, "exact"),
        ]
    )
    assert names.match("甲啓科技股份有限公司", date(2016, 6, 1)).symbol == "1111"
    # 裏 is not in the table: still unmatched.
    assert "裏" not in pg.VARIANTS
    assert pg.normalize("丙裏仁股份有限公司") != pg.normalize("丙裡仁股份有限公司")
    assert names.match("丙裏仁股份有限公司", date(2016, 6, 1)) is None


def test_normalize_drops_only_a_leading_mainland_prefix():
    # The gazette writes a mainland applicant "大陸商…" (#1572).
    assert pg.normalize("大陸商甲乙（深圳）有限公司") == "甲乙(深圳)有限公司"
    assert pg.normalize(" 大陸商 甲乙有限公司") == "甲乙有限公司"
    # Elsewhere in the name it stays.
    assert pg.normalize("甲大陸商乙有限公司") == "甲大陸商乙有限公司"
    assert pg.normalize("大陸甲乙有限公司") == "大陸甲乙有限公司"


def test_name_runs_date_a_rename():
    runs = pg.name_runs(
        {(2013, 1): "舊名公司", (2013, 2): "舊名公司", (2013, 3): "新名公司"}
    )
    assert runs == [
        ("舊名公司", None, date(2013, 6, 30) + timedelta(days=183)),
        ("新名公司", date(2013, 4, 1), None),
    ]


def test_name_map_matches_by_day_and_prefers_the_company_itself():
    names = pg.NameMap(
        [
            pg.NameEntry(
                "甲公司", "1111", None, date(2015, 12, 31), "exact", "self", "xbrl"
            ),
            pg.NameEntry(
                "甲公司", "2222", date(2016, 1, 1), None, "exact", "self", "xbrl"
            ),
            pg.NameEntry(
                "乙公司", "1111", None, None, "exact", "subsidiary", "investees"
            ),
            pg.NameEntry("乙公司", "3333", None, None, "exact", "self", "listing"),
            pg.NameEntry("丙公司", "1111", None, None, "exact", "self", "listing"),
            pg.NameEntry("丙公司", "4444", None, None, "manual", "self", "manual"),
        ]
    )
    assert names.match("甲公司", date(2015, 6, 1)).symbol == "1111"
    assert names.match("甲 公 司", date(2016, 6, 1)).symbol == "2222"
    assert names.match("乙公司", date(2016, 6, 1)).relation == "self"
    assert names.match("丙公司", date(2016, 6, 1)) == "ambiguous"
    assert names.match("丁公司", date(2016, 6, 1)) is None
    assert pg.normalize("臺灣ＡＢＣ　股份有限公司") == "台灣ABC股份有限公司"


def _capture(db, endpoint: str, payload) -> None:
    run = IngestionRun(
        run_type="collect",
        source="official",
        run_date=date(2026, 11, 20),
        status="success",
    )
    db.add(run)
    db.flush()
    captured = sources.capture_payload("twse", endpoint, payload, "2026-11-20")
    db.add(
        RawPayload(
            ingestion_run_id=run.id,
            source="twse",
            endpoint=endpoint,
            payload_path=str(captured.payload_path),
            sha256=captured.sha256,
            data_as_of="2026-11-20",
            collected_at=datetime(2026, 11, 20),
        )
    )


def _archive(db, tmp_path, members: dict[str, str]) -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in members.items():
            archive.writestr(name, text.encode("utf-8"))
    data = buffer.getvalue()
    digest = hashlib.sha256(data).hexdigest()
    path = tmp_path / "raw" / "mops_tifrs" / f"{digest}.zip"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    run = IngestionRun(
        run_type="x", source="official", run_date=date(2026, 11, 16), status="success"
    )
    db.add(run)
    db.flush()
    db.add(
        RawPayload(
            ingestion_run_id=run.id,
            source="mops_tifrs",
            endpoint="https://x/tifrs.zip",
            payload_path=str(path),
            sha256=digest,
            data_as_of="2015-12-31",
            collected_at=datetime(2026, 11, 16),
        )
    )


def test_build_name_map_from_lists_filings_and_manual(factory, tmp_path):
    report = "<p>{}　公鑒：</p>"
    with factory() as db:
        instrument(db, "1111")
        instrument(db, "2222", status="delisted")
        instrument(db, "3333", status="delisted")
        _capture(
            db,
            sources.TWSE_LISTED_ENDPOINT,
            [{"公司代號": "1111", "公司名稱": "甲乙科技股份有限公司"}],
        )
        _capture(
            db,
            sources.TPEX_LISTED_ENDPOINT,
            [{"SecuritiesCompanyCode": "9999", "CompanyName": "不在庫"}],
        )
        _archive(
            db,
            tmp_path,
            {
                "tifrs-fr1-m1-ci-cr-1111-2015Q4.xml": report.format(
                    "甲乙舊名股份有限公司"
                ),
                "tifrs-fr1-m1-ci-cr-2222-2015Q4.xml": report.format(
                    "戊己精密工業股份有限公司"
                ),
                "tifrs-fr1-m1-ci-cr-8888-2015Q4.xml": report.format(
                    "非上市股份有限公司"
                ),
            },
        )
        db.commit()
        manual = tmp_path / "manual.json"
        manual.write_text(
            json.dumps(
                [
                    {
                        "name": "丙丁子公司股份有限公司",
                        "symbol": "1111",
                        "relation": "subsidiary",
                        "note": "x",
                    },
                    {"name": "非上市股份有限公司", "exclude": True},
                ],
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        built = pg.build_name_map(db, manual)
    entries = {(e["name"], e["symbol"], e["basis"]): e for e in built["entries"]}
    assert set(entries) == {
        ("甲乙舊名股份有限公司", "1111", "xbrl"),
        ("甲乙科技股份有限公司", "1111", "listing"),
        ("戊己精密工業股份有限公司", "2222", "xbrl"),
        ("丙丁子公司股份有限公司", "1111", "manual"),
    }
    assert (
        entries[("甲乙科技股份有限公司", "1111", "listing")]["valid_from"]
        == "2015-10-01"
    )
    assert entries[("丙丁子公司股份有限公司", "1111", "manual")]["method"] == "manual"
    assert built["counts"]["inactive_symbols"] == 2
    assert built["counts"]["inactive_named"] == 1
    assert built["inactive_unnamed"] == ["3333"]


def _note_rows(db, rows: list[tuple]) -> None:
    """(model, parent, name, ownership, period year, row kind) rows of the two
    XBRL investee tables; row kind only for the mainland table."""

    run = IngestionRun(
        run_type="x", source="official", run_date=date(2026, 11, 16), status="success"
    )
    db.add(run)
    db.flush()
    raw = RawPayload(
        ingestion_run_id=run.id,
        source="mops_tifrs_zip",
        endpoint="https://x/tifrs.zip",
        payload_path="/nowhere.zip",
        sha256="0" * 64,
        data_as_of="2016-12-31",
        collected_at=datetime(2026, 11, 16),
    )
    db.add(raw)
    db.flush()
    order = 0
    for model, parent, name, ownership, year, kind in rows:
        order += 1
        common = dict(
            instrument_id=parent.id,
            period_end=date(year, 12, 31),
            fiscal_period="Q4",
            announcement_date=date(year + 1, 3, 31),
            announcement_basis="filing_upload",
            report_kind="cr",
            industry_code="ci",
            source="mops_tifrs_zip",
            raw_payload_id=raw.id,
            data_as_of=date(year, 12, 31),
            collected_at=datetime(2026, 11, 16),
            row_order=order,
            ownership=ownership,
        )
        if model is XbrlInvestee:
            db.add(XbrlInvestee(table_kind="general", investee_name=name, **common))
        else:
            db.add(XbrlMainlandInvestee(row_kind=kind, name=name, **common))
    db.flush()


@pytest.mark.parametrize("year, added", [(2015, False), (2020, True)])
def test_a_bare_name_that_is_an_own_investee_then_is_left_out(factory, year, added):
    name = "丙新名股份有限公司"
    heads = _named_quarters(
        *["丙新名(原丙舊名)股份有限公司"] * 4, *["丁母股份有限公司"] * 4
    )
    with factory() as db:
        company = instrument(db, "1111")
        _capture(db, sources.TWSE_LISTED_ENDPOINT, [])
        _capture(db, sources.TPEX_LISTED_ENDPOINT, [])
        # A tenth of it: no subsidiary, a company of its own all the same.
        _note_rows(db, [(XbrlInvestee, company, name, 0.1, year, None)])
        db.commit()
        entries = pg.build_name_map(db, heads=heads)["entries"]
    assert (name in {e["name"] for e in entries}) is added


def test_name_map_reads_the_mainland_investees(factory):
    # #1572: the mainland investees over half owned are subsidiaries by the rule
    # of xbrl_investees, with their own basis.
    with factory() as db:
        first = instrument(db, "1111")
        second = instrument(db, "2222")
        instrument(db, "3333")
        _capture(
            db,
            sources.TWSE_LISTED_ENDPOINT,
            [
                {"公司代號": "1111", "公司名稱": "甲母股份有限公司"},
                {"公司代號": "2222", "公司名稱": "乙母股份有限公司"},
                {"公司代號": "3333", "公司名稱": "丙本身有限公司"},
            ],
        )
        _capture(db, sources.TPEX_LISTED_ENDPOINT, [])
        mainland = XbrlMainlandInvestee
        _note_rows(
            db,
            [
                # Held 2015 and 2016: 2015-01-01 to 2016-12-31 + 183 days.
                (mainland, first, "蘇州甲有限公司", 0.51, 2015, "investee"),
                (mainland, first, "蘇州甲有限公司", 1.0, 2016, "investee"),
                # Half is not over half; a name not ending in 公司; another kind.
                (mainland, first, "上海半數有限公司", 0.5, 2016, "investee"),
                (mainland, first, "深圳甲廠", 0.9, 2016, "investee"),
                (mainland, first, "限額有限公司", 0.9, 2016, "limit"),
                # The same parent in both tables: one company, not ambiguous.
                (XbrlInvestee, first, "甲子有限公司", 0.6, 2016, None),
                (mainland, first, "甲子有限公司", 1.0, 2016, "investee"),
                # Two parents on one day: ambiguous.
                (XbrlInvestee, second, "共用有限公司", 0.8, 2016, None),
                (mainland, first, "共用有限公司", 0.8, 2016, "investee"),
                # The company itself wins.
                (mainland, first, "丙本身有限公司", 1.0, 2016, "investee"),
                # The gazette writes it "大陸商甲乙（深圳）有限公司".
                (mainland, first, "甲乙(深圳)有限公司", 1.0, 2016, "investee"),
            ],
        )
        db.commit()
        built = pg.build_name_map(db)
    entries = {
        (e["name"], e["symbol"], e["basis"]): e
        for e in built["entries"]
        if e["relation"] == "subsidiary"
    }
    assert set(entries) == {
        ("蘇州甲有限公司", "1111", "mainland_investees"),
        ("甲子有限公司", "1111", "investees"),
        ("甲子有限公司", "1111", "mainland_investees"),
        ("共用有限公司", "2222", "investees"),
        ("共用有限公司", "1111", "mainland_investees"),
        ("丙本身有限公司", "1111", "mainland_investees"),
        ("甲乙(深圳)有限公司", "1111", "mainland_investees"),
    }
    suzhou = entries[("蘇州甲有限公司", "1111", "mainland_investees")]
    assert (suzhou["valid_from"], suzhou["valid_to"]) == ("2015-01-01", "2017-07-02")
    assert suzhou["method"] == "exact"
    assert built["counts"]["by_kind"] == {
        "exact/investees/subsidiary": 2,
        "exact/listing/self": 3,
        "exact/mainland_investees/subsidiary": 5,
    }
    names = pg.NameMap(pg.entry_of(e) for e in built["entries"])
    day = date(2017, 6, 1)
    found = names.match("蘇州甲有限公司", day)
    assert (found.symbol, found.relation, found.basis) == (
        "1111",
        "subsidiary",
        "mainland_investees",
    )
    assert names.match("蘇州甲有限公司", date(2017, 7, 3)) is None
    assert names.match("蘇州甲有限公司", date(2014, 12, 31)) is None
    assert names.match("上海半數有限公司", day) is None
    assert names.match("深圳甲廠", day) is None
    assert names.match("限額有限公司", day) is None
    assert names.match("甲子有限公司", day).basis == "investees"
    assert names.match("共用有限公司", day) == "ambiguous"
    prefixed = names.match("大陸商甲乙（深圳）有限公司", day)
    assert (prefixed.symbol, prefixed.basis) == ("1111", "mainland_investees")
    assert names.match("甲大陸商乙(深圳)有限公司", day) is None
    own = names.match("丙本身有限公司", day)
    assert (own.symbol, own.relation) == ("3333", "self")


# --- apply -------------------------------------------------------------------------


def write_map(path: Path) -> Path:
    path.write_text(
        json.dumps(
            {
                "entries": [
                    {
                        "name": "甲乙科技股份有限公司",
                        "symbol": "1111",
                        "method": "exact",
                        "basis": "listing",
                    },
                    {
                        "name": "丙丁子公司股份有限公司",
                        "symbol": "1111",
                        "method": "exact",
                        "relation": "subsidiary",
                        "basis": "investees",
                        "valid_from": "2016-01-01",
                        "valid_to": "2017-06-30",
                    },
                    {
                        "name": "戊己精密工業股份有限公司",
                        "symbol": "2222",
                        "method": "exact",
                        "basis": "xbrl",
                        "valid_to": "2016-12-31",
                    },
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return path


@pytest.fixture
def fetched(tmp_path, raw_dir, factory):
    directory = tmp_path / "dir"
    result = run_fetch(
        directory, FakeClient({pg.file_path(43, 16): ISSUE}), issues=[OLD]
    )
    assert result["status"] == "success"
    write_map(directory / pg.NAME_MAP)
    with factory() as db:
        own = instrument(db, "1111")
        instrument(db, "2222", status="delisted")
        # Sessions on 06-02 and 06-03: the second after 06-01 is 06-03.
        bars(db, own, [date(2016, 6, 2), date(2016, 6, 3)])
        db.commit()
    return directory


def test_apply_writes_the_taiwan_grants_by_hand(fetched, factory):
    with factory() as db:
        result = pg.apply(db, fetched)
        assert result["status"] == "success", result
        assert result["requests"] == 0
        assert (result["inserted"], result["changed"]) == (5, 5)
        assert result["years"]["2016"] == {"issues": 1, "grants": 4, "taiwan_grants": 3}
        ids = {i.symbol: i.id for i in db.scalars(select(Instrument))}
        rows = {
            (r.certificate_number, r.applicant_seq): r
            for r in db.scalars(select(PatentGrant))
        }
        assert len(rows) == 5
        first = rows[("I500001", 1)]
        assert (first.instrument_id, first.match_method, first.match_basis) == (
            ids["1111"],
            "exact",
            "listing",
        )
        assert (first.kind, first.patent_citations, first.other_citations) == (
            "B",
            2,
            1,
        )
        assert first.available_date == date(2016, 6, 3)
        assert first.available_rule == "second_session_after_announce"
        assert first.data_as_of == first.announce_date == date(2016, 6, 1)
        foreign = rows[("I500001", 2)]
        assert (foreign.instrument_id, foreign.match_method) == (None, None)
        subsidiary = rows[("D500003", 1)]
        assert subsidiary.instrument_id is None
        assert subsidiary.parent_instrument_id == ids["1111"]
        assert subsidiary.ipc_main is None and subsidiary.patent_citations is None
        assert rows[("I500004", 1)].instrument_id == ids["2222"]
        assert rows[("I500004", 2)].applicant_name_zh == "王小明"
        raw = db.get(RawPayload, first.raw_payload_id)
        assert raw.source == "tipo" and raw.endpoint.startswith(
            "ftps://ftp.tipo.gov.tw/ftp/"
        )
        run = db.scalar(
            select(IngestionRun).where(
                IngestionRun.request_key == "patent_gazette:043016"
            )
        )
        assert run.status == "success"
        assert (
            run.metadata_json["matched"] == 2 and run.metadata_json["subsidiary"] == 1
        )
        assert run.metadata_json["unmatched"] == 2
        again = pg.apply(db, fetched)
        assert again["changed"] == 0 and again["done_before"] == 1
        assert db.scalar(select(PatentGrant.id).order_by(PatentGrant.id.desc())) == max(
            r.id for r in rows.values()
        )


def test_apply_fills_the_available_date_later_with_no_request(fetched, factory):
    with factory() as db:
        db.execute(MarketBar.__table__.delete())
        db.commit()
        first = pg.apply(db, fetched)
        assert first["pending_available"] == [OLD]
        assert db.scalar(select(PatentGrant.available_date).limit(1)) is None
        own = db.scalar(select(Instrument).where(Instrument.symbol == "1111"))
        bars(db, own, [date(2016, 6, 2), date(2016, 6, 3)])
        db.commit()
        second = pg.apply(db, fetched)
        assert second["reread_pending"] == 1 and second["updated"] == 5
        assert set(db.scalars(select(PatentGrant.available_date))) == {date(2016, 6, 3)}


def test_rematch_follows_a_changed_map(fetched, factory):
    with factory() as db:
        pg.apply(db, fetched)
        path = fetched / pg.NAME_MAP
        data = json.loads(path.read_text(encoding="utf-8"))
        data["entries"].append(
            {
                "name": "外國公司",
                "symbol": "2222",
                "method": "manual",
                "basis": "manual",
            }
        )
        path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        result = pg.apply(db, fetched, rematch=True)
        assert result["rematched"] == 1 and result["requests"] == 0
        row = db.scalar(
            select(PatentGrant).where(
                PatentGrant.applicant_seq == 2,
                PatentGrant.certificate_number == "I500001",
            )
        )
        assert row.match_method == "manual"


def test_a_regenerated_file_is_listed_and_never_overwrites(fetched, factory):
    with factory() as db:
        pg.apply(db, fetched)
    changed = ISSUE.replace(
        "甲乙科技股份有限公司".encode(), "甲乙新科技股份有限公司".encode()
    )
    client = FakeClient({pg.file_path(43, 16): changed})
    client.mdtm = lambda path: "20260609000000"
    result = run_fetch(fetched, client, issues=[OLD], recheck=True)
    assert result["revised"] == [OLD], result
    with factory() as db:
        applied = pg.apply(db, fetched)
        assert applied["changed"] == 0
        assert applied["revisions"][OLD]["changed"] == 1
        assert applied["revisions"][OLD]["added"] == 0
        names = set(db.scalars(select(PatentGrant.applicant_name_zh)))
        assert "甲乙科技股份有限公司" in names and "甲乙新科技股份有限公司" not in names


def test_apply_lists_the_issues_with_no_taiwan_grant(tmp_path, raw_dir, factory):
    directory = tmp_path / "dir"
    foreign = issue_xml(
        [grant("M500002", "U", applicant(1, "日本會社", "NIHON KK", "JP"))]
    )
    run_fetch(directory, FakeClient({pg.file_path(43, 16): foreign}), issues=[OLD])
    write_map(directory / pg.NAME_MAP)
    with factory() as db:
        result = pg.apply(db, directory)
        assert result["status"] == "success"
        assert result["inserted"] == 0
        assert result["no_taiwan_grants"] == [OLD]
        # A rerun writes nothing and still lists it.
        assert pg.apply(db, directory)["no_taiwan_grants"] == [OLD]


def test_fetch_and_apply_count_the_records_dropped_as_one_grant(
    tmp_path, raw_dir, factory
):
    directory = tmp_path / "dir"
    tw = applicant(1, "甲乙科技股份有限公司", "JIAYI TECH", "TW")
    body = issue_xml(
        [
            grant("D500001", "S1", tw, appl="101300001U01", extra=drawing("U01", 602)),
            grant("D500001", "S1", tw, appl="101300001U02", extra=drawing("U02", 615)),
            grant("D500002", "S1", tw, appl="101300002U01"),
            grant("D500002", "S1", tw, appl="101300002U02"),
            grant("I500003", "B", tw),
            grant("D500004", "S1", tw, appl="100300004U02", appl_date="101/04/20"),
            grant("D500004", "S1", tw, appl="100300004U03", appl_date="101/02/15"),
        ]
    )
    result = run_fetch(
        directory, FakeClient({pg.file_path(43, 16): body}), issues=[OLD]
    )
    assert result["status"] == "success", result
    assert (
        result["duplicates"],
        result["duplicates_other_content"],
        result["duplicates_fields_differ"],
    ) == (3, 1, 1)
    entry = pg.read_manifest(directory)["issues"][OLD]
    # total-count is 7; the issue has 4 grants.
    assert (entry["grants"], entry["taiwan_grants"]) == (4, 4)
    assert (
        entry["duplicates"],
        entry["duplicates_other_content"],
        entry["duplicates_fields_differ"],
    ) == (3, 1, 1)
    assert entry["problems"] == [
        "D500001 again with application 101300001U02; kept 101300001U01;"
        " other content differs",
        "D500002 again with application 101300002U02; kept 101300002U01",
        "D500004 again with application 100300004U03; kept 100300004U02;"
        " differs in application date",
    ]
    write_map(directory / pg.NAME_MAP)
    with factory() as db:
        applied = pg.apply(db, directory)
        assert applied["status"] == "success", applied
        assert applied["inserted"] == 4
        assert (
            applied["duplicates"],
            applied["duplicates_other_content"],
            applied["duplicates_fields_differ"],
        ) == (3, 1, 1)
        assert applied["years"]["2016"] == {
            "issues": 1,
            "grants": 4,
            "taiwan_grants": 4,
            "duplicates": 3,
            "duplicates_other_content": 1,
            "duplicates_fields_differ": 1,
        }
        run = db.scalar(
            select(IngestionRun).where(
                IngestionRun.request_key == "patent_gazette:043016"
            )
        )
        assert run.metadata_json["grants"] == 4
        assert run.metadata_json["duplicates"] == 3
        assert run.metadata_json["duplicates_other_content"] == 1
        assert run.metadata_json["duplicates_fields_differ"] == 1
        assert run.metadata_json["problems"] == entry["problems"]
        assert sorted(
            db.execute(
                select(PatentGrant.certificate_number, PatentGrant.application_number)
            ).all()
        ) == [
            ("D500001", "101300001U01"),
            ("D500002", "101300002U01"),
            ("D500004", "100300004U02"),
            ("I500003", "1500003"),
        ]


def test_the_cli_holds_maintenance_for_apply_only_and_refuses_off_research(
    tmp_path, monkeypatch, capsys
):
    import argparse

    from worker import cli

    def args(command):
        return argparse.Namespace(
            command="patent-gazette", patent_gazette_command=command
        )

    assert cli.maintenance_guarded(args("apply")) == "patent-gazette apply"
    assert cli.maintenance_guarded(args("fetch")) is None
    assert cli.maintenance_guarded(args("name-map")) is None
    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    (tmp_path / "stock.db").write_bytes(b"")
    for command in ("fetch", "name-map", "apply"):
        assert "research-db.json" in (cli.research_command_refusal(args(command)) or "")
        monkeypatch.setattr("sys.argv", ["worker.cli", "patent-gazette", command])
        for runner in ("run_patent_fetch", "run_patent_name_map", "run_patent_apply"):
            monkeypatch.setattr(cli, runner, lambda *a, **k: pytest.fail("ran"))
        monkeypatch.setattr(
            cli.scheduled_job,
            "MaintenanceHold",
            lambda *a, **k: pytest.fail("held maintenance mode before refusing"),
        )
        with pytest.raises(SystemExit) as stopped:
            cli.main()
        assert stopped.value.code == 2
        out = json.loads(capsys.readouterr().out)
        assert out["status"] == "refused"


def test_apply_needs_the_name_map(fetched, factory):
    (fetched / pg.NAME_MAP).unlink()
    with factory() as db, pytest.raises(pg.Refused, match="name-map"):
        pg.apply(db, fetched)


def test_a_naive_utc_clock_is_never_read_as_local_time(tmp_path, raw_dir):
    # app.clock.utcnow is naive UTC; the log and the manifest stay in UTC.
    clock = Clock(MORNING.replace(tzinfo=None))
    path = pg.file_path(43, 16)
    run_fetch(tmp_path / "dir", FakeClient({path: ISSUE}), clock, issues=[OLD])
    first = json.loads((tmp_path / "dir" / pg.REQUEST_LOG).read_text().splitlines()[0])
    assert first["at"].startswith("2026-12-12T03:00")
    entry = pg.read_manifest(tmp_path / "dir")["issues"][OLD]
    assert entry["fetched_at"].startswith("2026-12-12T03:00")
