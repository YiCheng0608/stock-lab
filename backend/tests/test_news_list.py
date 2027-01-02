"""The news page's stored lists (``app.news_list``, #1978).

A page read from them is the page made from all the news, for every filter and after every
kind of write; every write that can change a list marks them old, the others do not; news
written while they are worked out is not lost; and the work of a page does not grow with the
news stored.
"""

from __future__ import annotations

import ast
import hashlib
import inspect as python_inspect
import random
import re
import shutil
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, inspect, select, text, update
from sqlalchemy.orm import Session, sessionmaker

import app.api as api_module
import app.main as main_module
from app import migrations, news_list, news_theme_filter
from app.db import Base, enable_sqlite_foreign_keys
from app.main import app
from app.models import (
    NEWS_LIST_COLUMNS,
    Event,
    Instrument,
    NewsItem,
    NewsItemSymbol,
    NewsListEntry,
    NewsListTotal,
    NewsLlmResult,
)
from app.news_list import (
    news_list_is_current,
    news_list_updated_once,
    update_news_list,
)

REVISION = "0090_news_list"
PREVIOUS = "0089_news_feed_themes_index"
TABLES = (
    "news_item_symbols",
    "news_list_entries",
    "news_list_state",
    "news_list_totals",
)
TAB = {"category": "domestic"}


@pytest.fixture(scope="module")
def empty_database(tmp_path_factory):
    """Every table once; each test gets a copy of the file."""

    path = tmp_path_factory.mktemp("news_list") / "empty.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    Base.metadata.create_all(engine)
    engine.dispose()
    return path


