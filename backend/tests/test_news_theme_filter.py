"""``/api/news`` keeps one theme's news without asking every item for its themes (#1824).

The request used to run several statements per stored item (about 70,000 on the production copy, 49 to
62 seconds, past nginx's 60 as 504).  One test pins the statement count to the page, whatever the list
holds; the others compare the SQL condition with ``_news_theme_ids``, the per-item rule the news cards
still use, so the two cannot drift apart.  The last ones do the same for ``symbol`` and for the page's
relations (#1956), and for the list itself: the rows a page reads, and its deduplication, order and
total against the walk over the whole list it replaced (#1961).
"""

from __future__ import annotations

import base64
import json
import random
import sqlite3
import sys
from contextlib import contextmanager
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import JSON, create_engine, event, select, text
from sqlalchemy.orm import sessionmaker

import app.api as api_module
import app.main as main_module
from app.db import enable_sqlite_foreign_keys
from app.main import app
from app.migrations import upgrade_database
from app.models import (
    Event,
    GroupMembership,
    Instrument,
    NewsItem,
    RawPayload,
    ThemeGroup,
)
from app.taxonomy import INDUSTRY_DISPLAY_ZH, canonical_group_id

DAY = date(2026, 10, 1)
SEMI = canonical_group_id("industry", "Semiconductor")
SHIPPING = canonical_group_id("industry", "Shipping")
SOURCE = "official|exchange=TWSE"


@pytest.fixture
def engine(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'news.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    yield engine
    engine.dispose()


@pytest.fixture
def db(engine):
    with sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)() as db:
        yield db


@pytest.fixture
def client(engine, monkeypatch):
    make = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)

    def override_get_db():
        with make() as session:
            yield session

    monkeypatch.setattr(main_module, "check_database_readiness", lambda: None)
    # The rows below are written as they are to be read; a projection would rewrite them.
    monkeypatch.setattr(api_module, "ensure_news_projection", lambda db: False)
    app.dependency_overrides[api_module.get_db] = override_get_db
    with TestClient(app, base_url="http://127.0.0.1:8000") as test_client:
        yield test_client
    app.dependency_overrides.pop(api_module.get_db, None)


@contextmanager
def statements(engine):
    sent: list[str] = []

    def before(_conn, _cursor, statement, _params, _context, _many):
        sent.append(statement)

    event.listen(engine, "before_cursor_execute", before)
    try:
        yield sent
    finally:
        event.remove(engine, "before_cursor_execute", before)


def industry(db, label, **overrides):
    values = {
        "id": canonical_group_id("industry", label),
        "name": f"Industry · {label}",
        "display_name_zh": INDUSTRY_DISPLAY_ZH[label],
        "group_type": "official_industry",
        "name_status": "official",
        "active": True,
        **overrides,
    }
    db.add(ThemeGroup(**values))
    db.flush()


def stock(db, symbol, label="Semiconductor", exchange="TWSE"):
    row = Instrument(
        exchange=exchange,
        symbol=symbol,
        name=symbol,
        instrument_type="stock",
        industry=label,
        status="active",
    )
    db.add(row)
    db.flush()
    return row


def member(db, group_id, item, start=date(2020, 1, 1), end=None, source=SOURCE):
    db.add(
        GroupMembership(
            group_id=group_id,
            instrument_id=item.id,
            valid_from=start,
            valid_to=end,
            source=source,
        )
    )
    db.flush()


def news(db, key, *, of=None, day=DAY, **overrides):
    """A news item: of a stock's event on ``day``, or a feed item without an event."""

    event_id = None
    if of is not None:
        row = Event(
            instrument_id=of.id,
            event_date=day,
            event_type="material",
            title=key,
            source="mops_material_information",
        )
        db.add(row)
        db.flush()
        event_id = row.id
    values = {
        "canonical_key": key,
        "source_name": "fixture",
        "title": key,
        "event_id": event_id,
        "display_time": datetime(2026, 10, 1, 9),
        "time_basis": "published",
        "time_precision": "datetime",
        "collected_at": datetime(2026, 10, 1, 10),
        **overrides,
    }
    db.add(NewsItem(**values))
    db.flush()


