import json
import os
import stat
from datetime import date
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

import index_bar_payloads
import worker.sources as sources
from app.indicators import is_synthetic_bar
from app.raw_paths import compressed_file, raw_file_exists, read_raw_bytes
from worker.mops_events import MOPS_EVENT_LIST_ENDPOINT


# The stop tables collect asks by range (#582, #1349).
HALT_ENDPOINTS = (
    sources.TWSE_REDUCTION_ENDPOINT,
    sources.TPEX_REDUCTION_ENDPOINT,
    sources.TWSE_PAR_VALUE_ENDPOINT,
    sources.TPEX_PAR_VALUE_ENDPOINT,
)


def empty_par_value_report(url):
    """An empty answer of TWSE TWTB8U or TPEx pvChgRslt for the range in
    ``url``, as the official tables answer a range without a stop (#1349)."""

    query = parse_qs(urlsplit(url).query)
    start, end = (query[key][0].replace("/", "") for key in ("startDate", "endDate"))
    if url.startswith(sources.TWSE_PAR_VALUE_ENDPOINT):
        return {
            "stat": "OK",
            "params": {"startDate": start, "endDate": end, "response": "json"},
            "fields": list(sources._PAR_VALUE_FIELDS["TWSE"]),
            "data": [],
        }
    return {
        "date": f"{start}~{end}",
        "tables": [
            {
                "totalCount": 0,
                "fields": list(sources._PAR_VALUE_FIELDS["TPEx"]),
                "data": [],
            }
        ],
        "stat": "ok",
    }


def empty_reduction_report(url):
    """An empty answer of TWSE TWTAUU or TPEx revivt for the range in ``url``
    (#582), or of the par value change tables (#1349)."""

    if url.startswith(HALT_ENDPOINTS[2:]):
        return empty_par_value_report(url)
    query = parse_qs(urlsplit(url).query)
    if url.startswith(sources.TWSE_REDUCTION_ENDPOINT):
        return {"stat": "很抱歉，沒有符合條件的資料!"}
    start, end = (query[key][0].replace("/", "") for key in ("startDate", "endDate"))
    return {
        "date": f"{start}~{end}",
        "tables": [
            {
                "totalCount": 0,
                "fields": [
                    "恢復買賣日期",
                    "股票代號",
                    "名稱",
                    "減資原因",
                    "詳細資料",
                ],
                "data": [],
            }
        ],
        "stat": "ok",
    }


def mops_event_list_payload(rows):
    """A ``t05st02`` response with the official column titles."""

    return {
        "code": 200,
        "message": "查詢成功",
        "result": {
            "titles": [
                {"main": name, "sub": []}
                for name in (
                    "發言日期",
                    "發言時間",
                    "公司代號",
                    "公司名稱",
                    "主旨",
                    "詳細資料",
                )
            ],
            "data": rows,
        },
        "datetime": "115/09/04 18:30:00",
    }


@pytest.mark.parametrize("amount", [0, 1])
def test_direct_bar_record_without_turnover_evidence_defaults_unknown(amount):
    bar = sources.BarRecord(
        symbol="1101",
        trading_date=date(2026, 9, 4),
        open=100,
        high=101,
        low=99,
        close=100,
        volume=1000,
        turnover=amount,
    )
    assert (bar.turnover, bar.turnover_status, bar.turnover_reason) == (
        amount,
        "unknown",
        None,
    )


