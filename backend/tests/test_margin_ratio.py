"""Margin ratio adjustments of the research DB (Issue #1374).

The TWSE answers have the shape of the ``BFIB9U`` answers #1369 fetched
(report 7505675776 section 1: eight fields, one row a reason and a last
``累計：`` row a 編號, 民國 ``YYY.MM.DD`` dates; 2011's leave the 融資 cell of
the 累計 row empty); the TPEx notes have the shapes the research DB's
``margin_lists`` holds (all three layouts, the ``$`` one and the unknown ones
#1374 counted).  The codes, names, dates and numbers are made up.
"""

from __future__ import annotations

import argparse
import copy
import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import (
    IngestionRun,
    Instrument,
    MarginList,
    MarginRatioAdjustment,
    RawPayload,
)
from worker import margin_ratio as mr
from worker import sources
from worker.sources import OfficialDataError

GENERAL = ("股價波動過度劇烈", "成交量過度異常", "股權過度集中")
SURVEILLANCE = "監視第二次處置"


def entry_rows(number, code, name, reasons, cumulative):
    """One 編號: ``reasons`` maps a reason to (起日, 恢復日, 融資, 融券)."""

    rows = []
    for reason in (*GENERAL, SURVEILLANCE):
        start, resume, financing, short = reasons.get(reason, ("", "", " ", " "))
        rows.append([number, code, name, reason, start, resume, financing, short])
    rows.append([number, code, name, "", "", "", *cumulative])
    return rows


def answer(*entries):
    return {
        "stat": "OK",
        "title": "調整融資融券成數股票資訊",
        "fields": list(mr.FIELDS),
        "data": [row for entry in entries for row in entry],
    }


# 1111: 成交量 from 113.02.05 and 監視第二次處置 113.02.15..113.03.01, 累計 6／2.
TWO_REASONS = entry_rows(
    1,
    "1111",
    "甲公司          ",
    {
        "成交量過度異常": ("113.02.05", "", "1", "1"),
        "股價波動過度劇烈": ("", "", "1", "1"),
        "股權過度集中": ("", "", "1", "1"),
        SURVEILLANCE: ("113.02.15", "113.03.01", "6", "1"),
    },
    ("累計：6", "累計：2"),
)
# 1111 again: 監視 ended; 成交量 still on, no 恢復日 (blank: NULL).
ONE_LEFT = entry_rows(
    2,
    "1111",
    "甲公司          ",
    {
        "成交量過度異常": ("113.02.05", "", "1", "1"),
        "股價波動過度劇烈": ("", "", "1", "1"),
        "股權過度集中": ("", "", "1", "1"),
    },
    ("累計：1", "累計：1"),
)
# 2222 restored on 113.04.10: blank values and 累計.
RESTORED = entry_rows(
    3,
    "2222",
    "乙公司          ",
    {"股權過度集中": ("113.01.10", "113.04.10", " ", " ")},
    ("累計： ", "累計： "),
)
# 9999 is no instrument of the research DB (a delisted TDR, say).
UNKNOWN = entry_rows(
    1,
    "9999",
    "丙-DR          ",
    {"股價波動過度劇烈": ("113.04.02", "", "1", "1")},
    ("累計：1", "累計：1"),
)


def renumbered(rows, number, name=None):
    result = copy.deepcopy(rows)
    for row in result:
        row[0] = number
        if name is not None:
            row[2] = name
    return result


# --- reading BFIB9U ---------------------------------------------------------------------


def test_one_number_with_several_reasons_and_its_cumulative_row():
    (entry,) = mr.parse_bfib9u(answer(TWO_REASONS))
    assert entry.symbol == "1111" and entry.name == "甲公司"
    # The latest 起日 and 恢復日 of its rows; the cut is the 累計 row.
    assert entry.start_date == date(2024, 2, 15)
    assert entry.resume_date == date(2024, 3, 1)
    assert (entry.financing_cut, entry.short_margin_raise) == (6, 2)
    assert entry.reasons == ["成交量過度異常", SURVEILLANCE]
    assert entry.rows[3] == [SURVEILLANCE, "2024-02-15", "2024-03-01", 6, 1]
    assert entry.rows[0] == ["股價波動過度劇烈", None, None, 1, 1]


