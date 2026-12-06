"""Capital reduction terms of the research DB (Issue #1322).

The TWSE answers have the shape of the ``TWTAVUDetail`` answers #1319 fetched
(report 7452957149: ``stat`` OK, the labels with a trailing ``：``, one row,
values with their unit); the TPEx 詳細資料 has the shape of the stored
``revivt`` HTML (300 rows of the research DB, 2026-12-06: eight ``<th>``／``<td>``
pairs, the 現金增資 ones ``NA``).  The numbers are made up.
"""

from __future__ import annotations

import argparse
import copy
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import (
    CapitalReductionTerm,
    IngestionRun,
    Instrument,
    RawPayload,
    TradingHalt,
)
from worker import capital_reduction_terms as crt
from worker import sources
from worker.sources import OfficialDataError

TWSE_LABELS = [
    "股票代號：",
    "股票名稱：",
    "停止買賣日期：",
    "每壹仟股換發新股票：",
    "每股退還股款：",
    "原股每股配發現金股利：",
    "減資並(有償)現金增資：",
    "每股認購金額：",
    "a. 公開承銷：",
    "b. 員工認購：",
    "c. 原股東認購：",
    "按股東持股比例每千股認購：",
]


def twse_answer(code, new="800.00000000 股", refund="2.000000 元/股", **override):
    row = {
        "股票代號：": f"{code}  ",
        "股票名稱：": "甲公司",
        "停止買賣日期：": "113/05/02",
        "每壹仟股換發新股票：": new,
        "每股退還股款：": refund,
        "原股每股配發現金股利：": "0.5 元/股",
        "減資並(有償)現金增資：": "0 股",
        "每股認購金額：": "0 元/股",
        "a. 公開承銷：": "0 股",
        "b. 員工認購：": "0 股",
        "c. 原股東認購：": "0 股",
        "按股東持股比例每千股認購：": "0 股",
    }
    row.update(override)
    return {"stat": "OK", "fields": TWSE_LABELS, "data": [list(row.values())]}


NOT_FOUND = {"stat": "很抱歉，沒有符合條件的資料!"}


def tpex_detail(code, new="612.34560000", refund="0.00000000", *, drop=()):
    pairs = [
        ("股票代號/股票名稱:", f"{code}&nbsp/&nbsp乙公司"),
        ("停止買賣日期:", "113/05/02"),
        ("恢復買賣日期:", "113/05/13"),
        ("每壹仟股換發新股票:", f"{new}&nbsp股"),
        ("每股退還股款:", f"{refund}&nbsp元/股"),
        ("現金增資總股數:", "NA"),
        ("現金增資認購價:", "NA"),
        ("現金增資配股率:", "NA"),
    ]
    return (
        "<table>"
        + "".join(
            f"<tr><th>{name}</th><td>{value}</td></tr>"
            for name, value in pairs
            if name.rstrip(":") not in drop
        )
        + "</table>"
    )


# --- values and the two parsers -------------------------------------------------------


@pytest.mark.parametrize(
    "text, value",
    [
        ("340.47414000 股", 340.47414),
        ("1.370000 元/股", 1.37),
        ("0 元/股", 0.0),
        ("1,234,000 股", 1234000.0),
        ("612.3456&nbsp股", 612.3456),
        ("NA", None),
        ("", None),
        ("  ", None),
        ("-", None),
        ("--", None),
        (None, None),
    ],
)
def test_values_read_with_their_unit_and_na_is_null(text, value):
    assert crt.number(text) == value


@pytest.mark.parametrize("text", ["約 3 元", "1.2.3 股", "三百股"])
def test_a_value_that_is_not_a_number_raises(text):
    with pytest.raises(OfficialDataError):
        crt.number(text)


def test_a_twse_answer_gives_the_terms():
    listed, values, given = crt.parse_twse(twse_answer("1234"), "1234")
    assert listed
    assert values == {
        "new_shares_per_thousand": 800.0,
        "refund_per_share": 2.0,
        "cash_dividend_per_share": 0.5,
        "capital_increase_shares": 0.0,
        "subscription_price": 0.0,
    }
    # Labels without the colon; the source's text as given.
    assert given["每壹仟股換發新股票"] == "800.00000000 股"
    assert given["停止買賣日期"] == "113/05/02"