def listed(client, **params):
    """The titles of every page, two items a page, and the total of the first."""

    titles, total, cursor = [], None, None
    while True:
        query = {"limit": 2, **params, **({"cursor": cursor} if cursor else {})}
        response = client.get("/api/news", params=query)
        assert response.status_code == 200, response.text
        body = response.json()
        titles += [item["title"] for item in body["items"]]
        total = body["meta"]["total"] if total is None else total
        cursor = body["meta"]["next_cursor"]
        if not cursor:
            return titles, total


@pytest.mark.parametrize(
    "params",
    [{"theme_id": SEMI}, {}, {"q": "item"}, {"symbol": "2330"}, {"theme_id": "none"}],
    ids=["theme", "all", "q", "symbol", "unknown-theme"],
)
def test_the_statement_count_does_not_grow_with_the_news(db, engine, client, params):
    industry(db, "Semiconductor")
    tsmc = stock(db, "2330")
    member(db, SEMI, tsmc)

    def add(first, last):
        for n in range(first, last):
            at = datetime(2026, 10, 1) - timedelta(minutes=n)
            symbols = {"symbols_json": ["2330"]}
            if n % 2:
                news(db, f"item {n:03d}", of=tsmc, display_time=at, **symbols)
            else:
                news(
                    db,
                    f"item {n:03d}",
                    display_time=at,
                    theme_ids_json=[SEMI],
                    **symbols,
                )
            # A row from before the stored display time: its order comes from the event's date.
            old = tsmc if n % 2 else None
            news(
                db, f"old {n:03d}", of=old, display_time=None, time_basis="x", **symbols
            )
        db.commit()

    def count():
        with statements(engine) as sent:
            response = client.get("/api/news", params={"limit": 10, **params})
        assert response.status_code == 200, response.text
        return len(sent), response.json()["meta"]["total"]

    add(0, 20)
    few, few_total = count()
    add(20, 200)
    many, many_total = count()
    assert many == few, (
        f"{few} statements for {few_total} items, {many} for {many_total}"
    )
    if params.get("theme_id") != "none":
        assert many_total == few_total * 10


@pytest.fixture
def mixed(db):
    """Members inside and outside their period, and every kind of relation that must not count."""

    industry(db, "Semiconductor")
    industry(db, "Shipping", name_status="pending")
    db.add(ThemeGroup(id="closed", name="closed", active=False))
    db.flush()
    now, left, unsourced, moved, twice = (
        stock(db, symbol) for symbol in ("2330", "2303", "2454", "2603", "3711")
    )
    member(db, SEMI, now, start=DAY)
    member(db, SEMI, left, end=DAY)
    member(db, SEMI, unsourced, source="official")
    moved.industry = "Shipping"
    member(db, SEMI, moved)
    member(db, SHIPPING, moved)
    member(db, SEMI, twice, start=date(2020, 1, 1), end=date(2026, 9, 1))
    member(db, SEMI, twice, start=date(2026, 8, 1))
    outsider = stock(db, "1101")
    before, after = DAY - timedelta(days=1), DAY + timedelta(days=1)
    news(db, "first day", of=now)
    news(db, "before the first day", of=now, day=before)
    news(db, "last day", of=left)
    news(db, "after the last day", of=left, day=after)
    news(db, "membership without its exchange", of=unsourced)
    news(db, "stock of another industry", of=moved)
    news(db, "two periods", of=twice, day=date(2026, 8, 15))
    # An item with an event is judged by the membership, never by what is stored on it.
    news(db, "no member, stored theme", of=outsider, theme_ids_json=[SEMI])
    news(db, "conflict", of=now, time_consistency="conflict")
    news(db, "conflict feed", theme_ids_json=[SEMI], time_consistency="conflict")
    news(db, "feed", theme_ids_json=[SHIPPING, SEMI])
    news(db, "feed of a pending theme", theme_ids_json=[SHIPPING, "closed"])
    news(db, "feed of a longer id", theme_ids_json=[f"{SEMI}0", f"x{SEMI}"])
    news(db, "feed without themes", theme_ids_json=[])
    news(db, "feed with null", theme_ids_json=JSON.NULL)
    news(db, "hidden", theme_ids_json=[SEMI], status="hidden")
    db.commit()


