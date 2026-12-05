"""Board decisions on dividends and capital reductions of the research DB (Issue #1273).

The lists are small ``t05st02`` answers in the shape of the stored raw (#1270
report 7430706606: ``code`` 200, ``result.titles``／``result.data``, the
row's ``parameters`` with ``marketKind`` and an integer ``serialNumber``; 406
查無相符資料 for a date without announcements).  The subjects are ones of the
research volume's raw (2004..2024); the company codes are as listed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import date, datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import (
    CorporateDecision,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
)
from app.raw_paths import STORED_RAW_DIR_ENV
from worker import board_decisions as bd
from worker.mops_events import MOPS_EVENT_LIST_ENDPOINT
from worker.sources import OfficialDataError

TITLES = [
    {"main": name, "sub": []}
    for name in ("發言日期", "發言時間", "公司代號", "公司名稱", "主旨", "詳細資料")
]


# --- the subject rules ------------------------------------------------------------


@pytest.mark.parametrize(
    "title, kind",
    [
        ("公告本公司董事會決議股利分派", "dividend"),
        ("董事會決議股利分派", "dividend"),
        ("本公司董事會通過 113年第2季 盈餘分配案", "dividend"),
        ("公告本公司董事會決議不分派股利", "no_dividend"),
        ("公告本公司董事會擬議113年度不分配股利", "no_dividend"),
        ("公告本公司董事會決議辦理現金減資", "capital_reduction_cash"),
        ("本公司董事會決議減資退還股款", "capital_reduction_cash"),
        ("公告本公司董事會決議辦理減資彌補虧損", "capital_reduction_loss"),
        ("公告本公司董事會決議辦理減資事宜", "capital_reduction_other"),
        ("公告本公司董事會決議註銷庫藏股減資事宜", "treasury_cancel"),
        (
            "公告本公司董事會決議註銷限制員工權利新股減資",
            "rsa_cancel",
        ),
        ("更正本公司董事會決議股利分派金額", "amendment"),
        ("公告本公司董事會決議調整配股、配息比率", "amendment"),
        ("董事會決議股利分配案補充公告", "amendment"),
        ("公告本公司董事會決議撤銷減資彌補虧損案", "amendment"),
        ("公告本公司董事會決議取消現金減資案", "amendment"),
        ("更正公告-本公司董事會決議辦理減資彌補虧損，誤植為現金減資", "amendment"),
        # Adjusting the capital structure is the purpose, not an amendment.
        (
            "公告本公司董事會決議通過資本結構調整案，擬辦理現金減資退還股東股款",
            "capital_reduction_cash",
        ),
        (
            "公告本公司董事會決議為調整股本結構，彌補虧損及提升每股淨值，擬辦理減資案",
            "capital_reduction_loss",
        ),
        # Another matter, not kept.
        ("公告本公司董事會決議除息基準日", None),
        ("公告本公司董事會決議員工酬勞及董監酬勞", None),
        ("代子公司公告董事會決議股利分派", None),
        ("公告本公司董事會決議減資換發新股基準日", None),
        ("公告本公司減資變更登記完成", None),
        ("公告本公司股東常會通過減資案", None),
        ("公告本公司股東會決議股利分派", None),
        ("澄清媒體報導本公司股利分派", None),
        ("公告本公司取得機器設備", None),
    ],
)
def test_the_subject_rules(title, kind):
    assert bd.classify(title) == kind


@pytest.mark.parametrize(
    "title, kind",
    [
        # Before 2013 the subjects are free-format (#1270): classified as written.
        ("陞泰公司董事會通過股利分配案", "dividend"),
        ("公告本公司董事會決議九十七年度股利發放情形", "dividend"),
        ("本公司董事會決議擬不配發股利", "no_dividend"),
        ("本公司經董事會通過決議減資彌補虧損", "capital_reduction_loss"),
        ("公告本公司董事會決議變更九十四年度股東配息比率", "amendment"),
        # No board decision said: not guessed.
        ("公告本公司九十四年度股利發放情形", None),
        ("本公司九十三年度盈餘分配案", None),
    ],
)
def test_free_format_subjects_before_2013(title, kind):
    assert bd.classify(title) == kind


def test_whitespace_and_line_breaks_do_not_matter():
    assert bd.classify("公告本公司董事會\r\n決議 股利分派") == "dividend"
    assert bd.classify(None) is None


# --- the list ----------------------------------------------------------------------


def roc(day: date) -> str:
    return f"{day.year - 1911}/{day.month:02d}/{day.day:02d}"


def item(day, clock, code, title, market="sii", serial=1, name="公司"):
    return [
        roc(day),
        clock,
        code,
        name,
        title,
        {
            "apiName": "t05st02_detail",
            "parameters": {
                "companyId": code,
                "enterDate": f"{day.year - 1911:03d}{day.month:02d}{day.day:02d}",
                "marketKind": market,
                "serialNumber": serial,
            },
        },
    ]


def answer(*rows):
    return {
        "code": 200,
        "message": "查詢成功",
        "result": {"titles": TITLES, "data": list(rows)},
    }


EMPTY = {"code": 406, "message": "查無相符資料", "result": None}
MAR_15 = date(2018, 3, 15)


def test_the_list_keeps_every_market():
    rows = bd.parse_list(
        answer(
            item(MAR_15, "17:20:01", "2448", "董事會決議股利分派", market="pub"),
            item(MAR_15, "18:00:00", "1101", "董事會決議股利分派", serial=2),
            item(date(2018, 3, 14), "175959", "6123", "x", market="rotc"),
        ),
        MAR_15,
    )
    assert [(r.symbol, r.market_kind, r.announced_time) for r in rows] == [
        ("2448", "pub", "17:20:01"),
        ("1101", "sii", "18:00:00"),
        ("6123", "rotc", "17:59:59"),
    ]
    assert rows[1].key == ("1101", MAR_15, "18:00:00", 2)


def test_no_announcements_is_an_empty_list():
    assert bd.parse_list(EMPTY, MAR_15) == []


@pytest.mark.parametrize(
    "payload",
    [
        {"code": 500, "message": "系統忙碌"},
        {"code": 200, "result": {"titles": TITLES[:4], "data": []}},
        answer(item(date(2018, 3, 13), "18:00:00", "1101", "x")),
        answer(item(MAR_15, "18:00:00", "1101", "x", serial="1")),
        answer(item(MAR_15, "18:00:00", "1101", "x", market=None)),
        answer(item(MAR_15, "18", "1101", "x")),
        answer(item(MAR_15, "18:00:00", "", "x")),
    ],
)
def test_a_list_that_cannot_be_trusted_fails(payload):
    with pytest.raises(OfficialDataError):
        bd.parse_list(payload, MAR_15)


# --- the backfill -------------------------------------------------------------------


@pytest.fixture
def raw_root(tmp_path, monkeypatch):
    root = tmp_path / "data" / "raw"
    monkeypatch.setenv(STORED_RAW_DIR_ENV, str(root))
    return root


@pytest.fixture
def factory(tmp_path, raw_root):
    engine = create_engine(f"sqlite:///{tmp_path / 'research.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


def add_instrument(db, exchange, symbol, days, status="active"):
    instrument = Instrument(
        market="TW",
        exchange=exchange,
        symbol=symbol,
        name=symbol,
        instrument_type="stock",
        status=status,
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
                source=exchange.lower(),
            )
        )
    db.flush()
    return instrument.id


_seq = iter(range(1, 10_000))


def store(db, root: Path, payload, day: date, *, collected=None):
    """A stored capture of DAY's list, as the event backfill keeps it."""

    encoded = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()
    file = root / "mops" / "2026" / "11" / "15" / f"{digest}-{next(_seq)}.json"
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(encoded)
    raw = RawPayload(
        source="mops",
        endpoint=MOPS_EVENT_LIST_ENDPOINT,
        payload_path=str(file),
        sha256=digest,
        data_as_of=day.isoformat(),
        collected_at=collected or datetime(2026, 11, 15),
    )
    db.add(raw)
    db.flush()
    return raw, file