def test_twse_na_or_blank_fields_are_null_not_zero():
    answer = twse_answer(
        "1234",
        refund="NA",
        **{"原股每股配發現金股利：": "", "每股認購金額：": "-"},
    )
    listed, values, _ = crt.parse_twse(answer, "1234")
    assert listed
    assert values["new_shares_per_thousand"] == 800.0
    assert values["refund_per_share"] is None
    assert values["cash_dividend_per_share"] is None
    assert values["subscription_price"] is None
    assert values["capital_increase_shares"] == 0.0


@pytest.mark.parametrize(
    "answer", [NOT_FOUND, {"stat": "OK", "fields": TWSE_LABELS, "data": []}]
)
def test_a_twse_answer_without_a_row_is_not_listed(answer):
    listed, values, given = crt.parse_twse(answer, "1234")
    assert not listed and given == {}
    assert set(values.values()) == {None}


def _two_rows():
    answer = twse_answer("1234")
    answer["data"].append(list(answer["data"][0]))
    return answer


@pytest.mark.parametrize(
    "answer, message",
    [
        ({"stat": "查詢日期有誤"}, "stat"),
        ([], "not an object"),
        (twse_answer("9999"), "code"),
        (_two_rows(), "2 rows"),
        (
            {
                "stat": "OK",
                "fields": ["股票代號：", "名稱："],
                "data": [["1234", "甲"]],
            },
            "lacks",
        ),
        (twse_answer("1234", new="約 800 股"), "not a number"),
        # #1322 review: an OK answer without its data key is another layout.
        ({"stat": "OK", "fields": TWSE_LABELS}, "no data"),
        (twse_answer("1234", **{"停止買賣日期：": "113/02/30"}), "not a date"),
        (twse_answer("1234", **{"停止買賣日期：": ""}), "民國"),
    ],
)
def test_a_twse_answer_that_cannot_be_trusted_raises(answer, message):
    with pytest.raises(OfficialDataError, match=message):
        crt.parse_twse(answer, "1234")


def test_a_json_null_field_is_null_not_a_failure():
    # #1322 review: str(None) is "None", which is not a number.
    listed, values, given = crt.parse_twse(
        twse_answer("1234", **{"原股每股配發現金股利：": None}), "1234"
    )
    assert listed
    assert values["cash_dividend_per_share"] is None
    assert given["原股每股配發現金股利"] == ""


@pytest.mark.parametrize(
    "stated, ok",
    [
        ("113/05/04", True),  # halt_start
        ("113/05/06", True),  # the Monday after a Saturday halt_start
        ("113/04/20", True),  # STATED_START_SLACK_DAYS before it
        ("113/04/19", False),
        ("113/05/12", True),  # the last stopped day
        ("113/05/13", False),  # the resumption
        ("112/09/20", False),  # another reduction of the code
    ],
)
def test_the_answer_must_be_of_the_stop(stated, ok):
    halt = TradingHalt(halt_start=date(2024, 5, 4), resume_date=date(2024, 5, 13))
    _, _, given = crt.parse_twse(
        twse_answer("1234", **{"停止買賣日期：": stated}), "1234"
    )
    if ok:
        crt.check_stated_stop(given, halt)
    else:
        with pytest.raises(OfficialDataError, match="stop of"):
            crt.check_stated_stop(given, halt)
    crt.check_stated_stop({}, halt)  # not listed: nothing to check


def _tpex_halt(detail):
    return TradingHalt(details_json={"詳細資料": detail})


def test_the_tpex_detail_gives_the_terms():
    listed, values, given = crt.parse_tpex(_tpex_halt(tpex_detail("5678")))
    assert listed
    assert values == {
        "new_shares_per_thousand": 612.3456,
        "refund_per_share": 0.0,
        "cash_dividend_per_share": None,
        "capital_increase_shares": None,
        "subscription_price": None,
    }
    assert given["現金增資配股率"] == "NA"
    assert given["股票代號/股票名稱"] == "5678 / 乙公司"


