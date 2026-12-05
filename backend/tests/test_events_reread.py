"""The research DB's material information of delisted and transferred companies (#1277).

Small ``t05st02`` answers in the shape of the stored raw (the helpers of
``test_board_decisions``); the codes are the cases of #1274 report 7431611315:
2448 晶電 (delisted, ``pub``), 4966 (OTC to TWSE), 3598 奕力 (delisted, still
``sii``), 4415 (code reuse).
"""

from __future__ import annotations

import argparse
import json
from datetime import date, datetime, timedelta

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker
from test_board_decisions import EMPTY, add_instrument, answer, item, store

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import Event, IngestionRun, Instrument, NewsItem, RawPayload
from app.raw_paths import STORED_RAW_DIR_ENV
from worker import events_reread as er
from worker import pipeline
from worker.mops_events import EVENT_SOURCE, MOPS_EVENT_LIST_ENDPOINT, parse_event_list
from worker.t05st02_raw import Reuse

MAR_15 = date(2018, 3, 15)
TRANSFER_DAY = date(2015, 7, 1)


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


def run(factory, start, end, **kwargs):
    kwargs.setdefault("reuse", ())
    with factory() as db:
        return er.reread(db, start, end, **kwargs)


def events(factory):
    """(exchange, symbol, date, title) -> (發言時間, marketKind, reread, raw id)."""

    with factory() as db:
        return {
            (inst.exchange, inst.symbol, row.event_date, row.title): (
                row.details_json.get("發言時間"),
                row.details_json.get("marketKind"),
                row.details_json.get("reread"),
                row.raw_payload_id,
            )
            for row, inst in db.execute(
                select(Event, Instrument).join(
                    Instrument, Instrument.id == Event.instrument_id
                )
            )
        }


def collect_writes(db, payload, day, raw_id):
    """What the collect wrote of DAY's list: sii／otc rows to the listed codes."""

    instruments = {
        (inst.exchange, inst.symbol): inst
        for inst in db.scalars(select(Instrument).where(Instrument.status == "active"))
    }
    for record in parse_event_list(payload, day):
        pipeline._write_event(db, record, instruments, raw_id)
    db.flush()


# --- AC-1: the cases ------------------------------------------------------------


def test_a_pub_row_goes_to_the_delisted_instrument(factory, raw_root):
    with factory() as db:
        old = add_instrument(
            db, "TWSE", "2448", [date(2010, 1, 4), date(2020, 12, 23)], "delisted"
        )
        raw, _ = store(
            db,
            raw_root,
            answer(
                item(MAR_15, "17:30:00", "2448", "公告本公司取得機器設備", "pub"),
                item(
                    MAR_15, "18:00:00", "2448", "公告本公司董事會決議股利分派", "pub", 2
                ),
            ),
            MAR_15,
        )
        db.commit()
    result = run(factory, MAR_15, MAR_15)
    assert result["status"] == "success", result
    assert result["requests"] == 0
    assert result["inserted"] == 2
    assert result["by_reason"] == {"pub": 2, "other_board": 0, "same_board": 0}
    assert result["by_reason_status"] == {"pub/delisted": 2}
    assert result["instruments_by_reason"]["pub"] == 1
    assert result["by_year"]["2018"]["pub"] == {"rows": 2, "instruments": 1}
    assert events(factory) == {
        ("TWSE", "2448", MAR_15, "公告本公司取得機器設備"): (
            "17:30:00",
            "pub",
            er.RULE_VERSION,
            raw.id,
        ),
        ("TWSE", "2448", MAR_15, "公告本公司董事會決議股利分派"): (
            "18:00:00",
            "pub",
            er.RULE_VERSION,
            raw.id,
        ),
    }
    with factory() as db:
        row = db.scalars(select(Event)).first()
        assert row.instrument_id == old
        assert row.event_type == "material_information"
        assert row.source == EVENT_SOURCE
        assert row.endpoint == MOPS_EVENT_LIST_ENDPOINT
        assert row.description is None
        assert row.details_json["公司名稱"] == "公司"
        assert row.details_json["發言日期"] == "107/03/15"
        assert row.details_json["query_date"] == "2018-03-15"
        # The news projection and the coverage are not part of the reread.
        assert db.scalar(select(func.count()).select_from(NewsItem)) == 0