@pytest.fixture
def engine(tmp_path, empty_database):
    path = shutil.copyfile(empty_database, tmp_path / "news.db")
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    enable_sqlite_foreign_keys(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def db(engine):
    with Session(engine, autoflush=False, expire_on_commit=False) as db:
        yield db


@pytest.fixture
def client(engine, monkeypatch):
    make = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def session():
        with make() as opened:
            yield opened

    monkeypatch.setattr(main_module, "check_database_readiness", lambda: None)
    # The rows below are written as they are to be read; a projection would rewrite them.
    monkeypatch.setattr(api_module, "ensure_news_projection", lambda db: False)
    app.dependency_overrides[api_module.get_db] = session
    with TestClient(app, base_url="http://127.0.0.1:8000") as test_client:
        yield test_client
    app.dependency_overrides.pop(api_module.get_db, None)


def item(key, **values):
    return NewsItem(
        **{
            "canonical_key": key,
            "source_name": "fixture",
            "title": key,
            "category": "domestic",
            "source_kind": "media",
            "symbols_json": [],
            "display_time": datetime(2026, 10, 1, 9),
            "time_basis": "published",
            "time_precision": "datetime",
            "collected_at": datetime(2026, 10, 1, 10),
            **values,
        }
    )


def stock(db, symbol, **values):
    row = Instrument(
        exchange="TWSE",
        symbol=symbol,
        name=symbol,
        instrument_type="stock",
        status="active",
        **values,
    )
    db.add(row)
    db.flush()
    return row


def event_of(db, instrument, day=date(2026, 10, 1), title="event"):
    row = Event(
        instrument_id=instrument.id,
        event_date=day,
        event_type="material",
        title=title,
        source="mops_material_information",
    )
    db.add(row)
    db.flush()
    return row


def pages(client, **params):
    """Every page: the items' titles, whether more follow, the cursor and the total."""

    out, cursor = [], None
    while True:
        query = {"limit": 7, **params, **({"cursor": cursor} if cursor else {})}
        response = client.get("/api/news", params=query)
        assert response.status_code == 200, response.text
        body = response.json()
        meta = body["meta"]
        cursor = meta["next_cursor"]
        out.append(
            ([row["title"] for row in body["items"]], meta["has_more"], cursor)
            + (meta["total"],)
        )
        if not cursor:
            return out


def make_old(engine):
    with engine.begin() as connection:
        connection.exec_driver_sql("UPDATE news_list_state SET version = version + 1")


# --- the same answers -----------------------------------------------------------------

REQUESTS = (
    *(
        {**tab, **relation}
        for tab in (
            {"category": "domestic"},
            {"category": "international"},
            {"source_kind": "official_disclosure"},
        )
        for relation in ({}, {"verified_only": True}, {"watchlist_only": True})
    ),
    {},
    {"category": "domestic", "source_kind": "media"},
    {"category": "company"},
    {"verified_only": True},
    {"watchlist_only": True},
    {"symbol": "2330"},
    {"symbol": " twse:6285 "},
    {"symbol": "3"},
    {"symbol": "nosuch"},
    {"symbol": "%"},
    {"symbol": "2330", "category": "domestic", "verified_only": True},
    {"symbol": "2330", "watchlist_only": True},
    {"symbol": "6285", "watchlist_only": True},
    {"symbol": "2330", "category": "international"},
    {"symbol": "2330", "source_kind": "official_disclosure"},
    {"symbol": "2330", "category": "domestic", "source_kind": "media"},
    {"symbol": "2330", "q": "TSMC"},
    {"symbol": "2330", "impact_direction": "positive"},
    {"symbol": "2330", "time_consistency": "verified"},
    {"watchlist_only": True, "q": "TSMC"},
    {"category": "domestic", "q": "TSMC"},
    {"category": "domestic", "impact_direction": "positive"},
    {"category": "domestic", "time_consistency": "verified"},
    {"time_consistency": "conflict"},
    {"time_consistency": "conflict", "symbol": "2330"},
)


def random_news(db, pick, first, last, tsmc):
    # Few keys over three columns: chains, keys of another column, empty ones.
    others = [None, "", *(f"k{n:02d}" for n in range(pick.choice([20, 60, 150])))]
    for n in range(first, last):
        day = date(2026, 10, pick.randint(1, 4))
        midnight = datetime.combine(day, datetime.min.time())
        event = event_of(db, tsmc, day, f"e{n}") if pick.random() < 0.3 else None
        db.add(
            item(
                f"k{n:02d}",
                event_id=event and event.id,
                title=f"t{n} {pick.choice(['TSMC', 'other'])}",
                category=pick.choice(["domestic", "domestic", "international"]),
                source_kind=pick.choice(["media", "official_disclosure"]),
                status=pick.choice(["active"] * 5 + ["excluded"]),
                time_consistency=pick.choice(["verified"] * 5 + ["conflict"]),
                impact_direction=pick.choice(["unknown", "positive"]),
                symbols_json=pick.choice(
                    [
                        [],
                        ["2330"],
                        ["TWSE:6285"],
                        ["TWSE:6285", "TWSE:2330"],
                        ["2330", "TWSE:2330"],  # found by both, listed once
                        ["2330", "2330"],
                        [""],
                    ]
                ),
                dedupe_cluster_id=pick.choice(others),
                content_hash=pick.choice(others),
                display_time=pick.choice(
                    [None, midnight, midnight + timedelta(hours=9)]
                ),
                time_basis=pick.choice(["published", "event_date", "collected", "x"]),
                time_precision=pick.choice(["datetime", "date"]),
                published_at=pick.choice([None, midnight]),
                event_at=pick.choice([None, midnight]),
                event_date=pick.choice([None, day]),
            )
        )
    db.commit()


@pytest.mark.parametrize("seed", range(6))
def test_a_stored_page_is_the_page_made_from_all_the_news(
    db, engine, client, monkeypatch, seed
):
    pick = random.Random(seed)
    tsmc = stock(db, "2330", is_watchlisted=True)
    stock(db, "6285")
    db.commit()
    made = []
    make = api_module._made_news_page
    monkeypatch.setattr(
        api_module, "_made_news_page", lambda *a, **k: made.append(k) or make(*a, **k)
    )

    def compare():
        assert not news_list_is_current(db)
        expected = [pages(client, **params) for params in REQUESTS]
        assert update_news_list(db)["status"] == "updated"
        for params, answer in zip(REQUESTS, expected, strict=True):
            made.clear()
            assert pages(client, **params) == answer, params
            tab = {k: v for k, v in params.items() if k != "verified_only"}
            stored = tab in [{field: value} for field, value in news_list.TABS]
            assert bool(made) != stored, params

    random_news(db, pick, 0, 60, tsmc)
    compare()
    # Late news changes what an earlier list kept; so do corrections and removals.
    random_news(db, pick, 60, 80, tsmc)
    rows = db.scalars(select(NewsItem).order_by(NewsItem.id)).all()
    for row in pick.sample(rows, 12):
        row.status = "excluded" if row.status == "active" else "active"
    for row in pick.sample(rows, 6):
        db.delete(row)
    for row in db.scalars(select(Event)).all()[:5]:
        row.event_date = date(2026, 9, 1)
    db.commit()
    compare()


def test_an_update_writes_only_what_changed(db):
    db.add_all(item(f"a{n}", dedupe_cluster_id=f"c{n}") for n in range(20))
    db.commit()
    assert update_news_list(db)["added"] == 20
    assert update_news_list(db) == {"status": "current", "attempts": 1}
    # A later report of a0 takes its place.
    db.add(item("b0", dedupe_cluster_id="c0", display_time=datetime(2026, 10, 1, 12)))
    db.commit()
    result = update_news_list(db)
    assert (result["added"], result["removed"]) == (1, 1)


# --- what marks the lists old ---------------------------------------------------------


@pytest.fixture
def current(db):
    """A listed item of an event, the lists up to date."""

    event = event_of(db, stock(db, "2330"))
    db.add_all([item("a", event_id=event.id), item("b")])
    db.commit()
    assert update_news_list(db)["status"] == "updated"
    assert news_list_is_current(db)
    db.commit()
    return db.scalars(select(NewsItem).where(NewsItem.canonical_key == "a")).one()


def _add(db, row):
    db.add(item("new"))


def _change(db, row):
    row.status = "excluded"


def _remove(db, row):
    db.delete(row)


WRITES = {
    "orm insert": _add,
    "orm update": _change,
    "orm delete": _remove,
    "bulk insert": lambda db, row: db.bulk_save_objects([item("new")]),
    "update statement": lambda db, row: db.execute(
        update(NewsItem).values(category="international")
    ),
    "delete statement": lambda db, row: db.execute(delete(NewsItem)),
    "raw update": lambda db, row: db.execute(
        text("UPDATE news_items SET symbols_json = '[\"2330\"]'")
    ),
    "raw replace": lambda db, row: db.execute(
        text("INSERT OR REPLACE INTO news_items SELECT * FROM news_items WHERE id = 1")
    ),
    "event date": lambda db, row: db.execute(
        update(Event).values(event_date=date(2026, 9, 1))
    ),
    "raw event date": lambda db, row: db.execute(
        text("UPDATE events SET event_date = '2026-09-01'")
    ),
}


@pytest.mark.parametrize("write", WRITES.values(), ids=WRITES)
def test_a_write_that_can_change_a_list_marks_them_old(db, engine, current, write):
    write(db, current)
    db.flush()
    with Session(engine) as other:  # not before the writer's commit
        assert news_list_is_current(other)
    db.commit()
    assert not news_list_is_current(db)


def test_a_write_that_is_rolled_back_marks_nothing(db, current):
    _add(db, current)
    db.flush()
    db.rollback()
    assert news_list_is_current(db)


def test_every_column_an_update_reads_marks_them_old(db, engine, current):
    read = set()

    def note(action, table, column, _database, _source):
        if action == sqlite3.SQLITE_READ and column:
            read.add((table, column))
        return sqlite3.SQLITE_OK

    with Session(engine) as own:
        driver = own.connection().connection.driver_connection
        driver.set_authorizer(note)
        try:
            news_list._wanted(own)
        finally:
            driver.set_authorizer(None)
    columns = {column for table, column in read if table == "news_items"}
    assert len(columns) > 10 and columns <= set(NEWS_LIST_COLUMNS)
    assert {c for table, c in read if table == "events"} <= {"id", "event_date"}


# What each column of news_items is changed to, on which item, and the columns of its row in
# news_item_symbols that must follow.  "m" has its own time, "t" that of its other columns.
FOLLOWS = {
    "id": ("m", 999, {"news_id"}),
    "canonical_key": ("m", "c-a", {"canonical_key"}),
    "dedupe_cluster_id": ("m", "c-a", {"dedupe_cluster_id"}),
    "content_hash": ("m", "h-a", {"content_hash"}),
    "category": ("m", "international", {"category"}),
    "source_kind": ("m", "official_disclosure", {"source_kind"}),
    "status": ("m", "excluded", {"listed"}),
    "time_consistency": ("m", "conflict", {"listed"}),
    "symbols_json": ("m", ["TWSE:6285"], {"code"}),
    "display_time": ("m", datetime(2026, 10, 3), {"display_time", "sort_time"}),
    "time_basis": ("m", "collected", {"sort_basis"}),
    "time_precision": ("m", "date", {"sort_precision"}),
    "published_at": ("t", datetime(2026, 10, 3), {"sort_time", "sort_basis"}),
    "event_at": ("t", datetime(2026, 10, 3), {"sort_time", "sort_basis"}),
    "event_date": (
        "t",
        date(2026, 10, 3),
        {"sort_time", "sort_basis", "sort_precision"},
    ),
    "event_id": ("t", 1, {"sort_time", "sort_basis", "sort_precision"}),
    "collected_at": ("t", datetime(2026, 10, 3), {"sort_time"}),
    # Of the event, not of the item.
    "events.event_date": ("e", date(2026, 10, 3), {"sort_time"}),
}


@pytest.mark.parametrize("column", FOLLOWS)
def test_what_is_kept_with_the_codes_follows_every_column(db, client, column):
    """Changed: old, and the page is right.  Updated: current, right, and as made anew."""

    tsmc = stock(db, "2330", is_watchlisted=True)
    event = event_of(db, tsmc, date(2026, 9, 20))
    assert event.id == 1
    own = {"symbols_json": ["TWSE:2330"]}
    no_time = {"display_time": None, "time_basis": "unverified", **own}
    db.add_all(
        [
            item(
                "a",
                dedupe_cluster_id="c-a",
                content_hash="h-a",
                **{**own, "display_time": datetime(2026, 10, 2)},
            ),
            # "k" is of the time of "m": their order is that of basis, precision and key.
            item("k", **own),
            item("m", **own),
            item("t", **{**no_time, "collected_at": datetime(2026, 9, 28)}),
            item("e", event_id=event.id, **no_time),
        ]
    )
    db.commit()
    requests = [
        {"symbol": "2330", **more}
        for more in (
            {},
            {"category": "domestic"},
            {"source_kind": "media"},
            {"verified_only": True},
            {"watchlist_only": True},
        )
    ] + [{"watchlist_only": True}]

    def answers():
        return [pages(client, **{"limit": 2, **request}) for request in requests]

    def rows():
        found = db.execute(select(NewsItemSymbol.__table__)).mappings().all()
        db.commit()
        return {tuple(row.items()) for row in found}

    assert update_news_list(db)["status"] == "updated"
    before, stored = answers(), rows()
    key, value, follow = FOLLOWS[column]
    if column == "events.event_date":
        db.execute(update(Event).values(event_date=value))
    else:
        db.execute(
            update(NewsItem)
            .where(NewsItem.canonical_key == key)
            .values({getattr(NewsItem, column): value})
        )
    db.commit()
    assert not news_list_is_current(db)
    # Read from news_items: the rows kept with the codes are still those of before.
    right = answers()
    assert rows() == stored
    assert (right != before) or column == "id"
    assert update_news_list(db)["status"] == "updated"
    assert news_list_is_current(db)
    assert answers() == right
    (gone,), (new,) = stored - rows(), rows() - stored
    assert {name for name, _ in set(gone) ^ set(new)} == follow
    after = rows()
    db.execute(delete(NewsItemSymbol))
    db.commit()
    make_old(db.get_bind())
    assert update_news_list(db)["status"] == "updated"
    assert rows() == after


def test_every_column_is_among_those_that_must_follow():
    assert set(NEWS_LIST_COLUMNS) == {name for name in FOLLOWS if "." not in name}
    kept = {column.name for column in NewsItemSymbol.__table__.columns}
    assert set().union(*(follow for _, _, follow in FOLLOWS.values())) == kept


def test_a_write_the_lists_do_not_read_leaves_them_current(db, current):
    """The AI's reading goes to a table of its own; a page meanwhile is still the stored one."""

    current.summary = "s"
    current.impact_direction = "positive"
    current.impact_rationale = "r"
    current.theme_ids_json = ["ai"]
    current.status = "active"
    db.add(
        NewsLlmResult(
            news_item_id=current.id,
            **{
                column.name: "x"
                for column in NewsLlmResult.__table__.columns
                if not column.nullable
                and column.default is None
                and column.server_default is None
                and column.name not in {"id", "news_item_id"}
                and column.type.python_type is str
            },
        )
    )
    db.execute(update(Event).values(title="corrected"))
    db.commit()
    assert news_list_is_current(db)


# --- an update and other writers ------------------------------------------------------


def test_news_written_during_an_update_is_not_lost(db, engine, monkeypatch):
    db.add(item("a"))
    db.commit()
    wanted, written = news_list._wanted, []

    def slow(own):
        found = wanted(own)
        if len(written) < 1:
            with Session(engine) as other:
                written.append(item("b"))
                other.add(written[-1])
                other.commit()
        return found

    monkeypatch.setattr(news_list, "_wanted", slow)
    result = update_news_list(db)
    assert (result["status"], result["attempts"]) == ("updated", 2)
    assert news_list_is_current(db)
    assert set(db.scalars(select(NewsListEntry.canonical_key))) == {"a", "b"}


def test_lists_that_are_old_again_at_every_attempt_stay_marked(
    db, engine, monkeypatch, caplog
):
    db.add(item("a"))
    db.commit()
    wanted, count = news_list._wanted, iter(range(100))

    def slow(own):
        found = wanted(own)
        with Session(engine) as other:
            other.add(item(f"b{next(count)}"))
            other.commit()
        return found

    monkeypatch.setattr(news_list, "_wanted", slow)
    result = update_news_list(db)
    assert result == {"status": "superseded", "attempts": news_list.ATTEMPTS}
    assert "news list not updated" in caplog.text
    assert not news_list_is_current(db)
    assert db.scalars(select(NewsListEntry)).all() == []


def test_two_updates_at_once_store_the_lists_once(db, engine, monkeypatch):
    db.add(item("a"))
    db.commit()
    wanted, inner = news_list._wanted, []

    def slow(own):
        found = wanted(own)
        if not inner:
            inner.append(None)
            with Session(engine) as other:
                inner[0] = update_news_list(other)
        return found

    monkeypatch.setattr(news_list, "_wanted", slow)
    outer = update_news_list(db)
    assert inner[0]["status"] == "updated"
    assert outer == {"status": "current", "attempts": 2}
    assert db.scalar(text("SELECT builds FROM news_list_state")) == 1


def test_an_update_that_fails_leaves_the_page_as_it_was_made_before(
    db, client, current, monkeypatch, caplog
):
    db.add(item("new", display_time=datetime(2026, 10, 2)))
    db.commit()
    with monkeypatch.context() as broken:
        # Half way through the write: nothing of it may stay.
        broken.setattr(news_list, "_change", lambda *a: 1 / 0)
        result = update_news_list(db)
    assert result["status"] == "failed" and "ZeroDivisionError" in result["error"]
    assert "news list not updated" in caplog.text
    assert not news_list_is_current(db)
    assert pages(client, **TAB)[0][0] == ["new", "b", "a"]
    assert update_news_list(db)["status"] == "updated"
    assert pages(client, **TAB)[0][0] == ["new", "b", "a"]


@pytest.mark.parametrize(
    "params",
    [{"symbol": "2330"}, {"watchlist_only": True}, {"symbol": "2330", "q": "e"}],
    ids=["symbol", "watchlist", "text"],
)
def test_news_written_while_a_page_is_found_by_codes_is_in_it_whole(
    db, engine, client, monkeypatch, params
):
    """The codes and the news are read by several statements; the page is not of both times."""

    stock(db, "2330", is_watchlisted=True)
    db.add_all([item("moves", symbols_json=["TWSE:2330"]), item("other")])
    db.commit()
    assert update_news_list(db)["status"] == "updated"
    name = "news_with_codes" if "q" in params else "listed_with_codes"
    find, written = getattr(api_module, name), []

    def write_then_find(codes, **filters):
        # After the state and the codes were read, before the news is.
        if not written:
            written.append(True)
            with Session(engine) as other:
                other.execute(
                    update(NewsItem)
                    .where(NewsItem.canonical_key == "moves")
                    .values(symbols_json=[])
                )
                other.add(item("new", symbols_json=["TWSE:2330"]))
                other.commit()
        return find(codes, **filters)

    monkeypatch.setattr(api_module, name, write_then_find)
    during = pages(client, **params)
    assert written and not news_list_is_current(db)
    assert [(page[0], page[3]) for page in during] == [(["new"], 1)]
    assert pages(client, **params) == during


# --- which lists, by which rules ------------------------------------------------------


def test_a_value_that_looks_like_a_stored_list_is_not_one(db, client):
    db.add(item("a", symbols_json=["TWSE:2330"]))
    db.commit()
    assert update_news_list(db)["status"] == "updated"
    assert pages(client, category="domestic&verified_only") == [([], False, None, 0)]
    assert pages(client, source_kind="domestic") == [([], False, None, 0)]


def test_lists_made_by_other_rules_are_old(db, client, current, monkeypatch):
    before = pages(client, **TAB)
    db.execute(text("UPDATE news_list_state SET rules = rules - 1"))
    db.execute(text("DELETE FROM news_list_entries"))
    db.commit()
    assert not news_list_is_current(db)
    assert pages(client, **TAB) == before
    assert update_news_list(db)["status"] == "updated"
    assert news_list_is_current(db)


def test_a_change_of_the_rules_needs_a_new_number():
    """Red: raise NEWS_LIST_RULES when the lists come out different, then store the new hash."""

    parts = [
        ast.unparse(ast.parse(python_inspect.getsource(function)))
        for function in (news_list._wanted, news_theme_filter._sort_columns)
    ]
    parts += [
        repr(news_list.SCOPES),
        repr(news_theme_filter.NEWS_TIME_BASIS_RANK),
        repr(news_theme_filter.NEWS_TIME_PRECISION_RANK),
    ]
    found = hashlib.sha256("\n".join(parts).encode()).hexdigest()[:16]
    assert (news_list.NEWS_LIST_RULES, found) == (1, "226db4ffc4766368")


# --- who updates them -----------------------------------------------------------------


def test_every_job_that_projects_news_updates_the_lists():
    """The jobs' own tests cover collect, news and news-project; this one the others."""

    worker = Path(__file__).resolve().parents[1] / "worker"
    sources = {path.name: path.read_text("utf-8") for path in worker.glob("*.py")}
    projecting = {
        name
        for name, source in sources.items()
        if re.search(r"\bproject_(touched_)?news\(", source)
    }
    assert {"pipeline.py", "news_projection.py", "themes.py"} <= projecting
    assert {
        name
        for name in projecting | {"news_batch.py"}
        if "update_news_list(db)" not in sources[name]
    } == set()


def test_updates_asked_for_together_are_made_once(db, engine, monkeypatch):
    made, rebuild = [], news_list._rebuild
    monkeypatch.setattr(
        news_list, "_rebuild", lambda own: made.append(1) or rebuild(own)
    )

    def write(key):
        db.add(item(key))
        db.commit()
        assert update_news_list(db) == {"status": "put_off"}

    def session():
        return Session(engine)

    with news_list_updated_once(session):
        write("a")
        with news_list_updated_once(session):
            write("b")
        assert made == [] and not news_list_is_current(db)
    assert made == [1] and news_list_is_current(db)
    # Broken off, or told not to: old, and right by the page's own SQL.
    with pytest.raises(KeyboardInterrupt), news_list_updated_once(session):
        write("c")
        raise KeyboardInterrupt
    with news_list_updated_once(None):
        write("d")
    assert made == [1] and not news_list_is_current(db)
    with news_list_updated_once(session):
        pass
    assert made == [1], "nothing was asked for"
    assert update_news_list(db)["status"] == "updated"


# --- the work of a page ---------------------------------------------------------------


@pytest.mark.parametrize(
    "params",
    [
        {"category": "domestic"},
        {"category": "domestic", "verified_only": True},
        {"source_kind": "official_disclosure"},
        {"symbol": "6285"},
    ],
    ids=["tab", "verified", "official", "symbol"],
)
def test_the_work_of_a_page_does_not_grow_with_the_news(
    db, engine, client, monkeypatch, params
):
    """Counted in SQLite's own steps: the list's SQL went through every item of the tab."""

    stock(db, "6285")

    def add(first, last):
        for n in range(first, last):
            kind = "official_disclosure" if n % 2 else "media"
            db.add(
                item(
                    f"item {n:04d}",
                    source_kind=kind,
                    # 6285 has the same ten items however much news there is.
                    symbols_json=["TWSE:6285" if n < 10 else "TWSE:2330"],
                    dedupe_cluster_id=f"c{n - 1 if n % 8 == 7 else n}",
                    display_time=datetime(2026, 10, 1) - timedelta(minutes=n),
                )
            )
        db.commit()
        assert update_news_list(db)["status"] == "updated"

    steps = [0]

    def step():
        steps[0] += 1

    counting = create_engine(engine.url)

    def session():
        with Session(counting) as own:
            driver = own.connection().connection.driver_connection
            driver.set_progress_handler(step, 1)
            try:
                yield own
            finally:
                driver.set_progress_handler(None, 0)

    monkeypatch.setitem(app.dependency_overrides, api_module.get_db, session)

    def work(query):
        steps[0] = 0
        response = client.get("/api/news", params={"limit": 4, **query})
        assert response.status_code == 200, response.text
        assert len(response.json()["items"]) == 4
        return steps[0], response.json()["meta"]

    try:
        measured = []
        for first, last in ((0, 60), (60, 1200)):
            add(first, last)
            work(params)  # an engine's first request reads the schema
            first_page, meta = work(params)
            next_page, _ = work({**params, "cursor": meta["next_cursor"]})
            measured.append((first_page, next_page, meta["total"]))
    finally:
        counting.dispose()
    (few, few_next, few_total), (many, many_next, many_total) = measured
    assert (
        (many_total == few_total)
        if "symbol" in params
        else (many_total > 15 * few_total)
    )
    assert few > 100, "the steps are not counted"
    assert many <= 1.3 * few and many_next <= 1.3 * few_next, (
        f"{few_total} items: {few} and {few_next} steps, "
        f"{many_total} items: {many} and {many_next}"
    )


@pytest.mark.parametrize(
    "params",
    [
        {"symbol": "2330"},
        {"symbol": "2330", "category": "domestic", "verified_only": True},
        {"symbol": "2330", "source_kind": "media", "watchlist_only": True},
        {"watchlist_only": True},
    ],
    ids=["symbol", "tab", "official", "watchlist"],
)
def test_the_news_of_a_stock_is_listed_without_its_rows(db, params):
    """5,509 rows all over news_items were most of a first open's time (#1956)."""

    stock(db, "2330", is_watchlisted=True)
    db.add_all(item(f"a{n}", symbols_json=["TWSE:2330"]) for n in range(5))
    db.commit()
    assert update_news_list(db)["status"] == "updated"
    read = set()

    def note(action, table, _column, _database, _source):
        if action == sqlite3.SQLITE_READ:
            read.add(table)
        return sqlite3.SQLITE_OK

    asked = dict.fromkeys(
        ("after", "q", "category", "symbol", "theme_id", "source_kind")
        + ("impact_direction", "time_consistency")
    ) | {"verified_only": False, "watchlist_only": False}
    driver = db.connection().connection.driver_connection
    driver.set_authorizer(note)
    try:
        ids, more, total = api_module._made_news_page(
            db, limit=3, **{**asked, **params}
        )
    finally:
        driver.set_authorizer(None)
    assert (len(ids), more, total) == (3, True, 5)
    assert "news_item_symbols" in read and "news_items" not in read


def test_part_of_a_code_and_the_watchlist_are_not_multiplied(db):
    """Many codes match and the watched stock has much news: one after the other, not each by each."""

    count = 400
    stock(db, "2330", is_watchlisted=True)
    db.add_all(item(f"a{n}", symbols_json=["TWSE:2330"]) for n in range(count))
    db.add_all(item(f"b{n}", symbols_json=[f"TWSE:2{n:04d}"]) for n in range(count))
    db.commit()
    assert update_news_list(db)["status"] == "updated"
    asked = dict.fromkeys(
        ("after", "q", "category", "theme_id", "source_kind")
        + ("impact_direction", "time_consistency")
    ) | {"verified_only": False, "limit": 20}
    driver = db.connection().connection.driver_connection

    def work(**params):
        steps = [0]

        def step():
            steps[0] += 1

        driver.set_progress_handler(step, 1)
        try:
            page = api_module._made_news_page(db, **asked, **params)
        finally:
            driver.set_progress_handler(None, 0)
        return steps[0], page[2]

    every, total = work(symbol="2", watchlist_only=False)
    watched, watched_total = work(symbol="2", watchlist_only=True)
    assert (total, watched_total) == (2 * count, count)
    assert every > 10_000, "the steps are not counted"
    assert watched <= 1.5 * every, f"{every} steps, {watched} with the watchlist"


# --- the migration --------------------------------------------------------------------


def _config(engine):
    from alembic.config import Config

    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    return config


def _made(engine):
    """The tables' columns, keys and kind, and the triggers' SQL."""

    found = inspect(engine)
    with engine.connect() as connection:
        triggers = connection.exec_driver_sql(
            "SELECT name, sql FROM sqlite_master WHERE type = 'trigger' "
            "AND name LIKE 'news_list_%' ORDER BY name"
        ).all()
        kinds = connection.exec_driver_sql(
            "SELECT name, wr FROM pragma_table_list WHERE name IN "
            f"{TABLES} ORDER BY name"
        ).all()
    columns = {
        name: (
            [
                (c["name"], str(c["type"]), c["nullable"])
                for c in found.get_columns(name)
            ],
            found.get_pk_constraint(name)["constrained_columns"],
        )
        for name in TABLES
    }
    return columns, [tuple(row) for row in kinds], [tuple(row) for row in triggers]


def test_the_migration_goes_down_and_up_and_is_the_models(tmp_path, engine):
    pytest.importorskip("alembic")
    from alembic import command

    migrated = create_engine(f"sqlite:///{(tmp_path / 'migrated.db').as_posix()}")
    enable_sqlite_foreign_keys(migrated)
    config = _config(migrated)
    try:
        command.upgrade(config, REVISION)
        with Session(migrated) as db:
            db.add(item("a"))
            db.commit()
            assert update_news_list(db)["status"] == "updated"
        command.downgrade(config, PREVIOUS)
        assert not set(TABLES) & set(inspect(migrated).get_table_names())
        with Session(migrated) as db:  # no trigger is left to write to a dropped table
            db.add(item("b"))
            db.commit()
        # To the head: a later migration that makes news_items or events again (as
        # batch_alter_table does) drops their triggers, and must put them back.
        command.upgrade(config, "head")
        made = _made(migrated)
        assert made == _made(engine)
        assert len(made[2]) == 5
        with Session(migrated) as db:
            assert not news_list_is_current(db)
            assert update_news_list(db)["added"] == 2
            assert db.scalar(
                select(NewsListTotal.total).where(
                    NewsListTotal.scope == "category=domestic"
                )
            ) == len(db.scalars(select(NewsItem)).all())
            assert db.scalars(select(NewsItemSymbol)).all() == []
    finally:
        migrated.dispose()


def test_the_fallback_upgrade_makes_them_too(tmp_path, engine, monkeypatch):
    monkeypatch.setattr(migrations, "ALEMBIC_CONFIG_PATH", tmp_path / "absent.ini")
    other = create_engine(f"sqlite:///{(tmp_path / 'fallback.db').as_posix()}")
    enable_sqlite_foreign_keys(other)
    try:
        migrations.upgrade_database(other)
        with other.begin() as connection:
            for name, _sql in _made(other)[2]:
                connection.exec_driver_sql(f"DROP TRIGGER {name}")
        migrations.upgrade_database(other)
        assert _made(other) == _made(engine)
    finally:
        other.dispose()