def run(factory, start, end, **kwargs):
    kwargs.setdefault("reuse", ())
    with factory() as db:
        return bd.backfill(db, start, end, **kwargs)


def decisions(factory):
    with factory() as db:
        return {
            (row.symbol, row.announced_date, row.announced_time, row.serial_number): (
                row.kind,
                row.instrument_id,
                row.query_date,
                row.market_kind_at_query,
            )
            for row in db.scalars(select(CorporateDecision))
        }


def test_a_delisted_companys_pub_row_goes_to_the_delisted_instrument(factory, raw_root):
    with factory() as db:
        old = add_instrument(
            db, "TWSE", "2448", [date(2010, 1, 4), date(2019, 1, 2)], "delisted"
        )
        store(
            db,
            raw_root,
            answer(
                item(MAR_15, "17:30:00", "2448", "董事會決議股利分派", market="pub"),
                item(MAR_15, "17:31:00", "2448", "公告本公司取得機器設備", "pub", 2),
            ),
            MAR_15,
        )
        db.commit()
    result = run(factory, MAR_15, MAR_15)
    assert result["status"] == "success", result
    assert result["requests"] == 0
    assert result["list_rows"] == 2 and result["kept"] == 1
    assert decisions(factory) == {
        ("2448", MAR_15, "17:30:00", 1): ("dividend", old, MAR_15, "pub")
    }
    with factory() as db:
        row = db.scalar(select(CorporateDecision))
        assert row.source == "mops_t05st02"
        assert row.rule_version == bd.RULE_VERSION
        assert row.title == "董事會決議股利分派"


