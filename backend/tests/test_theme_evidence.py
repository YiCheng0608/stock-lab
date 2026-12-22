"""Theme evidence checker (``themes verify``), offline.

``fixtures/theme_evidence/mops_t05st03_2327.html`` is a trimmed copy of the
MOPS 公司基本資料 page of 2327 國巨 fetched 2026-11-24 (rows other than 股票代號,
主要經營業務, 公司成立日期 and 英文簡稱 removed; the script line is added to check that
scripts are not page text); it stands for a page of any other site.

``mops_api_t05st03_<symbol>.json`` are answers of the MOPS site's own API of
2026-12-23, fields cut: 2492 (the quote is there as written), 2327 (the old
page's line breaks are 「、」) and 2475 (``code`` 500, no longer public).
"""

from __future__ import annotations

import copy
import inspect
import json
from datetime import date
from pathlib import Path

import httpx
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import worker.theme_evidence as evidence_module
from app.migrations import upgrade_database
from app.models import Instrument
from app.theme_table import validate_theme_table
from worker.theme_evidence import (
    PAGES_INDEX,
    EvidenceFetchError,
    PageStore,
    check_member,
    normalize_text,
    page_text,
    verify_table,
)

PAGES = Path(__file__).parent / "fixtures" / "theme_evidence"
URL = "https://mops.twse.com.tw/mops/#/web/t05st03?companyId=2327"
# The same saved page under a non-MOPS URL: whole-page matching, no co_id check.
OTHER_URL = "https://www.example.com/yageo-profile"
TYPES = {("TWSE", "2327"): "stock", ("TWSE", "0050"): "etf"}


def _table(url=URL):
    return {
        "schema_version": "theme-table/v1",
        "table": "themes_v1",
        "version": "2026.11.24",
        "themes": [
            {
                "id": "passive",
                "name": "被動元件",
                "description": "電容、電阻、電感",
                "keywords": ["被動元件", "電阻", "MLCC"],
                "valid_from": "2026-11-24",
                "members": [
                    {
                        "instrument": "TWSE:2327",
                        "name": "國巨",
                        "relation": "core_business",
                        "relevance": "high",
                        "evidence": [
                            {
                                "url": url,
                                "title": "公開資訊觀測站 公司基本資料：國巨",
                                "quote": "被動元件、電阻原料半成品 天線、主動元件",
                            }
                        ],
                    }
                ],
            }
        ],
    }


def _member(table):
    return table["themes"][0]["members"][0]


@pytest.fixture
def pages():
    return PageStore(pages_dir=PAGES)


def test_matching_member_passes(pages):
    table = _table()
    assert validate_theme_table(table) == []
    result = verify_table(table, pages, TYPES)
    assert result == {"status": "success", "checked": 1, "passed": 1, "failures": []}


# AC-2: the three failures


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (OTHER_URL, "evidence[0].quote: not found on page"),
        (URL, "evidence[0].quote: not found in 主要經營業務"),
    ],
)
def test_quote_not_on_page_fails(pages, url, expected):
    table = _table(url)
    _member(table)["evidence"][0]["quote"] = "被動元件、積層陶瓷電容"
    result = verify_table(table, pages, TYPES)
    assert result["status"] == "failed"
    assert result["failures"] == [
        {
            "location": "themes[0](passive).members[0](TWSE:2327)",
            "errors": [expected],
        }
    ]


def test_mops_quote_from_another_field_fails(pages):
    table = _table()
    table["themes"][0]["keywords"].append("國巨")
    _member(table)["evidence"][0]["quote"] = "國巨*"
    assert check_member(table["themes"][0], _member(table), pages, TYPES) == [
        "evidence[0].quote: not found in 主要經營業務"
    ]
    # The same text passes as a whole-page quote on a non-MOPS page.
    _member(table)["evidence"][0]["url"] = OTHER_URL
    assert check_member(table["themes"][0], _member(table), pages, TYPES) == []


def test_mops_company_id_must_be_the_member_symbol(pages):
    table = _table()
    _member(table)["instrument"] = "TWSE:2492"
    errors = check_member(
        table["themes"][0], _member(table), pages, {("TWSE", "2492"): "stock"}
    )
    assert errors == ["evidence[0].url: companyId=2327 is not 2492"]


