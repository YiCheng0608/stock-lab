"""智慧局商標註冊案公報 into the research DB (Issue #1748).

The XML is made up in the shape of ``RegContent.xml`` (DTD A103.1.0): no name,
number or count of the source is in this file.  The expected values are counted
by hand from ``ISSUE``.
"""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select, text
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import (
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
    TrademarkRegistration,
)
from worker import patent_gazette as pg
from worker import sources
from worker import trademark_gazette as tg

# Taipei 2026-12-12 11:00: outside the quiet times.
MORNING = datetime(2026, 12, 12, 3, 0, tzinfo=timezone.utc)
OLD = "041011"  # 2014-06-01, the /ftp/ layout
NEXT = "041012"  # 2014-06-16
NEW = "045011"  # 2018-06-01, the 民國 year layout
OLD_PATH = "/ftp/TrademarkRegXMLB_041011/RegContent.xml"
NEXT_PATH = "/ftp/TrademarkRegXMLB_041012/RegContent.xml"
NEW_PATH = "/TrademarkRegXMLB/107/TrademarkRegXMLB_045011/RegContent.xml"

# Every way a person stands in ISSUE: none may be found anywhere but the raw file.
PERSON_ZH = "王小明"
PERSON_EN = "WANG, XIAOMING"
PERSON_SHOP = "李大華即大華商行"
PERSON_FOREIGN = "山田太郎"
SECRETS = (PERSON_ZH, PERSON_EN, "XIAOMING", "李大華", PERSON_FOREIGN)


# --- the fixtures ------------------------------------------------------------------


def owner(zh: str, address: str, en: str = "") -> str:
    return f"""
    <RegContentOwner><AChinese>{zh}</AChinese><AEnglish>{en}</AEnglish><Address>{address}</Address></RegContentOwner>"""


def case(
    number: str,
    owners: str,
    *,
    start: str = "103.06.01",
    filed: str = "102.11.05",
    classes: tuple[str, ...] = ("009",),
    appl: str = "102000001",
    mark_type: str = "0",
) -> str:
    items = "".join(
        f"<RegContentClassification><Enforcement_Rules /><Class>{c}</Class>"
        "<Goods_Denomination>貨</Goods_Denomination></RegContentClassification>"
        for c in classes
    )
    return f"""
  <RegContent>
    <CaseNo>{appl}</CaseNo><RegisterNo>{number}</RegisterNo>
    <Trademark_Name>圖</Trademark_Name><Trademark_Design />
    <Filing_Date>{filed}</Filing_Date><Censor>審查</Censor><Priority_Date />
    <SDate>{start}</SDate><EDate>113.05.31</EDate><Word_Description />
    <Mark_Type>{mark_type}</Mark_Type><Memo /><Wavpath /><ServiceMark>false</ServiceMark>
    {items}{owners}
    <RegContentAgent><BChinese>代理</BChinese></RegContentAgent>
  </RegContent>"""


def issue_xml(cases: list[str], total: int | None = None) -> bytes:
    count = len(cases) if total is None else total
    return (
        '\ufeff<?xml version="1.0" encoding="utf-8"?>\n'
        f'<RegContentList total-count="{count}">{"".join(cases)}\n</RegContentList>\n'
    ).encode("utf-8")


# Seven registrations, five with an owner in Taiwan (1, 3, 4, 5, 7):
# 1 a listed company and a person; two classes
# 2 a Japanese person only (not kept)
# 3 a subsidiary with a foreign co-owner; no class, no filing date, no 申請案號
# 4 a person, and a person's shop
# 5 a company of no map entry, its address written by its city
# 6 a listed company with no address (not taken as Taiwan's)
# 7 a company two listed companies share the name of
ISSUE = issue_xml(
    [
        case(
            "01600001",
            owner("甲乙科技股份有限公司", "臺北市", "JIAYI TECH CO., LTD.")
            + owner(PERSON_ZH, "新北市", PERSON_EN),
            classes=("009", "035"),
        ),
        case("01600002", owner(PERSON_FOREIGN, "日本")),
        case(
            "01600003",
            owner("丙丁子公司股份有限公司", "台中市", "WANG XIAOMING")
            + owner("外國商公司", "美國", "FOREIGN CORP."),
            classes=("\u3000",),
            filed="",
            appl="",
        ),
        case("01600004", owner(PERSON_ZH, "高雄市") + owner(PERSON_SHOP, "臺南縣")),
        case("01600005", owner("大同有限公司", "彰化市"), mark_type="2"),
        case("01600006", owner("甲乙科技股份有限公司", "")),
        case("01600007", owner("同名股份有限公司", "桃園縣")),
    ]
)