def test_a_row_before_a_transfer_goes_to_the_old_boards_instrument(factory, raw_root):
    before, after = date(2015, 3, 20), date(2016, 3, 18)
    with factory() as db:
        otc = add_instrument(
            db, "TPEx", "4966", [date(2012, 1, 2), date(2015, 6, 30)], "transferred"
        )
        sii = add_instrument(db, "TWSE", "4966", [date(2015, 7, 1), date(2024, 1, 2)])
        store(
            db,
            raw_root,
            answer(item(before, "18:00:00", "4966", "董事會決議股利分派")),
            before,
        )
        store(
            db,
            raw_root,
            answer(item(after, "18:00:00", "4966", "董事會決議股利分派")),
            after,
        )
        db.commit()
    result = run(factory, before, after)
    assert result["matched"] == 2
    found = decisions(factory)
    assert found[("4966", before, "18:00:00", 1)][1] == otc
    assert found[("4966", after, "18:00:00", 1)][1] == sii


def test_a_code_reuse_range_gets_no_instrument(factory, raw_root):
    old_day, new_day = date(2006, 3, 15), date(2025, 3, 14)
    with factory() as db:
        reused = add_instrument(
            db,
            "TWSE",
            "2432",
            [date(2004, 2, 11), date(2008, 8, 25), date(2023, 5, 31), date(2026, 1, 2)],
        )
        store(
            db,
            raw_root,
            answer(item(old_day, "18:00:00", "2432", "董事會決議股利分派")),
            old_day,
        )
        store(
            db,
            raw_root,
            answer(item(new_day, "18:00:00", "2432", "董事會決議股利分派")),
            new_day,
        )
        db.commit()
    reuse = (bd.Reuse("TWSE", "2432", None, date(2024, 5, 28), date(2008, 8, 25)),)
    result = run(factory, old_day, new_day, reuse=reuse)
    assert result["code_reuse"] == 1 and result["matched"] == 1
    found = decisions(factory)
    assert found[("2432", old_day, "18:00:00", 1)][1] is None
    assert found[("2432", new_day, "18:00:00", 1)][1] == reused


def test_the_reuse_ranges_are_read_from_the_exclusion_list():
    reuse = bd.load_reuse()
    assert {(item.exchange, item.symbol) for item in reuse} == {
        ("TWSE", "2432"),
        ("TPEx", "6130"),
        ("TPEx", "4415"),
    }


def match_on(factory, spans, day):
    """(instrument index, how) of code 1234 on DAY, given (exchange, first, last)."""

    with factory() as db:
        ids = [
            add_instrument(db, exchange, "1234", [first, last])
            for exchange, first, last in spans
        ]
        db.commit()
        instrument_id, how = bd.Matcher(db, ()).match("1234", day)
    return (None if instrument_id is None else ids.index(instrument_id)), how


