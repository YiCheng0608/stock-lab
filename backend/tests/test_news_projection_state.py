"""The news GETs project the official events only when their inputs changed (#476).

The worker projects before committing what it writes (collect, the MOPS event
backfill, the theme table, the industry repair, ``news-project``) and stores
the fingerprint it ran against; ``/api/news`` and ``/api/news/{id}`` compare
it with the database and project only on a difference: a new event, an event
corrected in place through the ORM or an ``update(Event)``, a deleted row, a
membership change, or a bump of ``NEWS_PROJECTION_VERSION``.  Raw SQL that
rewrites an event in place is projected by the next writer (#1869).
``/api/dashboard`` and the home endpoints read no news and write nothing,
whatever the fingerprint says (#1665).

``app.news`` is reached through ``news()`` so that, on code without the
fingerprint, every test fails on its own.
"""

import importlib
import socket
import subprocess
import sys
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select, text, update
from sqlalchemy.orm import sessionmaker

import app.api as api_module
import app.main as main_module
from app import news_list
from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
import worker.industry_repair as industry_repair
import worker.instrument_repair as instrument_repair
import worker.mops_events as mops_events
import worker.pipeline as pipeline
import worker.sources as sources
import worker.themes as themes
from app.main import app
from app.models import (
    Event,
    GroupMembership,
    Instrument,
    NewsItem,
    NewsListTotal,
    PortfolioPosition,
    ThemeGroup,
)
from app.taxonomy import INDUSTRY_DISPLAY_ZH, canonical_group_id
from app.theme_table import write_theme_candidate
from test_mops_event_list import (
    DAY,
    NOW,
    CollectFetcher,
    ListFetcher,
    _combined,
    _instruments,
    row,
)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """As test_mops_event_list: no network, raw under tmp, a fixed MOPS clock."""

    def forbidden(*args, **kwargs):
        raise AssertionError("network forbidden in news projection tests")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setattr(mops_events, "utcnow", lambda: NOW.replace(tzinfo=None))


