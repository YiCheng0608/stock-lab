"""Monthly revenue: the daily snapshot, the MOPS t21sc03 backfill and the stock page cutoff (Issue #530).

``monthly_revenue/*.json`` are rows of the 2026-11-06 ``t187ap05_L`` (1101, 2330,
1256 鮮活果汁-KY) and ``mopsfin_t187ap05_O`` (6488, 4442 竣邦-KY) responses,
unchanged.  ``mops_t21sc03/*.html`` are the 115/09 pages fetched the same day
(``_0`` domestic, ``_1`` foreign), decoded from Big5, trimmed to a few
industries and companies, with the source's runs of padding spaces collapsed.
"""

from __future__ import annotations

import base64
import hashlib
import json
import socket
from datetime import date, datetime
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

import app.api as api_module
import app.main as main_module
from app.db import enable_sqlite_foreign_keys
from app.main import app
from app.migrations import upgrade_database
from app.models import IngestionRun, Instrument, MonthlyRevenue, RawPayload
from app.raw_paths import read_raw_bytes
from test_daily_schedule import CodedFetcher, OutageFetcher, combined
from worker import monthly_revenue as mr
from worker import pipeline, sources, trading_calendar

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SNAPSHOTS = FIXTURES / "monthly_revenue"
PAGES = FIXTURES / "mops_t21sc03"
# 2026-11-06 12:00 Taipei: 115/09's deadline (10/10, a Saturday, so 10/12) has
# passed, 115/10's (11/10) is ahead.
NOW = datetime(2026, 11, 6, 4, 0)
SEPTEMBER = mr.Month(2026, 9)
DAY = date(2026, 9, 4)  # FixtureFetcher's session
INSTRUMENTS = (
    ("TWSE", "1101"),
    ("TWSE", "2330"),
    ("TWSE", "2884"),
    ("TWSE", "1256"),
    ("TPEx", "6488"),
    ("TPEx", "4442"),
)


def snapshot(exchange: str) -> list[dict]:
    name = "t187ap05_L" if exchange == "TWSE" else "mopsfin_t187ap05_O"
    return json.loads((SNAPSHOTS / f"{name}_11509.json").read_text(encoding="utf-8"))


def page_html(market: str, page: int, month: mr.Month = SEPTEMBER) -> str:
    html = (PAGES / f"{market}_115_9_{page}.html").read_text(encoding="utf-8")
    return html.replace("115年9月份", f"{month.year - 1911}年{month.month}月份")


class PageFetcher:
    """Answers each t21sc03 URL from the fixtures; records every URL."""

    def __init__(self, fail=()):
        self.urls: list[str] = []
        self.fail = set(fail)

    def __call__(self, url):
        self.urls.append(url)
        if url in self.fail:
            raise sources.OfficialDataError("fixture outage")
        market, rest = url.split("/t21/")[1].split("/t21sc03_")
        year, month, page = rest.removesuffix(".html").split("_")
        return page_html(market, int(page), mr.Month(int(year) + 1911, int(month)))


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch, frozen_utcnow):
    def forbidden(*args, **kwargs):
        raise AssertionError("network forbidden in monthly revenue tests")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setattr(main_module, "check_database_readiness", lambda: None)
    frozen_utcnow.at = NOW
    return frozen_utcnow


@pytest.fixture
def factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'revenue.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    made = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with made() as db:
        for exchange, symbol in INSTRUMENTS:
            db.add(
                Instrument(
                    market="TW",
                    exchange=exchange,
                    symbol=symbol,
                    name=symbol,
                    instrument_type="stock",
                    status="active",
                )
            )
        db.commit()
    yield made
    engine.dispose()


def store_calendar(db, years):
    def fetcher(url, **_kwargs):
        year = int(url.split("date=")[1][:4])
        return json.loads(
            (FIXTURES / "trading_calendar" / f"{year}.json").read_text("utf-8")
        )

    trading_calendar.store_trading_calendar(
        db, years, run_date=date(2026, 10, 26), fetcher=fetcher
    )
    db.commit()


def rows(db) -> dict[tuple[str, str], MonthlyRevenue]:
    query = select(Instrument.symbol, MonthlyRevenue).join(
        Instrument, Instrument.id == MonthlyRevenue.instrument_id
    )
    return {
        (symbol, row.revenue_month.strftime("%Y-%m")): row
        for symbol, row in db.execute(query).all()
    }


def backfill(factory, fetcher=None, **kwargs):
    with factory() as db:
        return mr.backfill_monthly_revenues(
            db,
            fetcher=fetcher or PageFetcher(),
            sleep=lambda _seconds: None,
            **kwargs,
        )


def instruments(db):
    return {
        (item.exchange, item.symbol): item for item in db.scalars(select(Instrument))
    }


def raw(db, sha="s1"):
    row = RawPayload(source="twse", endpoint="t187ap05_L", sha256=sha)
    db.add(row)
    db.flush()
    return row.id


# --- the OpenAPI snapshot -----------------------------------------------------


def test_the_snapshot_reads_month_values_and_its_release_date():
    records = sources.parse_monthly_revenue_rows(
        snapshot("TWSE"),
        exchange="TWSE",
        requested_date=date(2026, 11, 6),
        payload_sha256="abc",
    )
    by_symbol = {record.symbol: record for record in records}
    assert set(by_symbol) == {"1101", "2330", "1256"}
    tsmc = by_symbol["2330"]
    assert (
        tsmc.revenue_month,
        tsmc.revenue,
        tsmc.prior_year_revenue,
        tsmc.yoy,
        tsmc.cumulative_revenue,
        tsmc.announcement_date,
        tsmc.source,
        tsmc.payload_sha256,
    ) == (
        date(2026, 9, 1),
        511857399.0,
        330980920.0,
        54.64861207105231,
        3898726974.0,
        date(2026, 10, 17),
        "mops_t187ap05",
        "abc",
    )
    assert tsmc.details["announcement_basis"] == "release_date"
    assert tsmc.details["備註"] == "因先進製程產品需求增加所致。"


def test_a_blank_percentage_is_no_value_not_zero():
    rows_ = snapshot("TPEx")
    rows_[0]["營業收入-去年同月增減(%)"] = ""
    (first, *_) = sources.parse_monthly_revenue_rows(
        rows_, exchange="TPEx", requested_date=date(2026, 11, 6)
    )
    assert (first.symbol, first.yoy, first.revenue) == ("4442", None, 277084.0)


def test_a_historical_collect_before_the_release_date_reads_no_month():
    assert (
        sources.parse_monthly_revenue_rows(
            snapshot("TWSE"), exchange="TWSE", requested_date=date(2026, 10, 16)
        )
        == []
    )


