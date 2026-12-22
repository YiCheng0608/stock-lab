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


def test_none_semantics_match_json(tmp_path):
    """Explicit None and omitted values store exactly what JSON() stored (PR #1597 review)."""
    from sqlalchemy import JSON, Integer
    from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column

    def store(kind, name):
        class Base(DeclarativeBase):
            pass

        class Row(Base):
            __tablename__ = "rows"
            id: Mapped[int] = mapped_column(Integer, primary_key=True)
            with_default = mapped_column(kind(), default=dict)
            nullable = mapped_column(kind(), nullable=True)

        db = tmp_path / f"{name}.db"
        engine = create_engine(f"sqlite:///{db}")
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            session.add_all(
                [
                    Row(id=1, with_default=None, nullable=None),
                    Row(id=2),
                    Row(id=3, with_default=VALUE, nullable=VALUE),
                ]
            )
            session.commit()
            stored = (
                session.connection()
                .exec_driver_sql(
                    "select typeof(with_default), with_default, typeof(nullable), nullable"
                    " from rows order by id"
                )
                .fetchall()
            )
            loaded = [
                (r.with_default, r.nullable)
                for r in session.scalars(select(Row).order_by(Row.id))
            ]
        engine.dispose()
        return stored, loaded

    assert PackedJSON(1).should_evaluate_none is JSON().should_evaluate_none is True
    assert store(lambda: PackedJSON(1), "packed") == store(JSON, "json")


def test_incompressible_value_stays_plain(tmp_path):
    import random

    rng = random.Random(1595)
    text = json.dumps(
        "".join(rng.choice("abcdefghijklmnopqrstuvwxyz0123456789") for _ in range(100))
    )
    raw = text.encode()
    assert len(raw) >= 96
    assert len(zlib.compress(raw, 3)) + 12 >= len(raw)
    assert pack(text) == text
    db = tmp_path / "stock.db"
    with sqlite3.connect(db) as con:
        con.execute(
            "create table ingestion_runs(id integer primary key, metadata_json JSON)"
        )
        con.execute("insert into ingestion_runs(metadata_json) values(?)", (text,))
    con.close()
    stage_path(db).write_text("1")
    result = run(db, "--table", "ingestion_runs", "--apply")
    assert result["changed"] == 0 and result["scanned"] == 1 and result["done"]
    with sqlite3.connect(db) as con:
        assert con.execute(
            "select typeof(metadata_json), metadata_json from ingestion_runs"
        ).fetchone() == ("text", text)
    con.close()