@pytest.fixture
def database(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'events.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    monkeypatch.setattr(pipeline, "SessionLocal", factory)
    monkeypatch.setattr(pipeline, "init_db", lambda: None)
    yield factory
    engine.dispose()


GETS = ["/api/dashboard", "/api/news"]
# The GETs that never write (#1665): the dashboard and the home endpoints.
READ_ONLY_GETS = ["/api/dashboard", "/api/home/summary", "/api/home/holdings"]


def news():
    return importlib.import_module("app.news")


@pytest.fixture
def client(database, monkeypatch):
    def override_get_db():
        with database() as db:
            yield db

    monkeypatch.setattr(main_module, "check_database_readiness", lambda: None)
    app.dependency_overrides[api_module.get_db] = override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.pop(api_module.get_db, None)


@pytest.fixture
def projections(monkeypatch):
    """Count the full projections, wherever they are called from."""

    module = news()
    calls: list[int] = []
    real = module.sync_news_from_events

    def counted(db, events=None):
        calls.append(1)
        return real(db, events)

    monkeypatch.setattr(module, "sync_news_from_events", counted)
    return calls


def _event(db, title="first", description="text", day=DAY):
    instrument = db.scalar(select(Instrument).where(Instrument.symbol == "1101"))
    event = Event(
        instrument_id=instrument.id,
        event_date=day,
        event_type="material",
        title=title,
        description=description,
        source="mops_material_information",
    )
    db.add(event)
    db.flush()
    return event


def _seeded(database):
    with database() as db:
        _instruments(db)
        _event(db)
        news().project_news(db)
        db.commit()


def _summaries(database):
    with database() as db:
        return {item.title: item.summary for item in db.scalars(select(NewsItem))}


@pytest.mark.parametrize("path", GETS)
def test_an_unchanged_database_is_not_projected_again(
    database, client, projections, path
):
    _seeded(database)
    projections.clear()
    for _ in range(3):
        assert client.get(path).status_code == 200
    assert projections == []
    with database() as db:
        item = db.scalar(select(NewsItem))
    assert client.get(f"/api/news/{item.id}").status_code == 200
    assert projections == []


def test_without_a_stored_fingerprint_the_first_get_projects_once(
    database, client, projections
):
    with database() as db:
        _instruments(db)
        _event(db)
        db.commit()
    for path in GETS:
        assert client.get(path).status_code == 200
    assert projections == [1]
    assert _summaries(database) == {"first": "text"}


def test_a_new_event_is_projected_by_the_next_news_get(database, client, projections):
    _seeded(database)
    with database() as db:
        _event(db, title="second", description="more")
        db.commit()
    projections.clear()
    # The dashboard leaves it to the writers and the news GETs (#1665).
    assert client.get("/api/dashboard").status_code == 200
    assert projections == []
    assert _summaries(database) == {"first": "text"}
    client.get("/api/news")
    assert projections == [1]
    assert _summaries(database) == {"first": "text", "second": "more"}
    client.get("/api/news")
    assert projections == [1]


def test_an_orm_correction_with_the_same_collected_at_is_projected(
    database, client, projections, ticking_utcnow
):
    _seeded(database)
    with database() as db:
        event = db.scalar(select(Event))
        collected_at = event.collected_at
        # The same length, the same collected_at: only updated_at moves.
        event.description = "TEXT"
        db.commit()
        assert db.scalar(select(Event)).collected_at == collected_at
    projections.clear()
    client.get("/api/news")
    assert projections == [1]
    assert _summaries(database) == {"first": "TEXT"}


@pytest.mark.parametrize(
    "statement",
    [
        # Core, without updated_at: the statement itself marks the state (#1869).
        lambda: update(Event).values(description="a longer corrected text"),
        lambda: update(Event).values(description="TEXT"),
        lambda: update(Event).values(details_json={"published_at": "2026-09-04"}),
        lambda: update(Event.__table__).values(description="TEXT"),
    ],
    ids=["core_description", "core_same_length", "core_details", "core_table"],
)
def test_a_non_orm_correction_is_projected(database, client, projections, statement):
    _seeded(database)
    with database() as db:
        db.execute(statement())
        db.commit()
    projections.clear()
    client.get("/api/news")
    assert projections == [1]
    with database() as db:
        event = db.scalar(select(Event))
        item = db.scalar(select(NewsItem))
        assert item.summary == event.description


RAW_CORRECTIONS = {
    "content": "UPDATE events SET description = 'a longer corrected text'",
    "updated_at": "UPDATE events SET description = 'TEXT', "
    "updated_at = '2026-09-05 00:00:00.000000'",
}


@pytest.mark.parametrize("statement", RAW_CORRECTIONS.values(), ids=RAW_CORRECTIONS)
@pytest.mark.parametrize("writer", ["collect", "news-project"])
def test_a_raw_sql_correction_is_projected_by_the_next_writer(
    database, client, projections, statement, writer
):
    """A GET reads no Event row, so it cannot see raw SQL that rewrites one in
    place; the writers' full fingerprint does (#1869)."""

    _seeded(database)
    with database() as db:
        db.execute(text(statement))
        db.commit()
        corrected = db.scalar(select(Event)).description
    projections.clear()
    client.get("/api/news")
    assert projections == []
    if writer == "collect":
        result = _historical_collect(DAY, "listed news", force=False)
        assert result["news_projection"]["reason"] == "fingerprint_stale"
    else:
        importlib.import_module("worker.news_projection").run_news_project()
    assert _summaries(database)["first"] == corrected
    assert _current(database)


@pytest.mark.parametrize("table", ["events", "news_items"])
def test_a_deleted_row_is_projected(database, client, projections, table):
    """The counts see raw SQL that deletes an event or a projected item."""

    _seeded(database)
    with database() as db:
        _event(db, title="second")
        news().project_news(db)
        db.commit()
        # The older of the two: the newest id stays.
        if table == "events":
            db.execute(text("UPDATE news_items SET event_id = NULL WHERE id = 1"))
        db.execute(text(f"DELETE FROM {table} WHERE id = 1"))
        db.commit()
    projections.clear()
    client.get("/api/news")
    assert projections == [1]


def test_a_correction_rolled_back_or_without_a_change_projects_nothing(
    database, client, projections
):
    _seeded(database)
    with database() as db:
        db.scalar(select(Event)).description = "never stored"
        db.flush()
        db.rollback()
        row = db.scalar(select(Event))
        row.description = str(row.description)
        db.commit()
    projections.clear()
    client.get("/api/news")
    assert projections == []


def _stored_fingerprint(db):
    return db.scalar(text("SELECT fingerprint FROM news_projection_state"))


def test_the_stale_mark_is_rolled_back_with_its_correction(database):
    _seeded(database)
    with database() as db:
        before = _stored_fingerprint(db)
        db.scalar(select(Event)).description = "never stored"
        db.flush()
        assert _stored_fingerprint(db) == "stale" != before
        db.rollback()
    with database() as db:
        assert _stored_fingerprint(db) == before
        assert db.scalar(select(Event)).description == "text"


def test_a_flush_marks_the_projection_once_however_many_events(database, statements):
    """Once an Event, correcting the whole table took 9.6 s instead of 1.1 s."""

    _seeded(database)
    with database() as db:
        for number in range(4):
            _event(db, title=f"more {number}")
        news().project_news(db)
        db.commit()
        statements.clear()
        for row in db.scalars(select(Event)):
            row.description = "corrected"
        db.commit()
        marks = [s for s in statements if s.startswith("UPDATE news_projection_state")]
        assert len(marks) == 1, statements
        assert _stored_fingerprint(db) == "stale"


@pytest.mark.parametrize("module", ["app.models", "worker.pipeline"])
def test_a_process_without_the_api_marks_its_corrections(database, module):
    """The mark comes with ``app.models``: a writer cannot run without it (#1869)."""

    _seeded(database)
    code = f"""
import sys
import {module}
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from app.models import Event
assert "app.api" not in sys.modules
if {module!r} == "app.models":
    assert "app.news" not in sys.modules
with Session(create_engine(sys.argv[1])) as db:
    db.scalar(select(Event)).description = "corrected"
    db.commit()
"""
    url = str(database.kw["bind"].url)
    done = subprocess.run(
        [sys.executable, "-c", code, url], capture_output=True, text=True
    )
    assert done.returncode == 0, done.stderr
    with database() as db:
        assert _stored_fingerprint(db) == "stale"


def test_a_correction_projected_in_its_own_transaction_is_current(database):
    """The stored mark is overwritten even when the fingerprint comes out equal."""

    _seeded(database)
    with database() as db:
        assert news().ensure_news_projection(db) is False  # loads the state
        db.execute(update(Event).values(description="TEXT"))
        news().project_news(db)
        db.commit()
    assert _summaries(database) == {"first": "TEXT"}
    assert _current(database)


def test_the_news_gets_never_read_the_event_rows_to_check(database, client, statements):
    """124 MB from disk a request on the production copy, once out of memory
    (#1869): the check reads the events by an index alone."""

    _seeded(database)
    with database() as db:
        item = db.scalar(select(NewsItem.id))
    for path in ("/api/news?theme_id=none", f"/api/news/{item}"):
        statements.clear()
        assert client.get(path).status_code == 200
        # The list's own statement counts too, and names events for the theme (#1961).
        checks = [
            s
            for s in statements
            if s.startswith("SELECT count(*)") and "FROM events" in s
        ]
        assert checks, path
        with database() as db:
            for statement in checks:
                plan = [
                    row[-1]
                    for row in db.execute(text(f"EXPLAIN QUERY PLAN {statement}"))
                ]
                assert plan and all("USING COVERING INDEX" in p for p in plan), plan


def test_a_membership_change_is_projected(database, client, projections):
    _seeded(database)
    with database() as db:
        db.add(ThemeGroup(id="g", name="g", active=True))
        db.flush()
        db.add(
            GroupMembership(
                group_id="g",
                instrument_id=db.scalar(
                    select(Instrument.id).where(Instrument.symbol == "1101")
                ),
                valid_from=date(2020, 1, 1),
                source="official exchange=TWSE",
            )
        )
        db.commit()
    projections.clear()
    client.get("/api/news")
    assert projections == [1]
    with database() as db:
        membership = db.scalar(select(GroupMembership))
        membership.valid_to = DAY - timedelta(days=1)
        db.commit()
    client.get("/api/news")
    assert projections == [1, 1]


CEMENT = canonical_group_id("industry", "Cement")


def _industry(database, *, active):
    """1101 in a verified industry group, projected."""

    with database() as db:
        _instruments(db)
        _event(db)
        stock = db.scalar(select(Instrument).where(Instrument.symbol == "1101"))
        stock.industry = "01"
        db.add(
            ThemeGroup(
                id=CEMENT,
                name="Industry · Cement",
                group_type="official_industry",
                active=active,
                display_name_zh=INDUSTRY_DISPLAY_ZH["Cement"],
                name_status="official",
            )
        )
        db.flush()
        db.add(
            GroupMembership(
                group_id=CEMENT,
                instrument_id=stock.id,
                valid_from=date(2020, 1, 1),
                source="official exchange=TWSE",
            )
        )
        db.flush()
        news().project_news(db)
        db.commit()


def _propose(database, symbols):
    """What the daily's theme discovery writes, after collect has projected."""

    with database() as db:
        stocks = db.scalars(select(Instrument).where(Instrument.symbol.in_(symbols)))
        written = write_theme_candidate(
            db,
            candidate_id="network",
            name="網通設備",
            description="d",
            keywords=["網通"],
            members=[
                {
                    "instrument_id": stock.id,
                    "relation": "core_business",
                    "relevance": "high",
                    "url": "https://example.com",
                    "quote": "網通",
                }
                for stock in stocks
            ],
            valid_from=date(2020, 1, 1),
            provenance={"model": "m", "prompt_version": "theme_discovery_v1"},
        )
        db.commit()
    return written


def _items(database):
    """Every column of every item but the row's own write times."""

    with database() as db:
        return [
            {
                key: value
                for key, value in row.items()
                if key not in {"created_at", "updated_at"}
            }
            for row in db.execute(text("SELECT * FROM news_items ORDER BY id"))
            .mappings()
            .all()
        ]


def test_a_theme_candidate_written_after_collect_is_not_projected(
    database, client, projections
):
    """The daily's theme discovery made the first news GET project everything:
    15.4 s in production (#1869).  The projection reads active groups only."""

    _industry(database, active=True)
    before = _items(database)
    assert CEMENT in before[0]["theme_ids_json"]
    # A new candidate group, then a member added to the stored one.
    for symbols, created in ((["1101"], True), (["1101", "7001"], False)):
        written = _propose(database, symbols)
        assert written["created"] is created and len(written["added"]) == 1
        projections.clear()
        assert client.get("/api/news").status_code == 200
        assert client.get(f"/api/news/{before[0]['id']}").status_code == 200
        assert projections == []
    # Projecting everything anyway writes what is stored already.
    with database() as db:
        assert news().project_news(db) == 0
        db.commit()
    assert _items(database) == before


def test_activating_a_group_projects_its_members(database, client, projections):
    """An inactive group is not read whatever it is; its activation is."""

    _industry(database, active=False)
    assert _items(database)[0]["theme_ids_json"] == "[]"
    for active in (True, False):
        with database() as db:
            db.execute(update(ThemeGroup).values(active=active))
            db.commit()
        projections.clear()
        client.get("/api/news")
        client.get("/api/news")
        assert projections == [1]
        assert (CEMENT in _items(database)[0]["theme_ids_json"]) is active


def test_an_activated_candidate_is_projected(database, client, projections):
    _industry(database, active=True)
    _propose(database, ["1101"])
    with database() as db:
        db.get(ThemeGroup, "candidate-network").active = True
        db.commit()
    projections.clear()
    client.get("/api/news")
    assert projections == [1]


def test_a_rule_version_bump_is_projected_once(
    database, client, projections, monkeypatch
):
    _seeded(database)
    monkeypatch.setattr(
        news(), "NEWS_PROJECTION_VERSION", news().NEWS_PROJECTION_VERSION + "-next"
    )
    projections.clear()
    client.get("/api/dashboard")
    client.get("/api/news")
    assert projections == [1]


@pytest.fixture
def statements(database):
    """Every SQL statement the test's engine runs, and every commit."""

    engine = database.kw["bind"]
    seen: list[str] = []

    def record(conn, cursor, statement, parameters, context, executemany):
        seen.append(statement)

    def committed(conn):
        seen.append("COMMIT")

    event.listen(engine, "before_cursor_execute", record)
    event.listen(engine, "commit", committed)
    yield seen
    event.remove(engine, "before_cursor_execute", record)
    event.remove(engine, "commit", committed)


WRITES = ("INSERT", "UPDATE", "DELETE", "REPLACE", "CREATE", "DROP", "ALTER", "COMMIT")


def _writes(seen):
    return [
        statement for statement in seen if statement.lstrip().upper().startswith(WRITES)
    ]


@pytest.mark.parametrize("path", READ_ONLY_GETS)
def test_the_dashboard_and_home_gets_write_nothing(
    database, client, projections, statements, path
):
    """AC-1 (#1665): with the news projection stale (an event no writer has
    projected yet), the GET still reads only; it used to project and commit."""

    _seeded(database)
    with database() as db:
        _event(db, title="second", description="more")
        # A holding: /home/holdings then builds its summary under the listener.
        db.add(
            PortfolioPosition(
                instrument_id=db.scalar(
                    select(Instrument.id).where(Instrument.symbol == "1101")
                ),
                shares=1000,
                average_cost=10,
            )
        )
        db.commit()
    projections.clear()
    statements.clear()
    response = client.get(path)
    assert response.status_code == 200
    assert statements, "the listener saw no statement"
    if path == "/api/home/holdings":
        assert [
            item["instrument"]["symbol"] for item in response.json()["holding_actions"]
        ] == ["1101"]
    assert _writes(statements) == [], path
    assert projections == []
    assert _summaries(database) == {"first": "text"}
    with database() as db:
        # Still stale: the next writer (or a news GET) projects it.
        assert news().ensure_news_projection(db) is True
        db.rollback()


def test_a_writer_projects_and_the_next_gets_read_it(
    database, client, projections, statements
):
    """AC-1 (#1665): an event change is visible on the next GET once its
    writer is done, and neither the news GET nor the dashboard writes."""

    _seeded(database)
    with database() as db:
        event_row = db.scalar(select(Event))
        event_row.description = "corrected"
        _event(db, title="second", description="more")
        db.commit()
    worker = importlib.import_module("worker.news_projection")
    projections.clear()
    assert worker.run_news_project()["changed"] == 2
    assert projections == [1]
    statements.clear()
    titles = {
        item["title"]: item["summary"]
        for item in client.get("/api/news").json()["items"]
    }
    assert titles == {"first": "corrected", "second": "more"}
    for path in READ_ONLY_GETS:
        assert client.get(path).status_code == 200
    assert _writes(statements) == []
    assert projections == [1]


def test_watchlist_and_name_changes_do_not_project(database, client, projections):
    _seeded(database)
    with database() as db:
        db.execute(update(Instrument).values(is_watchlisted=True, name="Renamed"))
        db.commit()
    projections.clear()
    client.get("/api/news")
    assert projections == []


def _current(database):
    """The stored fingerprint matches the database: no GET would project."""

    with database() as db:
        return news().ensure_news_projection(db) is False


def _news_lists(database):
    """The items of the stored official tab, or None while the lists are old (#1978)."""

    with database() as db:
        if not news_list.news_list_is_current(db):
            return None
        return db.scalar(
            select(NewsListTotal.total).where(
                NewsListTotal.scope == "source_kind=official_disclosure"
            )
        )


@pytest.mark.parametrize("snapshot_feeds", [True, False])
def test_collect_projects_before_its_commit(database, snapshot_feeds):
    mops = ListFetcher({DAY: [row(DAY, "09:00:00", "1101", "listed news")]})
    result = pipeline.collect(
        DAY, adapter=_combined(CollectFetcher(mops), snapshot_feeds=snapshot_feeds)
    )
    assert result["status"] == "success", result
    with database() as db:
        titles = [item.title for item in db.scalars(select(NewsItem))]
    # A historical batch (catch-up, backfill) projects as well (#476).
    assert "listed news" in titles
    assert _current(database)
    assert _news_lists(database) == len(titles)


def test_the_event_backfill_projects_each_date_and_records_the_fingerprint(database):
    monday, tuesday = date(2026, 9, 7), date(2026, 9, 8)
    fetcher = ListFetcher(
        {
            monday: [row(monday, "09:00:00", "1101", "monday news")],
            tuesday: [row(tuesday, "09:00:00", "7001", "tuesday news", market="otc")],
        }
    )
    with database() as db:
        _instruments(db)
        db.commit()
        result = mops_events.backfill_events(
            db, start=monday, end=tuesday, fetcher=fetcher, sleep=lambda _: None
        )
        db.commit()
    assert result["events_written"] == 2
    with database() as db:
        assert {item.title for item in db.scalars(select(NewsItem))} == {
            "monday news",
            "tuesday news",
        }
    assert _current(database)


def test_an_interrupted_backfill_keeps_the_projected_dates(database, monkeypatch):
    monday, tuesday = date(2026, 9, 7), date(2026, 9, 8)
    fetcher = ListFetcher({monday: [row(monday, "09:00:00", "1101", "monday news")]})
    real = mops_events.fetch_date

    def crash_on_tuesday(day, fetch):
        if day == tuesday:
            raise RuntimeError("fixture crash")
        return real(day, fetch)

    monkeypatch.setattr(mops_events, "fetch_date", crash_on_tuesday)
    with database() as db:
        _instruments(db)
        db.commit()
        with pytest.raises(RuntimeError):
            mops_events.backfill_events(
                db, start=monday, end=tuesday, fetcher=fetcher, sleep=lambda _: None
            )
    with database() as db:
        assert [item.title for item in db.scalars(select(NewsItem))] == ["monday news"]


@pytest.mark.parametrize("command", ["themes", "industry_repair", "instrument_repair"])
def test_membership_commands_project_before_their_commit(
    database, monkeypatch, command
):
    order: list[str] = []
    with database() as db:
        _instruments(db)
        db.commit()

    class Session:
        def __init__(self):
            self.db = database()

        def __enter__(self):
            self.db.__enter__()
            real_commit = self.db.commit

            def commit():
                order.append("commit")
                real_commit()

            self.db.commit = commit
            return self.db

        def __exit__(self, *args):
            return self.db.__exit__(*args)

    def project(db):
        order.append("project")
        return news().project_news(db)

    if command == "themes":
        monkeypatch.setattr(themes, "SessionLocal", Session)
        monkeypatch.setattr(themes, "load_theme_table", lambda path: {})
        monkeypatch.setattr(themes, "apply_theme_table", lambda db, t, path: {})
        monkeypatch.setattr(themes, "project_news", project)
        themes.sync_themes("fixture.json")
    elif command == "industry_repair":
        monkeypatch.setattr(industry_repair, "SessionLocal", Session)
        monkeypatch.setattr(
            industry_repair, "repair_industry_memberships", lambda db, apply: {}
        )
        monkeypatch.setattr(industry_repair, "project_news", project)
        industry_repair.run_industry_repair(apply=True)
    else:
        # Its status sync ends memberships (pipeline.apply_instrument_status).
        monkeypatch.setattr(instrument_repair, "SessionLocal", Session)
        monkeypatch.setattr(
            instrument_repair,
            "repair_instruments",
            lambda db, **kwargs: {"status": "applied"},
        )
        monkeypatch.setattr(instrument_repair, "project_news", project)
        instrument_repair.run_instrument_repair(apply=True)
    assert order == ["project", "commit"]
    assert _current(database)


def test_news_project_records_the_fingerprint(database, projections):
    with database() as db:
        _instruments(db)
        _event(db)
        db.commit()
    worker = importlib.import_module("worker.news_projection")
    result = worker.run_news_project()
    assert result["status"] == "success" and result["changed"] == 1
    assert result["version"] == news().NEWS_PROJECTION_VERSION
    assert _current(database)
    assert projections == [1]
    # The first filling of the news page's lists after a deploy (#1978).
    assert result["news_list"]["status"] == "updated"
    assert _news_lists(database) == 1


def test_a_database_without_events_stays_unwritten_by_the_gets(
    database, client, projections
):
    with database() as db:
        _instruments(db)
        db.commit()
    for path in GETS:
        assert client.get(path).status_code == 200
    assert projections == []
    models = importlib.import_module("app.models")
    with database() as db:
        assert db.scalars(select(models.NewsProjectionState)).all() == []


# --- collect projects only the Events it touched (Issue #715) ---------------


@pytest.fixture
def projected(monkeypatch):
    """How many Events each projection read: the number given, or all stored."""

    module = news()
    reads: list[int] = []
    real = module.sync_news_from_events

    def counted(db, events=None):
        rows = (
            list(events)
            if events is not None
            else db.scalars(select(Event).order_by(Event.id)).all()
        )
        reads.append(len(rows))
        return real(db, rows)

    monkeypatch.setattr(module, "sync_news_from_events", counted)
    return reads


def _historical_collect(day, subject, *, force=True):
    mops = ListFetcher({day: [row(day, "09:00:00", "1101", subject)]})
    return pipeline.collect(
        day,
        adapter=_combined(CollectFetcher(mops), snapshot_feeds=False),
        force=force,
    )


def _collect_metadata(database, result):
    models = importlib.import_module("app.models")
    with database() as db:
        return db.get(models.IngestionRun, result["run_id"]).metadata_json


def _stored_history(database, count):
    """``count`` older Events, projected: the history a backfill has written."""

    with database() as db:
        for index in range(count):
            _event(db, title=f"history {index}", day=DAY - timedelta(days=30 + index))
        news().project_news(db)
        db.commit()


@pytest.mark.parametrize("history", [0, 60])
def test_a_collect_projection_reads_only_its_own_events(database, projected, history):
    # The first collect sets the instruments' industries (a projection input)
    # and projects in full; the history is stored and projected after it.
    assert _historical_collect(DAY, "first", force=False)["status"] == ("success")
    _stored_history(database, history)
    projected.clear()

    result = _historical_collect(DAY, "listed news")

    assert result["status"] == "success", result
    # One Event written, one Event projected, however long the history is.
    assert projected == [1]
    assert result["news_projection"] == {
        "mode": "incremental",
        "events": 1,
        "changed": 1,
    }
    assert _collect_metadata(database, result)["news_projection"]["mode"] == (
        "incremental"
    )
    with database() as db:
        titles = {item.title for item in db.scalars(select(NewsItem))}
    assert "listed news" in titles and len(titles) == history + 2
    assert _current(database)


def test_a_stale_fingerprint_makes_the_collect_project_in_full(database, projected):
    assert _historical_collect(DAY, "first", force=False)["status"] == ("success")
    with database() as db:
        # Written without a projection: the stored fingerprint is stale.
        _event(db, title="unprojected", day=DAY - timedelta(days=40))
        db.commit()
    projected.clear()

    result = _historical_collect(DAY, "listed news")

    assert result["news_projection"]["mode"] == "full"
    assert result["news_projection"]["reason"] == "fingerprint_stale"
    with database() as db:
        titles = {item.title for item in db.scalars(select(NewsItem))}
    assert {"unprojected", "listed news"} <= titles
    assert _current(database)


def test_a_membership_change_makes_the_collect_project_in_full(
    database, projected, monkeypatch
):
    assert _historical_collect(DAY, "first", force=False)["status"] == ("success")
    with database() as db:
        db.add(ThemeGroup(id="g", name="g", active=True))
        db.flush()
        db.add(
            GroupMembership(
                group_id="g",
                instrument_id=db.scalar(
                    select(Instrument.id).where(Instrument.symbol == "1101")
                ),
                valid_from=date(2020, 1, 1),
                source="official exchange=TWSE",
            )
        )
        news().project_news(db)
        db.commit()
    _stored_history(database, 3)
    projected.clear()
    real_upsert = pipeline._upsert_event

    def upsert_and_close_the_membership(db, *args, **kwargs):
        # A membership change inside the collect, after its checkpoint.
        db.scalar(select(GroupMembership)).valid_to = DAY - timedelta(days=60)
        db.flush()
        return real_upsert(db, *args, **kwargs)

    monkeypatch.setattr(pipeline, "_upsert_event", upsert_and_close_the_membership)
    result = _historical_collect(DAY, "listed news")

    assert result["status"] == "success", result
    assert result["news_projection"]["mode"] == "full"
    assert result["news_projection"]["reason"] == "projection_inputs_changed"
    # Every stored Event was read again, not only the one written.
    assert projected == [5]
    assert _current(database)


def test_an_event_another_session_writes_meanwhile_makes_it_full(
    database, projected, monkeypatch
):
    assert _historical_collect(DAY, "first", force=False)["status"] == ("success")
    projected.clear()
    real_fetch = sources.OfficialMarketDataAdapter.fetch

    def fetch_while_another_writes(self, start, end):
        # After the collect's checkpoint, before its projection.
        with database() as other:
            _event(other, title="written meanwhile", day=DAY - timedelta(days=50))
            other.commit()
        return real_fetch(self, start, end)

    monkeypatch.setattr(
        sources.OfficialMarketDataAdapter, "fetch", fetch_while_another_writes
    )
    result = _historical_collect(DAY, "listed news")

    assert result["status"] == "success", result
    assert result["news_projection"]["mode"] == "full"
    assert result["news_projection"]["reason"] == "concurrent_event_write"
    assert _collect_metadata(database, result)["news_projection"]["reason"] == (
        "concurrent_event_write"
    )
    with database() as db:
        titles = {item.title for item in db.scalars(select(NewsItem))}
    assert {"written meanwhile", "listed news"} <= titles
    assert _current(database)
