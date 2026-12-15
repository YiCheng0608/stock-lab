"""Two-stage JSON writes and offline conversion on isolated SQLite files."""

import json
import sqlite3
import subprocess
import sys
import zlib
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select, update, func

from app import models
from app.json_storage import COLUMNS, json_reader, pack, unpack, stage_path
from app.packed_json import PackedJSON

TOOL = Path(__file__).resolve().parents[2] / "tools/ops/convert_json.py"
VALUE = {"測試": "台灣股票" * 250, "actionable": True, "nested": [None, 3.5]}
PLAIN = json.dumps(VALUE, ensure_ascii=False)


def run(db, *args):
    return json.loads(
        subprocess.check_output(
            [sys.executable, "-B", str(TOOL), "--db", str(db), *args]
        )
    )


def test_codec():
    assert pack("[]") == "[]"
    assert unpack(None) is None
    encoded = pack(PLAIN)
    assert isinstance(encoded, bytes) and unpack(encoded) == PLAIN
    assert pack(encoded) == encoded
    for bad in [
        b"bad",
        encoded[:-1],
        encoded + b"x",
        encoded[:4] + b"99999999" + encoded[12:],
    ]:
        with pytest.raises((ValueError, zlib.error)):
            unpack(bad)


def test_stages_and_updates(tmp_path):
    db = tmp_path / "space #.db"
    tables = models.Base.metadata.tables
    with sqlite3.connect(db) as con:
        for name, (key, stage) in COLUMNS.items():
            column = tables[name].c[key]
            assert isinstance(column.type, PackedJSON) and column.type.stage == stage
            con.execute(
                f"CREATE TABLE {name}(id INTEGER PRIMARY KEY,{key} JSON,updated_at TEXT)"
            )
            con.execute(f"INSERT INTO {name} VALUES (1,?,NULL)", (PLAIN,))
    con.close()
    engine = create_engine(f"sqlite:///{db}")
    for level in (0, 1, 2, 0):
        assert run(db, "--set-stage", str(level), "--apply") == {"stage": level}
        with engine.begin() as c:
            for name, (key, required) in COLUMNS.items():
                table = tables[name]
                column = table.c[key]
                assert c.scalar(select(column)) == VALUE
                c.execute(update(table).where(table.c.id == 1).values({column: VALUE}))
                assert c.scalar(select(column)) == VALUE
                assert (
                    c.scalar(
                        select(func.json_extract(func.sl_json(column), "$.actionable"))
                    )
                    == 1
                )
                assert c.exec_driver_sql(
                    f"select typeof({key}) from {name}"
                ).scalar() == ("blob" if level >= required else "text")
    engine.dispose()


def test_conversion_resume_restore(tmp_path):
    db = tmp_path / "stock.db"
    with sqlite3.connect(db) as con:
        con.execute(
            "create table ingestion_runs(id integer primary key, metadata_json JSON)"
        )
        con.executemany(
            "insert into ingestion_runs(metadata_json) values(?)",
            [(PLAIN,), ("{}",), (PLAIN,), (None,)],
        )
    con.close()
    args = ("--table", "ingestion_runs")
    assert run(db, *args)["changed"] == 2
    assert not stage_path(db).exists()
    stage_path(db).write_text("1")
    first = run(db, *args, "--apply", "--limit", "2")
    assert first["changed"] == 1 and first["after"] == 2 and not first["done"]
    second = run(db, *args, "--apply", "--after", "2")
    assert second["changed"] == 1 and second["done"]
    assert run(db, *args, "--apply")["changed"] == 0
    with sqlite3.connect(db) as con:
        assert json_reader(con).execute(
            "select json_extract(sl_json(metadata_json),'$.actionable') from ingestion_runs"
        ).fetchall() == [(1,), (None,), (1,), (None,)]
    con.close()
    run(db, "--set-stage", "0", "--apply")
    assert run(db, *args, "--apply", "--restore")["changed"] == 2
    with sqlite3.connect(db) as con:
        assert con.execute("select metadata_json from ingestion_runs").fetchall() == [
            (PLAIN,),
            ("{}",),
            (PLAIN,),
            (None,),
        ]
    con.close()