def _changed(index, **changes):
    rows_ = snapshot("TWSE")
    rows_[index].update(changes)
    return rows_


@pytest.mark.parametrize(
    "payload,message",
    [
        pytest.param([], "non-empty list", id="empty"),
        pytest.param({"data": snapshot("TWSE")}, "non-empty list", id="not-a-list"),
        pytest.param(
            _changed(1, 資料年月="11508"), "share one 資料年月", id="two-months"
        ),
        pytest.param(_changed(0, 資料年月=""), "share one 資料年月", id="no-month"),
        pytest.param(_changed(2, 公司代號="1101"), "1101 twice", id="duplicate"),
        pytest.param(
            _changed(0, 出表日期="1150930"), "出表日期", id="released-in-month"
        ),
        pytest.param(_changed(0, 出表日期=""), "出表日期", id="no-release-date"),
        pytest.param(
            [{**snapshot("TWSE")[0], "公司代號": ""}], "no company", id="no-company"
        ),
    ],
)
def test_a_snapshot_that_cannot_be_read_as_one_month_is_rejected(payload, message):
    with pytest.raises(sources.OfficialDataError, match=message):
        sources.parse_monthly_revenue_rows(
            payload, exchange="TWSE", requested_date=date(2026, 11, 6)
        )


# --- collect (AC-2) -------------------------------------------------------------


class RevenueFetcher(CodedFetcher):
    """The fixture's snapshots (1101 and 7001, August, released 09/03) plus 9998, not an instrument."""

    def __call__(self, url, **kwargs):
        payload = super().__call__(url, **kwargs)
        if url == sources.TPEX_MONTHLY_REVENUE_ENDPOINT:
            return payload + [{**payload[0], "公司代號": "9998"}]
        return payload


