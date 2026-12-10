"""Corporate governance evaluation results of the research DB (Issue #1447).

The list pages have the shape of the ``evaluationCorp/listCh`` answers captured
on 2026-12-10 (a ``<h1>第 N 屆(YYY年)公司治理評鑑</h1>`` and a table a edition,
the 「評鑑結果暨評鑑程序說明」 row linking ``/static/<YYYYMMDD>/<id>_<name>.pdf``).
The PDF texts are made up in the two layouts pypdf reads from the result PDFs:
第 1、2 屆's (Chinese-numeral bands, both markets under one heading, the counts
in a 「以下名單計…」 sentence) and 第 3 屆 on's (one heading a market and band with
its count, 不列入受評 a market, the industry and market-value groups).  Codes and
names are made up; no published list is in this file.
"""

from __future__ import annotations

import argparse
import hashlib
import io
import itertools
import json
from datetime import date, datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import (
    GovernanceEvaluation,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
)
from worker import governance_evaluations as ge
from worker import sources

# Taipei 2026-12-10 11:00: outside the quiet times.
MORNING = datetime(2026, 12, 10, 3, 0, tzinfo=timezone.utc)

PATH_1 = "/static/20150430/0001_第一屆公司治理評鑑系統-FINAL.pdf"
PATH_2 = "/static/20160426/0002_104年(第2屆)評鑑結果暨評鑑程序說明.pdf"
PATH_2_NEW = "/static/20160427/0003_104年(第2屆)評鑑結果暨評鑑程序說明.pdf"
PDF_1 = b"%PDF-edition-1"
PDF_2 = b"%PDF-edition-2"


def section(edition: int, roc_year: int, rows: list[tuple[str, str]]) -> str:
    cells = "".join(
        f"""
        <tr>
            <td align="center">{n}</td>
            <td>{name}
            </td>
            <td align="center">
                <a href="{href}" target="_blank"><span class="icon icon-pdf"></span></a>
            </td>
        </tr>"""
        for n, (name, href) in enumerate(rows, start=1)
    )
    return f"""
    <hr><br>
    <h1 >第 {edition} 屆({roc_year}年)公司治理評鑑</h1>
    <div class="table-rwd-box">
    <table class="table-rwd" id="search">
        <thead><tr><th width="50">編號</th><th>名稱</th><th>資料連結或下載</th></tr></thead>
        <tbody>{cells}
        </tbody>
    </table>
    </div>"""


def page(*sections: str) -> bytes:
    head = """<html><body>
    <h1>公司治理評鑑<i>Evaluation System</i></h1>
    <form action="/evaluationCorp/listCh" method="post" name="form1" id="form1">
    <select name="year"><option value="2015">2</option><option value="2014">1</option>
    </select></form>"""
    return (head + "".join(sections) + "</body></html>").encode("utf-8")


def edition_2_section(path: str = PATH_2) -> str:
    return section(
        2,
        104,
        [
            ("公司治理評鑑指標", "/static/20150101/0009_指標.xlsx"),
            ("104年(第2屆)公司治理評鑑系統評鑑結果暨評鑑程序說明", path),
        ],
    )


def latest_page(path: str = PATH_2) -> bytes:
    # The newest editions: 第 3 屆 has no results yet.
    return page(
        section(3, 105, [("作業手冊", "/static/20160901/0010_手冊.pdf")]),
        edition_2_section(path),
    )


def year_page_2014() -> bytes:
    return page(
        section(
            1,
            103,
            [
                ("公司治理評鑑系統簡介", "/static/20140912/0008_簡介.pdf"),
                ("第一屆公司治理評鑑系統 評鑑結果暨評鑑程序說明", PATH_1),
            ],
        ),
        section(3, 105, []),
        edition_2_section(),
    )


# 第 1 屆's layout: two bands to 前 20%, both markets under each heading.
ED1 = [
    """ 1
第一屆公司治理評鑑系統
評鑑結果暨評鑑程序說明
主辦單位：臺灣證券交易所股份有限公司
中華民國 104 年 4 月 30 日
""",
    """ 5
陸、評鑑結果公布名單
以下排序不分名次，以公司代號排序。

【評鑑結果列為前百分之五之公司】
上市及上櫃公司分開計算，以下名單計上市公司 2 家、上櫃公司 1
家，合計 3 家。

上市公司

代號 簡 稱 代號 簡 稱
1101 甲水泥 1102 乙水泥

上櫃公司

代號 簡 稱
6601 丙光電
""",
    """ 6
【評鑑結果列為前百分之六至前百分之二十之公司】
上市及上櫃公司分開計算，以下名單計上市公司 1 家、上櫃公司 1 家，合計 2 家。

上市公司

代號 簡 稱
1103 丁百貨

上櫃公司

代號 簡 稱 代號 簡 稱
6602 戊科-
KY

【不列入受評公司】
上市公司 2 家、上櫃公司 0 家，合計 2 家。
 103 年 1 月 1 日以後掛牌，因資料不足而不列入本次評鑑之公司。以
下名單計上市公司 1 家、上櫃公司 0 家，合計 1 家。

上市公司

代號 簡 稱
1104 己新

 評鑑資料分析期間(103 年 1 月 1 日至 103 年 12 月 31 日)至評鑑結果
公布前，因終止上市櫃而不予受評之公司。以下名單計上市公司 1 家。

上市公司

代號 簡 稱
1105 庚紡
""",
]