def listing_of(*labels: str) -> dict:
    items = []
    for label in reversed(labels):
        name = f"TrademarkRegXMLB_{label}"
        volume = int(label[:3])
        root = "/ftp" if volume <= 44 else f"/TrademarkRegXMLB/{volume + 62}"
        items.append(
            {"dirName": name, "ftpLink": f"ftps://ftp.tipo.gov.tw{root}/{name}"}
        )
    return {"info": {}, "data": items}


class FakeClient:
    """The host: files by path, how much of each it sends."""

    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files
        self.short: dict[str, int] = {}
        self.reply = "226 Transfer complete"
        self.calls: list[str] = []
        self.closed = 0

    def connect(self) -> str:
        self.calls.append("CONNECT")
        return "220"

    def size(self, path: str) -> int:
        self.calls.append(f"SIZE {path}")
        if path not in self.files:
            raise OSError("550 no such file")
        return len(self.files[path])

    def mdtm(self, path: str) -> str | None:
        self.calls.append(f"MDTM {path}")
        return "20140808104000"

    def retrieve(self, path, target: Path, limit, deadline) -> pg.Retrieved:
        self.calls.append(f"RETR {path}")
        body = self.files[path][: self.short.get(path)]
        target.write_bytes(body)
        return pg.Retrieved(len(body), self.reply)

    def close(self) -> None:
        self.closed += 1


class Clock:
    def __init__(self, start: datetime = MORNING) -> None:
        self.moment, self.tick = start, 0.0
        self.slept: list[float] = []

    def now(self) -> datetime:
        return self.moment

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.moment += timedelta(seconds=seconds)
        self.tick += seconds

    def monotonic(self) -> float:
        return self.tick