def test_keywords_match_case_insensitively(pages):
    table = _table(OTHER_URL)
    table["themes"][0]["keywords"] = ["yageo"]
    _member(table)["evidence"][0]["quote"] = "國巨*"
    assert check_member(table["themes"][0], _member(table), pages, TYPES) == [
        "evidence[0].quote: no theme keyword"
    ]
    _member(table)["evidence"][0]["quote"] = "YAGEO"
    assert check_member(table["themes"][0], _member(table), pages, TYPES) == []


def test_quote_from_script_is_not_page_text(pages):
    table = _table(OTHER_URL)
    table["themes"][0]["keywords"].append("積層陶瓷電容")
    _member(table)["evidence"][0]["quote"] = "積層陶瓷電容龍頭"
    assert check_member(table["themes"][0], _member(table), pages, TYPES) == [
        "evidence[0].quote: not found on page"
    ]


def test_quote_without_theme_keyword_fails(pages):
    table = _table()
    _member(table)["evidence"][0]["quote"] = "機器設備、零件製造及銷售。"
    result = verify_table(table, pages, TYPES)
    assert result["status"] == "failed"
    assert result["failures"][0]["errors"] == ["evidence[0].quote: no theme keyword"]


@pytest.mark.parametrize(
    ("instrument", "expected"),
    [
        ("TWSE:0050", "instrument_type=etf is not a stock"),
        ("TPEx:9999", "unknown instrument"),
    ],
)
def test_instrument_that_is_not_a_stock_fails(pages, instrument, expected):
    table = _table(OTHER_URL)
    _member(table)["instrument"] = instrument
    result = verify_table(table, pages, TYPES)
    assert result["status"] == "failed"
    assert result["failures"][0]["errors"] == [expected]


# Selection, missing pages and keywords


def test_page_missing_from_saved_pages_fails(pages):
    table = _table()
    _member(table)["evidence"][0]["url"] = OTHER_URL + "-missing"
    assert check_member(table["themes"][0], _member(table), pages, TYPES) == [
        "evidence[0].url: page not in saved pages"
    ]


def test_theme_without_keywords_cannot_be_verified(pages):
    table = _table()
    del table["themes"][0]["keywords"]
    result = verify_table(table, pages, TYPES)
    assert result["failures"] == [
        {"location": "themes[0](passive)", "errors": ["keywords required to verify"]}
    ]


def test_since_and_theme_filters_select_members(pages):
    table = _table()
    broken = copy.deepcopy(table["themes"][0])
    broken.update(id="old", valid_from="2026-01-01")
    broken.pop("keywords")
    table["themes"].append(broken)
    assert verify_table(table, pages, TYPES, since=date(2026, 11, 24))["status"] == (
        "success"
    )
    assert verify_table(table, pages, TYPES, theme_ids=["passive"])["checked"] == 1
    assert verify_table(table, pages, TYPES, theme_ids=["nope"])["errors"] == [
        "unknown theme id: ['nope']"
    ]


def test_keywords_schema_rejects_empty_words():
    table = _table()
    table["themes"][0]["keywords"] = ["被動元件", " "]
    assert validate_theme_table(table) == [
        "themes[0](passive).keywords: non-empty list of words required"
    ]


def test_normalize_ignores_whitespace_markup_and_width():
    text = normalize_text(page_text("<p>ＡＢＦ&nbsp;載板<br>製造</p>".encode()))
    assert normalize_text("ABF 載板製造") in text


def test_page_text_uses_declared_charset():
    body = "<meta charset='big5'>被動元件".encode("big5")
    assert "被動元件" in page_text(body)