def test_a_field_the_tpex_detail_lacks_is_null():
    listed, values, given = crt.parse_tpex(
        _tpex_halt(tpex_detail("5678", drop=("每股退還股款", "現金增資認購價")))
    )
    assert listed
    assert values["new_shares_per_thousand"] == 612.3456
    assert values["refund_per_share"] is None
    assert "每股退還股款" not in given


def test_a_tpex_detail_without_terms_is_not_listed():
    listed, values, _ = crt.parse_tpex(
        _tpex_halt(tpex_detail("5678", drop=("每壹仟股換發新股票", "每股退還股款")))
    )
    assert not listed
    assert set(values.values()) == {None}


def test_a_tpex_detail_without_any_field_raises():
    with pytest.raises(OfficialDataError, match="no <th>/<td>"):
        crt.parse_tpex(_tpex_halt("<p>查無資料</p>"))


def test_the_twse_request_takes_the_stored_detail():
    halt = TradingHalt(details_json={"詳細資料": "1234  ,20240501"})
    assert crt.twse_request(halt) == (
        "1234",
        "20240501",
        "https://www.twse.com.tw/rwd/zh/reducation/TWTAVUDetail"
        "?STK_NO=1234&FILE_DATE=20240501&response=json",
    )
    with pytest.raises(OfficialDataError):
        crt.twse_request(TradingHalt(details_json={"詳細資料": "1234"}))


# --- the backfill -------------------------------------------------------------------------

# Taipei 11:00, outside the quiet hours.
MORNING = datetime(2026, 12, 7, 3, 0, tzinfo=timezone.utc)