# 第 3 屆 on's layout, with the groups of 第 5 屆 on and two counts that differ.
ED2 = [
    """ 1
104年度公司治理評鑑系統
評鑑結果暨評鑑程序說明
中華民國105 年4 月8 日
""",
    """ 6
陸、評鑑結果公布名單-依上市、上櫃別
一、上市公司
以下排序不分名次，以公司代號排序。

【評鑑結果列為前 5%，計 1 家上市公司】

代號 簡 稱
1101 甲水泥

【評鑑結果列為 6%至 100%，計 3 家上市公司】

代號 簡 稱 代號 簡 稱 代號 簡 稱
1102 乙水泥 1103 丁百貨-
創
1105 庚紡

【不列入受評計 1 家上市公司】

 104 年 1 月 1 日以後掛牌，因資料不足而不列入本次評鑑之上市公司
計 1 家。

代號 簡 稱
1106 辛新
""",
    """ 7
二、上櫃公司
以下排序不分名次，以公司代號排序。

【評鑑結果列為前 5%，計 1 家上櫃公司】

代號 簡 稱
6601 丙光電

【評鑑結果列為 6%至 100%，計 3 家上櫃公司】

代號 簡 稱 代號 簡 稱
6602 戊科-
KY 6603 壬電

柒、評鑑結果公布名單－依產業別
一、金融保險類
以下排序不分名次，以公司代號排序。

【評鑑結果列為前 10%，計 2 家上市櫃公司】

代號 簡 稱
2801 癸銀

二、市值 100 億元以上之電子類

【評鑑結果列為前 10%，計 1 家上市櫃公司】

6601 丙光電
【評鑑結果列為 11%~100%，計 1 家上市櫃公司】

1102 乙水泥
""",
]


def fake_pdf_text(body: bytes) -> list[str]:
    texts = {PDF_1: ED1, PDF_2: ED2}
    if body in texts:
        return list(texts[body])
    if not body.startswith(b"%PDF"):
        raise ge.EvaluationError(f"the answer is not a PDF: {body[:8]!r}")
    raise ge.EvaluationError("unreadable PDF: fixture")


def answers() -> dict[tuple[str, str, str | None], bytes | Exception]:
    return {
        ("POST", ge.LIST_URL, None): latest_page(),
        ("POST", ge.LIST_URL, "2014"): year_page_2014(),
        ("GET", ge.file_url(PATH_1), None): PDF_1,
        ("GET", ge.file_url(PATH_2), None): PDF_2,
    }


class Fetcher:
    def __init__(self, given=None):
        self.answers = answers() if given is None else given
        self.calls: list[tuple[str, str, str | None]] = []

    def __call__(self, method, url, form=None):
        key = (method, url, (form or {}).get("year"))
        if form is not None:
            assert form == {"tab": "form1", "year": key[2], "_action_listCh": "搜尋"}
        self.calls.append(key)
        answer = self.answers.get(key)
        if answer is None:
            raise RuntimeError(f"no answer for {key}")
        if isinstance(answer, Exception):
            raise answer
        return answer


def add_instrument(db, exchange, code, days, *, status="active"):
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
            )
        )
    db.flush()
    return instrument.id


# 2015-04-30 (Thu) the cover and path date of 第 1 屆; 05-01 a holiday.
S2014 = date(2014, 6, 2)
S2015_COVER = date(2015, 4, 30)
S2015_NEXT = date(2015, 5, 4)
S2016_PATH = date(2016, 4, 26)
S2016_NEXT = date(2016, 4, 27)
S2016_LATER = date(2016, 4, 28)
ALL = [S2014, S2015_COVER, S2015_NEXT, S2016_PATH, S2016_NEXT, S2016_LATER]


