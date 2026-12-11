"""TPEx warrants of the research DB (Issues #1443, #1480).

The captures have the shape of the stored ``dailyQuotes`` answers (研究 volume,
2016-07-15 and 2026-11-10, read 2026-12-10): ``stat`` ok, ``date``, a
「上櫃股票行情」 table (its ROC date, 17 or 19 columns) and a 「管理股票」 table;
a holiday is both tables empty.  Warrant codes, name formats (「國泰XU」 before
2016-07, 「光環元富61售01」 after, 「臺銀金元大63展01」, 「元債20富邦56牛01」) and
the ``tpex_warrant_issue`` keys (the OpenAPI swagger) are real; the names,
codes and numbers of the securities are made up.
"""

from __future__ import annotations

import argparse
import copy
import json
import shutil
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, inspect, select
from sqlalchemy.orm import sessionmaker

from app import raw_paths
from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import (
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
    Warrant,
    WarrantUnderlyingDaily,
)
from worker import pipeline, sources
from worker import tpex_warrants as tw

OLD_FIELDS = [
    "代號", "名稱", "收盤", "漲跌", "開盤", "最高", "最低", "均價", "成交股數",
    "成交金額(元)", "成交筆數", "最後買價", "最後賣價", "發行股數",
    "次日 參考價", "次日 漲停價", "次日 跌停價",
]  # fmt: skip
NEW_FIELDS = [
    "代號", "名稱", "收盤", "漲跌", "開盤", "最高", "最低", "均價", "成交股數",
    "成交金額(元)", "成交筆數", "最後買價", "最後買量(張數)", "最後賣價",
    "最後賣量(張數)", "發行股數", "次日 參考價", "次日 漲停價", "次日 跌停價",
]  # fmt: skip

PRIME = date(2016, 6, 30)
D1 = date(2016, 7, 1)
HOLIDAY = date(2016, 7, 4)
D2 = date(2016, 7, 5)
D3 = date(2016, 7, 6)
DAYS = [PRIME, D1, D2, D3]
# Taipei 2026-12-10 13:00.
NOON = datetime(2026, 12, 10, 5, 0, tzinfo=timezone.utc)


def roc(day: date) -> str:
    return f"{day.year - 1911}/{day.month:02d}/{day.day:02d}"


def row(fields, code, name, volume=0, amount=0, issued=5_000_000):
    cells = {name_: "---" for name_ in fields}
    cells.update(
        {
            "代號": code,
            "名稱": name,
            "成交股數": f"{volume:,}",
            "成交金額(元)": f"{amount:,}",
            "發行股數": f"{issued:,}",
        }
    )
    return [cells[name_] for name_ in fields]


def quotes(day, rows, *, fields=OLD_FIELDS, managed=()):
    data = [row(fields, *item) for item in rows]
    return {
        "date": day.strftime("%Y%m%d"),
        "flagField": "千股",
        "stat": "ok",
        "tables": [
            {
                "title": "上櫃股票行情",
                "date": roc(day) if data else None,
                "totalCount": len(data),
                "fields": list(fields),
                "data": data,
                "notes": [],
            },
            {
                "title": "管理股票",
                "totalCount": len(managed),
                "fields": list(fields),
                "data": [row(fields, *item) for item in managed],
            },
        ],
    }


STOCKS = [
    ("5555", "乙電子"),
    ("6666", "丙科-KY"),
    # Neither 「戊生」 nor 「己電」 starts them.
    ("7777", "戊藥廠"),
    ("8888", "己光電"),
]
D1_WARRANTS = [
    # Listed before 2016-07, an old-format name: no underlying.
    ("720148", "國泰XU", 0, 0, 5_000_000),
    ("724628", "乙電子元大62購01", 339_000, 341_300, 10_000_000),
    ("72855P", "乙電子群益65售01", 30_000, 18_100, 6_000_000),
    ("70006C", "乙電子富邦56牛01", 1_000, 900, 5_000_000),
    ("70007B", "乙電子富邦56熊01", 2_000, 800, 5_000_000),
    ("70001X", "乙電子元大63展01", 3_000, 700, 5_000_000),
    # 「丙科-KY」: the name without -KY.
    ("724700", "丙科凱基5A購01", 5_000, 4_000, 5_000_000),
    # A TWSE underlying.
    ("724701", "丁積電統一5A購01", 7_000, 6_000, 5_000_000),
    # 「戊生」 and 「己電」 are not the day's names: tpex_warrant_issue gives them.
    ("724702", "戊生元大5A購01", 0, 0, 5_000_000),
    ("72703P", "己電元富5A售01", 11_000, 9_000, 8_000_000),
    # Nothing gives 「庚光」.
    ("724704", "庚光元大5A購01", 0, 0, 5_000_000),
]
ISSUE = [
    # 戊生: another issuer's warrant names the underlying 「戊生」.
    {
        "Date": "1151209",
        "Code": "730001",
        "Name": "戊生群益6B購02",
        "UnderlyingStockCode": "7777",
        "UnderlyingStock": "戊生",
        "Type": "認購",
    },
    # 己電: a warrant of the same underlying and issuer (標的＋發行商).
    {
        "Date": "1151209",
        "Code": "73002P",
        "Name": "己電元富7C售03",
        "UnderlyingStockCode": "8888",
        "UnderlyingStock": "己電子公司",
        "Type": "認售",
    },
]


