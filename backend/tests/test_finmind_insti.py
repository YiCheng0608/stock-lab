"""TPEx institutional net buys from FinMind into the research DB (Issue #1755).

The answers have the shape of the ones sampled for #1755 (2026-12-23); the codes
and numbers are made up and the expected values are worked out by hand.
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

from app.models import (
    Base,
    ChipSnapshot,
    FinmindInstitutionalDaily,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
)
from worker import cli, finmind_insti as fi, sources
from worker.sources import OfficialDataError

ROOT = Path(__file__).resolve().parents[2]
D1, D2, D3 = date(2014, 11, 26), date(2014, 11, 27), date(2014, 11, 28)
OFFICIAL_DAY = date(2014, 12, 1)
NOON = datetime(2026, 12, 23, 5, 0, tzinfo=timezone.utc)  # 13:00 Taipei


def row(day, name, buy, sell, symbol="9901"):
    return {
        "date": day.isoformat(),
        "stock_id": symbol,
        "name": name,
        "buy": buy,
        "sell": sell,
    }


def _evidence_lib():
    path = ROOT / "tools" / "research" / "evidence_lib.py"
    spec = importlib.util.spec_from_file_location("evidence_lib", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["evidence_lib"] = module
    spec.loader.exec_module(module)
    return module


def answer(*rows):
    return {"msg": "success", "status": 200, "data": list(rows)}


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "store")
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with sessionmaker(engine)() as session:
        yield session


def stock(db, symbol="9901", *, days=(D1, D2, D3, OFFICIAL_DAY), volume=10_000, **kw):
    item = Instrument(
        exchange=kw.pop("exchange", "TPEx"), symbol=symbol, name=symbol, **kw
    )
    db.add(item)
    db.flush()
    for day in days:
        db.add(
            MarketBar(
                instrument_id=item.id,
                trading_date=day,
                close=10,
                adj_close=10,
                volume=volume,
            )
        )
    db.commit()
    return item.id


def store(directory, **answers):
    (directory / "raw").mkdir(exist_ok=True)
    symbols = [key.lstrip("_") for key in answers]
    (directory / "targets.json").write_text(json.dumps({"symbols": symbols}))
    for symbol, payload in zip(symbols, answers.values()):
        (directory / "raw" / f"{symbol}.json").write_text(
            json.dumps(
                {
                    "endpoint": fi.request_url(symbol),
                    "collected_at": NOON.isoformat(),
                    "payload": payload,
                }
            )
        )


def written(db, instrument_id):
    return {
        item.trading_date: (
            item.foreign_net_shares,
            item.trust_net_shares,
            item.dealer_net_shares,
        )
        for item in db.scalars(
            select(FinmindInstitutionalDaily).where(
                FinmindInstitutionalDaily.instrument_id == instrument_id
            )
        )
    }


FULL = answer(
    row(D1, "Foreign_Investor", 5_000, 2_000),
    row(D1, "Investment_Trust", 0, 1_000),
    row(D1, "Dealer", 0, 0),
    # D2: no row at all.  D3: the foreign row only.
    row(D3, "Foreign_Investor", 100, 400),
)


def test_parse_nets_each_group_and_keeps_an_absent_group_empty():
    flows = fi.parse(FULL, "9901")
    assert flows[D1] == fi.Flow(3_000, -1_000, 0, 5_000)
    assert flows[D3] == fi.Flow(-300, None, None, 400)
    assert D2 not in flows
    assert fi.parse(answer(), "9901") == {}


def test_parse_adds_the_foreign_dealers_and_the_dealer_parts():
    flows = fi.parse(
        answer(
            row(D1, "Foreign_Investor", 10, 0),
            row(D1, "Foreign_Dealer_Self", 5, 1),
            row(D1, "Dealer_self", 7, 0),
            row(D1, "Dealer_Hedging", 0, 9),
        ),
        "9901",
    )
    assert flows[D1] == fi.Flow(14, None, -2, 10)


@pytest.mark.parametrize(
    "payload",
    [
        {"status": 402, "msg": "limit"},
        {"status": 200, "data": None},
        answer(row(D1, "Foreign_Investor", 1, 0, symbol="9902")),
        answer(row(D1, "Somebody", 1, 0)),
        answer(row(OFFICIAL_DAY, "Dealer", 1, 0)),
        answer(row(D1, "Dealer", 1, 0), row(D1, "Dealer", 1, 0)),
        answer(row(D1, "Dealer", 1, 0), row(D1, "Dealer_self", 1, 0)),
        answer(row(D1, "Dealer", None, 0)),
        answer(row(D1, "Dealer", 1.5, 0)),
        answer(row(D1, "Dealer", -1, 0)),
        answer(row(D1, "Dealer", float("nan"), 0)),
        answer(row(D1, "Dealer", 0, float("inf"))),
    ],
)
def test_parse_refuses_what_it_does_not_know(payload):
    with pytest.raises(OfficialDataError):
        fi.parse(payload, "9901")


def test_apply_writes_the_days_finmind_has_and_reruns_to_zero(db, tmp_path):
    iid = stock(db)
    store(tmp_path, _9901=FULL)

    out = fi.apply(db, tmp_path)
    assert out["changed"] == 2
    assert out["years"] == {
        2014: {
            "bar_days": 3,
            "changed": 2,
            "no_row_days": 1,
            "rows": 2,
            "stocks": 1,
        }
    }
    assert out["sessions_without_any_row"] == [D2.isoformat()]
    # D2 has a bar and no FinMind row: no row, never 0.
    assert written(db, iid) == {D1: (3_000, -1_000, 0), D3: (-300, None, None)}
    raw = db.scalars(select(RawPayload)).one()
    assert raw.source == "finmind" and raw.collected_at == NOON.replace(tzinfo=None)
    for row_ in db.scalars(select(FinmindInstitutionalDaily)):
        assert row_.source == "finmind" and row_.raw_payload_id == raw.id
        assert row_.available_date == row_.trading_date
        assert row_.collected_at == raw.collected_at

    again = fi.apply(db, tmp_path)
    assert again["changed"] == 0 and again["total"]["unchanged"] == 2
    assert len(db.scalars(select(IngestionRun)).all()) == 1

    # A later answer with another value corrects the row in place.
    store(tmp_path, _9901=answer(row(D3, "Foreign_Investor", 100, 300)))
    assert fi.apply(db, tmp_path)["changed"] == 1
    assert written(db, iid)[D3] == (-200, None, None)


def test_apply_leaves_the_official_period_alone(db, tmp_path, monkeypatch):
    iid = stock(db)
    store(tmp_path, _9901=answer(row(D3, "Dealer", 5, 0)))
    # Even if an answer went past the last day, 2014-12-01 is not written.
    real = fi.parse

    def with_official_day(payload, symbol):
        return real(payload, symbol) | {OFFICIAL_DAY: fi.Flow(1, 1, 1, 1)}

    monkeypatch.setattr(fi, "parse", with_official_day)
    out = fi.apply(db, tmp_path)
    assert out["changed"] == 1 and out["total"]["no_bar_days"] == 1
    assert written(db, iid) == {D3: (None, None, 5)}


def test_apply_changes_nothing_a_reader_of_chip_snapshots_sees(tmp_path, monkeypatch):
    """Every chip row, and what the research panel reads, is the same after."""

    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "store")
    path = tmp_path / "research.db"
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    lib = _evidence_lib()
    with sessionmaker(engine)() as db:
        iid = stock(db)
        db.add_all(
            [
                ChipSnapshot(instrument_id=iid, trading_date=D1, margin_balance=77),
                ChipSnapshot(
                    instrument_id=iid,
                    trading_date=OFFICIAL_DAY,
                    foreign_buy=9,
                    institutional_source="tpex_3insti",
                ),
            ]
        )
        db.commit()
        store(tmp_path, _9901=FULL)

        def seen():
            days = [D1, D2, D3, OFFICIAL_DAY]
            item = SimpleNamespace(
                dates=days, position={day: at for at, day in enumerate(days)}
            )
            con = lib.connect_read_only(path)
            try:
                rows = con.execute("select * from chip_snapshots order by id")
                lib._load_chips(con, {iid: item}, date(2007, 4, 1))
                return rows.fetchall(), repr(item.chips)
            finally:
                con.close()

        before = seen()
        assert fi.apply(db, tmp_path)["changed"] == 2
        assert seen() == before
        assert len(before[0]) == 2 and "9.0" in before[1]
    engine.dispose()


def test_apply_skips_days_without_a_tpex_bar_and_above_the_volume(db, tmp_path):
    # Moved to TWSE after D1: the same answer goes on with the TWSE days.
    iid = stock(db, days=(D1,))
    twse = stock(db, exchange="TWSE", days=(D3,))
    small = stock(db, "9902", volume=4_999, days=(D1, D3))
    store(
        tmp_path,
        _9901=FULL,
        _9902=answer(row(D1, "Foreign_Investor", 5_000, 0, symbol="9902")),
    )
    out = fi.apply(db, tmp_path)
    assert list(written(db, iid)) == [D1]
    assert not written(db, twse) and not written(db, small)
    assert out["total"]["no_bar_days"] == 1
    assert out["over_volume"] == [{"symbol": "9902", "date": D1.isoformat()}]
    # Of D3 there is only the row of 9901, by then on TWSE.
    assert out["sessions_without_any_row"] == [D3.isoformat()]
    # 9902 has only a day above the volume, nothing written: not a stock of 2014.
    assert out["years"][2014]["stocks"] == 1


def test_apply_dry_run_writes_nothing_and_missing_answers_refuse(db, tmp_path):
    iid = stock(db)
    store(tmp_path, _9901=FULL, _9903=answer())
    (tmp_path / "raw" / "9903.json").unlink()
    out = fi.apply(db, tmp_path, dry_run=True)
    assert out["changed"] == 2 and out["without_answer"] == 1
    assert not written(db, iid) and not (tmp_path / "store").exists()
    with pytest.raises(fi.Refused, match="1 stocks have no answer"):
        fi.apply(db, tmp_path)


def test_a_dry_run_may_come_before_init_db_and_a_write_may_not(db, tmp_path):
    stock(db)
    store(tmp_path, _9901=FULL)
    FinmindInstitutionalDaily.__table__.drop(db.get_bind())
    assert fi.apply(db, tmp_path, dry_run=True)["changed"] == 2
    with pytest.raises(fi.Refused, match="init-db"):
        fi.apply(db, tmp_path)


def test_apply_stopped_at_a_later_stock_goes_on_from_there(db, tmp_path):
    first = stock(db)
    other = answer(row(D1, "Dealer", 8, 3, symbol="9902"))
    store(tmp_path, _9901=FULL, _9902=other)
    with pytest.raises(fi.Refused, match="9902 is not an instrument"):
        fi.apply(db, tmp_path)
    db.rollback()
    assert len(written(db, first)) == 2

    second = stock(db, "9902")
    out = fi.apply(db, tmp_path)
    assert out["changed"] == 1 and out["total"]["unchanged"] == 2
    assert written(db, second) == {D1: (None, None, 5)}
    assert out["years"][2014]["stocks"] == 2


def test_apply_lists_a_stock_finmind_has_nothing_for(db, tmp_path):
    iid = stock(db)
    store(tmp_path, _9901=answer())
    out = fi.apply(db, tmp_path)
    assert out["empty_answers"] == ["9901"] and out["changed"] == 0
    assert out["total"]["no_row_days"] == 3 and not written(db, iid)


def test_plan_lists_tpex_stocks_with_a_bar_in_the_range(db, tmp_path):
    stock(db, "9902", status="delisted")
    stock(db, "9901")
    stock(db, "9903", days=(OFFICIAL_DAY,))
    stock(db, "9904", instrument_type="etf")
    stock(db, "9905", exchange="TWSE")
    stock(db, "9906", instrument_type="ipo")
    stock(db, "9907", instrument_type="ipo", days=(OFFICIAL_DAY,))
    out = fi.plan(db, tmp_path)
    assert json.loads((tmp_path / "targets.json").read_text()) == {
        "symbols": ["9901", "9902"]
    }
    assert out["by_status"] == {"active": 1, "delisted": 1}
    assert out["ipo_with_bars"] == 1
    assert "start_date=2007-04-23&end_date=2014-11-28" in out["example"]


@pytest.mark.parametrize(
    ("status", "body", "error", "message"),
    [
        (402, "{}", fi.RequestStopped, "HTTP 402"),
        (429, "{}", fi.RequestStopped, "HTTP 429"),
        (200, '{"status": 402, "msg": "limit"}', fi.RequestStopped, "402: limit"),
        (500, "{}", OfficialDataError, "HTTP 500"),
        (200, "<html>", OfficialDataError, "not JSON"),
    ],
)
def test_request_stops_at_a_limit_and_refuses_what_is_no_answer(
    monkeypatch, status, body, error, message
):
    import httpx

    asked = []

    def get(url, **kwargs):
        asked.append((url, kwargs))
        return httpx.Response(status, text=body)

    monkeypatch.setattr(httpx, "get", get)
    with pytest.raises(OfficialDataError, match=message) as caught:
        fi.request("https://example.test/")
    # Only a limit stops the run at once; one request, anonymous, no retry.
    assert type(caught.value) is error
    assert asked == [("https://example.test/", {"timeout": 60.0})]


def fetch(directory, get, **kw):
    waits = []
    out = fi.fetch(directory, get=get, now=lambda: NOON, sleep=waits.append, **kw)
    return out, waits


def targets(directory, *symbols):
    (directory / "targets.json").write_text(json.dumps({"symbols": symbols}))


def test_fetch_asks_once_a_stock_and_resumes(tmp_path):
    targets(tmp_path, "1", "2", "3")
    asked = []

    def get(url):
        asked.append(url)
        return answer()

    out, waits = fetch(tmp_path, get, max_requests=2)
    assert (out["requests"], out["left"], waits) == (2, 1, [14.5])
    out, _ = fetch(tmp_path, get)
    assert (out["requests"], out["left"], out["status"]) == (1, 0, "success")
    assert asked == [fi.request_url(s) for s in "123"]
    assert len((tmp_path / "requests.jsonl").read_text().splitlines()) == 3


def test_fetch_stops_at_a_refusal_and_after_three_failures(tmp_path):
    targets(tmp_path, "1", "2", "3", "4", "5")

    def refuse(_url):
        raise fi.RequestStopped("HTTP 402")

    out, _ = fetch(tmp_path, refuse)
    assert out["requests"] == 1 and "402" in out["stopped"]

    out, _ = fetch(tmp_path, lambda _url: "not an answer")
    assert out["requests"] == 3 and out["left"] == 5
    assert out["status"] == "partial" and not (tmp_path / "raw").exists()


@pytest.mark.parametrize(
    ("clock", "minutes"),
    [
        ("06:59", 0),
        ("07:00", 110),  # to 08:50
        ("08:50", 0),
        ("05:49", 0),
        ("05:50", 20),
        ("06:09", 1),
        ("06:10", 0),
        ("21:15", 135),  # to 23:30
        ("23:50", 20),  # past midnight
    ],
)
def test_the_quiet_minutes(clock, minutes):
    at = datetime.fromisoformat(f"2026-12-23T{clock}:00+08:00")
    assert fi.seconds_to_wait(at) == minutes * 60


def test_the_cli_guards_only_the_steps_that_open_the_db(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")

    def args(command, dry_run=False):
        return argparse.Namespace(
            command="finmind-insti", finmind_insti_command=command, dry_run=dry_run
        )

    assert cli.maintenance_guarded(args("apply")) == "finmind-insti apply"
    assert cli.maintenance_guarded(args("apply", dry_run=True)) is None
    assert cli.maintenance_guarded(args("fetch")) is None
    assert cli.research_command_refusal(args("fetch")) is None
    for command in ("plan", "apply"):
        assert "research-db.json" in cli.research_command_refusal(args(command))


REVISION = "0086_finmind_institutional"
TABLE = FinmindInstitutionalDaily.__tablename__


def _objects(engine):
    with engine.connect() as connection:
        return {
            (kind, name): sql
            for kind, name, sql in connection.exec_driver_sql(
                "SELECT type, name, sql FROM sqlite_schema"
                " WHERE tbl_name != 'alembic_version'"
            )
        }


def test_the_migration_adds_the_table_like_the_model_and_goes_down_again(tmp_path):
    from alembic import command
    from alembic.config import Config

    from app import migrations
    from app.migration_revisions import REVISIONS

    previous = REVISIONS[REVISIONS.index(REVISION) - 1]
    engine = create_engine(f"sqlite:///{tmp_path / 'm.db'}")
    models = create_engine("sqlite://")
    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    try:
        # 0001 makes every model's table: go down first, so 0086 makes this one.
        command.upgrade(config, REVISION)
        command.downgrade(config, previous)
        before = _objects(engine)
        assert TABLE not in {name for _kind, name in before}
        command.upgrade(config, REVISION)
        after = _objects(engine)
        assert {key: sql for key, sql in after.items() if key in before} == before
        assert {
            name for _kind, name in set(after) - set(before) if "autoindex" not in name
        } == {TABLE, f"ix_{TABLE}_trading_date"}
        Base.metadata.create_all(models)
        migrated, made = inspect(engine), inspect(models)
        for read in (
            "get_columns",
            "get_indexes",
            "get_unique_constraints",
            "get_foreign_keys",
        ):
            assert repr(getattr(migrated, read)(TABLE)) == repr(
                getattr(made, read)(TABLE)
            ), read
        command.downgrade(config, previous)
        assert _objects(engine) == before
    finally:
        engine.dispose()
        models.dispose()
