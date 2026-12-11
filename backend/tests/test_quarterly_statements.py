"""Quarterly balance sheet and cash flow items from the MOPS XBRL archives (#1083).

The two archive fixtures are the members ``test_quarterly_xbrl`` uses: 3671's
consolidated 2014Q2 instance (``.xml``, the 2013–2017 element names) and 4205's
individual 2024Q3 instance (inline ``.html``, the 2018 names).  The t163sb05 fixture is
the listed 2014Q2 page #1078 fetched (2026-11-27 08:11 Taipei), each table cut to its
header and first two companies, line endings LF and trailing blanks removed.  Other
instances and pages are written here.
"""

from __future__ import annotations

import hashlib
import io
import json
import socket
import zipfile
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import (
    FundamentalSnapshot,
    IngestionRun,
    Instrument,
    MarketBar,
    QuarterlyStatement,
    RawPayload,
)
from worker import foreign_issuers as fi
from worker import quarterly_fundamentals as qf
from worker import quarterly_statements as qs
from worker import quarterly_xbrl as qx
from worker import sources
from worker.quarterly_fundamentals import Quarter
from worker.sources import OfficialDataError

FIXTURES = Path(__file__).resolve().parent / "fixtures"
XML_MEMBER = FIXTURES / "mops_tifrs" / "tifrs-fr1-m2-ci-cr-3671-2014Q2.xml"
HTML_MEMBER = FIXTURES / "mops_tifrs" / "tifrs-fr1-m1-ci-ir-4205-2024Q3.html"
PAGE = FIXTURES / "mops_t163sb05" / "t163sb05_sii_103_02.html"
Q = Quarter(2014, 2)
NOW = datetime(2026, 11, 27, 3, 0)  # 11:00 Taipei
FETCHED = "2026-11-16T03:00:00+00:00"
# #1140's balance sheet items: those a bank, a holding or an insurer has no line for.
DEBT_FIELDS = [
    "st_inv_fvtpl",
    "st_inv_fvoci",
    "st_inv_amortised",
    "st_inv_afs",
    "st_inv_htm",
    "st_inv_no_active_market",
    "st_inv_at_cost",
    "other_current_financial_assets",
    "short_term_borrowings",
    "short_term_bills_payable",
    "long_term_current_portion",
    "bonds_payable_noncurrent",
    "long_term_borrowings",
    "lease_liabilities_current",
    "lease_liabilities_noncurrent",
]
# #1257's lines: by function (none for a bank, holding, insurer or securities firm),
# the total (none for a securities firm), depreciation and amortisation (every format).
BY_FUNCTION = [
    "rd_expense_ytd",
    "selling_expense_ytd",
    "admin_expense_ytd",
    "ecl_operating_ytd",
]
EXPENSE_FIELDS = [
    *BY_FUNCTION,
    "operating_expense_ytd",
    "depreciation_ytd",
    "amortisation_ytd",
]
# #1381's working capital lines: none for a bank, a holding or an insurer.
WORKING_CAPITAL = [
    "current_tax_liabilities",
    "accounts_payable",
    "notes_payable",
    "notes_receivable",
]
# #1456's customer advances: none for a bank or a holding.
CUSTOMER_ADVANCES = [
    "contract_liabilities_current",
    "contract_liabilities_noncurrent",
    "advance_receipts",
]
# #1463's real estate totals: every format.
REAL_ESTATE = ["ppe", "investment_property"]
ECL = "ImpairmentLossImpairmentGainAndReversalOfImpairmentLossDeterminedInAccordanceWithIFRS9"

NS = {
    "ifrs": "http://xbrl.iasb.org/taxonomy/2010-04-30/ifrs",
    "ifrs-full": "http://xbrl.ifrs.org/taxonomy/2017-03-09/ifrs-full",
    "tifrs-bsci-ci": "http://www.xbrl.org/tifrs/bsci/ci/2014-03-31",
    "tifrs-SCF": "http://www.xbrl.org/tifrs/scf/2014-03-31",
    "tifrs-bsci-basi": "http://www.xbrl.org/tifrs/bsci/basi/2014-03-31",
    "tifrs-notes": "http://www.xbrl.org/tifrs/notes/2014-03-31",
    "tifrs-bsci-bd": "http://www.xbrl.org/tifrs/bsci/bd/2014-03-31",
    "tifrs-bsci-ins": "http://www.xbrl.org/tifrs/bsci/ins/2014-03-31",
    "tifrs-bsci-mim": "http://www.xbrl.org/tifrs/bsci/mim/2014-03-31",
}


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch, frozen_utcnow):
    def forbidden(*args, **kwargs):
        raise AssertionError("network forbidden in statement tests")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    frozen_utcnow.at = NOW
    return frozen_utcnow


# --- instances, archives and pages -----------------------------------------------------


def _context(context_id: str, period: str, dimension: bool = False) -> str:
    segment = (
        '<segment><xbrldi:explicitMember dimension="d">m</xbrldi:explicitMember></segment>'
        if dimension
        else ""
    )
    return (
        f'<context id="{context_id}"><entity><identifier scheme="s">1</identifier>'
        f"{segment}</entity><period>{period}</period></context>"
    )


def statement_xml(
    facts: list[tuple[str, str, str]], quarter: Quarter = Q, *, prolog: str = ""
) -> bytes:
    """A small XML instance; FACTS are (prefix:name, context, text).

    Contexts: ``I`` the quarter-end instant, ``Y`` the year to date, ``P`` the year
    before's end, ``ID`` the quarter end with a dimension.
    """

    end = quarter.period_end.isoformat()
    contexts = (
        _context("I", f"<instant>{end}</instant>")
        + _context(
            "Y", f"<startDate>{quarter.year}-01-01</startDate><endDate>{end}</endDate>"
        )
        + _context("P", f"<instant>{quarter.year - 1}-12-31</instant>")
        + _context("ID", f"<instant>{end}</instant>", dimension=True)
    )
    namespaces = "".join(f' xmlns:{prefix}="{uri}"' for prefix, uri in NS.items())
    body = "".join(
        f'<{name} contextRef="{context}" decimals="-3" unitRef="TWD">{text}</{name}>'
        for name, context, text in facts
    )
    return (
        f'<?xml version="1.0" encoding="UTF-8"?>{prolog}'
        '<xbrl xmlns="http://www.xbrl.org/2003/instance"'
        f' xmlns:xbrldi="http://xbrl.org/2006/xbrldi"{namespaces}>'
        f"{contexts}{body}</xbrl>"
    ).encode("utf-8")


def statement_inline(facts: list[tuple[str, str, str]], quarter: Quarter = Q) -> bytes:
    """A small inline instance; FACTS are (name, context, attributes and text as ``a|t``)."""

    end = quarter.period_end.isoformat()

    def context(context_id: str, period: str) -> str:
        return (
            f'<xbrli:context id="{context_id}"><xbrli:entity><xbrli:identifier'
            f' scheme="s">1</xbrli:identifier></xbrli:entity><xbrli:period>{period}'
            "</xbrli:period></xbrli:context>"
        )

    contexts = context("I", f"<xbrli:instant>{end}</xbrli:instant>") + context(
        "Y",
        f"<xbrli:startDate>{quarter.year}-01-01</xbrli:startDate>"
        f"<xbrli:endDate>{end}</xbrli:endDate>",
    )
    body = ""
    for name, context_id, spec in facts:
        attributes, text = spec.split("|", 1)
        body += (
            f'<ix:nonFraction name="{name}" contextRef="{context_id}" unitRef="TWD"'
            f' decimals="-3" {attributes}>{text}</ix:nonFraction>'
        )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<html xmlns="http://www.w3.org/1999/xhtml"'
        ' xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"'
        ' xmlns:xbrli="http://www.xbrl.org/2003/instance"'
        ' xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">'
        f"<body>{contexts}{body}</body></html>"
    ).encode("utf-8")


def company(
    symbol: str,
    *,
    eps: str = "1.00",
    assets: str = "10000000",
    equity: str = "6000000",
    gross: str = "1000000",
    operating: str = "500000",
    industry: str = "ci",
    kind: str = "cr",
    quarter: Quarter = Q,
    extra: tuple[tuple[str, str, str], ...] = (),
) -> tuple[str, bytes]:
    """One member with the core items and EXTRA (NTD; the pages are in thousands)."""

    facts = [
        ("ifrs:Assets", "I", assets),
        ("ifrs:Liabilities", "I", str(int(assets) - int(equity))),
        ("ifrs:Equity", "I", equity),
        ("ifrs:EquityAttributableToOwnersOfParent", "I", equity),
        ("ifrs:CurrentAssets", "I", "4000000"),
        ("ifrs:CurrentLiabilities", "I", "2000000"),
        ("ifrs:CashAndCashEquivalents", "I", "1500000"),
        ("tifrs-bsci-ci:OrdinaryShare", "I", "3000000"),
        ("tifrs-bsci-ci:CapitalStock", "I", "3100000"),
        ("ifrs:CashFlowsFromUsedInOperatingActivities", "Y", "800000"),
        ("tifrs-SCF:AcquisitionOfPropertyPlantAndEquipment", "Y", "-200000"),
        ("tifrs-bsci-ci:GrossProfitLossFromOperationsNet", "Y", gross),
        ("tifrs-bsci-ci:NetOperatingIncomeLoss", "Y", operating),
        ("ifrs:BasicEarningsLossPerShare", "Y", eps),
        *extra,
    ]
    name = f"tifrs-fr1-m1-{industry}-{kind}-{symbol}-{quarter.label}.xml"
    return name, statement_xml(facts, quarter)


