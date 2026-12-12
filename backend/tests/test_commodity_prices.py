"""Commodity and energy prices of the research DB (Issue #1559).

The files are made up here in the sources' layouts: an EIA history workbook
(Excel 97-2003, a contents sheet with the release date and a ``Data 1`` sheet
of a Sourcekey row, a Date row and a day a row, the date a spreadsheet serial)
and a 主計總處 進口物價 XML (an ``<Obs>`` an item, month and type).  No published
value is in this file.
"""

from __future__ import annotations

import argparse
import itertools
import json
import struct
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker
from test_occupation_survey import biff_string, compound_file, record

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import (
    CommodityPrice,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
)
from worker import commodity_prices as cp
from worker import sources

# Taipei 2026-12-12 11:00 (a Saturday): outside the quiet times.
MORNING = datetime(2026, 12, 12, 3, 0, tzinfo=timezone.utc)
NEXT_DAY = MORNING + timedelta(days=1)
URL = {f.key: f.url for f in cp.FILES}
EIA_FILES = [f for f in cp.FILES if f.source == cp.EIA]


# --- the files ----------------------------------------------------------------------


def serial(day: date) -> float:
    return float((day - cp.EXCEL_EPOCH).days)


def label(row: int, column: int, text: str) -> bytes:
    return record(0x0204, struct.pack("<HHH", row, column, 0) + biff_string(text))


def number_cell(row: int, column: int, value: float) -> bytes:
    return record(0x0203, struct.pack("<HHHd", row, column, 0, value))


def bof(kind: int) -> bytes:
    return record(0x0809, struct.pack("<HH", 0x0600, kind) + b"\0" * 12)


def eia_xls(
    key: str,
    title: str,
    days: list[tuple[date, float | None]],
    release: str = "12/9/2026",
) -> bytes:
    """An EIA history workbook: contents, then Data 1."""

    contents = (
        bof(0x0010)
        + label(1, 1, "Workbook Contents")
        + label(2, 1, title)
        + label(9, 1, "Release Date:")
        + label(9, 2, release)
        + label(10, 1, "Next Release Date:")
        + label(10, 2, "12/16/2026")
        + record(0x000A, b"")
    )
    data = (
        bof(0x0010)
        + label(0, 0, "Back to Contents")
        + label(0, 1, f"Data 1: {title}")
        + label(1, 0, "Sourcekey")
        + label(1, 1, key)
        + label(2, 0, "Date")
        + label(2, 1, title)
    )
    for row, (day, value) in enumerate(days, start=3):
        data += number_cell(row, 0, serial(day))
        if value is not None:
            data += number_cell(row, 1, value)
    data += record(0x000A, b"")
    globals_ = (
        bof(0x0005) + record(0x0042, struct.pack("<H", 1200)) + record(0x000A, b"")
    )
    return compound_file(globals_ + contents + data)


WTI_DAYS = [
    (date(2020, 4, 17), 18.27),
    (date(2020, 4, 20), -36.98),
    (date(2020, 4, 21), 8.91),
]
HH_DAYS = [
    (date(2018, 1, 4), 6.1),
    (date(2018, 1, 5), None),
    (date(2018, 1, 8), 3.5),
]
BRENT_DAYS = [(date(2026, 12, 7), 60.5), (date(2026, 12, 8), 61.25)]


def eia_body(spec: cp.SourceFile, days=None) -> bytes:
    title = f"{spec.series_name} ({spec.unit})"
    default = {"RWTC": WTI_DAYS, "RBRTE": BRENT_DAYS, "RNGWHHD": HH_DAYS}
    return eia_xls(spec.series_code, title, days or default[spec.series_code])


TWD_ITEMS = {
    "總指數": [("2026M09", "101.5"), ("2026M10", "100.25"), ("2026M11", "99.8")],
    "原油": [("2026M09", "88.1"), ("2026M10", ""), ("2026M11", "86.4")],
    "27能源礦產品": [("2026M10", "90"), ("2026M11", "91.5")],
}