def test_new_orm_rows_and_bulk_insert(tmp_path):
    from datetime import date
    from sqlalchemy.orm import Session
    from app.models import IngestionRun
    from app.json_storage import json_length_sql

    db = tmp_path / "new.db"
    stage_path(db).write_text("2")
    engine = create_engine(f"sqlite:///{db}")
    IngestionRun.__table__.create(engine)
    with Session(engine) as session:
        session.add_all(
            IngestionRun(
                run_type="test",
                source="fixture",
                run_date=date(2026, 12, 14),
                metadata_json=VALUE,
            )
            for _ in range(3)
        )
        session.commit()
        assert list(session.scalars(select(IngestionRun.metadata_json))) == [VALUE] * 3
        assert (
            session.connection()
            .exec_driver_sql(
                "select count(*) from ingestion_runs where typeof(metadata_json)='blob'"
            )
            .scalar()
            == 3
        )
        length = json_length_sql("metadata_json")
        assert session.connection().exec_driver_sql(
            f"select {length} from ingestion_runs"
        ).scalar() == len(json.dumps(VALUE))
    engine.dispose()


def test_rollback_on_changed_value(tmp_path):
    db = tmp_path / "guard.db"
    with sqlite3.connect(db) as c:
        c.execute(
            "CREATE TABLE ingestion_runs(id INTEGER PRIMARY KEY,metadata_json JSON)"
        )
        c.execute("INSERT INTO ingestion_runs VALUES(1,?)", (PLAIN,))
        c.execute("""CREATE TRIGGER corrupt AFTER UPDATE ON ingestion_runs
        BEGIN UPDATE ingestion_runs SET metadata_json='{}' WHERE id=new.id; END""")
    stage_path(db).write_text("1")
    with pytest.raises(subprocess.CalledProcessError):
        run(db, "--table", "ingestion_runs", "--apply")
    assert c.execute("SELECT metadata_json FROM ingestion_runs").fetchone() == (PLAIN,)
    c.close()


def test_watchdog_reads_compressed_and_plain_batches(tmp_path):
    db = tmp_path / "stock.db"
    payload = json.dumps({"batches": [{"status": "pending"}], "padding": "z" * 200})
    with sqlite3.connect(db) as c:
        c.execute(
            "create table ingestion_runs(id integer primary key,run_type text,metadata_json JSON)"
        )
        c.executemany(
            "insert into ingestion_runs values(?,'news_llm',?)",
            [(0, payload), (1, payload)],
        )
    c.close()
    stage_path(db).write_text("1")
    args = [
        sys.executable,
        "-B",
        str(TOOL),
        "--db",
        str(db),
        "--table",
        "ingestion_runs",
        "--limit",
        "1",
        "--batches",
        "3",
        "--apply",
    ]
    output = subprocess.check_output(args).splitlines()
    assert [json.loads(line)["changed"] for line in output] == [1, 1, 0]
    with sqlite3.connect(db) as c:
        c.execute("insert into ingestion_runs values(2,'news_llm',?)", (payload,))
    c.close()
    result = subprocess.check_output(
        [
            sys.executable,
            "-B",
            str(TOOL.with_name("watchdog_helper.py")),
            "news-llm-pending",
            str(db),
            "3",
        ]
    )
    assert result.strip() == b"3"


def test_research_extracts_compressed_report_format(tmp_path, monkeypatch):
    from datetime import date

    monkeypatch.syspath_prepend(str(TOOL.parents[1] / "research"))
    import round23_research as report

    db = tmp_path / "research.db"
    text = json.dumps({"report_format": "basi", "payload": "a" * 500})
    with sqlite3.connect(db) as c:
        c.execute(
            "CREATE TABLE fundamental_snapshots(instrument_id INTEGER, announcement_date TEXT, period_end TEXT, source TEXT, data_json JSON)"
        )
        c.execute(
            "INSERT INTO fundamental_snapshots VALUES(1,'2026-11-14','2026-09-30',?,?)",
            (report.FORMAT_SOURCE, pack(text)),
        )
    c.close()
    day = date(2026, 11, 14)
    assert report.load_formats(db, {1: None}, day) == {
        1: [report.FormatRow(day, date(2026, 9, 30), "basi")]
    }