@pytest.fixture
def collect_db(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'collect.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    made = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(pipeline, "SessionLocal", made)
    monkeypatch.setattr(pipeline, "init_db", lambda: None)
    yield made
    engine.dispose()


def test_collect_writes_the_snapshot_month_and_a_rerun_changes_nothing(collect_db):
    first = pipeline.collect(DAY, adapter=combined(RevenueFetcher()))

    assert first["status"] == "success", first
    assert first["noncore_warnings"] == []
    with collect_db() as db:
        stored = rows(db)
        assert set(stored) == {("1101", "2026-08"), ("7001", "2026-08")}
        row = stored[("1101", "2026-08")]
        assert (row.revenue, row.yoy, row.announcement_date, row.source) == (
            1000.0,
            25.0,
            date(2026, 9, 3),
            "mops_t187ap05",
        )
        capture = db.get(RawPayload, row.raw_payload_id)
        assert capture.endpoint == sources.TWSE_MONTHLY_REVENUE_ENDPOINT
        assert capture.ingestion_run_id == first["run_id"]
        run = db.get(IngestionRun, first["run_id"])
        # 9998 is not a collected instrument.
        assert run.metadata_json["monthly_revenues"] == {
            "inserted": 2,
            "outside_universe": 1,
        }
        collected_at = row.collected_at

        raw_payload_id = row.raw_payload_id

    # A same-day collect reuses the finished run; force re-collects the session.
    second = pipeline.collect(DAY, adapter=combined(RevenueFetcher()), force=True)

    assert second["status"] == "success", second
    assert "idempotent_reuse" not in second
    with collect_db() as db:
        run = db.get(IngestionRun, second["run_id"])
        assert run.metadata_json["monthly_revenues"] == {
            "unchanged": 2,
            "outside_universe": 1,
        }
        row = rows(db)[("1101", "2026-08")]
        # Unchanged rows keep the capture their values came from.
        assert (row.collected_at, row.raw_payload_id) == (collected_at, raw_payload_id)
        assert db.scalar(select(func.count()).select_from(MonthlyRevenue)) == 2


def test_a_failed_snapshot_is_a_noncore_warning_and_the_collect_succeeds(collect_db):
    failing = (
        sources.TWSE_MONTHLY_REVENUE_ENDPOINT,
        sources.TPEX_MONTHLY_REVENUE_ENDPOINT,
    )
    result = pipeline.collect(DAY, adapter=combined(OutageFetcher(failing)))

    assert result["status"] == "success", result
    assert result["core_warnings"] == []
    assert [w.split(":")[0] for w in result["noncore_warnings"]] == [
        "TWSE monthly revenue unavailable",
        "TPEx monthly revenue unavailable",
    ]
    with collect_db() as db:
        assert db.scalar(select(func.count()).select_from(MonthlyRevenue)) == 0


def test_an_unreadable_snapshot_writes_nothing_and_is_noncore(collect_db):
    class TwoMonths(RevenueFetcher):
        def __call__(self, url, **kwargs):
            payload = super().__call__(url, **kwargs)
            if url == sources.TWSE_MONTHLY_REVENUE_ENDPOINT:
                return payload + [
                    {**payload[0], "公司代號": "2330", "資料年月": "11507"}
                ]
            return payload

    result = pipeline.collect(DAY, adapter=combined(TwoMonths()))

    assert result["status"] == "success", result
    (warning,) = result["noncore_warnings"]
    assert warning.startswith("TWSE monthly revenue unavailable: OfficialDataError: ")
    with collect_db() as db:
        assert set(rows(db)) == {("7001", "2026-08")}


def test_a_store_failure_is_that_exchanges_noncore_warning(factory):
    records = sources.parse_monthly_revenue_rows(
        snapshot("TWSE"), exchange="TWSE", requested_date=date(2026, 11, 6)
    ) + sources.parse_monthly_revenue_rows(
        snapshot("TPEx"),
        exchange="TPEx",
        requested_date=date(2026, 11, 6),
        payload_sha256="s1",
    )
    warnings: list[str] = []
    with factory() as db:
        identifier = raw(db)
        counts = mr.store_monthly_revenues(
            db,
            records,
            instruments(db),
            {"s1": identifier}.get,  # the TWSE rows have no raw
            warnings,
        )
        db.commit()
        assert counts == {"failed": 3, "inserted": 2}
        assert set(rows(db)) == {("6488", "2026-09"), ("4442", "2026-09")}
    (warning,) = warnings
    assert warning.startswith("TWSE monthly revenue unavailable: ValueError: ")


def test_monthly_revenue_warnings_are_noncore():
    core, noncore = pipeline.split_collect_warnings(
        [
            sources.monthly_revenue_warning("TWSE", sources.OfficialDataError("x")),
            sources.monthly_revenue_warning("TPEx", ValueError("y")),
            "monthly revenue unavailable",
        ]
    )
    assert len(noncore) == 2 and core == ["monthly revenue unavailable"]


def test_a_historical_batch_never_reads_the_snapshots(tmp_path, monkeypatch):
    fetcher = RevenueFetcher()
    adapter = sources.OfficialMarketDataAdapter(
        sources.TwseAdapter(fetcher, snapshot_feeds=False),
        sources.TpexAdapter(fetcher, snapshot_feeds=False),
    )
    batch = adapter.fetch(DAY, DAY)
    assert sources.TWSE_MONTHLY_REVENUE_ENDPOINT not in fetcher.calls
    assert sources.TPEX_MONTHLY_REVENUE_ENDPOINT not in fetcher.calls
    assert batch.monthly_revenues == []


# --- the t21sc03 page -----------------------------------------------------------


def test_the_domestic_page_reads_every_company_and_skips_industry_totals():
    parsed = mr.parse_page(page_html("sii", 0), "sii", SEPTEMBER, 0)
    by_symbol = {row.symbol: row for row in parsed}
    assert list(by_symbol) == ["1101", "1102", "2330", "2816", "2884"]
    tsmc = by_symbol["2330"]
    assert (
        tsmc.name,
        tsmc.revenue,
        tsmc.prior_year_revenue,
        tsmc.yoy,
        tsmc.cumulative_revenue,
    ) == ("台積電", 511857399.0, 330980920.0, 54.64, 3898726974.0)
    assert tsmc.cells["備註"] == "因先進製程產品需求增加所致。"


def test_the_foreign_pages_list_ky_and_dr_companies():
    assert [
        row.symbol for row in mr.parse_page(page_html("sii", 1), "sii", SEPTEMBER, 1)
    ] == [
        "1256",
        "9105",
    ]
    assert [
        row.symbol for row in mr.parse_page(page_html("otc", 1), "otc", SEPTEMBER, 1)
    ] == [
        "4442",
        "5543",
    ]


@pytest.mark.parametrize(
    "html,market,month,page,message",
    [
        pytest.param(
            page_html("sii", 0),
            "sii",
            mr.Month(2026, 8),
            0,
            "not the",
            id="other-month",
        ),
        pytest.param(
            page_html("sii", 0), "otc", SEPTEMBER, 0, "not the", id="other-market"
        ),
        pytest.param(
            page_html("sii", 0),
            "sii",
            SEPTEMBER,
            1,
            "no 全部國外上市公司合計",
            id="other-page",
        ),
        pytest.param(
            page_html("sii", 0).replace("當月累計營收", "累計營收", 1),
            "sii",
            SEPTEMBER,
            0,
            "columns changed",
            id="header",
        ),
        pytest.param(
            page_html("sii", 0).replace("<td align=left>台泥</td>", "", 1),
            "sii",
            SEPTEMBER,
            0,
            "malformed row",
            id="short-row",
        ),
        pytest.param(
            page_html("sii", 0).replace(
                "<td align=center>1102</td>", "<td align=center>1101</td>", 1
            ),
            "sii",
            SEPTEMBER,
            0,
            "1101 twice",
            id="duplicate",
        ),
        pytest.param(
            "<html>FOR SECURITY REASONS, THIS PAGE CAN NOT BE ACCESSED!</html>",
            "sii",
            SEPTEMBER,
            0,
            "refused",
            id="blocked",
        ),
    ],
)
def test_a_page_that_cannot_be_trusted_is_rejected(html, market, month, page, message):
    with pytest.raises(sources.OfficialDataError, match=message):
        mr.parse_page(html, market, month, page)


def test_fetch_page_returns_the_big5_bytes_and_retries_a_502(monkeypatch):
    body = page_html("sii", 1).encode("cp950")
    answers = [
        httpx.Response(502, content=b"Unreachable Server"),
        httpx.Response(200, content=body),
    ]
    slept: list[float] = []
    monkeypatch.setattr(mr.httpx, "get", lambda *args, **kwargs: answers.pop(0))
    monkeypatch.setattr(mr, "_throttle_official_host", lambda url: None)
    monkeypatch.setattr(mr.time, "sleep", slept.append)

    content = mr.fetch_page(mr.page_url("sii", SEPTEMBER, 1))

    # The bytes as they came: the raw keeps them when they are not all cp950.
    assert content == body
    html, undecodable = mr.decode_page(content)
    assert undecodable == []
    assert answers == []
    # Seconds, not a fraction: the probe's 502 cleared 10 s later (review of PR #533).
    assert slept == [5.0]
    assert [row.name for row in mr.parse_page(html, "sii", SEPTEMBER, 1)] == [
        "鮮活果汁-KY",
        "泰金寶-DR",
    ]


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param(lambda: httpx.Response(502, content=b"x"), id="502"),
        pytest.param(lambda: httpx.Response(429, content=b"x"), id="429"),
        pytest.param(
            lambda: (_ for _ in ()).throw(httpx.ConnectError("down")), id="transport"
        ),
    ],
)
def test_fetch_page_waits_5_10_20_seconds_then_fails(monkeypatch, answer):
    calls: list[str] = []
    slept: list[float] = []

    def get(url, **kwargs):
        calls.append(url)
        return answer()

    monkeypatch.setattr(mr.httpx, "get", get)
    monkeypatch.setattr(mr, "_throttle_official_host", lambda url: None)
    monkeypatch.setattr(mr.time, "sleep", slept.append)

    with pytest.raises(sources.OfficialDataError, match="retry exhausted"):
        mr.fetch_page(mr.page_url("sii", SEPTEMBER, 0))

    assert len(calls) == 4 and slept == [5.0, 10.0, 20.0]


def test_page_urls_and_deadlines():
    assert mr.page_url("otc", SEPTEMBER, 1) == (
        "https://mopsov.twse.com.tw/nas/t21/otc/t21sc03_115_9_1.html"
    )
    assert mr.nominal_deadline(mr.Month(2026, 12)) == date(2027, 1, 10)
    assert mr.Month.latest_ended(date(2026, 1, 3)) == mr.Month(2025, 12)
    assert [m.label for m in mr.month_range(mr.Month(2026, 2), 3)] == [
        "2025-12",
        "2026-01",
        "2026-02",
    ]


# --- backfill -----------------------------------------------------------------