def test_a_blank_resumption_and_a_blank_cumulative_are_null():
    one, restored = mr.parse_bfib9u(answer(ONE_LEFT, RESTORED))
    assert one.resume_date is None
    assert (one.financing_cut, one.short_margin_raise) == (1, 1)
    assert restored.resume_date == date(2024, 4, 10)
    assert (restored.financing_cut, restored.short_margin_raise) == (None, None)


def test_2011s_cumulative_row_with_an_empty_financing_cell():
    rows = entry_rows(
        1,
        "1235",
        "興泰",
        {"股價波動過度劇烈": ("100.05.04", "", "1", " ")},
        ("累計：2", "累計： "),
    )
    old = entry_rows(2, "1316", "上曜", {}, ("", "累計： "))
    for row in old[:-1]:
        row[6] = ""
    first, undated = mr.parse_bfib9u(answer(rows, old))
    assert (first.financing_cut, first.short_margin_raise) == (2, None)
    assert first.start_date == date(2011, 5, 4)
    assert undated.start_date is None and undated.financing_cut is None


def test_no_matching_rows_is_an_empty_answer():
    assert mr.parse_bfib9u({"stat": "很抱歉，沒有符合條件的資料!"}) == []
    assert mr.parse_bfib9u({**answer(), "data": []}) == []


@pytest.mark.parametrize(
    "payload, message",
    [
        ({"stat": "查詢日期大於今日"}, "stat"),
        ({**answer(TWO_REASONS), "fields": mr.FIELDS[:-1]}, "fields"),
        (answer(TWO_REASONS[:-1]), "累計"),
        (
            answer(
                [
                    [1, "1111", "甲", "新原因", "", "", " ", " "],
                    [1, "1111", "甲", "", "", "", "累計：1", "累計：1"],
                ]
            ),
            "reason",
        ),
        (
            answer(
                [
                    [1, "1111", "甲", "成交量過度異常", "113/02/05", "", "1", "1"],
                    [1, "1111", "甲", "", "", "", "累計：1", "累計：1"],
                ]
            ),
            "民國",
        ),
        (
            answer(
                [
                    [1, "1111", "甲", "成交量過度異常", "113.02.05", "", "一", "1"],
                    [1, "1111", "甲", "", "", "", "累計：1", "累計：1"],
                ]
            ),
            "number",
        ),
        (
            answer(
                [
                    [1, "1111", "甲", "成交量過度異常", "113.02.05", "", "1", "1"],
                    [1, "2222", "乙", "", "", "", "累計：1", "累計：1"],
                ]
            ),
            "mixes",
        ),
        (
            answer(
                [
                    [1, "1111", "甲", "成交量過度異常", "", "113.02.05", "1", "1"],
                    [1, "1111", "甲", "", "", "", "累計：1", "累計：1"],
                ]
            ),
            "恢復日 without",
        ),
    ],
)
def test_an_answer_of_another_layout_raises(payload, message):
    with pytest.raises(OfficialDataError, match=message):
        mr.parse_bfib9u(payload)


def test_the_key_leaves_out_the_number_and_the_name():
    (first,) = mr.parse_bfib9u(answer(TWO_REASONS))
    (again,) = mr.parse_bfib9u(answer(renumbered(TWO_REASONS, 40, "甲  公司")))
    (other,) = mr.parse_bfib9u(answer(ONE_LEFT))
    assert first.key == again.key != other.key


# --- reading the TPEx notes -----------------------------------------------------------------

B, C, D = date(2009, 3, 2), date(2012, 3, 1), date(2016, 3, 1)