def test_concurrent_change_stops_and_keeps_other_writer(tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("convert_json_under_test", TOOL)
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    db = tmp_path / "race.db"
    with sqlite3.connect(db) as con:
        con.execute("pragma journal_mode=wal")
        con.execute(
            "create table ingestion_runs(id integer primary key, metadata_json JSON)"
        )
        con.execute("insert into ingestion_runs values(1, ?)", (PLAIN,))
    con.close()
    other = sqlite3.connect(db)

    class Racing:
        """Another writer changes the row between the read and the conditional UPDATE."""

        def __init__(self, con):
            self.con = con

        def execute(self, sql, params=()):
            if sql.startswith("UPDATE"):
                other.execute(
                    "update ingestion_runs set metadata_json='{\"other\":1}' where id=1"
                )
                other.commit()
            return self.con.execute(sql, params)

        def __enter__(self):
            return self.con.__enter__()

        def __exit__(self, *exc):
            return self.con.__exit__(*exc)

    con = sqlite3.connect(db)
    with pytest.raises(RuntimeError, match="concurrent change"):
        tool.convert(Racing(con), "ingestion_runs", apply=True)
    con.close()
    assert other.execute("select metadata_json from ingestion_runs").fetchone() == (
        '{"other":1}',
    )
    other.close()


def test_stage_gates_and_file_mode(tmp_path):
    db = tmp_path / "gate.db"
    with sqlite3.connect(db) as con:
        for name, (key, _) in COLUMNS.items():
            con.execute(f"create table {name}(id integer primary key, {key} JSON)")
        con.execute("insert into ingestion_runs values(1, ?)", (PLAIN,))
    con.close()

    def code(*args):
        return subprocess.run(
            [sys.executable, "-B", str(TOOL), "--db", str(db), *args],
            capture_output=True,
        ).returncode

    table = ("--table", "ingestion_runs")
    assert code(*table, "--apply") == 2  # stage 0 cannot compress
    assert code("--set-stage", "1") == 2  # --set-stage needs --apply
    assert run(db, "--set-stage", "1", "--apply") == {"stage": 1}
    assert stage_path(db).stat().st_mode & 0o777 == 0o644
    assert run(db, *table, "--apply")["changed"] == 1
    assert code(*table, "--apply", "--restore") == 2  # restore needs stage 0
    stage_path(db).write_text("3")
    assert code(*table, "--apply") != 0  # an invalid stage file is refused
    with sqlite3.connect(db) as con:
        assert con.execute(
            "select typeof(metadata_json) from ingestion_runs"
        ).fetchone() == ("blob",)
    con.close()


# How a job assigns a JSON document again after changing it (#1752). Each returns the
# value to assign; the first two have already changed the loaded document in place.
def _shared_list(value):
    value["items"].append("new")
    return {**value}


def _same_dict(value):
    value["items"].append("new")
    return value


def _equal_copy(value):
    return json.loads(json.dumps(value))


def _reassign(model, column, reassign, **fields):
    """Store a row, assign COLUMN again; (UPDATEs sent, value read back, updated_at kept)."""
    from datetime import datetime

    from sqlalchemy import event
    from sqlalchemy.orm import Session

    stored_at = datetime(2026, 9, 1)
    engine = create_engine("sqlite://")
    model.__table__.create(engine)
    updates = []

    @event.listens_for(engine, "before_cursor_execute")
    def _count(_conn, _cursor, statement, *_args):
        if statement.startswith("UPDATE"):
            updates.append(statement)

    # As app.db.SessionLocal: the committed value stays the object the job holds.
    with Session(engine, autoflush=False, expire_on_commit=False) as session:
        row = model(**fields, **{column: {"items": ["old"]}}, updated_at=stored_at)
        session.add(row)
        session.commit()
        setattr(row, column, reassign(getattr(row, column)))
        session.commit()
        key = row.id
    with Session(engine) as session:
        row = session.get(model, key)
        result = len(updates), getattr(row, column), row.updated_at == stored_at
    engine.dispose()
    return result


@pytest.mark.parametrize(
    ("reassign", "items"),
    [
        (_shared_list, ["old", "new"]),
        (_same_dict, ["old", "new"]),
        (_equal_copy, ["old"]),
    ],
)
def test_reassigned_run_metadata_is_always_written(reassign, items):
    """No flag_modified: assigning ingestion_runs.metadata_json is enough (#1752)."""
    from datetime import date

    assert _reassign(
        models.IngestionRun,
        "metadata_json",
        reassign,
        run_type="test",
        source="fixture",
        run_date=date(2026, 12, 22),
    ) == (1, {"items": items}, False)


@pytest.mark.parametrize("reassign", [_shared_list, _same_dict, _equal_copy])
def test_other_packed_columns_still_compare_values(reassign):
    """An event stored again unchanged is no UPDATE and keeps updated_at (#476, #1752).

    The price: a change in place is lost there, as in any plain JSON column.
    """
    from datetime import date

    assert _reassign(
        models.Event,
        "details_json",
        reassign,
        event_date=date(2026, 12, 22),
        event_type="test",
        title="fixture",
    ) == (0, {"items": ["old"]}, True)


def test_only_run_metadata_is_always_written():
    tables = models.Base.metadata.tables
    assert {
        name
        for name, (key, _) in COLUMNS.items()
        if tables[name].c[key].type.always_write
    } == {"ingestion_runs"}