@pytest.fixture
def factory(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    engine = create_engine(f"sqlite:///{tmp_path / 'research.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


def add_halt(db, exchange, code, resume, details, *, status="active"):
    instrument = db.scalar(
        select(Instrument).where(
            Instrument.exchange == exchange, Instrument.symbol == code
        )
    )
    if instrument is None:
        instrument = Instrument(
            market="TW",
            exchange=exchange,
            symbol=code,
            name=code,
            instrument_type="stock",
            status=status,
        )
        db.add(instrument)
        db.flush()
    raw = RawPayload(
        source=exchange.lower(),
        endpoint=f"https://example.invalid/{exchange}",
        payload_path="/nonexistent.json",
        sha256=f"{exchange}{code}{resume}",
        data_as_of=resume.isoformat(),
        collected_at=datetime(2026, 11, 20),
    )
    db.add(raw)
    db.flush()
    halt = TradingHalt(
        instrument_id=instrument.id,
        exchange=exchange,
        halt_start=resume - timedelta(days=9),
        resume_date=resume,
        reason="capital_reduction",
        reason_detail=details.get("減資原因"),
        source=crt.HALT_SOURCES[exchange],
        endpoint=raw.endpoint,
        data_as_of=resume.isoformat(),
        collected_at=raw.collected_at,
        raw_payload_id=raw.id,
        details_json=details,
    )
    db.add(halt)
    db.flush()
    return halt.id


def seed(factory):
    with factory() as db:
        ids = {
            "1234": add_halt(
                db,
                "TWSE",
                "1234",
                date(2024, 5, 13),
                {
                    "詳細資料": "1234  ,20240501",
                    "減資原因": "退還股款",
                    # TWTAUU listed this stop in two rows: one stop, one request.
                    "same_resumption_rows": ["1234  ,20240501", "1234  ,20240418"],
                },
            ),
            # A delisted security keeps its row too.
            "2222": add_halt(
                db,
                "TWSE",
                "2222",
                date(2016, 3, 1),
                {"詳細資料": "2222  ,20160219", "減資原因": "彌補虧損"},
                status="delisted",
            ),
            "5678": add_halt(
                db,
                "TPEx",
                "5678",
                date(2024, 5, 13),
                {"詳細資料": tpex_detail("5678"), "減資原因": "彌補虧損"},
            ),
        }
        db.commit()
    return ids


ANSWERS = {
    ("1234", "20240501"): twse_answer("1234"),
    # 停止買賣日期 is the stop's halt_start (resumption less 9 days).
    ("2222", "20160219"): twse_answer(
        "2222",
        new="400.00000000 股",
        refund="0.000000 元/股",
        **{"停止買賣日期：": "105/02/21"},
    ),
}


class Fetcher:
    def __init__(self, answers=None):
        self.answers = dict(ANSWERS if answers is None else answers)
        self.calls: list[str] = []

    def __call__(self, endpoint):
        self.calls.append(endpoint)
        query = dict(part.split("=") for part in endpoint.split("?")[1].split("&"))
        answer = self.answers.get((query["STK_NO"], query["FILE_DATE"]))
        if answer is None:
            raise RuntimeError(f"no answer for {endpoint}")
        if isinstance(answer, Exception):
            raise answer
        return copy.deepcopy(answer)


def run(factory, fetch, **kwargs):
    kwargs.setdefault("now", lambda: MORNING)
    kwargs.setdefault("sleep", lambda _s: pytest.fail("slept outside the quiet hours"))
    with factory() as db:
        return crt.backfill(db, fetch=fetch, **kwargs)


def terms(factory):
    with factory() as db:
        return {
            row.trading_halt_id: row
            for row in db.scalars(select(CapitalReductionTerm)).all()
        }


def test_every_stop_gets_one_row_and_a_rerun_changes_nothing(factory):
    ids = seed(factory)
    fetch = Fetcher()

    first = run(factory, fetch)

    assert first["status"] == "success"
    # One request a TWSE stop, none for TPEx.
    assert first["requests"] == 2 and len(fetch.calls) == 2
    assert first["exchanges"]["TWSE"]["inserted"] == 2
    assert first["exchanges"]["TPEx"]["inserted"] == 1
    rows = terms(factory)
    assert set(rows) == set(ids.values())
    twse = rows[ids["1234"]]
    assert (twse.source, twse.listed) == ("twse_twtavudetail", True)
    assert (twse.new_shares_per_thousand, twse.refund_per_share) == (800.0, 2.0)
    assert twse.cash_dividend_per_share == 0.5
    assert twse.data_as_of == "2024-05-01"
    assert twse.endpoint.endswith("STK_NO=1234&FILE_DATE=20240501&response=json")
    with factory() as db:
        raw = db.get(RawPayload, twse.raw_payload_id)
        assert raw.source == "twse" and raw.endpoint == twse.endpoint
        assert crt.read_raw(raw) == twse_answer("1234")
        halt = db.get(TradingHalt, ids["5678"])
    tpex = rows[ids["5678"]]
    assert (tpex.source, tpex.listed) == ("tpex_revivt", True)
    assert tpex.new_shares_per_thousand == 612.3456
    assert tpex.refund_per_share == 0.0
    assert tpex.cash_dividend_per_share is None
    assert tpex.capital_increase_shares is None
    # TPEx cites the stop's own capture.
    assert tpex.raw_payload_id == halt.raw_payload_id
    assert rows[ids["2222"]].new_shares_per_thousand == 400.0

    second = run(factory, Fetcher({}))

    assert second["status"] == "success"
    assert second["requests"] == 0 and second["changed"] == 0
    for exchange in ("TWSE", "TPEx"):
        counts = second["exchanges"][exchange]
        assert counts["inserted"] == counts["updated"] == 0
        assert counts["unchanged"] == counts["halts"]

    reapplied = run(factory, Fetcher({}), reapply=True)

    assert reapplied["requests"] == 0 and reapplied["changed"] == 0
    assert reapplied["exchanges"]["TWSE"]["unchanged"] == 2


def test_reapply_after_a_downgrade_rereads_the_kept_answers(factory):
    # #1322 review: 0059's downgrade drops the table but not raw_payloads;
    # --reapply after the upgrade finds each TWSE answer by its endpoint.
    ids = seed(factory)
    run(factory, Fetcher())
    before = terms(factory)
    engine = factory.kw["bind"]
    CapitalReductionTerm.__table__.drop(engine)
    CapitalReductionTerm.__table__.create(engine)
    assert terms(factory) == {}
    with factory() as db:
        # A stop never answered is still asked.
        never = add_halt(
            db,
            "TWSE",
            "3333",
            date(2024, 6, 10),
            {"詳細資料": "3333  ,20240530"},
        )
        db.commit()
    answers = {
        ("3333", "20240530"): twse_answer("3333", **{"停止買賣日期：": "113/06/01"})
    }
    fetch = Fetcher(answers)

    result = run(factory, fetch, reapply=True)

    assert result["status"] == "success"
    assert result["requests"] == 1 and all("STK_NO=3333" in c for c in fetch.calls)
    assert result["exchanges"]["TWSE"]["inserted"] == 3
    after = terms(factory)
    assert set(after) == {*ids.values(), never}
    for halt_id in ids.values():
        for name in (*crt.VALUE_COLUMNS, "listed", "endpoint", "raw_payload_id"):
            assert getattr(after[halt_id], name) == getattr(before[halt_id], name)


def test_an_answer_of_another_stop_writes_nothing(factory):
    ids = seed(factory)
    answers = {
        **ANSWERS,
        ("2222", "20160219"): twse_answer("2222", **{"停止買賣日期：": "104/09/01"}),
    }

    result = run(factory, Fetcher(answers))

    assert result["status"] == "partial"
    assert "stop of 2015-09-01" in result["failed_halts"][0]["error"]
    assert ids["2222"] not in terms(factory)


def test_two_stops_naming_one_detail_share_one_request(factory):
    seed(factory)
    with factory() as db:
        add_halt(
            db,
            "TWSE",
            "1234",
            date(2024, 5, 20),
            {"詳細資料": "1234  ,20240501", "減資原因": "退還股款"},
        )
        db.commit()
    fetch = Fetcher()

    result = run(factory, fetch)

    assert result["exchanges"]["TWSE"]["inserted"] == 3
    assert result["requests"] == 2
    assert sum("STK_NO=1234" in call for call in fetch.calls) == 1


def test_a_stop_the_source_does_not_detail_is_a_row_of_nulls(factory):
    ids = seed(factory)
    answers = {**ANSWERS, ("2222", "20160219"): NOT_FOUND}

    result = run(factory, Fetcher(answers))

    assert result["status"] == "success"
    assert result["exchanges"]["TWSE"]["not_listed"] == 1
    assert [item["symbol"] for item in result["not_listed"]] == ["2222"]
    row = terms(factory)[ids["2222"]]
    assert not row.listed
    assert all(getattr(row, name) is None for name in crt.VALUE_COLUMNS)
    assert result["exchanges"]["TWSE"]["nulls"]["new_shares_per_thousand"] == 1


def test_a_failed_request_writes_nothing_and_is_asked_again(factory):
    ids = seed(factory)
    answers = {**ANSWERS, ("2222", "20160219"): RuntimeError("timed out")}

    first = run(factory, Fetcher(answers))

    assert first["status"] == "partial"
    assert first["exchanges"]["TWSE"]["failed"] == 1
    assert first["failed_halts"][0]["symbol"] == "2222"
    assert ids["2222"] not in terms(factory)
    fetch = Fetcher()

    second = run(factory, fetch)

    assert second["status"] == "success" and second["requests"] == 1
    assert ids["2222"] in terms(factory)


def test_an_answer_that_does_not_read_writes_nothing_but_keeps_the_raw(factory):
    ids = seed(factory)
    answers = {**ANSWERS, ("2222", "20160219"): twse_answer("9999")}

    result = run(factory, Fetcher(answers))

    assert result["status"] == "partial"
    assert "code" in result["failed_halts"][0]["error"]
    assert ids["2222"] not in terms(factory)
    with factory() as db:
        assert (
            db.scalar(
                select(RawPayload).where(RawPayload.endpoint.contains("STK_NO=2222"))
            )
            is not None
        )


def test_failed_requests_in_a_row_stop_the_run(factory):
    with factory() as db:
        for n in range(7):
            add_halt(
                db,
                "TWSE",
                f"{1100 + n}",
                date(2024, 1, 10 + n),
                {"詳細資料": f"{1100 + n}  ,20240102"},
            )
        db.commit()
    fetch = Fetcher({})

    result = run(factory, fetch)

    assert len(fetch.calls) == crt.ABORT_AFTER_FAILURES
    assert result["stopped"] == "5 failed requests in a row"
    assert result["remaining"] == 7


def test_max_requests_stops_and_the_next_run_goes_on(factory):
    seed(factory)

    first = run(factory, Fetcher(), max_requests=1)

    assert first["requests"] == 1 and first["status"] == "partial"
    assert first["stopped"] == "--max-requests 1 reached"
    second = run(factory, Fetcher())
    assert second["requests"] == 1 and second["status"] == "success"


def test_a_changed_detail_is_asked_again(factory):
    ids = seed(factory)
    run(factory, Fetcher())
    with factory() as db:
        halt = db.get(TradingHalt, ids["1234"])
        halt.details_json = {**halt.details_json, "詳細資料": "1234  ,20240502"}
        db.commit()
    answers = {
        **ANSWERS,
        ("1234", "20240502"): twse_answer("1234", new="750.00000000 股"),
    }
    fetch = Fetcher(answers)

    result = run(factory, fetch)

    assert result["requests"] == 1
    assert result["exchanges"]["TWSE"]["updated"] == 1
    assert terms(factory)[ids["1234"]].new_shares_per_thousand == 750.0


def test_the_range_selects_by_resumption(factory):
    ids = seed(factory)

    result = run(factory, Fetcher(), start=date(2016, 1, 1), end=date(2016, 12, 31))

    assert result["halts"] == 1
    assert set(terms(factory)) == {ids["2222"]}


def test_a_request_in_the_quiet_hours_waits(factory):
    seed(factory)
    waits = []
    # Taipei 22:00.
    night = datetime(2026, 12, 7, 14, 0, tzinfo=timezone.utc)

    run(factory, Fetcher(), now=lambda: night, sleep=waits.append)

    assert waits and waits[0] == pytest.approx(90 * 60)


def test_a_removed_stop_takes_its_terms_with_it(factory):
    ids = seed(factory)
    run(factory, Fetcher())
    with factory() as db:
        db.delete(db.get(TradingHalt, ids["2222"]))
        db.commit()
    assert set(terms(factory)) == {ids["1234"], ids["5678"]}


def test_the_run_is_recorded(factory):
    seed(factory)
    result = run(factory, Fetcher())
    with factory() as db:
        run_row = db.get(IngestionRun, result["run_id"])
    assert (run_row.run_type, run_row.status, run_row.records) == (
        "capital_reduction_terms",
        "success",
        3,
    )
    assert run_row.metadata_json["requests"] == 2


def test_the_tables_must_exist_and_the_dates_be_in_order(tmp_path, factory):
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    with sessionmaker(bind=engine)() as db:
        with pytest.raises(ValueError, match="trading_halts"):
            crt.backfill(db, fetch=Fetcher())
    engine.dispose()
    with factory() as db:
        with pytest.raises(crt.Refused, match="before"):
            crt.backfill(db, date(2024, 2, 1), date(2024, 1, 1), fetch=Fetcher())


# --- the command ----------------------------------------------------------------------


def test_the_command_refuses_a_database_without_the_research_marker(
    tmp_path, monkeypatch, capsys
):
    from worker import cli

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr(
        "sys.argv",
        ["worker.cli", "reduction-terms", "backfill", "--start", "2011-01-01"],
    )
    monkeypatch.setattr(
        cli,
        "run_reduction_terms_backfill",
        lambda *a, **k: pytest.fail("ran without the marker"),
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "refused" and "research-db.json" in out["error"]


def test_the_runner_refuses_too(tmp_path, monkeypatch):
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr(
        crt.sources, "fetch_json", lambda *a, **k: pytest.fail("sent a request")
    )
    result = crt.run_reduction_terms_backfill(db_path=tmp_path / "stock.db")
    assert result["status"] == "refused"


def test_the_runner_holds_the_host_floor_and_restores_it(tmp_path, monkeypatch):
    from worker import quarterly_xbrl

    (tmp_path / "stock.db").write_bytes(b"")
    (tmp_path / quarterly_xbrl.MARKER_NAME).write_text(
        json.dumps({"purpose": quarterly_xbrl.MARKER_PURPOSE}), encoding="utf-8"
    )
    seen = []

    def backfill(db, first, last, **kwargs):
        seen.append(sources._minimum_host_interval)
        return {"status": "success"}

    monkeypatch.setattr(crt, "backfill", backfill)
    previous = sources.set_minimum_host_interval(1.0)
    try:
        result = crt.run_reduction_terms_backfill(db_path=tmp_path / "stock.db")
        assert result == {"status": "success"}
        assert seen == [crt.REQUEST_INTERVAL_SECONDS] == [3.5]
        assert sources._minimum_host_interval == 1.0
    finally:
        sources.set_minimum_host_interval(previous)


def test_the_command_holds_maintenance_and_the_host_floor():
    from worker import cli

    args = argparse.Namespace(
        command="reduction-terms", reduction_terms_command="backfill"
    )
    assert cli.maintenance_guarded(args) == "reduction-terms backfill"
    assert cli.backfill_command(args) == "reduction-terms backfill"


def test_the_command_passes_its_arguments(monkeypatch, capsys):
    from worker import cli

    seen = {}

    def runner(start, end, **kwargs):
        seen.update(start=start, end=end, **kwargs)
        return {"status": "partial"}

    monkeypatch.setattr(cli, "research_command_refusal", lambda _args: None)
    monkeypatch.setattr(cli, "run_reduction_terms_backfill", runner)
    monkeypatch.setattr(cli, "maintenance_guarded", lambda _args: None)
    monkeypatch.setattr(
        "sys.argv",
        [
            "worker.cli",
            "reduction-terms",
            "backfill",
            "--start",
            "2011-01-01",
            "--end",
            "2026-12-31",
            "--reapply",
            "--max-requests",
            "30",
        ],
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    assert seen["start"] == "2011-01-01" and seen["end"] == "2026-12-31"
    assert seen["reapply"] is True and seen["max_requests"] == 30


# --- the migration --------------------------------------------------------------------


def test_the_migration_adds_an_empty_table_and_goes_down_again(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command
    from alembic.config import Config

    from app import migrations
    from app.migration_revisions import REVISIONS

    revision = "0059_capital_reduction_terms"
    previous = REVISIONS[REVISIONS.index(revision) - 1]
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    try:
        command.upgrade(config, revision)
        table = "capital_reduction_terms"
        assert table in inspect(engine).get_table_names()
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar()
                == 0
            )
            # Nothing else was written: trading_halts is unchanged (empty here).
            assert (
                connection.exec_driver_sql(
                    "SELECT count(*) FROM trading_halts"
                ).scalar()
                == 0
            )
        unique = inspect(engine).get_unique_constraints(table)
        assert [item["column_names"] for item in unique] == [["trading_halt_id"]]
        (foreign,) = [
            item
            for item in inspect(engine).get_foreign_keys(table)
            if item["referred_table"] == "trading_halts"
        ]
        assert foreign["options"].get("ondelete") == "CASCADE"
        command.downgrade(config, previous)
        assert table not in inspect(engine).get_table_names()
        command.upgrade(config, revision)
        assert table in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_the_fallback_upgrade_makes_the_same_table(tmp_path, monkeypatch):
    from app import migrations

    monkeypatch.setattr(migrations, "ALEMBIC_CONFIG_PATH", tmp_path / "absent.ini")
    engine = create_engine(f"sqlite:///{tmp_path / 'f.db'}")
    enable_sqlite_foreign_keys(engine)
    try:
        migrations.upgrade_database(engine)
        columns = {
            item["name"]
            for item in inspect(engine).get_columns("capital_reduction_terms")
        }
        assert set(crt.VALUE_COLUMNS) <= columns
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql(
                    "SELECT count(*) FROM schema_migrations "
                    "WHERE version='0059_capital_reduction_terms'"
                ).scalar()
                == 1
            )
    finally:
        engine.dispose()