@pytest.mark.parametrize(
    "note, day, expected",
    [
        # 2007-06-01..2011-01-13: $ and the letters, how many 成 unknown.
        ("$     C", B, (None, None, ("成交量過度異常",))),
        ("$OX  BC", B, (None, None, ("股權過度集中", "成交量過度異常"))),
        ("$", B, (None, None, ())),
        # 2011-01-14 on: one digit, the 融資 cut.
        ("1     C", C, (1, None, ("成交量過度異常",))),
        ("2   A  D", C, (2, None, ("股價波動過度劇烈", "監視第二次處置"))),
        # 2014-04-18 on: two digits, 融資 and 融券.
        ("11     C", D, (1, 1, ("成交量過度異常",))),
        (
            "62OX A  D   !",
            D,
            (6, 2, ("股價波動過度劇烈", "監視第二次處置")),
        ),
        ("11 X*A C", D, (1, 1, ("股價波動過度劇烈", "成交量過度異常"))),
        ("11OX", D, (1, 1, ())),
    ],
)
def test_the_three_layouts_of_the_tpex_note(note, day, expected):
    read = mr.tpex_note(note, day)
    assert read.readable
    assert (read.financing_cut, read.short_margin_raise, read.reasons) == expected


@pytest.mark.parametrize(
    "note, day",
    [
        ("C", B),  # a reason letter without $ (2007..2011)
        ("OX A", B),
        ("1     C", B),  # a digit before 2011-01-14
        ("$     C", C),  # $ after it
        ("11     C", C),  # two digits before 2014-04-18
        ("1     C", D),  # one digit after it
        ("1        E1", C),  # an E
        ("52   A    51", D),  # a third number
        ("51        51", D),
        ("C1", D),  # out of order
    ],
)
def test_a_note_of_no_known_layout_is_unreadable(note, day):
    read = mr.tpex_note(note, day)
    assert not read.readable and read.text == note
    assert (read.financing_cut, read.short_margin_raise, read.reasons) == (
        None,
        None,
        (),
    )


@pytest.mark.parametrize("note", ["", "OX", "X", "@", "*", "OX        !", "X*"])
def test_flags_alone_are_no_adjustment(note):
    assert mr.tpex_note(note, D) is None


# --- the database ---------------------------------------------------------------------------

# Taipei 11:00 on 2024-07-03, outside the quiet hours: 2024Q3 is running.
MORNING = datetime(2024, 7, 3, 3, 0, tzinfo=timezone.utc)
# 2024-10-02 11:00: 2024Q3 ended.
NEXT_QUARTER = datetime(2024, 10, 2, 3, 0, tzinfo=timezone.utc)