@pytest.fixture
def factory(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    monkeypatch.setattr(ge, "pdf_text", fake_pdf_text)
    engine = create_engine(f"sqlite:///{tmp_path / 'research.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    maker = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    with maker() as db:
        add_instrument(db, "TWSE", "1101", ALL)
        add_instrument(db, "TWSE", "1102", ALL)
        add_instrument(db, "TWSE", "1103", ALL)
        add_instrument(db, "TWSE", "1104", [S2015_COVER, S2016_NEXT])
        # Delisted in 2014: 第 1 屆 has it, 第 2 屆 does not find it.
        add_instrument(db, "TWSE", "1105", [S2014], status="delisted")
        add_instrument(db, "TPEx", "6601", ALL)
        # Moved to TWSE in 2016: the 上櫃 row of 第 2 屆 takes the TPEx one.
        tpex = add_instrument(db, "TPEx", "6602", [S2014, S2015_NEXT])
        add_instrument(db, "TWSE", "6602", [S2016_NEXT])
        db.info["tpex_6602"] = tpex
        db.commit()
    yield maker
    engine.dispose()


def counter():
    ticks = itertools.count()
    return lambda: next(ticks) * 100.0


def run(factory, fetch, **kwargs):
    kwargs.setdefault("now", lambda: MORNING)
    kwargs.setdefault("sleep", lambda _s: pytest.fail("slept outside the quiet hours"))
    kwargs.setdefault("monotonic", counter())
    with factory() as db:
        return ge.backfill(db, fetch=fetch, **kwargs)


def stored(factory):
    with factory() as db:
        return db.scalars(
            select(GovernanceEvaluation).order_by(
                GovernanceEvaluation.edition,
                GovernanceEvaluation.group_name,
                GovernanceEvaluation.market,
                GovernanceEvaluation.symbol,
            )
        ).all()


def instrument_id(factory, code, exchange="TWSE"):
    with factory() as db:
        return db.scalar(
            select(Instrument.id).where(
                Instrument.symbol == code, Instrument.exchange == exchange
            )
        )


def runs(factory):
    with factory() as db:
        return {
            run_.request_key: run_
            for run_ in db.scalars(
                select(IngestionRun).where(IngestionRun.run_type == ge.RUN_TYPE)
            )
        }


# --- the list pages -------------------------------------------------------------------


def test_the_list_page_gives_each_edition_its_result_pdf():
    listed = ge.parse_list(year_page_2014().decode("utf-8"))
    assert sorted(listed) == [1, 2]
    first = listed[1]
    assert first.eval_year == 2014 and first.path == PATH_1
    assert first.path_date == date(2015, 4, 30)
    assert listed[2].eval_year == 2015 and listed[2].path_date == S2016_PATH
    # An edition without results yet is not listed.
    assert sorted(ge.parse_list(latest_page().decode("utf-8"))) == [2]


def test_a_list_page_that_does_not_read_raises():
    two = section(
        1,
        103,
        [("評鑑結果暨評鑑程序說明", PATH_1), ("評鑑結果（修正）", PATH_2)],
    )
    with pytest.raises(ge.EvaluationError, match="links 2 results"):
        ge.parse_list(page(two).decode("utf-8"))
    odd = section(1, 103, [("評鑑結果暨評鑑程序說明", "/files/result.pdf")])
    with pytest.raises(ge.EvaluationError, match="does not read"):
        ge.parse_list(page(odd).decode("utf-8"))
    twice = page(edition_2_section(), edition_2_section(PATH_2_NEW))
    with pytest.raises(ge.EvaluationError, match="twice"):
        ge.parse_list(twice.decode("utf-8"))


def test_the_list_request_and_file_url():
    assert ge.list_request(None) == (f"{ge.LIST_URL} POST", None)
    endpoint, form = ge.list_request(2014)
    assert form == {"tab": "form1", "year": "2014", "_action_listCh": "搜尋"}
    assert endpoint.startswith(f"{ge.LIST_URL} POST tab=form1&year=2014")
    assert ge.file_url("/static/20150430/01_第一屆(final).pdf") == (
        "https://cgc.twse.com.tw/static/20150430/01_"
        "%E7%AC%AC%E4%B8%80%E5%B1%86(final).pdf"
    )


# --- the PDF ----------------------------------------------------------------------------


def test_chinese_numbers_and_edition_names():
    assert [ge.chinese_number(t) for t in ("五", "六", "二十", "二十一", "三十五")] == [
        5,
        6,
        20,
        21,
        35,
    ]
    assert ge.chinese_number("十") == 10 and ge.chinese_number("一百") == 100
    with pytest.raises(ValueError):
        ge.chinese_number("五十五十")
    assert [ge.edition_name(n) for n in (1, 2, 10, 12, 21)] == [
        "一",
        "二",
        "十",
        "十二",
        "二十一",
    ]


def test_the_first_layout_reads_bands_markets_and_excluded():
    parsed = ge.parse_edition(ED1, 1, 2014)
    assert parsed.cover_date == date(2015, 4, 30)
    got = [
        (e.group, e.market, e.status, e.pct_from, e.pct_to, e.symbol, e.name)
        for e in parsed.entries
    ]
    assert got == [
        ("market", "sii", "rated", 0, 5, "1101", "甲水泥"),
        ("market", "sii", "rated", 0, 5, "1102", "乙水泥"),
        ("market", "otc", "rated", 0, 5, "6601", "丙光電"),
        ("market", "sii", "rated", 5, 20, "1103", "丁百貨"),
        # The wrapped name goes on with the next line.
        ("market", "otc", "rated", 5, 20, "6602", "戊科-KY"),
        ("market", "sii", "excluded", None, None, "1104", "己新"),
        ("market", "sii", "excluded", None, None, "1105", "庚紡"),
    ]
    assert ge.compare_counts(parsed) == []
    # Only the top 20% was published.
    assert ge.published_to(parsed) == {"market": 20}


def test_the_later_layout_reads_groups_and_lists_count_differences():
    parsed = ge.parse_edition(ED2, 2, 2015)
    assert parsed.cover_date == date(2016, 4, 8)
    got = [
        (e.group, e.market, e.status, e.pct_from, e.pct_to, e.symbol, e.name)
        for e in parsed.entries
    ]
    assert got == [
        ("market", "sii", "rated", 0, 5, "1101", "甲水泥"),
        ("market", "sii", "rated", 5, 100, "1102", "乙水泥"),
        ("market", "sii", "rated", 5, 100, "1103", "丁百貨-創"),
        ("market", "sii", "rated", 5, 100, "1105", "庚紡"),
        ("market", "sii", "excluded", None, None, "1106", "辛新"),
        ("market", "otc", "rated", 0, 5, "6601", "丙光電"),
        ("market", "otc", "rated", 5, 100, "6602", "戊科-KY"),
        ("market", "otc", "rated", 5, 100, "6603", "壬電"),
        ("financial", None, "rated", 0, 10, "2801", "癸銀"),
        ("cap100_electronics", None, "rated", 0, 10, "6601", "丙光電"),
        ("cap100_electronics", None, "rated", 10, 100, "1102", "乙水泥"),
    ]
    assert ge.compare_counts(parsed) == [
        {"group": "financial", "market": None, "band": "0-10", "written": 2, "read": 1},
        {"group": "market", "market": "otc", "band": "5-100", "written": 3, "read": 2},
    ]
    assert ge.published_to(parsed) == {
        "market": 100,
        "financial": 10,
        "cap100_electronics": 100,
    }


def _replace(pages, old, new):
    return [text.replace(old, new) for text in pages]


@pytest.mark.parametrize(
    "pages, edition, error",
    [
        (ED1, 2, "not the 第 2 屆"),
        (ED2, 2, None),
        (_replace(ED2, "104年度", "103年度"), 2, "not the 第 2 屆"),
        (_replace(ED1, "中華民國 104 年 4 月 30 日", ""), 1, "no 中華民國 date"),
        (
            _replace(ED1, "中華民國 104 年 4 月 30 日", "中華民國 104 年 2 月 30 日"),
            1,
            "cover date",
        ),
        (_replace(ED1, "陸、評鑑結果公布名單", "陸、其他"), 1, "no 陸"),
        (
            _replace(
                ED2,
                "【評鑑結果列為前 5%，計 1 家上市公司】",
                "【評鑑結果列為前五名，計 1 家上市公司】",
            ),
            2,
            "unknown heading",
        ),
        (
            _replace(
                ED2,
                "【評鑑結果列為前 5%，計 1 家上市公司】",
                "【評鑑結果列為前 5%，計 1 家上櫃公司】",
            ),
            2,
            "under sii",
        ),
        (_replace(ED2, "1105 庚紡", "1101 庚紡"), 2, "1101 twice"),
        (_replace(ED2, "一、金融保險類", "一、其他類"), 2, "unknown group heading"),
        (
            _replace(ED2, "6602 戊科-\nKY 6603", "6602 戊科-\n第二行，說明 6603"),
            2,
            "a list line does not read",
        ),
        (
            _replace(
                ED1,
                "上市及上櫃公司分開計算，以下名單計上市公司 2 家、上櫃公司 1\n家，合計 3 家。",
                "上市及上櫃公司分開計算。",
            ),
            1,
            "has no 上市／上櫃 counts",
        ),
    ],
)
def test_a_pdf_that_does_not_read_raises(pages, edition, error):
    year = ge.FIRST_YEAR + edition - 1
    if error is None:
        ge.parse_edition(pages, edition, year)
        return
    with pytest.raises(ge.EvaluationError, match=error):
        ge.parse_edition(pages, edition, year)


def test_pdf_text_reads_a_pdf_and_refuses_other_answers():
    pypdf = pytest.importorskip("pypdf")
    writer = pypdf.PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buffer = io.BytesIO()
    writer.write(buffer)
    assert ge.pdf_text.__module__ == "worker.governance_evaluations"
    assert ge.pdf_text(buffer.getvalue()) == [""]
    with pytest.raises(ge.EvaluationError, match="not a PDF"):
        ge.pdf_text(b"<html>error</html>")
    with pytest.raises(ge.EvaluationError, match="unreadable PDF"):
        ge.pdf_text(b"%PDF-1.5 broken")


# --- the run ----------------------------------------------------------------------------


def test_every_edition_is_asked_once_and_written_with_its_provenance(factory):
    fetch = Fetcher()
    result = run(factory, fetch)
    assert result["status"] == "success", result
    assert fetch.calls == [
        ("POST", ge.LIST_URL, None),
        ("POST", ge.LIST_URL, "2014"),
        ("GET", ge.file_url(PATH_1), None),
        ("GET", ge.file_url(PATH_2), None),
    ]
    assert result["requests"] == 4 and result["success"] == 2
    assert result["rows"] == 7 + 11 and result["inserted"] == 18
    assert (
        result["editions"][1]["rated"] == 5 and result["editions"][1]["excluded"] == 2
    )
    assert result["editions"][2]["group_rows"] == 3
    assert result["editions"][1]["published_to_pct"] == {"market": 20}
    assert result["mismatches"] == [
        {
            "edition": 2,
            "group": "financial",
            "market": None,
            "band": "0-10",
            "written": 2,
            "read": 1,
        },
        {
            "edition": 2,
            "group": "market",
            "market": "otc",
            "band": "5-100",
            "written": 3,
            "read": 2,
        },
    ]
    # 1105 has no bar from 2015 on; 1106, 6603 and 2801 have no instrument.
    assert result["unmatched_codes"] == ["1105", "1106", "2801", "6603"]
    rows = stored(factory)
    assert len(rows) == 18
    for row in rows:
        assert row.source == "cgc_governance_evaluation"
        assert row.raw_payload_id is not None and row.collected_at is not None
    first = [row for row in rows if row.edition == 1]
    assert {row.data_as_of for row in first} == {date(2015, 4, 30)}
    # The first session after the later of the cover and path dates.
    assert {row.available_date for row in first} == {S2015_NEXT}
    assert {row.published_to_pct for row in first} == {20}
    by_key = {(r.edition, r.group_name, r.market, r.symbol): r for r in rows}
    delisted = by_key[(1, "market", "sii", "1105")]
    assert delisted.status == "excluded" and delisted.pct_from is None
    assert delisted.instrument_id == instrument_id(factory, "1105")
    assert by_key[(2, "market", "sii", "1105")].instrument_id is None
    second = by_key[(2, "market", "sii", "1101")]
    assert (second.cover_date, second.path_date) == (date(2016, 4, 8), S2016_PATH)
    assert second.data_as_of == S2016_PATH and second.available_date == S2016_NEXT
    assert second.eval_year == 2015 and (second.pct_from, second.pct_to) == (0, 5)
    # The 上櫃 row takes the TPEx instrument; 第 1 屆 had only that one.
    assert by_key[(2, "market", "otc", "6602")].instrument_id == instrument_id(
        factory, "6602", "TPEx"
    )
    assert by_key[(2, "market", "otc", "6602")].name_in_source == "戊科-KY"
    # A group row's market is the code's in the market lists; none for 2801.
    grouped = by_key[(2, "cap100_electronics", "otc", "6601")]
    assert grouped.instrument_id == instrument_id(factory, "6601", "TPEx")
    assert (grouped.pct_from, grouped.pct_to, grouped.published_to_pct) == (0, 10, 100)
    financial = by_key[(2, "financial", None, "2801")]
    assert financial.instrument_id is None and financial.published_to_pct == 10
    with factory() as db:
        raw = db.get(RawPayload, second.raw_payload_id)
        assert raw.endpoint == ge.file_url(PATH_2) and raw.source == "cgc"
    manifest = runs(factory)
    assert set(manifest) == {
        "governance_evaluations:list:latest",
        "governance_evaluations:list:2014",
        "governance_evaluations:edition:1",
        "governance_evaluations:edition:2",
    }
    edition = manifest["governance_evaluations:edition:2"]
    assert edition.status == "success" and edition.records == 11
    assert edition.metadata_json["path"] == PATH_2
    assert edition.metadata_json["pdf_sha256"] == hashlib.sha256(PDF_2).hexdigest()
    latest = manifest["governance_evaluations:list:latest"]
    assert latest.run_date == MORNING.date()
    assert manifest["governance_evaluations:list:2014"].run_date == date(2014, 1, 1)
    assert len(edition.metadata_json["mismatches"]) == 2


def test_a_second_run_asks_only_the_latest_page_and_writes_nothing(factory):
    run(factory, Fetcher())
    fetch = Fetcher()
    again = run(factory, fetch)
    assert fetch.calls == [("POST", ge.LIST_URL, None)]
    assert again["requests"] == 1 and again["done_before"] == 2
    assert again["changed"] == 0 and again["inserted"] == 0
    assert again["status"] == "success"
    assert len(stored(factory)) == 18


def test_a_new_link_to_the_same_pdf_moves_only_the_dates_later(factory):
    run(factory, Fetcher())
    given = answers()
    given[("POST", ge.LIST_URL, None)] = latest_page(PATH_2_NEW)
    given[("GET", ge.file_url(PATH_2_NEW), None)] = PDF_2
    fetch = Fetcher(given)
    again = run(factory, fetch)
    assert fetch.calls == [
        ("POST", ge.LIST_URL, None),
        ("GET", ge.file_url(PATH_2_NEW), None),
    ]
    # The path date moved a day: the rows' dates follow (later, never earlier),
    # nothing else.
    assert again["status"] == "success" and again["inserted"] == 0
    assert again["updated"] == 11 and again["removed"] == 0
    rows = [row for row in stored(factory) if row.edition == 2]
    assert {row.path_date for row in rows} == {date(2016, 4, 27)}
    assert {row.data_as_of for row in rows} == {date(2016, 4, 27)}
    assert {row.available_date for row in rows} == {S2016_LATER}
    with factory() as db:
        # The new latest page and the new link; the bytes are the same.
        assert db.query(RawPayload).filter(RawPayload.source == "cgc").count() == 6


def test_the_latest_page_link_wins_over_a_year_page(factory):
    # 第 1 屆 needs the 2014 page, which lists 第 2 屆 with its old link.
    given = answers()
    given[("POST", ge.LIST_URL, None)] = latest_page(PATH_2_NEW)
    given[("GET", ge.file_url(PATH_2_NEW), None)] = PDF_2
    del given[("GET", ge.file_url(PATH_2), None)]
    fetch = Fetcher(given)
    result = run(factory, fetch)
    assert result["status"] == "success", result
    assert fetch.calls == [
        ("POST", ge.LIST_URL, None),
        ("POST", ge.LIST_URL, "2014"),
        ("GET", ge.file_url(PATH_1), None),
        ("GET", ge.file_url(PATH_2_NEW), None),
    ]
    assert runs(factory)["governance_evaluations:edition:2"].metadata_json["path"] == (
        PATH_2_NEW
    )


def test_a_latest_page_with_no_edition_fails_the_run(factory):
    given = answers()
    given[("POST", ge.LIST_URL, None)] = (
        b"<html><h1>\xe7\xb6\xad\xe8\xad\xb7\xe4\xb8\xad</h1></html>"
    )
    fetch = Fetcher(given)
    result = run(factory, fetch)
    assert fetch.calls == [("POST", ge.LIST_URL, None)]
    assert result["status"] != "success" and result["success"] == 0
    assert result["lists_failed"][0]["page"] == "list:latest"
    assert "no edition" in result["lists_failed"][0]["error"]
    latest = runs(factory)["governance_evaluations:list:latest"]
    assert latest.status == "failed"


def test_reapply_rereads_the_stored_raw_with_no_request(factory):
    run(factory, Fetcher())
    fetch = Fetcher({})
    again = run(factory, fetch, reapply=True)
    assert fetch.calls == [] and again["requests"] == 0
    assert again["reapplied"] == 2 and again["changed"] == 0
    assert again["unchanged"] == 18 and again["status"] == "success"


def test_a_pdf_that_does_not_read_writes_nothing_and_is_asked_again(factory):
    given = answers()
    given[("GET", ge.file_url(PATH_2), None)] = b"%PDF-damaged"
    first = run(factory, Fetcher(given))
    assert first["status"] == "partial" and first["failed"] == 1
    assert first["failed_editions"][0]["edition"] == 2
    assert {row.edition for row in stored(factory)} == {1}
    failed = runs(factory)["governance_evaluations:edition:2"]
    assert failed.status == "failed" and "unreadable PDF" in failed.error
    assert failed.metadata_json["raw_payload_id"] is not None
    fetch = Fetcher()
    again = run(factory, fetch)
    assert fetch.calls == [
        ("POST", ge.LIST_URL, None),
        ("GET", ge.file_url(PATH_2), None),
    ]
    assert again["status"] == "success" and again["inserted"] == 11


def test_an_error_page_is_not_stored(factory):
    given = answers()
    given[("GET", ge.file_url(PATH_1), None)] = b"<html>busy</html>"
    result = run(factory, Fetcher(given))
    assert result["status"] == "partial"
    assert "not a PDF" in result["failed_editions"][0]["error"]
    with factory() as db:
        endpoints = {raw.endpoint for raw in db.scalars(select(RawPayload))}
    assert ge.file_url(PATH_1) not in endpoints


def test_an_edition_the_pages_do_not_list_is_reported(factory):
    given = answers()
    given[("POST", ge.LIST_URL, "2014")] = page(edition_2_section())
    result = run(factory, Fetcher(given))
    assert result["status"] == "partial" and result["not_listed"] == [1]
    assert {row.edition for row in stored(factory)} == {2}


def test_the_editions_asked_can_be_chosen(factory):
    fetch = Fetcher()
    result = run(factory, fetch, first=2)
    assert fetch.calls == [
        ("POST", ge.LIST_URL, None),
        ("GET", ge.file_url(PATH_2), None),
    ]
    assert result["status"] == "success" and result["success"] == 1
    assert {row.edition for row in stored(factory)} == {2}


@pytest.mark.parametrize(
    "kwargs, error",
    [
        ({"max_requests": 0}, "--max-requests"),
        ({"first": 0}, "--first-edition"),
        ({"first": 2, "last": 1}, "before"),
    ],
)
def test_bad_arguments_are_refused(factory, kwargs, error):
    with pytest.raises(ge.Refused, match=error):
        run(factory, Fetcher({}), **kwargs)


def test_max_requests_stops_and_the_next_run_resumes(factory):
    fetch = Fetcher()
    first = run(factory, fetch, max_requests=3)
    assert len(fetch.calls) == 3
    assert (
        first["status"] == "partial" and first["aborted"] == "--max-requests 3 reached"
    )
    assert {row.edition for row in stored(factory)} == {1}
    fetch = Fetcher()
    again = run(factory, fetch)
    assert fetch.calls == [
        ("POST", ge.LIST_URL, None),
        ("GET", ge.file_url(PATH_2), None),
    ]
    assert again["status"] == "success" and len(stored(factory)) == 18


def test_a_failed_request_fails_its_page_or_edition_only(factory):
    given = answers()
    given[("POST", ge.LIST_URL, "2014")] = RuntimeError("timeout")
    given[("GET", ge.file_url(PATH_2), None)] = RuntimeError("timeout")
    fetch = Fetcher(given)
    result = run(factory, fetch)
    assert len(fetch.calls) == 3 and result["aborted"] is None
    assert result["status"] == "partial" and result["not_listed"] == [1]
    assert result["lists_failed"][0]["page"] == "list:2014"
    assert "timeout" in result["failed_editions"][0]["error"]
    assert stored(factory) == []
    assert runs(factory)["governance_evaluations:list:2014"].status == "failed"
    # The failed year page is asked again; 第 2 屆 too.
    fetch = Fetcher()
    assert run(factory, fetch)["status"] == "success"
    assert len(fetch.calls) == 4


def test_failed_requests_in_a_row_abort(factory, monkeypatch):
    monkeypatch.setattr(ge, "ABORT_AFTER_FAILURES", 2)
    given = answers()
    given[("POST", ge.LIST_URL, "2014")] = RuntimeError("timeout")
    given[("GET", ge.file_url(PATH_2), None)] = RuntimeError("timeout")
    fetch = Fetcher(given)
    result = run(factory, fetch)
    # The year page and 第 2 屆's PDF fail in a row: the run stops there.
    assert result["aborted"] == "2 failed requests in a row"
    assert result["status"] == "partial" and len(fetch.calls) == 3


def test_requests_are_spaced_and_wait_out_the_quiet_hours(factory):
    # Taipei 21:20: the daily's quiet time, until 23:30.
    late = datetime(2026, 12, 10, 13, 20, tzinfo=timezone.utc)
    # The first is the latest page's run date, the second its request.
    moments = iter([late, late] + [MORNING] * 10)
    slept: list[float] = []
    ticks = iter([0.0, 1.0, 1.5, 10.0, 10.5, 20.0, 20.5, 30.0])
    result = run(
        factory,
        Fetcher(),
        now=lambda: next(moments),
        sleep=slept.append,
        monotonic=lambda: next(ticks),
    )
    assert result["status"] == "success"
    assert slept[0] == 130 * 60  # 21:20 to 23:30
    assert slept[1] == pytest.approx(ge.REQUEST_INTERVAL_SECONDS - 1.0)
    assert result["waited_seconds"] == 7800.0


def test_without_the_table_the_run_is_refused(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    maker = sessionmaker(bind=engine)
    try:
        with maker() as db, pytest.raises(ge.Refused, match="init-db"):
            ge.backfill(db, fetch=Fetcher({}))
    finally:
        engine.dispose()


def test_without_a_session_after_the_publication_the_edition_fails(factory):
    with factory() as db:
        db.query(MarketBar).filter(MarketBar.trading_date >= S2016_NEXT).delete()
        db.commit()
    result = run(factory, Fetcher())
    assert result["status"] == "partial"
    assert "no TWSE session after 2016-04-26" in result["failed_editions"][0]["error"]


# --- the command ------------------------------------------------------------------------


def test_the_command_refuses_a_database_without_the_research_marker(
    tmp_path, monkeypatch, capsys
):
    from worker import cli

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr(
        "sys.argv", ["worker.cli", "governance-evaluations", "backfill"]
    )
    monkeypatch.setattr(
        cli,
        "run_governance_backfill",
        lambda *a, **k: pytest.fail("ran without the marker"),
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


def test_the_runner_refuses_too(tmp_path, monkeypatch):
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr(
        ge, "fetch_official", lambda *a, **k: pytest.fail("sent a request")
    )
    result = ge.run_governance_backfill(db_path=tmp_path / "stock.db")
    assert result["status"] == "refused"


def test_the_runner_passes_its_arguments(tmp_path, monkeypatch):
    from worker import quarterly_xbrl

    (tmp_path / "stock.db").write_bytes(b"")
    (tmp_path / quarterly_xbrl.MARKER_NAME).write_text(
        json.dumps({"purpose": quarterly_xbrl.MARKER_PURPOSE}), encoding="utf-8"
    )
    seen = []

    def backfill(db, first, last, **kwargs):
        seen.append((first, last, kwargs))
        if first == 9:
            raise ge.Refused("no")
        return {"status": "success"}

    monkeypatch.setattr(ge, "backfill", backfill)
    result = ge.run_governance_backfill(
        1, 3, max_requests=5, db_path=tmp_path / "stock.db"
    )
    assert result == {"status": "success"}
    assert seen == [(1, 3, {"reapply": False, "max_requests": 5})]
    refused = ge.run_governance_backfill(9, db_path=tmp_path / "stock.db")
    assert refused == {"status": "refused", "error": "no"}


def test_the_command_holds_maintenance_but_not_the_official_host_floor():
    from worker import cli

    args = argparse.Namespace(
        command="governance-evaluations", governance_command="backfill"
    )
    assert cli.maintenance_guarded(args) == "governance-evaluations backfill"
    # cgc.twse.com.tw is paced by the module itself (one try, 3.5 seconds).
    assert cli.backfill_command(args) is None


def test_the_command_passes_its_arguments(monkeypatch):
    from worker import cli

    seen = {}

    def runner(first, last, **kwargs):
        seen.update(first=first, last=last, **kwargs)
        return {"status": "partial"}

    monkeypatch.setattr(cli, "research_command_refusal", lambda _args: None)
    monkeypatch.setattr(cli, "run_governance_backfill", runner)
    monkeypatch.setattr(cli, "maintenance_guarded", lambda _args: None)
    monkeypatch.setattr(
        "sys.argv",
        [
            "worker.cli",
            "governance-evaluations",
            "backfill",
            "--first-edition",
            "3",
            "--last-edition",
            "10",
            "--reapply",
            "--max-requests",
            "4",
        ],
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    assert seen["first"] == 3 and seen["last"] == 10
    assert seen["reapply"] is True and seen["max_requests"] == 4


# --- the migration ----------------------------------------------------------------------

TABLE = "governance_evaluations"


def _alembic(engine):
    from alembic.config import Config

    from app import migrations

    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    return config


def test_the_migration_adds_an_empty_table_and_goes_down_again(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command

    from app.migration_revisions import REVISIONS

    revision = "0070_governance_evaluations"
    previous = REVISIONS[REVISIONS.index(revision) - 1]
    assert previous == "0069_tpex_warrants"
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = _alembic(engine)
    try:
        command.upgrade(config, revision)
        assert TABLE in inspect(engine).get_table_names()
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql(f"SELECT count(*) FROM {TABLE}").scalar()
                == 0
            )
        unique = inspect(engine).get_unique_constraints(TABLE)
        assert [item["column_names"] for item in unique] == [
            ["edition", "group_name", "market", "symbol"]
        ]
        referred = {
            item["referred_table"] for item in inspect(engine).get_foreign_keys(TABLE)
        }
        assert referred == {"instruments", "raw_payloads"}
        nullable = {
            item["name"]: item["nullable"]
            for item in inspect(engine).get_columns(TABLE)
        }
        assert nullable["instrument_id"] is True and nullable["market"] is True
        assert nullable["pct_from"] is True and nullable["symbol"] is False
        assert nullable["available_date"] is False and nullable["source"] is False
        assert nullable["data_as_of"] is False and nullable["raw_payload_id"] is False
        command.downgrade(config, previous)
        assert TABLE not in inspect(engine).get_table_names()
        command.upgrade(config, revision)
        assert TABLE in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_the_migration_matches_the_model(tmp_path):
    """The Alembic table has the model's columns, types and indexes."""

    pytest.importorskip("alembic")
    from alembic import command

    from app.db import Base

    engine = create_engine(f"sqlite:///{(tmp_path / 'a.db').as_posix()}")
    created = create_engine(f"sqlite:///{(tmp_path / 'c.db').as_posix()}")
    try:
        command.upgrade(_alembic(engine), "0070_governance_evaluations")
        Base.metadata.create_all(created, tables=[Base.metadata.tables[TABLE]])

        def shape(bind):
            columns = [
                (c["name"], str(c["type"]), c["nullable"])
                for c in inspect(bind).get_columns(TABLE)
            ]
            indexes = sorted(
                tuple(i["column_names"]) for i in inspect(bind).get_indexes(TABLE)
            )
            return sorted(columns), indexes

        assert shape(engine) == shape(created)
    finally:
        engine.dispose()
        created.dispose()


def test_the_fallback_upgrade_makes_the_same_table(tmp_path, monkeypatch):
    from app import migrations

    monkeypatch.setattr(migrations, "ALEMBIC_CONFIG_PATH", tmp_path / "absent.ini")
    engine = create_engine(f"sqlite:///{tmp_path / 'f.db'}")
    enable_sqlite_foreign_keys(engine)
    try:
        migrations.upgrade_database(engine)
        assert TABLE in inspect(engine).get_table_names()
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql(
                    "SELECT count(*) FROM schema_migrations "
                    "WHERE version='0070_governance_evaluations'"
                ).scalar()
                == 1
            )
    finally:
        engine.dispose()