def payloads():
    return {
        PRIME: quotes(PRIME, [*STOCKS, ("720148", "國泰XU")]),
        D1: quotes(D1, D1_WARRANTS, managed=STOCKS),
        HOLIDAY: quotes(HOLIDAY, []),
        D2: quotes(
            D2,
            [
                *STOCKS,
                ("724628", "乙電子元大62購01", 100_000, 90_000, 10_000_000),
                ("72855P", "乙電子群益65售01", 0, 0, 6_000_000),
                # A new listing.
                ("724629", "乙電子元大62購02", 20_000, 10_000, 5_000_000),
            ],
            fields=NEW_FIELDS,
        ),
        D3: quotes(
            D3,
            [
                *STOCKS,
                ("724628", "乙電子元大62購01", 0, 0, 10_000_000),
                # 724702 was off D2: here it is another warrant.
                ("724702", "乙電子永豐6A購01", 50_000, 30_000, 5_000_000),
            ],
        ),
    }


def twse_answer(day):
    return {
        "stat": "OK",
        "date": day.strftime("%Y%m%d"),
        "tables": [
            {
                "title": "價格指數",
                "fields": ["指數", "收盤指數"],
                "data": [["寶島", "1"]],
            },
            {
                "title": "每日收盤行情",
                "fields": ["證券代號", "證券名稱", "成交股數"],
                "data": [["2330", "丁積電", "1"]],
            },
        ],
    }


class Fetcher:
    def __init__(self, answer=None):
        self.answer = ISSUE if answer is None else answer
        self.calls: list[str] = []

    def __call__(self, endpoint):
        self.calls.append(endpoint)
        if isinstance(self.answer, Exception):
            raise self.answer
        return copy.deepcopy(self.answer)


def stored(raw):
    """The file on disk of RAW (a ``.json.gz`` since #1439)."""

    path = raw_paths.stored_file(raw_paths.payload_file(raw.payload_path))
    assert path is not None and path.suffix == ".gz"
    return path


def store(db, source, endpoint, payload, day):
    run = IngestionRun(
        run_type="fixture",
        source=source,
        run_date=day,
        status="success",
        request_key=f"fixture:{endpoint}:{day}",
    )
    db.add(run)
    db.flush()
    captured = sources.capture_payload(source, endpoint, payload, day.isoformat())
    return pipeline._upsert_raw_payload(db, run, captured)


def add_instrument(db, exchange, code, days, *, raw_id=None, status="active"):
    instrument = Instrument(
        market="TW",
        exchange=exchange,
        symbol=code,
        name=code,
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
                raw_payload_id=raw_id,
            )
        )
    db.flush()
    return instrument.id