def run_fetch(
    directory: Path, client, listing=None, clock=None, free=50 * 1024**3, **kw
):
    clock = clock or Clock()
    return tg.fetch(
        directory,
        client=client,
        listing=listing or (lambda: listing_of(OLD)),
        now=clock.now,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
        free_bytes=lambda _p: free,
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
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


def write_map(path: Path, **extra: str) -> Path:
    def entry(name, symbol, relation="self", basis="listing"):
        return {
            "name": name,
            "symbol": symbol,
            "method": "exact",
            "relation": relation,
            "basis": basis,
        }

    entries = [
        entry("甲乙科技股份有限公司", "1111"),
        entry("丙丁子公司股份有限公司", "1111", "subsidiary", "investees"),
        entry("同名股份有限公司", "1111", basis="xbrl"),
        entry("同名股份有限公司", "2222", basis="xbrl"),
        *(entry(name, symbol) for name, symbol in extra.items()),
    ]
    path.write_text(json.dumps({"entries": entries}, ensure_ascii=False), "utf-8")
    return path


SESSIONS = [date(2014, 6, 3), date(2014, 6, 4)]


def add_bars(db) -> None:
    own = db.scalar(select(Instrument).where(Instrument.symbol == "1111"))
    for day in SESSIONS:
        db.add(
            MarketBar(
                instrument_id=own.id,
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
    db.commit()


@pytest.fixture
def fetched(tmp_path, factory):
    """(directory, name map) with ISSUE stored and two sessions after it."""

    directory = tmp_path / "dir"
    assert run_fetch(directory, FakeClient({OLD_PATH: ISSUE}))["status"] == "success"
    with factory() as db:
        for symbol, status in (("1111", "active"), ("2222", "delisted")):
            db.add(
                Instrument(
                    market="TW",
                    exchange="TWSE",
                    symbol=symbol,
                    name=symbol,
                    instrument_type="stock",
                    status=status,
                )
            )
        db.commit()
        add_bars(db)
    return directory, write_map(tmp_path / "name_map.json")


# --- the issues --------------------------------------------------------------------


@pytest.mark.parametrize(
    "label, day",
    [
        ("038017", date(2011, 9, 1)),
        ("038024", date(2011, 12, 16)),
        ("041011", date(2014, 6, 1)),
        ("053023", date(2026, 12, 1)),
    ],
)
def test_the_announce_day_of_an_issue(label, day):
    assert tg.announce_day(*tg.parse_label(label)) == day


@pytest.mark.parametrize("label", ["038016", "041000", "041025", "41011", ""])
def test_a_label_that_is_no_issue_is_refused(label):
    with pytest.raises(pg.Refused):
        tg.parse_label(label)


def test_the_listing_gives_each_issue_its_path_and_the_gaps():
    found = tg.read_listing(listing_of(OLD, NEW))
    assert found == {OLD: OLD_PATH, NEW: NEW_PATH}
    # 2011: 17～24 (8), 2012 and 2013: 24 each, 2014: 1～10 before OLD.
    assert len(tg.missing_issues([OLD])) == 8 + 24 + 24 + 10
    assert tg.missing_issues(["038017", "038019"]) == ["038018"]


@pytest.mark.parametrize(
    "change",
    [
        {"dirName": "Other_041011"},
        {"ftpLink": "ftps://elsewhere.example/ftp/TrademarkRegXMLB_041011"},
        {"ftpLink": "ftps://ftp.tipo.gov.tw/ftp/../TrademarkRegXMLB_041011"},
        {"ftpLink": "ftps://ftp.tipo.gov.tw/ftp/TrademarkRegXMLB_041012"},
    ],
)
def test_a_listing_entry_not_read_fails_the_listing(change):
    listing = listing_of(OLD)
    listing["data"][0].update(change)
    with pytest.raises(pg.GazetteError):
        tg.read_listing(listing)
    with pytest.raises(pg.GazetteError):
        tg.read_listing({"data": []})


def test_the_listing_request_names_neither_user_nor_project(monkeypatch):
    sent = {}

    class Answer:
        def raise_for_status(self):
            pass

        def json(self):
            return {"data": []}

    monkeypatch.setattr(
        tg.httpx, "get", lambda url, **kw: sent.update(url=url, **kw) or Answer()
    )
    tg.get_listing()
    assert "stock" not in json.dumps(sent).lower()
    assert sent["headers"] == {"User-Agent": tg.USER_AGENT}


# --- the owner ---------------------------------------------------------------------


@pytest.mark.parametrize(
    "address, expected",
    [
        ("臺北市", ("臺北市", True)),
        ("台中市", ("臺中市", True)),
        ("臺北縣板橋市某路1號", ("臺北縣", True)),
        ("彰化市", ("彰化市", True)),
        ("新北市\u3000", ("新北市", True)),
        ("中國大陸", ("中國大陸", False)),
        ("日本", ("日本", False)),
        ("", (None, False)),
        (None, (None, False)),
        # Longer than a country: perhaps a home, not kept.
        ("東京都千代田區1丁目2號", (None, False)),
    ],
)
def test_region_of(address, expected):
    assert tg.region_of(address) == expected


@pytest.mark.parametrize(
    "zh, en, expected",
    [
        ("大同有限公司", "", ("大同有限公司", None, False)),
        ("甲乙(股)公司", "JIAYI INC.", ("甲乙(股)公司", "JIAYI INC.", False)),
        ("甲乙 股份有限公司", None, ("甲乙 股份有限公司", None, False)),
        ("即時通有限公司", None, ("即時通有限公司", None, False)),
        ("", "JIAYI TECH CO., LTD", (None, "JIAYI TECH CO., LTD", False)),
        ("JIAYI LIMITED", None, ("JIAYI LIMITED", None, False)),
        # The company stays, an English name that may be a person's does not.
        ("甲乙有限公司", "WANG XIAOMING", ("甲乙有限公司", None, False)),
        ("王小明", "WANG CO., LTD.", (None, None, True)),
        ("", "JUAN CO", (None, None, True)),
        ("某某大學", None, (None, None, True)),
        ("王小明即某某有限公司", None, (None, None, True)),
        ("王小明、甲乙有限公司", None, (None, None, True)),
        ("王小明和甲乙有限公司", None, (None, None, True)),
        ("王小明 與甲乙有限公司", None, (None, None, True)),
        ("王明及甲乙有限公司", None, (None, None, True)),
        ("永和甲乙有限公司", None, ("永和甲乙有限公司", None, False)),
        ("大甲乙和丙有限公司", None, ("大甲乙和丙有限公司", None, False)),
        ("王小明，甲乙有限公司", None, (None, None, True)),
        ("王小明,甲乙有限公司", None, (None, None, True)),
        ("王小明/甲乙有限公司", None, (None, None, True)),
        ("王小明／甲乙有限公司", None, (None, None, True)),
        ("王小明；甲乙有限公司", None, (None, None, True)),
        ("股份有限公司", None, (None, None, True)),
        ("", "", (None, None, False)),
    ],
)
def test_only_a_companys_name_is_kept(zh, en, expected):
    assert tg.company_names(zh, en) == expected


# --- the file ----------------------------------------------------------------------


def test_parse_issue_by_hand():
    parsed = tg.parse_issue(ISSUE, 41, 11)
    assert [c.has_taiwan for c in parsed.cases] == [
        True,
        False,
        True,
        True,
        True,
        False,
        True,
    ]
    first, _japan, third, *_rest = parsed.cases
    assert (first.register_number, first.application_number) == (
        "01600001",
        "102000001",
    )
    assert first.filing_date == date(2013, 11, 5)
    assert (first.mark_type, first.service_mark) == ("0", False)
    assert first.classes == ("009", "035")
    assert (third.filing_date, third.application_number, third.classes) == (
        None,
        None,
        (),
    )
    assert tg.issue_counts(parsed) == {
        "cases": 7,
        "taiwan_cases": 5,
        "duplicates": 0,
        "other_dates": 0,
        "no_address_owners": 1,
        "no_address_companies": 1,
        "unread_addresses": 0,
        "withheld_company_word": 0,
        "unread_places": {},
        "problems": [],
    }
    assert not any(secret in repr(parsed) for secret in SECRETS)


def test_a_file_that_does_not_hold_together_is_refused():
    one = case("01600001", owner(PERSON_ZH, "臺北市", PERSON_EN))
    other = case("01600001", owner("甲乙有限公司", "臺北市"))
    broken = issue_xml([one]).replace("</AChinese>".encode(), b"", 1)
    for body, message in (
        (ISSUE[: len(ISSUE) // 2], "XML"),
        (broken, "XML"),
        (issue_xml([one], total=2), "total-count 2 but 1"),
        (issue_xml([one]).replace(b"total-count", b"count"), "no total-count"),
        (issue_xml([other, one]), "twice"),
        (b'<?xml version="1.0"?><!DOCTYPE a [<!ENTITY x "y">]><a/>', "entity"),
        (
            issue_xml([one.replace("<RegisterNo>01600001", "<RegisterNo>")]),
            "RegisterNo",
        ),
    ):
        with pytest.raises(pg.GazetteError, match=message) as raised:
            tg.parse_issue(body, 41, 11)
        assert not any(secret in str(raised.value) for secret in SECRETS)
    # A file of another issue: its dates are not the 卷期's.
    with pytest.raises(pg.GazetteError, match="2014-06-01, not the issue's 2014-06-16"):
        tg.parse_issue(ISSUE, 41, 12)


def test_an_address_of_no_known_form_is_counted():
    body = issue_xml(
        [
            case("01600001", owner("甲乙有限公司", "TAIWAN")),
            case("01600002", owner("甲乙有限公司", "R.O.C.")),
            case("01600003", owner("甲乙有限公司", "日本")),
            case("01600004", owner("甲乙有限公司", "")),
        ]
    )
    counts = tg.issue_counts(tg.parse_issue(body, 41, 11))
    assert (counts["unread_addresses"], counts["no_address_owners"]) == (2, 1)
    assert counts["taiwan_cases"] == 0


def test_a_record_twice_alike_is_one_and_an_odd_date_is_listed():
    body = issue_xml(
        [
            case("01600001", owner("甲乙有限公司", "臺北市")),
            case("01600001", owner("甲乙有限公司", "臺北市")),
            case("01600002", owner("甲乙有限公司", "某某鎮"), start="103.05.16"),
            case("01600003", owner("甲乙有限公司", "臺北市")),
        ]
    )
    parsed = tg.parse_issue(body, 41, 11)
    counts = tg.issue_counts(parsed)
    assert (counts["cases"], counts["duplicates"], counts["other_dates"]) == (3, 1, 1)
    assert counts["unread_places"] == {"某某鎮": 1}
    assert counts["problems"] == [
        "01600001 again, alike",
        "01600002: SDate 2014-05-16",
    ]


# --- fetch -------------------------------------------------------------------------


def test_fetch_stores_each_listed_issue_and_asks_none_again(tmp_path, raw_dir):
    body = issue_xml(
        [case("01900001", owner("甲乙有限公司", "臺北市"), start="107.06.01")]
    )
    client = FakeClient({OLD_PATH: ISSUE, NEW_PATH: body})
    client.reply = "426 Failure writing network stream."  # whole by its size
    listing = lambda: listing_of(OLD, NEW)  # noqa: E731
    result = run_fetch(tmp_path / "dir", client, listing)
    assert result["status"] == "success", result
    assert client.calls == [
        "CONNECT",
        *(f"{c} {p}" for p in (OLD_PATH, NEW_PATH) for c in ("SIZE", "MDTM", "RETR")),
    ]
    assert result["requests"] == 8  # the listing, CONNECT, 3 an issue
    assert result["stored_by_year"] == {"2014": 1, "2018": 1}
    assert result["listed"] == 2 and result["failed_count"] == 0
    entry = pg.read_manifest(tmp_path / "dir")["issues"][OLD]
    assert (entry["cases"], entry["taiwan_cases"]) == (7, 5)
    assert entry["announce_date"] == "2014-06-01"
    assert pg.read_capture(entry["payload_path"], entry["payload_sha256"]) == ISSUE

    again = FakeClient({})
    second = run_fetch(tmp_path / "dir", again, listing)
    assert again.calls == []
    assert (second["status"], second["kept"], second["requests"]) == ("success", 2, 1)


def test_fetch_filters_by_year_and_by_issue(tmp_path, raw_dir):
    listing = lambda: listing_of(OLD, NEW)  # noqa: E731
    client = FakeClient({OLD_PATH: ISSUE})
    assert run_fetch(tmp_path / "a", client, listing, last_year=2014)["downloaded"] == 1
    result = run_fetch(tmp_path / "b", client, listing, issues=[OLD, "041013"])
    assert result["downloaded"] == 1
    assert result["failed"] == {"041013": "not in the listing"}


def test_a_short_file_is_a_failure_and_is_asked_again(tmp_path, raw_dir):
    client = FakeClient({OLD_PATH: ISSUE})
    client.short[OLD_PATH] = 100
    result = run_fetch(tmp_path / "dir", client)
    assert (
        result["status"] == "partial" and "100 bytes received" in result["failed"][OLD]
    )
    assert not list(raw_dir.rglob("*.json*"))
    assert not (tmp_path / "dir" / pg.PARTIAL).exists()
    client.short.clear()
    assert run_fetch(tmp_path / "dir", client)["downloaded"] == 1


def test_five_failures_in_a_row_stop_the_run(tmp_path, raw_dir):
    labels = [f"0410{n:02d}" for n in range(1, 8)]
    result = run_fetch(tmp_path / "dir", FakeClient({}), lambda: listing_of(*labels))
    assert result["failed_count"] == 5 and "5 failures" in result["aborted"]
    # Files that arrive whole but are of another issue count too.
    files = {f"/ftp/TrademarkRegXMLB_{x}/RegContent.xml": ISSUE for x in labels}
    result = run_fetch(tmp_path / "b", FakeClient(files), lambda: listing_of(*labels))
    assert result["failed_count"] == 5 and "5 failures" in result["aborted"]


def test_a_stored_issue_resets_the_failures(tmp_path, raw_dir):
    labels = [f"0410{n:02d}" for n in range(1, 10)]
    body = issue_xml(
        [case("01600001", owner("甲乙有限公司", "臺北市"), start="103.03.01")]
    )
    # 期 5 (March 1st) is there, the four before it and the four after are not.
    client = FakeClient({"/ftp/TrademarkRegXMLB_041005/RegContent.xml": body})
    result = run_fetch(tmp_path / "dir", client, lambda: listing_of(*labels))
    assert (result["failed_count"], result["downloaded"]) == (8, 1)
    assert result["aborted"] is None


def test_a_reconnect_after_a_failure_keeps_the_interval(tmp_path, raw_dir):
    run_fetch(tmp_path / "dir", FakeClient({}), lambda: listing_of(OLD, NEXT))
    lines = (tmp_path / "dir" / pg.REQUEST_LOG).read_text().splitlines()
    sent = [json.loads(line) for line in lines]
    assert [r["command"] for r in sent] == ["GET", "CONNECT", "SIZE", "CONNECT", "SIZE"]
    at = [datetime.fromisoformat(r["at"]) for r in sent]
    gaps = [(b - a).total_seconds() for a, b in zip(at, at[1:])]
    assert min(gaps) >= pg.REQUEST_INTERVAL_SECONDS


def test_a_file_over_the_size_limit_is_not_asked_for(tmp_path, raw_dir, monkeypatch):
    monkeypatch.setattr(tg, "MAX_FILE_BYTES", len(ISSUE) - 1)
    client = FakeClient({OLD_PATH: ISSUE})
    result = run_fetch(tmp_path / "dir", client)
    assert "over" in result["failed"][OLD]
    assert client.calls == ["CONNECT", "SIZE " + OLD_PATH]


def test_the_listing_failing_asks_the_ftp_host_nothing(tmp_path, raw_dir):
    def down():
        raise OSError("503")

    client = FakeClient({OLD_PATH: ISSUE})
    result = run_fetch(tmp_path / "dir", client, down)
    assert result["status"] == "partial" and "503" in result["failed"]["listing"]
    assert client.calls == []


def test_fetch_stops_on_little_free_space_and_at_max_requests(tmp_path, raw_dir):
    client = FakeClient({OLD_PATH: ISSUE})
    result = run_fetch(tmp_path / "dir", client, free=pg.MIN_FREE_BYTES - 1)
    assert "free space" in result["aborted"] and client.calls == []
    result = run_fetch(tmp_path / "dir", client, max_requests=3)
    assert result["requests"] == 3 and "--max-requests" in result["aborted"]
    assert client.calls == ["CONNECT", "SIZE " + OLD_PATH]


def test_fetch_paces_and_waits_out_the_quiet_times(tmp_path, raw_dir):
    clock = Clock()
    run_fetch(tmp_path / "a", FakeClient({OLD_PATH: ISSUE}), clock=clock)
    assert clock.slept == [pg.REQUEST_INTERVAL_SECONDS] * 4
    # Taipei 11:46: a file started now could run into 11:50, so it waits for 12:10.
    clock = Clock(MORNING + timedelta(minutes=46))
    client = FakeClient({OLD_PATH: ISSUE})
    assert run_fetch(tmp_path / "b", client, clock=clock)["downloaded"] == 1
    lines = (tmp_path / "b" / pg.REQUEST_LOG).read_text().splitlines()
    sent = {r["command"]: r["at"] for r in map(json.loads, lines)}
    assert sent["SIZE"] < "2026-12-12T03:50"
    assert sent["RETR"] >= "2026-12-12T04:10"
    # The connection is closed for the wait and made again after it.
    assert client.calls.count("CONNECT") == 2


# --- apply -------------------------------------------------------------------------


def rows_in(db) -> dict[tuple[str, int], TrademarkRegistration]:
    return {
        (r.register_number, r.owner_seq): r
        for r in db.scalars(select(TrademarkRegistration))
    }


def test_apply_writes_the_taiwan_registrations_by_hand(fetched, factory):
    directory, names = fetched
    with factory() as db:
        result = tg.apply(db, directory, name_map=names)
        assert result["status"] == "success", result
        # 1 + 2 + 0 + 1 + 1 companies of the five registrations with an owner in
        # Taiwan: none of the persons, so nothing of 01600004.
        assert (result["inserted"], result["changed"], result["requests"]) == (5, 5, 0)
        ids = {i.symbol: i.id for i in db.scalars(select(Instrument))}
        rows = rows_in(db)
        assert sorted(rows) == [
            ("01600001", 1),
            ("01600003", 1),
            ("01600003", 2),
            ("01600005", 1),
            ("01600007", 1),
        ]
        own = rows[("01600001", 1)]
        assert (own.instrument_id, own.parent_instrument_id) == (ids["1111"], None)
        assert (own.match_method, own.match_basis) == ("exact", "listing")
        assert (own.owner_name_zh, own.owner_name_en, own.owner_region) == (
            "甲乙科技股份有限公司",
            "JIAYI TECH CO., LTD.",
            "臺北市",
        )
        assert (own.class_count, own.classes, own.owner_count) == (2, "009,035", 2)
        # Sessions on 06-03 and 06-04: the second after 06-01 is 06-04.
        assert own.available_date == date(2014, 6, 4)
        assert own.announce_date == own.data_as_of == date(2014, 6, 1)
        assert own.source == "tipo_trademark_gazette"
        raw = db.get(RawPayload, own.raw_payload_id)
        assert (raw.source, raw.endpoint) == ("tipo", pg.file_url(OLD_PATH))
        subsidiary = rows[("01600003", 1)]
        assert (subsidiary.instrument_id, subsidiary.parent_instrument_id) == (
            None,
            ids["1111"],
        )
        # What the file lacks is NULL, never 0.
        assert (subsidiary.class_count, subsidiary.classes) == (None, None)
        assert (subsidiary.filing_date, subsidiary.application_number) == (None, None)
        assert rows[("01600007", 1)].instrument_id is None
        run = db.scalar(select(IngestionRun))
        assert run.request_key == "trademark_gazette:041011"
        assert (run.status, run.records) == ("success", 5)
        assert {k: run.metadata_json[k] for k in tg.OUTCOMES} == {
            "matched": 1,
            "subsidiary": 1,
            "ambiguous": 1,
            "unmatched": 2,  # 大同, and the foreign co-owner
            "no_instrument": 0,
            "withheld": 3,
            "no_name": 0,
        }
        assert run.metadata_json["taiwan_cases"] == 5
        assert result["years"]["2014"]["withheld"] == 3

        again = tg.apply(db, directory, name_map=names)
        assert (again["changed"], again["done_before"]) == (0, 1)
        assert len(rows_in(db)) == 5


def test_no_persons_name_is_written_anywhere(
    fetched, factory, tmp_path, caplog, capsys
):
    directory, names = fetched
    with factory() as db:
        result = tg.apply(db, directory, name_map=names)
        tables = inspect(db.get_bind()).get_table_names()
        dump = "".join(
            repr(db.execute(text(f'SELECT * FROM "{table}"')).all()) for table in tables
        )
    printed = capsys.readouterr()
    everything = "".join(
        [
            dump,
            json.dumps(result, ensure_ascii=False),
            (directory / pg.MANIFEST).read_text("utf-8"),
            (directory / pg.REQUEST_LOG).read_text("utf-8"),
            caplog.text,
            printed.out,
            printed.err,
        ]
    )
    assert "甲乙科技股份有限公司" in everything
    # Nor the numbers of the registrations persons alone own.
    hidden = (*SECRETS, "01600002", "01600004")
    assert [secret for secret in hidden if secret in everything] == []


def test_a_persons_registration_is_counted_and_has_no_row(tmp_path, factory):
    body = issue_xml(
        [
            case("01600001", owner(PERSON_ZH, "臺北市") + owner(PERSON_SHOP, "臺北市")),
            # The person first: the company keeps its place in the file.
            case(
                "01600002",
                owner(PERSON_ZH, "臺北市") + owner("大同有限公司", "臺北市"),
            ),
            case("01600003", owner("", "臺北市")),
        ]
    )
    directory = tmp_path / "dir"
    run_fetch(directory, FakeClient({OLD_PATH: body}))
    with factory() as db:
        names = write_map(tmp_path / "name_map.json")
        assert tg.apply(db, directory, name_map=names)["inserted"] == 1
        [row] = rows_in(db).values()
        assert (row.register_number, row.owner_seq, row.owner_count) == (
            "01600002",
            2,
            2,
        )
        counts = db.scalar(select(IngestionRun)).metadata_json
        assert (counts["taiwan_cases"], counts["rows"]) == (3, 1)
        assert (counts["withheld"], counts["no_name"]) == (3, 1)


def test_a_persons_registration_number_is_not_in_problems_or_errors():
    person = case("01600001", owner(PERSON_ZH, "臺北市"))
    odd = case("01600002", owner(PERSON_ZH, "臺北市"), start="103.05.16")
    parsed = tg.parse_issue(
        issue_xml([person, person, odd, case("01600003", owner("", "臺北市"))]), 41, 11
    )
    assert parsed.problems == [
        "a registration with no company owner again, alike",
        "a registration with no company owner: SDate 2014-05-16",
    ]
    changed = person.replace("臺北市", "高雄市")
    with pytest.raises(pg.GazetteError, match="twice") as raised:
        tg.parse_issue(issue_xml([person, changed]), 41, 11)
    assert "01600001" not in str(raised.value)


def test_the_available_date_is_filled_later_with_no_request(fetched, factory):
    directory, names = fetched
    with factory() as db:
        db.execute(MarketBar.__table__.delete())
        db.commit()
        assert tg.apply(db, directory, name_map=names)["pending_available"] == [OLD]
        assert {r.available_date for r in rows_in(db).values()} == {None}
        add_bars(db)
        second = tg.apply(db, directory, name_map=names)
        assert (second["updated"], second["pending_available"]) == (5, [])
        assert {r.available_date for r in rows_in(db).values()} == {date(2014, 6, 4)}


def test_rematch_follows_a_changed_map(fetched, factory, tmp_path):
    directory, names = fetched
    with factory() as db:
        tg.apply(db, directory, name_map=names)
        write_map(names, 大同有限公司="2222")
        assert tg.apply(db, directory, name_map=names)["changed"] == 0
        before = db.scalar(select(IngestionRun)).metadata_json
        result = tg.apply(db, directory, name_map=names, rematch=True)
        assert result["rematched"] == 1
        db.expire_all()
        other = db.scalar(select(Instrument.id).where(Instrument.symbol == "2222"))
        assert rows_in(db)[("01600005", 1)].instrument_id == other
        # The run's counts follow: 大同 is matched now; the rest stays.
        assert (before["matched"], before["unmatched"]) == (1, 2)
        assert db.scalar(select(IngestionRun)).metadata_json == {
            **before,
            "matched": 2,
            "unmatched": 1,
        }


def test_an_issue_that_fails_leaves_the_others_written(fetched, factory, tmp_path):
    directory, names = fetched
    body = issue_xml(
        [case("01600009", owner("甲乙有限公司", "臺北市"), start="103.06.16")]
    )
    run_fetch(directory, FakeClient({NEXT_PATH: body}), lambda: listing_of(OLD, NEXT))
    manifest = pg.read_manifest(directory)
    good = manifest["issues"][OLD]["payload_sha256"]
    manifest["issues"][OLD]["payload_sha256"] = "0" * 64
    pg.write_manifest(directory, manifest)
    with factory() as db:
        result = tg.apply(db, directory, name_map=names)
        assert (result["status"], list(result["failed"])) == ("partial", [OLD])
        assert list(rows_in(db)) == [("01600009", 1)]
        states = dict(
            db.execute(select(IngestionRun.request_key, IngestionRun.status)).all()
        )
        assert states == {
            "trademark_gazette:041011": "failed",
            "trademark_gazette:041012": "success",
        }
        manifest["issues"][OLD]["payload_sha256"] = good
        pg.write_manifest(directory, manifest)
        assert tg.apply(db, directory, name_map=names)["inserted"] == 5


def test_the_fallback_upgrade_makes_the_same_table(tmp_path, monkeypatch):
    from app import migrations

    def table_of(name):
        engine = create_engine(f"sqlite:///{tmp_path / name}")
        enable_sqlite_foreign_keys(engine)
        try:
            migrations.upgrade_database(engine)
            found = inspect(engine)
            table = TrademarkRegistration.__tablename__
            with engine.connect() as connection:
                marked = (
                    connection.exec_driver_sql(
                        "SELECT count(*) FROM sqlite_master WHERE name='schema_migrations'"
                    ).scalar()
                    and connection.exec_driver_sql(
                        "SELECT count(*) FROM schema_migrations"
                        f" WHERE version LIKE '%\\_{table}' ESCAPE '\\'"
                    ).scalar()
                )
            return marked, (
                [
                    (c["name"], str(c["type"]), c["nullable"])
                    for c in found.get_columns(table)
                ],
                sorted(
                    (i["name"], i["column_names"]) for i in found.get_indexes(table)
                ),
                found.get_unique_constraints(table),
                sorted(
                    (f["constrained_columns"], f["referred_table"])
                    for f in found.get_foreign_keys(table)
                ),
            )
        finally:
            engine.dispose()

    _marked, by_alembic = table_of("alembic.db")
    monkeypatch.setattr(migrations, "ALEMBIC_CONFIG_PATH", tmp_path / "absent.ini")
    marked, by_fallback = table_of("fallback.db")
    assert marked == 1
    assert by_fallback == by_alembic


def test_apply_needs_the_name_map(fetched, factory, tmp_path):
    with factory() as db, pytest.raises(pg.Refused, match="name-map"):
        tg.apply(db, fetched[0], name_map=tmp_path / "none.json")


def test_the_cli_holds_maintenance_for_apply_only_and_refuses_off_research(
    tmp_path, monkeypatch, capsys
):
    from worker import cli

    def args(command):
        return argparse.Namespace(
            command="trademark-gazette", trademark_gazette_command=command
        )

    assert cli.maintenance_guarded(args("apply")) == "trademark-gazette apply"
    assert cli.maintenance_guarded(args("fetch")) is None
    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    (tmp_path / "stock.db").write_bytes(b"")
    for command, runner in (("fetch", tg.run_fetch), ("apply", tg.run_apply)):
        assert runner(None, db_path=tmp_path / "stock.db")["status"] == "refused"
        monkeypatch.setattr("sys.argv", ["worker.cli", "trademark-gazette", command])
        with pytest.raises(SystemExit) as stopped:
            cli.main()
        assert stopped.value.code == 2
        assert json.loads(capsys.readouterr().out)["status"] == "refused"


def test_the_cli_passes_the_options(tmp_path, monkeypatch, capsys):
    from worker import cli

    got = {}
    monkeypatch.setattr(cli, "research_command_refusal", lambda _a: None)
    monkeypatch.setattr(
        cli,
        "run_trademark_fetch",
        lambda directory, **kw: got.update(kw) or {"status": "success"},
    )
    monkeypatch.setattr(
        "sys.argv",
        "worker.cli trademark-gazette fetch --first-year 2014 --issue 041011".split(),
    )
    cli.main()
    capsys.readouterr()
    assert (got["first_year"], got["issues"]) == (2014, ["041011"])