@pytest.fixture
def factory(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    engine = create_engine(f"sqlite:///{tmp_path / 'research.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    make = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with make() as db:
        for exchange, code in (("TWSE", "1111"), ("TWSE", "2222"), ("TPEx", "5555")):
            db.add(
                Instrument(
                    market="TW",
                    exchange=exchange,
                    symbol=code,
                    name=code,
                    instrument_type="stock",
                )
            )
        db.commit()
    yield make
    engine.dispose()


def quarter_of(url):
    query = dict(part.split("=") for part in url.split("?")[1].split("&"))
    return query["startDate"], query["endDate"]


class Fetcher:
    """Answers by the quarter's startDate."""

    def __init__(self, answers):
        self.answers = answers
        self.calls: list[str] = []

    def __call__(self, url):
        self.calls.append(url)
        found = self.answers.get(quarter_of(url)[0])
        if found is None:
            raise RuntimeError(f"no answer for {url}")
        if isinstance(found, Exception):
            raise found
        return copy.deepcopy(found)


ANSWERS = {
    # 2024Q1 lists 1111's two listings and 2222's restoration.
    "20240101": answer(TWO_REASONS, ONE_LEFT, RESTORED),
    # 2024Q2: 1111's still running one again (another 編號, another name
    # spelling) and the unknown code; 2222's restoration again.
    "20240401": answer(
        renumbered(ONE_LEFT, 1, "甲  公司"), renumbered(RESTORED, 2), UNKNOWN
    ),
    "20240701": answer(renumbered(ONE_LEFT, 1)),
}


def run(factory, fetch, *, now=MORNING, **kwargs):
    kwargs.setdefault("sleep", lambda _s: pytest.fail("slept outside the quiet hours"))
    kwargs.setdefault("feeds", ["twse"])
    with factory() as db:
        return mr.backfill(
            db,
            kwargs.pop("first", date(2024, 1, 1)),
            kwargs.pop("last", None),
            fetch=fetch,
            now=lambda: now,
            **kwargs,
        )


def rows(factory, source="twse_bfib9u"):
    with factory() as db:
        return list(
            db.scalars(
                select(MarginRatioAdjustment)
                .where(MarginRatioAdjustment.source == source)
                .order_by(MarginRatioAdjustment.id)
            )
        )


def test_one_row_a_listing_and_the_quarters_repeating_it_add_none(factory):
    fetch = Fetcher(ANSWERS)
    result = run(factory, fetch)
    assert result["status"] == "success" and result["requests"] == 3
    twse = result["twse"]
    # 3 + 3 + 1 listings answered; 4 distinct ones.
    assert (twse["entries"], twse["inserted"], twse["seen_before"]) == (7, 4, 3)
    assert twse["unmatched_codes"] == ["9999"]
    stored = rows(factory)
    assert [(row.symbol, row.start_date, row.resume_date) for row in stored] == [
        ("1111", date(2024, 2, 15), date(2024, 3, 1)),
        ("1111", date(2024, 2, 5), None),
        ("2222", date(2024, 1, 10), date(2024, 4, 10)),
        ("9999", date(2024, 4, 2), None),
    ]
    first = stored[1]
    # The first answer's name, data date and raw stay.
    assert first.name == "甲公司"
    assert first.data_as_of == date(2024, 3, 31)
    with factory() as db:
        raw = db.get(RawPayload, first.raw_payload_id)
        assert quarter_of(raw.endpoint) == ("20240101", "20240331")
        assert raw.source == "twse"
        ids = {
            row.symbol: row.id
            for row in db.scalars(
                select(Instrument).where(Instrument.exchange == "TWSE")
            )
        }
    assert stored[0].instrument_id == ids["1111"]
    assert stored[3].instrument_id is None
    assert stored[0].reasons_json == ["成交量過度異常", SURVEILLANCE]
    assert (stored[0].financing_cut, stored[0].short_margin_raise) == (6, 2)
    assert (stored[2].financing_cut, stored[2].short_margin_raise) == (None, None)
    assert all(row.readable and row.exchange == "TWSE" for row in stored)
    # The running quarter is asked up to today.
    assert quarter_of(fetch.calls[-1]) == ("20240701", "20240703")


def test_a_rerun_asks_only_the_latest_quarter_and_writes_nothing(factory):
    run(factory, Fetcher(ANSWERS))
    before = [(row.id, row.raw_payload_id) for row in rows(factory)]
    # Next quarter: 2024Q3 was asked before it ended, 2024Q4 is new.
    later = {**ANSWERS, "20241001": answer()}
    fetch = Fetcher(later)
    result = run(factory, fetch, now=NEXT_QUARTER)
    assert [quarter_of(url)[0] for url in fetch.calls] == ["20240701", "20241001"]
    assert result["twse"]["done_before"] == 2
    assert result["twse"]["inserted"] == result["twse"]["updated"] == 0
    # Again the same day: only the running quarter, 0 rows.
    fetch = Fetcher(later)
    result = run(factory, fetch, now=NEXT_QUARTER)
    assert [quarter_of(url)[0] for url in fetch.calls] == ["20241001"]
    assert result["requests"] == 1
    assert result["twse"]["inserted"] == result["twse"]["updated"] == 0
    assert [(row.id, row.raw_payload_id) for row in rows(factory)] == before


def test_reapply_rereads_the_stored_answers_without_a_request(factory):
    run(factory, Fetcher(ANSWERS))
    result = run(
        factory,
        Fetcher({}),
        reapply=True,
    )
    assert result["requests"] == 0
    assert result["twse"]["reapplied"] == 3
    assert result["twse"]["inserted"] == result["twse"]["updated"] == 0
    # Every listing of every answer, 4 rows.
    assert result["twse"]["unchanged"] == 7 and len(rows(factory)) == 4


def test_a_failed_quarter_is_listed_not_retried_and_asked_again_next_time(factory):
    fetch = Fetcher({**ANSWERS, "20240401": RuntimeError("HTTP 504")})
    result = run(factory, fetch)
    assert result["status"] == "partial"
    assert [quarter_of(url)[0] for url in fetch.calls] == [
        "20240101",
        "20240401",
        "20240701",
    ]
    assert result["twse"]["failed_quarters"] == [
        {"quarter": "2024Q2", "error": "request failed: HTTP 504"}
    ]
    with factory() as db:
        run_row = db.scalar(
            select(IngestionRun).where(
                IngestionRun.request_key == "margin_ratio:twse:2024Q2"
            )
        )
        assert run_row.status == "failed"
    fetch = Fetcher(ANSWERS)
    result = run(factory, fetch, now=NEXT_QUARTER, last=date(2024, 7, 1))
    assert [quarter_of(url)[0] for url in fetch.calls] == ["20240401", "20240701"]
    assert result["status"] == "success"


def test_an_answer_that_does_not_read_writes_nothing_but_keeps_the_raw(factory):
    broken = answer(TWO_REASONS[:-1])
    result = run(factory, Fetcher({"20240101": broken}), last=date(2024, 1, 1))
    assert result["status"] == "partial"
    assert rows(factory) == []
    with factory() as db:
        run_row = db.scalar(
            select(IngestionRun).where(
                IngestionRun.request_key == "margin_ratio:twse:2024Q1"
            )
        )
        assert run_row.status == "failed"
        assert db.get(RawPayload, run_row.metadata_json["raw_payload_id"]) is not None


def test_failed_requests_in_a_row_stop_the_run(factory):
    fetch = Fetcher({})
    result = run(factory, fetch, first=date(2023, 1, 1))
    assert len(fetch.calls) == mr.ABORT_AFTER_FAILURES
    assert result["stopped"] == "5 failed requests in a row"


def test_max_requests_stops_and_the_next_run_goes_on(factory):
    fetch = Fetcher(ANSWERS)
    result = run(factory, fetch, max_requests=1)
    assert len(fetch.calls) == 1 and result["status"] == "partial"
    assert result["stopped"] == "--max-requests 1 reached"
    fetch = Fetcher(ANSWERS)
    run(factory, fetch)
    assert [quarter_of(url)[0] for url in fetch.calls] == ["20240401", "20240701"]


def test_a_dry_run_only_counts_the_requests(factory):
    run(factory, Fetcher(ANSWERS), last=date(2024, 1, 1), now=NEXT_QUARTER)
    fetch = Fetcher({})
    result = run(factory, fetch, now=NEXT_QUARTER, dry_run=True, feeds=None)
    assert fetch.calls == []
    assert result["status"] == "dry_run"
    assert result["twse"]["planned"] == ["2024Q2", "2024Q3", "2024Q4"]
    assert result["planned_requests"] == 3
    assert result["tpex"] == {"requests": 0, "lists": [None, None]}
    assert len(rows(factory)) == 3


def test_a_request_in_the_quiet_hours_waits(factory):
    slept = []
    night = datetime(2024, 7, 3, 13, 30, tzinfo=timezone.utc)  # Taipei 21:30
    fetch = Fetcher(ANSWERS)
    with factory() as db:
        mr.backfill(
            db,
            date(2024, 7, 1),
            feeds=["twse"],
            fetch=fetch,
            now=lambda: MORNING if slept else night,
            sleep=slept.append,
        )
    # Waited until 23:30 before the request.
    assert slept == [2 * 3600.0] and len(fetch.calls) == 1


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({"first": date(2010, 10, 1)}, "2011Q1"),
        ({"first": date(2024, 4, 1), "last": date(2024, 1, 1)}, "before"),
        ({"max_requests": 0}, "below 1"),
        ({"feeds": ["tdcc"]}, "unknown"),
    ],
)
def test_arguments_that_ask_for_nothing_are_refused(factory, kwargs, message):
    with factory() as db:
        with pytest.raises(mr.Refused, match=message):
            mr.backfill(
                db,
                kwargs.pop("first", None),
                kwargs.pop("last", None),
                fetch=Fetcher({}),
                now=lambda: MORNING,
                **kwargs,
            )