def test_backfill_writes_both_markets_and_pages_and_a_rerun_changes_nothing(factory):
    with factory() as db:
        store_calendar(db, [2026])
    fetcher = PageFetcher()

    first = backfill(factory, fetcher, months=1, end=SEPTEMBER)

    assert fetcher.urls == [
        mr.page_url("sii", SEPTEMBER, 0),
        mr.page_url("sii", SEPTEMBER, 1),
        mr.page_url("otc", SEPTEMBER, 0),
        mr.page_url("otc", SEPTEMBER, 1),
    ]
    assert first["status"] == "success", first
    assert (first["requests"], first["inserted"], first["outside_universe"]) == (
        4,
        6,
        5,
    )
    with factory() as db:
        stored = rows(db)
        assert set(stored) == {
            (symbol, "2026-09")
            for symbol in ("1101", "2330", "2884", "1256", "6488", "4442")
        }
        tsmc = stored[("2330", "2026-09")]
        # 10/10 is a Saturday; the deadline rolls to Monday 10/12.
        assert (tsmc.announcement_date, tsmc.source, tsmc.yoy) == (
            date(2026, 10, 12),
            "mops_t21sc03",
            54.64,
        )
        assert tsmc.data_json["announcement_basis"] == "statutory_deadline"
        assert tsmc.data_json["statutory_deadline"] == "2026-10-12"
        assert tsmc.data_json["deadline_calendar"] == "twse_holiday_schedule"
        assert tsmc.data_as_of == "2026-09-30"
        capture = db.get(RawPayload, tsmc.raw_payload_id)
        assert capture.endpoint == mr.page_url("sii", SEPTEMBER, 0)
        run = db.get(IngestionRun, first["run_id"])
        assert run.run_type == "revenue_backfill" and run.status == "success"
        assert set(run.metadata_json["coverage_manifest"]) == {
            "2026-09:sii:0",
            "2026-09:sii:1",
            "2026-09:otc:0",
            "2026-09:otc:1",
        }

    second = backfill(factory, months=1, end=SEPTEMBER)

    assert second["status"] == "success"
    assert (second["changed"], second["unchanged"]) == (0, 6)


def test_backfill_keeps_snapshot_values_and_only_moves_their_date_earlier(factory):
    records = sources.parse_monthly_revenue_rows(
        snapshot("TWSE"),
        exchange="TWSE",
        requested_date=date(2026, 11, 6),
        payload_sha256="s1",
    )
    with factory() as db:
        identifier = raw(db)
        assert mr.store_monthly_revenues(
            db, records, instruments(db), {"s1": identifier}.get, []
        ) == {"inserted": 3}
        db.commit()

    result = backfill(factory, months=1, end=SEPTEMBER)

    # 1101, 2330 and 1256 had snapshot rows; 2884, 6488, 4442 are new.
    assert (result["dated"], result["inserted"]) == (3, 3)
    with factory() as db:
        tsmc = rows(db)[("2330", "2026-09")]
        assert (tsmc.source, tsmc.yoy, tsmc.raw_payload_id) == (
            "mops_t187ap05",
            54.64861207105231,
            identifier,
        )
        assert tsmc.announcement_date == date(2026, 10, 12)
        assert tsmc.data_json["announcement_basis"] == "statutory_deadline"
        assert tsmc.data_json["營業收入-當月營收"] == "511857399"

    # A later snapshot (restamped 出表日期) keeps the earlier date and changes nothing.
    restamped = [{**row, "出表日期": "1151105"} for row in snapshot("TWSE")]
    later = sources.parse_monthly_revenue_rows(
        restamped,
        exchange="TWSE",
        requested_date=date(2026, 11, 6),
        payload_sha256="s2",
    )
    with factory() as db:
        second = raw(db, "s2")
        assert mr.store_monthly_revenues(
            db, later, instruments(db), {"s2": second}.get, []
        ) == {"unchanged": 3}
        db.commit()
    assert backfill(factory, months=1, end=SEPTEMBER)["changed"] == 0


def test_a_snapshot_takes_backfilled_values_and_keeps_the_earlier_date(factory):
    backfill(factory, months=1, end=SEPTEMBER)
    records = sources.parse_monthly_revenue_rows(
        snapshot("TWSE"),
        exchange="TWSE",
        requested_date=date(2026, 11, 6),
        payload_sha256="s1",
    )
    with factory() as db:
        identifier = raw(db)
        assert mr.store_monthly_revenues(
            db, records, instruments(db), {"s1": identifier}.get, []
        ) == {"updated": 3}
        db.commit()
        tsmc = rows(db)[("2330", "2026-09")]
        assert (tsmc.source, tsmc.yoy, tsmc.raw_payload_id) == (
            "mops_t187ap05",
            54.64861207105231,
            identifier,
        )
        # Without a 2026 holiday calendar the weekend-only roll gives 10/12 too.
        assert tsmc.announcement_date == date(2026, 10, 12)
        assert tsmc.data_json["announcement_basis"] == "statutory_deadline"
        assert tsmc.data_json["deadline_calendar"] == "weekend_only"


# --- a company's correction: MOPS values win (#543) ------------------------------

# 2330's 115/09 as a snapshot published before a correction: the page (the
# fixture) has 511,857,399 and 3,898,726,974.
BEFORE_CORRECTION = {
    "營業收入-當月營收": "500000000",
    "營業收入-去年同月增減(%)": "51.06612812771786",
    "累計營業收入-當月累計營收": "3886869575",
}


def snapshot_records(sha, corrected=BEFORE_CORRECTION, released=None):
    rows_ = [
        {**row, **(corrected if row["公司代號"] == "2330" else {})}
        for row in snapshot("TWSE")
    ]
    if released:
        rows_ = [{**row, "出表日期": released} for row in rows_]
    return sources.parse_monthly_revenue_rows(
        rows_,
        exchange="TWSE",
        requested_date=date(2026, 11, 6),
        payload_sha256=sha,
    )


def store_snapshot(factory, sha, **kwargs):
    with factory() as db:
        identifier = raw(db, sha)
        counts = mr.store_monthly_revenues(
            db,
            snapshot_records(sha, **kwargs),
            instruments(db),
            {sha: identifier}.get,
            [],
        )
        db.commit()
    return identifier, counts


SUPERSEDED_2330 = {
    "revenue": 500000000.0,
    "prior_year_revenue": 330980920.0,
    "yoy": 51.06612812771786,
    "cumulative_revenue": 3886869575.0,
    "source": "mops_t187ap05",
    "release_date": "2026-10-17",
}


