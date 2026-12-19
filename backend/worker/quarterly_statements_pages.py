"""The new MOPS site's one-company statements of a quarter (Issue #1643, B).

``POST https://mops.twse.com.tw/mops/api/<page>`` with
``{"companyId","dataType":"2","year":<ROC>,"season","subsidiaryCompanyId":""}``
(``sources.MOPS_STATEMENT_PAGES``): ``t164sb03`` 資產負債表, ``t164sb04`` 綜合損益表,
``t164sb05`` 現金流量表 (#1643 提問 7839188952: 10 requests on 2026-12-18, every
compared value the research table's).  An answer is ``{"code":200,"result":{...}}``:
``reportType`` (合併／個別／個體), ``year``, ``season``, ``titles`` (the columns:
會計項目, then one per date, each ``金額`` and on two pages ``%``) and ``reportList``
(rows: the line's name indented with full-width spaces, then the cells).  A quarter
not filed yet is ``{"code":406,"message":"查無相符資料"}``.

This module reads one answer into the table's columns (thousand NTD, as filed):

- the balance sheet's quarter-end column (titled ``115年09月30日``);
- the income statement's and cash flow's year-to-date column (``115年01月01日至115年
  09月30日``; a first quarter's income statement may title it ``115年第1季``, a
  second quarter's ``115年上半年度``, an annual report ``114年度``);
- each column's line names in order (``BALANCE``, ``INCOME``, ``CASH_FLOW``): the
  first one with an amount wins, the formats name a line their own way (#1643 提問:
  資產總額／資產總計, 股本合計 or a holding's 股本…).  The parent's net income is
  the first ``母公司業主`` line of the profit's attribution (the comprehensive income's
  comes after it).
- an individual report (``reportType`` 個別／個體) has no parent line: the parent's
  is the total (the research table's ``FALLBACKS``).

An answer of another company, year or season, a missing column, or a cell that is
no number is ``PageError``: nothing of it is written.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from worker.quarterly_fundamentals import Quarter
from worker.sources import OfficialDataError

NO_DATA_CODE = 406
INDIVIDUAL = frozenset({"個別", "個體"})
BLANK = {"", "-", "--", "－"}

# column: line names in order; the first with an amount is read.
BALANCE: dict[str, tuple[str, ...]] = {
    "total_assets": ("資產總額", "資產總計"),
    "total_liabilities": ("負債總額", "負債總計"),
    "current_assets": ("流動資產合計",),
    "current_liabilities": ("流動負債合計",),
    "share_capital_total": ("股本合計", "股本"),
    "equity_parent": ("歸屬於母公司業主之權益合計", "歸屬於母公司業主之權益"),
    "equity_total": ("權益總額", "權益總計"),
}
INCOME: dict[str, tuple[str, ...]] = {
    "net_income_ytd": ("本期淨利（淨損）", "本期稅後淨利（淨損）"),
    "gross_profit_ytd": ("營業毛利（毛損）淨額", "營業毛利（毛損）"),
    "operating_income_ytd": ("營業利益（損失）", "營業利益"),
}
# The profit's attribution to the parent: 母公司業主（淨利／損）, a holding's
# 母公司業主（淨利／淨損）, a bank's bare 母公司業主 under 本期稅後淨利（淨損）歸屬於：;
# the annual report (Q4) writes the slash as ∕ (U+2215, decision 7860465794).
PARENT_PROFIT = re.compile(r"母公司業主(（淨利[／∕](淨)?損）)?")
CASH_FLOW: dict[str, tuple[str, ...]] = {
    "cfo_ytd": ("營業活動之淨現金流入（流出）",),
    "capex_ytd": ("取得不動產、廠房及設備", "取得不動產及設備"),
    "depreciation_ytd": ("折舊費用",),
    "amortisation_ytd": ("攤銷費用",),
}
REQUIRED = {
    "balance": ("total_assets", "equity_total"),
    "income": ("net_income_ytd",),
    "cash_flow": ("cfo_ytd",),
}
FALLBACK_TO = {
    "equity_parent": "equity_total",
    "net_income_parent_ytd": "net_income_ytd",
}


class PageError(OfficialDataError):
    """An answer that does not read; nothing of it is written."""


@dataclass
class Page:
    """One read answer: no data, or the columns and the report type."""

    no_data: bool
    report_type: str | None = None
    values: dict[str, float | None] = field(default_factory=dict)
    fallbacks: list[str] = field(default_factory=list)
    # The capture it was read from (set by the caller that stored it).
    raw_payload_id: int | None = None


def amount(value: Any) -> float | None:
    if value is None:
        return None
    text = str(value).strip().replace(",", "")
    if text in BLANK:
        return None
    try:
        return float(text)
    except ValueError:
        raise PageError(f"unreadable amount {value!r}") from None


def _date_title(quarter: Quarter, *, year_to_date: bool) -> str:
    roc = quarter.year - 1911
    end = quarter.period_end
    last = f"{roc}年{end.month:02d}月{end.day:02d}日"
    return f"{roc}年01月01日至{last}" if year_to_date else last


def _column(titles: Any, wanted: tuple[str, ...]) -> int:
    """The index in a row of the first amount under the first title of WANTED."""

    if not isinstance(titles, list) or not titles:
        raise PageError("no titles")
    starts: dict[str, int] = {}
    index = 1  # the line's name
    for title in titles[1:]:
        if not isinstance(title, dict):
            raise PageError("a title is not an object")
        starts.setdefault(str(title.get("main", "")).strip(), index)
        index += max(1, len(title.get("sub") or []))
    for name in wanted:
        if name in starts:
            return starts[name]
    raise PageError(f"no column {wanted[0]!r} (columns {sorted(starts)})")


def _lines(report: Any, column: int) -> list[tuple[str, float | None]]:
    if not isinstance(report, list):
        raise PageError("no reportList")
    lines = []
    for row in report:
        if not isinstance(row, list) or not row:
            raise PageError("a row is not a list")
        name = str(row[0]).strip("\u3000 ")
        cell = row[column] if column < len(row) else ""
        lines.append((name, amount(cell)))
    return lines


def _pick(
    lines: list[tuple[str, float | None]], names: tuple[str, ...]
) -> float | None:
    for wanted in names:
        for name, value in lines:
            if name == wanted and value is not None:
                return value
    return None


def read_page(payload: Any, page: str, quarter: Quarter, symbol: str) -> Page:
    """One answer of ``page`` (``balance``／``income``／``cash_flow``) for SYMBOL."""

    if not isinstance(payload, dict):
        raise PageError("the answer is not an object")
    code = payload.get("code")
    if code == NO_DATA_CODE:
        return Page(no_data=True)
    result = payload.get("result")
    if code != 200 or not isinstance(result, dict):
        raise PageError(f"code {code!r}: {payload.get('message')!r}")
    year, season = str(result.get("year", "")).strip(), str(result.get("season", ""))
    if (year, season.strip()) != (str(quarter.year - 1911), str(quarter.quarter)):
        raise PageError(f"{symbol}: the answer is of {year} season {season}")
    titles = result.get("titles")
    if page == "balance":
        column = _column(titles, (_date_title(quarter, year_to_date=False),))
    else:
        wanted = [_date_title(quarter, year_to_date=True)]
        if page == "income" and quarter.quarter == 1:
            wanted.append(f"{quarter.year - 1911}年第1季")
        if page == "income" and quarter.quarter == 2:
            # A half-year report may title its income statement's year-to-date
            # 「115年上半年度」 (6825, 7869 of 2026Q2, #1659; their cash flow is
            # titled by date); only the quarter's own year.
            wanted.append(f"{quarter.year - 1911}年上半年度")
        if quarter.quarter == 4:
            # The annual report titles its year 「114年度」 (2025Q4, #1643
            # decision 7860465794); only the quarter's own year.
            wanted.append(f"{quarter.year - 1911}年度")
        column = _column(titles, tuple(wanted))
    lines = _lines(result.get("reportList"), column)
    columns = {"balance": BALANCE, "income": INCOME, "cash_flow": CASH_FLOW}[page]
    values = {name: _pick(lines, names) for name, names in columns.items()}
    if page == "income":
        values["net_income_parent_ytd"] = next(
            (value for name, value in lines if PARENT_PROFIT.fullmatch(name)), None
        )
    missing = [name for name in REQUIRED[page] if values[name] is None]
    if missing:
        raise PageError(f"{symbol}: {page} has no {missing}")
    report_type = str(result.get("reportType") or "").strip() or None
    fallbacks = []
    if report_type in INDIVIDUAL:
        for column_name, whole in FALLBACK_TO.items():
            if column_name in values and values[column_name] is None:
                values[column_name] = values[whole]
                fallbacks.append(column_name)
    return Page(False, report_type, values, fallbacks)


def request_body(symbol: str, quarter: Quarter) -> dict[str, str]:
    return {
        "companyId": symbol,
        "dataType": "2",
        "year": str(quarter.year - 1911),
        "season": str(quarter.quarter),
        "subsidiaryCompanyId": "",
    }
