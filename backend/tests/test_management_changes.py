"""Management changes of the research DB, from material-information subjects (Issue #1324).

The subjects are made up in the shape of the research DB's ``events`` rows of
MOPS material information (``source=mops_material_information``,
``event_type=material_information``, ``details_json`` with 發言時間 as
``153655`` or ``15:36:55``).
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import Event, Instrument, ManagementChange
from worker import management_changes as mc

# --- the subject rules ------------------------------------------------------------


@pytest.mark.parametrize(
    "title, roles",
    [
        ("公告本公司總經理異動", ("總經理",)),
        ("公告本公司執行長辭任", ("執行長",)),
        ("本公司財務主管及會計主管異動", ("財務主管", "會計主管")),
        ("公告本公司財會主管變更", ("財會主管",)),
        ("公告本公司稽核主管異動", ("稽核主管",)),
        ("公告本公司研發主管異動", ("研發主管",)),
        ("公告本公司董事長變動", ("董事長",)),
        ("公告本公司發言人異動", ("發言人",)),
        # The longer name first: 代理發言人 is not also 發言人.
        ("公告本公司代理發言人異動", ("代理發言人",)),
        ("公告本公司發言人及代理發言人異動", ("發言人", "代理發言人")),
        # 副總經理 and 副董事長 are not 總經理 and 董事長.
        ("公告本公司副總經理異動", None),
        ("公告本公司副董事長辭任", None),
        ("公告本公司副總經理及總經理異動", ("總經理",)),
        ("公告本公司董事長暨總經理退休", ("董事長", "總經理")),
        # No change word, or only before the officer.
        ("本公司總經理出席法說會", None),
        ("異動公告：本公司總經理", None),
        ("公告本公司董事會決議股利分派", None),
        # Whitespace and line breaks are removed first.
        ("公告 本公司\n總經理  異動", ("總經理",)),
        # One role is one row even when written twice.
        ("總經理異動及新任總經理就任", ("總經理",)),
    ],
)
def test_the_roles_a_subject_names_with_a_change(title, roles):
    subject = mc.classify(title)
    if roles is None:
        assert subject is None
    else:
        assert subject is not None and subject.roles == roles


def test_the_change_word_starts_within_twelve_characters_after_the_officer():
    # 12 characters between them count; 13 do not.
    assert mc.classify("總經理" + "甲" * 12 + "異動").roles == ("總經理",)
    assert mc.classify("總經理" + "甲" * 13 + "異動") is None
    # 執行長暨副總經理及公司治理主管 + 異動: exactly 12 between.
    assert mc.classify("公告本公司共同執行長暨副總經理及公司治理主管異動").roles == (
        "執行長",
    )


@pytest.mark.parametrize(
    "title, hint",
    [
        ("公告本公司總經理異動", None),
        ("公告本公司總經理變更", None),
        ("公告本公司總經理辭任", "辭任"),
        ("公告本公司總經理辭職", "辭職"),
        ("公告本公司總經理請辭", "請辭"),
        ("公告本公司總經理解任", "解任"),
        ("公告本公司總經理退休", "退休"),
        ("公告本公司新任總經理", None),
        ("公告本公司總經理新任", "新任"),
        ("公告本公司董事長辭任及新任董事長", "辭任、新任"),
    ],
)
def test_the_change_hint_is_only_what_the_subject_says(title, hint):
    # 「新任總經理」 alone names no change after the officer: not counted.
    subject = mc.classify(title)
    if title == "公告本公司新任總經理":
        assert subject is None
        return
    assert subject.change_hint == hint


@pytest.mark.parametrize(
    "title, amendment, subsidiary",
    [
        ("公告本公司總經理異動", False, False),
        ("補充公告本公司總經理異動", True, False),
        ("更正本公司財務主管異動公告", True, False),
        ("公告本公司新任總經理之簡歷變更", True, False),
        ("代子公司公告總經理異動", False, True),
        ("代子公司更正總經理異動", True, True),
        # Any subsidiary, not only the literal 代子公司 (#1324 decision 7456701049).
        ("代重要子公司威友光電(蘇州)有限公司補公告總經理異動", False, True),
        ("代本公司之子公司旺洲建設有限公司公告董事長異動案", False, True),
        ("公告本公司及轉投資子公司-嘉興和新精沖科技有限公司研發主管異動", False, True),
    ],
)
def test_amendments_and_subsidiaries_are_marked(title, amendment, subsidiary):
    subject = mc.classify(title)
    assert (subject.amendment, subject.subsidiary) == (amendment, subsidiary)


@pytest.mark.parametrize(
    "title, base",
    [
        ("公告本公司總經理異動", "公告本公司總經理異動"),
        ("公告本公司總經理異動（發言時間 17:01:02）", "公告本公司總經理異動"),
        ("公告本公司總經理異動（#2）", "公告本公司總經理異動"),
    ],
)
def test_the_same_day_suffixes_are_the_collects(title, base):
    from worker.pipeline import _base_event_title

    assert mc.base_title(title) == base == _base_event_title(title)


@pytest.mark.parametrize(
    "value, clock",
    [
        ("153655", "15:36:55"),
        ("15:36:55", "15:36:55"),
        ("93655", "09:36:55"),
        ("", None),
        (None, None),
        ("1536", None),
    ],
)
def test_the_announcement_time(value, clock):
    assert mc.announcement_time(value) == clock


# --- the backfill -----------------------------------------------------------------


@pytest.fixture
def factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'research.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


def add_instrument(db, symbol):
    instrument = Instrument(
        market="TW",
        exchange="TWSE",
        symbol=symbol,
        name=symbol,
        instrument_type="stock",
        status="active",
    )
    db.add(instrument)
    db.flush()
    return instrument.id


def add_event(
    db,
    instrument_id,
    day,
    title,
    *,
    clock="153655",
    source=mc.SOURCE,
    event_type=mc.EVENT_TYPE,
):
    details = {"主旨": title}
    if clock is not None:
        details["發言時間"] = clock
    event = Event(
        instrument_id=instrument_id,
        event_date=day,
        event_type=event_type,
        title=title,
        details_json=details,
        source=source,
    )
    db.add(event)
    db.flush()
    return event.id


def rows(factory):
    with factory() as db:
        return {
            (row.event_id, row.role): (
                row.instrument_id,
                row.announced_date,
                row.announced_time,
                row.change_hint,
                row.amendment,
                row.title,
                row.rule_version,
            )
            for row in db.scalars(select(ManagementChange))
        }


def events_snapshot(factory):
    with factory() as db:
        return [
            (e.id, e.instrument_id, e.event_date, e.title, e.details_json, e.source)
            for e in db.scalars(select(Event).order_by(Event.id))
        ]


D1 = date(2010, 3, 15)
D2 = date(2016, 6, 1)
D3 = date(2023, 11, 20)


@pytest.fixture
def seeded(factory):
    with factory() as db:
        a = add_instrument(db, "1101")
        b = add_instrument(db, "2330")
        ids = {
            "ceo": add_event(db, a, D1, "公告本公司總經理辭任"),
            "two": add_event(
                db, b, D2, "公告本公司財務主管及會計主管異動", clock="16:05:00"
            ),
            "vice": add_event(db, a, D2, "公告本公司副總經理異動"),
            "deputy": add_event(db, b, D3, "公告本公司代理發言人異動", clock=None),
            "sub": add_event(db, a, D3, "代子公司公告總經理異動"),
            "sub_own": add_event(db, b, D3, "公告本公司及轉投資子公司研發主管異動"),
            "amend": add_event(db, b, D3, "補充公告本公司董事長異動"),
            "suffix": add_event(
                db, a, D3, "公告本公司稽核主管異動（發言時間 17:01:02）", clock="170102"
            ),
            "other": add_event(db, a, D3, "公告本公司董事會決議股利分派"),
            "early": add_event(db, a, date(2004, 1, 31), "公告本公司總經理異動"),
            "halt": add_event(
                db,
                a,
                D3,
                "總經理異動",
                source="tpex_suspension_history",
                event_type="suspension",
            ),
        }
        db.commit()
    return a, b, ids


def test_each_officer_of_each_announcement_is_one_row(factory, seeded):
    a, b, ids = seeded
    before = events_snapshot(factory)
    with factory() as db:
        result = mc.backfill(db)
    assert result["status"] == "success" and result["requests"] == 0
    assert result["start"] == "2004-02-01" and result["end"] == D3.isoformat()
    v = mc.RULE_VERSION
    assert rows(factory) == {
        (ids["ceo"], "總經理"): (
            a,
            D1,
            "15:36:55",
            "辭任",
            False,
            "公告本公司總經理辭任",
            v,
        ),
        (ids["two"], "財務主管"): (
            b,
            D2,
            "16:05:00",
            None,
            False,
            "公告本公司財務主管及會計主管異動",
            v,
        ),
        (ids["two"], "會計主管"): (
            b,
            D2,
            "16:05:00",
            None,
            False,
            "公告本公司財務主管及會計主管異動",
            v,
        ),
        (ids["deputy"], "代理發言人"): (
            b,
            D3,
            None,
            None,
            False,
            "公告本公司代理發言人異動",
            v,
        ),
        (ids["amend"], "董事長"): (
            b,
            D3,
            "15:36:55",
            None,
            True,
            "補充公告本公司董事長異動",
            v,
        ),
        # The same-day suffix is not part of the subject.
        (ids["suffix"], "稽核主管"): (
            a,
            D3,
            "17:01:02",
            None,
            False,
            "公告本公司稽核主管異動",
            v,
        ),
    }
    assert result["subsidiary_not_written"] == 2
    assert result["subsidiary_with_own"] == 1
    assert result["announcements"] == 5 and result["amendments"] == 1
    assert result["own_announcements"] == 4 and result["rows"] == 6
    assert result["inserted"] == 6 and result["changed"] == 6
    assert result["roles"]["財務主管"] == 1 and "發言人" not in result["roles"]
    assert result["change_hints_own"] == {"none": 3, "辭任": 1}
    assert result["by_year"]["2023"] == {
        "announcements": 3,
        "own_announcements": 2,
        "own_companies": 2,
        "amendments": 1,
        "subsidiary": 2,
        "subsidiary_with_own": 1,
        "rows": 3,
    }
    assert set(result["by_year"]) == {str(year) for year in range(2004, 2024)}
    # events is read only.
    assert events_snapshot(factory) == before


def test_a_rerun_writes_nothing(factory, seeded):
    with factory() as db:
        first = mc.backfill(db)
    kept = rows(factory)
    with factory() as db:
        second = mc.backfill(db)
    assert second["inserted"] == second["updated"] == second["removed"] == 0
    assert second["changed"] == 0
    assert second["unchanged"] == first["rows"] == 6
    assert rows(factory) == kept


def test_another_rule_version_needs_reapply(factory, seeded, monkeypatch):
    with factory() as db:
        mc.backfill(db)
    kept = rows(factory)
    monkeypatch.setattr(mc, "RULE_VERSION", "management_change_v2")
    with factory() as db:
        with pytest.raises(ValueError, match="--reapply"):
            mc.backfill(db)
    assert rows(factory) == kept
    with factory() as db:
        result = mc.backfill(db, reapply=True)
    assert result["replaced_rule_versions"] == {"management_change_v1": 6}
    assert result["updated"] == 6 and result["inserted"] == 0
    assert {value[-1] for value in rows(factory).values()} == {"management_change_v2"}
    # Rewritten, a rerun is unchanged, with or without --reapply.
    with factory() as db:
        assert mc.backfill(db)["changed"] == 0
    with factory() as db:
        assert mc.backfill(db, reapply=True)["changed"] == 0


def test_another_rule_version_outside_the_range_stops_any_run(
    factory, seeded, monkeypatch
):
    # A short range under a new version must not leave two versions in the
    # table (#1325 review 7457554660 1).
    with factory() as db:
        mc.backfill(db)
    kept = rows(factory)
    monkeypatch.setattr(mc, "RULE_VERSION", "management_change_v2")
    for reapply in (False, True):
        with factory() as db:
            with pytest.raises(ValueError, match="outside 2016-01-01..2016-12-31"):
                mc.backfill(db, date(2016, 1, 1), date(2016, 12, 31), reapply=reapply)
    assert rows(factory) == kept
    # Over the whole table --reapply rewrites them all.
    with factory() as db:
        result = mc.backfill(db, reapply=True)
    assert result["replaced_rule_versions"] == {"management_change_v1": 6}
    assert {value[-1] for value in rows(factory).values()} == {"management_change_v2"}


def test_reapply_removes_what_a_new_rule_no_longer_gives(factory, seeded, monkeypatch):
    a, b, ids = seeded
    with factory() as db:
        mc.backfill(db)
    monkeypatch.setattr(mc, "RULE_VERSION", "management_change_v2")
    monkeypatch.setattr(
        mc,
        "_NAMES",
        mc.re.compile("代理發言人|副總經理|副董事長|財務主管|稽核主管|總經理|董事長"),
    )
    with factory() as db:
        result = mc.backfill(db, reapply=True)
    assert result["removed"] == 1
    assert (ids["two"], "會計主管") not in rows(factory)
    assert (ids["two"], "財務主管") in rows(factory)


def test_the_range_takes_only_its_dates(factory, seeded):
    a, b, ids = seeded
    with factory() as db:
        result = mc.backfill(db, D2, D2)
    assert set(rows(factory)) == {(ids["two"], "財務主管"), (ids["two"], "會計主管")}
    assert list(result["by_year"]) == ["2016"]
    # A later wider run adds the rest and leaves these as they are.
    with factory() as db:
        result = mc.backfill(db)
    assert result["unchanged"] == 2 and result["inserted"] == 4


def test_a_removed_event_takes_its_rows_with_it(factory, seeded):
    a, b, ids = seeded
    with factory() as db:
        mc.backfill(db)
    with factory() as db:
        db.delete(db.get(Event, ids["two"]))
        db.commit()
    assert {key for key in rows(factory) if key[0] == ids["two"]} == set()


def test_the_table_must_exist_and_the_dates_be_in_order(tmp_path, factory):
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    with sessionmaker(bind=engine)() as db:
        with pytest.raises(ValueError, match="management_changes"):
            mc.backfill(db)
    engine.dispose()
    with factory() as db:
        with pytest.raises(ValueError, match="2004-02-01"):
            mc.backfill(db, date(2004, 1, 1), D1)
        with pytest.raises(ValueError, match="before"):
            mc.backfill(db, D2, D1)
        # No material information at all: no last day to stop at.
        with pytest.raises(ValueError, match="no mops_material_information"):
            mc.backfill(db)


# --- the command ----------------------------------------------------------------------


def test_the_command_refuses_a_database_without_the_research_marker(
    tmp_path, monkeypatch, capsys
):
    from worker import cli

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr("sys.argv", ["worker.cli", "management-changes", "backfill"])
    monkeypatch.setattr(
        cli,
        "run_management_changes_backfill",
        lambda *a, **k: pytest.fail("ran without the marker"),
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "refused" and "research-db.json" in out["error"]


def test_the_runner_refuses_too(tmp_path):
    (tmp_path / "stock.db").write_bytes(b"")
    result = mc.run_management_changes_backfill(db_path=tmp_path / "stock.db")
    assert result["status"] == "refused"


def test_the_command_holds_maintenance_and_sends_no_request():
    from worker import cli

    args = argparse.Namespace(
        command="management-changes", management_changes_command="backfill"
    )
    assert cli.maintenance_guarded(args) == "management-changes backfill"
    assert cli.backfill_command(args) is None


@pytest.mark.parametrize(
    "status, code", [("success", None), ("failed", 1), ("refused", 2)]
)
def test_the_command_passes_its_arguments_and_exits_by_status(
    monkeypatch, capsys, status, code
):
    from worker import cli

    seen = {}

    def fake(start, end, *, reapply, db_path):
        seen.update(start=start, end=end, reapply=reapply)
        return {"status": status}

    monkeypatch.setattr(cli, "research_command_refusal", lambda args: None)
    monkeypatch.setattr(cli, "maintenance_guarded", lambda args: None)
    monkeypatch.setattr(cli, "run_management_changes_backfill", fake)
    monkeypatch.setattr(
        "sys.argv",
        [
            "worker.cli",
            "management-changes",
            "backfill",
            "--start",
            "2010-01-01",
            "--end",
            "2010-12-31",
            "--reapply",
        ],
    )
    if code is None:
        cli.main()
    else:
        with pytest.raises(SystemExit) as stopped:
            cli.main()
        assert stopped.value.code == code
    assert seen == {"start": "2010-01-01", "end": "2010-12-31", "reapply": True}
    assert json.loads(capsys.readouterr().out)["status"] == status


# --- the migration --------------------------------------------------------------------


def test_the_migration_adds_an_empty_table_and_goes_down_again(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command
    from alembic.config import Config

    from app import migrations
    from app.migration_revisions import REVISIONS

    revision = "0060_management_changes"
    previous = REVISIONS[REVISIONS.index(revision) - 1]
    assert previous == "0059_capital_reduction_terms"
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    table = "management_changes"
    try:
        command.upgrade(config, revision)
        assert table in inspect(engine).get_table_names()
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar()
                == 0
            )
        unique = inspect(engine).get_unique_constraints(table)
        assert [item["column_names"] for item in unique] == [["event_id", "role"]]
        foreign = {
            item["referred_table"]: item
            for item in inspect(engine).get_foreign_keys(table)
        }
        assert foreign["events"]["options"].get("ondelete") == "CASCADE"
        assert not foreign["instruments"]["options"].get("ondelete")
        assert {item["name"] for item in inspect(engine).get_indexes(table)} == {
            f"ix_{table}_{column}"
            for column in ("instrument_id", "announced_date", "role")
        }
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
            item["name"] for item in inspect(engine).get_columns("management_changes")
        }
        assert columns == {
            "id",
            "event_id",
            "instrument_id",
            "announced_date",
            "announced_time",
            "role",
            "change_hint",
            "amendment",
            "title",
            "rule_version",
        }
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql(
                    "SELECT count(*) FROM schema_migrations "
                    "WHERE version='0060_management_changes'"
                ).scalar()
                == 1
            )
    finally:
        engine.dispose()