def test_a_theme_keeps_the_news_the_item_rule_gives_it(db, client, mixed):
    rows = db.scalars(select(NewsItem).where(NewsItem.status == "active")).all()
    for theme_id in (SEMI, SHIPPING, "closed", "no-such-theme"):
        by_rule = {
            row.title for row in rows if theme_id in api_module._news_theme_ids(db, row)
        }
        titles, total = listed(client, theme_id=theme_id)
        assert (set(titles), len(titles), total) == (
            by_rule,
            len(by_rule),
            len(by_rule),
        )
        if theme_id == SEMI:
            assert by_rule == {"first day", "last day", "two periods", "feed"}
        else:
            assert by_rule == set()


def test_a_theme_never_lists_conflicting_times(client, mixed):
    assert listed(client, time_consistency="conflict")[1] == 2
    assert listed(client, time_consistency="conflict", theme_id=SEMI) == ([], 0)


def test_a_duplicate_outside_the_theme_does_not_hide_the_themes_item(db, client):
    """Only a kept item takes its cluster; the newer one here is not the theme's."""

    industry(db, "Semiconductor")
    newer = datetime(2026, 10, 1, 12)
    news(db, "elsewhere", dedupe_cluster_id="c", display_time=newer)
    news(db, "in the theme", dedupe_cluster_id="c", theme_ids_json=[SEMI])
    news(db, "again", dedupe_cluster_id="c", theme_ids_json=[SEMI], display_time=None)
    db.commit()
    assert listed(client, theme_id=SEMI) == (["in the theme"], 1)
    assert listed(client) == (["elsewhere"], 1)


def test_an_item_without_a_stored_time_is_ordered_by_its_events_date(db, client):
    tsmc = stock(db, "2330")
    untimed = {"display_time": None, "time_basis": "x", "of": tsmc}
    news(db, "event of the 2nd", day=date(2026, 10, 2), **untimed)
    news(db, "event of the 1st", day=date(2026, 9, 30), **untimed)
    news(db, "stored on the 1st")
    db.commit()
    assert listed(client)[0] == [
        "event of the 2nd",
        "stored on the 1st",
        "event of the 1st",
    ]


def test_the_list_reads_an_event_only_for_an_item_without_its_own_date(
    db, engine, client
):
    """The date falls back to the event's, but a dated item's event is not read (#1869).

    The plan is the same either way, so the event dates SQLite takes are counted
    as the list's own statement runs.
    """

    industry(db, "Semiconductor")
    tsmc = stock(db, "2330")
    member(db, SEMI, tsmc)
    untimed = {"display_time": None, "time_basis": "x", "of": tsmc}
    for day in (3, 4, 5):
        # Its own date, not its event's.
        news(db, f"own {day}", event_date=date(2026, 10, day), **untimed)
    news(db, "event's 6", day=date(2026, 10, 6), **untimed)
    news(db, "event's 2", day=date(2026, 10, 2), **untimed)
    db.commit()
    with statements(engine) as sent:
        order = listed(client, theme_id=SEMI, limit=10)[0]
    assert order == ["event's 6", "own 5", "own 4", "own 3", "event's 2"]
    items = client.get("/api/news", params={"theme_id": SEMI}).json()["items"]
    assert [item["display_time"][:10] for item in items] == [
        f"2026-10-0{day}" for day in (6, 5, 4, 3, 2)
    ]

    [statement] = [s for s in sent if "json_each" in s]
    read = "SELECT events.event_date"
    assert read in statement, statement
    counted: list[str] = []

    def count(value):
        counted.append(value)
        return value

    parameters: list = []

    def before(_conn, _cursor, sql, values, _context, _many):
        if sql == statement:
            parameters.append(values)

    event.listen(engine, "before_cursor_execute", before)
    try:
        client.get("/api/news", params={"theme_id": SEMI})
    finally:
        event.remove(engine, "before_cursor_execute", before)
    with engine.connect() as connection:
        connection.connection.driver_connection.create_function("counted", 1, count)
        connection.exec_driver_sql(
            statement.replace(read, "SELECT counted(events.event_date)"), parameters[0]
        ).all()
    assert set(counted) == {"2026-10-02", "2026-10-06"}