def test_backfill_replaces_a_snapshot_month_the_company_corrected(factory):
    identifier, counts = store_snapshot(factory, "s1")
    assert counts == {"inserted": 3}

    result = backfill(factory, months=1, end=SEPTEMBER)

    # 2330 differs from the page; 1101 and 1256 match it (yoy within the
    # page's truncation) and only take the earlier date.
    assert (result["corrected"], result["dated"], result["inserted"]) == (1, 2, 3)
    assert result["changed"] == 6
    with factory() as db:
        stored = rows(db)
        tsmc = stored[("2330", "2026-09")]
        assert (
            tsmc.revenue,
            tsmc.yoy,
            tsmc.cumulative_revenue,
            tsmc.source,
            tsmc.announcement_date,
        ) == (511857399.0, 54.64, 3898726974.0, "mops_t21sc03", date(2026, 10, 12))
        assert db.get(RawPayload, tsmc.raw_payload_id).endpoint == mr.page_url(
            "sii", SEPTEMBER, 0
        )
        assert tsmc.data_json["superseded_snapshot"] == {
            **SUPERSEDED_2330,
            "raw_payload_id": identifier,
        }
        assert tsmc.data_json["announcement_basis"] == "statutory_deadline"
        assert tsmc.data_json["當月營收"] == "511,857,399"
        # The same values are not a correction.
        cement = stored[("1101", "2026-09")]
        assert (cement.source, cement.yoy) == ("mops_t187ap05", 7.626848357921993)
        assert "superseded_snapshot" not in cement.data_json
        assert "superseded_snapshot" not in stored[("2884", "2026-09")].data_json

    # The snapshot republishes the replaced value (restamped): nothing goes back.
    _second, counts = store_snapshot(factory, "s2", released="1151105")
    assert counts == {"unchanged": 3}
    # A rerun of the backfill changes nothing and keeps the replaced value.
    again = backfill(factory, months=1, end=SEPTEMBER)
    assert (again["changed"], again["unchanged"]) == (0, 6)
    with factory() as db:
        tsmc = rows(db)[("2330", "2026-09")]
        assert (tsmc.revenue, tsmc.source) == (511857399.0, "mops_t21sc03")
        assert tsmc.data_json["superseded_snapshot"]["raw_payload_id"] == identifier


def test_a_snapshot_after_a_correction_never_writes_its_values_back(factory):
    store_snapshot(factory, "s1")
    backfill(factory, months=1, end=SEPTEMBER)

    # Yet another value (a second correction the page does not show yet): the
    # MOPS values stay, the next backfill decides.
    _identifier, counts = store_snapshot(
        factory, "s2", corrected={"營業收入-當月營收": "520000000"}
    )
    assert counts == {"unchanged": 3}
    with factory() as db:
        tsmc = rows(db)[("2330", "2026-09")]
        assert (tsmc.revenue, tsmc.source) == (511857399.0, "mops_t21sc03")
        assert tsmc.data_json["superseded_snapshot"]["revenue"] == 500000000.0

    # The snapshot now agrees with the page: still the MOPS row, still 已更正.
    _identifier, counts = store_snapshot(factory, "s3", corrected={})
    assert counts == {"unchanged": 3}
    with factory() as db:
        tsmc = rows(db)[("2330", "2026-09")]
        assert tsmc.source == "mops_t21sc03"
        assert tsmc.data_json["superseded_snapshot"]["revenue"] == 500000000.0


def test_a_snapshot_that_differs_from_a_backfilled_month_is_kept_as_replaced(factory):
    backfill(factory, months=1, end=SEPTEMBER)

    identifier, counts = store_snapshot(factory, "s1")

    # 1101 and 1256 match the page and take the snapshot's values and source.
    assert counts == {"corrected": 1, "updated": 2}
    with factory() as db:
        stored = rows(db)
        tsmc = stored[("2330", "2026-09")]
        assert (tsmc.revenue, tsmc.source, tsmc.announcement_date) == (
            511857399.0,
            "mops_t21sc03",
            date(2026, 10, 12),
        )
        assert tsmc.data_json["superseded_snapshot"] == {
            **SUPERSEDED_2330,
            "raw_payload_id": identifier,
        }
        assert stored[("1101", "2026-09")].source == "mops_t187ap05"
        assert "superseded_snapshot" not in stored[("1101", "2026-09")].data_json

    assert store_snapshot(factory, "s2")[1] == {"unchanged": 3}
    assert backfill(factory, months=1, end=SEPTEMBER)["changed"] == 0


def test_a_page_back_on_the_snapshot_value_is_no_longer_corrected(factory):
    store_snapshot(factory, "s1")
    backfill(factory, months=1, end=SEPTEMBER)

    class Reverted(PageFetcher):
        # The page truncates 51.0661 to 51.06.
        def __call__(self, url):
            html = super().__call__(url)
            for page_value, snapshot_value in (
                ("511,857,399", "500,000,000"),
                ("3,898,726,974", "3,886,869,575"),
                ("54.64", "51.06"),
            ):
                html = html.replace(page_value, snapshot_value)
            return html

    result = backfill(factory, Reverted(), months=1, end=SEPTEMBER)

    assert result["updated"] == 1
    with factory() as db:
        tsmc = rows(db)[("2330", "2026-09")]
        assert (tsmc.revenue, tsmc.source) == (500000000.0, "mops_t21sc03")
        assert "superseded_snapshot" not in tsmc.data_json


@pytest.mark.parametrize(
    "first,second,same",
    [
        pytest.param({"yoy": 54.64861207105231}, {"yoy": 54.64}, True, id="truncated"),
        pytest.param({"yoy": -3.2559}, {"yoy": -3.25}, True, id="negative"),
        pytest.param({"yoy": 54.66}, {"yoy": 54.64}, False, id="yoy"),
        pytest.param({"yoy": None}, {"yoy": None}, True, id="both-blank"),
        pytest.param({"yoy": None}, {"yoy": 0.0}, False, id="one-blank"),
        pytest.param({"revenue": 1.0}, {"revenue": 2.0}, False, id="revenue"),
        pytest.param(
            {"prior_year_revenue": None},
            {"prior_year_revenue": 0.0},
            False,
            id="prior-year",
        ),
        pytest.param(
            {"cumulative_revenue": 3.0},
            {"cumulative_revenue": 4.0},
            False,
            id="cumulative",
        ),
    ],
)
def test_same_month_values(first, second, same):
    base = {
        "revenue": 1.0,
        "prior_year_revenue": 1.0,
        "yoy": 1.0,
        "cumulative_revenue": 1.0,
    }
    assert mr.same_month_values({**base, **first}, {**base, **second}) is same


