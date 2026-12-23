"""US patents (PatentsView's final release) into the research DB (Issue #1747).

The TSVs are made up in the release's shape (#1641 回報 7838978514): no name or
number of the source is in this file.  The expected values are counted by hand
from ``FILES`` below.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, inspect, select, text
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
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
from worker import patent_gazette as pg
from worker import sources
from worker import us_patents as us

# Taipei 2026-12-23 09:00: outside the quiet times.
MORNING = datetime(2026, 12, 23, 1, 0, tzinfo=timezone.utc)

# Grant dates are Tuesdays.  L1 is in Taiwan, L2 in the US, L3 in China.
#
# 100  2015-06-02  A Tech (TW)                         kept: company 1111
# 200  2015-06-09  Institute (TW) and B Inc (US)       kept: Taiwan, unmatched
# 300  2016-01-05  A Tech (CN)                         kept: company 1111 by name
# 400  2016-01-05  Other Corp (US)                     not kept; cites 100
# 500  2016-01-12  ABC (CN), a short name              not kept
# 600  2016-01-12  A Tech (TW), withdrawn              not kept
# D70  1990-05-01  a person (TW)                       kept: before the sessions
# 800  2014-12-30  Sub Ltd (TW)                        kept: subsidiary of 1111
# 50, 60           cited patents, granted before
PATENTS = [
    ("patent_id", "patent_type", "patent_date", "patent_title", "withdrawn"),
    ("100", "utility", "2015-06-02", 'a "quoted" title', "0"),
    ("200", "utility", "2015-06-09", "t", "0"),
    ("300", "reissue", "2016-01-05", "t", "0"),
    ("400", "utility", "2016-01-05", "t", "0"),
    ("500", "utility", "2016-01-12", "t", "0"),
    ("600", "utility", "2016-01-12", "t", "1"),
    ("D70", "design", "1990-05-01", "t", "0"),
    ("800", "utility", "2014-12-30", "t", "0"),
    ("50", "utility", "2001-01-02", "t", "0"),
    ("60", "utility", "2001-01-02", "t", "0"),
]
LOCATIONS = [
    ("location_id", "disambig_city", "disambig_country"),
    ("L1", "Hsinchu", "TW"),
    ("L2", "Reno", "US"),
    ("L3", "Suzhou", "CN"),
]
ASSIGNEES = [
    (
        "patent_id",
        "assignee_sequence",
        "assignee_id",
        "disambig_assignee_individual_name_last",
        "disambig_assignee_organization",
        "assignee_type",
        "location_id",
    ),
    ("200", "1", "u-b", "", "B Inc.", "2", "L2"),
    ("100", "0", "u-a", "", "A TECH CO., LTD.", "3", "L1"),
    ("200", "0", "u-i", "", "The Institute", "3", "L1"),
    ("300", "0", "u-a", "", "A-Tech Corporation", "3", "L3"),
    ("400", "0", "u-o", "", "Other Corp.", "2", "L2"),
    ("500", "0", "u-c", "", "ABC Inc.", "2", "L3"),
    ("600", "0", "u-a", "", "A TECH CO., LTD.", "3", "L1"),
    ("D70", "0", "u-p", "Wang", "", "5", "L1"),
    ("800", "0", "u-s", "", "Sub Ltd", "3", "L1"),
]
CITATIONS = [
    (
        "patent_id",
        "citation_sequence",
        "citation_patent_id",
        "citation_date",
        "citation_category",
    ),
    ("100", "0", "50", "2001-01-01", "cited by examiner"),
    ("100", "1", "60", "2001-01-01", ""),
    ("100", "2", "50", "2001-01-01", "cited by applicant"),  # 50 again
    ("300", "0", "100", "2015-06-01", "cited by other"),  # both kept
    ("400", "0", "100", "2015-06-01", "cited by applicant"),  # forward only
    ("400", "1", "60", "2001-01-01", ""),  # neither kept
    ("600", "0", "100", "2015-06-01", ""),  # the citing patent is withdrawn
]
CPC_HEADER = ("patent_id", "cpc_sequence", "cpc_section", "cpc_subclass", "cpc_group")
CPC_CURRENT = [
    CPC_HEADER,
    ("100", "2", "H", "H01L", "H01L23/00"),
    ("100", "0", "H", "H01L", "H01L21/00"),
    ("100", "1", "G", "G06F", "G06F1/00"),
    ("300", "0", "H", "H04W", "H04W4/00"),
    ("400", "0", "A", "A61K", "A61K8/00"),  # neither kept nor cited by a kept one
    ("50", "0", "B", "B60R", "B60R1/00"),  # cited by a kept one
]
CPC_AT_ISSUE = [
    CPC_HEADER,
    ("100", "0", "H", "H01L", "H01L21/00"),  # G06F came later: reclassified
    ("300", "0", "H", "H04W", "H04W4/02"),  # the same subclass
]
FILES = {
    us.LOCATIONS: LOCATIONS,
    us.PATENTS: PATENTS,
    us.ASSIGNEES: ASSIGNEES,
    us.CITATIONS: CITATIONS,
    us.CPC_CURRENT: CPC_CURRENT,
    us.CPC_AT_ISSUE: CPC_AT_ISSUE,
}


def tsv(rows) -> str:
    return "".join(
        "\t".join('"' + v.replace('"', '""') + '"' for v in row) + "\n" for row in rows
    )


@pytest.fixture
def bodies(tmp_path) -> dict[str, bytes]:
    made = {}
    for name, rows in FILES.items():
        path = tmp_path / f"made-{name}"
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(name.removesuffix(".zip"), tsv(rows))
        made[name] = path.read_bytes()
    return made


class FakeHost:
    def __init__(self, bodies: dict[str, bytes]) -> None:
        self.bodies = dict(bodies)
        self.calls: list[tuple[str, int]] = []
        self.cut: dict[str, int] = {}
        self.listed = {
            "entries": [
                {
                    "key": name,
                    "size": len(body),
                    "checksum": "md5:" + hashlib.md5(body).hexdigest(),
                }
                for name, body in bodies.items()
            ]
            + [{"key": "other.pdf", "size": 1, "checksum": "md5:x"}]
        }

    def listing(self):
        self.calls.append(("listing", 0))
        return self.listed

    def download(self, url: str, start: int):
        name = url.split("/")[-2]
        self.calls.append((name, start))
        body = self.bodies[name][start:]
        if name in self.cut:
            yield body[: self.cut[name]]
            raise OSError("connection reset")
        yield body


class Clock:
    def __init__(self, start: datetime = MORNING) -> None:
        self.moment, self.tick = start, 0.0

    def now(self) -> datetime:
        return self.moment

    def sleep(self, seconds: float) -> None:
        self.moment += timedelta(seconds=seconds)
        self.tick += seconds

    def monotonic(self) -> float:
        return self.tick


def run_fetch(directory, host, clock=None, free=50 * 1024**3, **kw):
    clock = clock or Clock()
    return us.fetch(
        directory,
        host=host,
        now=clock.now,
        sleep=clock.sleep,
        monotonic=clock.monotonic,
        free_bytes=free if callable(free) else lambda _p: free,
        **kw,
    )


@pytest.fixture
def factory(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    engine = create_engine(f"sqlite:///{tmp_path / 'research.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    maker = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with maker() as db:
        seed(db)
    yield maker
    engine.dispose()


SESSIONS = [
    date(2014, 12, 29),
    date(2014, 12, 31),
    date(2015, 1, 5),
    date(2015, 6, 3),
    date(2015, 6, 4),
    date(2015, 6, 10),
    date(2015, 6, 12),
    date(2016, 1, 6),
    date(2016, 1, 7),
]


def seed(db) -> None:
    """1111 with bars; its 智慧局 grants under 甲 (A TECH), 丙 its subsidiary
    (SUB), and 2222 under 乙 (ABC)."""

    ids = {}
    for symbol in ("1111", "2222"):
        row = Instrument(
            market="TW",
            exchange="TWSE",
            symbol=symbol,
            name=symbol,
            instrument_type="stock",
            status="active",
        )
        db.add(row)
        db.flush()
        ids[symbol] = row.id
    for day in SESSIONS:
        db.add(
            MarketBar(
                instrument_id=ids["1111"],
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
    raw = RawPayload(source="tipo", endpoint="x", payload_path="x", sha256="0" * 64)
    db.add(raw)
    db.flush()
    for number, (zh, en, own, parent) in enumerate(
        [
            ("甲", "A Tech Co., Ltd.", ids["1111"], None),
            ("甲", "A-TECH CO LTD", ids["1111"], None),
            ("乙", "ABC CORP.", ids["2222"], None),
            ("丙公司", "SUB LTD.", None, ids["1111"]),
            ("丁", "INSTITUTE", None, None),
        ]
    ):
        db.add(
            PatentGrant(
                volume=42,
                issue=1,
                announce_date=date(2015, 1, 1),
                certificate_number=f"I{number}",
                applicant_count=1,
                applicant_seq=1,
                applicant_name_zh=zh,
                applicant_name_en=en,
                applicant_country="TW",
                instrument_id=own,
                parent_instrument_id=parent,
                match_method="exact" if own or parent else None,
                available_rule="second_session_after_announce",
                source="tipo_patent_gazette",
                raw_payload_id=raw.id,
                data_as_of=date(2015, 1, 1),
                collected_at=datetime(2026, 12, 13),
            )
        )
    db.commit()


def zh_entry(name, symbol, start=None, end=None, relation="self"):
    return pg.NameEntry(name, symbol, start, end, "exact", relation, "xbrl")


CHINESE = [
    zh_entry("甲", "1111"),
    zh_entry("乙", "2222"),
    zh_entry("丙公司", "1111", date(2014, 1, 1), date(2015, 6, 30), "subsidiary"),
]


def write_map(directory, factory, manual=None, chinese=CHINESE):
    source = directory.parent / "name_map.json"
    source.write_text(json.dumps({"entries": [e.to_json() for e in chinese]}))
    path = None
    if manual is not None:
        path = directory.parent / "manual.json"
        path.write_text(json.dumps(manual))
    with factory() as db:
        return us.write_name_map(db, directory, source, path)


@pytest.fixture
def ready(tmp_path, bodies, factory):
    """The six zips and the name map of the fixture."""

    directory = tmp_path / "us"
    assert run_fetch(directory, FakeHost(bodies))["status"] == "success"
    write_map(directory, factory)
    return directory


def apply(factory, directory, **kw):
    with factory() as db:
        return us.apply(db, directory, free_bytes=lambda _p: 50 * 1024**3, **kw)


# --- fetch -------------------------------------------------------------------------


def test_fetch_keeps_the_checksums_and_asks_nothing_again(tmp_path, bodies):
    host, clock = FakeHost(bodies), Clock()
    result = run_fetch(tmp_path / "us", host, clock)
    assert (result["status"], result["requests"]) == ("success", 7)
    assert host.calls == [("listing", 0)] + [(name, 0) for name in us.FILES]
    # Seven requests, ten seconds between two.
    assert clock.tick == 60
    manifest = json.loads((tmp_path / "us" / "manifest.json").read_text())
    assert manifest["doi"] == "10.5281/zenodo.15783125"
    entry = manifest["files"][us.PATENTS]
    body = bodies[us.PATENTS]
    assert entry["size"] == len(body)
    assert entry["md5"] == hashlib.md5(body).hexdigest()
    assert entry["sha256"] == hashlib.sha256(body).hexdigest()
    assert entry["fetched_at"].startswith("2026-12-23T01:00")
    again = FakeHost(bodies)
    result = run_fetch(tmp_path / "us", again)
    assert (result["requests"], again.calls) == (0, [])


def test_a_cut_file_stops_the_run_and_goes_on_from_there(tmp_path, bodies):
    host = FakeHost(bodies)
    host.cut[us.PATENTS] = 10
    result = run_fetch(tmp_path / "us", host)
    assert result["status"] == "partial"
    assert list(result["failed"]) == [us.PATENTS]
    assert host.calls[-1] == (us.PATENTS, 0)  # nothing after the failure
    assert not (tmp_path / "us" / us.PATENTS).exists()
    host = FakeHost(bodies)
    assert run_fetch(tmp_path / "us", host)["status"] == "success"
    assert host.calls[0] == (us.PATENTS, 10)
    assert (tmp_path / "us" / us.PATENTS).read_bytes() == bodies[us.PATENTS]


def test_a_file_with_another_md5_is_not_kept(tmp_path, bodies):
    host = FakeHost(bodies)
    body = bodies[us.LOCATIONS]
    host.bodies[us.LOCATIONS] = bytes([body[0] ^ 1]) + body[1:]
    result = run_fetch(tmp_path / "us", host)
    assert "MD5" in result["failed"][us.LOCATIONS]
    assert not list((tmp_path / "us").glob("*.zip*"))


def test_fetch_stops_on_little_free_space(tmp_path, bodies, monkeypatch):
    host = FakeHost(bodies)
    result = run_fetch(tmp_path / "us", host, free=9 * 1024**3 - 1)
    assert (list(result["failed"]), host.calls) == (["disk"], [])
    # Under 5 GiB on the way: the file's bytes stay for the next run.
    monkeypatch.setattr(us, "CHECK_EVERY_BYTES", 1)
    left = iter([9 * 1024**3])
    result = run_fetch(tmp_path / "us", host, free=lambda _p: next(left, 4 * 1024**3))
    assert "5 GiB" in result["failed"][us.LOCATIONS]
    assert (tmp_path / "us" / f"{us.LOCATIONS}.part").stat().st_size > 0


@pytest.mark.parametrize(
    "taipei, seconds, expected",
    [
        ((20, 0), 4500, 0),  # ends at 21:15
        ((20, 0), 4501, 3.5 * 3600),  # to 23:30
        ((21, 15), 0.1, 2.25 * 3600),
        ((23, 30), 10800, 0),
        ((9, 0), 10800, 0),
    ],
)
def test_a_download_never_runs_into_the_daily(taipei, seconds, expected):
    moment = datetime(2026, 12, 23, *taipei, tzinfo=timezone(timedelta(hours=8)))
    assert us.daily_wait(moment, seconds) == expected


def test_fetch_waits_out_an_even_hour(tmp_path, bodies):
    clock = Clock(datetime(2026, 12, 23, 1, 55, tzinfo=timezone.utc))  # 09:55
    run_fetch(tmp_path / "us", FakeHost(bodies), clock)
    first = json.loads((tmp_path / "us" / "requests.jsonl").read_text().splitlines()[0])
    assert first["at"].startswith("2026-12-23T02:10")


def test_the_file_list_must_have_every_file(bodies):
    listed = FakeHost(bodies).listed
    listed["entries"] = [e for e in listed["entries"] if e["key"] != us.CITATIONS]
    with pytest.raises(us.UsPatentError, match="g_us_patent_citation"):
        us.parse_listing(listed)


def test_the_host_learns_nothing_of_who_asks():
    with us.Host()._client() as client:
        assert client.headers["User-Agent"] == "python-httpx"
        assert not client.follow_redirects


# --- the name map --------------------------------------------------------------------


@pytest.mark.parametrize(
    "name, key",
    [
        ("A TECH CO., LTD.", "ATECH"),
        ("A-Tech Corporation", "ATECH"),
        ("The Foo & Bar Company Limited", "FOOANDBAR"),
        ("ＡＢＣ Inc", "ABC"),
        ("Co., Ltd.", ""),
        ("Incoterm Corp", "INCOTERM"),
        (None, ""),
    ],
)
def test_english_key(name, key):
    assert us.english_key(name) == key


def test_the_map_bridges_with_the_days_of_the_chinese_name(tmp_path, factory):
    directory = tmp_path / "us"
    result = write_map(directory, factory)
    data = json.loads((directory / us.NAME_MAP).read_text())
    assert [
        (e["name"], e["symbol"], e["valid_from"], e["valid_to"], e["relation"])
        for e in data["entries"]
    ] == [
        ("ABC", "2222", None, None, "self"),
        ("ATECH", "1111", None, None, "self"),
        ("SUB", "1111", "2014-01-01", "2015-06-30", "subsidiary"),
    ]
    assert data["taiwan_only"] == ["ABC", "SUB"]  # four letters or fewer
    assert result["names_of_two_companies"] == 0
    assert "review" not in result  # no zips there


def test_the_manual_section_and_a_name_of_two_companies(tmp_path, factory):
    manual = {
        "patent_grants": [{"name": "甲", "exclude": True}],  # the other section
        "us_patents": [
            {"name": "ABC Corp", "exclude": True},
            {"name": "ABC Ltd", "symbol": "1111"},
            {"name": "A Tech", "symbol": "2222"},
            {"name": "Foo Trading", "taiwan_only": True},
        ],
    }
    write_map(tmp_path / "us", factory, manual)
    data = json.loads((tmp_path / "us" / us.NAME_MAP).read_text())
    names = us.UsNameMap.of(data)
    day = date(2015, 6, 2)
    assert names.match("ABC", day).symbol == "1111"
    assert names.match("A TECH INC", day) == "ambiguous"
    assert data["names_of_two_companies"] == {"ATECH": ["1111", "2222"]}
    assert data["taiwan_only"] == ["FOOTRADING", "SUB"]  # ABC is a hand entry
    with pytest.raises(pg.Refused, match="9999"):
        write_map(
            tmp_path / "us", factory, {"us_patents": [{"name": "X", "symbol": "9999"}]}
        )


def test_a_manual_list_is_the_gazettes_alone(tmp_path):
    path = tmp_path / "manual.json"
    path.write_text(json.dumps([{"name": "甲"}]))
    assert pg.manual_items(path) == [{"name": "甲"}]
    assert pg.manual_items(path, "us_patents") == []


def test_the_review_lists_the_names_before_anything_is_written(ready, factory):
    review = json.loads((ready / us.REVIEW).read_text())
    assert sorted(review["matched"]) == [
        ["A TECH CO., LTD.", "TW", "1111", "matched", 1],
        ["Sub Ltd", "TW", "1111", "subsidiary", 1],
    ]
    assert review["matched_outside_taiwan"] == [
        ["A-Tech Corporation", "CN", "1111", "matched", 1]
    ]
    assert review["unmatched_in_taiwan"] == [["The Institute", "unmatched", 1]]
    with factory() as db:
        assert set(us.table_counts(db).values()) == {0}


def test_a_company_itself_matches_at_home_its_subsidiary_anywhere(tmp_path, factory):
    places = ["US", "JP", "BM", "CN", "HK", "KY", "VG", "SG", "", "TW"]
    head = {
        us.LOCATIONS: [LOCATIONS[0], *((f"P{c}", "x", c) for c in places)],
        us.PATENTS: [PATENTS[0]],
        us.ASSIGNEES: [ASSIGNEES[0]],
    }
    # Self as 1 + place, subsidiary as 2 + place; 130 has no location at all.
    for number, name, location in [
        *((str(100 + i), "A TECH INC.", f"P{c}") for i, c in enumerate(places)),
        *((str(200 + i), "SUB WORKS LTD.", f"P{c}") for i, c in enumerate(places)),
        ("130", "A TECH INC.", ""),
    ]:
        head[us.PATENTS].append((number, "utility", "2015-06-02", "t", "0"))
        head[us.ASSIGNEES].append((number, "0", "u", "", name, "2", location))
    directory = tmp_path / "us"
    directory.mkdir()
    for name, rows in head.items():
        with zipfile.ZipFile(directory / name, "w") as archive:
            archive.writestr(name.removesuffix(".zip"), tsv(rows))
    manual = {
        "us_patents": [
            {"name": "Sub Works", "symbol": "1111", "relation": "subsidiary"}
        ]
    }
    write_map(directory, factory, manual)
    names = us.UsNameMap.of(json.loads((directory / us.NAME_MAP).read_text()))
    with factory() as db:
        chosen = us.select_patents(directory, names, pg.Instruments(db))
    outcomes = {p: rows[0].outcome for p, rows in chosen.assignees.items()}
    # US, JP and BM (100 to 102) are left out: another company's name.
    assert outcomes == {
        **{str(n): "matched" for n in (*range(103, 110), 130)},
        **{str(n): "subsidiary" for n in range(200, 210)},
    }
    assert chosen.counts["foreign_names_left_out"] == 3


# --- apply ---------------------------------------------------------------------------


def test_apply_writes_the_kept_patents_by_hand(ready, factory):
    result = apply(factory, ready)
    assert result["status"] == "success"
    assert result["rows"] == {
        "us_patents": 5,
        "us_patent_assignees": 6,
        "us_patent_classes": 4,
        "us_patent_citations": 4,
    }
    with factory() as db:
        patents = {p.patent_id: p for p in db.scalars(select(UsPatent))}
        assert {
            k: (p.patent_date, p.patent_type, p.available_date, p.available_rule)
            for k, p in patents.items()
        } == {
            # Two sessions after the grant: 06-03, 06-04.
            "100": (
                date(2015, 6, 2),
                "utility",
                date(2015, 6, 4),
                "second_session_after_grant",
            ),
            "200": (
                date(2015, 6, 9),
                "utility",
                date(2015, 6, 12),
                "second_session_after_grant",
            ),
            "300": (
                date(2016, 1, 5),
                "reissue",
                date(2016, 1, 7),
                "second_session_after_grant",
            ),
            "800": (
                date(2014, 12, 30),
                "utility",
                date(2015, 1, 5),
                "second_session_after_grant",
            ),
            "D70": (date(1990, 5, 1), "design", None, "before_first_session"),
        }
        assert patents["100"].source == "patentsview_zenodo_20241231"
        assert patents["100"].data_as_of == date(2024, 12, 31)
        own = db.scalar(select(Instrument.id).where(Instrument.symbol == "1111"))
        assert [
            (
                a.patent_id,
                a.assignee_sequence,
                a.organization,
                a.country,
                a.instrument_id,
                a.parent_instrument_id,
                a.match_basis,
            )
            for a in db.scalars(
                select(UsPatentAssignee).order_by(
                    UsPatentAssignee.patent_id, UsPatentAssignee.assignee_sequence
                )
            )
        ] == [
            ("100", 0, "A TECH CO., LTD.", "TW", own, None, "patent_grants"),
            ("200", 0, "The Institute", "TW", None, None, None),
            ("200", 1, "B Inc.", "US", None, None, None),
            ("300", 0, "A-Tech Corporation", "CN", own, None, "patent_grants"),
            ("800", 0, "Sub Ltd", "TW", None, own, "patent_grants"),
            ("D70", 0, None, "TW", None, None, None),  # a person: no name kept
        ]
        raw = db.get(RawPayload, patents["100"].raw_payload_id)
        assert raw.endpoint == us.file_url(us.PATENTS)
        assert raw.data_as_of == "2024-12-31"
    assert result["years"]["2015"] == {
        "patents": 2,
        "tw_patents": 2,
        "tw_rows": 2,
        "tw_matched": 1,
        "tw_unmatched": 1,
    }
    assert result["years"]["2016"] == {
        "patents": 1,
        "tw_patents": 0,
        "foreign_matched": 1,
    }
    assert result["years"]["1990"]["tw_person"] == 1
    assert result["years"]["2014"]["tw_subsidiary"] == 1


def test_citations_go_both_ways_and_count_up_to_a_day(ready, factory):
    result = apply(factory, ready)
    with factory() as db:
        assert db.execute(
            select(
                UsPatentCitation.patent_id,
                UsPatentCitation.cited_patent_id,
                UsPatentCitation.citation_category,
                UsPatentCitation.citing_date,
            ).order_by(UsPatentCitation.patent_id, UsPatentCitation.cited_patent_id)
        ).all() == [
            ("100", "50", "cited by examiner", date(2015, 6, 2)),
            ("100", "60", None, date(2015, 6, 2)),
            ("300", "100", "cited by other", date(2016, 1, 5)),
            ("400", "100", "cited by applicant", date(2016, 1, 5)),
        ]

        def cited_by(day):
            return db.scalar(
                select(func.count())
                .select_from(UsPatentCitation)
                .where(
                    UsPatentCitation.cited_patent_id == "100",
                    UsPatentCitation.citing_date <= day,
                )
            )

        assert (cited_by(date(2016, 1, 4)), cited_by(date(2016, 1, 5))) == (0, 2)
    counts = result["counts"]
    # 100 cites three times (50 twice), 300 once; 300 and 400 cite 100.
    assert (counts["backward"], counts["forward"]) == (4, 2)
    assert counts["citation_rows_repeated"] == 1
    assert counts["citing_patent_without_date"] == 1
    assert counts["file_withdrawn"] == counts["withdrawn_candidates"] == 1


def documented_sql(comment: str) -> str:
    """The query under COMMENT in RESEARCH_DB's 美國專利: what a study copies."""

    page = (Path(__file__).resolve().parents[2] / "docs/ops/RESEARCH_DB.md").read_text(
        encoding="utf-8"
    )
    section = page.split("## 美國專利（#1747）")[1].split("\n## ")[0]
    return section.split(f"-- {comment}")[1].split("\n", 1)[1].split(";")[0]