def test_an_item_whose_event_is_gone_is_judged_by_its_stored_themes(db, client):
    """``_news_theme_ids`` finds no event and falls back; the list must do the same."""

    industry(db, "Semiconductor")
    db.commit()
    db.execute(text("PRAGMA foreign_keys=OFF"))  # else the row cannot be written
    news(db, "event gone", event_id=999, theme_ids_json=[SEMI])
    news(db, "event gone, no theme", event_id=998)
    db.commit()
    rows = db.scalars(select(NewsItem)).all()
    assert len(rows) == 2 and db.get(Event, 999) is None
    by_rule = [r.title for r in rows if SEMI in api_module._news_theme_ids(db, r)]
    assert listed(client, theme_id=SEMI) == (by_rule, 1) == (["event gone"], 1)


def test_a_theme_is_read_from_its_own_events_not_from_the_whole_news_table(
    db, engine, client
):
    """The filter starts at the theme's stocks; it used to read every stored item's row (#1866).

    About 190 MB from disk a request on the production copy once the pages had left the memory.
    """

    industry(db, "Semiconductor")
    stocks = [stock(db, f"{2300 + n}") for n in range(30)]
    for item in stocks:
        member(db, SEMI, item)
        news(db, f"of {item.symbol}", of=item)
    db.commit()
    sent = []

    def before(_conn, _cursor, statement, parameters, _context, _many):
        if "json_each" in statement:
            sent.append((statement, parameters))

    event.listen(engine, "before_cursor_execute", before)
    try:
        assert client.get("/api/news", params={"theme_id": SEMI}).status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", before)
    [(statement, parameters)] = sent
    with engine.connect() as connection:
        plan = [
            row[-1]
            for row in connection.exec_driver_sql(
                f"EXPLAIN QUERY PLAN {statement}", parameters
            )
        ]
    news_lines = [line for line in plan if "news_items" in line]
    assert news_lines and not [
        line for line in news_lines if line.startswith("SCAN")
    ], plan
    # The page's rows are fetched by id, and the events by the members' stocks.
    assert "rowid=?" in news_lines[0], plan
    [events_line] = [
        line for line in plan if "events" in line and "instrument_id=?" in line
    ]
    assert "USING COVERING INDEX" in events_line, plan
    # The items without an event come from the index of those that name a theme (0089).
    [feed_line] = [line for line in news_lines if "ix_news_feed_themes" in line]
    assert "USING COVERING INDEX" in feed_line, plan
    # Whether an item's event is gone is asked of an index too, never of each event's row (#1869).
    # What is read by row is the date of a kept item without its own
    # (test_the_list_reads_an_event_only_for_an_item_without_its_own_date).
    others = [line for line in plan if "events" in line and line != events_line]
    by_row = [line for line in others if "USING COVERING INDEX" not in line]
    assert len(others) - len(by_row) == 1, plan
    assert set(by_row) == {"SEARCH events USING INTEGER PRIMARY KEY (rowid=?)"}, plan


@pytest.fixture
def coded(db):
    """Bare codes, ``exchange:code``, several stocks in one item, and none."""

    tsmc = stock(db, "2330")
    news(db, "official", of=tsmc, symbols_json=["2330"])
    news(db, "official, chronology in conflict", of=tsmc, symbols_json=[])
    news(db, "feed", symbols_json=["TWSE:2330"])
    news(db, "feed of two", symbols_json=["TPEX:6488", "TWSE:2330"])
    news(db, "longer code", symbols_json=["TWSE:23301"])
    news(db, "letter", symbols_json=["TWSE:00632R"])
    news(db, "split over two", symbols_json=["TWSE:1123", "TWSE:3011"])
    news(db, "another", symbols_json=["TPEX:5347"])
    news(db, "no stock, code in the title 2330", symbols_json=[])
    news(db, "null", symbols_json=JSON.NULL)
    news(db, "hidden", symbols_json=["2330"], status="hidden")
    db.commit()