def test_fetch_saves_pages_and_offline_reread_matches(tmp_path):
    calls = []

    def handler(request):
        symbol = json.loads(request.content)["companyId"]
        calls.append((request.method, str(request.url), symbol))
        if symbol == "2327":
            return httpx.Response(200, content=_answer("2327"))
        return httpx.Response(403)

    sleeps = []
    store = PageStore(
        save_dir=tmp_path,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
        sleep=sleeps.append,
    )
    table = _table()
    assert verify_table(table, store, TYPES)["status"] == "success"
    with pytest.raises(EvidenceFetchError, match="HTTP 403"):
        store.text(URL.replace("2327", "2492"))
    store.text(URL)  # cached: no third request
    api = "https://mops.twse.com.tw/mops/api/t05st03"
    assert calls == [("POST", api, "2327"), ("POST", api, "2492")]
    assert sleeps == [evidence_module.FETCH_DELAY_SECONDS]
    index = json.loads((tmp_path / PAGES_INDEX).read_text(encoding="utf-8"))
    assert list(index) == [URL]
    assert verify_table(table, PageStore(pages_dir=tmp_path), TYPES)["passed"] == 1


# The MOPS site's answers (#1750)


def _answer(symbol):
    return (PAGES / f"mops_api_t05st03_{symbol}.json").read_bytes()


def _errors(store, symbol, quote, url=None):
    theme = {"keywords": ["電阻"]}
    member = {
        "instrument": f"TWSE:{symbol}",
        "evidence": [
            {"url": url or evidence_module.mops_profile_url(symbol), "quote": quote}
        ],
    }
    return check_member(theme, member, store, {("TWSE", symbol): "stock"})


def test_mops_quote_as_written_passes(pages):
    assert _errors(pages, "2492", "晶片電阻及保險絲、電感") == []


def test_mops_quote_ignores_the_list_mark_on_both_sides(pages):
    # The site writes 半成品<BR>天線 as 半成品、天線; the stored quotes have a space.
    assert _errors(pages, "2327", "電阻原料半成品 天線、主動元件") == []
    assert _errors(pages, "2327", "電阻原料、半成品、天線") == []
    # Other pages are still compared mark for mark.
    assert _errors(pages, "2327", "電阻原料半成品 天線", OTHER_URL) == []
    assert _errors(pages, "2327", "電阻原料半成品、天線", OTHER_URL) == [
        "evidence[0].quote: not found on page"
    ]


def test_mops_code_500_is_a_fetch_error(pages):
    error = "MOPS code 500: 該 2475 公開發行公司不繼續公開發行！"
    assert _errors(pages, "2475", "電阻") == [f"evidence[0].url: {error}"]


@pytest.mark.parametrize(
    ("body", "error"),
    [
        (b"<html>maintenance</html>", "MOPS answer is not JSON"),
        (b"\xff\xfe\x00", "MOPS answer is not JSON"),
        (b"[]", "MOPS answer is not an object"),
        (b'{"result": null}', "MOPS code None: None"),
        (b'{"code": 200, "result": null}', "no 主要經營業務 in MOPS answer"),
        (b'{"code": 200, "result": {}}', "no 主要經營業務 in MOPS answer"),
        (
            b'{"code": 200, "result": {"mainBusiness": {"value": " "}}}',
            "no 主要經營業務 in MOPS answer",
        ),
    ],
)
def test_a_broken_mops_answer_is_a_fetch_error(body, error):
    transport = httpx.MockTransport(lambda _request: httpx.Response(200, content=body))
    store = PageStore(client=httpx.Client(transport=transport))
    with pytest.raises(EvidenceFetchError, match=error):
        store.text(URL)