def test_patents_from_before_the_first_session_are_known_on_every_day(ready, factory):
    """D70 (1990) has no available date: the documented queries still see it and
    what it cites; the date alone leaves both out."""

    # D70 cites 60, in a file of its own.
    path = ready / us.CITATIONS
    with zipfile.ZipFile(path, "w") as archive:
        rows = CITATIONS + [("D70", "0", "60", "1989-01-01", "")]
        archive.writestr("g_us_patent_citation.tsv", tsv(rows))
    manifest = us.read_manifest(ready)
    manifest["files"][us.CITATIONS] |= {
        "size": path.stat().st_size,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    us.write_json(ready / us.MANIFEST, manifest)
    apply(factory, ready)
    known = text(documented_sql("T 當天已知的專利"))
    cited = text(documented_sql("T 當天看得到的被引次數"))
    first, later = "2014-12-29", "2015-06-04"  # the first session; 100 is known
    with factory() as db:
        # Before any other patent is known: D70 alone, then with 800 and 100.
        assert db.scalar(known, {"t": first}) == 1
        assert db.scalar(known, {"t": later}) == 3
        assert db.scalar(cited, {"patent": "60", "t": first}) == 1  # by D70
        assert db.scalar(cited, {"patent": "60", "t": later}) == 2  # and by 100
        date_alone = select(func.count()).where(
            UsPatent.available_date <= date.fromisoformat(first)
        )
        assert db.scalar(date_alone) == 0


def test_classes_are_of_the_kept_and_the_cited_patents(ready, factory):
    result = apply(factory, ready)
    with factory() as db:
        assert db.execute(
            select(
                UsPatentClass.patent_id,
                UsPatentClass.scheme,
                UsPatentClass.class_code,
                UsPatentClass.sequence,
            ).order_by(UsPatentClass.patent_id, UsPatentClass.class_code)
        ).all() == [
            ("100", "cpc_current", "G06F", 1),
            ("100", "cpc_current", "H01L", 0),
            ("300", "cpc_current", "H04W", 0),
            ("50", "cpc_current", "B60R", 0),
        ]
    assert result["class_years"]["2015"] == {
        "with_current": 1,
        "with_at_issue": 1,
        "with_both": 1,
        "reclassified": 1,
    }
    assert result["class_years"]["2016"]["reclassified"] == 0


def test_the_second_apply_writes_nothing_even_without_the_zips(ready, factory):
    rows = apply(factory, ready)["rows"]
    again = apply(factory, ready)
    assert (again["changed"], again["unchanged"], again["rows"]) == (0, True, rows)
    with factory() as db:
        dropped = us.drop_zips(db, ready)
    assert sorted(dropped["dropped"]) == sorted(us.FILES)
    assert not list(ready.glob("*.zip"))
    assert apply(factory, ready)["changed"] == 0
    # Dropped is not missing: nothing is asked again unless told to.
    quiet = FakeHost({n: b"" for n in us.FILES})
    assert run_fetch(ready, quiet)["requests"] == 0


def test_dropped_files_are_fetched_again_only_when_told(ready, factory, bodies):
    apply(factory, ready)
    with factory() as db:
        us.drop_zips(db, ready)
    host = FakeHost(bodies)
    result = run_fetch(ready, host, again=True)
    assert sorted(result["downloaded"]) == sorted(us.FILES)
    assert ("listing", 0) not in host.calls  # the manifest has it


def test_another_map_needs_replace(ready, factory):
    apply(factory, ready)
    write_map(ready, factory, {"us_patents": [{"name": "A Tech", "exclude": True}]})
    with pytest.raises(pg.Refused, match="--replace"):
        apply(factory, ready)
    # Without A Tech, 300 (CN) is no longer kept; 100 is, unmatched.
    assert apply(factory, ready, replace=True)["rows"]["us_patents"] == 4


def _companies(factory) -> dict[tuple[str, int], tuple]:
    with factory() as db:
        return {
            (a.patent_id, a.assignee_sequence): (
                a.instrument_id,
                a.parent_instrument_id,
                a.match_method,
                a.match_basis,
            )
            for a in db.scalars(select(UsPatentAssignee))
        }


def test_rematch_gives_the_written_rows_another_map_without_the_zips(
    ready, factory, bodies
):
    rows = apply(factory, ready)["rows"]
    with factory() as db:
        us.drop_zips(db, ready)
    before = _companies(factory)
    with factory() as db:  # the same map: nothing to change
        assert us.rematch(db, ready)["rematched"] == 0
    # A Tech is no company's name now, the institute is 2222's.
    manual = [
        {"name": "A Tech", "exclude": True},
        {"name": "The Institute", "symbol": "2222"},
    ]
    write_map(ready, factory, {"us_patents": manual})
    with pytest.raises(pg.Refused, match="--rematch"):
        apply(factory, ready)
    with factory() as db:
        tried = us.rematch(db, ready, dry_run=True)
    assert (tried["dry_run"], tried["rematched"]) == (True, 3)
    assert _companies(factory) == before
    with pytest.raises(pg.Refused, match="--rematch"):  # the run as it was too
        apply(factory, ready)
    with factory() as db:
        result = us.rematch(db, ready)
        other = db.scalar(select(Instrument.id).where(Instrument.symbol == "2222"))
    assert (result["requests"], result["rematched"], result["rows"]) == (0, 3, rows)
    assert result["patents_left_unmatched"] == 1  # 300
    after = _companies(factory)
    assert after == before | {
        ("100", 0): (None, None, None, None),
        ("200", 0): (other, None, "manual", "manual"),
        ("300", 0): (None, None, None, None),
    }
    assert result["years"]["2015"]["tw_matched"] == 1
    assert result["years"]["2016"] == {"patents": 1, "tw_patents": 0}
    with factory() as db:
        assert us.rematch(db, ready)["rematched"] == 0
    again = apply(factory, ready)
    assert (again["changed"], again["unchanged"]) == (0, True)
    # The rows are what writing again from the files gives them; only 300, kept
    # for the match that is gone, would not be written.
    assert run_fetch(ready, FakeHost(bodies), again=True)["status"] == "success"
    apply(factory, ready, replace=True)
    assert _companies(factory) == {k: v for k, v in after.items() if k[0] != "300"}


@pytest.mark.parametrize("what", ["a row gone", "another column"])
def test_rematch_rolls_back_when_more_than_the_companies_changes(
    ready, factory, monkeypatch, what
):
    apply(factory, ready)
    before = _companies(factory)
    excluded = [{"name": "A Tech", "exclude": True}]
    write_map(ready, factory, {"us_patents": excluded})
    checked = us.table_counts
    calls = []

    def meddle(db):
        calls.append(1)
        if len(calls) == 2:  # after the update, before the commit
            if what == "a row gone":
                db.execute(us.delete(UsPatentCitation))
            else:
                db.execute(us.update(UsPatentAssignee).values(country="XX"))
        return checked(db)

    monkeypatch.setattr(us, "table_counts", meddle)
    with factory() as db, pytest.raises(us.UsPatentError, match="rolled back"):
        us.rematch(db, ready)
    monkeypatch.undo()
    assert _companies(factory) == before
    with factory() as db:
        assert set(db.scalars(select(UsPatentAssignee.country))) == {"TW", "US", "CN"}
        assert us.rematch(db, ready, dry_run=True)["rematched"] == 2


def test_rematch_needs_the_tables_as_written(ready, factory):
    with factory() as db, pytest.raises(pg.Refused, match="has not written"):
        us.rematch(db, ready)
    apply(factory, ready)
    with factory() as db:
        db.delete(db.get(UsPatent, "100"))
        db.commit()
        with pytest.raises(pg.Refused, match="do not hold"):
            us.rematch(db, ready)


def test_other_countries_for_a_company_itself_want_a_replace(
    ready, factory, monkeypatch
):
    apply(factory, ready)
    assert apply(factory, ready)["unchanged"]
    monkeypatch.setattr(us, "SELF_COUNTRIES", us.SELF_COUNTRIES - {"CN"})
    with pytest.raises(pg.Refused, match="SELF_COUNTRIES"):
        apply(factory, ready)
    # 300 (CN) is no longer kept.
    assert apply(factory, ready, replace=True)["rows"]["us_patents"] == 4


def test_zips_stay_until_the_tables_hold_what_was_written(ready, factory):
    with factory() as db, pytest.raises(pg.Refused, match="has not written"):
        us.drop_zips(db, ready)
    apply(factory, ready)
    with factory() as db:
        db.delete(db.get(UsPatent, "100"))
        db.commit()
        with pytest.raises(pg.Refused, match="do not hold"):
            us.drop_zips(db, ready)
    assert len(list(ready.glob("*.zip"))) == 6


def test_a_run_cut_short_starts_over(ready, factory, monkeypatch):
    def cut(*_a, **_k):
        raise us.UsPatentError("cut")

    with monkeypatch.context() as patched:
        patched.setattr(us, "write_classes", cut)
        assert apply(factory, ready)["status"] == "failed"
    with factory() as db:
        run = db.scalar(select(IngestionRun))
        assert (run.status, run.error) == ("failed", "cut")
        assert us.table_counts(db)["us_patents"] == 5  # rows without an end
    assert apply(factory, ready)["rows"]["us_patents"] == 5


def test_apply_reads_only_the_manifests_files(ready, factory):
    path = ready / us.PATENTS
    body = path.read_bytes()
    path.write_bytes(body[:-1] + bytes([body[-1] ^ 1]))
    with factory() as db, pytest.raises(us.UsPatentError, match="SHA-256"):
        us.apply(db, ready, free_bytes=lambda _p: 50 * 1024**3)
    path.unlink()
    with factory() as db, pytest.raises(pg.Refused, match="fetch first"):
        us.apply(db, ready, free_bytes=lambda _p: 50 * 1024**3)


def test_the_name_map_reads_every_header_first(ready, factory):
    result = write_map(ready, factory)
    assert list(result["first_rows"]) == list(us.FILES)
    assert result["first_rows"][us.CPC_AT_ISSUE] == {
        "patent_id": "100",
        "cpc_sequence": "0",
        "cpc_subclass": "H01L",
    }
    # Two files with a column of another name: both named, with their headers.
    manifest = us.read_manifest(ready)
    for name, old, new in (
        (us.CPC_AT_ISSUE, "cpc_subclass", "cpc_subclass_id"),
        (us.CITATIONS, "citation_category", "category"),
    ):
        rows = [tuple(new if v == old else v for v in FILES[name][0])]
        with zipfile.ZipFile(ready / name, "w") as archive:
            archive.writestr("t.tsv", tsv(rows + FILES[name][1:]))
        manifest["files"][name]["size"] = (ready / name).stat().st_size
    us.write_json(ready / us.MANIFEST, manifest)
    (ready / us.NAME_MAP).unlink()
    with pytest.raises(us.UsPatentError) as stopped:
        write_map(ready, factory)
    for part in (us.CPC_AT_ISSUE, "cpc_subclass_id", us.CITATIONS, "'category'"):
        assert part in str(stopped.value)
    assert not (ready / us.NAME_MAP).exists()


def test_apply_stops_on_little_free_space_and_starts_over(ready, factory):
    # Enough at the start and for the first batch, then under 5 GiB.
    left = iter([50 * 1024**3, 50 * 1024**3])
    with factory() as db:
        result = us.apply(db, ready, free_bytes=lambda _p: next(left, 4 * 1024**3))
        assert (result["status"], "5 GiB" in result["error"]) == ("failed", True)
        assert db.scalar(select(IngestionRun)).status == "failed"
        # The first batch was written, the second was not.
        counts = us.table_counts(db)
        assert (counts["us_patents"], counts["us_patent_assignees"]) == (5, 0)
    assert apply(factory, ready)["rows"]["us_patent_assignees"] == 6


def test_at_issue_classes_that_do_not_read_stop_the_run(ready, factory):
    path = ready / us.CPC_AT_ISSUE
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("t.tsv", tsv([CPC_HEADER, ("100", "0", "H", "01L", "x")]))
    manifest = us.read_manifest(ready)
    manifest["files"][us.CPC_AT_ISSUE] |= {
        "size": path.stat().st_size,
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    us.write_json(ready / us.MANIFEST, manifest)
    result = apply(factory, ready)
    assert (result["status"], us.CPC_AT_ISSUE in result["error"]) == ("failed", True)


def test_a_name_of_the_map_on_another_day_is_counted_apart(ready, factory):
    ended = [zh_entry("甲", "1111", None, date(2015, 1, 31)), *CHINESE[1:]]
    write_map(ready, factory, chinese=ended)
    year = apply(factory, ready)["years"]["2015"]
    # 100 (A Tech, 2015-06-02) after its days; 200 (Institute) in no map.
    assert (year["tw_out_of_period"], year["tw_unmatched"]) == (1, 1)
    assert "tw_matched" not in year


def test_a_table_without_a_column_or_with_a_cut_row_does_not_read(tmp_path):
    def zipped(text):
        with zipfile.ZipFile(tmp_path / "t.zip", "w") as archive:
            archive.writestr("t.tsv", text)

    zipped("a\tb\n1\t2\n")
    assert list(us.read_rows(tmp_path, "t.zip", ("b", "a"))) == [("2", "1")]
    with pytest.raises(us.UsPatentError, match="no column"):
        list(us.read_rows(tmp_path, "t.zip", ("a", "c")))
    zipped("a\tb\n1\n")
    with pytest.raises(us.UsPatentError, match="1 of 2 columns"):
        list(us.read_rows(tmp_path, "t.zip", ("a", "b")))


def test_patent_values_of_every_kind_of_number():
    values = us.PatentValues("H")
    for patent, value in (
        ("12000000", 7),
        ("3", 1),
        ("D3", 2),
        ("RE3", 3),
        ("99999999", 4),
        ("0003", 5),
    ):
        values.set(patent, value)
    ids = ("12000000", "3", "D3", "RE3", "99999999", "0003", "4", "PP3", "")
    assert [values.get(p) for p in ids] == [7, 1, 2, 3, 4, 5, 0, 0, 0]


def test_a_subclass_not_read_is_counted(tmp_path, monkeypatch):
    with zipfile.ZipFile(tmp_path / "t.zip", "w") as archive:
        archive.writestr(
            "t.tsv",
            tsv([CPC_HEADER, ("1", "0", "H", "H01", ""), ("2", "0", "H", "H01L", "")]),
        )
    counts = Counter()
    monkeypatch.setitem(us.COLUMNS, "t.zip", us.COLUMNS[us.CPC_CURRENT])
    found = list(us.subclasses(tmp_path, "t.zip", lambda _p: True, counts))
    assert found == [("2", {"H01L": 0})]
    assert counts == {"unread_classes:t.zip": 1}


# --- the commands ---------------------------------------------------------------------


def test_the_cli_holds_maintenance_for_apply_only_and_refuses_off_research(
    tmp_path, monkeypatch, capsys
):
    from worker import cli

    def args(command):
        return argparse.Namespace(command="us-patents", us_patents_command=command)

    assert cli.maintenance_guarded(args("apply")) == "us-patents apply"
    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    (tmp_path / "stock.db").write_bytes(b"")
    for runner in ("fetch", "name_map", "apply", "drop_zips"):
        monkeypatch.setattr(
            cli, f"run_us_patents_{runner}", lambda *a, **k: pytest.fail("ran")
        )
    for command in ("fetch", "name-map", "apply", "drop-zips"):
        if command != "apply":
            assert cli.maintenance_guarded(args(command)) is None
        monkeypatch.setattr("sys.argv", ["worker.cli", "us-patents", command])
        with pytest.raises(SystemExit) as stopped:
            cli.main()
        assert stopped.value.code == 2
        assert json.loads(capsys.readouterr().out)["status"] == "refused"
    for run in (us.run_fetch, us.run_name_map, us.run_apply, us.run_drop_zips):
        assert run(None, db_path=tmp_path / "stock.db")["status"] == "refused"
    both = us.run_apply(None, replace=True, rematch_only=True)
    assert (both["status"], "not both" in both["error"]) == ("refused", True)
    assert us.run_apply(None, dry_run=True)["status"] == "refused"


# --- the migration ------------------------------------------------------------------

REVISION = "0084_us_patents"


def _objects(engine) -> dict[tuple[str, str], str | None]:
    with engine.connect() as connection:
        return {
            (kind, name): sql
            for kind, name, sql in connection.exec_driver_sql(
                "SELECT type, name, sql FROM sqlite_schema"
                " WHERE tbl_name != 'alembic_version'"
            )
        }


def test_the_migration_adds_four_tables_like_the_models_and_goes_down_again(tmp_path):
    from alembic import command
    from alembic.config import Config

    from app import migrations
    from app.db import Base
    from app.migration_revisions import REVISIONS

    previous = REVISIONS[REVISIONS.index(REVISION) - 1]
    engine = create_engine(f"sqlite:///{tmp_path / 'm.db'}")
    models = create_engine(f"sqlite:///{tmp_path / 'c.db'}")
    enable_sqlite_foreign_keys(engine)
    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    tables = [t.__tablename__ for t in us.TABLES]
    try:
        # An empty database gets every model's table from 0001: go down first, so
        # that 0084 itself makes the four.
        command.upgrade(config, REVISION)
        command.downgrade(config, previous)
        before = _objects(engine)
        command.upgrade(config, REVISION)
        after = _objects(engine)
        assert {k: v for k, v in after.items() if k in before} == before
        added = {name for kind, name in set(after) - set(before)}
        assert {n for n in added if not n.startswith(("ix_", "sqlite_"))} == set(tables)
        assert {n for n in added if n.startswith("ix_")} == {
            "ix_us_patents_patent_date",
            "ix_us_patents_available_date",
            "ix_us_patent_assignees_instrument_id",
            "ix_us_patent_assignees_parent_instrument_id",
            "ix_us_patent_citations_cited",
        }
        Base.metadata.create_all(models, tables=[t.__table__ for t in us.TABLES])
        migrated, made = inspect(engine), inspect(models)
        for table in tables:
            for read in ("get_columns", "get_pk_constraint", "get_indexes"):
                left, right = (getattr(i, read)(table) for i in (migrated, made))
                assert repr(left) == repr(right), (table, read)
            foreign = [
                sorted((f["constrained_columns"], f["referred_table"]) for f in keys)
                for keys in (i.get_foreign_keys(table) for i in (migrated, made))
            ]
            assert foreign[0] == foreign[1]
            assert ("WITHOUT ROWID" in after[("table", table)]) == (
                table in ("us_patent_classes", "us_patent_citations")
            )
        command.downgrade(config, previous)
        assert _objects(engine) == before
    finally:
        engine.dispose()
        models.dispose()