@pytest.mark.parametrize(
    ("symbol", "count"),
    [
        ("2330", 4),
        (" 2330 ", 4),
        ("33", 4),
        ("632r", 1),
        ("00632R", 1),
        ("tpex:", 2),
        ("TWSE:2330", 3),
        ("9999", 0),
        ("%", 0),
        ("_", 0),
        ('"', 0),
        ("[", 0),
        ("null", 0),
        ("臺", 0),
        ("  ", 10),
    ],
)
def test_a_symbol_keeps_the_news_with_the_text_in_one_of_its_codes(
    db, client, coded, symbol, count
):
    """Any part of a code in any case, as the list compared them item by item before (#1956)."""

    rows = db.scalars(select(NewsItem).where(NewsItem.status == "active")).all()
    needle = symbol.strip().casefold()
    by_rule = {
        row.title
        for row in rows
        if not needle
        or any(needle in str(code).casefold() for code in row.symbols_json or [])
    }
    titles, total = listed(client, symbol=symbol)
    assert (set(titles), len(titles), total) == (by_rule, count, count)


def test_a_symbols_list_does_not_read_the_news_of_other_stocks(db, engine, client):
    """The database keeps the stock's items; every stored item used to be read (#1956)."""

    for n in range(40):
        news(db, f"other {n}", symbols_json=[f"TWSE:{1100 + n}"])
    news(db, "elsewhere", dedupe_cluster_id="c", symbols_json=["TWSE:2303"])
    news(db, "the stock's", dedupe_cluster_id="c", symbols_json=["TWSE:2330"])
    db.commit()
    sent = []

    def before(_conn, _cursor, statement, parameters, _context, _many):
        if "news_items" in statement:
            sent.append((statement, parameters))

    event.listen(engine, "before_cursor_execute", before)
    try:
        # Another stock's item of the same cluster does not hide it either.
        assert listed(client, symbol="2330") == (["the stock's"], 1)
    finally:
        event.remove(engine, "before_cursor_execute", before)
    read = set()
    with engine.connect() as connection:
        for statement, parameters in sent:
            rows = connection.exec_driver_sql(statement, parameters).mappings()
            read |= {row["canonical_key"] for row in rows if "canonical_key" in row}
    # The list's row with the total has no key.
    assert read - {None} == {"the stock's"}