def test_a_month_before_its_deadline_is_dated_by_the_fetch_day(factory):
    october = mr.Month(2026, 10)
    result = backfill(factory, months=1, end=october)

    assert result["status"] == "success"
    with factory() as db:
        tsmc = rows(db)[("2330", "2026-10")]
        assert tsmc.announcement_date == date(2026, 11, 6)
        assert tsmc.data_json["announcement_basis"] == "first_seen"
        assert tsmc.data_json["statutory_deadline"] == "2026-11-10"


def no_data_html(market: str, month: mr.Month) -> str:
    """The 2026-11-06 sii t21sc03_115_11_0 page (200, 「查無資料」, #539 AC-2)."""

    html = (PAGES / "sii_115_11_0_no_data.html").read_text(encoding="utf-8")
    return html.replace(
        "上市公司115年11月份",
        f"{mr.MARKET_TITLES[market]}公司{month.year - 1911}年{month.month}月份",
    )


class NoDataFetcher(PageFetcher):
    """Answers the months in ``no_data`` with the 「查無資料」 page."""

    def __init__(self, no_data):
        super().__init__()
        self.no_data = set(no_data)

    def __call__(self, url):
        self.urls.append(url)
        market, rest = url.split("/t21/")[1].split("/t21sc03_")
        year, month, _page = rest.removesuffix(".html").split("_")
        month = mr.Month(int(year) + 1911, int(month))
        if month in self.no_data:
            return no_data_html(market, month)
        return super().__call__(url)


def test_a_no_data_page_is_its_own_error_and_other_pages_are_not():
    october = mr.Month(2026, 10)
    with pytest.raises(mr.NoDataPage, match="查無資料"):
        mr.parse_page(no_data_html("otc", october), "otc", october, 1)
    # A page without the total and without the marker is still untrusted.
    html = no_data_html("sii", october).replace("查無資料", "")
    with pytest.raises(sources.OfficialDataError, match="has no") as caught:
        mr.parse_page(html, "sii", october, 0)
    assert not isinstance(caught.value, mr.NoDataPage)


def test_a_month_nobody_has_filed_is_empty_before_its_deadline(factory):
    # 11-06: October is due 11-10.  The window opens on the 1st, before anyone
    # files; the four pages answer 「查無資料」 and the run still succeeds.
    october = mr.Month(2026, 10)
    fetcher = NoDataFetcher({october})
    result = backfill(factory, fetcher, months=2, end=october)

    assert (result["status"], result["requests"], result["warnings"]) == (
        "success",
        8,
        [],
    )
    assert result["aborted"] is None
    for market in ("sii", "otc"):
        for page in (0, 1):
            item = result["pages"][f"2026-10:{market}:{page}"]
            assert (item["status"], item["rows"], item["no_data"]) == ("empty", 0, True)
            assert item["deadline"]["date"] == "2026-11-10"
    with factory() as db:
        assert {month for _symbol, month in rows(db)} == {"2026-09"}


def test_a_month_nobody_has_filed_after_its_deadline_fails(factory, isolated):
    isolated.at = datetime(2026, 11, 12, 4, 0)  # past October's 11-10
    october = mr.Month(2026, 10)
    result = backfill(factory, NoDataFetcher({october}), months=1, end=october)

    assert result["status"] == "partial"
    assert result["aborted"] == "stopped after 3 failures at 2026-10:otc:0"
    assert result["warnings"][0] == (
        "2026-10:sii:0: MOPS t21sc03 sii 2026-10 _0 answered 查無資料"
        " after its deadline 2026-11-10"
    )


@pytest.mark.parametrize("last", ["failed", "empty"])
def test_the_last_page_is_on_the_ingestion_run_when_it_adds_no_row(factory, last):
    """#1744: neither a failed nor an empty page changes the totals."""

    if last == "failed":
        fetcher = PageFetcher({mr.page_url("otc", SEPTEMBER, 1)})
        result = backfill(factory, fetcher, months=1, end=SEPTEMBER)
        key, warnings = "2026-09:otc:1", ["2026-09:otc:1: fixture outage"]
    else:
        october = mr.Month(2026, 10)
        result = backfill(factory, NoDataFetcher({october}), months=2, end=october)
        key, warnings = "2026-10:otc:1", []

    assert (result["warnings"], result["aborted"]) == (warnings, None)
    assert result["pages"][key]["status"] == last
    with factory() as db:
        stored = db.get(IngestionRun, result["run_id"]).metadata_json
    assert set(stored["coverage_manifest"]) == set(result["pages"])
    assert stored["coverage_manifest"][key]["status"] == last
    assert stored["warnings"] == warnings


def test_failed_pages_are_partial_and_three_in_a_row_stop_the_run(factory):
    fail = {
        mr.page_url("sii", mr.Month(2026, 8), 1),
        mr.page_url("otc", mr.Month(2026, 8), 0),
        mr.page_url("otc", mr.Month(2026, 8), 1),
    }
    fetcher = PageFetcher(fail)

    result = backfill(factory, fetcher, months=2, end=SEPTEMBER)

    assert result["status"] == "partial"
    assert result["aborted"] == "stopped after 3 failures at 2026-08:otc:1"
    assert len(fetcher.urls) == 4 and len(result["warnings"]) == 3
    with factory() as db:
        assert {key for key in rows(db)} == {
            ("1101", "2026-08"),
            ("2330", "2026-08"),
            ("2884", "2026-08"),
        }


@pytest.mark.parametrize(
    "kwargs",
    [
        {"months": 0},
        {"months": mr.MAX_MONTHS + 1},
        {"months": 1, "end": mr.Month(2026, 11)},
    ],
)
def test_backfill_refuses_before_any_request(factory, kwargs):
    fetcher = PageFetcher()
    with pytest.raises(ValueError):
        backfill(factory, fetcher, **kwargs)
    assert fetcher.urls == []


def test_a_code_on_both_pages_keeps_the_first_and_is_a_warning(factory):
    # Review of PR #533: _0 and _1 never overlap; if they did, _1 must not
    # silently overwrite the domestic row.
    class Overlapping(PageFetcher):
        def __call__(self, url):
            html = super().__call__(url)
            if url == mr.page_url("sii", SEPTEMBER, 1):
                return html.replace(
                    "<td align=center>1256</td>", "<td align=center>2330</td>"
                )
            return html

    result = backfill(factory, Overlapping(), months=1, end=SEPTEMBER)

    assert result["status"] == "partial"
    assert result["duplicate"] == 1 and result["aborted"] is None
    assert result["warnings"] == [
        "2026-09:sii:1: 2330 also on another page this month; kept the first page's row"
    ]
    assert result["pages"]["2026-09:sii:1"]["duplicate_codes"] == ["2330"]
    with factory() as db:
        tsmc = rows(db)[("2330", "2026-09")]
        assert (tsmc.revenue, tsmc.data_json["page"]) == (511857399.0, 0)