def test_two_companies_do_not_share_a_page(tmp_path):
    # Every company is the same API URL with another body.
    def handler(request):
        return httpx.Response(
            200, content=_answer(json.loads(request.content)["companyId"])
        )

    urls = [evidence_module.mops_profile_url(symbol) for symbol in ("2327", "2492")]
    store = PageStore(
        save_dir=tmp_path,
        delay=0,
        client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    live = [store.text(url) for url in urls]
    assert live[0].startswith("被動元件") and live[1].startswith("電子零組件製造業")
    saved = PageStore(pages_dir=tmp_path)
    assert [saved.text(url) for url in urls] == live
    index = json.loads((tmp_path / PAGES_INDEX).read_text(encoding="utf-8"))
    assert sorted(index) == sorted(urls)
    assert len({entry["file"] for entry in index.values()}) == 2


def test_the_old_mops_site_is_never_asked():
    from worker import theme_discovery

    for module in (evidence_module, theme_discovery):
        assert "mopsov" not in inspect.getsource(module)
    table = evidence_module.THEME_TABLE_PATH.read_text(encoding="utf-8")
    assert "mopsov" not in table

    def handler(_request):
        raise AssertionError("no request expected")

    store = PageStore(client=httpx.Client(transport=httpx.MockTransport(handler)))
    old = "https://mopsov.twse.com.tw/mops/web/ajax_t05st03?co_id=2327"
    assert _errors(store, "2327", "電阻", old) == [
        "evidence[0].url: companyId= is not 2327",
        "evidence[0].url: old MOPS page: change the URL to "
        "https://mops.twse.com.tw/mops/#/web/t05st03?companyId=<symbol> "
        "and fetch it again",
    ]


def test_an_old_saved_mops_page_says_to_fetch_it_again(tmp_path):
    entry = {"file": "old.html", "content_type": "text/html"}
    (tmp_path / "old.html").write_bytes((PAGES / "mops_t05st03_2327.html").read_bytes())
    (tmp_path / PAGES_INDEX).write_text(json.dumps({URL: entry}), encoding="utf-8")
    with pytest.raises(EvidenceFetchError, match="old MOPS site's HTML: fetch it"):
        PageStore(pages_dir=tmp_path).text(URL)


def test_a_failed_page_is_asked_once_per_run():
    calls = []

    def handler(request):
        calls.append(request.url)
        return httpx.Response(200, content=_answer("2475"))

    store = PageStore(client=httpx.Client(transport=httpx.MockTransport(handler)))
    url = evidence_module.mops_profile_url("2475")
    for _ in range(2):
        with pytest.raises(EvidenceFetchError, match="MOPS code 500"):
            store.text(url)
    assert len(calls) == 1


def test_a_mops_word_or_quote_of_only_list_marks_fails(pages):
    evidence = {"url": URL, "quote": "、"}
    member = {"instrument": "TWSE:2327", "evidence": [evidence]}
    assert check_member({"keywords": ["、"]}, member, pages, TYPES) == [
        "evidence[0].quote: no theme keyword",
        "evidence[0].quote: not found in 主要經營業務",
    ]
    evidence["url"] = OTHER_URL  # other pages: compared as written
    assert check_member({"keywords": ["、"]}, member, pages, TYPES) == []


def test_cli_verify_exits_1_on_failure(tmp_path, monkeypatch, capsys):
    import worker.cli as cli

    table = _table()
    _member(table)["evidence"][0]["quote"] = "被動元件、不存在的字"
    path = tmp_path / "themes.json"
    path.write_text(json.dumps(table, ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(evidence_module, "_instrument_types", lambda: TYPES)
    monkeypatch.setattr(
        "sys.argv",
        [
            "worker.cli",
            "themes",
            "verify",
            "--file",
            str(path),
            "--pages-dir",
            str(PAGES),
        ],
    )
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 1
    assert "not found in 主要經營業務" in capsys.readouterr().out


def test_cli_verify_rejects_bad_since(monkeypatch, capsys):
    import worker.cli as cli

    monkeypatch.setattr(
        "sys.argv", ["worker.cli", "themes", "verify", "--since", "11/24"]
    )
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 2
    assert "--since must be YYYY-MM-DD" in capsys.readouterr().err


def test_instrument_types_read_twse_and_tpex_from_db(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'types.db'}")
    upgrade_database(engine)
    factory = sessionmaker(bind=engine)
    with factory() as db:
        for exchange, symbol, kind in [
            ("TWSE", "2327", "stock"),
            ("TPEx", "6488", "stock"),
            ("TWSE", "0050", "etf"),
            ("TAIFEX", "TX", "futures"),
        ]:
            db.add(
                Instrument(
                    market="TW",
                    exchange=exchange,
                    symbol=symbol,
                    name=symbol,
                    instrument_type=kind,
                    status="active",
                )
            )
        db.commit()
    monkeypatch.setattr(evidence_module, "SessionLocal", factory)
    assert evidence_module._instrument_types() == {
        ("TWSE", "2327"): "stock",
        ("TPEx", "6488"): "stock",
        ("TWSE", "0050"): "etf",
    }
    engine.dispose()