def dgbas_xml(currency: str = "TWD", items: dict | None = None) -> bytes:
    """A 進口物價 XML: each item's 原始值 and 年增率 a month."""

    # The 新台幣 file writes 新臺幣 (pr0302a1m, 2026-12-12).
    name = {"TWD": "新臺幣", "USD": "美元"}[currency]
    lines = [
        '<?xml version="1.0" encoding="utf-8" ?>',
        f'<DataSet Sender_NAME="行政院主計總處" Tab_NAME="進口物價基本分類指數(按HS)({name}計價)">',
    ]
    for item, months in (items or TWD_ITEMS).items():
        full = f"{item}(指數基期：民國110年=100)"
        for period, value in months:
            for kind, text in (("原始值", value), ("年增率(%)", "-1.5")):
                lines.append(
                    f"<Obs><Item>{full}</Item><TIME_PERIOD>{period}</TIME_PERIOD>"
                    f"<FREQ>M</FREQ><TYPE>{kind}</TYPE>\n<Item_VALUE>{text}</Item_VALUE></Obs>"
                )
    lines.append("</DataSet>")
    return "\n".join(lines).encode("utf-8")


def bodies() -> dict[str, bytes]:
    out = {f.url: eia_body(f) for f in EIA_FILES}
    out[URL["dgbas_pr0302a1m"]] = dgbas_xml("TWD")
    out[URL["dgbas_pr0301a1m"]] = dgbas_xml("USD", {"總指數": [("2026M11", "98.7")]})
    return out


def spec_of(key: str) -> cp.SourceFile:
    return next(f for f in cp.FILES if f.key == key)


def test_an_eia_file_reads_its_days_a_blank_day_and_a_negative_price():
    parsed = cp.parse_eia(spec_of("eia_rwtc"), eia_body(spec_of("eia_rwtc")))
    assert parsed.release_date == "12/9/2026"
    assert [(o.period, o.value, o.value_status) for o in parsed.observations] == [
        ("2020-04-17", 18.27, "value"),
        ("2020-04-20", -36.98, "value"),
        ("2020-04-21", 8.91, "value"),
    ]
    first = parsed.observations[0]
    assert (first.series_code, first.frequency, first.currency) == ("RWTC", "D", "USD")
    assert first.unit == "Dollars per Barrel"
    hh = cp.parse_eia(spec_of("eia_rngwhhd"), eia_body(spec_of("eia_rngwhhd")))
    blank = [o for o in hh.observations if o.period == "2018-01-05"]
    assert blank[0].value is None and blank[0].value_status == "blank"


@pytest.mark.parametrize(
    ("body", "error"),
    [
        (b"<html>error</html>", "not an xls"),
        (
            eia_xls(
                "RBRTE", "Cushing, OK WTI Spot Price FOB (Dollars per Barrel)", WTI_DAYS
            ),
            "Sourcekey",
        ),
        (
            eia_xls("RWTC", "Something Else (Dollars per Barrel)", WTI_DAYS),
            "the series is",
        ),
        (
            eia_xls(
                "RWTC",
                "Cushing, OK WTI Spot Price FOB (Dollars per Barrel)",
                WTI_DAYS + [WTI_DAYS[0]],
            ),
            "twice",
        ),
        (
            eia_xls("RWTC", "Cushing, OK WTI Spot Price FOB (Dollars per Barrel)", []),
            "no day",
        ),
    ],
)
def test_an_eia_file_that_is_not_the_series_raises(body, error):
    with pytest.raises(cp.CommodityFileError, match=error):
        cp.parse_eia(spec_of("eia_rwtc"), body)


def test_an_import_price_file_keeps_the_index_by_currency_and_item():
    parsed = cp.parse_dgbas(spec_of("dgbas_pr0302a1m"), dgbas_xml("TWD"))
    got = {
        (o.series_code, o.period): (o.value, o.value_status)
        for o in parsed.observations
    }
    assert len(got) == 8  # the 年增率 rows are not kept
    assert got[("TWD:原油", "2026-10")] == (None, "blank")
    assert got[("TWD:27能源礦產品", "2026-11")] == (91.5, "value")
    first = parsed.observations[0]
    assert first.unit == "指數(民國110年=100)" and first.frequency == "M"
    assert first.series_name == "總指數（新台幣計價）" and first.currency == "TWD"