class FixtureFetcher:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def __call__(self, url: str, **_kwargs):
        self.calls.append(url)
        if url == sources.TWSE_LISTED_ENDPOINT:
            return [
                {
                    "Code": "1101",
                    "Name": "TWSE Cement",
                    "DateOfListing": "2020/01/02",
                    "Industry": "Cement",
                },
                {
                    "Code": "9999",
                    "Name": "TWSE New",
                    "DateOfListing": "2026/08/01",
                    "Industry": "Technology",
                },
            ]
        if url == sources.TWSE_ETF_ENDPOINT:
            return [
                {
                    "FundCode": "0050",
                    "Name": "Taiwan 50 ETF",
                    "FundType": "broad market",
                    "DateOfListing": "2003/06/30",
                }
            ]
        if url == sources.TWSE_NEW_LISTING_ENDPOINT:
            return [{"Code": "9999", "ApprovedListingDate": "2026/08/01"}]
        if url == sources.TWSE_DAILY_ENDPOINT:
            return [
                {
                    "Code": code,
                    "Date": "2026-09-04",
                    "OpeningPrice": "100",
                    "HighestPrice": "105",
                    "LowestPrice": "98",
                    "ClosingPrice": "103",
                    "TradeVolume": "1000",
                    "TradeValue": "103000",
                }
                for code in ("1101", "0050", "9999")
            ]
        if url == sources.TWSE_INDEX_ENDPOINT:
            return [
                {
                    "\u6307\u6578": "\u767c\u884c\u91cf\u52a0\u6b0a\u80a1\u50f9\u6307\u6578",
                    "\u65e5\u671f": "1150904",
                    "\u6536\u76e4\u6307\u6578": "24000",
                }
            ]
        if url == sources.TWSE_ACTION_ENDPOINT:
            return [
                {"Code": "1101", "Date": "2026-06-30", "CashDividend": "2.0"},
                {"Code": "1101", "Date": "2026-12-31", "CashDividend": "3.0"},
            ]
        if url == sources.TWSE_EVENT_ENDPOINT:
            return [
                {
                    "Code": "1101",
                    "AnnouncementDate": "2026-09-04",
                    "Title": "material event",
                }
            ]
        if url == sources.TWSE_FUNDAMENTAL_ENDPOINT:
            return [{"Code": "1101", "Year": "115", "Quarter": "2", "EPS": "3.2"}]
        if url == sources.TPEX_LISTED_ENDPOINT:
            return [
                {
                    "SecuritiesCompanyCode": "7001",
                    "CompanyName": "TPEx Company",
                    "DateOfListing": "2020/01/02",
                    "SecuritiesIndustryCode": "20",
                }
            ]
        if url == sources.TPEX_ETF_ENDPOINT:
            return {
                "status": "success",
                "data": [
                    {
                        "stockNo": "00679B",
                        "stockName": "元大美債20年",
                        "listingDate": "2020/01/02",
                        "indexName": "",
                    }
                ],
            }
        if url == sources.TPEX_DAILY_ENDPOINT:
            return [
                {
                    "SecuritiesCompanyCode": "7001",
                    "CompanyName": "TPEx Company",
                    "Date": "2026-09-04",
                    "Open": "50",
                    "High": "52",
                    "Low": "49",
                    "Close": "51",
                    "TradingShares": "2000",
                    "TransactionAmount": "102000",
                },
                {
                    "SecuritiesCompanyCode": "00679B",
                    "CompanyName": "Bond ETF",
                    "Date": "2026-09-04",
                    "Open": "25",
                    "High": "25.2",
                    "Low": "24.8",
                    "Close": "25",
                    "TradingShares": "3000",
                    "TransactionAmount": "75000",
                },
            ]
        if url == sources.TPEX_EMERGING_ENDPOINT:
            return [
                {
                    "SecuritiesCompanyCode": "7002",
                    "CompanyName": "TPEx Emerging",
                    "Date": "2026-09-04",
                    "LatestPrice": "20",
                    "Highest": "21",
                    "Lowest": "19",
                    "TransactionVolume": "500",
                }
            ]
        if url == sources.TPEX_ACTION_ENDPOINT:
            return [
                {
                    "SecuritiesCompanyCode": "7001",
                    "Date": "2026-07-01",
                    "CashDividend": "1.0",
                    "OpeningReferencePrice": "50",
                }
            ]
        if url == sources.TPEX_ANNOUNCED_ACTION_ENDPOINT:
            return [
                {
                    "ExRrightsExDividendDate": "1150907",
                    "SecuritiesCompanyCode": "7001",
                    "CompanyName": "TPEx Company",
                    "ExRrightsExDividend": "除息",
                    "CashDividend": "1.00000000",
                }
            ]
        if url == sources.TPEX_SUSPEND_ENDPOINT:
            return [{"SecuritiesCompanyCode": "7001", "CompanyName": "TPEx Company"}]
        if url == sources.TPEX_SUSPEND_HISTORY_ENDPOINT:
            return [
                {
                    "SecuritiesCompanyCode": "7001",
                    "DateOfSuspendedTrading": "2026/09/02",
                    "DateOfResumedTrading": "2026/09/03",
                }
            ]
        if url == sources.TPEX_EVENT_ENDPOINT:
            return [
                {
                    "SecuritiesCompanyCode": "7001",
                    "AnnouncementDate": "2026-09-04",
                    "Title": "TPEx event",
                }
            ]
        if url == sources.TPEX_FUNDAMENTAL_ENDPOINT:
            return [
                {
                    "SecuritiesCompanyCode": "7001",
                    "Year": "115",
                    "Quarter": "2",
                    "EPS": "1.1",
                }
            ]
        if url.startswith(sources.TWSE_CHIP_ENDPOINT):
            return {
                "date": "20260904",
                "fields": [
                    "Code",
                    "ForeignBuySellDifferenceExcludingForeignDealer",
                    "InvestmentTrustBuySellDifference",
                    "DealerBuySellDifference",
                ],
                "data": [["1101", "10", "2", "1"]],
            }
        if url.startswith(sources.TWSE_MARGIN_HISTORY_ENDPOINT):
            return {
                "date": "20260904",
                "tables": [
                    {"fields": ["summary"], "data": [["summary"]]},
                    {
                        "fields": [
                            "代號",
                            "名稱",
                            "買進",
                            "賣出",
                            "現金償還",
                            "前日餘額",
                            "今日餘額",
                            "次一營業日限額",
                            "買進",
                            "賣出",
                            "現券償還",
                            "前日餘額",
                            "今日餘額",
                        ],
                        "data": [
                            [
                                "1101",
                                "Cement",
                                "1",
                                "2",
                                "0",
                                "9787",
                                "11242",
                                "0",
                                "0",
                                "0",
                                "0",
                                "0",
                                "0",
                            ]
                        ],
                    },
                ],
            }
        if url == sources.TPEX_HISTORY_API:
            return {
                "stat": "ok",
                "date": "20260904",
                "tables": [
                    {
                        "fields": [
                            "代號",
                            "名稱",
                            "收盤",
                            "漲跌",
                            "開盤",
                            "最高",
                            "最低",
                            "均價",
                            "成交股數",
                            "成交金額(元)",
                        ],
                        "data": [
                            [
                                "7001",
                                "TPEx Company",
                                "51",
                                "0",
                                "50",
                                "52",
                                "49",
                                "51",
                                "2000",
                                "102000",
                            ],
                            [
                                "00679B",
                                "元大美債20年",
                                "25",
                                "0",
                                "25",
                                "25.2",
                                "24.8",
                                "25",
                                "3000",
                                "75000",
                            ],
                            [
                                "700019",
                                "Warrant",
                                "1",
                                "0",
                                "1",
                                "1",
                                "1",
                                "1",
                                "100",
                                "---",
                            ],
                            [
                                "7002",
                                "Emerging",
                                "20",
                                "0",
                                "19",
                                "21",
                                "19",
                                "20",
                                "500",
                                "10000",
                            ],
                        ],
                    }
                ],
            }
        if url == sources.TPEX_CHIP_HISTORY_ENDPOINT:
            return {
                "stat": "ok",
                "date": "20260904",
                "tables": [
                    {
                        "fields": [f"f{i}" for i in range(24)],
                        "data": [
                            [
                                "7001",
                                "TPEx Company",
                                "1",
                                "2",
                                "10",
                                "1",
                                "2",
                                "1",
                                "1",
                                "2",
                                "1",
                                "2",
                                "3",
                                "4",
                                "1",
                                "2",
                                "3",
                                "4",
                                "5",
                                "6",
                                "7",
                                "8",
                                "9",
                                "10",
                            ]
                        ],
                    }
                ],
            }
        if url == sources.TPEX_MARGIN_HISTORY_ENDPOINT:
            return {
                "stat": "ok",
                "date": "20260904",
                "tables": [
                    {
                        "fields": [f"m{i}" for i in range(20)],
                        "data": [
                            [
                                "7001",
                                "TPEx Company",
                                "100",
                                "1",
                                "2",
                                "3",
                                "110",
                                "0",
                                "0",
                                "0",
                                "0",
                                "0",
                                "0",
                                "0",
                                "0",
                                "0",
                                "0",
                                "0",
                                "0",
                                "0",
                            ]
                        ],
                    }
                ],
            }
        if url.startswith(sources.TWSE_DAILY_HISTORY_ENDPOINT):
            return {
                "date": "20260904",
                "tables": [
                    {
                        "title": "115\u5e7409\u670804\u65e5 \u50f9\u683c\u6307\u6578(\u81fa\u7063\u8b49\u5238\u4ea4\u6613\u6240)",
                        "fields": ["\u6307\u6578", "\u6536\u76e4\u6307\u6578"],
                        "data": [
                            [
                                "\u767c\u884c\u91cf\u52a0\u6b0a\u80a1\u50f9\u6307\u6578",
                                "24000",
                            ]
                        ],
                    },
                    {
                        "title": "\u6bcf\u65e5\u6536\u76e4\u884c\u60c5",
                        "fields": [
                            "Code",
                            "OpeningPrice",
                            "HighestPrice",
                            "LowestPrice",
                            "ClosingPrice",
                            "TradeVolume",
                            "TradeValue",
                        ],
                        "data": [["1101", "100", "101", "99", "100", "1000", "100000"]],
                    },
                ],
            }
        if url.startswith(sources.TWSE_HISTORY_API) or url.startswith(
            sources.TWSE_INDEX_HISTORY_API
        ):
            return []
        if url == sources.TPEX_HIGHLIGHT_ENDPOINT:
            return [
                {
                    "Date": "1150904",
                    "CloseIndex": "260.00",
                    "IndexChange": "1.20",
                    "DailyTradingValue": "1",
                    "PriceRiseCompanyNumbers": "1",
                    "PriceDeclineCompanyNumbers": "0",
                    "PriceFlatCompanyNumbers": "1",
                    "LimitUpCompanyNumbers": "0",
                    "LimitDownCompanyNumbers": "0",
                    "UnmatchedCompanyNumbersSuspensionStocksIncluded": "0",
                }
            ]
        if url == MOPS_EVENT_LIST_ENDPOINT:
            # The dated MOPS list (Issue #464): answered, no listed/OTC rows.
            return mops_event_list_payload([])
        if url == sources.TPEX_EMERGING_ISSUER_ENDPOINT:
            # The emerging roster (Issue #512): names only.
            return [
                {
                    "Date": "1150904",
                    "SecuritiesCompanyCode": "7808",
                    "CompanyAbbreviation": "訊聯智藥",
                }
            ]
        if url in (
            sources.TWSE_MONTHLY_REVENUE_ENDPOINT,
            sources.TPEX_MONTHLY_REVENUE_ENDPOINT,
        ):
            # The monthly revenue snapshots (Issue #530): August, released 09/03.
            code = "1101" if url == sources.TWSE_MONTHLY_REVENUE_ENDPOINT else "7001"
            return [
                {
                    "出表日期": "1150903",
                    "資料年月": "11508",
                    "公司代號": code,
                    "營業收入-當月營收": "1000",
                    "營業收入-去年當月營收": "800",
                    "營業收入-去年同月增減(%)": "25",
                    "累計營業收入-當月累計營收": "8000",
                }
            ]
        if url.startswith(HALT_ENDPOINTS):
            # The capital reduction and par value change tables (Issue #582,
            # #1349): no stop in the range.
            return empty_reduction_report(url)
        if index_bar_payloads.is_index_report(url):
            # The monthly index reports (Issue #552): no session yet, so the
            # collect keeps the close-only TAIEX row these tests expect.
            return index_bar_payloads.empty_report(url, _kwargs.get("data"))
        if url == sources.TAIFEX_DAILY_FUTURES_ENDPOINT:
            # The TAIFEX open-data report (Issue #552) of the fixture session.
            return index_bar_payloads.taifex_report(date(2026, 9, 4))
        raise AssertionError(f"unexpected endpoint: {url}")


