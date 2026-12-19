"""collect's quarterly statements step: the OpenAPI summaries (Issue #1643 AC-1).

The ``ci``, ``basi`` and ``fh`` answers are rows of the real summaries of 2026-12-18
(``fixtures/quarterly_statements``, from #1617's requests); the other formats are
made up here with the column names of the two swaggers, each exchange's identity
columns as its feed names them.  Every table is an in-memory copy, its 出表日期
rewritten to the day asked.
"""

from __future__ import annotations

import copy
import json
import socket
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import IngestionRun, Instrument, QuarterlyStatement, RawPayload
from test_daily_schedule import CodedFetcher
from worker import pipeline, sources
from worker import quarterly_statements_collect as qc
from worker.sources import OfficialDataError

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "quarterly_statements"
T = date(2026, 12, 18)
NEXT = date(2026, 12, 21)
Q3 = date(2026, 9, 30)

TWSE_ID = {"出表日期": "1151218", "年度": "115", "季別": "3"}


def load(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def made(ident: dict[str, str], code_key: str, code: str, cells: dict[str, str]):
    return {**ident, code_key: code, "公司名稱": code, **cells}


# Made-up rows: exchange, table, format -> rows; identity keys as each swagger names them.
TPEX_EN = {"Date": "1151218", "Year": "115", "Season": "3"}
TPEX_MIXED = {"Date": "1151218", "年度": "115", "季別": "3"}
TPEX_ZH = {"出表日期": "1151218", "年度": "115", "季別": "3"}
SC, ZH = "SecuritiesCompanyCode", "公司代號"
MADE = {
    ("TWSE", "balance", "bd"): [
        made(
            TWSE_ID,
            ZH,
            "6005",
            {
                "流動資產": "90000.00",
                "非流動資產": "10000.00",
                "資產總計": "100000.00",
                "流動負債": "60000.00",
                "非流動負債": "5000.00",
                "負債總計": "65000.00",
                "股本": "20000.00",
                "歸屬於母公司業主權益合計": "34000.00",
                "非控制權益": "1000.00",
                "權益總計": "35000.00",
            },
        ),
    ],
    ("TWSE", "income", "bd"): [
        made(
            TWSE_ID,
            ZH,
            "6005",
            {
                "營業利益": "3000.00",
                "本期淨利（淨損）": "2500.00",
                "淨利（損）歸屬於母公司業主": "2400.00",
                "淨利（損）歸屬於非控制權益": "100.00",
            },
        ),
    ],
    ("TWSE", "balance", "ins"): [
        made(
            TWSE_ID,
            ZH,
            "2832",
            {
                "資產總計": "500000.00",
                "負債總計": "450000.00",
                "股本": "30000.00",
                "歸屬於母公司業主之權益合計": "50000.00",
                "非控制權益": "",
                "權益總計": "50000.00",
            },
        ),
    ],
    ("TWSE", "income", "ins"): [
        made(
            TWSE_ID,
            ZH,
            "2832",
            {
                "營業利益（損失）": "-1200.00",
                "本期淨利（淨損）": "-1000.00",
                "淨利（淨損）歸屬於母公司業主": "-1000.00",
                "淨利（淨損）歸屬於非控制權益": "",
            },
        ),
    ],
    ("TWSE", "balance", "mim"): [
        made(
            TWSE_ID,
            ZH,
            "1409",
            {
                "流動資產": "-",
                "非流動資產": "8000.00",
                "資產總計": "12000.00",
                "流動負債": "",
                "非流動負債": "1000.00",
                "負債總計": "3000.00",
                "股本": "5000.00",
                "歸屬於母公司業主之權益合計": "9000.00",
                "非控制權益": "0.00",
                "權益總額": "9000.00",
            },
        ),
    ],
    ("TWSE", "income", "mim"): [
        made(
            TWSE_ID,
            ZH,
            "1409",
            {
                "本期淨利（淨損）": "0.00",
                "淨利（淨損）歸屬於母公司業主": "0.00",
                "淨利（淨損）歸屬於非控制權益": "0.00",
            },
        ),
    ],
    ("TPEx", "balance", "basi"): [
        made(
            TPEX_ZH,
            ZH,
            "5864",
            {
                "資產總額": "800000.00",
                "負債總額": "700000.00",
                "股本": "40000.00",
                "歸屬於母公司業主之權益合計": "100000.00",
                "非控制權益": "",
                "權益總額": "100000.00",
            },
        ),
    ],
    ("TPEx", "income", "basi"): [
        made(
            TPEX_EN,
            SC,
            "5864",
            {
                "本期稅後淨利（淨損）": "4000.00",
                "淨利（損）歸屬於母公司業主": "4000.00",
                "淨利（損）歸屬於非控制權益": "",
            },
        ),
    ],
    ("TPEx", "balance", "bd"): [
        made(
            TPEX_ZH,
            ZH,
            "6020",
            {
                "流動資產": "7000.00",
                "非流動資產": "3000.00",
                "資產總計": "10000.00",
                "流動負債": "4000.00",
                "非流動負債": "500.00",
                "負債總計": "4500.00",
                "股本": "3000.00",
                "歸屬於母公司業主權益合計": "5500.00",
                "非控制權益": "",
                "權益總計": "5500.00",
            },
        ),
    ],
    ("TPEx", "income", "bd"): [
        made(
            TPEX_MIXED,
            ZH,
            "6020",
            {
                "營業利益": "300.00",
                "本期淨利（淨損）": "250.00",
                "淨利（損）歸屬於母公司業主": "250.00",
                "淨利（損）歸屬於非控制權益": "",
            },
        ),
    ],
    ("TPEx", "balance", "fh"): [
        made(
            TPEX_EN,
            SC,
            "5878",
            {
                "資產總額": "900000.00",
                "負債總額": "820000.00",
                "股本": "60000.00",
                "歸屬於母公司業主之權益": "79000.00",
                "非控制權益": "1000.00",
                "權益總額": "80000.00",
            },
        ),
    ],
    ("TPEx", "income", "fh"): [
        made(
            TPEX_ZH,
            ZH,
            "5878",
            {
                "本期稅後淨利（淨損）": "6000.00",
                "淨利（淨損）歸屬於母公司業主": "5900.00",
                "淨利（淨損）歸屬於非控制權益": "100.00",
            },
        ),
    ],
    ("TPEx", "balance", "ins"): [
        made(
            TPEX_ZH,
            ZH,
            "5859",
            {
                "資產總計": "300000.00",
                "負債總計": "280000.00",
                "股本": "10000.00",
                "歸屬於母公司業主之權益合計": "20000.00",
                "非控制權益": "",
                "權益總計": "20000.00",
            },
        ),
    ],
    ("TPEx", "income", "ins"): [
        made(
            TPEX_EN,
            SC,
            "5859",
            {
                "營業利益（損失）": "900.00",
                "本期淨利（淨損）": "800.00",
                "淨利（淨損）歸屬於母公司業主": "800.00",
                "淨利（淨損）歸屬於非控制權益": "",
            },
        ),
    ],
    ("TPEx", "balance", "mim"): [
        made(
            TPEX_ZH,
            ZH,
            "4804",
            {
                "流動資產": "500.00",
                "非流動資產": "1500.00",
                "資產總計": "2000.00",
                "流動負債": "200.00",
                "非流動負債": "300.00",
                "負債總計": "500.00",
                "股本": "1000.00",
                "歸屬於母公司業主之權益合計": "1400.00",
                "非控制權益": "100.00",
                "權益總額": "1500.00",
            },
        ),
    ],
    ("TPEx", "income", "mim"): [
        made(
            TPEX_EN,
            SC,
            "4804",
            {
                "本期淨利（淨損）": "50.00",
                "淨利（淨損）歸屬於母公司業主": "45.00",
                "淨利（淨損）歸屬於非控制權益": "5.00",
            },
        ),
    ],
}
REAL = {
    ("TWSE", "balance", "ci"): "twse_t187ap07_L_ci.json",
    ("TWSE", "income", "ci"): "twse_t187ap06_L_ci.json",
    ("TWSE", "balance", "basi"): "twse_t187ap07_L_basi.json",
    ("TWSE", "income", "basi"): "twse_t187ap06_L_basi.json",
    ("TWSE", "balance", "fh"): "twse_t187ap07_L_fh.json",
    ("TWSE", "income", "fh"): "twse_t187ap06_L_fh.json",
    ("TPEx", "balance", "ci"): "tpex_mopsfin_t187ap07_O_ci.json",
    ("TPEx", "income", "ci"): "tpex_mopsfin_t187ap06_O_ci.json",
}
ANSWERS = {
    sources.statement_endpoint(exchange, table, fmt): (
        load(REAL[(exchange, table, fmt)])
        if (exchange, table, fmt) in REAL
        else MADE[(exchange, table, fmt)]
    )
    for exchange in ("TWSE", "TPEx")
    for table in ("balance", "income")
    for fmt in sources.STATEMENT_FORMATS
}
# Every company of the answers: exchange -> codes.
COMPANIES = {
    "TWSE": [
        "1101",
        "1342",
        "2330",
        "2801",
        "2820",
        "2880",
        "2881",
        "6005",
        "2832",
        "1409",
    ],
    "TPEx": ["1240", "1777", "5864", "6020", "5878", "5859", "4804"],
}


def url(exchange: str, table: str, fmt: str) -> str:
    return sources.statement_endpoint(exchange, table, fmt)


def roc(day: date) -> str:
    return f"{day.year - 1911}{day:%m%d}"


def redate(rows, day: date):
    result = copy.deepcopy(rows)
    for row in result:
        for key in ("出表日期", "Date"):
            if key in row:
                row[key] = roc(day)
    return result


class Fetch:
    """The answers by URL; ``override`` replaces one (a list, or an exception)."""

    def __init__(self, day: date = T, override=None) -> None:
        self.day = day
        self.asked: list[str] = []
        self.override = override or {}

    def __call__(self, address: str):
        self.asked.append(address)
        answer = self.override.get(address)
        if isinstance(answer, Exception):
            raise answer
        if answer is not None:
            return copy.deepcopy(answer)
        return redate(ANSWERS[address], self.day)


@pytest.fixture(autouse=True)
def no_network(monkeypatch, tmp_path):
    def forbidden(*args, **kwargs):
        raise AssertionError("network forbidden in these tests")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")


@pytest.fixture
def factory():
    engine = create_engine("sqlite://", poolclass=StaticPool)
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


@pytest.fixture
def seeded(factory):
    with factory() as db:
        for exchange, codes in COMPANIES.items():
            for code in codes:
                db.add(
                    Instrument(
                        market="TW",
                        exchange=exchange,
                        symbol=code,
                        name=code,
                        instrument_type="stock",
                        status="active",
                    )
                )
        db.commit()
    return factory


def run_step(factory, day=T, fetch=None):
    sleeps: list[float] = []
    fetch = fetch or Fetch(day)
    with factory() as db:
        # A clock that does not move: every second request to a host waits.
        result = qc.collect_quarterly_statements(
            db, day, fetch=fetch, sleep=sleeps.append, monotonic=lambda: 0.0
        )
    return result, fetch, sleeps


def stored(db) -> dict[tuple[str, str], QuarterlyStatement]:
    return {
        (
            db.get(Instrument, row.instrument_id).exchange,
            db.get(Instrument, row.instrument_id).symbol,
        ): row
        for row in db.scalars(select(QuarterlyStatement))
    }


def run_of(db, feed, day=T) -> IngestionRun:
    return db.scalar(
        select(IngestionRun).where(
            IngestionRun.request_key == f"quarterly_statements_collect:{feed}:{day}"
        )
    )


# --- the first collect ------------------------------------------------------------


def test_six_formats_of_both_markets_are_written(seeded):
    result, fetch, _ = run_step(seeded)

    assert result["status"] == "success", result
    assert result["requests"] == 24
    assert result["written"] == 17
    with seeded() as db:
        rows = stored(db)
        assert set(rows) == {
            (exchange, code) for exchange, codes in COMPANIES.items() for code in codes
        }
        tsmc = rows[("TWSE", "2330")]
        assert (tsmc.period_end, tsmc.fiscal_period) == (Q3, "Q3")
        assert tsmc.announcement_date == T
        assert tsmc.source == "twse_t187ap06_07"
        # #1617's check against the research database (2330 2026Q3).
        assert (tsmc.total_assets, tsmc.equity_parent, tsmc.net_income_parent_ytd) == (
            10052887514.0,
            6997901424.0,
            2042106112.0,
        )
        assert (tsmc.total_liabilities, tsmc.equity_total) == (
            3009660084.0,
            7043227430.0,
        )
        assert (tsmc.current_assets, tsmc.current_liabilities) == (
            5084925495.0,
            1967745043.0,
        )
        assert (tsmc.share_capital_total, tsmc.net_income_ytd) == (
            259323650.0,
            2042923054.0,
        )
        assert (tsmc.gross_profit_ytd, tsmc.operating_income_ytd) == (
            2603984766.0,
            2302013957.0,
        )
        # Not this source's: NULL, named.
        assert tsmc.cfo_ytd is None and tsmc.cash is None
        assert "cfo_ytd" in tsmc.data_json["not_read"]
        assert tsmc.data_json["report_format"] == "ci"
        # Two captures: the balance sheet's on the row, the income one's in data_json.
        balance = db.get(RawPayload, tsmc.raw_payload_id)
        income = db.get(RawPayload, tsmc.data_json["income_raw_payload_id"])
        assert balance.endpoint == url("TWSE", "balance", "ci")
        assert income.endpoint == url("TWSE", "income", "ci")
        run = db.get(IngestionRun, balance.ingestion_run_id)
        assert (run.run_type, run.source, run.status) == (
            "quarterly_statements_collect",
            "twse-ci",
            "success",
        )
        assert run.metadata_json["quarters"] == {"2026Q3": 3}
        assert run.metadata_json["release_dates"] == {"2026-12-18": 3}
        # TPEx: both identity spellings, the TPEx source.
        otc = rows[("TPEx", "1240")]
        assert otc.source == "tpex_t187ap06_07"
        assert (otc.total_assets, otc.equity_parent, otc.net_income_parent_ytd) == (
            2241513.0,
            1516197.0,
            168680.0,
        )
        assert rows[("TPEx", "5878")].equity_parent == 79000.0
        assert rows[("TPEx", "5864")].net_income_ytd == 4000.0
        assert rows[("TPEx", "6020")].operating_income_ytd == 300.0
        assert rows[("TWSE", "6005")].equity_parent == 34000.0
        assert rows[("TWSE", "2832")].operating_income_ytd == -1200.0
        assert rows[("TPEx", "4804")].equity_total == 1500.0
        # Financial formats: no current lines, named not applicable.
        bank = rows[("TWSE", "2801")]
        assert (bank.total_assets, bank.equity_parent, bank.net_income_parent_ytd) == (
            3578823619.0,
            231224375.0,
            17370040.0,
        )
        assert bank.current_assets is None and bank.gross_profit_ytd is None
        assert "current_assets" in bank.data_json["not_applicable"]
        holding = rows[("TWSE", "2880")]
        assert (holding.equity_parent, holding.net_income_ytd) == (
            251972225.0,
            26367296.0,
        )
        assert "operating_income_ytd" in holding.data_json["not_applicable"]
        assert rows[("TWSE", "2832")].current_assets is None


def test_the_feeds_alternate_hosts_and_are_spaced(seeded):
    _result, fetch, sleeps = run_step(seeded)

    assert fetch.asked[:4] == [
        url("TWSE", "balance", "ci"),
        url("TWSE", "income", "ci"),
        url("TPEx", "balance", "ci"),
        url("TPEx", "income", "ci"),
    ]
    assert len(fetch.asked) == len(set(fetch.asked)) == 24
    # Each host's every request after its first waits the interval.
    assert sleeps == [qc.REQUEST_INTERVAL_SECONDS] * 22


def test_an_individual_report_falls_back_to_the_totals(seeded):
    run_step(seeded)

    with seeded() as db:
        rows = stored(db)
        for key, equity, income in (
            (("TWSE", "1342"), 2429974.0, 443777.0),
            (("TPEx", "1777"), 2691528.0, 276804.0),
            (("TWSE", "2820"), 27032740.0, 2002506.0),
        ):
            row = rows[key]
            assert (row.equity_parent, row.net_income_parent_ytd) == (equity, income)
            assert (row.equity_total, row.net_income_ytd) == (equity, income)
            assert row.data_json["fallbacks"] == [
                "equity_parent",
                "net_income_parent_ytd",
            ]
        assert rows[("TWSE", "2330")].data_json["fallbacks"] == []


def test_a_blank_parent_line_beside_a_minority_one_stays_null(seeded):
    answer = load("twse_t187ap07_L_ci.json")
    tsmc = next(row for row in answer if row["公司代號"] == "2330")
    tsmc["歸屬於母公司業主之權益合計"] = ""
    fetch = Fetch(override={url("TWSE", "balance", "ci"): answer})

    run_step(seeded, fetch=fetch)

    with seeded() as db:
        row = stored(db)[("TWSE", "2330")]
        assert row.equity_parent is None
        assert row.equity_total == 7043227430.0
        assert row.data_json["fallbacks"] == []


def test_dash_and_blank_are_null_never_zero(seeded):
    run_step(seeded)

    with seeded() as db:
        row = stored(db)[("TWSE", "1409")]
        assert row.current_assets is None  # "-"
        assert row.current_liabilities is None  # ""
        # 0 stays 0.
        assert (row.net_income_ytd, row.net_income_parent_ytd) == (0.0, 0.0)


# --- the next collects ------------------------------------------------------------


def test_a_refetch_of_the_same_quarter_changes_nothing(seeded):
    run_step(seeded)
    with seeded() as db:
        before = {
            key: (row.raw_payload_id, row.collected_at, dict(row.data_json))
            for key, row in stored(db).items()
        }

    result, _fetch, _ = run_step(seeded, NEXT, Fetch(NEXT))

    assert result["status"] == "success", result
    assert result["written"] == 0
    assert all(line["unchanged"] >= 1 for line in result["feeds"].values())
    with seeded() as db:
        rows = stored(db)
        assert {
            key: (row.raw_payload_id, row.collected_at, dict(row.data_json))
            for key, row in rows.items()
        } == before
        # The first 出表日期 stays: the summaries are republished every day.
        assert rows[("TWSE", "2330")].announcement_date == T
        run = run_of(db, "twse-ci", NEXT)
        assert run.metadata_json["written"] == 0
        assert run.metadata_json["unchanged"] == 3
        assert run.metadata_json["release_dates"] == {"2026-12-21": 3}


def test_a_revised_value_updates_in_place_and_is_listed(seeded):
    run_step(seeded)
    with seeded() as db:
        first = stored(db)[("TWSE", "1101")]
        first_id, first_raw = first.id, first.raw_payload_id
        first.data_json = {**first.data_json, "cash_flow": {"source": "mops_t164sb05"}}
        db.commit()
    answer = redate(load("twse_t187ap07_L_ci.json"), NEXT)
    cement = next(row for row in answer if row["公司代號"] == "1101")
    cement["資產總計"] = "602031627.00"

    result, _, _ = run_step(
        seeded, NEXT, Fetch(NEXT, {url("TWSE", "balance", "ci"): answer})
    )

    line = result["feeds"]["twse-ci"]
    assert (line["updated"], line["unchanged"], line["revised"]) == (1, 2, 1)
    with seeded() as db:
        rows = stored(db)
        row = rows[("TWSE", "1101")]
        assert row.id == first_id
        assert row.total_assets == 602031627.0
        assert row.raw_payload_id != first_raw
        assert row.announcement_date == T  # still the first seen
        assert row.data_json["cash_flow"] == {"source": "mops_t164sb05"}
        assert db.scalar(select(func.count(QuarterlyStatement.id))) == 17
        run = run_of(db, "twse-ci", NEXT)
        assert run.metadata_json["value_revision_rows"] == [
            {
                "symbol": "1101",
                "quarter": "2026Q3",
                "total_assets": [602031626.0, 602031627.0],
            }
        ]


def test_a_new_quarter_adds_rows_and_keeps_the_old_one(seeded):
    run_step(seeded)
    answers = {}
    for table in ("balance", "income"):
        rows = redate(ANSWERS[url("TWSE", table, "ci")], NEXT)
        for row in rows:
            row["季別"] = "4"
        answers[url("TWSE", table, "ci")] = rows

    run_step(seeded, NEXT, Fetch(NEXT, answers))

    with seeded() as db:
        periods = sorted(
            (row.period_end, row.announcement_date)
            for row in db.scalars(select(QuarterlyStatement))
            if db.get(Instrument, row.instrument_id).symbol == "2330"
        )
        assert periods == [(Q3, T), (date(2026, 12, 31), NEXT)]
        assert run_of(db, "twse-ci", NEXT).metadata_json["quarters"] == {"2026Q4": 3}


def test_the_rerun_of_a_day_asks_only_what_did_not_succeed(seeded):
    down = OfficialDataError("fixture outage")
    run_step(seeded, fetch=Fetch(override={url("TPEx", "balance", "ci"): down}))

    result, fetch, _ = run_step(seeded)

    # TWSE succeeded the first time; TPEx was not (all of it after the failure).
    assert fetch.asked == [
        url("TPEx", table, fmt)
        for fmt in sources.STATEMENT_FORMATS
        for table in ("balance", "income")
    ]
    assert result["status"] == "success"


# --- failures -----------------------------------------------------------------------


def test_a_failed_host_is_not_asked_again_and_the_other_still_is(seeded):
    down = OfficialDataError("fixture outage")
    result, fetch, _ = run_step(
        seeded, fetch=Fetch(override={url("TPEx", "balance", "ci"): down})
    )

    assert result["status"] == "partial"
    assert [address for address in fetch.asked if "tpex" in address] == [
        url("TPEx", "balance", "ci")
    ]
    assert len([address for address in fetch.asked if "twse" in address]) == 12
    with seeded() as db:
        rows = stored(db)
        assert ("TWSE", "2330") in rows and ("TPEx", "1240") not in rows
        assert run_of(db, "tpex-ci").status == "failed"
        assert run_of(db, "tpex-basi").error.startswith("not sent:")


def test_an_answer_that_does_not_read_writes_nothing_of_the_feed(seeded):
    answer = load("twse_t187ap06_L_ci.json")
    answer[1]["本期淨利（淨損）"] = "n/a"
    result, _, _ = run_step(
        seeded, fetch=Fetch(override={url("TWSE", "income", "ci"): answer})
    )

    line = result["feeds"]["twse-ci"]
    assert line["status"] == "failed" and "unreadable amount" in line["error"]
    with seeded() as db:
        rows = stored(db)
        assert not {("TWSE", "1101"), ("TWSE", "1342"), ("TWSE", "2330")} & set(rows)
        assert ("TWSE", "2801") in rows
        # Both captures are kept for a look.
        assert set(run_of(db, "twse-ci").metadata_json["attempts"][0]) >= {"urls"}
        assert (
            db.scalar(
                select(func.count(RawPayload.id)).where(
                    RawPayload.endpoint == url("TWSE", "income", "ci")
                )
            )
            == 1
        )


@pytest.mark.parametrize(
    "answer",
    [
        {"message": "not a list"},
        [{"公司代號": "1101", "年度": "115", "季別": "5", "出表日期": "1151218"}],
        [{"公司代號": "1101", "年度": "115", "季別": "3", "出表日期": ""}],
    ],
)
def test_layouts_that_do_not_read(seeded, answer):
    result, _, _ = run_step(
        seeded, fetch=Fetch(override={url("TWSE", "balance", "ci"): answer})
    )

    assert result["feeds"]["twse-ci"]["status"] == "failed"


# TPEx's answers of 2026-12-19 for a format no OTC company files in: one row, every
# column but 出表日期／Date an empty string (#1643 decision 7858279755).
PLACEHOLDER = {
    "balance": "tpex_mopsfin_t187ap07_O_basi.json",
    "income": "tpex_mopsfin_t187ap06_O_basi.json",
}


def basi(rows_of):
    return {url("TPEx", table, "basi"): rows_of(table) for table in PLACEHOLDER}


def test_an_answer_of_only_placeholder_rows_is_a_success_of_no_row(seeded):
    result, _, _ = run_step(
        seeded, fetch=Fetch(override=basi(lambda table: load(PLACEHOLDER[table])))
    )

    line = result["feeds"]["tpex-basi"]
    assert line["status"] == "success", line
    assert (line["written"], line["placeholder_rows"]) == (0, 2)
    with seeded() as db:
        assert ("TPEx", "5864") not in stored(db)
        run = run_of(db, "tpex-basi")
        assert run.status == "success" and run.metadata_json["placeholder_rows"] == 2


def test_placeholder_rows_beside_companies_are_skipped(seeded):
    result, _, _ = run_step(
        seeded,
        fetch=Fetch(
            override=basi(
                lambda table: [
                    *load(PLACEHOLDER[table]),
                    *MADE[("TPEx", table, "basi")],
                ]
            )
        ),
    )

    line = result["feeds"]["tpex-basi"]
    assert line["status"] == "success", line
    assert (line["written"], line["placeholder_rows"]) == (1, 2)
    with seeded() as db:
        assert stored(db)[("TPEx", "5864")].total_assets == 800000.0


def test_a_blank_code_and_quarter_with_another_value_set_does_not_read(seeded):
    balance = load(PLACEHOLDER["balance"])
    balance[0]["資產總額"] = "800000.00"
    result, _, _ = run_step(
        seeded,
        fetch=Fetch(override={url("TPEx", "balance", "basi"): balance}),
    )

    line = result["feeds"]["tpex-basi"]
    assert line["status"] == "failed" and "LayoutError" in line["error"], line


def test_a_failed_refetch_keeps_the_rows_it_had(seeded):
    run_step(seeded)
    down = OfficialDataError("fixture outage")

    run_step(seeded, fetch=Fetch(override={url("TWSE", "balance", "ci"): down}))
    # The day's run was a success: not asked again.
    result, fetch, _ = run_step(
        seeded, NEXT, Fetch(NEXT, {url("TWSE", "balance", "ci"): down})
    )

    assert result["feeds"]["twse-ci"]["status"] == "failed"
    with seeded() as db:
        assert ("TWSE", "2330") in stored(db)
        assert run_of(db, "twse-ci", NEXT).status == "failed"


def test_one_table_without_the_company_and_an_unknown_code(seeded):
    balance = load("twse_t187ap07_L_ci.json")
    balance = [row for row in balance if row["公司代號"] != "1342"]
    income = load("twse_t187ap06_L_ci.json")
    stranger = copy.deepcopy(next(row for row in income if row["公司代號"] == "1101"))
    stranger["公司代號"] = "9999"
    income.append(stranger)
    balance.append({**balance[0], "公司代號": "9999"})

    result, _, _ = run_step(
        seeded,
        fetch=Fetch(
            override={
                url("TWSE", "balance", "ci"): balance,
                url("TWSE", "income", "ci"): income,
            }
        ),
    )

    line = result["feeds"]["twse-ci"]
    assert (line["written"], line["unmatched"]) == (2, 1)
    with seeded() as db:
        run = run_of(db, "twse-ci")
        assert run.metadata_json["unpaired"] == ["1342 2026Q3 income only"]
        assert run.metadata_json["unmatched_symbols"] == ["9999"]
        assert ("TWSE", "1342") not in stored(db)


# --- in collect -----------------------------------------------------------------


@pytest.fixture
def collect_db(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'stock.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(pipeline, "SessionLocal", factory)
    monkeypatch.setattr(pipeline, "init_db", lambda: None)
    yield factory
    engine.dispose()


COLLECT_DAY = date(2026, 9, 4)  # FixtureFetcher's session: 1101, 0050, 9999 (TWSE)


def adapter(fetch, *, snapshot=True):
    fetcher = CodedFetcher()
    return sources.OfficialMarketDataAdapter(
        sources.TwseAdapter(fetcher, snapshot_feeds=snapshot),
        sources.TpexAdapter(fetcher, snapshot_feeds=snapshot),
        futures_history_get=lambda *args, **kwargs: [],
        quarterly_statements_fetch=fetch,
    )


def test_a_snapshot_collect_writes_the_statements(collect_db, monkeypatch):
    monkeypatch.setattr(qc, "REQUEST_INTERVAL_SECONDS", 0)
    fetch = Fetch(COLLECT_DAY)

    result = pipeline.collect(COLLECT_DAY, adapter=adapter(fetch))

    assert result["status"] == "success", result
    step = result["quarterly_statements"]
    assert step["status"] == "success", step
    assert step["requests"] == 24
    with collect_db() as db:
        # The fixture session's universe: 1101 (and 9999, no company).
        assert set(stored(db)) == {("TWSE", "1101")}
        collect_run = db.get(IngestionRun, result["run_id"])
        assert collect_run.metadata_json["quarterly_statements"]["status"] == "success"


def test_a_failing_step_never_changes_the_collect(collect_db, monkeypatch):
    monkeypatch.setattr(qc, "REQUEST_INTERVAL_SECONDS", 0)

    def down(address):
        raise OfficialDataError("fixture outage")

    result = pipeline.collect(COLLECT_DAY, adapter=adapter(down))

    assert result["status"] == "success", result
    assert result["quarterly_statements"]["status"] == "failed"
    assert "fixture outage" not in " ".join(result["warnings"])
    with collect_db() as db:
        assert db.scalar(select(func.count(QuarterlyStatement.id))) == 0


def test_an_exception_of_the_step_is_kept_in_the_collect_run(collect_db, monkeypatch):
    def broken(db, score_date, *, fetch):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(qc, "collect_quarterly_statements", broken)

    result = pipeline.collect(COLLECT_DAY, adapter=adapter(Fetch(COLLECT_DAY)))

    assert result["status"] == "success", result
    assert result["quarterly_statements"] == {
        "status": "failed",
        "error": "RuntimeError: database is locked",
    }
    with collect_db() as db:
        stored_metadata = db.get(IngestionRun, result["run_id"]).metadata_json
        assert stored_metadata["quarterly_statements"] == result["quarterly_statements"]


def test_only_a_snapshot_collect_asks(collect_db):
    fetch = Fetch(COLLECT_DAY)

    result = pipeline.collect(COLLECT_DAY, adapter=adapter(fetch, snapshot=False))

    assert result["status"] in ("success", "partial"), result
    assert fetch.asked == [] and result["quarterly_statements"] == {}
    assert (
        sources.OfficialMarketDataAdapter().quarterly_statements_fetch
        is qc.fetch_official
    )
    assert (
        sources.OfficialMarketDataAdapter(
            snapshot_feeds=False
        ).quarterly_statements_fetch
        is None
    )