@pytest.mark.parametrize(
    ("body", "error"),
    [
        (dgbas_xml("USD"), "the table is"),
        (dgbas_xml("TWD", {"原油": [("2026M10", "n/a")]}), "not a number"),
        (dgbas_xml("TWD", {"原油": [("2026M13", "1")]}), "period"),
        (dgbas_xml("TWD", {"原油": [("2026M10", "1"), ("2026M10", "2")]}), "twice"),
        (b"<html>", "not XML"),
    ],
)
def test_an_import_price_file_that_does_not_read_raises(body, error):
    with pytest.raises(cp.CommodityFileError, match=error):
        cp.parse_dgbas(spec_of("dgbas_pr0302a1m"), body)


def test_an_item_without_its_base_raises():
    body = dgbas_xml("TWD").replace(
        "原油(指數基期：民國110年=100)".encode(), "原油".encode()
    )
    with pytest.raises(cp.CommodityFileError, match="names no base"):
        cp.parse_dgbas(spec_of("dgbas_pr0302a1m"), body)


# --- dates --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("day", "wednesday"),
    [
        (date(2026, 12, 7), date(2026, 12, 9)),  # Monday
        (date(2026, 12, 8), date(2026, 12, 9)),  # Tuesday
        (date(2026, 12, 9), date(2026, 12, 16)),  # a Wednesday: the next one
        (date(2026, 12, 11), date(2026, 12, 16)),  # Friday
    ],
)
def test_an_eia_day_is_released_the_first_wednesday_after_it(day, wednesday):
    assert cp.eia_release_day(day) == wednesday


def test_an_import_price_month_waits_for_the_10th_of_the_next_month():
    assert cp.dgbas_rule_day("2026-11") == date(2026, 12, 10)
    assert cp.dgbas_rule_day("2026-12") == date(2027, 1, 10)


# --- the run ------------------------------------------------------------------------