def test_official_adapters_normalize_universe_bars_actions_and_mops(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    fetcher = FixtureFetcher()
    adapter = sources.OfficialMarketDataAdapter(
        twse=sources.TwseAdapter(fetcher),
        tpex=sources.TpexAdapter(fetcher),
    )

    batch = adapter.fetch(date(2026, 9, 4), date(2026, 9, 4))

    by_key = {(item.exchange, item.symbol): item for item in batch.instruments}
    assert ("TWSE", "1101") in by_key
    assert by_key[("TWSE", "0050")].instrument_type == "etf"
    assert by_key[("TWSE", "0050")].etf_category == "broad_market"
    assert by_key[("TPEx", "00679B")].instrument_type == "etf"
    assert by_key[("TPEx", "00679B")].etf_category == "bond"
    assert ("TPEx", "7002") not in by_key
    assert ("TPEx", "700019") not in by_key
    tpex_bar_symbols = {item.symbol for item in batch.bars if item.exchange == "TPEx"}
    assert "700019" not in tpex_bar_symbols
    # A four-digit code outside the lists reaches the collector, which writes
    # it only to a stored instrument and otherwise records it (Issue #212).
    assert "7002" in tpex_bar_symbols
    assert any(item.exchange == "TWSE" for item in batch.bars)
    assert all(not item.is_suspended for item in batch.bars if item.exchange == "TPEx")
    # Informational only: kept as a notice so it never downgrades the run.
    assert any(
        "announcements do not establish bar suspension status" in notice
        for notice in batch.notices
    )
    assert not any(
        "announcements do not establish bar suspension status" in warning
        for warning in batch.warnings
    )
    assert batch.actions and batch.events and batch.fundamentals
    assert {item.event_type for item in batch.events if item.exchange == "TPEx"} >= {
        "suspension",
        "resumption",
        "material_information",
    }
    assert batch.chips and all(
        item.exchange in {"TWSE", "TPEx"} for item in batch.chips
    )
    assert {item.action_date for item in batch.actions if item.exchange == "TWSE"} == {
        date(2026, 6, 30)
    }
    assert {item.action_date for item in batch.actions if item.exchange == "TPEx"} == {
        date(2026, 7, 1)
    }
    assert len(batch.payloads) >= 14
    assert all(
        item.sha256 and raw_file_exists(item.payload_path) for item in batch.payloads
    )
    assert fetcher.calls.count(sources.TPEX_SUSPEND_ENDPOINT) == 1
    assert fetcher.calls.count(sources.TPEX_SUSPEND_HISTORY_ENDPOINT) == 1


def test_historical_parser_adds_symbol_and_backfill_is_bounded():
    payload = {
        "fields": [
            "Date",
            "OpeningPrice",
            "HighestPrice",
            "LowestPrice",
            "ClosingPrice",
            "TradeVolume",
            "TradeValue",
        ],
        "data": [["2026/08/03", "100", "105", "98", "103", "1000", "103000"]],
    }
    rows = sources.parse_twse_historical_payload(payload, symbol="1101")
    assert len(rows) == 1
    assert rows[0].symbol == "1101"
    assert rows[0].trading_date == date(2026, 8, 3)
    with pytest.raises(ValueError):
        sources._ensure_backfill_window(date(2026, 1, 1), date(2026, 9, 4))


@pytest.mark.parametrize(
    ("parser", "symbol_key", "amount_key"),
    [
        (sources.parse_twse_daily_rows, "Code", "TradeValue"),
        (sources.parse_tpex_daily_rows, "SecuritiesCompanyCode", "TransactionAmount"),
    ],
)
@pytest.mark.parametrize(
    ("raw_amount", "expected_amount", "expected_status", "expected_reason"),
    [
        (None, 0.0, "unavailable", "missing"),
        ("---", 0.0, "unavailable", "missing"),
        ("not-a-number", 0.0, "unavailable", "invalid"),
        ("-5", 0.0, "unavailable", "invalid"),
        ("0", 0.0, "available", None),
        ("1,234", 1234.0, "available", None),
    ],
)
def test_daily_turnover_availability_preserves_price_and_volume(
    parser,
    symbol_key,
    amount_key,
    raw_amount,
    expected_amount,
    expected_status,
    expected_reason,
):
    row = {
        symbol_key: "1101",
        "Date": "2026-09-04",
        "OpeningPrice": "100",
        "HighestPrice": "105",
        "LowestPrice": "98",
        "ClosingPrice": "103",
        "Open": "100",
        "High": "105",
        "Low": "98",
        "Close": "103",
        "TradeVolume": "1000",
        "TradingShares": "1000",
    }
    if raw_amount is not None:
        row[amount_key] = raw_amount
    bars = parser([row])
    assert len(bars) == 1
    bar = bars[0]
    assert (bar.open, bar.high, bar.low, bar.close, bar.volume) == (
        100,
        105,
        98,
        103,
        1000,
    )
    assert (bar.turnover, bar.turnover_status, bar.turnover_reason) == (
        expected_amount,
        expected_status,
        expected_reason,
    )


def test_twse_all_daily_report_parser_selects_security_table():
    payload = {
        "date": "20260904",
        "tables": [
            {
                "title": "大盤統計資訊",
                "fields": ["指數", "成交量"],
                "data": [["TAIEX", "100"]],
            },
            {
                "title": "個股日成交資訊",
                "fields": [
                    "證券代號",
                    "證券名稱",
                    "成交股數",
                    "成交筆數",
                    "成交金額",
                    "開盤價",
                    "最高價",
                    "最低價",
                    "收盤價",
                    "漲跌價差",
                ],
                "data": [
                    [
                        "1101",
                        "Cement",
                        "1,000",
                        "10",
                        "103,000",
                        "100",
                        "105",
                        "98",
                        "103",
                        "+1",
                    ]
                ],
            },
        ],
    }
    rows = sources.parse_twse_all_daily_payload(
        payload,
        requested_date=date(2026, 9, 4),
    )
    assert len(rows) == 1
    assert rows[0].symbol == "1101"
    assert rows[0].trading_date == date(2026, 9, 4)
    assert rows[0].close == 103
    assert rows[0].volume == 1000
    assert (rows[0].turnover_status, rows[0].turnover_reason) == ("available", None)


def test_twse_mi_index_explicit_no_data_is_skipped_for_non_trading_weekday(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    calls: list[str] = []

    def fetcher(url: str, **_kwargs):
        calls.append(url)
        if url == sources.TWSE_DAILY_ENDPOINT:
            return []
        if url.startswith(sources.TWSE_DAILY_HISTORY_ENDPOINT):
            return {
                "stat": "\u5f88\u62b1\u6b49\uff0c\u6c92\u6709\u7b26\u5408\u689d\u4ef6\u7684\u8cc7\u6599!",
                "type": "ALLBUT0999",
            }
        raise AssertionError(url)

    rows, payloads = sources.TwseAdapter(fetcher).fetch_bars(
        ["1101"], date(2026, 6, 19), date(2026, 6, 19)
    )
    assert rows == []
    assert len(payloads) == 2
    assert any("date=20260619&type=ALLBUT0999&response=json" in url for url in calls)


def test_twse_mi_index_rows_without_reported_date_fail_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")

    def fetcher(url: str, **_kwargs):
        if url == sources.TWSE_DAILY_ENDPOINT:
            return []
        if url.startswith(sources.TWSE_DAILY_HISTORY_ENDPOINT):
            return {
                "stat": "\u5f88\u62b1\u6b49\uff0c\u6c92\u6709\u7b26\u5408\u689d\u4ef6\u7684\u8cc7\u6599!",
                "type": "ALLBUT0999",
                "tables": [{"fields": ["Code"], "data": [["1101"]]}],
            }
        raise AssertionError(url)

    with pytest.raises(sources.OfficialDataError, match="omitted its reported date"):
        sources.TwseAdapter(fetcher).fetch_bars(
            ["1101"], date(2026, 6, 19), date(2026, 6, 19)
        )


def test_twse_mi_index_taiex_row_uses_requested_date_and_provenance():
    payload = {
        "date": "20260605",
        "tables": [
            {
                "title": "115\u5e7406\u670805\u65e5 \u50f9\u683c\u6307\u6578(\u81fa\u7063\u8b49\u5238\u4ea4\u6613\u6240)",
                "fields": ["\u6307\u6578", "\u6536\u76e4\u6307\u6578", "\u6f32\u8dcc"],
                "data": [
                    [
                        "\u767c\u884c\u91cf\u52a0\u6b0a\u80a1\u50f9\u6307\u6578",
                        "22123.45",
                        "+",
                    ]
                ],
            }
        ],
    }
    rows = sources.parse_twse_taiex_from_all_daily_payload(
        payload,
        requested_date=date(2026, 6, 5),
        payload_sha256="fixture-sha",
    )
    assert len(rows) == 1
    assert rows[0].symbol == "TAIEX"
    assert rows[0].trading_date == date(2026, 6, 5)
    assert rows[0].close == 22123.45
    assert rows[0].payload_sha256 == "fixture-sha"
    assert (rows[0].turnover, rows[0].turnover_status, rows[0].turnover_reason) == (
        0,
        "unavailable",
        "synthetic_index",
    )
    # The indicators leave its high/low and volume fields empty (#394).
    assert is_synthetic_bar(rows[0].source, rows[0].turnover_reason)


def test_twse_mi_index_selects_price_table_not_return_table():
    payload = {
        "date": "20260908",
        "tables": [
            {
                "title": "115\u5e7409\u670808\u65e5 \u50f9\u683c\u6307\u6578(\u81fa\u7063\u8b49\u5238\u4ea4\u6613\u6240)",
                "fields": ["\u6307\u6578", "\u6536\u76e4\u6307\u6578", "\u6f32\u8dcc"],
                "data": [
                    [
                        "\u767c\u884c\u91cf\u52a0\u6b0a\u80a1\u50f9\u6307\u6578",
                        "47105.78",
                        "-",
                    ]
                ],
            },
            {
                "title": "115\u5e7409\u670808\u65e5 \u5831\u916c\u6307\u6578(\u81fa\u7063\u8b49\u5238\u4ea4\u6613\u6240)",
                "fields": [
                    "\u5831\u916c\u6307\u6578",
                    "\u6536\u76e4\u6307\u6578",
                    "\u6f32\u8dcc",
                ],
                "data": [
                    [
                        "\u767c\u884c\u91cf\u52a0\u6b0a\u80a1\u50f9\u5831\u916c\u6307\u6578",
                        "108777.60",
                        "-",
                    ]
                ],
            },
        ],
    }
    rows = sources.parse_twse_taiex_from_all_daily_payload(
        payload,
        requested_date=date(2026, 9, 8),
    )
    assert len(rows) == 1
    assert rows[0].close == 47105.78


# Issue #764: raw_payloads 28605 (2019-04-29) and 28609 (2019-04-30) of the
# research volume, shortened to four price-index rows, two return-index rows
# and two security rows.  2019-04-29 names the TAIEX row 加權股價指數.
MI_INDEX_FIXTURES = Path(__file__).parent / "fixtures" / "market_summary"


def mi_index_fixture(day: str) -> dict:
    """A shortened MI_INDEX report of ``fixtures/market_summary`` (YYYYMMDD)."""

    return json.loads(
        (MI_INDEX_FIXTURES / f"twse_mi_index_{day}.json").read_text(encoding="utf-8")
    )


def _price_table(payload: dict) -> dict:
    """The table the parsers read: the whole title once the ROC date is cut."""

    (table,) = [
        table
        for table in payload["tables"]
        if sources._ROC_TITLE_PREFIX.sub("", "".join(str(table.get("title")).split()))
        == "價格指數(臺灣證券交易所)"
    ]
    return table


@pytest.mark.parametrize(
    ("day", "requested", "close"),
    [
        # raw 28605: the row reads 加權股價指數.
        ("20190429", date(2019, 4, 29), 10939.06),
        # raw 28609: the row reads 發行量加權股價指數.
        ("20190430", date(2019, 4, 30), 10967.73),
    ],
)
def test_twse_mi_index_taiex_accepts_both_official_names(day, requested, close):
    rows = sources.parse_twse_taiex_from_all_daily_payload(
        mi_index_fixture(day), requested_date=requested, payload_sha256="raw"
    )

    assert [(row.symbol, row.trading_date, row.close) for row in rows] == [
        ("TAIEX", requested, close)
    ]
    assert rows[0].source == "twse_index"
    assert rows[0].payload_sha256 == "raw"


def test_twse_mi_index_taiex_names_are_exact():
    assert sources.TWSE_INDEX_NAMES == (
        "發行量加權股價指數",
        "加權股價指數",
    )
    payload = mi_index_fixture("20190429")
    price = _price_table(payload)
    taiex = next(r for r in price["data"] if r[0] in sources.TWSE_INDEX_NAMES)
    # The return-index row 加權股價報酬指數 of the same report is not TAIEX:
    # moved into the price table it must not be read in place of the row.
    return_row = next(
        r
        for table in payload["tables"]
        if table.get("title") == "報酬指數(臺灣證券交易所)"
        for r in table["data"]
        if r[0] == "加權股價報酬指數"
    )
    price["data"] = [r for r in price["data"] if r is not taiex] + [return_row]
    assert (
        sources.parse_twse_taiex_from_all_daily_payload(
            payload, requested_date=date(2019, 4, 29)
        )
        == []
    )

    # Only the return table carries the name: still no TAIEX.
    payload = mi_index_fixture("20190429")
    price = _price_table(payload)
    price["data"] = [r for r in price["data"] if r[0] not in sources.TWSE_INDEX_NAMES]
    assert (
        sources.parse_twse_taiex_from_all_daily_payload(
            payload, requested_date=date(2019, 4, 29)
        )
        == []
    )

    # A row that only contains the name, with padding or a suffix, is not one.
    for label in ("加權股價指數(日)", "臺灣加權股價指數"):
        payload = mi_index_fixture("20190429")
        price = _price_table(payload)
        for r in price["data"]:
            if r[0] in sources.TWSE_INDEX_NAMES:
                r[0] = label
        assert (
            sources.parse_twse_taiex_from_all_daily_payload(
                payload, requested_date=date(2019, 4, 29)
            )
            == []
        )


def test_twse_mi_index_taiex_rejects_both_names_in_one_table():
    payload = mi_index_fixture("20190429")
    price = _price_table(payload)
    old = next(r for r in price["data"] if r[0] == sources.TWSE_INDEX_NAMES[1])
    new = list(old)
    new[0] = sources.TWSE_INDEX_NAMES[0]
    price["data"].append(new)

    assert (
        sources.parse_twse_taiex_from_all_daily_payload(
            payload, requested_date=date(2019, 4, 29)
        )
        == []
    )


def test_twse_mi_index_taiex_old_name_still_needs_a_positive_close():
    for close in ("0.00", "-1", "--", "nan"):
        payload = mi_index_fixture("20190429")
        for r in _price_table(payload)["data"]:
            if r[0] == sources.TWSE_INDEX_NAMES[1]:
                r[1] = close
        assert (
            sources.parse_twse_taiex_from_all_daily_payload(
                payload, requested_date=date(2019, 4, 29)
            )
            == []
        ), close


def test_twse_openapi_adjacent_dates_select_exact_price_row():
    price_label = "\u767c\u884c\u91cf\u52a0\u6b0a\u80a1\u50f9\u6307\u6578"
    return_label = "\u767c\u884c\u91cf\u52a0\u6b0a\u80a1\u50f9\u5831\u916c\u6307\u6578"
    rows_by_date = {
        "2026-09-07": [
            {
                "\u6307\u6578": price_label,
                "\u65e5\u671f": "1150907",
                "\u6536\u76e4\u6307\u6578": "47326.27",
            },
            {
                "\u6307\u6578": return_label,
                "\u65e5\u671f": "1150907",
                "\u6536\u76e4\u6307\u6578": "109275.93",
            },
        ],
        "2026-09-08": [
            {
                "\u6307\u6578": price_label,
                "\u65e5\u671f": "1150908",
                "\u6536\u76e4\u6307\u6578": "47105.78",
            },
            {
                "\u6307\u6578": return_label,
                "\u65e5\u671f": "1150908",
                "\u6536\u76e4\u6307\u6578": "108777.60",
            },
        ],
    }
    first = sources.parse_twse_taiex_from_index_payload(
        rows_by_date["2026-09-07"], requested_date=date(2026, 9, 7)
    )
    second = sources.parse_twse_taiex_from_index_payload(
        rows_by_date["2026-09-08"], requested_date=date(2026, 9, 8)
    )
    assert [row.close for row in first] == [47326.27]
    assert [row.close for row in second] == [47105.78]
    assert all(
        row.turnover_status == "unavailable"
        and row.turnover_reason == "synthetic_index"
        and is_synthetic_bar(row.source, row.turnover_reason)
        for row in [*first, *second]
    )


def test_twse_monthly_index_does_not_claim_synthetic_turnover_is_available():
    rows = sources.parse_twse_index_history_payload(
        [{"Date": "2026-09-04", "ClosingIndex": "24000"}]
    )
    assert len(rows) == 1
    assert (rows[0].turnover, rows[0].turnover_status, rows[0].turnover_reason) == (
        0,
        "unavailable",
        "synthetic_index",
    )
    assert is_synthetic_bar(rows[0].source, rows[0].turnover_reason)


def test_twse_taiex_parser_rejects_wrong_date_duplicate_and_nonpositive_rows():
    base = {
        "\u6307\u6578": "\u767c\u884c\u91cf\u52a0\u6b0a\u80a1\u50f9\u6307\u6578",
        "\u65e5\u671f": "1150908",
        "\u6536\u76e4\u6307\u6578": "47105.78",
    }
    assert (
        sources.parse_twse_taiex_from_index_payload(
            [base], requested_date=date(2026, 9, 7)
        )
        == []
    )
    assert (
        sources.parse_twse_taiex_from_index_payload(
            [base, dict(base)], requested_date=date(2026, 9, 8)
        )
        == []
    )
    invalid = dict(base, **{"\u6536\u76e4\u6307\u6578": "0"})
    assert (
        sources.parse_twse_taiex_from_index_payload(
            [invalid], requested_date=date(2026, 9, 8)
        )
        == []
    )


def test_twse_one_day_current_bars_still_fetch_date_scoped_taiex(tmp_path, monkeypatch):
    """A current security snapshot must not bypass TAIEX date validation."""

    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    requested = date(2026, 9, 8)
    calls: list[str] = []

    def fetcher(url: str, **_kwargs):
        calls.append(url)
        if url == sources.TWSE_DAILY_ENDPOINT:
            return [
                {
                    "Code": "1101",
                    "Date": requested.isoformat(),
                    "OpeningPrice": "100",
                    "HighestPrice": "101",
                    "LowestPrice": "99",
                    "ClosingPrice": "100",
                    "TradeVolume": "1000",
                    "TradeValue": "100000",
                }
            ]
        if url.startswith(sources.TWSE_DAILY_HISTORY_ENDPOINT):
            return {
                "date": "20260908",
                "tables": [
                    {
                        "title": "115\u5e7409\u670808\u65e5 \u50f9\u683c\u6307\u6578(\u81fa\u7063\u8b49\u5238\u4ea4\u6613\u6240)",
                        "fields": ["\u6307\u6578", "\u6536\u76e4\u6307\u6578"],
                        "data": [
                            [
                                "\u767c\u884c\u91cf\u52a0\u6b0a\u80a1\u50f9\u6307\u6578",
                                "24000",
                            ]
                        ],
                    }
                ],
            }
        raise AssertionError(url)

    rows, payloads = sources.TwseAdapter(fetcher).fetch_bars(
        ["1101"], requested, requested
    )

    assert any(row.symbol == "TAIEX" and row.trading_date == requested for row in rows)
    assert any(url.startswith(sources.TWSE_DAILY_HISTORY_ENDPOINT) for url in calls)
    assert len(payloads) == 2


def test_twse_holiday_calendar_excludes_known_closed_session(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    calls: list[str] = []

    def fetcher(url: str, **_kwargs):
        calls.append(url)
        if url == sources.TWSE_DAILY_ENDPOINT:
            return []
        if url == sources.TWSE_HOLIDAY_ENDPOINT:
            return [
                {
                    "Date": "1150619",
                    "Name": "\u7aef\u5348\u7bc0",
                    "Description": "\u4f9d\u898f\u5b9a\u653e\u5047 1 \u65e5",
                }
            ]
        if url.startswith(sources.TWSE_DAILY_HISTORY_ENDPOINT):
            requested = "20260618" if "20260618" in url else "20260622"
            return {
                "date": requested,
                "tables": [
                    {
                        "title": "115\u5e7406\u670818\u65e5 \u50f9\u683c\u6307\u6578(\u81fa\u7063\u8b49\u5238\u4ea4\u6613\u6240)",
                        "fields": ["\u6307\u6578", "\u6536\u76e4\u6307\u6578"],
                        "data": [
                            [
                                "\u767c\u884c\u91cf\u52a0\u6b0a\u80a1\u50f9\u6307\u6578",
                                "100",
                            ]
                        ],
                    },
                    {
                        "fields": [
                            "Code",
                            "OpeningPrice",
                            "HighestPrice",
                            "LowestPrice",
                            "ClosingPrice",
                            "TradeVolume",
                            "TradeValue",
                        ],
                        "data": [["1101", "100", "101", "99", "100", "1000", "100000"]],
                    },
                ],
            }
        raise AssertionError(url)

    rows, payloads = sources.TwseAdapter(fetcher).fetch_bars(
        ["1101"], date(2026, 6, 18), date(2026, 6, 22)
    )
    assert {row.trading_date for row in rows} == {date(2026, 6, 18), date(2026, 6, 22)}
    assert {row.symbol for row in rows} == {"1101", "TAIEX"}
    assert not any("date=20260619" in url for url in calls)
    assert len(payloads) == 4  # daily feed, official calendar, and two sessions


def test_twse_historical_transport_failure_is_partial_and_date_scoped(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")

    def session_payload(requested: str):
        return {
            "date": requested,
            "tables": [
                {
                    "title": "115\u5e7406\u670818\u65e5 \u50f9\u683c\u6307\u6578(\u81fa\u7063\u8b49\u5238\u4ea4\u6613\u6240)",
                    "fields": ["\u6307\u6578", "\u6536\u76e4\u6307\u6578"],
                    "data": [
                        [
                            "\u767c\u884c\u91cf\u52a0\u6b0a\u80a1\u50f9\u6307\u6578",
                            "100",
                        ]
                    ],
                },
                {
                    "title": "個股日成交資訊",
                    "fields": [
                        "證券代號",
                        "開盤價",
                        "最高價",
                        "最低價",
                        "收盤價",
                        "成交股數",
                        "成交金額",
                    ],
                    "data": [["1101", "100", "101", "99", "100", "1000", "100000"]],
                },
            ],
        }

    def fetcher(url: str, **_kwargs):
        if url == sources.TWSE_DAILY_ENDPOINT:
            return []
        if url == sources.TWSE_HOLIDAY_ENDPOINT:
            return []
        if url.startswith(sources.TWSE_DAILY_HISTORY_ENDPOINT):
            if "date=20260619" in url:
                raise sources.OfficialDataError(
                    "official endpoint retry exhausted (307): " + url
                )
            if "date=20260618" in url:
                return session_payload("20260618")
            if "date=20260622" in url:
                return session_payload("20260622")
        raise AssertionError(url)

    adapter = sources.TwseAdapter(fetcher)
    rows, payloads = adapter.fetch_bars(["1101"], date(2026, 6, 18), date(2026, 6, 22))

    assert {row.trading_date for row in rows} == {date(2026, 6, 18), date(2026, 6, 22)}
    assert len(payloads) == 4  # daily feed, calendar, and two successful sessions
    assert len(adapter.fetch_warnings) == 1
    warning = adapter.fetch_warnings[0]
    assert "2026-06-19" in warning
    assert sources.TWSE_DAILY_HISTORY_ENDPOINT in warning


def test_tpex_backfill_empty_history_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")

    def fetcher(url: str):
        if url == sources.TPEX_DAILY_ENDPOINT:
            return [
                {
                    "SecuritiesCompanyCode": "7001",
                    "Date": "2026-09-04",
                    "Open": "50",
                    "High": "52",
                    "Low": "49",
                    "Close": "51",
                    "TradingShares": "2000",
                    "TransactionAmount": "102000",
                }
            ]
        if url.startswith(sources.TPEX_HISTORY_API):
            return []
        raise AssertionError(f"unexpected endpoint: {url}")

    adapter = sources.TpexAdapter(fetcher)
    with pytest.raises(sources.OfficialDataError, match="no prior-session OHLCV"):
        adapter.fetch_bars(["7001"], date(2026, 9, 3), date(2026, 9, 4))


def test_suspension_parser_does_not_infer_from_empty_rows():
    assert sources.parse_suspended_symbols(
        [{"SecuritiesCompanyCode": "7001"}, {"SecuritiesCompanyCode": ""}]
    ) == {"7001"}
    assert sources.parse_suspended_symbols([]) == set()


def test_twse_margin_duplicate_headers_use_financing_positions():
    payload = {
        "date": "20260904",
        "tables": [
            {"fields": ["summary"], "data": [["summary"]]},
            {
                "fields": [
                    "代號",
                    "名稱",
                    "買進",
                    "賣出",
                    "現金償還",
                    "前日餘額",
                    "今日餘額",
                    "次一營業日限額",
                    "買進",
                    "賣出",
                    "現券償還",
                    "前日餘額",
                    "今日餘額",
                ],
                "data": [
                    [
                        "00400A",
                        "fixture",
                        "0",
                        "0",
                        "0",
                        "9787",
                        "11242",
                        "0",
                        "0",
                        "0",
                        "0",
                        "77",
                        "88",
                    ]
                ],
            },
        ],
    }
    rows = sources.parse_twse_margin_rows(payload, trading_date=date(2026, 9, 4))
    assert len(rows) == 1
    assert rows[0].exchange == "TWSE"
    assert rows[0].margin_balance == 11242
    assert rows[0].margin_change == 1455


def test_tpex_institutional_fixed_positions_do_not_leak_into_twse_parser():
    payload = {
        "tables": [
            {
                "fields": [f"f{i}" for i in range(24)],
                "data": [
                    [
                        "7001",
                        "name",
                        "1",
                        "2",
                        "10",
                        "1",
                        "2",
                        "3",
                        "4",
                        "5",
                        "6",
                        "7",
                        "8",
                        "20",
                        "10",
                        "11",
                        "12",
                        "13",
                        "14",
                        "15",
                        "16",
                        "17",
                        "30",
                        "40",
                    ]
                ],
            }
        ]
    }
    rows = sources.parse_tpex_institutional_rows(payload, trading_date=date(2026, 9, 4))
    assert rows[0].exchange == "TPEx"
    assert rows[0].foreign_buy == 10
    assert rows[0].trust_buy == 20
    assert rows[0].dealer_buy == 30
    assert rows[0].total_buy_sell == 40
    assert sources.parse_twse_margin_rows(payload, trading_date=date(2026, 9, 4)) == []


def test_tpex_wrong_reported_date_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")

    def fetcher(url: str, **_kwargs):
        if url == sources.TPEX_HISTORY_API:
            return {
                "stat": "ok",
                "date": "20260904",
                "tables": [
                    {
                        "fields": [
                            "代號",
                            "名稱",
                            "收盤",
                            "漲跌",
                            "開盤",
                            "最高",
                            "最低",
                            "均價",
                            "成交股數",
                            "成交金額(元)",
                        ],
                        "data": [
                            ["7001", "fixture", "1", "0", "1", "1", "1", "1", "1", "1"]
                        ],
                    }
                ],
            }
        raise AssertionError(url)

    with pytest.raises(sources.OfficialDataError, match="date report mismatch"):
        sources.TpexAdapter(fetcher).fetch_bars(
            ["7001"], date(2026, 6, 5), date(2026, 6, 5)
        )


def test_twse_historical_wrong_reported_date_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")

    def fetcher(url: str, **_kwargs):
        if url == sources.TWSE_DAILY_ENDPOINT:
            return []
        if url.startswith(sources.TWSE_DAILY_HISTORY_ENDPOINT):
            return {
                "date": "20260904",
                "tables": [
                    {
                        "fields": [
                            "證券代號",
                            "開盤價",
                            "最高價",
                            "最低價",
                            "收盤價",
                            "成交股數",
                            "成交金額",
                        ],
                        "data": [["1101", "100", "101", "99", "100", "1000", "100000"]],
                    }
                ],
            }
        raise AssertionError(url)

    with pytest.raises(sources.OfficialDataError, match="date report mismatch"):
        sources.TwseAdapter(fetcher).fetch_bars(
            ["1101"], date(2026, 6, 5), date(2026, 6, 5)
        )


def test_twse_wrong_reported_date_is_fail_closed_for_optional_chips(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")

    def fetcher(url: str, **_kwargs):
        return {"date": "20260904", "fields": ["Code"], "data": [["1101"]]}

    rows, payloads, warnings = sources.TwseAdapter(fetcher).fetch_chips(
        [date(2026, 6, 5)], {"1101"}
    )
    assert rows == []
    assert len(payloads) == 2
    assert any("date report mismatch" in warning for warning in warnings)


def test_fetch_json_retries_520_then_succeeds_and_does_not_retry_4xx(monkeypatch):
    request = httpx.Request("POST", "https://fixture.example")
    responses = [
        httpx.Response(520, request=request),
        httpx.Response(200, json={"ok": True}, request=request),
    ]
    calls = {"count": 0}

    def post(*_args, **_kwargs):
        calls["count"] += 1
        return responses.pop(0)

    monkeypatch.setattr(sources.httpx, "post", post)
    monkeypatch.setattr(sources.time, "sleep", lambda _delay: None)
    assert sources.fetch_json("https://fixture.example", method="POST") == {"ok": True}
    assert calls["count"] == 2

    calls["count"] = 0
    monkeypatch.setattr(
        sources.httpx,
        "post",
        lambda *_args, **_kwargs: (
            calls.__setitem__("count", calls["count"] + 1)
            or httpx.Response(404, request=request)
        ),
    )
    with pytest.raises(sources.OfficialDataError, match="rejected request"):
        sources.fetch_json("https://fixture.example", method="POST")
    assert calls["count"] == 1


def test_fetch_json_retries_body_bearing_307_without_location(monkeypatch):
    request = httpx.Request("GET", "https://fixture.example")
    responses = [
        httpx.Response(
            307, content=b"temporary CDN security response", request=request
        ),
        httpx.Response(200, json={"ok": True}, request=request),
    ]
    calls = {"count": 0}

    def get(*_args, **_kwargs):
        calls["count"] += 1
        return responses.pop(0)

    monkeypatch.setattr(sources.httpx, "get", get)
    monkeypatch.setattr(sources.time, "sleep", lambda _delay: None)
    assert sources.fetch_json("https://fixture.example") == {"ok": True}
    assert calls["count"] == 2


def test_fetch_json_wraps_transport_retry_exhaustion_with_cause(monkeypatch):
    calls = {"count": 0}

    def post(*_args, **_kwargs):
        calls["count"] += 1
        raise httpx.TransportError("fixture network down")

    monkeypatch.setattr(sources.httpx, "post", post)
    monkeypatch.setattr(sources.time, "sleep", lambda _delay: None)
    with pytest.raises(
        sources.OfficialDataError, match="transport retry exhausted"
    ) as error:
        sources.fetch_json("https://fixture.example", method="POST")
    assert calls["count"] == 3
    assert isinstance(error.value.__cause__, httpx.TransportError)


def test_fetch_json_wraps_retryable_http_exhaustion_with_cause(monkeypatch):
    request = httpx.Request("GET", "https://fixture.example")
    calls = {"count": 0}

    def get(*_args, **_kwargs):
        calls["count"] += 1
        return httpx.Response(520, content=b"temporary edge failure", request=request)

    monkeypatch.setattr(sources.httpx, "get", get)
    monkeypatch.setattr(sources.time, "sleep", lambda _delay: None)
    with pytest.raises(sources.OfficialDataError, match="retry exhausted") as error:
        sources.fetch_json("https://fixture.example")
    assert calls["count"] == 3
    assert isinstance(error.value.__cause__, httpx.HTTPStatusError)


# Timestamps written below (#376). `frozen_utcnow` (conftest) makes app.clock answer one
# instant to every caller, so a stamp taken from local time or the real clock stores a
# value other than the one asserted here.


def test_a_capture_without_a_time_is_stamped_with_the_clock(frozen_utcnow):
    stored = sources.persist_raw_payload(
        "twse", "https://example.test/a", {"a": 1}, "2026-10-29"
    )
    day_dir = sources.RAW_DIR / "twse" / "2026" / "10" / "29"
    assert stored.parent == day_dir
    meta = json.loads(stored.with_suffix(".meta.json").read_text(encoding="utf-8"))
    assert meta["collected_at"] == "2026-10-29T17:04:05.678901"

    captured = sources.capture_payload(
        "twse", "https://example.test/b", {"b": 1}, "2026-10-29"
    )
    assert captured.collected_at == frozen_utcnow.at
    assert captured.payload_path.parent == day_dir


# Raw files survive a power loss (#772): written through a synced temporary file, an
# empty or damaged file is rewritten with the same content, a whole one is kept.  A JSON
# capture is kept as <sha256>.json.gz while its path stays <sha256>.json (#1439).

_RAW_PAYLOAD = {"date": "2026-11-13", "rows": [[1, "台積電"]]}


def _raw_target() -> tuple[Path, bytes]:
    encoded = sources._encode_payload(_RAW_PAYLOAD)
    digest = sources.hashlib.sha256(encoded).hexdigest()
    return sources.RAW_DIR / "twse" / "2026" / "11" / "13" / f"{digest}.json", encoded


def _persist_raw():
    return sources.persist_raw_payload(
        "twse",
        "https://example.test/raw",
        _RAW_PAYLOAD,
        "2026-11-13",
        collected_at=sources.datetime(2026, 11, 13, 9, 30),
    )


def test_raw_files_are_synced_before_they_are_renamed_into_place(monkeypatch):
    events: list[tuple[str, str]] = []
    real_fsync, real_replace = sources.os.fsync, sources.os.replace

    def fsync(descriptor):
        is_dir = stat.S_ISDIR(sources.os.fstat(descriptor).st_mode)
        events.append(("fsync", "dir" if is_dir else "file"))
        return real_fsync(descriptor)

    def replace(source, target):
        events.append(("replace", Path(target).name))
        assert Path(source).parent == Path(target).parent
        assert Path(source).name.startswith(f".{Path(target).name}.tmp-")
        return real_replace(source, target)

    monkeypatch.setattr(sources.os, "fsync", fsync)
    monkeypatch.setattr(sources.os, "replace", replace)
    stored = _persist_raw()
    target, encoded = _raw_target()
    packed = compressed_file(target)
    assert stored == target
    assert read_raw_bytes(str(target)) == encoded
    meta = target.with_suffix(".meta.json")
    assert json.loads(meta.read_text(encoding="utf-8"))["sha256"] == target.stem
    assert events == [
        ("fsync", "file"),
        ("replace", packed.name),
        ("fsync", "dir"),
        ("fsync", "file"),
        ("replace", meta.name),
        ("fsync", "dir"),
    ]
    assert sorted(path.name for path in target.parent.iterdir()) == sorted(
        [packed.name, meta.name]
    )


@pytest.mark.parametrize("damage", ["empty", "same_size_other_bytes", "missing_meta"])
def test_a_damaged_raw_file_is_rewritten_with_the_same_content(damage, capsys):
    target, encoded = _raw_target()
    packed = compressed_file(target)
    meta = target.with_suffix(".meta.json")
    _persist_raw()
    if damage == "empty":
        packed.write_bytes(b"")
        meta.write_bytes(b"")
    elif damage == "same_size_other_bytes":
        packed.write_bytes(b"x" * packed.stat().st_size)
    else:
        meta.unlink()
    capsys.readouterr()
    assert _persist_raw() == target
    assert read_raw_bytes(str(target)) == encoded
    assert json.loads(meta.read_text(encoding="utf-8"))["sha256"] == target.stem
    warned = capsys.readouterr()
    assert warned.out == ""
    damaged = {"empty": 2, "same_size_other_bytes": 1, "missing_meta": 0}[damage]
    assert warned.err.count("warning:") == damaged


def test_a_whole_raw_file_is_not_rewritten(monkeypatch):
    target, _encoded = _raw_target()
    _persist_raw()
    packed = compressed_file(target)
    meta = target.with_suffix(".meta.json")
    before = (packed.stat().st_mtime_ns, meta.stat().st_mtime_ns)

    def no_write(*_args, **_kwargs):
        raise AssertionError("a whole raw file must not be written again")

    monkeypatch.setattr(sources.os, "replace", no_write)
    monkeypatch.setattr(sources.tempfile, "mkstemp", no_write)
    assert _persist_raw() == target
    assert (packed.stat().st_mtime_ns, meta.stat().st_mtime_ns) == before


def test_content_whose_sha_is_not_the_file_name_is_not_written():
    target, encoded = _raw_target()
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"")
    with pytest.raises(sources.OfficialDataError, match="does not match"):
        sources.write_raw_file(target, encoded + b" ")
    assert target.read_bytes() == b""
    assert [path.name for path in target.parent.iterdir()] == [target.name]


def _zip_target(data: bytes, suffix: str = ".zip") -> Path:
    digest = sources.hashlib.sha256(data).hexdigest()
    return sources.RAW_DIR / "mops_tifrs" / "2026" / "11" / "16" / f"{digest}{suffix}"


ZIP_BYTES = b"PK\x03\x04 an archive's bytes (#781)"


def test_a_zip_named_by_its_sha_is_written():
    target = _zip_target(ZIP_BYTES)
    target.parent.mkdir(parents=True, exist_ok=True)
    sources.write_raw_file(target, ZIP_BYTES)
    assert target.read_bytes() == ZIP_BYTES


@pytest.mark.parametrize("suffix", [".bin", ".zip.json", "", ".ZIP"])
def test_a_raw_file_with_another_suffix_is_refused(suffix):
    target = _zip_target(ZIP_BYTES, suffix)
    target.parent.mkdir(parents=True, exist_ok=True)
    with pytest.raises(sources.OfficialDataError, match="does not match"):
        sources.write_raw_file(target, ZIP_BYTES)
    assert not target.exists()


def test_a_zip_whose_sha_is_not_the_file_name_is_refused():
    target = _zip_target(ZIP_BYTES)
    target.parent.mkdir(parents=True, exist_ok=True)
    with pytest.raises(sources.OfficialDataError, match="does not match"):
        sources.write_raw_file(target, ZIP_BYTES + b" ")
    assert not target.exists()


def test_ensure_raw_file_keeps_a_whole_zip_and_writes_its_metadata(monkeypatch):
    target = _zip_target(ZIP_BYTES)
    digest = target.stem
    metadata = {"source": "mops_tifrs", "sha256": digest}
    assert sources.ensure_raw_file(target, ZIP_BYTES, metadata) == sources.RAW_MISSING
    meta = target.with_name(f"{digest}.meta.json")
    assert json.loads(meta.read_text("utf-8")) == metadata

    writes: list[Path] = []
    real = sources._write_durably
    monkeypatch.setattr(
        sources,
        "_write_durably",
        lambda path, data: (writes.append(path), real(path, data)),
    )
    assert sources.ensure_raw_file(target, ZIP_BYTES, metadata) is None
    assert writes == []
    assert target.read_bytes() == ZIP_BYTES


def test_a_failed_raw_write_raises_and_leaves_no_file(monkeypatch):
    def fsync(_descriptor):
        raise OSError(5, "fixture I/O error")

    monkeypatch.setattr(sources.os, "fsync", fsync)
    target, _encoded = _raw_target()
    with pytest.raises(OSError, match="fixture I/O error"):
        _persist_raw()
    assert not target.parent.exists() or list(target.parent.iterdir()) == []


def test_raw_files_keep_the_umask_mode_not_mkstemps_0600():
    # #772 review 6893593170: mkstemp creates 0600 and os.replace keeps it; the files
    # are written as write_bytes did, 0666 less the umask (0644 in the image).
    current = os.umask(0o022)
    os.umask(current)
    expected = 0o666 & ~current
    target, _encoded = _raw_target()
    _persist_raw()
    for path in (compressed_file(target), target.with_suffix(".meta.json")):
        assert stat.S_IMODE(path.stat().st_mode) == expected


# Weekend sessions (Issue #790): 2012-12-22 is a Saturday the FMTQIK table
# lists; 2012-12-23 (Sunday) and 2012-12-29 (Saturday) are not sessions.
LISTED_SATURDAY = date(2012, 12, 22)


def test_listed_weekend_session_is_a_request_date_and_others_are_not():
    # Before #790 the Saturday was dropped: this list had no 2012-12-22.
    assert list(sources._weekday_dates(date(2012, 12, 21), date(2012, 12, 31))) == [
        date(2012, 12, 21),
        LISTED_SATURDAY,
        date(2012, 12, 24),
        date(2012, 12, 25),
        date(2012, 12, 26),
        date(2012, 12, 27),
        date(2012, 12, 28),
        date(2012, 12, 31),
    ]
    assert sources.is_request_date(LISTED_SATURDAY)
    for day in (date(2012, 12, 23), date(2012, 12, 29), date(2012, 12, 30)):
        assert not sources.is_request_date(day)


def test_official_weekend_sessions_are_weekends_before_2019():
    assert sources.OFFICIAL_WEEKEND_SESSIONS
    for day in sources.OFFICIAL_WEEKEND_SESSIONS:
        assert day.weekday() >= 5, day
        assert sources.TWSE_QUOTES_FIRST_DATE <= day < date(2019, 1, 1), day


def test_weekday_range_request_dates_are_unchanged():
    # A range without a listed weekend gives exactly the Monday-Friday days.
    for start, end in (
        (date(2026, 6, 1), date(2026, 8, 31)),
        (date(2012, 12, 24), date(2013, 2, 22)),
        (date(2019, 1, 1), date(2019, 3, 31)),
    ):
        expected = []
        cursor = start
        while cursor <= end:
            if cursor.weekday() < 5:
                expected.append(cursor)
            cursor = date.fromordinal(cursor.toordinal() + 1)
        assert list(sources._weekday_dates(start, end)) == expected


def _mi_index_dates(start: date, end: date, tmp_path, monkeypatch) -> list[str]:
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    asked: list[str] = []

    def fetcher(url: str, **_kwargs):
        if url in {sources.TWSE_DAILY_ENDPOINT, sources.TWSE_HOLIDAY_ENDPOINT}:
            return []
        if url.startswith(sources.TWSE_DAILY_HISTORY_ENDPOINT):
            asked.append(parse_qs(urlsplit(url).query)["date"][0])
            return {
                "stat": "\u5f88\u62b1\u6b49\uff0c\u6c92\u6709\u7b26\u5408\u689d\u4ef6\u7684\u8cc7\u6599!",
                "type": "ALLBUT0999",
            }
        raise AssertionError(url)

    sources.TwseAdapter(fetcher).fetch_bars(["1101"], start, end)
    return asked


def test_twse_historical_bars_ask_the_listed_saturday(tmp_path, monkeypatch):
    # Old code asked 20121221 and 20121224 only (red before #790).
    assert _mi_index_dates(
        date(2012, 12, 21), date(2012, 12, 24), tmp_path, monkeypatch
    ) == ["20121221", "20121222", "20121224"]
    assert _mi_index_dates(LISTED_SATURDAY, LISTED_SATURDAY, tmp_path, monkeypatch) == [
        "20121222"
    ]


def test_twse_historical_bars_skip_unlisted_weekends(tmp_path, monkeypatch):
    assert _mi_index_dates(
        date(2012, 12, 28), date(2012, 12, 31), tmp_path, monkeypatch
    ) == ["20121228", "20121231"]
    assert (
        _mi_index_dates(date(2012, 12, 29), date(2012, 12, 30), tmp_path, monkeypatch)
        == []
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        # #818: TWT49U before ROC 100 writes the year with two digits.
        ("93年02月11日", date(2004, 2, 11)),
        ("99年12月31日", date(2010, 12, 31)),
        ("100年01月03日", date(2011, 1, 3)),
        ("101年05月02日", date(2012, 5, 2)),
        ("093年02月11日", date(2004, 2, 11)),
        ("93 年 2 月 11 日", date(2004, 2, 11)),
        # A bare six-digit number is not read as a ROC date.
        ("930211", None),
        ("93年02月30日", None),
        # Spellings read before #818 keep their results.
        ("20040211", date(2004, 2, 11)),
        ("1010502", date(2012, 5, 2)),
        ("0930211", date(2004, 2, 11)),
        ("93/02/11", date(2004, 2, 11)),
        (" 93/03/31", date(2004, 3, 31)),
        ("101/08/01", date(2012, 8, 1)),
        ("2006/02/27", date(2006, 2, 27)),
        ("2004-02-11", date(2004, 2, 11)),
        ("115/11/16 18:01:51", None),
        ("20040201~20040229", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_roc_date_reads_two_digit_roc_years(value, expected):
    assert sources.parse_roc_date(value) == expected


# Issue #818: the stored TWT49U answers of the research volume, unchanged
# (raw/twse/2026/11/16/809146be… for 2004-02, raw/twse/2026/11/15/b0e8a8e7…
# for 2012-05).  2004-02 writes 93年02月11日, 2012-05 writes 101年05月03日.
TWT49U_FIXTURES = Path(__file__).parent / "fixtures" / "twt49u"


def _twt49u_fixture(name: str) -> dict:
    return json.loads((TWT49U_FIXTURES / name).read_text(encoding="utf-8"))


def test_twt49u_with_a_two_digit_roc_year_is_read():
    [row] = sources.parse_twse_action_history(
        _twt49u_fixture("twt49u_20040201_20040229.json"),
        start=date(2004, 2, 1),
        end=date(2004, 2, 29),
    )
    assert (row["symbol"], row["action_date"], row["kind"]) == (
        "2849",
        date(2004, 2, 11),
        "權",
    )
    assert row["row"]["股票名稱"] == "安泰銀"


def test_twt49u_with_a_three_digit_roc_year_is_read_as_before():
    payload = _twt49u_fixture("twt49u_20120501_20120531.json")
    rows = sources.parse_twse_action_history(
        payload, start=date(2012, 5, 1), end=date(2012, 5, 31)
    )
    published = [str(raw[0]).strip() for raw in payload["data"]]
    assert len(rows) == len(published)
    # Each row's date is the 7-digit reading used before #818.
    assert [row["action_date"] for row in rows] == [
        date(int(text[:3]) + 1911, int(text[4:6]), int(text[7:9])) for text in published
    ]
    assert rows[0]["symbol"] == "910069"
    assert rows[0]["action_date"] == date(2012, 5, 3)


def test_the_title_prefix_cuts_the_2004_mi_index_date():
    # MI_INDEX titles before ROC 100 keep three digits (093年…), so the
    # market summary prefix needs no change (#818).
    assert (
        sources._ROC_TITLE_PREFIX.sub("", "093年09月03日大盤統計資訊") == "大盤統計資訊"
    )