@pytest.mark.parametrize("module", ["monthly", "quarterly"])
def test_a_backfill_run_is_dated_by_the_taipei_day(factory, isolated, module):
    # Review of PR #533: 2026-11-05 20:00 UTC is 2026-11-06 in Taipei.
    from test_quarterly_fundamentals import PageFetcher as QuarterFetcher
    from worker import quarterly_fundamentals as qf

    isolated.at = datetime(2026, 11, 5, 20, 0)
    with factory() as db:
        if module == "monthly":
            result = mr.backfill_monthly_revenues(
                db, months=1, end=SEPTEMBER, fetcher=PageFetcher(), sleep=lambda s: None
            )
        else:
            result = qf.backfill_quarterly_fundamentals(
                db,
                quarters=1,
                end=qf.Quarter(2026, 2),
                fetcher=QuarterFetcher(),
                sleep=lambda s: None,
            )
        assert db.get(IngestionRun, result["run_id"]).run_date == date(2026, 11, 6)


def test_run_revenue_backfill_reports_a_bad_month(monkeypatch):
    assert mr.run_revenue_backfill(24, "2026-13")["status"] == "failed"


# --- the stock page's as-of filter (AC-2) -----------------------------------------


def test_the_stock_page_hides_a_month_until_its_availability_date(factory):
    with factory() as db:
        store_calendar(db, [2026])
    backfill(factory, months=2, end=SEPTEMBER)

    def override_get_db():
        with factory() as db:
            yield db

    app.dependency_overrides[api_module.get_db] = override_get_db
    try:
        with TestClient(app) as client:

            def months(as_of):
                body = client.get(
                    "/api/stocks/TWSE/2330", params={"as_of": as_of}
                ).json()
                return [row["revenue_month"] for row in body["monthly_revenues"]]

            # 115/08's deadline is 9/10 (a Thursday), 115/09's rolls to 10/12.
            assert months("2026-09-09") == []
            assert months("2026-09-10") == ["2026-08"]
            assert months("2026-10-11") == ["2026-08"]
            assert months("2026-10-12") == ["2026-09", "2026-08"]
            body = client.get(
                "/api/stocks/TWSE/2330", params={"as_of": "2026-10-12"}
            ).json()
            assert body["monthly_revenues"][0] == {
                "revenue_month": "2026-09",
                "revenue": 511857399.0,
                "prior_year_revenue": 330980920.0,
                "yoy": 54.64,
                "cumulative_revenue": 3898726974.0,
                "announcement_date": "2026-10-12",
                "announcement_basis": "statutory_deadline",
                "source": "mops_t21sc03",
                "data_as_of": "2026-09-30",
                "corrected": False,
                "superseded_snapshot": None,
            }
    finally:
        app.dependency_overrides.pop(api_module.get_db, None)


def test_the_stock_page_shows_a_corrected_month_and_its_snapshot_value(factory):
    with factory() as db:
        store_calendar(db, [2026])
    store_snapshot(factory, "s1")
    backfill(factory, months=1, end=SEPTEMBER)

    def override_get_db():
        with factory() as db:
            yield db

    app.dependency_overrides[api_module.get_db] = override_get_db
    try:
        with TestClient(app) as client:

            def september(symbol):
                body = client.get(
                    f"/api/stocks/TWSE/{symbol}", params={"as_of": "2026-11-06"}
                ).json()
                (row,) = body["monthly_revenues"]
                return row

            tsmc = september("2330")
            assert (tsmc["revenue"], tsmc["source"], tsmc["corrected"]) == (
                511857399.0,
                "mops_t21sc03",
                True,
            )
            # The raw payload id stays in the DB, not on the page.
            assert tsmc["superseded_snapshot"] == SUPERSEDED_2330
            cement = september("1101")
            assert (cement["corrected"], cement["superseded_snapshot"]) == (
                False,
                None,
            )
    finally:
        app.dependency_overrides.pop(api_module.get_db, None)


# --- pages that are not all cp950 (#774) --------------------------------------

# 2539 櫻花建's row of the 2013-02 sii ``_0`` page as fetched (#702 probe,
# t21sc03_102_2_0_sii.html bytes 293810..294325): its 備註 has two Big5
# user-defined characters cp950 has no mapping for, ``c8 ba`` before 璀璨 and
# ``c8 bb`` before 未達, at bytes 446 and 456 of the row.
ROW_2539 = (PAGES / "sii_102_2_0_row_2539.bin").read_bytes()
ROW_OFFSETS = (446, 456)


def page_with_2539(row: bytes = ROW_2539) -> tuple[bytes, int]:
    """The 115/09 sii ``_0`` page as bytes with 2539's row after 1102's; where."""

    page = page_html("sii", 0).encode("cp950")
    at = page.index(b"</tr>", page.index(b">1102<")) + len(b"</tr>")
    return page[:at] + row + page[at:], at


class BytesFetcher(PageFetcher):
    """Answers bytes, as ``fetch_page``; ``sii`` ``_0`` is ``page``."""

    def __init__(self, page: bytes):
        super().__init__()
        self.page = page

    def __call__(self, url):
        if url == mr.page_url("sii", SEPTEMBER, 0):
            self.urls.append(url)
            return self.page
        return super().__call__(url).encode("cp950")


def stored_payload(db, url) -> dict:
    raw = db.scalars(select(RawPayload).where(RawPayload.endpoint == url)).one()
    return json.loads(read_raw_bytes(raw.payload_path).decode("utf-8"))


def test_an_undecodable_character_is_one_replacement_not_a_garbled_neighbour():
    # c8 ba, then 璀 (bd 41): errors="replace" drops only c8 and reads ba bd as
    # 瑤, so 璀 is lost without a trace; both bytes of c8 ba are one character.
    sample = b"\xc8\xba\xbd\x41\xc0\xf6"
    assert sample.decode("cp950", errors="replace") == "\ufffd瑤A璨"

    assert mr.decode_page(sample) == ("\ufffd璀璨", [{"offset": 0, "bytes": "c8ba"}])
    # A lead byte before a byte that cannot follow it: only the lead byte goes.
    assert mr.decode_page(b"\xc8<td>") == ("\ufffd<td>", [{"offset": 0, "bytes": "c8"}])
    text, found = mr.decode_page(ROW_2539)
    assert "新個案\ufffd璀璨工學\ufffd未達產權過戶階段" in text
    assert found == [
        {"offset": ROW_OFFSETS[0], "bytes": "c8ba"},
        {"offset": ROW_OFFSETS[1], "bytes": "c8bb"},
    ]