@pytest.fixture
def factory(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    engine = create_engine(f"sqlite:///{tmp_path / 'research.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    maker = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    yield maker
    engine.dispose()


class Fetcher:
    def __init__(
        self, given: dict[str, bytes] | None = None, status: int = 200
    ) -> None:
        self.given = bodies() if given is None else given
        self.status = status
        self.calls: list[str] = []

    def __call__(self, url: str) -> cp.Answer:
        self.calls.append(url)
        if url not in self.given:
            raise RuntimeError(f"not served: {url}")
        return cp.Answer(self.status, self.given[url], "application/octet-stream")


def counter():
    ticks = itertools.count()
    return lambda: next(ticks) * 100.0


def run(factory, fetch, tmp_path, at=MORNING, **kwargs):
    kwargs.setdefault("sleep", lambda _s: pytest.fail("slept outside the quiet hours"))
    kwargs.setdefault("monotonic", counter())
    with factory() as db:
        return cp.backfill(
            db,
            fetch=fetch,
            now=lambda: at,
            log_path=tmp_path / "requests.log",
            **kwargs,
        )


def rows(factory, **where):
    with factory() as db:
        return db.scalars(
            select(CommodityPrice)
            .filter_by(**where)
            .order_by(
                CommodityPrice.series_code,
                CommodityPrice.period,
                CommodityPrice.vintage,
            )
        ).all()


def add_bars(db, days: list[date]) -> None:
    instrument = Instrument(
        market="TW",
        exchange="TWSE",
        symbol=f"9{len(days)}{days[0].toordinal() % 1000}",
        name="甲",
        instrument_type="stock",
        status="active",
    )
    db.add(instrument)
    db.flush()
    for day in days:
        db.add(
            MarketBar(
                instrument_id=instrument.id,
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


def weekdays(first: date, last: date) -> list[date]:
    return [
        first + timedelta(days=n)
        for n in range((last - first).days + 1)
        if (first + timedelta(days=n)).weekday() < 5
    ]


def test_every_file_is_asked_once_and_every_row_has_its_provenance(factory, tmp_path):
    with factory() as db:
        # 2020-04-23 (Thursday) is closed in this made-up calendar.
        add_bars(
            db,
            [
                d
                for d in weekdays(date(2020, 4, 13), date(2020, 5, 8))
                if d != date(2020, 4, 23)
            ]
            + weekdays(date(2018, 1, 2), date(2018, 1, 19))
            + weekdays(date(2026, 12, 1), date(2026, 12, 31)),
        )
    fetch = Fetcher()
    result = run(factory, fetch, tmp_path)
    assert result["status"] == "success", result
    assert fetch.calls == [f.url for f in cp.FILES]
    assert result["requests"] == 5 and result["stored"] == 5
    written = rows(factory)
    assert len(written) == result["inserted"] == 3 + 2 + 3 + 8 + 1
    assert {r.vintage for r in written} == {date(2026, 12, 12)}
    wti = {r.period: r for r in rows(factory, series_code="RWTC")}
    negative = wti["2020-04-20"]
    assert negative.value == -36.98 and negative.source == "eia_spot"
    # Monday 04-20 → Wednesday 04-22 → Taipei 04-24 (04-23 closed).
    assert negative.available_date == date(2020, 4, 24)
    assert negative.available_rule == "eia_wednesday_release"
    # Friday 04-17 → Wednesday 04-22 → 04-24 as well.
    assert wti["2020-04-17"].available_date == date(2020, 4, 24)
    hh = {r.period: r for r in rows(factory, series_code="RNGWHHD")}
    assert hh["2018-01-05"].value is None and hh["2018-01-05"].value_status == "blank"
    assert hh["2018-01-05"].available_date == date(2018, 1, 11)
    crude = {r.period: r for r in rows(factory, series_code="TWD:原油")}
    assert crude["2026-10"].value is None and crude["2026-10"].value_status == "blank"
    # November's index: the first session after 12-10.
    assert crude["2026-11"].available_date == date(2026, 12, 11)
    assert crude["2026-11"].available_rule == "dgbas_after_10th_next_month"
    assert crude["2026-11"].source == "dgbas_import_price"
    # December's 10th has no session after it within the bars or a calendar:
    # September's is 10-12 … not stored either: no bar in October.
    assert crude["2026-09"].available_date is None
    usd = rows(factory, series_code="USD:總指數")
    assert usd[0].currency == "USD" and usd[0].series_name == "總指數（美元計價）"
    with factory() as db:
        raw = db.get(RawPayload, negative.raw_payload_id)
        assert raw.source == "eia" and raw.endpoint == URL["eia_rwtc"]
        assert cp.body_of(raw) == bodies()[URL["eia_rwtc"]]
        dg = db.get(RawPayload, crude["2026-11"].raw_payload_id)
        assert dg.source == "dgbas"
        manifest = db.scalar(
            select(IngestionRun).where(
                IngestionRun.request_key == "commodity_prices:eia_rwtc:2026-12-12"
            )
        )
        assert manifest.status == "success" and manifest.records == 3
        assert manifest.metadata_json["release_date"] == "12/9/2026"
        assert len(manifest.metadata_json["file_sha256"]) == 64
    summary = result["files"]["eia_rngwhhd"]["series"]["RNGWHHD"]
    assert summary == {
        "first": "2018-01-04",
        "last": "2018-01-08",
        "values": 2,
        "blank": ["2018-01-05"],
        "negative": [],
    }
    assert result["files"]["eia_rwtc"]["series"]["RWTC"]["negative"] == ["2020-04-20"]
    lines = (tmp_path / "requests.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 5
    assert lines[0].startswith("2026-12-12 11:00:00 200 ")
    assert lines[0].endswith(f" application/octet-stream {URL['eia_rwtc']}")


def test_a_second_run_the_same_day_asks_nothing_and_writes_nothing(factory, tmp_path):
    run(factory, Fetcher(), tmp_path)
    fetch = Fetcher()
    second = run(factory, fetch, tmp_path)
    assert fetch.calls == [] and second["requests"] == 0
    assert second["reused_today"] == 5 and second["changed"] == 0
    assert second["unchanged"] == second["observations"] == 17
    again = run(factory, fetch, tmp_path, reapply=True)
    assert fetch.calls == [] and again["reapplied"] == 5 and again["changed"] == 0


def test_the_same_file_the_next_day_is_not_stored_and_writes_nothing(factory, tmp_path):
    run(factory, Fetcher(), tmp_path)
    fetch = Fetcher()
    second = run(factory, fetch, tmp_path, at=NEXT_DAY)
    assert len(fetch.calls) == 5 and second["same_sha256"] == 5
    assert second["stored"] == 0 and second["changed"] == 0
    with factory() as db:
        assert db.scalar(select(RawPayload.id).order_by(RawPayload.id.desc())) == 5
    assert len(rows(factory)) == 17


def test_a_changed_value_adds_one_row_of_its_day_and_leaves_the_old_one(
    factory, tmp_path
):
    with factory() as db:
        add_bars(db, weekdays(date(2020, 4, 13), date(2020, 5, 8)))
        add_bars(db, weekdays(date(2026, 12, 1), date(2026, 12, 31)))
    run(factory, Fetcher(), tmp_path)
    before = {r.id: (r.value, r.vintage, r.available_date) for r in rows(factory)}
    changed = bodies()
    days = list(WTI_DAYS)
    days[2] = (date(2020, 4, 21), 9.01)
    changed[URL["eia_rwtc"]] = eia_body(spec_of("eia_rwtc"), days)
    second = run(factory, Fetcher(changed), tmp_path, at=NEXT_DAY)
    assert second["status"] == "success", second
    assert second["revised"] == 1 and second["inserted"] == 0 and second["changed"] == 1
    assert second["stored"] == 1 and second["same_sha256"] == 4
    after = rows(factory)
    assert len(after) == len(before) + 1
    assert {
        r.id: (r.value, r.vintage, r.available_date) for r in after if r.id in before
    } == before
    versions = rows(factory, series_code="RWTC", period="2020-04-21")
    assert [(r.value, r.vintage) for r in versions] == [
        (8.91, date(2026, 12, 12)),
        (9.01, date(2026, 12, 13)),
    ]
    # Not before the first session after the day it came (12-13 is a Sunday).
    assert versions[1].available_rule == "after_revision"
    assert versions[1].available_date == date(2026, 12, 14)
    # Read again: nothing more.
    third = run(factory, Fetcher(), tmp_path, at=NEXT_DAY, reapply=True)
    assert third["changed"] == 0
    assert len(rows(factory)) == len(after)


def test_an_older_file_read_after_a_newer_one_changes_nothing(factory, tmp_path):
    changed = bodies()
    changed[URL["dgbas_pr0302a1m"]] = dgbas_xml(
        "TWD",
        {
            **TWD_ITEMS,
            "總指數": [("2026M09", "101.5"), ("2026M10", "100.3"), ("2026M11", "99.8")],
        },
    )
    run(factory, Fetcher(changed), tmp_path, at=NEXT_DAY)
    with factory() as db:
        older = db.get(RawPayload, 1)
        older.collected_at = datetime(2026, 12, 1, 3, 0)
        db.commit()
    # A raw of 12-01 written after the 12-13 one (made up by moving its date).
    with factory() as db:
        counts = cp.write_file(
            db,
            spec_of("dgbas_pr0302a1m"),
            cp.parse_dgbas(spec_of("dgbas_pr0302a1m"), dgbas_xml("TWD")),
            older,
            cp.Sessions(db),
        )
        db.commit()
    assert counts["older_than_stored"] == 1 and counts["changed"] == 0
    assert [
        r.value for r in rows(factory, series_code="TWD:總指數", period="2026-10")
    ] == [100.3]


def test_a_date_that_becomes_known_is_filled_without_a_new_row(factory, tmp_path):
    run(factory, Fetcher(), tmp_path)
    assert all(r.available_date is None for r in rows(factory))
    with factory() as db:
        add_bars(db, weekdays(date(2026, 12, 1), date(2026, 12, 31)))
    second = run(factory, Fetcher(), tmp_path, reapply=True)
    assert second["dated"] > 0 and second["changed"] == 0
    brent = rows(factory, series_code="RBRTE")
    # 12-07 and 12-08 → Wednesday 12-09 → Thursday 12-10.
    assert {r.available_date for r in brent} == {date(2026, 12, 10)}
    assert len(rows(factory)) == 17


def test_the_stored_calendar_dates_a_day_the_bars_do_not_reach(factory, tmp_path):
    from app.models import TradingCalendarDay

    with factory() as db:
        raw = RawPayload(source="fixture", endpoint="fixture")
        db.add(raw)
        db.flush()
        for day in (date(2026, 12, 1) + timedelta(days=n) for n in range(31)):
            db.add(
                TradingCalendarDay(
                    exchange="TWSE",
                    calendar_date=day,
                    year=2026,
                    kind="closed" if day == date(2026, 12, 10) else "open",
                    name="休市" if day == date(2026, 12, 10) else "",
                    source="fixture",
                    collected_at=MORNING,
                    raw_payload_id=raw.id,
                )
            )
        db.commit()
    run(factory, Fetcher(), tmp_path)
    brent = rows(factory, series_code="RBRTE")
    # Thursday 12-10 closed: Friday 12-11.
    assert {r.available_date for r in brent} == {date(2026, 12, 11)}


def test_an_error_page_is_not_stored_and_is_asked_again(factory, tmp_path):
    given = bodies()
    given[URL["eia_rbrte"]] = b"<html>error</html>"
    result = run(factory, Fetcher(given), tmp_path)
    assert result["status"] == "partial"
    assert result["failed"][0]["file"] == "eia_rbrte"
    assert "not an xls" in result["failed"][0]["error"]
    assert rows(factory, series_code="RBRTE") == []
    fetch = Fetcher()
    second = run(factory, fetch, tmp_path)
    assert fetch.calls == [URL["eia_rbrte"]] and second["status"] == "success"


def test_an_answer_that_is_not_200_is_logged_and_fails(factory, tmp_path):
    result = run(factory, Fetcher(status=404), tmp_path, files=["eia_rwtc"])
    assert (
        result["status"] == "partial" and "answered 404" in result["failed"][0]["error"]
    )
    line = (tmp_path / "requests.log").read_text(encoding="utf-8").strip()
    assert line.split(" ")[2] == "404" and line.endswith(URL["eia_rwtc"])


def test_failed_requests_in_a_row_abort(factory, tmp_path):
    fetch = Fetcher({})
    result = run(factory, fetch, tmp_path)
    assert result["aborted"] == "3 failed requests in a row"
    assert len(fetch.calls) == 3 and result["status"] == "partial"
    lines = (tmp_path / "requests.log").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3 and all(" 000 0 - " in line for line in lines)


def test_max_requests_stops_and_the_next_run_resumes(factory, tmp_path):
    first = run(factory, Fetcher(), tmp_path, max_requests=2)
    assert first["status"] == "partial" and first["requests"] == 2
    assert "--max-requests" in first["aborted"]
    with factory() as db:
        statuses = db.scalars(
            select(IngestionRun.status).where(IngestionRun.run_type == cp.RUN_TYPE)
        ).all()
    # The stop leaves no manifest row running: only the two files asked.
    assert sorted(statuses) == ["success", "success"]
    fetch = Fetcher()
    second = run(factory, fetch, tmp_path)
    assert fetch.calls == [f.url for f in cp.FILES[2:]]
    assert second["status"] == "success"


def test_requests_are_spaced_and_wait_out_the_quiet_hours(factory, tmp_path):
    slept: list[float] = []
    # Taipei 22:00: the daily run.
    night = datetime(2026, 12, 12, 14, 0, tzinfo=timezone.utc)
    # The run's day, then the first request's wait.
    moments = iter([night, night] + [MORNING] * 100)
    with factory() as db:
        cp.backfill(
            db,
            fetch=Fetcher(),
            now=lambda: next(moments),
            sleep=slept.append,
            monotonic=lambda: 0.0,
            log_path=tmp_path / "requests.log",
            files=["eia_rwtc", "eia_rbrte"],
        )
    assert slept[0] > 3600 and slept[1:] == [cp.REQUEST_INTERVAL_SECONDS]
    assert cp.REQUEST_INTERVAL_SECONDS >= 3.5


def test_only_the_five_files_are_asked():
    assert all(cp.refused_url(f.url) is None for f in cp.FILES)
    hosts = {f.url.split("/")[2] for f in cp.FILES}
    assert hosts == {"www.eia.gov", "ws.dgbas.gov.tw"}
    for url in (
        "https://www.eia.gov/dnav/pet/hist_xls/RWTCm.xls",
        "http://www.eia.gov/dnav/pet/hist_xls/RWTCd.xls",
        "https://api.eia.gov/v2/petroleum/pri/spt/data/",
        "https://ws.dgbas.gov.tw/001/Upload/461/relfile/11525/230534/pr0701a1m.xml",
    ):
        assert cp.refused_url(url) is not None, url
    assert "@" not in cp.USER_AGENT


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [({"max_requests": 0}, "1 or more"), ({"files": ["wb_pink"]}, "unknown file")],
)
def test_bad_arguments_are_refused(factory, kwargs, error):
    with factory() as db, pytest.raises(cp.Refused, match=error):
        cp.backfill(db, fetch=Fetcher(), **kwargs)


def test_without_the_table_the_run_is_refused(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    maker = sessionmaker(bind=engine)
    try:
        with maker() as db, pytest.raises(cp.Refused, match="init-db"):
            cp.backfill(db, fetch=Fetcher({}))
    finally:
        engine.dispose()


# --- the command --------------------------------------------------------------------


def test_the_command_refuses_a_database_without_the_research_marker(
    tmp_path, monkeypatch, capsys
):
    from worker import cli

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr("sys.argv", ["worker.cli", "commodity-prices", "backfill"])
    monkeypatch.setattr(
        cli, "run_commodity_backfill", lambda *a, **k: pytest.fail("ran")
    )
    monkeypatch.setattr(
        cli.scheduled_job,
        "MaintenanceHold",
        lambda *a, **k: pytest.fail("held maintenance mode before refusing"),
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "refused" and "research-db.json" in out["error"]


def test_the_runner_refuses_too(tmp_path, monkeypatch):
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr(
        cp, "fetch_official", lambda *a, **k: pytest.fail("sent a request")
    )
    result = cp.run_commodity_backfill(db_path=tmp_path / "stock.db")
    assert result["status"] == "refused"


def test_the_command_holds_maintenance_but_not_the_official_host_floor():
    from worker import cli

    args = argparse.Namespace(
        command="commodity-prices", commodity_prices_command="backfill"
    )
    assert cli.maintenance_guarded(args) == "commodity-prices backfill"
    # The module paces its own requests (one try, 3.6 seconds).
    assert cli.backfill_command(args) is None


def test_the_command_passes_its_arguments(monkeypatch):
    from worker import cli

    seen = {}

    def runner(**kwargs):
        seen.update(kwargs)
        return {"status": "partial"}

    monkeypatch.setattr(cli, "research_command_refusal", lambda _args: None)
    monkeypatch.setattr(cli, "run_commodity_backfill", runner)
    monkeypatch.setattr(cli, "maintenance_guarded", lambda _args: None)
    monkeypatch.setattr(
        "sys.argv",
        [
            "worker.cli",
            "commodity-prices",
            "backfill",
            "--file",
            "eia_rwtc",
            "--file",
            "dgbas_pr0302a1m",
            "--reapply",
            "--max-requests",
            "4",
            "--request-log",
            "/tmp/x.log",
        ],
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    assert seen["files"] == ["eia_rwtc", "dgbas_pr0302a1m"]
    assert seen["reapply"] is True and seen["max_requests"] == 4
    assert seen["log_path"] == "/tmp/x.log"


# --- the map ------------------------------------------------------------------------

# The raw-material product rows of #1555 回報 第 1.4 節.
RAW_MATERIAL_ROWS = {
    "annual_52_products": {"05", "15", "16", "22", "23"},
    "annual_63_products": {"05", "14", "15", "21"},
}


def test_the_map_covers_the_raw_material_rows_of_both_editions_with_reasons():
    mapping = cp.load_io_map()
    data = json.loads(cp.IO_MAP.read_text(encoding="utf-8"))
    assert set(mapping) == set(RAW_MATERIAL_ROWS)
    for name, codes in RAW_MATERIAL_ROWS.items():
        assert set(mapping[name]) == codes
        product_set = data["product_sets"][name]
        assert len(product_set["rows"]) == (52 if name == "annual_52_products" else 63)
        for code in codes:
            assert len(product_set["mapped"][code]["reason"]) >= 10
        for entry in product_set["unmapped"].values():
            assert len(entry["reason"]) >= 10
    # Every series is the 新台幣 import price index (no other source mixed in).
    series = {s for rows_ in mapping.values() for w in rows_.values() for s in w}
    assert series and all(s.startswith("TWD:") for s in series)
    # The new 21 is the old 22 and 23 a half each.
    assert mapping["annual_63_products"]["21"] == {
        "TWD:72鋼鐵": 0.5,
        "TWD:74銅及其製品": 0.25,
        "TWD:76鋁及其製品": 0.25,
    }


def _write_map(tmp_path, change) -> Path:
    data = json.loads(cp.IO_MAP.read_text(encoding="utf-8"))
    change(data)
    path = tmp_path / "map.json"
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return path


def _old(data):
    return data["product_sets"]["annual_52_products"]


@pytest.mark.parametrize(
    ("change", "error"),
    [
        (lambda d: _old(d)["mapped"]["22"].update(reason=""), "has no reason"),
        (lambda d: _old(d)["unmapped"]["01"].update(reason=""), "has no reason"),
        (lambda d: _old(d)["other_rows"].update(reason=""), "has no reason"),
        (lambda d: d["series"]["TWD:原油"].update(reason=""), "has no reason"),
        (lambda d: _old(d)["mapped"].pop("23"), "rows missing"),
        (lambda d: _old(d)["other_rows"]["codes"].append("05"), "twice"),
        (
            lambda d: _old(d)["mapped"]["22"]["series"].update({"TWD:72鋼鐵": 0.9}),
            "add up",
        ),
        (
            lambda d: _old(d)["mapped"]["22"]["series"].update({"RWTC": 0.0}),
            "unknown series",
        ),
        (lambda d: d.update(source="eia_spot"), "source"),
    ],
)
def test_a_map_that_does_not_hold_together_raises(tmp_path, change, error):
    with pytest.raises(ValueError, match=error):
        cp.load_io_map(_write_map(tmp_path, change))


# --- the migration ------------------------------------------------------------------

TABLE = "commodity_prices"
REVISION = "0079_commodity_prices"


def _alembic(engine):
    from alembic.config import Config

    from app import migrations

    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    return config


def test_the_migration_adds_an_empty_table_and_goes_down_again(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command

    from app.migration_revisions import REVISIONS

    previous = REVISIONS[REVISIONS.index(REVISION) - 1]
    assert previous == "0078_patent_grants"
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = _alembic(engine)
    try:
        command.upgrade(config, REVISION)
        present = inspect(engine)
        assert TABLE in present.get_table_names()
        with engine.connect() as connection:
            count = connection.exec_driver_sql(f"SELECT count(*) FROM {TABLE}")
            assert count.scalar() == 0
        referred = {i["referred_table"] for i in present.get_foreign_keys(TABLE)}
        assert referred == {"raw_payloads"}
        unique = [i["column_names"] for i in present.get_unique_constraints(TABLE)]
        assert unique == [["source", "series_code", "period", "vintage"]]
        nullable = {c["name"]: c["nullable"] for c in present.get_columns(TABLE)}
        assert nullable["value"] is True and nullable["available_date"] is True
        assert nullable["value_status"] is False and nullable["vintage"] is False
        command.downgrade(config, previous)
        assert TABLE not in inspect(engine).get_table_names()
        command.upgrade(config, REVISION)
        assert TABLE in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_the_migration_matches_the_model(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command

    from app.db import Base

    engine = create_engine(f"sqlite:///{(tmp_path / 'a.db').as_posix()}")
    created = create_engine(f"sqlite:///{(tmp_path / 'c.db').as_posix()}")
    try:
        command.upgrade(_alembic(engine), REVISION)
        Base.metadata.create_all(created, tables=[Base.metadata.tables[TABLE]])

        def shape(bind):
            columns = [
                (c["name"], str(c["type"]), c["nullable"])
                for c in inspect(bind).get_columns(TABLE)
            ]
            indexes = sorted(
                tuple(i["column_names"]) for i in inspect(bind).get_indexes(TABLE)
            )
            return sorted(columns), indexes

        assert shape(engine) == shape(created)
    finally:
        engine.dispose()
        created.dispose()


def test_the_fallback_upgrade_makes_the_same_table(tmp_path, monkeypatch):
    from app import migrations

    monkeypatch.setattr(migrations, "ALEMBIC_CONFIG_PATH", tmp_path / "absent.ini")
    engine = create_engine(f"sqlite:///{tmp_path / 'f.db'}")
    enable_sqlite_foreign_keys(engine)
    try:
        migrations.upgrade_database(engine)
        assert TABLE in inspect(engine).get_table_names()
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql(
                    f"SELECT count(*) FROM schema_migrations WHERE version='{REVISION}'"
                ).scalar()
                == 1
            )
    finally:
        engine.dispose()


def test_a_naive_clock_is_utc_not_the_container_s_local_time():
    naive = datetime(2026, 12, 12, 16, 30)  # app.clock.utcnow: naive UTC
    assert cp.taipei(naive) == datetime(2026, 12, 13, 0, 30, tzinfo=cp.TAIPEI)
    assert cp.taipei(naive.replace(tzinfo=timezone.utc)).date() == date(2026, 12, 13)