@pytest.mark.parametrize(
    "spans, day, expected",
    [
        # Two instruments both hold the date: none chosen.
        (
            [("TWSE", date(2018, 1, 2), date(2018, 12, 28))]
            + [("TPEx", date(2018, 1, 2), date(2018, 12, 28))],
            date(2018, 3, 15),
            (None, "ambiguous"),
        ),
        # Outside both, as far from each: none chosen.
        (
            [("TPEx", date(2018, 1, 2), date(2018, 3, 12))]
            + [("TWSE", date(2018, 3, 18), date(2018, 12, 28))],
            date(2018, 3, 15),
            (None, "ambiguous"),
        ),
        # Outside both: the nearer one.
        (
            [("TPEx", date(2018, 1, 2), date(2018, 3, 13))]
            + [("TWSE", date(2018, 3, 18), date(2018, 12, 28))],
            date(2018, 3, 15),
            (0, "matched"),
        ),
        # SLACK_DAYS (7) before the first bar holds, 8 does not.
        (
            [("TWSE", date(2018, 3, 22), date(2018, 12, 28))],
            date(2018, 3, 15),
            (0, "matched"),
        ),
        (
            [("TWSE", date(2018, 3, 23), date(2018, 12, 28))],
            date(2018, 3, 15),
            (None, "unmatched"),
        ),
        # And after the last bar.
        (
            [("TWSE", date(2018, 1, 2), date(2018, 3, 8))],
            date(2018, 3, 15),
            (0, "matched"),
        ),
        (
            [("TWSE", date(2018, 1, 2), date(2018, 3, 7))],
            date(2018, 3, 15),
            (None, "unmatched"),
        ),
    ],
)
def test_the_instrument_bounds(factory, spans, day, expected):
    assert match_on(factory, spans, day) == expected


def test_a_code_reuse_range_without_a_first_starts_before_the_first_bar(factory):
    # first null is "from the start" as in research_report.excluded_ranges: a
    # date within the slack before the first bar is no match either.
    with factory() as db:
        add_instrument(db, "TPEx", "6130", [date(2007, 4, 23), date(2008, 11, 28)])
        db.commit()
        reuse = (bd.Reuse("TPEx", "6130", None, date(2013, 2, 26), date(2008, 11, 28)),)
        assert bd.Matcher(db, reuse).match("6130", date(2007, 4, 18)) == (
            None,
            "code_reuse",
        )


def test_the_new_company_alone_is_not_a_code_reuse(factory, raw_root):
    day = date(2024, 3, 14)
    with factory() as db:
        only_new = add_instrument(
            db, "TWSE", "2432", [date(2023, 5, 31), date(2026, 1, 2)]
        )
        store(
            db,
            raw_root,
            answer(item(day, "18:00:00", "2432", "董事會決議股利分派")),
            day,
        )
        db.commit()
    reuse = (bd.Reuse("TWSE", "2432", None, date(2024, 5, 28), date(2008, 8, 25)),)
    run(factory, day, day, reuse=reuse)
    assert decisions(factory)[("2432", day, "18:00:00", 1)][1] == only_new


def test_unmatched_rows_are_kept_without_an_instrument(factory, raw_root):
    with factory() as db:
        listed = add_instrument(db, "TWSE", "1101", [date(2018, 3, 21)])
        store(
            db,
            raw_root,
            answer(
                # 6 days before the first bar: within the slack.
                item(MAR_15, "18:00:00", "1101", "董事會決議股利分派"),
                item(MAR_15, "18:01:00", "9999", "董事會決議不分派股利", "pub"),
            ),
            MAR_15,
        )
        db.commit()
    result = run(factory, MAR_15, MAR_15)
    assert result["unmatched"] == 1 and result["matched"] == 1
    found = decisions(factory)
    assert found[("1101", MAR_15, "18:00:00", 1)][1] == listed
    assert found[("9999", MAR_15, "18:01:00", 1)] == (
        "no_dividend",
        None,
        MAR_15,
        "pub",
    )
    with factory() as db:
        run_row = db.scalar(select(IngestionRun))
        assert run_row.request_key == "board_decisions:2018-03-15"
        assert run_row.metadata_json["unmatched_codes"] == ["9999"]