def test_the_statement_count_does_not_grow_with_the_page(db, engine, client):
    """Ten items and fifty cost the same: no relation is asked for item by item (#1956)."""

    industry(db, "Semiconductor")
    industry(db, "Shipping")
    db.add_all(RawPayload(id=n + 1, source="s", endpoint=f"/{n}") for n in range(60))
    db.flush()
    for n in range(60):
        item = stock(db, f"{3000 + n}")
        member(db, SEMI, item)
        at = {"display_time": datetime(2026, 10, 1) - timedelta(minutes=n)}
        if n % 2:
            news(db, f"{n}", of=item, symbols_json=["2330", item.symbol], **at)
        else:
            codes = ["TWSE:2330", f"TWSE:{item.symbol}"]
            themes = [SHIPPING, SEMI][: 1 + n % 4 // 2]
            relations = {"symbols_json": codes, "theme_ids_json": themes}
            news(db, f"{n}", raw_payload_id=n + 1, **relations, **at)
    db.commit()

    def count(limit):
        with statements(engine) as sent:
            response = client.get(
                "/api/news", params={"symbol": "2330", "limit": limit}
            )
        items = response.json()["items"]
        assert len(items) == limit
        return len(sent), items

    client.get("/api/news")  # what a new process reads once
    few, _ = count(10)
    many, items = count(50)
    assert many == few, f"{few} statements for 10 items, {many} for 50"
    for n, item in enumerate(items):
        official = bool(n % 2)
        assert [row["symbol"] for row in item["instruments"]] == [f"{3000 + n}"]
        assert item["theme_ids"] == (
            [SEMI] if official else [SHIPPING, SEMI][: 1 + n % 4 // 2]
        )
        assert [row["theme_id"] for row in item["themes"]] == item["theme_ids"]
        assert item["provenance"]["endpoint"] == (None if official else f"/{n}")


class CountingCursor(sqlite3.Cursor):
    """Counts the rows handed to the program."""

    read = 0

    def _count(self, rows):
        CountingCursor.read += len(rows)
        return rows

    def fetchall(self):
        return self._count(super().fetchall())

    def fetchmany(self, *size):
        return self._count(super().fetchmany(*size))

    def fetchone(self):
        row = super().fetchone()
        self._count([] if row is None else [row])
        return row


class CountingConnection(sqlite3.Connection):
    def cursor(self, factory=CountingCursor):
        return super().cursor(factory)


@pytest.mark.parametrize(
    "params",
    [
        {"category": "domestic"},
        {"source_kind": "media"},
        {"category": "domestic", "q": "item"},
        {"category": "domestic", "verified_only": True},
        {"category": "domestic", "watchlist_only": True},
        {"category": "domestic", "symbol": "2330"},
        {},
    ],
    ids=["category", "source", "q", "verified", "watchlist", "symbol", "all"],
)
def test_the_rows_a_page_reads_do_not_grow_with_the_news(
    db, engine, client, monkeypatch, params
):
    """A page used to read every item of its tab into the program: 24,522 on the production copy (#1961)."""

    stock(db, "2330").is_watchlisted = True

    def add(first, last):
        for n in range(first, last):
            news(
                db,
                f"item {n:03d}",
                category="domestic",
                source_kind="media",
                symbols_json=["TWSE:2330"],
                # Each fourth item repeats the one before it.
                dedupe_cluster_id=f"c{n - 1 if n % 4 == 3 else n}",
                display_time=datetime(2026, 10, 1) - timedelta(minutes=n),
            )
        db.commit()

    counting = create_engine(engine.url, connect_args={"factory": CountingConnection})

    def session():
        with sessionmaker(bind=counting)() as counted:
            yield counted

    monkeypatch.setitem(app.dependency_overrides, api_module.get_db, session)

    def count():
        CountingCursor.read = 0
        response = client.get("/api/news", params={"limit": 10, **params})
        assert response.status_code == 200, response.text
        assert len(response.json()["items"]) == 10
        return CountingCursor.read, response.json()["meta"]["total"]

    add(0, 40)
    few, few_total = count()
    add(40, 400)
    many, many_total = count()
    counting.dispose()
    assert (few_total, many_total) == (30, 300)
    # The first request of an engine reads a row or two more.
    assert few > 10 and many <= few, (
        f"{few} rows read for {few_total} items, {many} for {many_total}"
    )


def walked(db, *, q=None, related=False, watched=None):
    """The list as ``/api/news`` made it before #1961: every item, one after the other."""

    rows = db.scalars(select(NewsItem).order_by(*api_module._news_order_by())).all()
    kept, seen = [], set()
    for row in rows:
        keys = {row.canonical_key, row.dedupe_cluster_id, row.content_hash} - {None, ""}
        text_ = " ".join(
            [
                row.title or "",
                row.summary or "",
                row.source_name or "",
                " ".join(row.symbols_json or []),
            ]
        ).casefold()
        if (
            keys & seen
            or (q and q.strip().casefold() not in text_)
            or (related and not row.symbols_json)
            or (
                watched is not None and not watched.intersection(row.symbols_json or [])
            )
        ):
            continue
        seen |= keys
        kept.append(row)

    def key(row):
        at, basis, precision = api_module._news_time_view(db, row)
        return (
            at or datetime.min,
            api_module._NEWS_TIME_BASIS_RANK[basis],
            api_module._NEWS_TIME_PRECISION_RANK[precision],
            row.canonical_key,
            row.id,
        )

    return [row.title for row in sorted(kept, key=key, reverse=True)]


@pytest.mark.parametrize("seed", range(8))
def test_a_page_is_the_same_as_the_walk_over_the_whole_list(db, client, seed):
    """Few keys over three columns: chains, keys of another column, empty ones, equal times."""

    pick = random.Random(seed)
    tsmc = stock(db, "2330")
    tsmc.is_watchlisted = True
    stock(db, "6285")
    numbers = list(range(60))
    pick.shuffle(numbers)
    # The more keys, the shorter the chains.
    others = [None, "", *(f"k{n:02d}" for n in range(pick.choice([20, 60, 150])))]
    for n in numbers:
        day = date(2026, 10, pick.randint(1, 4))
        midnight = datetime.combine(day, datetime.min.time())
        news(
            db,
            f"k{n:02d}",
            of=pick.choice([None, tsmc]),
            day=day,
            title=f"t{n} {pick.choice(['台積電', 'TSMC', 'tsmc'])}",
            summary=pick.choice([None, "", "Straße", "K 線"]),
            symbols_json=pick.choice([[], ["2330"], ["TWSE:6285", "TWSE:2330"]]),
            dedupe_cluster_id=pick.choice(others),
            content_hash=pick.choice(others),
            display_time=pick.choice([None, midnight, midnight + timedelta(hours=9)]),
            time_basis=pick.choice(["published", "event_date", "collected", "x"]),
            time_precision=pick.choice(["datetime", "date"]),
            published_at=pick.choice([None, midnight]),
            event_at=pick.choice([None, midnight]),
            event_date=pick.choice([None, day]),
        )
    db.commit()
    for params, rule in (
        ({}, {}),
        ({"q": "TSMC"}, {"q": "TSMC"}),
        ({"q": "strasse"}, {"q": "strasse"}),
        ({"verified_only": True}, {"related": True}),
        ({"watchlist_only": True}, {"watched": {"2330", "TWSE:2330"}}),
    ):
        expected = walked(db, **rule)
        assert listed(client, limit=7, **params) == (expected, len(expected)), params


def test_the_search_folds_every_character_as_python_does(db, client):
    """SQLite's ``lower`` knows A to Z; the rest is replaced from Python's own table."""

    folding = [c for c in map(chr, range(128, sys.maxunicode + 1)) if c.casefold() != c]
    # What a needle is made of does not change when folded again.
    assert all(c.casefold().casefold() == c.casefold() for c in folding)
    for title in ("ＡＢＣ 晶片", "Straße", "300 K", "ﬁnance", "İstanbul", "50%_a"):
        news(db, title, summary="摘要", symbols_json=["TWSE:2330", "TPEX:6285"])
    db.commit()
    for q in (
        *("ａｂｃ", "ＡＢＣ", "STRASSE", "straße", "300 k", "FINANCE", "i̇stan"),
        *("%", "_", "晶片 摘要", "摘要 fixture", "fixture twse:2330 tpex", "2330 6285"),
        *("abc", "istanbul", "無", "ss", "f"),
    ):
        expected = walked(db, q=q)
        assert listed(client, q=q) == (expected, len(expected)), q
    assert listed(client, q="300 k")[1] == listed(client, q="FINANCE")[1] == 1


WHOLE_INDEX = "SCAN news_items USING COVERING INDEX ix_news_list"
ONE_CATEGORY = "SEARCH news_items USING COVERING INDEX ix_news_list (category=?)"


def list_plan(engine, client, **params):
    """How SQLite reads the list of the one item ``item``."""

    sent = []

    def before(_conn, _cursor, statement, parameters, _context, _many):
        if "WITH listed" in statement:
            sent.append((statement, parameters))

    event.listen(engine, "before_cursor_execute", before)
    try:
        assert listed(client, **params) == (["item"], 1)
    finally:
        event.remove(engine, "before_cursor_execute", before)
    [(statement, parameters)] = sent
    with engine.connect() as connection:
        return [
            row[-1]
            for row in connection.exec_driver_sql(
                f"EXPLAIN QUERY PLAN {statement}", parameters
            )
        ]


@pytest.mark.parametrize(
    "params, read",
    [
        ({"category": "domestic"}, ONE_CATEGORY),
        ({"category": "domestic", "watchlist_only": True}, ONE_CATEGORY),
        ({"category": "domestic", "verified_only": True}, ONE_CATEGORY),
        ({"category": "domestic", "symbol": "2330"}, ONE_CATEGORY),
        ({"source_kind": "media"}, WHOLE_INDEX),
        ({"symbol": "2330"}, WHOLE_INDEX),
        ({"time_consistency": "verified"}, WHOLE_INDEX),
        ({}, WHOLE_INDEX),
    ],
    ids=[
        "tab",
        "tab watchlist",
        "tab verified",
        "tab symbol",
        "official tab",
        "symbol",
        "time consistency",
        "all",
    ],
)
def test_the_list_reads_its_index_and_not_the_rows(db, engine, client, params, read):
    """The rows took over 2 seconds for the first open of the day (#1956, #1961).

    A column the list starts to read and ``ix_news_list`` lacks fails here, and so does a
    filter that takes SQLite back to the index of its own column.
    """

    tsmc = stock(db, "2330")
    tsmc.is_watchlisted = True
    news(
        db,
        "item",
        of=tsmc,
        symbols_json=["2330"],
        category="domestic",
        source_kind="media",
    )
    db.commit()
    plan = list_plan(engine, client, **params)
    assert [line for line in plan if "news_items" in line] == [read], plan


def test_a_theme_in_a_tab_is_still_read_from_the_themes_own_items(db, engine, client):
    """With ``ix_news_list`` SQLite went through the whole tab for the theme's few items (#1956)."""

    industry(db, "Semiconductor")
    tsmc = stock(db, "2330")
    member(db, SEMI, tsmc)
    news(db, "item", of=tsmc, category="domestic")
    db.commit()
    plan = list_plan(engine, client, theme_id=SEMI, category="domestic")
    reads = [line for line in plan if "news_items" in line]
    assert "rowid=?" in reads[0], plan
    assert not [line for line in reads if "category=?" in line], plan


def test_a_search_in_the_official_tab_reads_the_rows_of_that_source(db, engine, client):
    """A search reads the title and the summary, which no index holds (#1956)."""

    news(db, "item", source_kind="official_disclosure")
    db.commit()
    plan = list_plan(engine, client, source_kind="official_disclosure", q="item")
    assert [line for line in plan if "news_items" in line] == [
        "SEARCH news_items USING INDEX ix_news_source_kind (source_kind=?)"
    ], plan


@pytest.mark.parametrize("params", [{}, {"theme_id": SEMI}], ids=["all", "theme"])
def test_the_list_is_made_once_in_every_sqlite(db, engine, client, params):
    """SQLite 3.40 makes a CTE that is read more than once by itself; 3.54 made this one nine times.

    The plan shows it only in a version that would, so the hint is looked for as well (#1961).
    """

    industry(db, "Semiconductor")
    member(db, SEMI, stock(db, "2330"))
    news(db, "item", theme_ids_json=[SEMI])
    db.commit()
    sent = []

    def before(_conn, _cursor, statement, parameters, _context, _many):
        if "WITH listed" in statement:
            sent.append((statement, parameters))

    event.listen(engine, "before_cursor_execute", before)
    try:
        assert listed(client, **params) == (["item"], 1)
    finally:
        event.remove(engine, "before_cursor_execute", before)
    [(statement, parameters)] = sent
    with engine.connect() as connection:
        plan = [
            row[-1]
            for row in connection.exec_driver_sql(
                f"EXPLAIN QUERY PLAN {statement}", parameters
            )
        ]
    for name in ("listed", "keyed", "placed", "kept", "dropped", "unsettled"):
        made = plan.count(f"MATERIALIZE {name}")
        assert made == 1, (name, made, sqlite3.sqlite_version, plan)
        assert f"{name} AS MATERIALIZED" in statement


@pytest.mark.parametrize("change", [{"id": 2**63}, {"canonical_key": "\ud800"}])
def test_a_cursor_sqlite_cannot_hold_is_refused(client, change):
    payload = {
        "display_time": "2026-10-01T09:00:00",
        "time_basis": "published",
        "time_precision": "datetime",
        "canonical_key": "item",
        "id": 1,
        **change,
    }
    cursor = base64.urlsafe_b64encode(json.dumps(payload).encode()).decode()
    assert client.get("/api/news", params={"cursor": cursor}).status_code == 400
