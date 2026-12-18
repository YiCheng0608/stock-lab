"""The new MOPS site's one-company statements (Issue #1643, B).

The answers are the ones #1643's question 7839188952 got on 2026-12-18
(``fixtures/quarterly_statements/mops``; the two cash flows are #1617's), and every
value asserted here is the research table's of that company and quarter.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from worker.quarterly_fundamentals import Quarter
from worker.quarterly_statements_pages import PageError, read_page, request_body

FIXTURES = (
    Path(__file__).resolve().parent / "fixtures" / "quarterly_statements" / "mops"
)
Q2, Q3 = Quarter(2026, 2), Quarter(2026, 3)


def load(name: str):
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def test_a_consolidated_balance_sheet_and_income_statement():
    sheet = read_page(load("sb03-1240-115q3"), "balance", Q3, "1240")
    income = read_page(load("sb04-1240-115q3"), "income", Q3, "1240")

    assert (sheet.no_data, sheet.report_type, sheet.fallbacks) == (False, "合併", [])
    assert sheet.values == {
        "total_assets": 2241513.0,
        "total_liabilities": 663701.0,
        "current_assets": 1208438.0,
        "current_liabilities": 611160.0,
        "share_capital_total": 464440.0,
        "equity_parent": 1516197.0,
        "equity_total": 1577812.0,
    }
    # The year-to-date column, not the quarter's.
    assert income.values == {
        "net_income_ytd": 169037.0,
        "gross_profit_ytd": 324631.0,
        "operating_income_ytd": 127449.0,
        "net_income_parent_ytd": 168680.0,
    }


def test_an_individual_report_falls_back_to_the_totals():
    sheet = read_page(load("sb03-1342-115q3"), "balance", Q3, "1342")
    income = read_page(load("sb04-1342-115q3"), "income", Q3, "1342")

    assert sheet.report_type == "個別"
    assert (sheet.values["equity_parent"], sheet.fallbacks) == (
        2429974.0,
        ["equity_parent"],
    )
    assert (income.values["net_income_parent_ytd"], income.fallbacks) == (
        443777.0,
        ["net_income_parent_ytd"],
    )


def test_a_holding_and_a_bank_name_their_lines_their_own_way():
    sheet = read_page(load("sb03-2881-115q2"), "balance", Q2, "2881")
    income = read_page(load("sb04-2881-115q2"), "income", Q2, "2881")
    bank = read_page(load("sb04-2801-115q2"), "income", Q2, "2801")

    # 資產總計, a holding's 股本 and its second 歸屬於母公司業主之權益.
    assert sheet.values == {
        "total_assets": 13765402889.0,
        "total_liabilities": 12481299141.0,
        "current_assets": None,
        "current_liabilities": None,
        "share_capital_total": 156073549.0,
        "equity_parent": 1267649785.0,
        "equity_total": 1284103748.0,
    }
    assert (
        income.values["net_income_ytd"],
        income.values["net_income_parent_ytd"],
    ) == (
        97780594.0,
        97391130.0,
    )
    # The profit's 母公司業主, not the comprehensive income's after it.
    assert (bank.values["net_income_ytd"], bank.values["net_income_parent_ytd"]) == (
        11314353.0,
        11314353.0,
    )


def test_the_cash_flow_items():
    cement = read_page(load("sb05-1240-115q3"), "cash_flow", Q3, "1240")
    holding = read_page(load("sb05-2881-115q3"), "cash_flow", Q3, "2881")

    assert cement.values == {
        "cfo_ytd": 80968.0,
        "capex_ytd": -14934.0,
        "depreciation_ytd": 41637.0,
        "amortisation_ytd": 184.0,
    }
    # A financial company's 取得不動產及設備.
    assert holding.values["capex_ytd"] == -4966321.0


def test_a_quarter_not_filed_is_no_data():
    page = read_page(load("sb03-2330-115q4"), "balance", Quarter(2026, 4), "2330")

    assert page.no_data and page.values == {}


def test_answers_that_do_not_read():
    answer = load("sb03-1240-115q3")
    with pytest.raises(PageError, match="season"):
        read_page(answer, "balance", Q2, "1240")
    broken = copy.deepcopy(answer)
    broken["result"]["titles"][1]["main"] = "115年06月30日"
    with pytest.raises(PageError, match="no column"):
        read_page(broken, "balance", Q3, "1240")
    broken = copy.deepcopy(answer)
    for row in broken["result"]["reportList"]:
        if row[0].strip("\u3000") == "資產總額":
            row[1] = "n/a"
    with pytest.raises(PageError, match="unreadable"):
        read_page(broken, "balance", Q3, "1240")
    with pytest.raises(PageError, match="code 500"):
        read_page({"code": 500, "message": "error"}, "balance", Q3, "1240")


def test_the_request_body():
    assert request_body("1240", Q3) == {
        "companyId": "1240",
        "dataType": "2",
        "year": "115",
        "season": "3",
        "subsidiaryCompanyId": "",
    }