def test_a_row_before_a_transfer_goes_to_the_old_board_too(factory, raw_root):
    before = date(2015, 3, 20)
    listed = answer(item(before, "18:00:00", "4966", "公告本公司董事會決議股利分派"))
    with factory() as db:
        otc = add_instrument(
            db, "TPEx", "4966", [date(2012, 1, 2), date(2015, 6, 30)], "transferred"
        )
        sii = add_instrument(db, "TWSE", "4966", [TRANSFER_DAY, date(2024, 1, 2)])
        raw, _ = store(db, raw_root, listed, before)
        # The collect wrote it to the TWSE instrument (marketKind is today's).
        collect_writes(db, listed, before, raw.id)
        db.commit()
        kept = db.scalar(select(Event).where(Event.instrument_id == sii))
        kept_at = (kept.id, kept.collected_at, kept.details_json)
    result = run(factory, before, before)
    assert result["inserted"] == 1
    assert result["by_reason"]["other_board"] == 1
    assert result["by_reason_status"] == {"other_board/transferred": 1}
    assert result["inserted_with_twin"] == 1
    with factory() as db:
        rows = {row.instrument_id: row for row in db.scalars(select(Event))}
        assert set(rows) == {otc, sii}
        # The row on the new board's instrument is left as it is.
        assert (
            rows[sii].id,
            rows[sii].collected_at,
            rows[sii].details_json,
        ) == kept_at
        assert rows[otc].details_json["reread"] == er.RULE_VERSION


def test_a_listed_row_the_collect_did_not_write_goes_in(factory, raw_root):
    day = date(2014, 5, 13)
    listed = answer(
        item(day, "14:00:00", "3598", "公告本公司董事會通過財務報告", "sii"),
        item(day, "15:00:00", "2330", "公告本公司董事會通過財務報告", "sii", 2),
    )
    with factory() as db:
        add_instrument(
            db, "TWSE", "3598", [date(2011, 1, 11), date(2016, 5, 25)], "delisted"
        )
        tsmc = add_instrument(db, "TWSE", "2330", [date(2004, 2, 11), date(2024, 1, 2)])
        raw, _ = store(db, raw_root, listed, day)
        collect_writes(db, listed, day, raw.id)
        db.commit()
        before = db.scalar(select(Event).where(Event.instrument_id == tsmc))
        tsmc_row = (before.id, before.collected_at)
    result = run(factory, day, day)
    assert result["inserted"] == 1 and result["present"] == 1
    assert result["by_reason"] == {"pub": 0, "other_board": 0, "same_board": 1}
    assert result["by_reason_status"] == {"same_board/delisted": 1}
    found = events(factory)
    assert (
        found[("TWSE", "3598", day, "公告本公司董事會通過財務報告")][2]
        == er.RULE_VERSION
    )
    # The collect's row is not touched.
    assert found[("TWSE", "2330", day, "公告本公司董事會通過財務報告")][2] is None
    with factory() as db:
        row = db.scalar(select(Event).where(Event.instrument_id == tsmc))
        assert (row.id, row.collected_at) == tsmc_row


def test_the_old_range_of_a_reused_code_is_not_written(factory, raw_root):
    old_day, new_day = date(2008, 3, 14), date(2016, 3, 14)
    with factory() as db:
        add_instrument(db, "TWSE", "4415", [date(2004, 2, 11), date(2024, 1, 2)])
        store(
            db,
            raw_root,
            answer(item(old_day, "18:00:00", "4415", "公告本公司重大訊息", "pub")),
            old_day,
        )
        store(
            db,
            raw_root,
            answer(item(new_day, "18:00:00", "4415", "公告本公司重大訊息")),
            new_day,
        )
        db.commit()
    reuse = (Reuse("TWSE", "4415", None, date(2015, 3, 1), date(2008, 12, 31)),)
    result = run(factory, old_day, new_day, reuse=reuse)
    assert result["code_reuse"] == 1
    assert result["inserted"] == 1
    assert set(events(factory)) == {("TWSE", "4415", new_day, "公告本公司重大訊息")}


def test_rotc_and_unmatched_rows_are_only_counted(factory, raw_root):
    with factory() as db:
        add_instrument(db, "TPEx", "6123", [date(2019, 1, 2), date(2024, 1, 2)])
        store(
            db,
            raw_root,
            answer(
                item(MAR_15, "10:00:00", "6999", "興櫃公司公告", "rotc"),
                item(MAR_15, "11:00:00", "7777", "公開發行公司公告", "pub", 2),
                # The code is there, the date is before its bars.
                item(MAR_15, "12:00:00", "6123", "上櫃前的公告", "pub", 3),
            ),
            MAR_15,
        )
        db.commit()
    result = run(factory, MAR_15, MAR_15)
    assert result["status"] == "success"
    assert (result["rotc"], result["unmatched"], result["inserted"]) == (1, 2, 0)
    assert events(factory) == {}