def test_up_to_eight_undecodable_characters_are_read():
    assert mr.decode_page(b"\xc8\xba" * 8)[0] == "\ufffd" * 8
    text, found = mr.decode_page(b"\xc8\xba" * 20)
    assert text is None and len(found) == mr.MAX_UNDECODABLE + 1


def test_a_page_with_undecodable_characters_in_a_remark_is_written(factory):
    page, at = page_with_2539()
    with factory() as db:
        db.add(
            Instrument(
                market="TW",
                exchange="TWSE",
                symbol="2539",
                name="櫻花建",
                instrument_type="stock",
                status="active",
            )
        )
        db.commit()

    result = backfill(factory, BytesFetcher(page), months=1, end=SEPTEMBER)

    first, second = (at + offset for offset in ROW_OFFSETS)
    assert result["status"] == "partial", result
    assert result["warnings"] == [
        f"2026-09:sii:0: 2 undecodable cp950 characters replaced with U+FFFD "
        f"at bytes {first}, {second}: 2539 備註 ×2"
    ]
    assert result["pages"]["2026-09:sii:0"]["undecodable"] == [
        {"offset": first, "bytes": "c8ba"},
        {"offset": second, "bytes": "c8bb"},
    ]
    with factory() as db:
        row = rows(db)[("2539", "2026-09")]
        assert (row.revenue, row.prior_year_revenue, row.yoy) == (
            270.0,
            11965.0,
            -97.74,
        )
        assert "新個案\ufffd璀璨工學\ufffd未達" in row.data_json["備註"]
        stored = stored_payload(db, mr.page_url("sii", SEPTEMBER, 0))
        # The bytes as they came, beside the text read from them.
        assert base64.b64decode(stored["content_base64"]) == page
        assert stored["undecodable"] == result["pages"]["2026-09:sii:0"]["undecodable"]
        assert "櫻花建" in stored["html"]
        assert rows(db)[("2330", "2026-09")].revenue == 511857399.0


@pytest.mark.parametrize(
    "row, where",
    [
        # In 當月營收: 2,70 would be read as a number.
        pytest.param(ROW_2539.replace(b" 270<", b" 2\xc8\xba70<", 1), 1, id="amount"),
        # In the code: the row would not be a company row and be lost, its
        # remark with it.
        pytest.param(ROW_2539.replace(b">2539<", b">25\xc8\xba39<", 1), 3, id="code"),
    ],
)
def test_an_undecodable_character_outside_a_name_or_remark_fails_the_page(
    factory, row, where
):
    page, _at = page_with_2539(row)

    result = backfill(factory, BytesFetcher(page), months=1, end=SEPTEMBER)

    item = result["pages"]["2026-09:sii:0"]
    assert item["status"] == "failed"
    assert item["error"] == (
        f"MOPS t21sc03 sii 2026-09 _0 has {where} undecodable characters "
        "outside 公司名稱／備註"
    )
    with factory() as db:
        assert ("1101", "2026-09") not in rows(db)
        # The raw is kept all the same.
        stored = stored_payload(db, mr.page_url("sii", SEPTEMBER, 0))
        assert base64.b64decode(stored["content_base64"]) == page


def test_more_than_eight_undecodable_characters_fail_the_page_and_keep_the_raw(
    factory,
):
    page, at = page_with_2539(ROW_2539.replace(b"\xc8\xba", b"\xc8\xba" * 8, 1))

    result = backfill(factory, BytesFetcher(page), months=1, end=SEPTEMBER)

    item = result["pages"]["2026-09:sii:0"]
    url = mr.page_url("sii", SEPTEMBER, 0)
    assert item["status"] == "failed"
    assert item["error"] == (
        f"{url} is not cp950: more than 8 undecodable characters, "
        f"the first at byte {at + ROW_OFFSETS[0]}"
    )
    assert result["warnings"][0] == f"2026-09:sii:0: {item['error']}"
    with factory() as db:
        stored = stored_payload(db, url)
        assert "html" not in stored
        assert base64.b64decode(stored["content_base64"]) == page
        assert len(stored["undecodable"]) == mr.MAX_UNDECODABLE + 1
        assert ("1101", "2026-09") not in rows(db)


def test_a_page_that_is_all_cp950_keeps_its_raw_as_before(factory):
    result = backfill(
        factory,
        BytesFetcher(page_html("sii", 0).encode("cp950")),
        months=1,
        end=SEPTEMBER,
    )

    assert result["status"] == "success", result
    url = mr.page_url("sii", SEPTEMBER, 0)
    before = {"endpoint": url, "method": "GET", "encoding": "cp950"}
    before["html"] = page_html("sii", 0)
    with factory() as db:
        raw = db.scalars(select(RawPayload).where(RawPayload.endpoint == url)).one()
        assert stored_payload(db, url) == before
    assert raw.sha256 == hashlib.sha256(sources._encode_payload(before)).hexdigest()


def test_a_text_answer_with_replacements_is_reported_too(factory):
    # Review of PR #778: a fetcher answering text (a test's, a replay of a
    # stored ``html``) has no bytes to point at; its U+FFFD still give a
    # warning, so the run is not ``success``.
    text, _found = mr.decode_page(page_with_2539()[0])

    class TextFetcher(PageFetcher):
        def __call__(self, url):
            if url == mr.page_url("sii", SEPTEMBER, 0):
                self.urls.append(url)
                return text
            return super().__call__(url)

    result = backfill(factory, TextFetcher(), months=1, end=SEPTEMBER)

    assert result["status"] == "partial", result
    assert result["warnings"] == [
        "2026-09:sii:0: 2 U+FFFD in the page text: 2539 備註 ×2"
    ]


def test_a_no_data_page_with_an_undecodable_character_says_where_it_is(factory):
    october = mr.Month(2026, 10)
    page = no_data_html("sii", october).encode("cp950")
    at = page.index("查無資料".encode("cp950"))
    page = page[:at] + b"\xc8\xba" + page[at:]

    class Fetcher(NoDataFetcher):
        def __call__(self, url):
            if url == mr.page_url("sii", october, 0):
                self.urls.append(url)
                return page
            return super().__call__(url)

    result = backfill(factory, Fetcher({october}), months=1, end=october)

    assert result["pages"]["2026-10:sii:0"]["status"] == "empty"
    assert result["warnings"] == [
        f"2026-10:sii:0: 1 undecodable cp950 characters replaced with U+FFFD "
        f"at bytes {at}: no company row"
    ]