def test_the_tables_must_exist(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    with sessionmaker(bind=engine)() as db:
        with pytest.raises(ValueError, match="margin_ratio_adjustments"):
            mr.backfill(db, fetch=Fetcher({}), now=lambda: MORNING)
    engine.dispose()


def test_quarters():
    assert mr.parse_quarter("2011q1") == date(2011, 1, 1)
    assert mr.quarter_end(date(2024, 10, 1)) == date(2024, 12, 31)
    assert mr.quarter_label(date(2024, 7, 1)) == "2024Q3"
    with pytest.raises(mr.Refused):
        mr.parse_quarter("2011-01")
    assert mr.request_url(date(2016, 1, 1), date(2026, 12, 8)) == (
        "https://www.twse.com.tw/rwd/zh/marginTrading/BFIB9U?startDate=20160101"
        "&endDate=20160331&sortType=ALL&stockNo=&selectType=%E5%85%A8%E9%83%A8"
        "&response=json"
    )


# --- TPEx -----------------------------------------------------------------------------------


def add_lists(factory, notes_by_day):
    with factory() as db:
        for day, members in notes_by_day:
            raw = RawPayload(
                source="tpex",
                endpoint="https://example.invalid/margin/balance",
                payload_path="/nonexistent.json",
                sha256=f"tpex{day}",
                data_as_of=day.isoformat(),
                collected_at=datetime(day.year, day.month, day.day, 14),
            )
            db.add(raw)
            db.flush()
            db.add(
                MarginList(
                    exchange="TPEx",
                    trading_date=day,
                    source="tpex_margin_balance",
                    endpoint=raw.endpoint,
                    data_as_of=day.isoformat(),
                    collected_at=raw.collected_at,
                    raw_payload_id=raw.id,
                    member_count=len(members),
                    members_json=members,
                )
            )
        db.commit()


D1, D2, D3, D4, D5 = (date(2016, 3, day) for day in (1, 2, 3, 4, 7))
LISTS = [
    (date(2007, 5, 31), {"5555": "0"}),  # before 2007-06-01: no information
    (date(2009, 3, 2), {"5555": "$     C", "6666": "OX"}),
    (date(2009, 3, 3), {"5555": "$OX   C", "6666": "C"}),
    (date(2009, 3, 4), {"5555": "", "6666": ""}),
    (D1, {"5555": "11     C", "7777": "52   A    51"}),
    (D2, {"5555": "11OX   C", "7777": "52   A    51"}),
    (D3, {"5555": "62OX   CD", "7777": ""}),
    (D4, {"5555": "62OX   CD"}),
    (D5, {"5555": "62OX   CD"}),
]


def test_tpex_runs_from_the_notes(factory):
    add_lists(factory, LISTS)
    with factory() as db:
        result = mr.backfill(db, feeds=["tpex"], now=lambda: MORNING)
    tpex = result["tpex"]
    assert result["requests"] == tpex["requests"] == 0
    assert tpex["lists"] == ["2007-05-31", "2016-03-07"]
    assert (tpex["runs"], tpex["inserted"], tpex["unreadable"]) == (5, 5, 2)
    assert tpex["unreadable_notes"] == {"C": 1, "52   A    51": 1}
    assert tpex["unmatched_codes"] == ["6666", "7777"]
    got = {
        (row.symbol, row.detail_json["first_list_date"]): row
        for row in rows(factory, "tpex_margin_note")
    }
    # $ on 03-02 and 03-03 (the flags do not split it): from the next list
    # date to the list date after the first one without it.
    dollar = got[("5555", "2009-03-02")]
    assert (dollar.start_date, dollar.resume_date) == (date(2009, 3, 3), D1)
    assert (dollar.financing_cut, dollar.short_margin_raise) == (None, None)
    assert dollar.readable and dollar.reasons_json == ["成交量過度異常"]
    assert dollar.raw_payload_id is not None and dollar.data_as_of == date(2009, 3, 4)
    one = got[("5555", "2016-03-01")]
    assert (one.start_date, one.resume_date) == (D2, D4)
    assert (one.financing_cut, one.short_margin_raise) == (1, 1)
    # Still on at the last list: no resumption, the data date is that list.
    six = got[("5555", "2016-03-03")]
    assert (six.start_date, six.resume_date) == (D4, None)
    assert (six.financing_cut, six.short_margin_raise) == (6, 2)
    assert six.reasons_json == ["成交量過度異常", "監視第二次處置"]
    assert six.data_as_of == D5
    unknown = got[("7777", "2016-03-01")]
    assert not unknown.readable and unknown.detail_json["note"] == "52   A    51"
    assert (unknown.start_date, unknown.resume_date) == (D2, D4)
    letter = got[("6666", "2009-03-03")]
    assert not letter.readable and letter.instrument_id is None
    with factory() as db:
        five = db.scalar(
            select(Instrument.id).where(
                Instrument.exchange == "TPEx", Instrument.symbol == "5555"
            )
        )
    assert dollar.instrument_id == five


def test_tpex_rerun_writes_nothing_and_new_lists_extend_a_run(factory):
    add_lists(factory, LISTS)
    with factory() as db:
        mr.backfill(db, feeds=["tpex"], now=lambda: MORNING)
    with factory() as db:
        again = mr.backfill(db, feeds=["tpex"], now=lambda: MORNING)["tpex"]
    assert (again["inserted"], again["updated"], again["removed"]) == (0, 0, 0)
    assert again["unchanged"] == 5
    add_lists(factory, [(date(2016, 3, 8), {"5555": ""})])
    with factory() as db:
        later = mr.backfill(db, feeds=["tpex"], now=lambda: MORNING)["tpex"]
    assert (later["inserted"], later["updated"]) == (0, 1)
    six = [
        row
        for row in rows(factory, "tpex_margin_note")
        if row.detail_json["first_list_date"] == "2016-03-03"
    ][0]
    # The list of 03-08 has no note: in effect up to 03-08, the next list
    # (not stored yet) resumes it.
    assert six.detail_json["ended_list_date"] == "2016-03-08"
    assert six.resume_date is None and six.data_as_of == date(2016, 3, 8)


# --- the command ----------------------------------------------------------------------------


def test_the_command_refuses_a_database_without_the_research_marker(
    tmp_path, monkeypatch, capsys
):
    from worker import cli

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr("sys.argv", ["worker.cli", "margin-ratio", "backfill"])
    monkeypatch.setattr(
        cli,
        "run_margin_ratio_backfill",
        lambda *a, **k: pytest.fail("ran without the marker"),
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "refused" and "research-db.json" in out["error"]


def test_the_runner_refuses_a_production_database_too(tmp_path, monkeypatch):
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr(
        mr.sources, "fetch_json", lambda *a, **k: pytest.fail("sent a request")
    )
    result = mr.run_margin_ratio_backfill(db_path=tmp_path / "stock.db")
    assert result["status"] == "refused"
    assert not inspect(create_engine(f"sqlite:///{tmp_path / 'stock.db'}")).has_table(
        "margin_ratio_adjustments"
    )


def test_the_runner_holds_the_host_floor_and_restores_it(tmp_path, monkeypatch):
    from worker import quarterly_xbrl

    (tmp_path / "stock.db").write_bytes(b"")
    (tmp_path / quarterly_xbrl.MARKER_NAME).write_text(
        json.dumps({"purpose": quarterly_xbrl.MARKER_PURPOSE}), encoding="utf-8"
    )
    seen = []

    def backfill(db, first, last, **kwargs):
        seen.append((sources._minimum_host_interval, first, last, kwargs))
        return {"status": "success"}

    monkeypatch.setattr(mr, "backfill", backfill)
    previous = sources.set_minimum_host_interval(1.0)
    try:
        result = mr.run_margin_ratio_backfill(
            "2016Q1", "2016Q4", db_path=tmp_path / "stock.db"
        )
        assert result == {"status": "success"}
        assert seen[0][:3] == (3.5, date(2016, 1, 1), date(2016, 10, 1))
        assert sources._minimum_host_interval == 1.0
        bad = mr.run_margin_ratio_backfill("2016", db_path=tmp_path / "stock.db")
        assert bad["status"] == "refused"
    finally:
        sources.set_minimum_host_interval(previous)


def test_the_command_holds_maintenance_but_not_for_a_dry_run():
    from worker import cli

    args = argparse.Namespace(
        command="margin-ratio", margin_ratio_command="backfill", dry_run=False
    )
    assert cli.maintenance_guarded(args) == "margin-ratio backfill"
    assert cli.backfill_command(args) == "margin-ratio backfill"
    args.dry_run = True
    assert cli.maintenance_guarded(args) is None


def test_the_command_passes_its_arguments(monkeypatch, capsys):
    from worker import cli

    seen = {}

    def runner(first, last, **kwargs):
        seen.update(first=first, last=last, **kwargs)
        return {"status": "partial"}

    monkeypatch.setattr(cli, "research_command_refusal", lambda _args: None)
    monkeypatch.setattr(cli, "run_margin_ratio_backfill", runner)
    monkeypatch.setattr(cli, "maintenance_guarded", lambda _args: None)
    monkeypatch.setattr(
        "sys.argv",
        [
            "worker.cli",
            "margin-ratio",
            "backfill",
            "--from",
            "2011Q1",
            "--to",
            "2026Q4",
            "--feed",
            "twse",
            "--reapply",
            "--max-requests",
            "30",
        ],
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    assert (seen["first"], seen["last"], seen["feeds"]) == (
        "2011Q1",
        "2026Q4",
        ["twse"],
    )
    assert seen["reapply"] is True and seen["max_requests"] == 30
    assert seen["dry_run"] is False


def test_a_dry_run_exits_0(monkeypatch, capsys):
    from worker import cli

    monkeypatch.setattr(cli, "research_command_refusal", lambda _args: None)
    monkeypatch.setattr(
        cli, "run_margin_ratio_backfill", lambda *a, **k: {"status": "dry_run"}
    )
    monkeypatch.setattr(
        "sys.argv", ["worker.cli", "margin-ratio", "backfill", "--dry-run"]
    )
    cli.main()
    assert json.loads(capsys.readouterr().out)["status"] == "dry_run"


# --- the migration --------------------------------------------------------------------------

REVISION = "0065_margin_ratio_adjustments"


def test_the_migration_adds_an_empty_table_and_goes_down_again(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command
    from alembic.config import Config

    from app import migrations
    from app.migration_revisions import REVISIONS

    previous = REVISIONS[REVISIONS.index(REVISION) - 1]
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    table = "margin_ratio_adjustments"
    try:
        command.upgrade(config, REVISION)
        assert table in inspect(engine).get_table_names()
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar()
                == 0
            )
        unique = inspect(engine).get_unique_constraints(table)
        assert [item["column_names"] for item in unique] == [["source", "entry_key"]]
        model = {column.name for column in MarginRatioAdjustment.__table__.columns}
        assert {item["name"] for item in inspect(engine).get_columns(table)} == model
        command.downgrade(config, previous)
        assert table not in inspect(engine).get_table_names()
        command.upgrade(config, REVISION)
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
            for item in inspect(engine).get_columns("margin_ratio_adjustments")
        }
        assert {"financing_cut", "short_margin_raise", "entry_key"} <= columns
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql(
                    f"SELECT count(*) FROM schema_migrations WHERE version='{REVISION}'"
                ).scalar()
                == 1
            )
    finally:
        engine.dispose()