def test_an_evening_row_in_two_lists_is_one_event(factory, raw_root):
    evening, next_day = date(2018, 3, 14), MAR_15
    row = item(evening, "19:00:00", "2448", "公告本公司重大訊息", "pub")
    with factory() as db:
        add_instrument(
            db, "TWSE", "2448", [date(2010, 1, 4), date(2020, 12, 23)], "delisted"
        )
        store(db, raw_root, answer(row), evening)
        store(db, raw_root, answer(row), next_day)
        db.commit()
    result = run(factory, evening, next_day)
    assert (result["inserted"], result["present"], result["repeated"]) == (1, 0, 1)
    assert len(events(factory)) == 1


def test_two_announcements_with_one_subject_are_two_events(factory, raw_root):
    with factory() as db:
        add_instrument(
            db, "TWSE", "2448", [date(2010, 1, 4), date(2020, 12, 23)], "delisted"
        )
        store(
            db,
            raw_root,
            answer(
                item(MAR_15, "09:00:00", "2448", "公告本公司重大訊息", "pub"),
                item(MAR_15, "16:00:00", "2448", "公告本公司重大訊息", "pub", 2),
            ),
            MAR_15,
        )
        db.commit()
    assert run(factory, MAR_15, MAR_15)["inserted"] == 2
    assert set(events(factory)) == {
        ("TWSE", "2448", MAR_15, "公告本公司重大訊息"),
        ("TWSE", "2448", MAR_15, "公告本公司重大訊息（發言時間 16:00:00）"),
    }


def test_a_rerun_keeps_the_rows(factory, raw_root):
    with factory() as db:
        add_instrument(
            db, "TWSE", "2448", [date(2010, 1, 4), date(2020, 12, 23)], "delisted"
        )
        store(
            db,
            raw_root,
            answer(item(MAR_15, "17:30:00", "2448", "公告本公司重大訊息", "pub")),
            MAR_15,
        )
        store(db, raw_root, EMPTY, date(2018, 3, 16))
        db.commit()
    first = run(factory, MAR_15, date(2018, 3, 16))
    assert (first["inserted"], first["empty_days"]) == (1, 1)
    snapshot = events(factory)
    again = run(factory, MAR_15, date(2018, 3, 16))
    assert (again["done_before"], again["inserted"]) == (2, 0)
    reapplied = run(factory, MAR_15, date(2018, 3, 16), reapply=True)
    assert (reapplied["inserted"], reapplied["present"]) == (0, 1)
    assert events(factory) == snapshot
    with factory() as db:
        runs = db.scalars(
            select(IngestionRun).where(IngestionRun.run_type == er.RUN_TYPE)
        ).all()
        assert sorted(run.request_key for run in runs) == [
            "events_reread:2018-03-15",
            "events_reread:2018-03-16",
        ]
        assert all(run.status == "success" for run in runs)


def test_a_capture_that_cannot_be_trusted_fails_its_date(factory, raw_root):
    with factory() as db:
        add_instrument(
            db, "TWSE", "2448", [date(2010, 1, 4), date(2020, 12, 23)], "delisted"
        )
        store(
            db,
            raw_root,
            answer(
                item(MAR_15, "17:30:00", "2448", "公告本公司重大訊息", "pub"),
                item(date(2018, 3, 1), "17:30:00", "2448", "日期不對", "pub", 2),
            ),
            MAR_15,
        )
        db.commit()
    result = run(factory, MAR_15, MAR_15)
    assert result["status"] == "partial"
    assert result["failed"] == 1 and result["inserted"] == 0
    assert events(factory) == {}


def test_a_capture_only_in_the_fallback_is_read_there(factory, raw_root, tmp_path):
    prod = tmp_path / "prod" / "raw"
    with factory() as db:
        add_instrument(
            db, "TWSE", "2448", [date(2010, 1, 4), date(2020, 12, 23)], "delisted"
        )
        raw, file = store(
            db,
            raw_root,
            answer(item(MAR_15, "17:30:00", "2448", "公告本公司重大訊息", "pub")),
            MAR_15,
        )
        target = prod / file.relative_to(raw_root)
        target.parent.mkdir(parents=True)
        file.rename(target)
        db.commit()
    result = run(factory, MAR_15, MAR_15, fallback_raw_dir=str(prod))
    assert result["captures_read"] == {"volume": 0, "fallback": 1}
    assert result["inserted"] == 1