def test_kinds_amendments_and_reductions_are_rows_of_their_own(factory, raw_root):
    subjects = [
        "董事會決議股利分派",
        "董事會決議不分派股利",
        "更正本公司董事會決議股利分派金額",
        "公告本公司董事會決議調整配息比率",
        "公告本公司董事會決議取消現金減資案",
        "公告本公司董事會決議辦理現金減資",
        "公告本公司董事會決議辦理減資彌補虧損",
        "公告本公司董事會決議辦理減資事宜",
        "公告本公司董事會決議註銷庫藏股減資事宜",
        "公告本公司董事會決議註銷限制員工權利新股減資",
    ]
    with factory() as db:
        store(
            db,
            raw_root,
            answer(
                *(
                    item(MAR_15, "18:00:00", "1101", title, serial=number)
                    for number, title in enumerate(subjects, 1)
                )
            ),
            MAR_15,
        )
        db.commit()
    result = run(factory, MAR_15, MAR_15)
    assert result["kinds"] == {
        "amendment": 3,
        "capital_reduction_cash": 1,
        "capital_reduction_loss": 1,
        "capital_reduction_other": 1,
        "dividend": 1,
        "no_dividend": 1,
        "rsa_cancel": 1,
        "treasury_cancel": 1,
    }
    assert result["kinds_by_query_year"] == {"2018": result["kinds"]}
    assert len(decisions(factory)) == 10


def test_an_evening_row_in_two_lists_is_one_row_of_the_earlier_date(factory, raw_root):
    friday, saturday = date(2018, 3, 16), date(2018, 3, 17)
    evening = item(friday, "19:00:00", "1101", "董事會決議股利分派")
    with factory() as db:
        first, _ = store(db, raw_root, answer(evening), friday)
        store(db, raw_root, answer(evening), saturday)
        db.commit()
    # The later date first: the earlier one takes it over.
    run(factory, saturday, saturday)
    assert decisions(factory)[("1101", friday, "19:00:00", 1)][2] == saturday
    result = run(factory, friday, saturday)
    assert result["done_before"] == 1 and result["updated"] == 1
    found = decisions(factory)
    assert len(found) == 1
    assert found[("1101", friday, "19:00:00", 1)][2] == friday
    with factory() as db:
        assert db.scalar(select(CorporateDecision.raw_payload_id)) == first.id
    again = run(factory, friday, saturday, reapply=True)
    assert again["earlier_query"] == 1 and again["changed"] == 0
    # One row in the table, counted once: the later list's copy is not a kind,
    # a match or a row of its year again (#1280 review).
    assert again["classified"] == 2
    assert again["kept"] == 1
    assert again["kinds"] == {"dividend": 1}
    assert again["matched"] + again["unmatched"] == 1
    with factory() as db:
        saturday_run = db.scalar(
            select(IngestionRun).where(IngestionRun.data_as_of == "2018-03-17")
        )
        assert saturday_run.metadata_json["kinds"] == {}
        assert saturday_run.metadata_json["kept"] == 0
        assert saturday_run.metadata_json["unmatched_codes"] == []


def test_a_new_years_eve_row_is_counted_in_one_year(factory, raw_root):
    eve, new_year = date(2018, 12, 31), date(2019, 1, 1)
    evening = item(eve, "19:00:00", "1101", "董事會決議股利分派")
    with factory() as db:
        store(db, raw_root, answer(evening), eve)
        store(db, raw_root, answer(evening), new_year)
        db.commit()
    result = run(factory, eve, new_year)
    assert result["kinds_by_query_year"] == {"2018": {"dividend": 1}, "2019": {}}
    assert result["kept"] == 1


def test_several_captures_of_a_date_are_one_list(factory, raw_root):
    with factory() as db:
        early, _ = store(
            db,
            raw_root,
            answer(item(MAR_15, "15:00:00", "1101", "董事會決議股利分派")),
            MAR_15,
            collected=datetime(2018, 3, 15, 10, 30),
        )
        store(
            db,
            raw_root,
            answer(
                item(MAR_15, "15:00:00", "1101", "董事會決議股利分派"),
                item(MAR_15, "19:00:00", "2330", "董事會決議股利分派"),
            ),
            MAR_15,
            collected=datetime(2026, 11, 15),
        )
        db.commit()
    result = run(factory, MAR_15, MAR_15)
    assert result["kept"] == 2 and result["captures_read"]["volume"] == 2
    with factory() as db:
        first = db.scalar(
            select(CorporateDecision.raw_payload_id).where(
                CorporateDecision.symbol == "1101"
            )
        )
        assert first == early.id