def archive(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as handle:
        for name, data in members.items():
            handle.writestr(name, data)
    return buffer.getvalue()


def page_html(rows: dict[str, tuple[str, str]], quarter: Quarter = Q) -> str:
    """A t163sb05 page of QUARTER's check market; ROWS are (資產總計, 權益總計) in thousands."""

    market = qs.check_market(quarter)
    title = {"sii": "上市", "otc": "上櫃"}[market]
    season = {1: "第一季", 2: "第二季", 3: "第三季", 4: "第四季"}[quarter.quarter]
    cells = "".join(
        f"<tr class='even'><td>{symbol}</td><td>公司{symbol}</td><td>{assets}</td>"
        f"<td>{equity}</td></tr>"
        for symbol, (assets, equity) in rows.items()
    )
    return (
        f"<html><body><h2>{title}公司{season}資料</h2>"
        "<table class='hasBorder'><tr class='tblHead'><th>公司<br>代號</th>"
        "<th>公司名稱</th><th>資產總計</th><th>權益總計</th></tr>"
        f"{cells}</table></body></html>"
    )


def store(
    directory: Path, quarter: Quarter, data: bytes, page: str | None = None
) -> None:
    """The archive and its manifest entry, and the quarter's t163sb05 page."""

    directory.mkdir(parents=True, exist_ok=True)
    (directory / qx.archive_name(quarter)).write_bytes(data)
    manifest = qx.read_manifest(directory)
    manifest["quarters"][quarter.label] = {
        "url": qx.archive_url(quarter),
        "status": 200,
        "bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "members": len(zipfile.ZipFile(io.BytesIO(data)).infolist()),
        "fetched_at": FETCHED,
    }
    qx._write_manifest(directory, manifest)
    if page is None:
        return
    (directory / qs.CHECK_DIR).mkdir(exist_ok=True)
    encoded = page.encode("utf-8")
    path = directory / qs.CHECK_DIR / qs.check_page_name(quarter)
    path.write_bytes(encoded)
    pages = qs.read_check_manifest(directory)
    pages["quarters"][quarter.label] = {
        "file": path.name,
        "sha256": hashlib.sha256(encoded).hexdigest(),
        "fetched_at": FETCHED,
    }
    qs._write_check_manifest(directory, pages)


# --- parsing ----------------------------------------------------------------------------


def test_the_xml_fixture_reads_the_2013_names_in_thousands():
    data = XML_MEMBER.read_bytes()
    statement = qs.parse_statement(data, Q, industry="ci", kind="cr")
    thousands = {name: statement.thousands(name) for name in qs.FIELDS}
    assert thousands == {
        "total_assets": 23270.0,
        "total_liabilities": 130.0,
        "equity_parent": 23140.0,
        "equity_total": 23140.0,
        "current_assets": 16459.0,
        "current_liabilities": 130.0,
        "cash": 16168.0,
        "receivables": 0.0,
        "inventories": None,  # 3671 has no inventory line
        "share_capital_common": 135000.0,
        "share_capital_total": 135000.0,
        "cfo_ytd": -3364.0,
        "capex_ytd": None,  # nor a purchase of equipment
        "gross_profit_ytd": -1432.0,
        "operating_income_ytd": -10389.0,
        # #1140: 3671 has no investment, debt or lease line; its net income is all
        # the parent's.
        **{name: None for name in DEBT_FIELDS},
        "net_income_ytd": -8572.0,
        "net_income_parent_ytd": -8572.0,
        # #1257: 2013–2017's names (tifrs-bsci-ci, ifrs, tifrs-SCF); 3671 has no
        # selling line, and IAS 39 no impairment line.  668 + 2,403 = 3,071.
        "rd_expense_ytd": 668.0,
        "selling_expense_ytd": None,
        "admin_expense_ytd": 2403.0,
        "ecl_operating_ytd": None,
        "operating_expense_ytd": 3071.0,
        "depreciation_ytd": 83.0,
        "amortisation_ytd": 1341.0,
        # #1381: 3671 files none of the four lines: NULL, not 0.
        **{name: None for name in WORKING_CAPITAL},
        # #1456: nor an advance receipt (only the advances for share capital's
        # equivalent shares, 0, not read).
        **{name: None for name in CUSTOMER_ADVANCES},
        # #1463: 3671's equipment (``ifrs``), no investment property.
        "ppe": 378.0,
        "investment_property": None,
    }
    assert statement.elements["equity_parent"] == [
        "EquityAttributableToOwnersOfParent",
        "AsOf20140630",
    ]
    assert statement.elements["gross_profit_ytd"] == [
        "GrossProfitLossFromOperationsNet",
        "From20140101To20140630",
    ]
    assert statement.elements["net_income_parent_ytd"] == [
        "ProfitLossAttributableToOwnersOfParent",
        "From20140101To20140630",
    ]
    assert statement.elements["rd_expense_ytd"] == [
        "ResearchAndDevelopmentExpenses",
        "From20140101To20140630",
    ]
    assert statement.elements["depreciation_ytd"][0] == "DepreciationExpense"
    assert statement.elements["amortisation_ytd"][0] == "AmortizationExpense"
    assert statement.not_applicable == []
    assert statement.eps == qx.parse_eps(data, Q)[0]


def test_the_inline_fixture_reads_the_2018_names_and_an_individual_equity():
    quarter = Quarter(2024, 3)
    statement = qs.parse_statement(
        HTML_MEMBER.read_bytes(), quarter, industry="ci", kind="ir"
    )
    assert statement.thousands("total_assets") == 2326001.0
    assert statement.thousands("total_liabilities") == 348368.0
    # An individual report has no EquityAttributableToOwnersOfParent: its Equity.
    assert statement.thousands("equity_parent") == 1977633.0
    assert statement.elements["equity_parent"] == ["Equity", "AsOf20240930"]
    assert statement.thousands("equity_total") == 1977633.0
    assert statement.thousands("inventories") == 48538.0
    assert statement.thousands("receivables") == 151635.0
    assert statement.thousands("share_capital_common") == 887720.0
    assert statement.thousands("share_capital_total") == 887720.0
    assert statement.elements["share_capital_total"][0] == "IssuedCapital"
    assert statement.thousands("cfo_ytd") == 245144.0
    # sign="-": an outflow, stored as filed.
    assert statement.thousands("capex_ytd") == -72968.0
    assert statement.thousands("gross_profit_ytd") == 570382.0
    assert statement.elements["gross_profit_ytd"][0] == "GrossProfit"
    assert statement.thousands("operating_income_ytd") == 332931.0
    assert statement.elements["operating_income_ytd"][0] == (
        "ProfitLossFromOperatingActivities"
    )
    # #1140: the 2018 FVTPL name, and an individual report's parent net income is
    # its ProfitLoss (the year to date, not the quarter's 102,381).
    assert statement.thousands("st_inv_fvtpl") == 208847.0
    assert statement.elements["st_inv_fvtpl"] == [
        "CurrentFinancialAssetsAtFairValueThroughProfitOrLoss",
        "AsOf20240930",
    ]
    assert statement.thousands("net_income_ytd") == 274267.0
    assert statement.thousands("net_income_parent_ytd") == 274267.0
    assert statement.elements["net_income_parent_ytd"] == [
        "ProfitLoss",
        "From20240101To20240930",
    ]
    assert statement.values["short_term_borrowings"] is None
    # #1257: the 2018 names (ifrs-full), the year to date; an impairment filed as 0
    # is 0, not missing.  182,928 + 52,491 + 2,032 + 0 = 237,451.
    assert {name: statement.thousands(name) for name in EXPENSE_FIELDS} == {
        "rd_expense_ytd": 2032.0,
        "selling_expense_ytd": 182928.0,
        "admin_expense_ytd": 52491.0,
        "ecl_operating_ytd": 0.0,
        "operating_expense_ytd": 237451.0,
        "depreciation_ytd": 20085.0,
        "amortisation_ytd": 1042.0,
    }
    assert statement.elements["ecl_operating_ytd"] == [ECL, "From20240101To20240930"]
    assert statement.elements["depreciation_ytd"][0] == (
        "AdjustmentsForDepreciationExpense"
    )
    # #1381: the quarter end's four lines (not 2023's columns), the ifrs-full payables.
    assert {name: statement.thousands(name) for name in WORKING_CAPITAL} == {
        "current_tax_liabilities": 24768.0,
        "accounts_payable": 42455.0,
        "notes_payable": 96378.0,
        "notes_receivable": 32220.0,
    }
    assert statement.elements["accounts_payable"] == [
        "TradeAndOtherCurrentPayablesToTradeSuppliers",
        "AsOf20240930",
    ]
    # #1456: 4205 files no contract liability: NULL.
    for name in CUSTOMER_ADVANCES:
        assert statement.values[name] is None and name not in statement.elements
    # #1463: the quarter end's PPE (``ifrs-full``; not 2023's 913,957 nor 756,041), no
    # investment property.
    assert statement.thousands("ppe") == 985226.0
    assert statement.elements["ppe"] == ["PropertyPlantAndEquipment", "AsOf20240930"]
    assert statement.values["investment_property"] is None


def test_a_consolidated_report_without_the_parent_line_stays_empty():
    data = statement_xml([("ifrs:Equity", "I", "100000")])
    assert (
        qs.parse_statement(data, Q, industry="ci", kind="cr").values["equity_parent"]
        is None
    )
    for kind in ("ir", "er"):
        statement = qs.parse_statement(data, Q, industry="ci", kind=kind)
        assert statement.thousands("equity_parent") == 100.0


@pytest.mark.parametrize(
    "names",
    [
        (
            "tifrs-bsci-ci:CapitalStock",
            "tifrs-SCF:AcquisitionOfPropertyPlantAndEquipment",
            "tifrs-bsci-ci:GrossProfitLossFromOperationsNet",
            "tifrs-bsci-ci:NetOperatingIncomeLoss",
        ),
        (
            "ifrs-full:IssuedCapital",
            "ifrs-full:PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities",
            "ifrs-full:GrossProfit",
            "ifrs-full:ProfitLossFromOperatingActivities",
        ),
    ],
    ids=["2013-2017", "2018"],
)
def test_both_sets_of_element_names_are_read(names):
    capital, capex, gross, operating = names
    data = statement_xml(
        [
            (capital, "I", "5000000"),
            (capex, "Y", "-7000"),
            (gross, "Y", "9000"),
            (operating, "Y", "-3000"),
        ]
    )
    statement = qs.parse_statement(data, Q, industry="ci", kind="cr")
    assert statement.thousands("share_capital_total") == 5000.0
    assert statement.thousands("capex_ytd") == -7.0
    assert statement.thousands("gross_profit_ytd") == 9.0
    assert statement.thousands("operating_income_ytd") == -3.0


def test_the_gross_profit_is_the_net_one_not_the_one_before_unrealized():
    data = statement_xml(
        [
            ("tifrs-bsci-ci:GrossProfitLossFromOperations", "Y", "9000"),
            ("tifrs-bsci-ci:GrossProfitLossFromOperationsNet", "Y", "8000"),
        ]
    )
    assert (
        qs.parse_statement(data, Q, industry="ci", kind="cr").thousands(
            "gross_profit_ytd"
        )
        == 8.0
    )


@pytest.mark.parametrize(
    "spec, expected",
    [
        ('format="ixt:numdotdecimal" scale="3"|1,234', 1234.0),
        ('format="ixt:num-dot-decimal" scale="3" sign="-"|72,968', -72968.0),
        ('format="ixt:numdotdecimal" scale="6"|2', 2000.0),
        ('format="ixt:numdotdecimal" scale="0"|1500', 1.5),
        ('format="ixt:fixed-zero" scale="3"|-', 0.0),
        ('format="ixt:zerodash" scale="3"|-', 0.0),
        ('xsi:nil="true"|', None),
    ],
)
def test_inline_scale_sign_format_and_nil(spec, expected):
    data = statement_inline([("ifrs-full:Assets", "I", spec)])
    statement = qs.parse_statement(data, Q, industry="ci", kind="cr")
    assert statement.thousands("total_assets") == expected


def test_an_unknown_inline_format_is_a_member_error():
    data = statement_inline([("ifrs-full:Assets", "I", 'format="ixt:numwordsen"|one')])
    with pytest.raises(qx.MemberError, match="unknown inline XBRL format"):
        qs.parse_statement(data, Q, industry="ci", kind="cr")


def test_only_the_quarter_end_and_year_to_date_contexts_without_dimensions_count():
    data = statement_xml(
        [
            ("ifrs:Assets", "P", "1000"),
            ("ifrs:Assets", "ID", "2000"),
            ("ifrs:CashFlowsFromUsedInOperatingActivities", "I", "3000"),
            ("ifrs:Liabilities", "I", "4000"),
        ]
    )
    statement = qs.parse_statement(data, Q, industry="ci", kind="cr")
    assert statement.values["total_assets"] is None
    assert statement.values["cfo_ytd"] is None
    assert statement.thousands("total_liabilities") == 4.0


def test_a_fact_in_the_context_its_field_does_not_read_is_not_parsed():
    """2013Q1 1213: a cash policy note tagged as a year-to-date CashAndCashEquivalents."""

    note = "1.本集團合併現金流量表中，現金及約當現金包括庫存現金、銀行存款。"
    data = statement_xml(
        [
            ("ifrs:CashAndCashEquivalents", "I", "1500000"),
            ("ifrs:CashAndCashEquivalents", "Y", note),
            ("ifrs:CashFlowsFromUsedInOperatingActivities", "I", note),
            ("ifrs:CashFlowsFromUsedInOperatingActivities", "Y", "800000"),
        ]
    )
    statement = qs.parse_statement(data, Q, industry="ci", kind="cr")
    assert statement.thousands("cash") == 1500.0
    assert statement.thousands("cfo_ytd") == 800.0
    # In the context its field reads, text is still refused.
    bad = statement_xml([("ifrs:CashAndCashEquivalents", "I", note)])
    with pytest.raises(qs.MemberError, match="is not a number"):
        qs.parse_statement(bad, Q, industry="ci", kind="cr")


def test_facts_of_one_element_and_context_must_agree():
    same = statement_xml([("ifrs:Assets", "I", "1000"), ("ifrs:Assets", "I", "1000")])
    assert (
        qs.parse_statement(same, Q, industry="ci", kind="cr").thousands("total_assets")
        == 1.0
    )
    different = statement_xml(
        [("ifrs:Assets", "I", "1000"), ("ifrs:Assets", "I", "2000")]
    )
    with pytest.raises(qx.MemberError, match="Assets instant facts disagree"):
        qs.parse_statement(different, Q, industry="ci", kind="cr")


def test_a_note_taxonomy_fact_is_not_read():
    # A holding's OrdinaryShare is in tifrs-notes; its statement line is CommonStock.
    data = statement_xml(
        [
            ("tifrs-notes:OrdinaryShare", "I", "9000"),
            ("ifrs:CommonStock", "I", "8000"),
        ]
    )
    statement = qs.parse_statement(data, Q, industry="fh", kind="cr")
    assert statement.thousands("share_capital_common") == 8.0
    assert statement.elements["share_capital_common"][0] == "CommonStock"
    inline = statement_inline(
        [("tifrs-notes:OrdinaryShare", "I", 'format="ixt:numdotdecimal" scale="3"|9')]
    )
    assert (
        qs.parse_statement(inline, Q, industry="fh", kind="cr").values[
            "share_capital_common"
        ]
        is None
    )


@pytest.mark.parametrize(
    "industry, not_applicable",
    [
        ("ci", []),
        ("mim", []),
        (
            "basi",
            [
                *sorted(
                    [
                        "current_assets",
                        "current_liabilities",
                        "gross_profit_ytd",
                        "inventories",
                        "operating_income_ytd",
                        "receivables",
                        *DEBT_FIELDS,
                        *BY_FUNCTION,
                        *WORKING_CAPITAL,
                        *CUSTOMER_ADVANCES,
                    ]
                )
            ],
        ),
        (
            "fh",
            [
                *sorted(
                    [
                        "current_assets",
                        "current_liabilities",
                        "gross_profit_ytd",
                        "inventories",
                        "operating_income_ytd",
                        "receivables",
                        *DEBT_FIELDS,
                        *BY_FUNCTION,
                        *WORKING_CAPITAL,
                        *CUSTOMER_ADVANCES,
                    ]
                )
            ],
        ),
        (
            "ins",
            [
                *sorted(
                    [
                        "current_assets",
                        "current_liabilities",
                        "gross_profit_ytd",
                        "inventories",
                        "receivables",
                        *DEBT_FIELDS,
                        *BY_FUNCTION,
                        *WORKING_CAPITAL,
                    ]
                )
            ],
        ),
        (
            "bd",
            sorted(
                [
                    "gross_profit_ytd",
                    "inventories",
                    "operating_expense_ytd",
                    *BY_FUNCTION,
                ]
            ),
        ),
    ],
)
def test_a_financial_format_marks_its_missing_lines_not_applicable(
    industry, not_applicable
):
    name, data = company("2801", industry=industry)
    statement = qs.parse_statement(data, Q, industry=industry, kind="cr")
    assert statement.not_applicable == not_applicable
    for item in not_applicable:
        assert statement.values[item] is None and item not in statement.elements
    # The lines every format has are read.
    for item in ("total_assets", "equity_total", "cash", "cfo_ytd", "capex_ytd"):
        assert statement.values[item] is not None


@pytest.mark.parametrize(
    "prolog",
    [
        '<!DOCTYPE xbrl [<!ENTITY e "x">]>',
        '<!DOCTYPE xbrl SYSTEM "http://example.test/x.dtd">',
    ],
)
def test_a_doctype_or_entity_is_refused_before_parsing(prolog):
    data = statement_xml([("ifrs:Assets", "I", "1000")], prolog=prolog)
    with pytest.raises(qx.MemberError, match="DOCTYPE or an entity"):
        qs.parse_statement(data, Q, industry="ci", kind="cr")


def test_a_member_without_the_quarter_contexts_is_empty():
    # A non-calendar fiscal year (2014Q2's 5279) has no context ending at the quarter.
    statement = qs.parse_statement(
        statement_xml([("ifrs:Assets", "P", "1000")]), Q, industry="ci", kind="cr"
    )
    assert statement.empty and statement.eps is None


# --- the t163sb05 page ---------------------------------------------------------------------


def test_the_page_fixture_reads_each_format_s_total_assets_and_equity():
    page = qs.parse_check_page(PAGE.read_text(encoding="utf-8"), "sii", Q)
    assert len(page) == 12
    # As the page prints them (thousand NTD): a bank, a general and an "other" company
    # (#1078's own parse of the whole page, out/sb05.json, has the same).
    assert page["2801"] == {
        "total_assets": Decimal("1757826621"),
        "equity_total": Decimal("113763952"),
    }
    assert page["1101"] == {
        "total_assets": Decimal("280613572"),
        "equity_total": Decimal("147496365"),
    }
    assert page["1409"] == {
        "total_assets": Decimal("129273190"),
        "equity_total": Decimal("34313889"),
    }


@pytest.mark.parametrize(
    "change, message",
    [
        (("上市公司第二季資料", "上櫃公司第二季資料"), "another market"),
        (("上市公司第二季資料", "上市公司第三季資料"), "another quarter"),
        (("<table class='hasBorder'", "<table class='other'"), "no report table"),
        (("資產總額", "資產"), "no single total_assets column"),
    ],
)
def test_a_page_that_cannot_be_trusted_is_refused(change, message):
    html = PAGE.read_text(encoding="utf-8").replace(*change)
    with pytest.raises(OfficialDataError, match=message):
        qs.parse_check_page(html, "sii", Q)


def test_a_block_page_is_refused():
    with pytest.raises(OfficialDataError, match="refused"):
        qs.parse_check_page("<html>查詢過於頻繁</html>", "sii", Q)


def test_the_check_market_alternates():
    markets = [qs.check_market(q) for q in qx.quarters_between(Q, Quarter(2015, 1))]
    assert markets == ["sii", "otc", "sii", "otc"]


# --- fetching the pages ------------------------------------------------------------------


def _clock():
    state = {"now": 0.0, "slept": []}

    def clock():
        return state["now"]

    def sleep(seconds):
        state["slept"].append(seconds)
        state["now"] += seconds

    return state, clock, sleep


def test_fetch_stores_one_page_a_quarter_and_keeps_it_on_a_rerun(tmp_path):
    asked = []

    def fetcher(url, form):
        asked.append((url, form["TYPEK"], form["year"], form["season"]))
        quarter = Quarter(int(form["year"]) + 1911, int(form["season"]))
        return page_html({"1101": ("100", "50")}, quarter)

    state, clock, sleep = _clock()
    noon = lambda: datetime(2026, 11, 27, 4, 0, tzinfo=timezone.utc)  # noqa: E731
    result = qs.fetch_check_pages(
        tmp_path,
        Q,
        Quarter(2014, 3),
        fetcher=fetcher,
        sleep=sleep,
        clock=clock,
        now=noon,
    )
    assert result["status"] == "success" and result["requests"] == 2
    assert asked == [
        (qs.CHECK_ENDPOINT, "sii", "103", "02"),
        (qs.CHECK_ENDPOINT, "otc", "103", "03"),
    ]
    assert state["slept"] == [qx.REQUEST_INTERVAL_SECONDS]
    entry = qs.read_check_manifest(tmp_path)["quarters"]["2014Q2"]
    assert entry["file"] == "2014Q2-sii.html" and entry["companies"] == 1
    again = qs.fetch_check_pages(
        tmp_path,
        Q,
        Quarter(2014, 3),
        fetcher=fetcher,
        sleep=sleep,
        clock=clock,
        now=noon,
    )
    assert again["kept"] == ["2014Q2", "2014Q3"] and again["requests"] == 0
    assert len(asked) == 2


def test_fetch_sends_nothing_in_quiet_hours(tmp_path):
    def fetcher(url, form):
        raise AssertionError("no request in quiet hours")

    state, clock, sleep = _clock()

    def evening():
        return datetime(2026, 11, 27, 13, 0, tzinfo=timezone.utc)  # 21:00 Taipei

    result = qs.fetch_check_pages(
        tmp_path, Q, Q, fetcher=fetcher, sleep=sleep, clock=clock, now=evening
    )
    assert result["status"] == "partial" and "quiet hours" in result["stopped"]
    assert result["requests"] == 0


def test_fetch_counts_a_bad_page_and_stops_after_three(tmp_path):
    state, clock, sleep = _clock()
    noon = lambda: datetime(2026, 11, 27, 4, 0, tzinfo=timezone.utc)  # noqa: E731
    result = qs.fetch_check_pages(
        tmp_path,
        Q,
        Quarter(2015, 2),
        fetcher=lambda url, form: "<html>查詢過於頻繁</html>",
        sleep=sleep,
        clock=clock,
        now=noon,
    )
    assert result["status"] == "failed" and result["requests"] == 3
    assert sorted(result["failed"]) == ["2014Q2", "2014Q3", "2014Q4"]
    assert not list((tmp_path / qs.CHECK_DIR).glob("*.html"))


# --- apply --------------------------------------------------------------------------------


@pytest.fixture
def factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'statements.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    made = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    yield made
    engine.dispose()


def add_instrument(db, symbol, *, exchange="TWSE", status="delisted", bars=(10,)):
    """An instrument with bars BARS days after the 2014Q2 quarter end."""

    item = Instrument(
        market="TW",
        exchange=exchange,
        symbol=symbol,
        name=symbol,
        instrument_type="stock",
        status=status,
    )
    db.add(item)
    db.flush()
    for offset in bars:
        db.add(
            MarketBar(
                instrument_id=item.id,
                trading_date=Q.period_end + timedelta(days=offset),
                open=10,
                high=10,
                low=10,
                close=10,
                adj_close=10,
                volume=1000,
            )
        )
    db.flush()
    return item


def add_t163sb04(
    db, item, eps, gross="1,000", operating="500", quarter=Q, columns=None
):
    """A t163sb04 row; COLUMNS adds page columns (#1140's net income)."""

    db.add(
        FundamentalSnapshot(
            instrument_id=item.id,
            period_end=quarter.period_end,
            fiscal_period=f"Q{quarter.quarter}",
            announcement_date=date(2014, 8, 14),
            eps=eps,
            data_json={
                "report_format": "general",
                "營業毛利（毛損）淨額": gross,
                "營業利益（損失）": operating,
                **(columns or {}),
            },
            source=qx.T163SB04_SOURCE,
            data_as_of=quarter.period_end.isoformat(),
        )
    )


def seed(db):
    """Active 2330, delisted 2475 (in the window) and 2499 (not), transferred 1597."""

    survivor = add_instrument(db, "2330", status="active")
    add_t163sb04(db, survivor, 4.0)
    add_instrument(db, "2475")
    add_instrument(db, "2499", bars=(700,))
    twin = add_instrument(db, "1597", status="active")
    add_t163sb04(db, twin, 2.5)
    add_instrument(db, "1597", exchange="TPEx", status="transferred")
    add_instrument(db, "9105", status="active")  # no t163sb04 row: a DR
    db.commit()


SEED_ARCHIVE = dict(
    [
        company("2330", eps="4.00"),
        company("2475", eps="-0.31", assets="5000000", equity="2000000"),
        company("2499", eps="0.10"),
        company("1597", eps="2.50"),
        company("9105", eps="0.20"),
        company("8888"),  # a code the database does not know
    ]
)
SEED_PAGE = page_html({"2330": ("10,000", "6,000"), "1597": ("10000", "6000")})


def apply(factory, directory, start=Q, end=Q, **kwargs):
    with factory() as db:
        return qs.apply_statements(db, directory, start, end, **kwargs)


def written(db):
    query = (
        select(Instrument.exchange, Instrument.symbol, QuarterlyStatement)
        .join(Instrument, Instrument.id == QuarterlyStatement.instrument_id)
        .order_by(Instrument.symbol, Instrument.exchange)
    )
    return {(ex, sym): row for ex, sym, row in db.execute(query).all()}


def test_active_delisted_and_transferred_instruments_get_the_quarter(factory, tmp_path):
    with factory() as db:
        seed(db)
    store(tmp_path, Q, archive(SEED_ARCHIVE), SEED_PAGE)
    result = apply(factory, tmp_path)
    assert result["status"] == "success", result
    quarter = result["quarters"]["2014Q2"]
    assert quarter["inserted"] == 4
    assert quarter["not_in_db"] == 1
    assert quarter["outside_window"] == 1
    assert quarter["no_identity_row"] == 1
    assert quarter["income_same"] == 2 and quarter["balance_same"] == 2
    assert {group: item["rows"] for group, item in quarter["groups"].items()} == {
        "active": 2,
        "delisted": 1,
        "transferred": 1,
    }
    # The members have no inventory or receivable line (nor #1140's): missing, not 0.
    assert quarter["groups"]["active"]["missing"] == {
        "inventories": 2,
        "receivables": 2,
        **{name: 2 for name in DEBT_FIELDS},
        "net_income_ytd": 2,
        "net_income_parent_ytd": 2,
        **{name: 2 for name in EXPENSE_FIELDS},
        **{name: 2 for name in WORKING_CAPITAL},
        **{name: 2 for name in CUSTOMER_ADVANCES},
        **{name: 2 for name in REAL_ESTATE},
    }
    assert quarter["groups"]["active"]["applicable"]["inventories"] == 2
    assert quarter["groups"]["active"]["rules"] == {"t163sb04_eps": 2}
    assert quarter["groups"]["delisted"]["rules"] == {"bar_window": 1}
    assert quarter["income_by_source"] == {"mops_t163sb04": {"same": 2, "different": 0}}
    with factory() as db:
        rows = written(db)
        assert set(rows) == {
            ("TWSE", "1597"),
            ("TPEx", "1597"),
            ("TWSE", "2330"),
            ("TWSE", "2475"),
        }
        delisted = rows[("TWSE", "2475")]
        assert delisted.total_assets == 5000.0 and delisted.equity_total == 2000.0
        assert delisted.total_liabilities == 3000.0
        assert delisted.capex_ytd == -200.0
        assert delisted.share_capital_common == 3000.0
        assert delisted.share_capital_total == 3100.0
        assert delisted.inventories is None and delisted.receivables is None
        assert delisted.source == "mops_tifrs_zip"
        assert delisted.fiscal_period == "Q2"
        assert delisted.data_as_of == Q.period_end
        # 2014-08-14 is a Thursday; no holiday schedule is loaded.
        assert delisted.announcement_date == date(2014, 8, 14)
        details = delisted.data_json
        assert details["target_rule"] == "bar_window"
        assert details["member"] == "tifrs-fr1-m1-ci-cr-2475-2014Q2.xml"
        assert details["report_kind"] == "cr" and details["report_format"] == "general"
        assert details["elements"]["total_assets"] == ["Assets", "I"]
        assert details["not_applicable"] == []
        assert details["announcement_basis"] == "statutory_deadline"
        assert details["statutory_deadline"] == "2014-08-14"
        assert details["eps"] == -0.31
        assert rows[("TWSE", "2330")].data_json["target_rule"] == "t163sb04_eps"
        assert rows[("TPEx", "1597")].data_json["target_rule"] == "bar_window"
        raw = db.get(RawPayload, delisted.raw_payload_id)
        assert raw.source == qx.RAW_SOURCE and raw.endpoint == qx.archive_url(Q)
        run = db.get(IngestionRun, result["run_id"])
        assert run.run_type == qs.RUN_TYPE and run.status == "success"
        assert run.records == 4
        assert run.metadata_json["coverage_manifest"]["2014Q2"]["check_page"] == (
            "2014Q2-sii.html"
        )


def test_a_rerun_changes_nothing(factory, tmp_path):
    with factory() as db:
        seed(db)
    store(tmp_path, Q, archive(SEED_ARCHIVE), SEED_PAGE)
    assert apply(factory, tmp_path)["changed"] == 4
    with factory() as db:
        before = {key: row.collected_at for key, row in written(db).items()}
    again = apply(factory, tmp_path)
    assert again["status"] == "success" and again["changed"] == 0
    assert again["quarters"]["2014Q2"]["unchanged"] == 4
    with factory() as db:
        assert {key: row.collected_at for key, row in written(db).items()} == before
        assert db.scalar(select(RawPayload.id).where(RawPayload.id > 1)) is None


def test_a_dry_run_writes_nothing(factory, tmp_path):
    with factory() as db:
        seed(db)
    store(tmp_path, Q, archive(SEED_ARCHIVE), SEED_PAGE)
    result = apply(factory, tmp_path, dry_run=True)
    assert result["status"] == "success" and result["run_id"] is None
    assert result["quarters"]["2014Q2"]["would_insert"] == 4
    with factory() as db:
        assert written(db) == {}
        assert db.scalar(select(IngestionRun.id)) is None


@pytest.mark.parametrize(
    "gross, operating",
    [("1,001", "500"), ("1,000", "502"), ("1,000", "--"), ("--", "--")],
)
def test_an_income_check_within_rounding_or_blank_passes(
    factory, tmp_path, gross, operating
):
    # One thousand of rounding; a column t163sb04 prints as -- is not compared.
    expected_ok = operating != "502"
    with factory() as db:
        item = add_instrument(db, "2330", status="active")
        add_t163sb04(db, item, 4.0, gross=gross, operating=operating)
        db.commit()
    store(
        tmp_path,
        Q,
        archive(dict([company("2330", eps="4.00")])),
        page_html({"2330": ("10000", "6000")}),
    )
    result = apply(factory, tmp_path)
    assert (result["status"] == "success") is expected_ok, result


def _two_quarters(tmp_path, first_page, first_gross="1,000"):
    """2014Q2 and 2014Q3 for 2330; the first quarter's page and t163sb04 as given."""

    later = Quarter(2014, 3)
    store(tmp_path, Q, archive(dict([company("2330", eps="4.00")])), first_page)
    store(
        tmp_path,
        later,
        archive(dict([company("2330", eps="5.00", quarter=later)])),
        page_html({"2330": ("10000", "6000")}, later),
    )
    return later


@pytest.mark.parametrize(
    "what, page, gross",
    [
        ("t163sb04／snapshot", page_html({"2330": ("10000", "6000")}), "1,002"),
        ("t163sb05 sii", page_html({"2330": ("10002", "6000")}), "1,000"),
        ("t163sb05 sii", page_html({"2330": ("10000", "5998")}), "1,000"),
    ],
    ids=["gross profit", "total assets", "equity"],
)
def test_a_different_company_stops_before_the_quarter_is_written(
    factory, tmp_path, what, page, gross
):
    later = _two_quarters(tmp_path, page)
    with factory() as db:
        item = add_instrument(db, "2330", status="active")
        add_t163sb04(db, item, 4.0, gross=gross)
        add_t163sb04(db, item, 5.0, quarter=later)
        db.commit()
    result = apply(factory, tmp_path, Q, later)
    assert result["status"] == "failed"
    assert what in result["aborted"] and "停下來問" in result["aborted"]
    assert set(result["quarters"]) == {"2014Q2"}  # 2014Q3 never ran
    assert result["quarters"]["2014Q2"]["examples"][0][1] == "2330"
    with factory() as db:
        assert written(db) == {}
        run = db.get(IngestionRun, result["run_id"])
        assert run.status == "failed" and "停下來問" in run.error


def test_a_company_the_archive_lacks_on_t163sb04_s_side_is_a_difference(
    factory, tmp_path
):
    # t163sb04 prints a gross profit the archive does not have.
    with factory() as db:
        item = add_instrument(db, "2330", status="active")
        add_t163sb04(db, item, 4.0)
        db.commit()
    member = company("2330", eps="4.00")[0]
    data = statement_xml(
        [
            ("ifrs:Assets", "I", "10000000"),
            ("ifrs:Equity", "I", "6000000"),
            ("ifrs:BasicEarningsLossPerShare", "Y", "4.00"),
        ]
    )
    store(tmp_path, Q, archive({member: data}), page_html({"2330": ("10000", "6000")}))
    result = apply(factory, tmp_path)
    assert result["status"] == "failed"
    assert result["quarters"]["2014Q2"]["income_different"] == 1


def add_snapshot(db, item, eps, operating):
    """The daily's OpenAPI snapshot row (2026Q2 on it writes a quarter first)."""

    db.add(
        FundamentalSnapshot(
            instrument_id=item.id,
            period_end=Q.period_end,
            fiscal_period="Q2",
            announcement_date=date(2014, 8, 14),
            eps=eps,
            data_json={"營業利益": operating},
            source=qs.SNAPSHOT_SOURCE,
            data_as_of=Q.period_end.isoformat(),
        )
    )


def test_a_snapshot_row_identifies_the_company_and_checks_operating_income(
    factory, tmp_path
):
    with factory() as db:
        add_snapshot(db, add_instrument(db, "2330", status="active"), 4.0, "500.00")
        # A bank: the snapshot's 營業利益 is not a line of its format, not compared.
        add_snapshot(db, add_instrument(db, "2801", status="active"), 4.0, "999.00")
        sb04 = add_instrument(db, "1101", status="active")
        add_t163sb04(db, sb04, 1.0)
        db.commit()
    members = dict(
        [
            # The archive has a gross profit; the snapshot has nothing to compare.
            company("2330", eps="4.00", gross="7777000"),
            company("2801", eps="4.00", industry="basi"),
            company("1101", eps="1.00"),
        ]
    )
    store(tmp_path, Q, archive(members), page_html({"2330": ("10000", "6000")}))
    result = apply(factory, tmp_path)
    assert result["status"] == "success", result
    quarter = result["quarters"]["2014Q2"]
    assert quarter["income_by_source"] == {
        "mops_fundamental": {"same": 2, "different": 0},
        "mops_t163sb04": {"same": 1, "different": 0},
    }
    assert quarter["groups"]["active"]["rules"] == {
        "snapshot_eps": 2,
        "t163sb04_eps": 1,
    }
    with factory() as db:
        rows = written(db)
        assert rows[("TWSE", "2330")].data_json["target_rule"] == "snapshot_eps"
        assert rows[("TWSE", "2330")].gross_profit_ytd == 7777.0
        assert rows[("TWSE", "2801")].operating_income_ytd is None


def test_a_snapshot_with_another_eps_is_not_written(factory, tmp_path, monkeypatch):
    # One of two is over the 1% stop; a reused code is one among about 2,000.
    monkeypatch.setattr(qs, "CHECK_MISSING_LIMIT", 0.5)
    with factory() as db:
        add_snapshot(db, add_instrument(db, "2330", status="active"), 4.0, "500.00")
        add_snapshot(db, add_instrument(db, "6005", status="active"), 9.9, "500.00")
        db.commit()
    members = dict([company("2330", eps="4.00"), company("6005", eps="1.00")])
    store(tmp_path, Q, archive(members), page_html({"2330": ("10000", "6000")}))
    result = apply(factory, tmp_path)
    assert result["status"] == "success"
    assert result["quarters"]["2014Q2"]["eps_different"] == 1
    with factory() as db:
        assert set(written(db)) == {("TWSE", "2330")}


def test_a_snapshot_with_another_operating_income_stops(factory, tmp_path):
    with factory() as db:
        add_snapshot(db, add_instrument(db, "2330", status="active"), 4.0, "502.00")
        db.commit()
    store(
        tmp_path,
        Q,
        archive(dict([company("2330", eps="4.00")])),
        page_html({"2330": ("10000", "6000")}),
    )
    result = apply(factory, tmp_path)
    assert result["status"] == "failed" and "停下來問" in result["aborted"]
    assert result["quarters"]["2014Q2"]["income_by_source"] == {
        "mops_fundamental": {"same": 0, "different": 1}
    }
    with factory() as db:
        assert written(db) == {}


def test_an_active_company_with_another_eps_is_not_written(
    factory, tmp_path, monkeypatch
):
    # One of two is over the 1% stop; a reused code is one among about 2,000.
    monkeypatch.setattr(qs, "CHECK_MISSING_LIMIT", 0.5)
    # The code's company in the archive is not the one t163sb04 lists today.
    with factory() as db:
        survivor = add_instrument(db, "2330", status="active")
        add_t163sb04(db, survivor, 4.0)
        other = add_instrument(db, "6005", status="active")
        add_t163sb04(db, other, 9.9)
        db.commit()
    store(
        tmp_path,
        Q,
        archive(dict([company("2330", eps="4.00"), company("6005", eps="1.00")])),
        page_html({"2330": ("10000", "6000")}),
    )
    result = apply(factory, tmp_path)
    assert result["status"] == "success"
    assert result["quarters"]["2014Q2"]["eps_different"] == 1
    with factory() as db:
        assert set(written(db)) == {("TWSE", "2330")}


def test_too_many_companies_missing_from_a_check_stops(factory, tmp_path):
    with factory() as db:
        survivor = add_instrument(db, "2330", status="active")
        add_t163sb04(db, survivor, 4.0)
        db.commit()
    # The page lists a company the archive does not have: 1 of 2 missing.
    page = page_html({"2330": ("10000", "6000"), "6026": ("1", "1")})
    store(tmp_path, Q, archive(dict([company("2330", eps="4.00")])), page)
    result = apply(factory, tmp_path)
    assert result["status"] == "failed"
    assert result["quarters"]["2014Q2"]["balance_missing"] == 1


def test_a_check_that_compared_nothing_stops(factory, tmp_path):
    with factory() as db:
        add_instrument(db, "2475")
        db.commit()
    store(
        tmp_path,
        Q,
        archive(dict([company("2475")])),
        page_html({"2330": ("10000", "6000")}),
    )
    result = apply(factory, tmp_path)
    assert result["status"] == "failed"
    with factory() as db:
        assert written(db) == {}


def test_a_financial_company_s_not_applicable_lines_are_null(factory, tmp_path):
    with factory() as db:
        survivor = add_instrument(db, "2330", status="active")
        add_t163sb04(db, survivor, 4.0)
        add_instrument(db, "2837")  # a delisted bank
        db.commit()
    store(
        tmp_path,
        Q,
        archive(dict([company("2330", eps="4.00"), company("2837", industry="basi")])),
        page_html({"2330": ("10000", "6000")}),
    )
    result = apply(factory, tmp_path)
    assert result["status"] == "success", result
    delisted = result["quarters"]["2014Q2"]["groups"]["delisted"]
    # Not applicable lines are neither missing nor in the denominator.
    assert "current_assets" not in delisted["applicable"]
    assert "short_term_borrowings" not in delisted["applicable"]
    # The member files no net income (every format has the line: missing), nor
    # #1463's real estate totals.
    assert delisted["missing"] == {
        "net_income_ytd": 1,
        "net_income_parent_ytd": 1,
        "operating_expense_ytd": 1,
        "depreciation_ytd": 1,
        "amortisation_ytd": 1,
        "ppe": 1,
        "investment_property": 1,
    }
    assert "rd_expense_ytd" not in delisted["applicable"]
    with factory() as db:
        bank = written(db)[("TWSE", "2837")]
        assert bank.current_assets is None and bank.gross_profit_ytd is None
        assert bank.operating_income_ytd is None
        assert bank.total_assets == 10000.0 and bank.cfo_ytd == 800.0
        assert "current_assets" in bank.data_json["not_applicable"]
        assert bank.data_json["report_format"] == "bank"
        # Banks' Q2 deadline is 8/31 (a Sunday in 2014): the next weekday.
        assert bank.data_json["statutory_deadline"] == "2014-09-01"


def test_an_unreadable_member_is_counted_and_skipped(factory, tmp_path):
    with factory() as db:
        survivor = add_instrument(db, "2330", status="active")
        add_t163sb04(db, survivor, 4.0)
        add_instrument(db, "2475")
        db.commit()
    bad = statement_xml(
        [("ifrs:Assets", "I", "1000")], prolog='<!DOCTYPE xbrl [<!ENTITY e "x">]>'
    )
    members = dict([company("2330", eps="4.00")])
    members[company("2475")[0]] = bad
    store(tmp_path, Q, archive(members), page_html({"2330": ("10000", "6000")}))
    result = apply(factory, tmp_path)
    assert result["status"] == "success"
    assert result["quarters"]["2014Q2"]["unreadable"] == 1
    assert "DOCTYPE" in result["quarters"]["2014Q2"]["errors"][0]
    with factory() as db:
        assert set(written(db)) == {("TWSE", "2330")}


def test_a_member_over_its_limit_fails_the_quarter(factory, tmp_path, monkeypatch):
    with factory() as db:
        seed(db)
    store(tmp_path, Q, archive(SEED_ARCHIVE), SEED_PAGE)
    monkeypatch.setattr(qx, "MAX_MEMBER_BYTES", 100)
    result = apply(factory, tmp_path)
    assert result["status"] == "failed"
    assert "over 100 bytes" in result["quarters"]["2014Q2"]["error"]
    with factory() as db:
        assert written(db) == {}


def test_the_total_read_is_limited(factory, tmp_path, monkeypatch):
    with factory() as db:
        seed(db)
    store(tmp_path, Q, archive(SEED_ARCHIVE), SEED_PAGE)
    monkeypatch.setattr(qx, "MAX_TOTAL_BYTES", 3000)
    result = apply(factory, tmp_path)
    assert result["status"] == "failed"
    assert "over 3000 bytes uncompressed" in result["quarters"]["2014Q2"]["error"]


def test_an_excluded_instrument_is_not_written(factory, tmp_path):
    with factory() as db:
        seed(db)
        delisted = db.scalar(select(Instrument.id).where(Instrument.symbol == "2475"))
    store(tmp_path, Q, archive(SEED_ARCHIVE), SEED_PAGE)
    apply(factory, tmp_path)
    result = apply(factory, tmp_path, excluded=frozenset({delisted}))
    quarter = result["quarters"]["2014Q2"]
    assert quarter["excluded"] == 1 and quarter["excluded_already_written"] == 1


def test_a_quarter_without_its_archive_or_page_refuses_before_anything(
    factory, tmp_path
):
    with factory() as db:
        seed(db)
    assert "not downloaded: 2014Q2" in apply(factory, tmp_path)["error"]
    store(tmp_path, Q, archive(SEED_ARCHIVE))
    result = apply(factory, tmp_path)
    assert result["status"] == "failed" and "statements-check-fetch" in result["error"]
    with factory() as db:
        assert db.scalar(select(IngestionRun.id)) is None


def test_a_page_that_is_not_the_manifest_s_is_refused(factory, tmp_path):
    with factory() as db:
        seed(db)
    store(tmp_path, Q, archive(SEED_ARCHIVE), SEED_PAGE)
    (tmp_path / qs.CHECK_DIR / "2014Q2-sii.html").write_text(
        "changed", encoding="utf-8"
    )
    result = apply(factory, tmp_path)
    assert result["status"] == "failed"
    assert "t163sb05 manifest" in result["quarters"]["2014Q2"]["error"]


def test_the_fixtures_apply_end_to_end(factory, tmp_path):
    """3671 delisted (the 2014Q2 .xml) and 4205 delisted (the 2024Q3 inline .html)."""

    later = Quarter(2024, 3)
    with factory() as db:
        add_instrument(db, "3671", exchange="TPEx")
        item = add_instrument(db, "4205", exchange="TPEx", bars=())
        db.add(
            MarketBar(
                instrument_id=item.id,
                trading_date=date(2024, 10, 1),
                open=10,
                high=10,
                low=10,
                close=10,
                adj_close=10,
                volume=1000,
            )
        )
        # Each quarter's checks compare one active company.
        for quarter, eps in ((Q, 4.0), (later, 5.0)):
            survivor = add_instrument(db, f"23{quarter.quarter}0", status="active")
            add_t163sb04(db, survivor, eps, quarter=quarter)
        db.commit()
    store(
        tmp_path,
        Q,
        archive(
            {
                XML_MEMBER.name: XML_MEMBER.read_bytes(),
                **dict([company("2320", eps="4.00")]),
            }
        ),
        page_html({"2320": ("10000", "6000")}),
    )
    store(
        tmp_path,
        later,
        archive(
            {
                HTML_MEMBER.name: HTML_MEMBER.read_bytes(),
                **dict([company("2330", eps="5.00", quarter=later)]),
            }
        ),
        page_html({"2330": ("10000", "6000")}, later),
    )
    for quarter in (Q, later):
        result = apply(factory, tmp_path, quarter, quarter)
        assert result["status"] == "success", result
    with factory() as db:
        rows = written(db)
        old = rows[("TPEx", "3671")]
        assert old.total_assets == 23270.0 and old.gross_profit_ytd == -1432.0
        new = rows[("TPEx", "4205")]
        assert new.period_end == later.period_end
        assert new.equity_parent == 1977633.0 and new.capex_ytd == -72968.0
        assert new.data_json["elements"]["equity_parent"] == ["Equity", "AsOf20240930"]
        assert new.data_json["report_kind"] == "ir"
        # #1257's columns from either format.
        assert old.rd_expense_ytd == 668.0 and old.depreciation_ytd == 83.0
        assert old.ecl_operating_ytd is None
        assert new.operating_expense_ytd == 237451.0 and new.ecl_operating_ytd == 0.0
        assert new.amortisation_ytd == 1042.0


def test_insurers_use_the_ifrs17_format_from_2026():
    for quarter in qx.quarters_between(Quarter(2013, 1), Quarter(2025, 4)):
        assert qx.report_format_of("ins", quarter) == "insurance_legacy"
    assert qx.report_format_of("ins", Quarter(2026, 1)) == "insurance"
    assert qx.report_format_of("ci", Quarter(2026, 1)) == "general"
    assert qx.report_format_of("zz", Quarter(2026, 1)) is None


# --- #1140: current investments, interest-bearing debt and net income ---------------------

# (element, NTD, field): one value a line, so each field's read is told apart.
NAMES_2013 = [
    (
        "tifrs-bsci-ci:CurrentFinancialAssetsAtFairvalueThroughProfitOrLoss",
        "1100000",
        "st_inv_fvtpl",
    ),
    ("tifrs-bsci-ci:CurrentAvailableForSaleFinancialAssets", "1200000", "st_inv_afs"),
    ("tifrs-bsci-ci:CurrentHeldToMaturityFinancialAssets", "1300000", "st_inv_htm"),
    (
        "tifrs-bsci-ci:CurrentBondInvestmentWithoutActiveMarket",
        "1400000",
        "st_inv_no_active_market",
    ),
    ("tifrs-bsci-ci:CurrentFinancialAssetsAtCost", "1500000", "st_inv_at_cost"),
    ("ifrs:OtherCurrentFinancialAssets", "1600000", "other_current_financial_assets"),
    ("tifrs-bsci-ci:ShorttermBorrowings", "2100000", "short_term_borrowings"),
    (
        "tifrs-bsci-ci:ShorttermNotesAndBillsPayable",
        "2200000",
        "short_term_bills_payable",
    ),
    (
        "tifrs-bsci-ci:LongtermLiabilitiesCurrentPortion",
        "2300000",
        "long_term_current_portion",
    ),
    ("tifrs-bsci-ci:BondsPayable", "2400000", "bonds_payable_noncurrent"),
    ("tifrs-bsci-ci:LongtermBorrowings", "2500000", "long_term_borrowings"),
    (
        "tifrs-bsci-ci:CurrentLeaseObligationsPayable",
        "2600000",
        "lease_liabilities_current",
    ),
    (
        "tifrs-bsci-ci:NoncurrentLeaseObligationsPayable",
        "2700000",
        "lease_liabilities_noncurrent",
    ),
]
# A securities firm's 2013–2017 names.
NAMES_2013_SECURITIES = [
    (
        "tifrs-bsci-ci:CurrentFinancialAssetsAtFairValueThroughProfitOrLoss",
        "1100000",
        "st_inv_fvtpl",
    ),
    ("tifrs-bsci-ci:AvailableForSaleCurrentFinancialAssets", "1200000", "st_inv_afs"),
    ("tifrs-bsci-ci:HeldToMaturityCurrentFinancialAssets", "1300000", "st_inv_htm"),
    ("tifrs-bsci-ci:CommercialPaperPayable", "2200000", "short_term_bills_payable"),
    (
        "tifrs-bsci-ci:BondsPayableIncludingOverseasBonds",
        "2400000",
        "bonds_payable_noncurrent",
    ),
]
NAMES_2018 = [
    (
        "ifrs-full:CurrentFinancialAssetsAtFairValueThroughProfitOrLoss",
        "1100000",
        "st_inv_fvtpl",
    ),
    (
        "ifrs-full:CurrentFinancialAssetsAtFairValueThroughOtherComprehensiveIncome",
        "1150000",
        "st_inv_fvoci",
    ),
    ("ifrs-full:CurrentFinancialAssetsAtAmortisedCost", "1170000", "st_inv_amortised"),
    ("tifrs-bsci-ci:CurrentFinancialAssetsAvailableforsale", "1200000", "st_inv_afs"),
    (
        "ifrs-full:OtherCurrentFinancialAssets",
        "1600000",
        "other_current_financial_assets",
    ),
    ("tifrs-bsci-ci:ShorttermBorrowings", "2100000", "short_term_borrowings"),
    (
        "ifrs-full:CurrentCommercialPapersIssuedAndCurrentPortionOfNoncurrentCommercialPapersIssued",
        "2200000",
        "short_term_bills_payable",
    ),
    (
        "tifrs-bsci-ci:LongtermLiabilitiesCurrentPortion",
        "2300000",
        "long_term_current_portion",
    ),
    (
        "ifrs-full:NoncurrentPortionOfNoncurrentBondsIssued",
        "2400000",
        "bonds_payable_noncurrent",
    ),
    ("tifrs-bsci-ci:LongtermBorrowings", "2500000", "long_term_borrowings"),
    (
        "ifrs-full:CurrentFinanceLeaseLiabilities",
        "2600000",
        "lease_liabilities_current",
    ),
    ("ifrs-full:FinanceLeaseLiabilities", "2700000", "lease_liabilities_noncurrent"),
]


@pytest.mark.parametrize(
    "quarter, facts",
    [
        (Quarter(2017, 4), NAMES_2013),
        (Quarter(2016, 2), NAMES_2013_SECURITIES),
        (Quarter(2018, 2), NAMES_2018),
    ],
    ids=["2013-2017", "2013-2017 securities", "2018"],
)
def test_both_sets_of_investment_and_debt_names_are_read(quarter, facts):
    data = statement_xml(
        [(name, "I", text) for name, text, _field in facts]
        + [("ifrs:ProfitLoss", "Y", "900000")],
        quarter,
    )
    statement = qs.parse_statement(data, quarter, industry="ci", kind="cr")
    read = {field: int(text) / 1000 for _name, text, field in facts}
    for field in DEBT_FIELDS:
        assert statement.thousands(field) == read.get(field), field
    for name, _text, field in facts:
        assert statement.elements[field] == [name.split(":")[1], "I"]
    assert statement.thousands("net_income_ytd") == 900.0
    # A consolidated report without the parent's line: none, not its ProfitLoss.
    assert statement.values["net_income_parent_ytd"] is None


def test_the_lower_case_fairvalue_is_2013_2017_s_name_only():
    """2013–2017 general industry spells it ``Fairvalue``; the capital V is the other."""

    lower = statement_xml(
        [
            (
                "tifrs-bsci-ci:CurrentFinancialAssetsAtFairvalueThroughProfitOrLoss",
                "I",
                "5000",
            )
        ]
    )
    upper = statement_xml(
        [
            (
                "ifrs-full:CurrentFinancialAssetsAtFairValueThroughProfitOrLoss",
                "I",
                "7000",
            )
        ]
    )
    for data, expected, element in (
        (lower, 5.0, "CurrentFinancialAssetsAtFairvalueThroughProfitOrLoss"),
        (upper, 7.0, "CurrentFinancialAssetsAtFairValueThroughProfitOrLoss"),
    ):
        statement = qs.parse_statement(data, Q, industry="ci", kind="cr")
        assert statement.thousands("st_inv_fvtpl") == expected
        assert statement.elements["st_inv_fvtpl"][0] == element


def test_the_inline_names_from_2019_are_read_in_thousands():
    quarter = Quarter(2024, 2)
    spec = 'format="ixt:num-dot-decimal" scale="3"|'
    data = statement_inline(
        [
            ("ifrs-full:CurrentFinancialAssetsAtAmortisedCost", "I", spec + "1,170"),
            ("tifrs-bsci-ci:ShorttermBorrowings", "I", spec + "2,100"),
            ("ifrs-full:CurrentLeaseLiabilities", "I", spec + "2,600"),
            ("ifrs-full:NoncurrentFinanceLeaseLiabilities", "I", spec + "2,700"),
            # Filed as 0: kept as 0, not missing.
            (
                "tifrs-bsci-ci:LongtermBorrowings",
                "I",
                'format="ixt:fixed-zero" scale="3"|-',
            ),
            ("ifrs-full:ProfitLoss", "Y", spec + "900"),
            ("ifrs-full:ProfitLossAttributableToOwnersOfParent", "Y", spec + "850"),
        ],
        quarter,
    )
    statement = qs.parse_statement(data, quarter, industry="ci", kind="cr")
    assert statement.thousands("st_inv_amortised") == 1170.0
    assert statement.thousands("short_term_borrowings") == 2100.0
    assert statement.thousands("lease_liabilities_current") == 2600.0
    assert statement.thousands("lease_liabilities_noncurrent") == 2700.0
    assert statement.thousands("long_term_borrowings") == 0.0
    assert statement.values["bonds_payable_noncurrent"] is None
    assert statement.thousands("net_income_ytd") == 900.0
    assert statement.thousands("net_income_parent_ytd") == 850.0


@pytest.mark.parametrize(
    "noncurrent_new",
    ["NoncurrentFinanceLeaseLiabilities", "NonCurrentLeaseLiabilities"],
)
def test_2019_s_lease_names_come_before_the_old_ones_filed_as_0(noncurrent_new):
    """2019Q2: 89 companies file the 2018 name as 0 beside IFRS 16's (#1135 7234320089)."""

    quarter = Quarter(2019, 2)
    both = statement_xml(
        [
            ("ifrs-full:CurrentFinanceLeaseLiabilities", "I", "0"),
            ("ifrs-full:CurrentLeaseLiabilities", "I", "14417000"),
            ("ifrs-full:FinanceLeaseLiabilities", "I", "0"),
            (f"ifrs-full:{noncurrent_new}", "I", "30000000"),
        ],
        quarter,
    )
    statement = qs.parse_statement(both, quarter, industry="ci", kind="cr")
    assert statement.thousands("lease_liabilities_current") == 14417.0
    assert (
        statement.elements["lease_liabilities_current"][0] == "CurrentLeaseLiabilities"
    )
    assert statement.thousands("lease_liabilities_noncurrent") == 30000.0
    assert statement.elements["lease_liabilities_noncurrent"][0] == noncurrent_new
    # The old name alone (2018) is read, its 0 kept.
    old = statement_xml(
        [
            ("ifrs-full:CurrentFinanceLeaseLiabilities", "I", "0"),
            ("ifrs-full:FinanceLeaseLiabilities", "I", "5000"),
        ],
        quarter,
    )
    statement = qs.parse_statement(old, quarter, industry="ci", kind="cr")
    assert statement.thousands("lease_liabilities_current") == 0.0
    assert statement.thousands("lease_liabilities_noncurrent") == 5.0


def test_an_individual_report_s_parent_net_income_is_its_profit_loss():
    data = statement_xml(
        [
            ("ifrs:ProfitLoss", "Y", "900000"),
            # Another context's ProfitLoss is not the year to date's.
            ("ifrs:ProfitLoss", "P", "111000"),
        ]
    )
    for kind in ("ir", "er"):
        statement = qs.parse_statement(data, Q, industry="ci", kind=kind)
        assert statement.thousands("net_income_parent_ytd") == 900.0
        assert statement.elements["net_income_parent_ytd"] == ["ProfitLoss", "Y"]
    assert (
        qs.parse_statement(data, Q, industry="ci", kind="cr").values[
            "net_income_parent_ytd"
        ]
        is None
    )
    # A consolidated report's parent line is its own, not the total with
    # non-controlling interests.
    consolidated = statement_xml(
        [
            ("ifrs:ProfitLoss", "Y", "900000"),
            ("ifrs:ProfitLossAttributableToOwnersOfParent", "Y", "700000"),
        ]
    )
    for kind in ("cr", "ir"):
        statement = qs.parse_statement(consolidated, Q, industry="ci", kind=kind)
        assert statement.thousands("net_income_parent_ytd") == 700.0
        assert statement.thousands("net_income_ytd") == 900.0


@pytest.mark.parametrize("industry", ["basi", "fh", "ins", "bd", "ci"])
def test_a_bank_holding_or_insurer_has_no_investment_or_debt_line(industry):
    """A securities firm (bd) keeps them; its current FVTPL is its trading stock."""

    data = statement_xml(
        [
            ("ifrs:CurrentFinancialAssetsAtFairValueThroughProfitOrLoss", "I", "1000"),
            ("ifrs:OtherCurrentFinancialAssets", "I", "2000"),
            ("ifrs:ShorttermBorrowings", "I", "3000"),
            ("ifrs:BondsPayable", "I", "4000"),
            ("ifrs:CurrentLeaseLiabilities", "I", "5000"),
            ("ifrs:ProfitLoss", "Y", "6000"),
            ("ifrs:ProfitLossAttributableToOwnersOfParent", "Y", "6000"),
        ]
    )
    statement = qs.parse_statement(data, Q, industry=industry, kind="cr")
    unclassified = industry in {"basi", "fh", "ins"}
    for field in DEBT_FIELDS:
        assert (field in statement.not_applicable) is unclassified, field
    for field, value in (
        ("st_inv_fvtpl", 1.0),
        ("other_current_financial_assets", 2.0),
        ("short_term_borrowings", 3.0),
        ("bonds_payable_noncurrent", 4.0),
        ("lease_liabilities_current", 5.0),
    ):
        assert statement.thousands(field) == (None if unclassified else value)
        assert (field in statement.elements) is not unclassified
    # Every format has its net income.
    assert statement.thousands("net_income_ytd") == 6.0
    assert statement.thousands("net_income_parent_ytd") == 6.0


NET_INCOME = (
    ("ifrs:ProfitLoss", "Y", "8000000"),
    ("ifrs:ProfitLossAttributableToOwnersOfParent", "Y", "7000000"),
)


@pytest.mark.parametrize(
    "kind, columns, expected",
    [
        (
            "cr",
            {"本期淨利（淨損）": "8,000", "淨利（淨損）歸屬於母公司業主": "7,000"},
            [],
        ),
        # The other names, and one thousand of rounding.
        (
            "cr",
            {"本期稅後淨利（淨損）": "8,001", "淨利（損）歸屬於母公司業主": "6,999"},
            [],
        ),
        ("cr", {"本期淨利（淨損）": "--", "繼續營業單位本期純益（純損）": "8,000"}, []),
        (
            "cr",
            {"本期淨利（淨損）": "8,002", "淨利（淨損）歸屬於母公司業主": "7,000"},
            ["net_income_ytd"],
        ),
        (
            "cr",
            {"本期淨利（淨損）": "8,000", "淨利（淨損）歸屬於母公司業主": "7,002"},
            ["net_income_parent_ytd"],
        ),
        # An individual report's parent line is -- on the page: its ProfitLoss is not
        # compared with it.
        ("ir", {"本期淨利（淨損）": "8,000", "淨利（淨損）歸屬於母公司業主": "--"}, []),
        # A consolidated report's is printed: -- there is a difference.
        (
            "cr",
            {"本期淨利（淨損）": "8,000", "淨利（淨損）歸屬於母公司業主": "--"},
            ["net_income_parent_ytd"],
        ),
        # A page without the columns compares nothing (as the gross profit's).
        ("cr", {}, []),
    ],
    ids=[
        "same",
        "other names within rounding",
        "the continuing operations name",
        "net income differs",
        "parent differs",
        "individual report's --",
        "consolidated report's --",
        "no column",
    ],
)
def test_the_net_income_is_checked_against_t163sb04(
    factory, tmp_path, kind, columns, expected
):
    with factory() as db:
        item = add_instrument(db, "2330", status="active")
        add_t163sb04(db, item, 4.0, columns=columns)
        db.commit()
    facts = NET_INCOME if kind == "cr" else NET_INCOME[:1]
    store(
        tmp_path,
        Q,
        archive(dict([company("2330", eps="4.00", kind=kind, extra=facts)])),
        page_html({"2330": ("10000", "6000")}),
    )
    result = apply(factory, tmp_path)
    quarter = result["quarters"]["2014Q2"]
    if not expected:
        assert result["status"] == "success", result
        assert quarter["income_same"] == 1
        with factory() as db:
            row = written(db)[("TWSE", "2330")]
            assert row.net_income_ytd == 8000.0
            assert row.net_income_parent_ytd == (7000.0 if kind == "cr" else 8000.0)
        return
    assert result["status"] == "failed"
    assert "t163sb04／snapshot" in result["aborted"] and "停下來問" in result["aborted"]
    assert quarter["income_different"] == 1
    assert quarter["examples"] == [["mops_t163sb04", "2330", expected]]
    with factory() as db:
        assert written(db) == {}


# A consolidated report that tagged its parent's share as the former owner's under
# common control (the shape of 3531's 2014Q3, #1140 7370861043): no parent line in
# the archive, -- on the page's parent column, the number in its former owner column.
FORMER_OWNER = (
    ("ifrs:ProfitLoss", "Y", "29330000"),
    (
        "tifrs-bsci-ci:ProfitLossAttributableToFormerOwnerOfBusinessCombinationUnderCommonControl",
        "Y",
        "29368000",
    ),
)
FORMER_OWNER_PAGE = {
    "本期淨利（淨損）": "29,330",
    "淨利（淨損）歸屬於母公司業主": "--",
    "淨利（淨損）歸屬於共同控制下前手權益": "29,368",
}


@pytest.mark.parametrize(
    "kind, facts, columns, outcome",
    [
        ("cr", FORMER_OWNER, FORMER_OWNER_PAGE, "listed"),
        # With non-controlling interests (the shape of 9925's 2017Q1).
        (
            "cr",
            (
                ("ifrs:ProfitLoss", "Y", "29330000"),
                (
                    "ifrs:ProfitLossAttributableToNoncontrollingInterests",
                    "Y",
                    "4902000",
                ),
            ),
            FORMER_OWNER_PAGE
            | {
                "淨利（淨損）歸屬於共同控制下前手權益": "24,428",
                "淨利（淨損）歸屬於非控制權益": "4,902",
            },
            "listed",
        ),
        # The other name of the page's columns.
        (
            "cr",
            FORMER_OWNER,
            {
                "本期淨利（淨損）": "29,330",
                "淨利（損）歸屬於母公司業主": "--",
                "淨利（損）歸屬於共同控制下前手權益": "29,368",
            },
            "listed",
        ),
        # No number in the former owner's column: a consolidated -- is a difference.
        (
            "cr",
            FORMER_OWNER,
            FORMER_OWNER_PAGE | {"淨利（淨損）歸屬於共同控制下前手權益": "--"},
            "different",
        ),
        # The archive has the parent line: the page's -- is a difference.
        (
            "cr",
            FORMER_OWNER
            + (("ifrs:ProfitLossAttributableToOwnersOfParent", "Y", "29368000"),),
            FORMER_OWNER_PAGE,
            "different",
        ),
        # The page prints a parent number the archive lacks: a difference.
        (
            "cr",
            FORMER_OWNER,
            FORMER_OWNER_PAGE | {"淨利（淨損）歸屬於母公司業主": "29,368"},
            "different",
        ),
        # An individual report: its parent is ProfitLoss, the -- is not compared,
        # nothing listed.
        ("ir", FORMER_OWNER, FORMER_OWNER_PAGE, "same"),
    ],
    ids=[
        "all three hold",
        "with non-controlling interests",
        "the other column names",
        "no former owner number",
        "the archive has the parent line",
        "the page has a parent number",
        "an individual report",
    ],
)
def test_a_parent_tagged_as_the_former_owner_is_listed_not_compared(
    factory, tmp_path, kind, facts, columns, outcome
):
    with factory() as db:
        item = add_instrument(db, "2330", status="active")
        add_t163sb04(db, item, 0.48, columns=columns)
        db.commit()
    store(
        tmp_path,
        Q,
        archive(dict([company("2330", eps="0.48", kind=kind, extra=facts)])),
        page_html({"2330": ("10000", "6000")}),
    )
    result = apply(factory, tmp_path)
    quarter = result["quarters"]["2014Q2"]
    if outcome == "different":
        assert result["status"] == "failed"
        assert quarter["income_different"] == 1
        assert quarter["examples"] == [
            ["mops_t163sb04", "2330", ["net_income_parent_ytd"]]
        ]
        assert quarter["income_parent_former_owner"] == 0
        with factory() as db:
            assert written(db) == {}
        return
    assert result["status"] == "success", result
    assert quarter["income_same"] == 1 and quarter["income_different"] == 0
    with factory() as db:
        row = written(db)[("TWSE", "2330")]
        assert row.net_income_ytd == 29330.0
    if outcome == "same":
        assert quarter["income_parent_former_owner"] == 0
        assert quarter["parent_former_owner_rows"] == []
        assert row.net_income_parent_ytd == 29330.0
        return
    assert quarter["income_parent_former_owner"] == 1
    assert result["totals"]["income_parent_former_owner"] == 1
    former = next(value for key, value in columns.items() if "前手權益" in key)
    assert quarter["parent_former_owner_rows"] == [
        ["mops_t163sb04", "2330", "29,330", "--", former]
    ]
    # NULL, never the former owner's number; the group counts it missing.
    assert row.net_income_parent_ytd is None
    assert quarter["groups"]["active"]["missing"]["net_income_parent_ytd"] == 1


def test_the_new_lines_are_written_and_a_rerun_keeps_them(factory, tmp_path):
    with factory() as db:
        survivor = add_instrument(db, "2330", status="active")
        add_t163sb04(db, survivor, 4.0)
        add_instrument(db, "2837")  # a delisted bank
        db.commit()
    debt = (
        ("ifrs:ShorttermBorrowings", "I", "300000"),
        ("ifrs:LongtermLiabilitiesCurrentPortion", "I", "0"),
        ("ifrs:CurrentFinancialAssetsAtFairvalueThroughProfitOrLoss", "I", "120000"),
    )
    store(
        tmp_path,
        Q,
        archive(
            dict(
                [
                    company("2330", eps="4.00", extra=debt + NET_INCOME),
                    company("2837", industry="basi", extra=debt + NET_INCOME),
                ]
            )
        ),
        page_html({"2330": ("10000", "6000")}),
    )
    result = apply(factory, tmp_path)
    assert result["status"] == "success", result
    groups = result["quarters"]["2014Q2"]["groups"]
    assert "short_term_borrowings" not in groups["active"]["missing"]
    assert groups["active"]["missing"]["bonds_payable_noncurrent"] == 1
    # The bank's lines are not applicable: neither missing nor counted.
    assert "short_term_borrowings" not in groups["delisted"]["applicable"]
    assert groups["delisted"]["applicable"]["net_income_ytd"] == 1
    with factory() as db:
        rows = written(db)
        survivor = rows[("TWSE", "2330")]
        assert survivor.short_term_borrowings == 300.0
        assert survivor.long_term_current_portion == 0.0
        assert survivor.bonds_payable_noncurrent is None
        assert survivor.st_inv_fvtpl == 120.0
        assert survivor.net_income_ytd == 8000.0
        assert survivor.net_income_parent_ytd == 7000.0
        assert survivor.data_json["elements"]["short_term_borrowings"] == [
            "ShorttermBorrowings",
            "I",
        ]
        bank = rows[("TWSE", "2837")]
        assert bank.short_term_borrowings is None and bank.st_inv_fvtpl is None
        assert bank.long_term_current_portion is None
        assert set(DEBT_FIELDS) <= set(bank.data_json["not_applicable"])
        assert "short_term_borrowings" not in bank.data_json["elements"]
        assert bank.net_income_ytd == 8000.0
        assert bank.net_income_parent_ytd == 7000.0
    again = apply(factory, tmp_path)
    assert again["changed"] == 0 and again["quarters"]["2014Q2"]["unchanged"] == 2


# --- #1257: operating expenses, depreciation and amortisation --------------------------------


@pytest.mark.parametrize(
    "where, taxonomy",
    [
        ("ifrs-full", qs.IFRS_FULL),
        ("ifrs", qs.IFRS_FULL),
        ("http://xbrl.ifrs.org/taxonomy/2017-03-09/ifrs-full", qs.IFRS_FULL),
        ("http://xbrl.iasb.org/taxonomy/2010-04-30/ifrs", qs.IFRS_FULL),
        ("tifrs-SCF", qs.TIFRS_SCF),
        ("tifrs-SCF-ci", qs.TIFRS_SCF),
        ("http://www.xbrl.org/tifrs/scf/2014-03-31", qs.TIFRS_SCF),
        ("http://www.xbrl.org/tifrs/scf/ci/2014-03-31", qs.TIFRS_SCF),
        ("tifrs-bsci-ci", None),
        ("tifrs-bsci-basi", None),
        ("http://www.xbrl.org/tifrs/bsci/ci/2014-03-31", None),
        ("http://www.xbrl.org/tifrs/bsci/basi/2014-03-31", None),
        ("tifrs-notes", None),
        ("", None),
    ],
)
def test_the_taxonomy_of_a_prefix_or_namespace(where, taxonomy):
    assert qs.taxonomy_of(where) == taxonomy


@pytest.mark.parametrize(
    "facts",
    [
        (
            ("tifrs-bsci-ci:ResearchAndDevelopmentExpenses", "Y", "1000"),
            ("tifrs-bsci-ci:SellingExpenses", "Y", "2000"),
            ("ifrs:AdministrativeExpense", "Y", "3000"),
            ("tifrs-bsci-ci:OperatingExpenses", "Y", "6000"),
            ("tifrs-SCF:DepreciationExpense", "Y", "7000"),
            ("tifrs-SCF:AmortizationExpense", "Y", "8000"),
        ),
        (
            ("ifrs-full:ResearchAndDevelopmentExpense", "Y", "1000"),
            ("ifrs-full:SellingExpense", "Y", "2000"),
            ("ifrs-full:AdministrativeExpense", "Y", "3000"),
            ("ifrs-full:OperatingExpense", "Y", "6000"),
            ("ifrs-full:AdjustmentsForDepreciationExpense", "Y", "7000"),
            ("ifrs-full:AdjustmentsForAmortisationExpense", "Y", "8000"),
        ),
        # The 其他 format's names (tifrs-bsci-mim, written here with ci's namespace).
        (
            ("tifrs-bsci-ci:ResearchDevelopmentExpense", "Y", "1000"),
            ("tifrs-bsci-ci:SellingExpenses", "Y", "2000"),
            ("tifrs-bsci-ci:GeneralAndAdministrativeExpenses", "Y", "3000"),
            ("tifrs-bsci-ci:OperatingExpenses", "Y", "6000"),
            ("tifrs-SCF:DepreciationExpense", "Y", "7000"),
            ("tifrs-SCF:AmortizationExpense", "Y", "8000"),
        ),
    ],
    ids=["2013-2017", "2018", "other-format"],
)
@pytest.mark.parametrize("inline", [False, True], ids=["xml", "inline"])
def test_both_sets_of_expense_names_are_read(facts, inline):
    if inline:
        data = statement_inline(
            [(name, context, f'scale="0"|{text}') for name, context, text in facts]
        )
    else:
        data = statement_xml(list(facts))
    statement = qs.parse_statement(data, Q, industry="ci", kind="cr")
    assert {name: statement.thousands(name) for name in EXPENSE_FIELDS} == {
        "rd_expense_ytd": 1.0,
        "selling_expense_ytd": 2.0,
        "admin_expense_ytd": 3.0,
        "ecl_operating_ytd": None,
        "operating_expense_ytd": 6.0,
        "depreciation_ytd": 7.0,
        "amortisation_ytd": 8.0,
    }


@pytest.mark.parametrize("inline", [False, True], ids=["xml", "inline"])
def test_the_impairment_is_the_ifrs_full_line_not_tifrs_s_same_name(inline):
    """tifrs-bsci-ci has a line of the same local name outside operating expenses
    (#1253: 2024Q2 46 companies); before #1257 the two made the member unreadable."""

    facts = [
        ("ifrs-full:Assets", "I", "10000"),
        (f"ifrs-full:{ECL}", "Y", "5000"),
        (f"tifrs-bsci-ci:{ECL}", "Y", "9000"),
        ("ifrs-full:OperatingExpense", "Y", "60000"),
    ]
    if inline:
        data = statement_inline([(n, c, f'scale="0"|{t}') for n, c, t in facts])
    else:
        data = statement_xml(facts)
    statement = qs.parse_statement(data, Q, industry="ci", kind="cr")
    assert statement.thousands("ecl_operating_ytd") == 5.0
    assert statement.elements["ecl_operating_ytd"][0] == ECL
    # The rest of the member is read.
    assert statement.thousands("total_assets") == 10.0
    assert statement.thousands("operating_expense_ytd") == 60.0
    # Only tifrs's line: none in operating expenses (2024Q2: 7 companies).
    only_tifrs = statement_xml([(f"tifrs-bsci-ci:{ECL}", "Y", "9000")])
    statement = qs.parse_statement(only_tifrs, Q, industry="ci", kind="cr")
    assert statement.values["ecl_operating_ytd"] is None
    assert "ecl_operating_ytd" not in statement.elements


@pytest.mark.parametrize("inline", [False, True], ids=["xml", "inline"])
def test_a_bank_s_depreciation_is_the_cash_flow_statement_s(inline):
    """A 2013–2017 bank's income statement has its own DepreciationExpense (5833's
    2014Q2, #1253): the cash flow statement's (tifrs-SCF) is read."""

    facts = [
        ("ifrs:Assets", "I", "10000"),
        ("tifrs-bsci-basi:DepreciationExpense", "Y", "7000"),
        ("tifrs-SCF:DepreciationExpense", "Y", "3000"),
        ("tifrs-bsci-basi:AmortizationExpense", "Y", "6000"),
        ("tifrs-SCF:AmortizationExpense", "Y", "2000"),
    ]
    if inline:
        data = statement_inline([(n, c, f'scale="0"|{t}') for n, c, t in facts])
    else:
        data = statement_xml(facts)
    statement = qs.parse_statement(data, Q, industry="basi", kind="cr")
    assert statement.thousands("depreciation_ytd") == 3.0
    assert statement.thousands("amortisation_ytd") == 2.0
    assert statement.thousands("total_assets") == 10.0
    for name in BY_FUNCTION:
        assert name in statement.not_applicable and statement.values[name] is None
    # Only the income statement's: no cash flow line read.
    income_only = statement_xml([("tifrs-bsci-basi:DepreciationExpense", "Y", "7000")])
    statement = qs.parse_statement(income_only, Q, industry="basi", kind="cr")
    assert statement.values["depreciation_ytd"] is None


def test_a_company_filing_only_the_total_has_no_split():
    data = statement_xml(
        [
            ("tifrs-bsci-ci:OperatingExpenses", "Y", "6000"),
            ("tifrs-bsci-ci:ResearchAndDevelopmentExpenses", "Y", "0"),
        ]
    )
    statement = qs.parse_statement(data, Q, industry="ci", kind="cr")
    assert statement.thousands("operating_expense_ytd") == 6.0
    # Filed as 0 is 0; never filed is NULL, never worked out from the total.
    assert statement.values["rd_expense_ytd"] == 0
    assert statement.values["selling_expense_ytd"] is None
    assert statement.values["admin_expense_ytd"] is None


@pytest.mark.parametrize("inline", [False, True], ids=["xml", "inline"])
def test_a_2018_income_statement_depreciation_line_is_not_read(inline):
    """From 2018 a securities firm's or bank's income statement lists its expenses by
    nature with ``ifrs-full:DepreciationExpense``: not the cash flow statement's line
    (TAXONOMIES wants tifrs-scf), so the adjustment is read (review of PR #1258)."""

    facts = [
        ("ifrs-full:Assets", "I", "10000"),
        ("ifrs-full:DepreciationExpense", "Y", "7000"),
        ("ifrs-full:AdjustmentsForDepreciationExpense", "Y", "3000"),
    ]
    if inline:
        data = statement_inline([(n, c, f'scale="0"|{t}') for n, c, t in facts])
    else:
        data = statement_xml(facts)
    statement = qs.parse_statement(data, Q, industry="bd", kind="cr")
    assert statement.thousands("depreciation_ytd") == 3.0
    assert statement.elements["depreciation_ytd"][0] == (
        "AdjustmentsForDepreciationExpense"
    )
    # Only the income statement's line: no depreciation read.
    only = statement_xml([("ifrs-full:DepreciationExpense", "Y", "7000")])
    statement = qs.parse_statement(only, Q, industry="bd", kind="cr")
    assert statement.values["depreciation_ytd"] is None
    assert "depreciation_ytd" not in statement.elements


OPEX = (("tifrs-bsci-ci:OperatingExpenses", "Y", "300000"),)


@pytest.mark.parametrize(
    "archive_extra, page, ok",
    [
        (OPEX, "301", True),  # one thousand of rounding
        (OPEX, "--", True),  # a blank is not compared
        (OPEX, None, True),  # a page without the column (securities, 其他)
        (OPEX, "302", False),
        ((), "300", False),  # the archive lacks a line the page has
    ],
)
def test_the_operating_expenses_are_checked_against_t163sb04(
    factory, tmp_path, archive_extra, page, ok
):
    with factory() as db:
        item = add_instrument(db, "2330", status="active")
        add_t163sb04(
            db, item, 4.0, columns=None if page is None else {"營業費用": page}
        )
        db.commit()
    store(
        tmp_path,
        Q,
        archive(dict([company("2330", eps="4.00", extra=archive_extra)])),
        page_html({"2330": ("10000", "6000")}),
    )
    result = apply(factory, tmp_path)
    assert (result["status"] == "success") is ok, result
    with factory() as db:
        rows = written(db)
        if ok:
            assert rows[("TWSE", "2330")].operating_expense_ytd == 300.0
        else:
            assert rows == {}
            assert result["quarters"]["2014Q2"]["examples"] == [
                [qx.T163SB04_SOURCE, "2330", ["operating_expense_ytd"]]
            ]


# --- #1381: working capital lines ------------------------------------------------------------

# The four lines in NTD (hand-made): 1,234 + 5,678 + 910 + 2,345 thousand.
WORKING_CAPITAL_OLD = (
    ("ifrs:CurrentTaxLiabilities", "I", "1234000"),
    ("tifrs-bsci-ci:AccountsPayable", "I", "5678000"),
    ("tifrs-bsci-ci:NotesPayable", "I", "910000"),
    ("tifrs-bsci-ci:NotesReceivableNet", "I", "2345000"),
)
WORKING_CAPITAL_2018 = (
    ("ifrs-full:CurrentTaxLiabilities", "I", "1234000"),
    ("ifrs-full:TradeAndOtherCurrentPayablesToTradeSuppliers", "I", "5678000"),
    ("tifrs-bsci-ci:NotesPayable", "I", "910000"),
    ("tifrs-bsci-ci:NotesReceivableNet", "I", "2345000"),
)
WORKING_CAPITAL_THOUSANDS = {
    "current_tax_liabilities": 1234.0,
    "accounts_payable": 5678.0,
    "notes_payable": 910.0,
    "notes_receivable": 2345.0,
}


@pytest.mark.parametrize(
    "facts, payable",
    [
        (WORKING_CAPITAL_OLD, "AccountsPayable"),
        (WORKING_CAPITAL_2018, "TradeAndOtherCurrentPayablesToTradeSuppliers"),
    ],
    ids=["2013-2017", "2018"],
)
@pytest.mark.parametrize("inline", [False, True], ids=["xml", "inline"])
def test_the_four_working_capital_lines_are_read_at_the_quarter_end(
    facts, payable, inline
):
    # The year before's end (P) and a dimension (ID) are other numbers, not read.
    others = [(name, "P", "999000") for name, _c, _t in facts]
    if inline:
        data = statement_inline(
            [(n, c, f'scale="0"|{t}') for n, c, t in facts]
            + [(n, "Y", 'scale="0"|888000') for n, _c, _t in facts]
        )
    else:
        data = statement_xml(
            [*facts, *others, *[(n, "ID", "777000") for n, _c, _t in facts]]
        )
    statement = qs.parse_statement(data, Q, industry="ci", kind="cr")
    assert {
        name: statement.thousands(name) for name in WORKING_CAPITAL
    } == WORKING_CAPITAL_THOUSANDS
    assert statement.elements["accounts_payable"][0] == payable
    assert statement.elements["notes_receivable"][0] == "NotesReceivableNet"
    assert statement.not_applicable == []


def test_a_missing_line_is_null_and_one_filed_as_0_is_0():
    data = statement_xml(
        [
            ("ifrs:Assets", "I", "10000000"),
            ("ifrs:CurrentTaxLiabilities", "I", "0"),
            # Not the line: related parties' and the long-term payables.
            ("tifrs-bsci-ci:AccountsPayableToRelatedParties", "I", "5000"),
            ("tifrs-bsci-ci:LongtermNotesAndAccountsPayable", "I", "6000"),
            ("tifrs-bsci-ci:NotesPayableToRelatedParties", "I", "7000"),
            ("tifrs-bsci-ci:NotesReceivableDueFromRelatedPartiesNet", "I", "8000"),
        ]
    )
    statement = qs.parse_statement(data, Q, industry="ci", kind="cr")
    assert statement.values["current_tax_liabilities"] == 0
    for name in ("accounts_payable", "notes_payable", "notes_receivable"):
        assert statement.values[name] is None, name
        assert name not in statement.elements


def test_the_x_x_lines_beside_the_line_are_not_read():
    """2013Q4–2023Q4's general companies file ``AccountsPayable-AccountsPayable`` (and
    of NotesPayable, ShorttermNotesAndBillsPayable) beside the line, sometimes with
    another number (2018Q1's 1321): the line's own is read."""

    data = statement_xml(
        [
            (
                "ifrs-full:TradeAndOtherCurrentPayablesToTradeSuppliers",
                "I",
                "526117000",
            ),
            ("tifrs-bsci-ci:AccountsPayable-AccountsPayable", "I", "464559000"),
            ("tifrs-bsci-ci:NotesPayable", "I", "12612000"),
            ("tifrs-bsci-ci:NotesPayable-NotesPayable", "I", "12612000"),
        ]
    )
    statement = qs.parse_statement(data, Q, industry="ci", kind="cr")
    assert statement.thousands("accounts_payable") == 526117.0
    assert statement.thousands("notes_payable") == 12612.0
    only = statement_xml(
        [("tifrs-bsci-ci:AccountsPayable-AccountsPayable", "I", "464559000")]
    )
    assert (
        qs.parse_statement(only, Q, industry="ci", kind="cr").values["accounts_payable"]
        is None
    )


@pytest.mark.parametrize("inline", [False, True], ids=["xml", "inline"])
def test_a_member_filing_both_payable_names_keeps_accounts_payable(inline):
    """None of the five quarters read has one (#1381); if one did, the first name of
    ``FIELDS`` is kept, whatever the order of the facts."""

    facts = [
        ("ifrs-full:TradeAndOtherCurrentPayablesToTradeSuppliers", "I", "4321000"),
        ("tifrs-bsci-ci:AccountsPayable", "I", "5678000"),
    ]
    if inline:
        data = statement_inline([(n, c, f'scale="0"|{t}') for n, c, t in facts])
    else:
        data = statement_xml(facts)
    statement = qs.parse_statement(data, Q, industry="ci", kind="cr")
    assert statement.thousands("accounts_payable") == 5678.0
    assert statement.elements["accounts_payable"][0] == "AccountsPayable"


def test_net_notes_receivable_come_before_the_gross_line():
    """A general company with an allowance files both; a securities firm and 其他
    file only NotesReceivable."""

    both = statement_xml(
        [
            ("tifrs-bsci-ci:NotesReceivable", "I", "1413969000"),
            ("tifrs-bsci-ci:NotesReceivableNet", "I", "1409751000"),
        ]
    )
    statement = qs.parse_statement(both, Q, industry="ci", kind="cr")
    assert statement.thousands("notes_receivable") == 1409751.0
    assert statement.elements["notes_receivable"][0] == "NotesReceivableNet"
    for industry in ("bd", "mim"):
        gross = statement_xml(
            [
                ("tifrs-bsci-ci:NotesReceivable", "I", "21000"),
                ("tifrs-bsci-ci:AccountsPayable", "I", "33000"),
            ]
        )
        statement = qs.parse_statement(gross, Q, industry=industry, kind="cr")
        assert statement.thousands("notes_receivable") == 21.0
        assert statement.thousands("accounts_payable") == 33.0
        assert not set(WORKING_CAPITAL) & set(statement.not_applicable)


@pytest.mark.parametrize("industry", ["basi", "fh", "ins"])
def test_a_bank_holding_or_insurer_has_no_working_capital_line(industry):
    """They do not split current items (2013Q4: 40 banks file CurrentTaxLiabilities,
    insurers AccountsPayable and NotesReceivableNet): not applicable, NULL."""

    data = statement_xml([("ifrs:Assets", "I", "10000"), *WORKING_CAPITAL_OLD])
    statement = qs.parse_statement(data, Q, industry=industry, kind="cr")
    assert set(WORKING_CAPITAL) <= set(statement.not_applicable)
    for name in WORKING_CAPITAL:
        assert statement.values[name] is None and name not in statement.elements
    assert statement.thousands("total_assets") == 10.0


def test_the_payable_name_changes_from_2018q1_for_the_same_company(factory, tmp_path):
    """One company's 2017Q4 (AccountsPayable) and 2018Q1 (the ifrs-full name) rows."""

    q4, q1 = Quarter(2017, 4), Quarter(2018, 1)
    with factory() as db:
        item = add_instrument(db, "2330", status="active")
        add_t163sb04(db, item, 4.0, quarter=q4)
        add_t163sb04(db, item, 1.0, quarter=q1)
        db.commit()
    payables = {
        q4: ("tifrs-bsci-ci:AccountsPayable", "I", "5678000"),
        q1: ("ifrs-full:TradeAndOtherCurrentPayablesToTradeSuppliers", "I", "4321000"),
    }
    for quarter, eps in ((q4, "4.00"), (q1, "1.00")):
        store(
            tmp_path,
            quarter,
            archive(
                dict(
                    [
                        company(
                            "2330", eps=eps, quarter=quarter, extra=(payables[quarter],)
                        )
                    ]
                )
            ),
            page_html({"2330": ("10000", "6000")}, quarter),
        )
    result = apply(factory, tmp_path, q4, q1)
    assert result["status"] == "success", result
    assert result["changed"] == 2
    with factory() as db:
        rows = {
            row.period_end: row for row in db.scalars(select(QuarterlyStatement)).all()
        }
    assert rows[q4.period_end].accounts_payable == 5678.0
    assert rows[q4.period_end].data_json["elements"]["accounts_payable"] == [
        "AccountsPayable",
        "I",
    ]
    assert rows[q1.period_end].accounts_payable == 4321.0
    assert rows[q1.period_end].data_json["elements"]["accounts_payable"] == [
        "TradeAndOtherCurrentPayablesToTradeSuppliers",
        "I",
    ]
    assert apply(factory, tmp_path, q4, q1)["changed"] == 0


def test_the_consolidated_report_s_lines_are_written(factory, tmp_path):
    with factory() as db:
        item = add_instrument(db, "2330", status="active")
        add_t163sb04(db, item, 4.0)
        db.commit()
    individual = (("tifrs-bsci-ci:AccountsPayable", "I", "9999000"),)
    store(
        tmp_path,
        Q,
        archive(
            dict(
                [
                    company("2330", eps="4.00", kind="ir", extra=individual),
                    company("2330", eps="4.00", extra=WORKING_CAPITAL_OLD),
                ]
            )
        ),
        page_html({"2330": ("10000", "6000")}),
    )
    result = apply(factory, tmp_path)
    assert result["status"] == "success", result
    with factory() as db:
        row = written(db)[("TWSE", "2330")]
        assert row.data_json["report_kind"] == "cr"
        assert {
            name: getattr(row, name) for name in WORKING_CAPITAL
        } == WORKING_CAPITAL_THOUSANDS


def _old_program(monkeypatch, dropped=WORKING_CAPITAL):
    """The program before #1381 (the 39 fields, without the four lines), or another
    without DROPPED."""

    fields = {k: v for k, v in qs.FIELDS.items() if k not in dropped}
    monkeypatch.setattr(qs, "FIELDS", fields)
    monkeypatch.setattr(
        qs,
        "NOT_APPLICABLE",
        {k: v for k, v in qs.NOT_APPLICABLE.items() if k not in dropped},
    )
    monkeypatch.setattr(
        qs,
        "_WANTED",
        {n for _c, names in fields.values() for n in names}
        | set(qs.FALLBACKS.values()),
    )
    monkeypatch.setattr(
        qs,
        "_SLOTS",
        {(n, c) for c, names in fields.values() for n in names}
        | {(element, fields[name][0]) for name, element in qs.FALLBACKS.items()},
    )


def test_the_reread_fills_the_lines_and_keeps_every_other_value(
    factory, tmp_path, monkeypatch
):
    """Rows the old program wrote: the reread adds the four lines and their elements,
    the 39 other values stay; a second reread changes nothing.  A row of a format
    with the lines but none filed reads as before (``unchanged``); a bank's gains the
    four in ``not_applicable`` (``updated``)."""

    with factory() as db:
        survivor = add_instrument(db, "2330", status="active")
        add_t163sb04(db, survivor, 4.0)
        add_instrument(db, "2475")  # delisted, no line at all
        add_instrument(db, "2837")  # a delisted bank
        db.commit()
    store(
        tmp_path,
        Q,
        archive(
            dict(
                [
                    company("2330", eps="4.00", extra=WORKING_CAPITAL_OLD + NET_INCOME),
                    company("2475", eps="-0.31"),
                    company("2837", industry="basi", extra=WORKING_CAPITAL_OLD),
                ]
            )
        ),
        page_html({"2330": ("10000", "6000")}),
    )
    other = [
        column.name
        for column in QuarterlyStatement.__table__.columns
        if column.name not in {*WORKING_CAPITAL, "collected_at", "data_json"}
        and column.name != "raw_payload_id"
    ]
    with monkeypatch.context() as patch:
        _old_program(patch)
        first = apply(factory, tmp_path)
        assert first["status"] == "success" and first["changed"] == 3
    with factory() as db:
        before = {
            key: {name: getattr(row, name) for name in other}
            for key, row in written(db).items()
        }
        assert all(
            getattr(row, name) is None
            for row in written(db).values()
            for name in WORKING_CAPITAL
        )
        assert (
            "accounts_payable"
            not in written(db)[("TWSE", "2330")].data_json["elements"]
        )
    reread = apply(factory, tmp_path)
    assert reread["status"] == "success", reread
    assert reread["changed"] == 2
    assert reread["quarters"]["2014Q2"]["updated"] == 2
    assert reread["quarters"]["2014Q2"]["unchanged"] == 1
    with factory() as db:
        rows = written(db)
        assert {
            key: {name: getattr(row, name) for name in other}
            for key, row in rows.items()
        } == before
        survivor = rows[("TWSE", "2330")]
        assert {
            name: getattr(survivor, name) for name in WORKING_CAPITAL
        } == WORKING_CAPITAL_THOUSANDS
        assert survivor.data_json["elements"]["current_tax_liabilities"] == [
            "CurrentTaxLiabilities",
            "I",
        ]
        delisted = rows[("TWSE", "2475")]
        assert all(getattr(delisted, name) is None for name in WORKING_CAPITAL)
        bank = rows[("TWSE", "2837")]
        assert all(getattr(bank, name) is None for name in WORKING_CAPITAL)
        assert set(WORKING_CAPITAL) <= set(bank.data_json["not_applicable"])
    groups = reread["quarters"]["2014Q2"]["groups"]
    assert {
        name: groups["delisted"]["missing"].get(name) for name in WORKING_CAPITAL
    } == {
        name: 1
        for name in WORKING_CAPITAL  # 2475 only: the bank's are not applicable
    }
    assert "accounts_payable" not in groups["active"]["missing"]
    again = apply(factory, tmp_path)
    assert again["changed"] == 0 and again["quarters"]["2014Q2"]["unchanged"] == 3


# --- #1456: contract liabilities and advance receipts -----------------------------------------

ADVANCES_2016 = (("tifrs-bsci-ci:AdvanceReceipts", "I", "4567000"),)
CONTRACT_2018 = (
    ("ifrs-full:CurrentContractLiabilities", "I", "634476000"),
    ("ifrs-full:NoncurrentContractLiabilities", "I", "12000000"),
)


@pytest.mark.parametrize(
    "facts, expected",
    [
        (
            ADVANCES_2016,
            {
                "contract_liabilities_current": None,
                "contract_liabilities_noncurrent": None,
                "advance_receipts": 4567.0,
            },
        ),
        (
            CONTRACT_2018,
            {
                "contract_liabilities_current": 634476.0,
                "contract_liabilities_noncurrent": 12000.0,
                "advance_receipts": None,
            },
        ),
    ],
    ids=["2013-2017", "2018"],
)
@pytest.mark.parametrize("inline", [False, True], ids=["xml", "inline"])
def test_the_three_customer_advance_lines_are_read_at_the_quarter_end(
    facts, expected, inline
):
    # The year before's end (P), a dimension (ID) and the year to date (Y) are other
    # numbers, not read.
    if inline:
        data = statement_inline(
            [(n, c, f'scale="0"|{t}') for n, c, t in facts]
            + [(n, "Y", 'scale="0"|888000') for n, _c, _t in facts]
        )
    else:
        data = statement_xml(
            [
                *facts,
                *[(n, "P", "999000") for n, _c, _t in facts],
                *[(n, "ID", "777000") for n, _c, _t in facts],
            ]
        )
    statement = qs.parse_statement(data, Q, industry="ci", kind="cr")
    assert {name: statement.thousands(name) for name in CUSTOMER_ADVANCES} == expected
    for name, value in expected.items():
        assert (name in statement.elements) is (value is not None)
    if expected["advance_receipts"] is not None:
        assert statement.elements["advance_receipts"][0] == "AdvanceReceipts"
    else:
        assert statement.elements["contract_liabilities_current"][0] == (
            "CurrentContractLiabilities"
        )
    assert statement.not_applicable == []


@pytest.mark.parametrize("inline", [False, True], ids=["xml", "inline"])
def test_the_other_current_contract_liabilities_are_not_added(inline):
    """2139 其他合約負債 is a part of 2130 合約負債－流動 (1442's 2023Q4: 634,476 and
    3,693 of it; most filers file both equal): never added, never read alone."""

    facts = [
        ("ifrs-full:CurrentContractLiabilities", "I", "634476000"),
        ("tifrs-bsci-ci:OtherCurrentContractLiabilities", "I", "3693000"),
    ]
    if inline:
        data = statement_inline([(n, c, f'scale="0"|{t}') for n, c, t in facts])
    else:
        data = statement_xml(facts)
    statement = qs.parse_statement(data, Q, industry="ci", kind="cr")
    assert statement.thousands("contract_liabilities_current") == 634476.0
    only = statement_xml(
        [("tifrs-bsci-ci:OtherCurrentContractLiabilities", "I", "3693000")]
    )
    alone = qs.parse_statement(only, Q, industry="ci", kind="cr")
    assert alone.values["contract_liabilities_current"] is None
    assert "contract_liabilities_current" not in alone.elements


def test_a_missing_advance_is_null_and_one_filed_as_0_is_0():
    """The advances for share capital (預收股款) and their equivalent shares, the other
    advance receipts, unearned and deferred revenue are other lines: not read."""

    data = statement_xml(
        [
            ("ifrs:Assets", "I", "10000000"),
            ("ifrs-full:CurrentContractLiabilities", "I", "0"),
            ("tifrs-bsci-ci:AdvanceReceiptsForShareCapital", "I", "5000"),
            (
                "tifrs-bsci-ci:AdvanceReceiptsForOrdinaryShare-AdvanceReceipts",
                "I",
                "5000",
            ),
            (
                "tifrs-bsci-ci:EquivalentIssueSharesOfAdvanceReceiptsForOrdinaryShare",
                "I",
                "500",
            ),
            ("tifrs-bsci-ci:OtherAdvanceReceipts", "I", "6000"),
            ("tifrs-bsci-ci:UnearnedRevenue", "I", "7000"),
            ("tifrs-bsci-ci:DeferredRevenue", "I", "8000"),
            ("tifrs-bsci-ci:LongtermDeferredRevenue", "I", "9000"),
        ]
    )
    statement = qs.parse_statement(data, Q, industry="ci", kind="cr")
    assert statement.values["contract_liabilities_current"] == 0
    assert statement.elements["contract_liabilities_current"][0] == (
        "CurrentContractLiabilities"
    )
    for name in ("contract_liabilities_noncurrent", "advance_receipts"):
        assert statement.values[name] is None, name
        assert name not in statement.elements


@pytest.mark.parametrize(
    "industry, prefix",
    [
        ("bd", "tifrs-bsci-bd"),
        ("ins", "tifrs-bsci-ins"),
        ("mim", "tifrs-bsci-mim"),
        ("basi", "tifrs-bsci-basi"),
        ("fh", "tifrs-bsci-basi"),
    ],
)
def test_a_bank_or_holding_has_no_customer_advance_line(industry, prefix):
    """A securities firm, an insurer (its advance receipts after 2018 too) and 其他
    file them; a bank's and a holding's lines are not these (#1452 decision
    7583113940): not applicable, NULL."""

    data = statement_xml(
        [
            ("ifrs:Assets", "I", "10000"),
            (f"{prefix}:AdvanceReceipts", "I", "21000"),
            ("ifrs-full:CurrentContractLiabilities", "I", "33000"),
            ("ifrs-full:NoncurrentContractLiabilities", "I", "4000"),
        ]
    )
    statement = qs.parse_statement(data, Q, industry=industry, kind="cr")
    banking = industry in {"basi", "fh"}
    assert (set(CUSTOMER_ADVANCES) <= set(statement.not_applicable)) is banking
    assert not set(CUSTOMER_ADVANCES) & set(statement.not_applicable) or banking
    expected = (None, None, None) if banking else (33.0, 4.0, 21.0)
    assert tuple(statement.thousands(name) for name in CUSTOMER_ADVANCES) == expected
    for name in CUSTOMER_ADVANCES:
        assert (name in statement.elements) is not banking
    assert statement.thousands("total_assets") == 10.0


def test_the_advances_become_contract_liabilities_from_2018q1_for_the_same_company(
    factory, tmp_path
):
    """One company's 2017Q4 (advance receipts) and 2018Q1 (contract liabilities) rows:
    kept apart, never carried over; a rerun changes nothing."""

    q4, q1 = Quarter(2017, 4), Quarter(2018, 1)
    with factory() as db:
        item = add_instrument(db, "2330", status="active")
        add_t163sb04(db, item, 4.0, quarter=q4)
        add_t163sb04(db, item, 1.0, quarter=q1)
        db.commit()
    lines = {q4: ADVANCES_2016, q1: CONTRACT_2018}
    for quarter, eps in ((q4, "4.00"), (q1, "1.00")):
        store(
            tmp_path,
            quarter,
            archive(
                dict([company("2330", eps=eps, quarter=quarter, extra=lines[quarter])])
            ),
            page_html({"2330": ("10000", "6000")}, quarter),
        )
    result = apply(factory, tmp_path, q4, q1)
    assert result["status"] == "success", result
    assert result["changed"] == 2
    with factory() as db:
        rows = {
            row.period_end: row for row in db.scalars(select(QuarterlyStatement)).all()
        }
    old, new = rows[q4.period_end], rows[q1.period_end]
    assert (
        old.contract_liabilities_current,
        old.contract_liabilities_noncurrent,
        old.advance_receipts,
    ) == (None, None, 4567.0)
    assert old.data_json["elements"]["advance_receipts"] == ["AdvanceReceipts", "I"]
    assert (
        new.contract_liabilities_current,
        new.contract_liabilities_noncurrent,
        new.advance_receipts,
    ) == (634476.0, 12000.0, None)
    assert new.data_json["elements"]["contract_liabilities_current"] == [
        "CurrentContractLiabilities",
        "I",
    ]
    assert "advance_receipts" not in new.data_json["elements"]
    assert "contract_liabilities_current" not in old.data_json["elements"]
    assert apply(factory, tmp_path, q4, q1)["changed"] == 0


def test_the_consolidated_report_s_customer_advances_are_written(factory, tmp_path):
    with factory() as db:
        item = add_instrument(db, "2330", status="active")
        add_t163sb04(db, item, 4.0)
        db.commit()
    individual = (
        ("ifrs-full:CurrentContractLiabilities", "I", "9999000"),
        ("ifrs-full:NoncurrentContractLiabilities", "I", "8888000"),
    )
    store(
        tmp_path,
        Q,
        archive(
            dict(
                [
                    company("2330", eps="4.00", kind="ir", extra=individual),
                    company("2330", eps="4.00", extra=CONTRACT_2018),
                ]
            )
        ),
        page_html({"2330": ("10000", "6000")}),
    )
    result = apply(factory, tmp_path)
    assert result["status"] == "success", result
    with factory() as db:
        row = written(db)[("TWSE", "2330")]
        assert row.data_json["report_kind"] == "cr"
        assert {name: getattr(row, name) for name in CUSTOMER_ADVANCES} == {
            "contract_liabilities_current": 634476.0,
            "contract_liabilities_noncurrent": 12000.0,
            "advance_receipts": None,
        }


def test_the_reread_fills_the_customer_advances_and_keeps_every_other_value(
    factory, tmp_path, monkeypatch
):
    """Rows the program before #1456 wrote: the reread adds the three lines and their
    elements, every other value stays; a second reread changes nothing.  A general
    company filing none reads as before (``unchanged``); a bank's gains the three in
    ``not_applicable``, an insurer's its advance receipts (``updated``)."""

    with factory() as db:
        survivor = add_instrument(db, "2330", status="active")
        add_t163sb04(db, survivor, 4.0)
        add_instrument(db, "2475")  # delisted, no line at all
        add_instrument(db, "2837")  # a delisted bank
        add_instrument(db, "2833")  # a delisted insurer
        db.commit()
    store(
        tmp_path,
        Q,
        archive(
            dict(
                [
                    company(
                        "2330",
                        eps="4.00",
                        extra=ADVANCES_2016 + WORKING_CAPITAL_OLD + NET_INCOME,
                    ),
                    company("2475", eps="-0.31"),
                    company("2837", industry="basi", extra=ADVANCES_2016),
                    company(
                        "2833",
                        industry="ins",
                        extra=(("tifrs-bsci-ins:AdvanceReceipts", "I", "21000"),),
                    ),
                ]
            )
        ),
        page_html({"2330": ("10000", "6000")}),
    )
    other = [
        column.name
        for column in QuarterlyStatement.__table__.columns
        if column.name
        not in {*CUSTOMER_ADVANCES, "collected_at", "data_json", "raw_payload_id"}
    ]
    with monkeypatch.context() as patch:
        _old_program(patch, CUSTOMER_ADVANCES)
        first = apply(factory, tmp_path)
        assert first["status"] == "success" and first["changed"] == 4
    with factory() as db:
        rows = written(db)
        before = {
            key: {name: getattr(row, name) for name in other}
            for key, row in rows.items()
        }
        before_json = {key: row.data_json for key, row in rows.items()}
        assert all(
            getattr(row, name) is None
            for row in rows.values()
            for name in CUSTOMER_ADVANCES
        )
        assert rows[("TWSE", "2330")].accounts_payable == 5678.0
    reread = apply(factory, tmp_path)
    assert reread["status"] == "success", reread
    assert reread["changed"] == 3
    assert reread["quarters"]["2014Q2"]["updated"] == 3
    assert reread["quarters"]["2014Q2"]["unchanged"] == 1
    with factory() as db:
        rows = written(db)
        assert {
            key: {name: getattr(row, name) for name in other}
            for key, row in rows.items()
        } == before
        # data_json: only the new keys of elements and not_applicable are new.
        for key, row in rows.items():
            after = dict(row.data_json)
            old = dict(before_json[key])
            after_elements = {
                k: v
                for k, v in after.pop("elements").items()
                if k not in CUSTOMER_ADVANCES
            }
            after_na = [
                k for k in after.pop("not_applicable") if k not in CUSTOMER_ADVANCES
            ]
            assert after_elements == old.pop("elements"), key
            assert after_na == old.pop("not_applicable"), key
            assert after == old, key
        survivor = rows[("TWSE", "2330")]
        assert {name: getattr(survivor, name) for name in CUSTOMER_ADVANCES} == {
            "contract_liabilities_current": None,
            "contract_liabilities_noncurrent": None,
            "advance_receipts": 4567.0,
        }
        assert survivor.data_json["elements"]["advance_receipts"] == [
            "AdvanceReceipts",
            "I",
        ]
        delisted = rows[("TWSE", "2475")]
        assert all(getattr(delisted, name) is None for name in CUSTOMER_ADVANCES)
        bank = rows[("TWSE", "2837")]
        assert all(getattr(bank, name) is None for name in CUSTOMER_ADVANCES)
        assert set(CUSTOMER_ADVANCES) <= set(bank.data_json["not_applicable"])
        insurer = rows[("TWSE", "2833")]
        assert insurer.advance_receipts == 21.0
        assert not set(CUSTOMER_ADVANCES) & set(insurer.data_json["not_applicable"])
    groups = reread["quarters"]["2014Q2"]["groups"]
    # 2475 and the insurer: the bank's are not applicable.
    assert {
        name: groups["delisted"]["missing"].get(name) for name in CUSTOMER_ADVANCES
    } == {
        "contract_liabilities_current": 2,
        "contract_liabilities_noncurrent": 2,
        "advance_receipts": 1,
    }
    again = apply(factory, tmp_path)
    assert again["changed"] == 0 and again["quarters"]["2014Q2"]["unchanged"] == 4


# --- #1456 decision 7607304563: the advance receipts' 2018 name ---------------------------------

# 1102's 2023Q4: 2310 預收款項 33,152 beside 2130 合約負債－流動 672,297 (thousand).
ADVANCES_2018 = (
    ("ifrs-full:CurrentContractLiabilities", "I", "672297000"),
    ("ifrs-full:CurrentAdvances", "I", "33152000"),
)


@pytest.mark.parametrize("industry", ["ci", "bd", "mim"])
@pytest.mark.parametrize("inline", [False, True], ids=["xml", "inline"])
def test_from_2018_the_advance_receipts_are_current_advances_beside_the_contract_liabilities(
    industry, inline
):
    """Two lines with two values (2310／214150／2320 and 2130), each its own column; the
    year before's end, a dimension and the year to date are not read."""

    if inline:
        data = statement_inline(
            [(n, c, f'scale="0"|{t}') for n, c, t in ADVANCES_2018]
            + [(n, "Y", 'scale="0"|888000') for n, _c, _t in ADVANCES_2018]
        )
    else:
        data = statement_xml(
            [
                *ADVANCES_2018,
                *[(n, "P", "75912000") for n, _c, _t in ADVANCES_2018],
                *[(n, "ID", "777000") for n, _c, _t in ADVANCES_2018],
            ]
        )
    statement = qs.parse_statement(data, Q, industry=industry, kind="cr")
    assert {name: statement.thousands(name) for name in CUSTOMER_ADVANCES} == {
        "contract_liabilities_current": 672297.0,
        "contract_liabilities_noncurrent": None,
        "advance_receipts": 33152.0,
    }
    assert statement.elements["advance_receipts"] == ["CurrentAdvances", "I"]
    assert statement.elements["contract_liabilities_current"][0] == (
        "CurrentContractLiabilities"
    )
    assert not set(CUSTOMER_ADVANCES) & set(statement.not_applicable)


@pytest.mark.parametrize("inline", [False, True], ids=["xml", "inline"])
def test_a_member_filing_only_current_advances_has_its_advance_receipts(inline):
    """1213's 2023Q4: 預收款項 1,881 and no contract liabilities; the parts under 2310
    (2313 遞延收入, 2315 其他預收款) and 預付貨款 (an asset) are not read."""

    facts = [
        ("ifrs-full:CurrentAdvances", "I", "1881000"),
        ("tifrs-bsci-ci:DeferredRevenue", "I", "1000000"),
        ("tifrs-bsci-ci:OtherAdvanceReceipts", "I", "881000"),
        ("ifrs-full:CurrentAdvancesToSuppliers", "I", "5000000"),
    ]
    if inline:
        data = statement_inline([(n, c, f'scale="0"|{t}') for n, c, t in facts])
    else:
        data = statement_xml(facts)
    statement = qs.parse_statement(data, Q, industry="ci", kind="cr")
    assert statement.thousands("advance_receipts") == 1881.0
    assert statement.elements["advance_receipts"][0] == "CurrentAdvances"
    for name in ("contract_liabilities_current", "contract_liabilities_noncurrent"):
        assert statement.values[name] is None and name not in statement.elements


@pytest.mark.parametrize("inline", [False, True], ids=["xml", "inline"])
def test_both_advance_names_filed_equal_keep_one_and_unequal_are_unreadable(inline):
    """No member of the eight quarters scanned files both; if one does: equal, the
    first name's; not equal, a MemberError (an unreadable member, never a guess)."""

    def parse(second):
        facts = [
            ("tifrs-bsci-ci:AdvanceReceipts", "I", "4567000"),
            ("ifrs-full:CurrentAdvances", "I", second),
        ]
        if inline:
            data = statement_inline([(n, c, f'scale="0"|{t}') for n, c, t in facts])
        else:
            data = statement_xml(facts)
        return qs.parse_statement(data, Q, industry="ci", kind="cr")

    equal = parse("4567000")
    assert equal.thousands("advance_receipts") == 4567.0
    assert equal.elements["advance_receipts"][0] == "AdvanceReceipts"
    with pytest.raises(qs.MemberError, match="advance_receipts names disagree"):
        parse("33152000")


@pytest.mark.parametrize("industry", ["basi", "fh"])
def test_a_bank_or_holding_s_current_advances_are_not_applicable(industry):
    """Not filed by a bank or a holding in the scan; if one were, still not applicable,
    and two different values are not a MemberError there."""

    data = statement_xml(
        [
            ("ifrs:Assets", "I", "10000"),
            ("tifrs-bsci-basi:AdvanceReceipts", "I", "21000"),
            ("ifrs-full:CurrentAdvances", "I", "33000"),
        ]
    )
    statement = qs.parse_statement(data, Q, industry=industry, kind="cr")
    assert set(CUSTOMER_ADVANCES) <= set(statement.not_applicable)
    assert statement.values["advance_receipts"] is None
    assert "advance_receipts" not in statement.elements


def test_the_reread_adds_current_advances_and_keeps_every_other_value(
    factory, tmp_path, monkeypatch
):
    """Rows #1456's first program wrote (AdvanceReceipts only): the reread adds the 2018
    advance receipts and their element, every other value and key stays; a company
    without CurrentAdvances and a bank are ``unchanged``; a second reread changes
    nothing."""

    with factory() as db:
        survivor = add_instrument(db, "2330", status="active")
        add_t163sb04(db, survivor, 4.0)
        add_instrument(db, "2475")  # delisted, CurrentAdvances only
        add_instrument(db, "2476")  # delisted, contract liabilities only
        add_instrument(db, "2837")  # a delisted bank
        db.commit()
    store(
        tmp_path,
        Q,
        archive(
            dict(
                [
                    company(
                        "2330", eps="4.00", extra=ADVANCES_2018 + WORKING_CAPITAL_OLD
                    ),
                    company(
                        "2475",
                        eps="-0.31",
                        extra=(("ifrs-full:CurrentAdvances", "I", "1881000"),),
                    ),
                    company("2476", eps="0.50", extra=CONTRACT_2018),
                    company(
                        "2837",
                        industry="basi",
                        extra=(("ifrs-full:CurrentAdvances", "I", "21000"),),
                    ),
                ]
            )
        ),
        page_html({"2330": ("10000", "6000")}),
    )
    with monkeypatch.context() as patch:
        fields = dict(qs.FIELDS)
        fields["advance_receipts"] = (qs.INSTANT, ("AdvanceReceipts",))
        patch.setattr(qs, "FIELDS", fields)
        patch.setattr(
            qs,
            "_WANTED",
            {n for _c, names in fields.values() for n in names}
            | set(qs.FALLBACKS.values()),
        )
        patch.setattr(
            qs,
            "_SLOTS",
            {(n, c) for c, names in fields.values() for n in names}
            | {(element, fields[name][0]) for name, element in qs.FALLBACKS.items()},
        )
        first = apply(factory, tmp_path)
        assert first["status"] == "success" and first["changed"] == 4
    with factory() as db:
        rows = written(db)
        before = {
            key: {
                column.name: getattr(row, column.name)
                for column in QuarterlyStatement.__table__.columns
                if column.name
                not in {
                    "advance_receipts",
                    "collected_at",
                    "data_json",
                    "raw_payload_id",
                }
            }
            for key, row in rows.items()
        }
        before_json = {key: row.data_json for key, row in rows.items()}
        assert all(row.advance_receipts is None for row in rows.values())
    reread = apply(factory, tmp_path)
    assert reread["status"] == "success", reread
    assert reread["quarters"]["2014Q2"]["unreadable"] == 0
    assert reread["changed"] == 2
    assert reread["quarters"]["2014Q2"]["updated"] == 2
    assert reread["quarters"]["2014Q2"]["unchanged"] == 2
    with factory() as db:
        rows = written(db)
        for key, row in rows.items():
            assert {name: getattr(row, name) for name in before[key]} == before[key], (
                key
            )
            after = dict(row.data_json)
            old = dict(before_json[key])
            elements = {
                k: v
                for k, v in after.pop("elements").items()
                if k != "advance_receipts"
            }
            assert elements == old.pop("elements"), key
            assert after == old, key
        assert rows[("TWSE", "2330")].advance_receipts == 33152.0
        assert rows[("TWSE", "2330")].contract_liabilities_current == 672297.0
        assert rows[("TWSE", "2330")].data_json["elements"]["advance_receipts"] == [
            "CurrentAdvances",
            "I",
        ]
        assert rows[("TWSE", "2475")].advance_receipts == 1881.0
        assert rows[("TWSE", "2476")].advance_receipts is None
        assert rows[("TWSE", "2837")].advance_receipts is None
        assert "advance_receipts" in rows[("TWSE", "2837")].data_json["not_applicable"]
    again = apply(factory, tmp_path)
    assert again["changed"] == 0 and again["quarters"]["2014Q2"]["unchanged"] == 4


# --- #1463: property, plant and equipment, and investment property ----------------------------

# 2013–2017's IASB namespace (``ifrs``) and 2018's (``ifrs-full``): the same local names.
REAL_ESTATE_2016 = (
    ("ifrs:PropertyPlantAndEquipment", "I", "2345678000"),
    ("ifrs:InvestmentProperty", "I", "345000"),
)
# A bank's cost line (tifrs-bsci-basi) beside the net total: 2801's 2023Q4 files
# 13,872,697 and 711,791 thousand.
BANK_COST_LINE = (("tifrs-bsci-basi:InvestmentProperty", "I", "711791000"),)


@pytest.mark.parametrize("inline", [False, True], ids=["xml", "inline"])
def test_the_two_real_estate_totals_are_read_at_the_quarter_end(inline):
    # The year before's end (P), a dimension (ID) and the year to date (Y) are other
    # numbers, not read.
    if inline:
        facts = [
            ("ifrs-full:PropertyPlantAndEquipment", "I", 'scale="3"|985226'),
            ("ifrs-full:InvestmentProperty", "I", 'scale="3"|12345'),
            ("ifrs-full:PropertyPlantAndEquipment", "Y", 'scale="3"|1'),
            ("ifrs-full:InvestmentProperty", "Y", 'scale="3"|2'),
        ]
        data = statement_inline(facts, Quarter(2024, 3))
        quarter = Quarter(2024, 3)
    else:
        data = statement_xml(
            [
                ("ifrs:PropertyPlantAndEquipment", "I", "985226000"),
                ("ifrs:InvestmentProperty", "I", "12345000"),
                ("ifrs:PropertyPlantAndEquipment", "P", "913957000"),
                ("ifrs:InvestmentProperty", "P", "999000"),
                ("ifrs:PropertyPlantAndEquipment", "ID", "777000"),
                ("ifrs:InvestmentProperty", "ID", "777000"),
            ]
        )
        quarter = Q
    statement = qs.parse_statement(data, quarter, industry="ci", kind="cr")
    assert {name: statement.thousands(name) for name in REAL_ESTATE} == {
        "ppe": 985226.0,
        "investment_property": 12345.0,
    }
    assert statement.elements["ppe"][0] == "PropertyPlantAndEquipment"
    assert statement.elements["investment_property"][0] == "InvestmentProperty"
    assert statement.not_applicable == []


@pytest.mark.parametrize(
    "facts, expected",
    [
        # 2013–2017: tifrs-bsci-bd's own total; its breakdown lines are not read.
        (
            (
                ("tifrs-bsci-bd:PropertyAndEquipment", "I", "456789000"),
                ("tifrs-bsci-bd:PropertyAndEquipmentOthersNet", "I", "1000"),
                ("ifrs:InvestmentProperty", "I", "9876000"),
                ("tifrs-bsci-bd:InvestmentPropertyLandNet", "I", "2000"),
            ),
            (456789.0, "PropertyAndEquipment", 9876.0),
        ),
        # 2018 on: the IASB name, as every other format.
        (
            (("ifrs-full:PropertyPlantAndEquipment", "I", "456789000"),),
            (456789.0, "PropertyPlantAndEquipment", None),
        ),
    ],
    ids=["2013-2017", "2018"],
)
def test_a_securities_firm_s_property_and_equipment_is_its_ppe(facts, expected):
    statement = qs.parse_statement(
        statement_xml(list(facts)), Q, industry="bd", kind="cr"
    )
    ppe, element, investment = expected
    assert statement.thousands("ppe") == ppe
    assert statement.elements["ppe"][0] == element
    assert statement.thousands("investment_property") == investment
    assert ("investment_property" in statement.elements) is (investment is not None)
    assert not {"ppe", "investment_property"} & set(statement.not_applicable)


def test_the_iasb_name_is_read_before_a_securities_firm_s_own():
    """No member of the six quarters read files both; the first name is kept."""

    data = statement_xml(
        [
            ("ifrs-full:PropertyPlantAndEquipment", "I", "100000"),
            ("tifrs-bsci-bd:PropertyAndEquipment", "I", "200000"),
        ]
    )
    statement = qs.parse_statement(data, Q, industry="bd", kind="cr")
    assert statement.thousands("ppe") == 100.0
    assert statement.elements["ppe"][0] == "PropertyPlantAndEquipment"


@pytest.mark.parametrize("industry", ["basi", "fh", "ins", "mim"])
@pytest.mark.parametrize("inline", [False, True], ids=["xml", "inline"])
def test_a_bank_s_cost_line_is_not_its_investment_property(industry, inline):
    """Every format has both totals.  A bank's (and 2016Q4's 2884) tifrs
    InvestmentProperty is the cost line, another number: not read, so the member is
    not unreadable for two different facts of one name."""

    if inline:
        data = statement_inline(
            [
                ("ifrs-full:PropertyPlantAndEquipment", "I", 'scale="3"|21047700'),
                ("ifrs-full:InvestmentProperty", "I", 'scale="3"|13872697'),
                ("tifrs-bsci-basi:InvestmentProperty", "I", 'scale="3"|711791'),
                ("tifrs-bsci-basi:PropertyPlantAndEquipment", "I", 'scale="3"|5'),
            ]
        )
    else:
        data = statement_xml(
            [
                ("ifrs:PropertyPlantAndEquipment", "I", "21047700000"),
                ("ifrs:InvestmentProperty", "I", "13872697000"),
                *BANK_COST_LINE,
                ("tifrs-bsci-basi:PropertyPlantAndEquipment", "I", "5000"),
            ]
        )
    statement = qs.parse_statement(data, Q, industry=industry, kind="cr")
    assert statement.thousands("ppe") == 21047700.0
    assert statement.thousands("investment_property") == 13872697.0
    assert not {"ppe", "investment_property"} & set(statement.not_applicable)
    # Only the cost line: NULL, never the cost.
    alone = qs.parse_statement(
        statement_xml(list(BANK_COST_LINE)), Q, industry=industry, kind="cr"
    )
    assert alone.values["investment_property"] is None
    assert "investment_property" not in alone.elements


def test_a_missing_total_is_null_one_filed_as_0_is_0_and_the_parts_are_not_read():
    """Land and Buildings on the face, the breakdowns, right-of-use assets, the fair
    value and the notes' text block are other lines (decision 7587052223)."""

    data = statement_xml(
        [
            ("ifrs:Assets", "I", "10000000"),
            ("ifrs:InvestmentProperty", "I", "0"),
            ("ifrs:Land", "I", "1000"),
            ("ifrs:Buildings", "I", "2000"),
            ("tifrs-bsci-ci:LandCost", "I", "3000"),
            ("tifrs-bsci-ci:InvestmentPropertyLand", "I", "4000"),
            ("tifrs-bsci-ci:InvestmentPropertyBuildings", "I", "5000"),
            ("ifrs-full:RightofuseAssets", "I", "6000"),
            ("tifrs-bsci-ci:AccumulatedChangesInFairValueInvestmentProperty", "I", "7"),
            ("tifrs-notes:PropertyPlantAndEquipment", "I", "8000"),
            ("tifrs-SCF:AcquisitionOfPropertyPlantAndEquipment", "Y", "-9000"),
        ]
    )
    statement = qs.parse_statement(data, Q, industry="ci", kind="cr")
    assert statement.values["investment_property"] == 0
    assert statement.elements["investment_property"][0] == "InvestmentProperty"
    assert statement.values["ppe"] is None and "ppe" not in statement.elements
    assert statement.thousands("capex_ytd") == -9.0


def test_the_consolidated_report_s_real_estate_is_written(factory, tmp_path):
    with factory() as db:
        item = add_instrument(db, "2330", status="active")
        add_t163sb04(db, item, 4.0)
        db.commit()
    individual = (
        ("ifrs:PropertyPlantAndEquipment", "I", "9999000"),
        ("ifrs:InvestmentProperty", "I", "8888000"),
    )
    store(
        tmp_path,
        Q,
        archive(
            dict(
                [
                    company("2330", eps="4.00", kind="ir", extra=individual),
                    company("2330", eps="4.00", extra=REAL_ESTATE_2016),
                ]
            )
        ),
        page_html({"2330": ("10000", "6000")}),
    )
    result = apply(factory, tmp_path)
    assert result["status"] == "success", result
    with factory() as db:
        row = written(db)[("TWSE", "2330")]
        assert row.data_json["report_kind"] == "cr"
        assert (row.ppe, row.investment_property) == (2345678.0, 345.0)
        assert row.data_json["elements"]["ppe"] == ["PropertyPlantAndEquipment", "I"]


def test_the_reread_fills_the_real_estate_and_keeps_every_other_value(
    factory, tmp_path, monkeypatch
):
    """Rows the program before #1463 wrote: the reread adds the two totals and their
    elements, every other value stays; a second reread changes nothing.  A company
    filing neither reads as before (``unchanged``); a bank with the cost line beside
    the total gets the total (``updated``, never ``unreadable``)."""

    with factory() as db:
        survivor = add_instrument(db, "2330", status="active")
        add_t163sb04(db, survivor, 4.0)
        add_instrument(db, "2475")  # delisted, no line at all
        add_instrument(db, "2837")  # a delisted bank
        add_instrument(db, "6005")  # a delisted securities firm, 2013–2017's name
        db.commit()
    store(
        tmp_path,
        Q,
        archive(
            dict(
                [
                    company(
                        "2330",
                        eps="4.00",
                        extra=REAL_ESTATE_2016
                        + ADVANCES_2016
                        + WORKING_CAPITAL_OLD
                        + NET_INCOME,
                    ),
                    company("2475", eps="-0.31"),
                    company(
                        "2837",
                        industry="basi",
                        extra=(
                            ("ifrs:PropertyPlantAndEquipment", "I", "21047700000"),
                            ("ifrs:InvestmentProperty", "I", "13872697000"),
                            *BANK_COST_LINE,
                        ),
                    ),
                    company(
                        "6005",
                        industry="bd",
                        extra=(
                            ("tifrs-bsci-bd:PropertyAndEquipment", "I", "456789000"),
                        ),
                    ),
                ]
            )
        ),
        page_html({"2330": ("10000", "6000")}),
    )
    other = [
        column.name
        for column in QuarterlyStatement.__table__.columns
        if column.name
        not in {*REAL_ESTATE, "collected_at", "data_json", "raw_payload_id"}
    ]
    with monkeypatch.context() as patch:
        _old_program(patch, REAL_ESTATE)
        first = apply(factory, tmp_path)
        assert first["status"] == "success" and first["changed"] == 4
    with factory() as db:
        rows = written(db)
        before = {
            key: {name: getattr(row, name) for name in other}
            for key, row in rows.items()
        }
        before_json = {key: row.data_json for key, row in rows.items()}
        assert all(
            getattr(row, name) is None for row in rows.values() for name in REAL_ESTATE
        )
        assert rows[("TWSE", "2330")].advance_receipts == 4567.0
    reread = apply(factory, tmp_path)
    assert reread["status"] == "success", reread
    quarter = reread["quarters"]["2014Q2"]
    assert reread["changed"] == 3
    assert quarter["updated"] == 3 and quarter["unchanged"] == 1
    assert quarter["unreadable"] == 0
    with factory() as db:
        rows = written(db)
        assert {
            key: {name: getattr(row, name) for name in other}
            for key, row in rows.items()
        } == before
        # data_json: only the new keys of elements are new; not_applicable as it was.
        for key, row in rows.items():
            after = dict(row.data_json)
            old = dict(before_json[key])
            after_elements = {
                k: v for k, v in after.pop("elements").items() if k not in REAL_ESTATE
            }
            assert after_elements == old.pop("elements"), key
            assert after == old, key
        assert {
            key: (row.ppe, row.investment_property) for key, row in rows.items()
        } == {
            ("TWSE", "2330"): (2345678.0, 345.0),
            ("TWSE", "2475"): (None, None),
            ("TWSE", "2837"): (21047700.0, 13872697.0),
            ("TWSE", "6005"): (456789.0, None),
        }
        assert rows[("TWSE", "6005")].data_json["elements"]["ppe"] == [
            "PropertyAndEquipment",
            "I",
        ]
        assert "ppe" not in rows[("TWSE", "2475")].data_json["elements"]
    missing = quarter["groups"]["delisted"]["missing"]
    # 2475 has neither; the securities firm no investment property.
    assert (missing.get("ppe"), missing.get("investment_property")) == (1, 2)
    again = apply(factory, tmp_path)
    assert again["changed"] == 0 and again["quarters"]["2014Q2"]["unchanged"] == 4


# --- #1140: the migration --------------------------------------------------------------------

DEBT_REVISION = "0050_quarterly_statement_debt"
NEW_COLUMNS = [*DEBT_FIELDS, "net_income_ytd", "net_income_parent_ytd"]


def _alembic(engine):
    from alembic.config import Config

    from app import migrations

    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    return config


def _insert_old_row(engine):
    """One instrument, raw payload and 0042 row (the fifteen amounts only)."""

    with engine.begin() as connection:
        connection.exec_driver_sql(
            "INSERT INTO instruments (id, market, exchange, symbol, name, "
            "instrument_type, is_watchlisted, status, created_at) VALUES "
            "(1, 'TW', 'TWSE', '2330', '台積電', 'stock', 0, 'active', "
            "'2026-11-11 10:00:00')"
        )
        connection.exec_driver_sql(
            "INSERT INTO raw_payloads (id, source, endpoint, payload_path, sha256, "
            "data_as_of, collected_at) VALUES (1, 'mops_tifrs_zip', 'u', 'p', 'x', "
            "'2014Q2', '2026-11-16 03:00:00')"
        )
        connection.exec_driver_sql(
            "INSERT INTO quarterly_statements (id, instrument_id, period_end, "
            "fiscal_period, announcement_date, total_assets, equity_total, source, "
            "raw_payload_id, data_as_of, collected_at, data_json) VALUES "
            "(1, 1, '2014-06-30', 'Q2', '2014-08-14', 10000, 6000, 'mops_tifrs_zip', "
            "1, '2014-06-30', '2026-11-27 03:00:00', '{}')"
        )


def _statement_table(path):
    import sqlite3

    with sqlite3.connect(path) as connection:
        columns = {
            row[1]: row
            for row in connection.execute("PRAGMA table_info(quarterly_statements)")
        }
        old = [name for name in columns if name not in NEW_COLUMNS]
        rows = connection.execute(
            f"SELECT {', '.join(old)} FROM quarterly_statements ORDER BY id"
        ).fetchall()
        new = [name for name in NEW_COLUMNS if name in columns]
        values = (
            connection.execute(
                f"SELECT {', '.join(new)} FROM quarterly_statements ORDER BY id"
            ).fetchall()
            if new
            else None
        )
        checks = (
            connection.execute("PRAGMA integrity_check").fetchall(),
            connection.execute("PRAGMA foreign_key_check").fetchall(),
        )
    return columns, rows, values, checks


def _assert_new_columns(columns):
    for name in NEW_COLUMNS:
        assert columns[name][2] == "FLOAT", name
        assert columns[name][3] == 0, name  # nullable
        assert columns[name][4] is None, name  # no default: NULL, never 0


def _old_table(engine, config):
    """A 0042 database as it was: at head, then down to 0042 (0001 builds tables from
    today's models, so an upgrade straight to 0042 already has the new columns)."""

    from alembic import command

    from app.migration_revisions import REVISIONS

    command.upgrade(config, DEBT_REVISION)
    command.downgrade(config, REVISIONS[REVISIONS.index(DEBT_REVISION) - 1])
    _insert_old_row(engine)


def test_the_migration_adds_the_columns_goes_down_and_up_keeping_every_row(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command

    from app.migration_revisions import REVISIONS

    previous = REVISIONS[REVISIONS.index(DEBT_REVISION) - 1]
    path = tmp_path / "debt.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = _alembic(engine)
    try:
        # From the old revision with a stored row.
        _old_table(engine, config)
        before_columns, before_rows, before_values, _checks = _statement_table(path)
        assert before_values is None and not set(NEW_COLUMNS) & set(before_columns)
        assert len(before_rows) == 1
        command.upgrade(config, DEBT_REVISION)
        columns, rows, values, checks = _statement_table(path)
        _assert_new_columns(columns)
        assert rows == before_rows
        assert values == [(None,) * len(NEW_COLUMNS)]
        assert checks == ([("ok",)], [])
        # Down drops only the new columns and keeps the row.
        command.downgrade(config, previous)
        down_columns, down_rows, down_values, down_checks = _statement_table(path)
        assert set(down_columns) == set(before_columns)
        assert down_rows == before_rows and down_values is None
        assert down_checks == ([("ok",)], [])
        command.upgrade(config, DEBT_REVISION)
        up_columns, up_rows, up_values, up_checks = _statement_table(path)
        _assert_new_columns(up_columns)
        assert up_rows == before_rows and up_values == values
        assert up_checks == ([("ok",)], [])
    finally:
        engine.dispose()


def test_the_fallback_adds_the_columns_to_an_old_table(tmp_path, monkeypatch):
    """Without Alembic, ``init-db`` from a 0042 database adds them (app.migrations)."""

    pytest.importorskip("alembic")
    import sqlite3

    from app import migrations

    path = tmp_path / "fallback.db"
    engine = create_engine(f"sqlite:///{path.as_posix()}")
    enable_sqlite_foreign_keys(engine)
    try:
        _old_table(engine, _alembic(engine))
        before, before_rows, _values, _checks = _statement_table(path)
        assert not set(NEW_COLUMNS) & set(before) and len(before_rows) == 1
        monkeypatch.setattr(migrations, "ALEMBIC_CONFIG_PATH", tmp_path / "absent.ini")
        upgrade_database(engine)
    finally:
        engine.dispose()
    columns, rows, values, checks = _statement_table(path)
    _assert_new_columns(columns)
    assert rows == before_rows and values == [(None,) * len(NEW_COLUMNS)]
    assert checks == ([("ok",)], [])
    with sqlite3.connect(path) as connection:
        assert (DEBT_REVISION,) in connection.execute(
            "SELECT version FROM schema_migrations"
        ).fetchall()


def test_a_new_database_has_the_columns_by_either_path(tmp_path, monkeypatch):
    from app import migrations

    for name, absent in (("alembic.db", False), ("fallback.db", True)):
        if absent:
            monkeypatch.setattr(
                migrations, "ALEMBIC_CONFIG_PATH", tmp_path / "absent.ini"
            )
        path = tmp_path / name
        engine = create_engine(f"sqlite:///{path.as_posix()}")
        enable_sqlite_foreign_keys(engine)
        try:
            upgrade_database(engine)
        finally:
            engine.dispose()
        columns, rows, _values, checks = _statement_table(path)
        _assert_new_columns(columns)
        assert rows == [] and checks == ([("ok",)], [])


# --- commands -----------------------------------------------------------------------------


def _cli(monkeypatch, argv):
    import sys

    import worker.cli as cli_module

    monkeypatch.setattr(sys, "argv", ["worker.cli", *argv])
    try:
        cli_module.main()
    except SystemExit as exc:
        return exc.code
    return 0


APPLY_ARGV = [
    "fundamentals",
    "statements-apply",
    "--start",
    "2014Q2",
    "--end",
    "2014Q2",
]


@pytest.mark.parametrize("dry_run", [False, True])
def test_apply_refuses_without_the_research_marker(
    monkeypatch, tmp_path, capsys, dry_run
):
    import worker.cli as cli_module

    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr(cli_module, "DB_PATH", tmp_path / "stock.db")

    def never(*args, **kwargs):
        raise AssertionError("no session without the research marker")

    monkeypatch.setattr(cli_module, "run_statements_apply", never)
    argv = APPLY_ARGV + ["--dir", str(tmp_path)] + (["--dry-run"] if dry_run else [])
    assert _cli(monkeypatch, argv) == 2
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "refused" and "research-db.json" in out["error"]


def test_apply_holds_maintenance_mode_and_a_dry_run_does_not(monkeypatch, tmp_path):
    import argparse

    import worker.cli as cli_module

    def args(dry_run):
        return argparse.Namespace(
            command="fundamentals",
            fundamentals_command="statements-apply",
            dry_run=dry_run,
        )

    assert (
        cli_module.maintenance_guarded(args(False)) == "fundamentals statements-apply"
    )
    assert cli_module.maintenance_guarded(args(True)) is None
    fetch = argparse.Namespace(
        command="fundamentals", fundamentals_command="statements-check-fetch"
    )
    assert cli_module.maintenance_guarded(fetch) is None
    assert cli_module.backfill_command(fetch) == "fundamentals statements-check-fetch"
    assert cli_module.research_command_refusal(fetch) is None


def test_the_cli_parses_both_commands(monkeypatch, tmp_path):
    import worker.cli as cli_module

    (tmp_path / "stock.db").write_bytes(b"")
    (tmp_path / "research-db.json").write_text('{"purpose": "research_history"}')
    monkeypatch.setattr(cli_module, "DB_PATH", tmp_path / "stock.db")
    seen = {}
    monkeypatch.setattr(
        cli_module,
        "run_check_fetch",
        lambda *a: seen.setdefault("fetch", a) and {"status": "success"},
    )
    monkeypatch.setattr(
        cli_module,
        "run_statements_apply",
        lambda *a, **k: seen.setdefault("apply", (a, k)) and {"status": "success"},
    )
    base = ["--start", "2013Q1", "--end", "2026Q3", "--dir", "/x"]
    assert _cli(monkeypatch, ["fundamentals", "statements-check-fetch", *base]) == 0
    argv = ["fundamentals", "statements-apply", *base, "--dry-run"]
    assert _cli(monkeypatch, argv) == 0
    assert seen["fetch"] == ("/x", "2013Q1", "2026Q3")
    assert seen["apply"] == (
        ("/x", "2013Q1", "2026Q3"),
        {"dry_run": True, "exclude_file": None},
    )


def _xbrl_insurer(factory, tmp_path, quarter, stored_format):
    """xbrl-apply on a delisted insurer and a listed one t163sb04 has as STORED_FORMAT."""

    with factory() as db:
        listed = add_instrument(db, "2823", status="active")
        db.add(
            FundamentalSnapshot(
                instrument_id=listed.id,
                period_end=quarter.period_end,
                fiscal_period=f"Q{quarter.quarter}",
                announcement_date=quarter.period_end,
                eps=1.0,
                data_json={"report_format": stored_format},
                source=qx.T163SB04_SOURCE,
                data_as_of=quarter.period_end.isoformat(),
            )
        )
        gone = add_instrument(db, "2833", bars=())
        db.add(
            MarketBar(
                instrument_id=gone.id,
                trading_date=quarter.period_end + timedelta(days=10),
                open=10,
                high=10,
                low=10,
                close=10,
                adj_close=10,
                volume=1000,
            )
        )
        db.commit()
    members = dict(
        [
            company("2823", eps="1.00", industry="ins", quarter=quarter),
            company("2833", eps="0.50", industry="ins", quarter=quarter),
        ]
    )
    store(tmp_path, quarter, archive(members))
    with factory() as db:
        return qx.apply_archives(db, tmp_path, quarter, quarter)


def test_xbrl_apply_before_2026_still_checks_insurers_as_the_legacy_format(
    factory, tmp_path
):
    first = _xbrl_insurer(factory, tmp_path, Q, "insurance_legacy")
    assert first["status"] == "success", first
    assert first["quarters"]["2014Q2"]["inserted"] == 1
    with factory() as db:
        row = db.scalar(
            select(FundamentalSnapshot).where(FundamentalSnapshot.source == qx.SOURCE)
        )
        assert row.data_json["report_format"] == "insurance_legacy"
    with factory() as db:
        again = qx.apply_archives(db, tmp_path, Q, Q)
    assert again["status"] == "success"
    assert again["quarters"]["2014Q2"]["inserted"] == 0
    assert again["quarters"]["2014Q2"]["unchanged"] == 1


@pytest.mark.parametrize(
    "stored_format, status", [("insurance", "success"), ("insurance_legacy", "failed")]
)
def test_xbrl_apply_from_2026_checks_insurers_as_ifrs17(
    factory, tmp_path, stored_format, status
):
    result = _xbrl_insurer(factory, tmp_path, Quarter(2026, 1), stored_format)
    assert result["status"] == status, result


def test_too_many_eps_differences_stop(factory, tmp_path):
    with factory() as db:
        survivor = add_instrument(db, "2330", status="active")
        add_t163sb04(db, survivor, 4.0)
        other = add_instrument(db, "6005", status="active")
        add_t163sb04(db, other, 9.9)
        db.commit()
    store(
        tmp_path,
        Q,
        archive(dict([company("2330", eps="4.00"), company("6005", eps="1.00")])),
        page_html({"2330": ("10000", "6000")}),
    )
    result = apply(factory, tmp_path)
    assert result["status"] == "failed" and "eps different 1" in result["aborted"]
    with factory() as db:
        assert written(db) == {}


def test_a_quarter_with_no_income_row_to_compare_stops(factory, tmp_path):
    with factory() as db:
        add_instrument(db, "2475")
        db.commit()
    store(
        tmp_path,
        Q,
        archive(dict([company("2475"), company("2330")])),
        page_html({"2330": ("10000", "6000")}),
    )
    result = apply(factory, tmp_path)
    assert result["status"] == "failed"
    assert "t163sb04／snapshot" in result["aborted"]


def test_post_once_asks_once_and_refuses_anything_but_200(monkeypatch):
    throttled, posted = [], []
    monkeypatch.setattr(sources, "_throttle_official_host", throttled.append)

    class Answer:
        def __init__(self, status):
            self.status_code, self.text = status, "<html>page</html>"

    answers = iter([Answer(503), Answer(200)])

    def post(url, **kwargs):
        posted.append(kwargs["data"])
        return next(answers)

    monkeypatch.setattr(qs.httpx, "post", post)
    form = {"TYPEK": "sii"}
    with pytest.raises(OfficialDataError, match="HTTP 503"):
        qs.post_once(qs.CHECK_ENDPOINT, form)
    assert posted == [form] and throttled == [qs.CHECK_ENDPOINT]
    assert qs.post_once(qs.CHECK_ENDPOINT, form) == "<html>page</html>"
    assert len(posted) == 2


# --- availability: a foreign issuer's Q2 (#1101) -----------------------------------------


@pytest.mark.parametrize(
    "quarter, foreign_day, domestic_day",
    [
        # Before 2021 a foreign issuer's Q2 is due with everyone's, 8/14.
        (Quarter(2020, 2), date(2020, 8, 14), date(2020, 8, 14)),
        # From 2021 it is 8/31; 8/14/2021 was a Saturday, so the others' is 8/16.
        (Quarter(2021, 2), date(2021, 8, 31), date(2021, 8, 16)),
        # 8/31/2024 was a Saturday: moved to the next session.
        (Quarter(2024, 2), date(2024, 9, 2), date(2024, 8, 14)),
    ],
)
def test_a_foreign_issuer_s_q2_is_available_on_its_own_deadline(
    factory, tmp_path, quarter, foreign_day, domestic_day
):
    with factory() as db:
        for symbol, name in (("8427", "基勝-KY"), ("1234", "國內")):
            item = Instrument(
                market="TW",
                exchange="TWSE",
                symbol=symbol,
                name=name,
                instrument_type="stock",
                status="delisted",
            )
            db.add(item)
            db.flush()
            db.add(
                MarketBar(
                    instrument_id=item.id,
                    trading_date=quarter.period_end + timedelta(days=10),
                    open=10,
                    high=10,
                    low=10,
                    close=10,
                    adj_close=10,
                    volume=1000,
                )
            )
        survivor = add_instrument(db, "2330", status="active")
        add_t163sb04(db, survivor, 4.0, quarter=quarter)
        db.commit()
    store(
        tmp_path,
        quarter,
        archive(
            dict(
                company(symbol, eps=eps, quarter=quarter)
                for symbol, eps in (
                    ("8427", "1.00"),
                    ("1234", "2.00"),
                    ("2330", "4.00"),
                )
            )
        ),
        page_html({"2330": ("10000", "6000")}, quarter),
    )
    result = apply(factory, tmp_path, quarter, quarter)
    assert result["status"] == "success", result
    with factory() as db:
        rows = written(db)
    foreign = rows[("TWSE", "8427")]
    assert foreign.announcement_date == foreign_day
    assert foreign.data_json["statutory_deadline"] == foreign_day.isoformat()
    for symbol in ("1234", "2330"):
        row = rows[("TWSE", symbol)]
        assert row.announcement_date == domestic_day
        assert "deadline_rule" not in row.data_json
        assert "foreign_issuer_basis" not in row.data_json
    if quarter.year >= 2021:
        assert foreign.data_json["deadline_rule"] == qf.FOREIGN_RULE
        assert foreign.data_json["foreign_issuer_basis"] == fi.BASIS_NAME
    else:
        assert "deadline_rule" not in foreign.data_json
    # The run keys its deadline cache by the rule, so a rerun changes nothing.
    assert apply(factory, tmp_path, quarter, quarter)["changed"] == 0