def test_the_dates_must_be_in_order(factory):
    with factory() as db:
        with pytest.raises(ValueError, match="before"):
            er.reread(db, MAR_15, date(2018, 3, 1), reuse=())


# --- the command: refused off the research DB ----------------------------------------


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
            "events",
            "reread",
            "--start-date",
            "2018-03-15",
            "--end-date",
            "2018-03-15",
        ],
    )
    monkeypatch.setattr(
        cli, "run_events_reread", lambda *a, **k: pytest.fail("ran without the marker")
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


def test_the_runner_refuses_too(tmp_path):
    (tmp_path / "stock.db").write_bytes(b"")
    result = er.run_events_reread(
        "2018-03-15", "2018-03-15", db_path=tmp_path / "stock.db"
    )
    assert result["status"] == "refused"


def test_the_command_holds_maintenance_and_sends_no_request():
    from worker import cli

    args = argparse.Namespace(command="events", events_command="reread")
    assert cli.maintenance_guarded(args) == "events reread"
    assert cli.backfill_command(args) is None
    # events backfill (the production command) is not a research command.
    backfill = argparse.Namespace(command="events", events_command="backfill")
    assert cli.research_command_refusal(backfill) is None


def test_the_daily_list_still_drops_pub_rows():
    """The production parse is unchanged (#1274 decision 7431656546 3)."""

    records = parse_event_list(
        answer(
            item(MAR_15, "17:30:00", "2448", "公告本公司重大訊息", "pub"),
            item(MAR_15, "17:31:00", "2330", "公告本公司重大訊息", "sii", 2),
        ),
        MAR_15,
    )
    assert [(r.exchange, r.symbol) for r in records] == [("TWSE", "2330")]


def test_raw_payload_rows_are_not_added(factory, raw_root):
    with factory() as db:
        add_instrument(
            db, "TWSE", "2448", [date(2010, 1, 4), date(2020, 12, 23)], "delisted"
        )
        store(
            db,
            raw_root,
            answer(item(MAR_15, "17:30:00", "2448", "公告本公司重大訊息", "pub")),
            MAR_15,
            collected=datetime(2026, 11, 15),
        )
        db.commit()
    run(factory, MAR_15, MAR_15)
    with factory() as db:
        assert db.scalar(select(func.count()).select_from(RawPayload)) == 1


# --- review 7435203138 -----------------------------------------------------------------


def test_an_evening_row_left_out_is_counted_once(factory, raw_root):
    """An evening announcement is in its day's list and the next day's: a row
    not written counts once, as a written one does."""

    evening, next_day = date(2018, 3, 14), MAR_15
    rows = (
        item(evening, "19:00:00", "6999", "興櫃公司公告", "rotc"),
        item(evening, "19:01:00", "7777", "公開發行公司公告", "pub", 2),
    )
    with factory() as db:
        store(db, raw_root, answer(*rows), evening)
        store(db, raw_root, answer(*rows), next_day)
        db.commit()
    result = run(factory, evening, next_day)
    assert (result["rotc"], result["unmatched"]) == (1, 1)
    assert result["repeated"] == 2
    assert result["list_rows"] == 4


def test_a_date_days_before_the_first_bar_is_not_matched(factory, raw_root):
    """No slack: three days before the first bar is outside the bars."""

    with factory() as db:
        add_instrument(
            db, "TPEx", "6123", [MAR_15 + timedelta(days=3), date(2024, 1, 2)]
        )
        store(
            db,
            raw_root,
            answer(item(MAR_15, "12:00:00", "6123", "上櫃前的公告", "pub")),
            MAR_15,
        )
        db.commit()
    result = run(factory, MAR_15, MAR_15)
    assert (result["unmatched"], result["inserted"]) == (1, 0)


def test_a_rotc_row_with_an_instrument_is_counted_apart(factory, raw_root):
    """A company that went from listed to emerging: its listed years' rows are
    ``rotc`` today; not written, counted as ``rotc_matched``."""

    with factory() as db:
        add_instrument(
            db, "TPEx", "5555", [date(2010, 1, 4), date(2020, 12, 23)], "delisted"
        )
        store(
            db,
            raw_root,
            answer(item(MAR_15, "12:00:00", "5555", "公告本公司重大訊息", "rotc")),
            MAR_15,
        )
        db.commit()
    result = run(factory, MAR_15, MAR_15)
    assert (result["rotc"], result["rotc_matched"], result["inserted"]) == (1, 1, 0)
    assert events(factory) == {}