def test_a_rerun_changes_nothing_and_reapply_rereads(factory, raw_root):
    with factory() as db:
        add_instrument(db, "TWSE", "1101", [date(2018, 1, 2), date(2018, 12, 28)])
        store(
            db,
            raw_root,
            answer(item(MAR_15, "18:00:00", "1101", "董事會決議股利分派")),
            MAR_15,
        )
        store(db, raw_root, EMPTY, date(2018, 3, 17))
        db.commit()
    first = run(factory, date(2018, 3, 1), date(2018, 3, 31))
    assert first["success"] == 2 and first["empty_days"] == 1
    assert first["inserted"] == 1
    assert first["days_without_capture"] == 29
    again = run(factory, date(2018, 3, 1), date(2018, 3, 31))
    assert again["done_before"] == 2 and again["changed"] == 0
    reread = run(factory, date(2018, 3, 1), date(2018, 3, 31), reapply=True)
    assert reread["success"] == 2 and reread["unchanged"] == 1
    assert reread["changed"] == 0
    assert len(decisions(factory)) == 1
    with factory() as db:
        assert db.scalar(select(IngestionRun.status).limit(1)) == "success"
        assert len(db.scalars(select(IngestionRun)).all()) == 2


def test_reapply_follows_a_rule_change_and_removes_what_no_longer_counts(
    factory, raw_root, monkeypatch
):
    with factory() as db:
        store(
            db,
            raw_root,
            answer(item(MAR_15, "18:00:00", "1101", "董事會決議股利分派")),
            MAR_15,
        )
        db.commit()
    run(factory, MAR_15, MAR_15)
    monkeypatch.setattr(bd, "classify", lambda title: None)
    result = run(factory, MAR_15, MAR_15, reapply=True)
    assert result["removed"] == 1
    assert decisions(factory) == {}


def test_a_capture_that_fails_writes_nothing_of_its_date(factory, raw_root):
    day = date(2018, 3, 16)
    with factory() as db:
        store(
            db,
            raw_root,
            answer(item(MAR_15, "18:00:00", "1101", "董事會決議股利分派")),
            MAR_15,
        )
        store(
            db,
            raw_root,
            answer(item(day, "18:00:00", "2330", "董事會決議股利分派")),
            day,
        )
        _, broken = store(
            db,
            raw_root,
            answer(item(day, "18:00:00", "2317", "董事會決議股利分派")),
            day,
        )
        db.commit()
    broken.write_bytes(b"{}")
    result = run(factory, MAR_15, day)
    assert result["status"] == "partial"
    assert result["failed"] == 1 and result["success"] == 1
    assert result["failed_days"][0]["query_date"] == "2018-03-16"
    assert {key[0] for key in decisions(factory)} == {"1101"}
    with factory() as db:
        failed = db.scalar(select(IngestionRun).where(IngestionRun.status == "failed"))
        assert failed.data_as_of == "2018-03-16" and "SHA-256" in failed.error


def test_a_capture_in_no_volume_is_left_out_when_another_of_the_date_reads(
    factory, raw_root
):
    # 2023-11-22 of the research DB: three captures, the first one's file is in
    # neither volume, the other two are the same list.
    listed = answer(item(MAR_15, "18:00:00", "1101", "董事會決議股利分派"))
    with factory() as db:
        gone, file = store(db, raw_root, listed, MAR_15)
        kept, _ = store(db, raw_root, listed, MAR_15, collected=datetime(2026, 11, 16))
        db.commit()
    file.unlink()
    result = run(factory, MAR_15, MAR_15)
    assert result["status"] == "success", result
    assert result["missing_captures"] == 1
    assert result["missing_capture_days"] == [
        {"query_date": "2018-03-15", "raw_payload_ids": [gone.id]}
    ]
    with factory() as db:
        assert db.scalar(select(CorporateDecision.raw_payload_id)) == kept.id
        manifest = db.scalar(select(IngestionRun))
        assert manifest.metadata_json["missing_raw_payload_ids"] == [gone.id]