@pytest.fixture
def factory(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setenv("STOCK_STORED_RAW_DIR", str(tmp_path / "raw"))
    engine = create_engine(f"sqlite:///{tmp_path / 'research.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    maker = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with maker() as db:
        for day, payload in payloads().items():
            store(db, "tpex", sources.TPEX_HISTORY_API, payload, day)
        twse = {
            day: store(db, "twse", f"twse-mi-index-{day}", twse_answer(day), day).id
            for day in DAYS
        }
        trading = [PRIME, D1, D2, D3]
        for code, _name in STOCKS:
            add_instrument(db, "TPEx", code, trading)
        # 2330's TWSE bars cite the day's TWSE capture.
        instrument = add_instrument(db, "TWSE", "2330", [])
        for day in trading:
            db.add(
                MarketBar(
                    instrument_id=instrument,
                    trading_date=day,
                    open=1,
                    high=1,
                    low=1,
                    close=1,
                    adj_close=1,
                    volume=1,
                    source="twse",
                    raw_payload_id=twse[day],
                )
            )
        db.commit()
    yield maker
    engine.dispose()


def run(factory, fetch=None, **kwargs):
    kwargs.setdefault("now", lambda: NOON)
    kwargs.setdefault("sleep", lambda _s: pytest.fail("slept outside the quiet hours"))
    with factory() as db:
        return tw.backfill(db, fetch=fetch or Fetcher(), **kwargs)


def warrants(factory):
    with factory() as db:
        return {
            (item.symbol, item.first_date): item for item in db.scalars(select(Warrant))
        }


def daily(factory):
    with factory() as db:
        ids = dict(db.execute(select(Instrument.id, Instrument.symbol)).all())
        return {
            (ids[item.instrument_id], item.trade_date): item
            for item in db.scalars(select(WarrantUnderlyingDaily))
        }


def instrument_id(factory, code):
    with factory() as db:
        return db.scalar(select(Instrument.id).where(Instrument.symbol == code))


def replace_capture(factory, day, payload):
    """The day's stored dailyQuotes capture is PAYLOAD instead."""

    with factory() as db:
        raw = db.scalar(
            select(RawPayload).where(
                RawPayload.endpoint == sources.TPEX_HISTORY_API,
                RawPayload.data_as_of == day.isoformat(),
            )
        )
        captured = sources.capture_payload(
            "tpex", sources.TPEX_HISTORY_API, payload, day.isoformat()
        )
        raw.payload_path, raw.sha256 = str(captured.payload_path), captured.sha256
        db.commit()


def day_meta(factory, day):
    with factory() as db:
        return db.scalar(
            select(IngestionRun.metadata_json).where(
                IngestionRun.request_key == f"tpex_warrants:{day.isoformat()}"
            )
        )


def counts(factory):
    with factory() as db:
        return (
            db.scalar(select(func.count()).select_from(Warrant)),
            db.scalar(select(func.count()).select_from(WarrantUnderlyingDaily)),
        )


# --- names -------------------------------------------------------------------------


def test_a_name_before_2016_07_names_no_underlying_and_one_after_does():
    assert tw.split_name("國泰XU") is None
    assert tw.split_name("P1永豐") is None
    assert tw.split_name("光環元富61售01") == ("光環元富", "售")
    assert tw.split_name("伍豐永豐5C購01") == ("伍豐永豐", "購")
    assert tw.split_name("櫃200富邦9A購01") == ("櫃200富邦", "購")
    assert tw.split_name("臺銀金元大63展01") == ("臺銀金元大", "展")


def test_the_kind_comes_from_the_name_else_the_code():
    assert tw.kind_of("724628", "購") == "call"
    assert tw.kind_of("72855P", "售") == "put"
    assert tw.kind_of("70006C", "牛") == "bull"
    assert tw.kind_of("70007B", "熊") == "bear"
    # 展: the code's X (bull) or Y (bear).
    assert tw.kind_of("70001X", "展") == "bull"
    assert tw.kind_of("70001Y", "展") == "bear"
    # An old-format name: the code (U, like P, is a put).
    assert tw.kind_of("720148", None) == "call"
    assert tw.kind_of("72453P", None) == "put"
    assert tw.kind_of("70016U", None) == "put"


def test_the_issuer_is_the_last_two_characters_and_the_rest_the_short_name():
    assert tw.short_name("乙電子元大") == "乙電子"
    assert tw.short_name("凌陽創永豐") == "凌陽創"
    assert tw.short_name("元債20富邦") == "元債20"
    assert tw.short_name("元大") is None
    names = {"乙電": ["a"], "乙電子": ["b"], "乙電子材": ["c"]}
    # The equal name, not the longer ones starting with it.
    assert tw.name_codes("乙電", names) == ({"a"}, "name_equal")
    # Cut: every name starting with it.
    assert tw.name_codes("乙電子材", names) == ({"c"}, "name_equal")
    assert tw.name_codes("乙", names) == ({"a", "b", "c"}, "name_prefix")
    assert tw.name_codes("丙", names) is None


# --- the capture -------------------------------------------------------------------


def test_the_parser_keeps_the_warrant_rows_and_the_other_names():
    parsed = tw.parse_quotes(payloads()[D1], D1)
    assert [item.code for item in parsed.warrants] == [w[0] for w in D1_WARRANTS]
    assert parsed.warrants[1] == tw.WarrantRow(
        "724628", "乙電子元大62購01", 339_000, 341_300, 10_000_000
    )
    # Stock rows (here in the 管理股票 table) are names, not warrants.
    assert parsed.names == dict(STOCKS)
    assert tw.parse_quotes(payloads()[HOLIDAY], HOLIDAY).warrants == []


@pytest.mark.parametrize(
    "breaking",
    [
        lambda p: p.update(stat="error"),
        lambda p: p.update(date="20160702"),
        lambda p: p["tables"][0].update(date="105/07/02"),
        lambda p: p["tables"][0]["fields"].__setitem__(13, "股數"),
        lambda p: p["tables"][0]["data"][0].pop(),
        lambda p: p["tables"][0]["data"][2].__setitem__(8, "1.5"),
        lambda p: p["tables"][0]["data"].append(list(p["tables"][0]["data"][1])),
        lambda p: p["tables"][0].update(totalCount=3),
        lambda p: p.update(tables=[p["tables"][1]]),
    ],
)
def test_a_capture_of_another_layout_does_not_read(breaking):
    payload = payloads()[D1]
    breaking(payload)
    with pytest.raises(tw.LayoutError):
        tw.parse_quotes(payload, D1)


# --- the run -----------------------------------------------------------------------


def test_the_run_writes_warrants_and_their_underlyings(factory):
    fetch = Fetcher()
    result = run(factory, fetch)
    assert result["status"] == "success", result
    assert fetch.calls == [tw.ISSUE_ENDPOINT]
    assert result["requests"] == 1
    assert result["captures"] == 4 and result["success"] == 4
    assert result["days_without_warrants"] == 1
    assert result["warrant_rows"] == 11 + 3 + 2
    stored = warrants(factory)
    assert len(stored) == 13

    old = stored[("720148", D1)]
    assert old.listed_before is True and old.kind == "call"
    assert old.instrument_id is None and old.unmatched_reason == "old_name_format"
    assert old.last_date == D1

    call = stored[("724628", D1)]
    assert call.instrument_id == instrument_id(factory, "5555")
    assert (call.match_method, call.underlying_name, call.underlying_symbol) == (
        "name_equal",
        "乙電子",
        "5555",
    )
    assert (call.kind, call.listed_before, call.last_date) == ("call", False, D3)
    assert call.issued_units == 10_000_000
    assert call.rule_version == tw.RULE_VERSION and call.source == tw.SOURCE
    assert stored[("72855P", D1)].kind == "put"
    assert stored[("72855P", D1)].last_date == D2
    assert [stored[(code, D1)].kind for code in ("70006C", "70007B", "70001X")] == [
        "bull",
        "bear",
        "bull",
    ]
    ky = stored[("724700", D1)]
    assert (ky.instrument_id, ky.underlying_name) == (
        instrument_id(factory, "6666"),
        "丙科",
    )
    twse = stored[("724701", D1)]
    assert twse.instrument_id == instrument_id(factory, "2330")

    by_issue_underlying = stored[("724702", D1)]
    assert by_issue_underlying.instrument_id == instrument_id(factory, "7777")
    assert by_issue_underlying.match_method == "issue_underlying"
    assert by_issue_underlying.underlying_name == "戊生"
    by_issue_name = stored[("72703P", D1)]
    assert by_issue_name.instrument_id == instrument_id(factory, "8888")
    assert by_issue_name.match_method == "issue_name"
    # The short name, not 「己電元富」 (標的＋發行商).
    assert by_issue_name.underlying_name == "己電"

    lost = stored[("724704", D1)]
    assert lost.instrument_id is None and lost.unmatched_reason == "no_name_match"
    assert lost.match_method is None and lost.underlying_name is None
    assert result["new_by_reason"]["no_name_match"] == 1
    assert result["new_by_reason"]["old_name_format"] == 1
    assert result["new_by_method"] == {
        "name_equal": 9,
        "name_prefix": 0,
        "issue_name": 1,
        "issue_underlying": 1,
    }
    with factory() as db:
        first = db.scalar(
            select(IngestionRun).where(
                IngestionRun.request_key == f"tpex_warrants:{D1.isoformat()}"
            )
        )
    meta = first.metadata_json
    assert (meta["warrant_rows"], meta["matched_rows"]) == (11, 9)
    assert meta["matched_rows_by_method"] == {
        "name_equal": 7,
        "name_prefix": 0,
        "issue_name": 1,
        "issue_underlying": 1,
    }
    assert meta["new_listings"] == 10 and meta["listed_before"] == 1
    # The fixture's TWSE capture has one name: counted as few.
    assert meta["twse_names"] == 1
    assert result["days_with_few_twse_names"] == 3
    assert result["returned"] == 0 and result["moved_rows"] == 0
    assert result["missing_values"] == {}


def _resolver(by_code=None):
    spans = tw.Spans.__new__(tw.Spans)
    spans.by_code = by_code or {}
    return spans


def test_a_name_of_two_codes_or_a_code_of_no_or_two_instruments_is_not_matched():
    one = {"甲電": [("TPEx", "1111")]}
    two = {"甲電": [("TPEx", "1111"), ("TWSE", "2222")]}
    spanned = _resolver({"1111": [(1, "TPEx", D1, D1)]})
    assert tw.resolve("甲電元大5A購01", D1, one, spanned, None).instrument_id == 1
    assert (
        tw.resolve("甲電元大5A購01", D1, two, spanned, None).reason == "ambiguous_name"
    )
    # Its bars do not span the day.
    assert (
        tw.resolve("甲電元大5A購01", D2, one, spanned, None).reason == "no_instrument"
    )
    twice = _resolver({"1111": [(1, "TPEx", D1, D1), (2, "TPEx", D1, D2)]})
    assert (
        tw.resolve("甲電元大5A購01", D1, one, twice, None).reason
        == "ambiguous_instrument"
    )
    # The issue table: one 標的＋發行商 of two codes.
    issue = tw.IssueTable(
        [
            {"Code": "1", "Name": "乙光元大5A購01", "UnderlyingStockCode": "1111",
             "UnderlyingStock": ""},
            {"Code": "2", "Name": "乙光元大5B購01", "UnderlyingStockCode": "2222",
             "UnderlyingStock": ""},
        ]
    )  # fmt: skip
    found = tw.resolve("乙光元大5C購01", D1, {}, spanned, issue)
    assert (found.method, found.reason) == ("issue_name", "ambiguous_name")


# The #1443 cases (made-up names and codes of the same shape): 「凌陽創永豐」 is
# 凌陽創新 (TPEx) cut to 「凌陽創」, and 凌陽 (TWSE) is a shorter name; 「千附精元大」
# is 千附精密 (TWSE), and 千附 (TPEx) the shorter name.
CUT = {
    "甲光": [("TWSE", "2401")],
    "甲光創新": [("TPEx", "5236")],
    "乙附": [("TPEx", "8383")],
    "乙附精密": [("TWSE", "6829")],
}
CUT_SPANS = {
    code: [(int(code), exchange, D1, D3)]
    for pairs in CUT.values()
    for exchange, code in pairs
}


@pytest.mark.parametrize(
    ("name", "code", "short"),
    [
        # The shorter name (甲光) on TWSE, the underlying on TPEx.
        ("甲光創永豐23購01", 5236, "甲光創"),
        # The shorter name (乙附) on TPEx, the underlying on TWSE.
        ("乙附精元大5A購01", 6829, "乙附精"),
    ],
)
def test_a_cut_short_name_is_the_name_it_starts_not_a_shorter_one(name, code, short):
    found = tw.resolve(name, D1, CUT, _resolver(CUT_SPANS), None)
    assert (found.instrument_id, found.symbol, found.method) == (
        code,
        str(code),
        "name_prefix",
    )
    # The short name: not the whole name of the day, nor 標的＋發行商.
    assert found.short_name == short


def test_an_equal_name_comes_before_the_names_starting_with_it():
    spans = _resolver(CUT_SPANS)
    # 「甲光」 is a name of the day and the start of 「甲光創新」: the equal one.
    found = tw.resolve("甲光凱基5A購01", D1, CUT, spans, None)
    assert (found.instrument_id, found.method, found.short_name) == (
        2401,
        "name_equal",
        "甲光",
    )


@pytest.mark.parametrize(
    "names",
    [
        # 「丁科」 starts two names of the day.
        {"丁科技": [("TPEx", "3333")], "丁科電": [("TWSE", "4444")]},
        # 「丁科」 is the name of two codes (v1's 凱美: TPEx and TWSE).
        {"丁科": [("TPEx", "3333"), ("TWSE", "4444")]},
    ],
)
def test_two_codes_of_the_day_are_ambiguous_even_with_the_issue_table(names):
    spans = _resolver(
        {"3333": [(3333, "TPEx", D1, D3)], "4444": [(4444, "TWSE", D1, D3)]}
    )
    # Today's table has a warrant of the same 標的＋發行商 on one of them: it
    # tells which has warrants now, not which this one was on.
    issue = tw.IssueTable(
        [{"Code": "1", "Name": "丁科元大5B購01", "UnderlyingStockCode": "4444",
          "UnderlyingStock": "丁科電"}]
    )  # fmt: skip
    for table in (None, issue):
        found = tw.resolve("丁科元大5A購01", D1, names, spans, table)
        assert (found.instrument_id, found.symbol, found.reason, found.short_name) == (
            None,
            None,
            "ambiguous_name",
            "丁科",
        )


def test_the_issue_table_is_only_for_a_short_name_no_name_of_the_day_has():
    spans = _resolver(
        {"3333": [(3333, "TPEx", D1, D3)], "4444": [(4444, "TWSE", D1, D3)]}
    )
    issue = tw.IssueTable(
        [{"Code": "1", "Name": "丁科元大5B購01", "UnderlyingStockCode": "4444",
          "UnderlyingStock": "丁科電"}]
    )  # fmt: skip
    found = tw.resolve("丁科元大5A購01", D1, {"戊光": [("TPEx", "5")]}, spans, issue)
    assert (found.instrument_id, found.method, found.short_name) == (
        4444,
        "issue_name",
        "丁科",
    )
    # Its underlying names starting with the short name: two, not a guess.
    issue = tw.IssueTable(
        [{"Code": "1", "Name": "丁科凱基5B購01", "UnderlyingStockCode": "4444",
          "UnderlyingStock": "丁科電"},
         {"Code": "2", "Name": "丁科群益5B購01", "UnderlyingStockCode": "3333",
          "UnderlyingStock": "丁科技"}]
    )  # fmt: skip
    found = tw.resolve("丁科元大5A購01", D1, {}, spans, issue)
    assert (found.instrument_id, found.method, found.reason) == (
        None,
        "issue_underlying",
        "ambiguous_name",
    )


def test_a_body_of_only_an_issuer_names_no_underlying():
    names = {"元大": [("TPEx", "1111")]}
    found = tw.resolve("元大5A購01", D1, names, _resolver(), None)
    assert (found.instrument_id, found.short_name, found.reason) == (
        None,
        None,
        "no_name_match",
    )


def test_an_issuer_not_known_is_counted_and_the_rule_kept(factory):
    payload = payloads()[D3]
    payload["tables"][0]["data"].append(
        row(OLD_FIELDS, "724703", "乙電子甲乙6A購01", 0, 0, 5_000_000)
    )
    payload["tables"][0]["totalCount"] += 1
    replace_capture(factory, D3, payload)
    result = run(factory)
    assert result["status"] == "success", result
    assert result["unknown_issuers"] == {"甲乙": 1}
    assert day_meta(factory, D3)["unknown_issuers"] == {"甲乙": 1}
    assert day_meta(factory, D1)["unknown_issuers"] == {}
    found = warrants(factory)[("724703", D3)]
    assert (found.underlying_symbol, found.underlying_name) == ("5555", "乙電子")


def _as_v1(factory):
    """The rows as #1443's v1 wrote them."""

    with factory() as db:
        for model in (Warrant, WarrantUnderlyingDaily):
            for item in db.scalars(select(model)):
                item.rule_version = "tpex_warrants_v1"
        db.commit()


def test_rows_of_another_rule_version_are_replaced_only_with_reapply(factory):
    first = run(factory)
    before = counts(factory)
    _as_v1(factory)
    with pytest.raises(tw.Refused, match="--reapply"):
        run(factory)
    fetch = Fetcher()
    again = run(factory, fetch, reapply=True)
    assert again["status"] == "success", again
    # The stored tpex_warrant_issue: no request.
    assert fetch.calls == [] and again["requests"] == 0
    assert again["replaced"] == {
        "warrants": {"tpex_warrants_v1": before[0]},
        "warrant_underlying_daily": {"tpex_warrants_v1": before[1]},
        "day_runs": 4,
    }
    assert again["done_before"] == 0 and again["success"] == 4
    assert again["inserted"] == first["inserted"]
    assert counts(factory) == before
    with factory() as db:
        for model in (Warrant, WarrantUnderlyingDaily):
            versions = db.scalars(select(model.rule_version).distinct()).all()
            assert versions == [tw.RULE_VERSION]
    # A second run writes nothing.
    third = run(factory, reapply=True)
    assert third["replaced"] is None
    assert third["inserted"] == 0 and third["done_before"] == 4
    assert counts(factory) == before


def test_rows_of_both_rule_versions_are_not_replaced(factory):
    run(factory)
    before = counts(factory)
    with factory() as db:
        # v1 rows left beside v2 ones (a v2 run resumed by an image without
        # the version check).
        db.scalars(select(Warrant)).first().rule_version = "tpex_warrants_v1"
        db.commit()
    with pytest.raises(tw.Refused, match="not replaced"):
        run(factory, reapply=True)
    assert counts(factory) == before


def test_a_refusal_after_reapply_says_what_was_replaced(factory, monkeypatch):
    run(factory)
    _as_v1(factory)
    with factory() as db:
        # The stored answer not there: the run asks again, and that fails.
        db.query(IngestionRun).filter(
            IngestionRun.request_key == tw.ISSUE_REQUEST_KEY
        ).update({IngestionRun.status: "failed"})
        db.commit()
    with pytest.raises(tw.Refused, match="request failed") as refused:
        run(factory, Fetcher(RuntimeError("down")), reapply=True)
    replaced = refused.value.details["replaced"]
    assert replaced["day_runs"] == 4
    assert replaced["warrants"] == {"tpex_warrants_v1": 13}
    assert counts(factory) == (0, 0)
    # The runner's output has it too.
    monkeypatch.setattr(tw, "research_refusal", lambda _path: None)

    def refuse(*_args, **_kwargs):
        raise tw.Refused("down", replaced=replaced)

    monkeypatch.setattr(tw, "backfill", refuse)
    monkeypatch.setattr("app.db.SessionLocal", factory)
    assert tw.run_warrants_backfill(reapply=True) == {
        "status": "refused",
        "error": "down",
        "replaced": replaced,
    }


def test_a_reused_code_is_two_warrants(factory):
    run(factory)
    stored = warrants(factory)
    first, second = stored[("724702", D1)], stored[("724702", D3)]
    assert (first.first_date, first.last_date, first.name) == (D1, D1, "戊生元大5A購01")
    assert (second.first_date, second.last_date) == (D3, D3)
    assert second.name == "乙電子永豐6A購01"
    assert second.instrument_id == instrument_id(factory, "5555")
    assert second.listed_before is False


def test_a_code_back_under_the_same_name_is_the_same_warrant(factory):
    # 724628 is off D2 (its underlying suspended, say) and back on D3.
    d2 = payloads()[D2]
    d2["tables"][0]["data"] = [
        item for item in d2["tables"][0]["data"] if item[0] != "724628"
    ]
    d2["tables"][0]["totalCount"] = len(d2["tables"][0]["data"])
    replace_capture(factory, D2, d2)
    result = run(factory)
    assert result["status"] == "success" and result["returned"] == 1
    stored = warrants(factory)
    assert ("724628", D3) not in stored
    assert (stored[("724628", D1)].first_date, stored[("724628", D1)].last_date) == (
        D1,
        D3,
    )
    meta = day_meta(factory, D3)
    assert meta["returned"] == 1 and meta["new_listings"] == 1
    # Not a new listing on D3: only 724702 (another name) is.
    assert daily(factory)[("5555", D3)].call_new == 1
    assert daily(factory)[("5555", D3)].call_count == 2


def test_after_a_transfer_the_day_is_on_the_new_exchange(factory):
    with factory() as db:
        old = db.scalar(
            select(Instrument.id).where(
                Instrument.exchange == "TPEx", Instrument.symbol == "5555"
            )
        )
        db.query(MarketBar).filter(
            MarketBar.instrument_id == old, MarketBar.trading_date == D3
        ).delete()
        new = add_instrument(db, "TWSE", "5555", [D3])
        db.query(Instrument).filter(Instrument.id == old).update(
            {"status": "transferred"}
        )
        db.commit()
    result = run(factory)
    assert result["status"] == "success"
    # The warrant keeps its first day's underlying.
    assert warrants(factory)[("724628", D1)].instrument_id == old
    with factory() as db:
        rows = {
            (item.instrument_id, item.trade_date): item
            for item in db.scalars(select(WarrantUnderlyingDaily))
        }
    assert (old, D3) not in rows
    assert rows[(new, D3)].call_count == 1
    assert rows[(old, D2)].call_count == 2
    assert day_meta(factory, D3)["moved_rows"] == 1 and result["moved_rows"] == 1


def test_a_value_not_given_makes_its_sum_null_not_zero(factory):
    d2 = payloads()[D2]
    for item in d2["tables"][0]["data"]:
        if item[0] == "724629":
            item[NEW_FIELDS.index("成交股數")] = "---"
    replace_capture(factory, D2, d2)
    result = run(factory)
    assert result["status"] == "success"
    second = daily(factory)[("5555", D2)]
    assert second.call_count == 2 and second.call_volume is None
    assert second.call_amount == 100_000
    assert second.put_volume == 0
    assert day_meta(factory, D2)["missing_values"] == {"volume": 1}
    assert result["missing_values"] == {"volume": 1}


def test_the_underlying_day_sums_calls_and_puts(factory):
    run(factory)
    rows = daily(factory)
    first = rows[("5555", D1)]
    assert (first.call_count, first.call_volume, first.call_amount) == (
        1,
        339_000,
        341_300,
    )
    assert (first.call_new, first.call_issued_units) == (1, 10_000_000)
    # Bull and bear warrants are not counted.
    assert (first.put_count, first.put_volume, first.put_amount) == (1, 30_000, 18_100)
    assert (first.put_new, first.put_issued_units) == (1, 6_000_000)
    assert first.source == "tpex_dailyquotes_warrant" and first.data_as_of == D1
    second = rows[("5555", D2)]
    # 724629 is new on D2.
    assert (second.call_count, second.call_volume, second.call_new) == (2, 120_000, 1)
    assert (second.put_count, second.put_new) == (1, 0)
    assert rows[("5555", D3)].call_new == 1
    assert rows[("8888", D1)].put_count == 1 and rows[("8888", D1)].call_count == 0
    # The old-format warrant and the unmatched one have no underlying row.
    assert {key[0] for key in rows} == {"5555", "6666", "2330", "7777", "8888"}
    assert ("7777", D2) not in rows


def test_a_rerun_writes_nothing_and_sends_no_request(factory):
    run(factory)
    before = counts(factory)
    fetch = Fetcher()
    again = run(factory, fetch)
    assert again["status"] == "success"
    assert fetch.calls == [] and again["requests"] == 0
    assert again["done_before"] == 4 and again["inserted"] == 0
    assert counts(factory) == before


def test_a_capture_that_does_not_read_fails_its_day_and_stops(factory, tmp_path):
    with factory() as db:
        raw = db.scalar(
            select(RawPayload).where(RawPayload.data_as_of == D2.isoformat())
        )
        path = stored(raw)
    saved = path.read_bytes()
    # Not its SHA-256 any more.
    path.write_bytes(raw_paths.compress(raw_paths.read_raw_file(path) + b" "))
    result = run(factory)
    assert result["status"] == "partial"
    assert result["failed"] == 1 and result["stopped"]["date"] == D2.isoformat()
    assert "SHA-256" in result["stopped"]["error"]
    assert result["not_read_after_stop"] == 1
    # Nothing of D2 or after.
    assert {item.last_date for item in warrants(factory).values()} == {D1}
    assert {key[1] for key in daily(factory)} == {D1}
    with factory() as db:
        runs = {
            item.run_date: item.status
            for item in db.scalars(
                select(IngestionRun).where(IngestionRun.run_type == tw.RUN_TYPE)
            )
        }
    assert runs == {D1: "success", HOLIDAY: "success", D2: "failed"}

    # The file back: the rerun resumes at D2.
    path.write_bytes(saved)
    resumed = run(factory)
    assert resumed["status"] == "success" and resumed["done_before"] == 2
    assert resumed["requests"] == 0
    assert warrants(factory)[("724628", D1)].last_date == D3
    assert daily(factory)[("5555", D2)].call_new == 1


def test_a_layout_it_does_not_know_fails_the_day(factory):
    with factory() as db:
        raw = db.scalar(
            select(RawPayload).where(RawPayload.data_as_of == D1.isoformat())
        )
        payload = payloads()[D1]
        payload["tables"][0]["fields"][8] = "成交量"
        captured = sources.capture_payload(
            "tpex", sources.TPEX_HISTORY_API, payload, D1.isoformat()
        )
        raw.payload_path, raw.sha256 = str(captured.payload_path), captured.sha256
        db.commit()
    result = run(factory)
    assert result["status"] == "partial"
    assert result["stopped"]["date"] == D1.isoformat()
    assert "unknown columns" in result["stopped"]["error"]
    assert counts(factory) == (0, 0)


def test_a_capture_missing_here_is_read_from_the_fallback(factory, tmp_path):
    with factory() as db:
        raw = db.scalar(
            select(RawPayload).where(RawPayload.data_as_of == D3.isoformat())
        )
        path = stored(raw)
    relative = path.relative_to(tmp_path / "raw")
    fallback = tmp_path / "prod"
    (fallback / relative).parent.mkdir(parents=True)
    shutil.move(path, fallback / relative)
    missing = run(factory)
    assert missing["stopped"]["date"] == D3.isoformat()
    resumed = run(factory, fallback_raw_dir=str(fallback))
    assert resumed["status"] == "success"
    assert resumed["captures_read"] == {"volume": 0, "fallback": 1}
    assert resumed["twse_captures_read"] == {"volume": 1, "fallback": 0}
    assert warrants(factory)[("724702", D3)].first_date == D3


def test_a_file_here_not_its_sha256_is_read_from_the_fallback_and_counted_so(
    factory, tmp_path
):
    with factory() as db:
        raw = db.scalar(
            select(RawPayload).where(RawPayload.data_as_of == D3.isoformat())
        )
        path = stored(raw)
    fallback = tmp_path / "prod"
    whole = fallback / path.relative_to(tmp_path / "raw")
    whole.parent.mkdir(parents=True)
    shutil.copy(path, whole)
    path.write_bytes(raw_paths.compress(raw_paths.read_raw_file(path) + b" "))
    result = run(factory, fallback_raw_dir=str(fallback))
    assert result["status"] == "success"
    # The D3 capture from the fallback; PRIME, D1, HOLIDAY, D2 from here.
    assert result["captures_read"] == {"volume": 4, "fallback": 1}


def test_a_capture_before_the_range_that_does_not_read_refuses_the_run(factory):
    broken = payloads()[PRIME]
    broken["stat"] = "error"
    replace_capture(factory, PRIME, broken)
    with pytest.raises(tw.Refused, match="before 2016-07-01 does not read"):
        run(factory)
    assert counts(factory) == (0, 0)


def test_a_day_after_the_first_not_read_already_read_refuses_the_run(factory):
    run(factory)
    with factory() as db:
        db.query(IngestionRun).filter(
            IngestionRun.request_key == f"tpex_warrants:{D2.isoformat()}"
        ).update({"status": "failed"})
        db.commit()
    with pytest.raises(tw.Refused, match="already read"):
        run(factory)


def test_a_stored_issue_answer_that_does_not_read_refuses_the_run(factory):
    result = run(factory)
    with factory() as db:
        raw = db.get(RawPayload, result["issue_raw_payload_id"])
        path = stored(raw)
    path.write_bytes(raw_paths.compress(b"[]"))
    with factory() as db:
        db.query(IngestionRun).filter(
            IngestionRun.request_key == f"tpex_warrants:{D3.isoformat()}"
        ).delete()
        db.commit()
    fetch = Fetcher()
    with pytest.raises(tw.Refused, match="stored tpex_warrant_issue does not read"):
        run(factory, fetch)
    assert fetch.calls == []


def test_a_failed_issue_request_refuses_the_run(factory):
    with pytest.raises(tw.Refused, match="request failed"):
        run(factory, Fetcher(RuntimeError("503")))
    assert counts(factory) == (0, 0)
    with pytest.raises(tw.Refused, match="does not read"):
        run(factory, Fetcher([{"Code": "730001"}]))
    assert counts(factory) == (0, 0)


def test_the_issue_request_waits_out_the_quiet_hours(factory):
    # Taipei 22:00.
    late = datetime(2026, 12, 10, 14, 0, tzinfo=timezone.utc)
    waited = []
    result = run(factory, now=lambda: late, sleep=waited.append)
    assert result["status"] == "success" and waited and waited[0] > 0


def test_the_issue_answer_is_kept_as_raw(factory):
    result = run(factory)
    with factory() as db:
        raw = db.get(RawPayload, result["issue_raw_payload_id"])
        assert raw.endpoint == tw.ISSUE_ENDPOINT and raw.source == "tpex"
        issue_run = db.scalar(
            select(IngestionRun).where(IngestionRun.request_key == tw.ISSUE_REQUEST_KEY)
        )
        # The run's source is the raw's.
        assert issue_run.source == "tpex" and issue_run.status == "success"
        assert raw.sha256 == result["issue_sha256"]
        assert json.loads(raw_paths.read_raw_bytes(raw.payload_path)) == ISSUE


def test_an_end_date_stops_there_and_a_later_run_goes_on(factory):
    first = run(factory, end=D1)
    assert first["captures"] == 1 and first["success"] == 1
    assert {key[1] for key in daily(factory)} == {D1}
    later = run(factory)
    assert later["done_before"] == 1 and later["success"] == 3
    assert warrants(factory)[("724628", D1)].last_date == D3
    assert warrants(factory)[("720148", D1)].listed_before is True


def test_without_the_tables_the_run_is_refused(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    maker = sessionmaker(bind=engine)
    try:
        with maker() as db, pytest.raises(tw.Refused, match="init-db"):
            tw.backfill(db, fetch=Fetcher())
    finally:
        engine.dispose()


# --- the command -------------------------------------------------------------------


def test_the_command_refuses_a_database_without_the_research_marker(
    tmp_path, monkeypatch, capsys
):
    from worker import cli

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr("sys.argv", ["worker.cli", "warrants", "backfill"])
    monkeypatch.setattr(
        cli, "run_warrants_backfill", lambda *a, **k: pytest.fail("ran")
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "refused" and "research-db.json" in out["error"]


def test_the_runner_refuses_too(tmp_path, monkeypatch):
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr(
        tw.sources, "fetch_json", lambda *a, **k: pytest.fail("sent a request")
    )
    assert tw.run_warrants_backfill(db_path=tmp_path / "stock.db")["status"] == (
        "refused"
    )


def test_the_command_holds_maintenance():
    from worker import cli

    args = argparse.Namespace(command="warrants", warrants_command="backfill")
    assert cli.maintenance_guarded(args) == "warrants backfill"
    assert cli.backfill_command(args) == "warrants backfill"


def test_the_command_passes_its_arguments(monkeypatch, capsys):
    from worker import cli

    seen = {}

    def runner(end, **kwargs):
        seen.update(end=end, **kwargs)
        return {"status": "partial"}

    monkeypatch.setattr(cli, "research_command_refusal", lambda _args: None)
    monkeypatch.setattr(cli, "run_warrants_backfill", runner)
    monkeypatch.setattr(cli, "maintenance_guarded", lambda _args: None)
    monkeypatch.setattr(
        "sys.argv",
        [
            "worker.cli",
            "warrants",
            "backfill",
            "--end",
            "2026-11-10",
            "--fallback-raw-dir",
            "/prod/raw",
            "--reapply",
        ],
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    assert seen["end"] == "2026-11-10" and seen["fallback_raw_dir"] == "/prod/raw"
    assert seen["reapply"] is True


# --- the migration -----------------------------------------------------------------

TABLES = ("warrants", "warrant_underlying_daily")


def _alembic(engine):
    from alembic.config import Config

    from app import migrations

    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    return config


def test_the_migration_adds_empty_tables_and_goes_down_again(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command

    from app.migration_revisions import REVISIONS

    revision = "0069_tpex_warrants"
    previous = REVISIONS[REVISIONS.index(revision) - 1]
    assert previous == "0068_block_trades"
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = _alembic(engine)
    try:
        command.upgrade(config, revision)
        for table in TABLES:
            assert table in inspect(engine).get_table_names()
            with engine.connect() as connection:
                assert (
                    connection.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar()
                    == 0
                )
            referred = {
                item["referred_table"]
                for item in inspect(engine).get_foreign_keys(table)
            }
            assert referred == {"instruments", "raw_payloads"}
        unique = {
            table: [
                item["column_names"]
                for item in inspect(engine).get_unique_constraints(table)
            ]
            for table in TABLES
        }
        assert unique == {
            "warrants": [["exchange", "symbol", "first_date"]],
            "warrant_underlying_daily": [["instrument_id", "trade_date", "source"]],
        }
        nullable = {
            item["name"]: item["nullable"]
            for item in inspect(engine).get_columns("warrants")
        }
        assert nullable["instrument_id"] is True
        assert nullable["unmatched_reason"] is True
        assert nullable["rule_version"] is False and nullable["first_date"] is False
        sums = {
            item["name"]: item["nullable"]
            for item in inspect(engine).get_columns("warrant_underlying_daily")
        }
        assert sums["call_count"] is False and sums["put_new"] is False
        assert sums["call_volume"] is True and sums["put_issued_units"] is True
        command.downgrade(config, previous)
        for table in TABLES:
            assert table not in inspect(engine).get_table_names()
        command.upgrade(config, revision)
        assert set(TABLES) <= set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def test_the_migration_matches_the_model(tmp_path):
    """The Alembic tables have the models' columns, types and indexes."""

    pytest.importorskip("alembic")
    from alembic import command

    from app.db import Base

    engine = create_engine(f"sqlite:///{(tmp_path / 'a.db').as_posix()}")
    created = create_engine(f"sqlite:///{(tmp_path / 'c.db').as_posix()}")
    try:
        command.upgrade(_alembic(engine), "0069_tpex_warrants")
        Base.metadata.create_all(
            created, tables=[Base.metadata.tables[table] for table in TABLES]
        )

        def shape(bind, table):
            columns = [
                (c["name"], str(c["type"]), c["nullable"])
                for c in inspect(bind).get_columns(table)
            ]
            indexes = sorted(
                tuple(i["column_names"]) for i in inspect(bind).get_indexes(table)
            )
            return sorted(columns), indexes

        for table in TABLES:
            assert shape(engine, table) == shape(created, table)
    finally:
        engine.dispose()
        created.dispose()


def test_the_fallback_upgrade_makes_the_same_tables(tmp_path, monkeypatch):
    from app import migrations

    monkeypatch.setattr(migrations, "ALEMBIC_CONFIG_PATH", tmp_path / "absent.ini")
    engine = create_engine(f"sqlite:///{tmp_path / 'f.db'}")
    enable_sqlite_foreign_keys(engine)
    try:
        migrations.upgrade_database(engine)
        assert set(TABLES) <= set(inspect(engine).get_table_names())
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql(
                    "SELECT count(*) FROM schema_migrations "
                    "WHERE version='0069_tpex_warrants'"
                ).scalar()
                == 1
            )
    finally:
        engine.dispose()