def test_a_file_missing_here_is_read_from_the_fallback_raw_dir(
    factory, raw_root, tmp_path
):
    day = date(2026, 8, 4)
    prod = tmp_path / "prod" / "raw"
    with factory() as db:
        _, file = store(
            db,
            raw_root,
            answer(item(day, "18:00:00", "2330", "董事會決議股利分派")),
            day,
        )
        db.commit()
    target = prod / file.relative_to(raw_root)
    target.parent.mkdir(parents=True)
    file.rename(target)
    missing = run(factory, day, day)
    assert missing["status"] == "partial"
    found = run(factory, day, day, fallback_raw_dir=str(prod))
    assert found["status"] == "success", found
    assert found["captures_read"] == {"volume": 0, "fallback": 1}
    assert len(decisions(factory)) == 1


def test_the_gap_is_reported(factory, raw_root):
    with factory() as db:
        store(db, raw_root, EMPTY, date(2024, 9, 27))
        store(db, raw_root, EMPTY, date(2026, 8, 3))
        db.commit()
    result = run(factory, date(2024, 9, 27), date(2026, 8, 3))
    assert result["longest_gaps"][0] == {
        "first": "2024-09-28",
        "last": "2026-08-02",
        "days": 674,
    }
    assert result["kept"] == 0


def test_the_table_must_exist_and_the_dates_be_in_order(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    with sessionmaker(bind=engine)() as db:
        with pytest.raises(ValueError, match="corporate_decisions"):
            bd.backfill(db, MAR_15, MAR_15, reuse=())
        with pytest.raises(ValueError, match="before"):
            bd.backfill(db, MAR_15, date(2018, 3, 1), reuse=())
    engine.dispose()


# --- the command ----------------------------------------------------------------------


def test_the_command_refuses_a_database_without_the_research_marker(
    tmp_path, monkeypatch, capsys
):
    from worker import cli

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr(
        "sys.argv",
        [
            "worker.cli",
            "decisions",
            "backfill",
            "--start",
            "2018-03-15",
            "--end",
            "2018-03-15",
        ],
    )
    monkeypatch.setattr(
        cli,
        "run_decisions_backfill",
        lambda *a, **k: pytest.fail("ran without the marker"),
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "refused" and "research-db.json" in out["error"]


def test_the_runner_refuses_too(tmp_path):
    (tmp_path / "stock.db").write_bytes(b"")
    result = bd.run_decisions_backfill(
        "2018-03-15", "2018-03-15", db_path=tmp_path / "stock.db"
    )
    assert result["status"] == "refused"


def test_the_command_holds_maintenance_and_sends_no_request():
    from worker import cli

    args = argparse.Namespace(command="decisions", decisions_command="backfill")
    assert cli.maintenance_guarded(args) == "decisions backfill"
    assert cli.backfill_command(args) is None


# --- the migration --------------------------------------------------------------------


def test_the_migration_adds_an_empty_table_and_goes_down_again(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command
    from alembic.config import Config

    from app import migrations
    from app.migration_revisions import REVISIONS

    revision = "0057_corporate_decisions"
    previous = REVISIONS[REVISIONS.index(revision) - 1]
    assert previous == "0056_quarterly_statement_expenses"
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    try:
        command.upgrade(config, revision)
        assert "corporate_decisions" in inspect(engine).get_table_names()
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql(
                    "SELECT count(*) FROM corporate_decisions"
                ).scalar()
                == 0
            )
        unique = inspect(engine).get_unique_constraints("corporate_decisions")
        assert [item["column_names"] for item in unique] == [
            ["symbol", "announced_date", "announced_time", "serial_number"]
        ]
        command.downgrade(config, previous)
        assert "corporate_decisions" not in inspect(engine).get_table_names()
        command.upgrade(config, revision)
        assert "corporate_decisions" in inspect(engine).get_table_names()
    finally:
        engine.dispose()
