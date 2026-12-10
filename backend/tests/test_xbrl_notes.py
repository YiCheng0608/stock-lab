"""Investees, mainland China investments and text-block fingerprints from the XBRL archives (#1466).

Every instance here is written by hand, one XML (2013–2018) and one inline XBRL
(2019 on) with the same notes, and every expected value is worked out by hand from
the literal text and numbers of the instance (thousand NTD, ratios as filed).
"""

from __future__ import annotations

import hashlib
import io
import json
import socket
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import (
    FinancialReportFiling,
    FundamentalSnapshot,
    IngestionRun,
    Instrument,
    MarketBar,
    RawPayload,
    XbrlInvestee,
    XbrlMainlandInvestee,
    XbrlTextBlock,
)
from worker import quarterly_xbrl as qx
from worker import sources
from worker import xbrl_notes as xn
from worker.quarterly_fundamentals import Quarter

Q = Quarter(2013, 4)
Q_INLINE = Quarter(2023, 4)
NOW = datetime(2026, 12, 11, 3, 0)
FETCHED = "2026-11-16T03:00:00+00:00"
NOTES_NS = "http://www.xbrl.org/tifrs/notes/2013-03-31"
AR_NS = "http://www.xbrl.org/tifrs/ar/2013-03-31"
INVESTEES = "NamesLocationsAndRelatedInformationOfInvesteesOverWhichTheCompanyExercisesSignificantInfluence"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch, frozen_utcnow):
    def forbidden(*args, **kwargs):
        raise AssertionError("network forbidden in xbrl note tests")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    frozen_utcnow.at = NOW
    return frozen_utcnow


# --- instances ------------------------------------------------------------------------------
#
# A notes document is a list of nodes: ("fact", name, context, text, number attributes)
# or ("tuple", name, [nodes]).  Contexts: Y the year, I the year end, A the audit
# report date.  Numbers are written in NTD for XML; inline writes them in thousands
# with scale 3 (the percentage in percent with scale -2), as MOPS does.


def fact(name, context, text, unit=None, lang=None):
    """LANG: the inline ``xml:lang`` (XML instances carry none)."""

    return ("fact", name, context, text, unit, lang)


def group(name, *nodes):
    return ("tuple", name, list(nodes))


def notes_document(
    *,
    eps="1.50",
    first_book="44648000",
    first_income="-1500000",
    extra=(),
):
    """The notes every test company files, with the numbers in NTD."""

    return [
        fact("ifrs:BasicEarningsLossPerShare", "Y", eps, "EPS"),
        fact(
            "tifrs-ar:AccountantsReportBody",
            "A",
            "  查核意見：\n  允當表達。 ",
            lang="zh",
        ),
        # The English report: left out (inline by xml:lang, XML by having no CJK
        # character and at least 4 Latin letters).
        fact(
            "tifrs-ar:AccountantsReportBody",
            "A",
            "Independent Auditors' Report: fairly presented.",
            lang="en",
        ),
        fact("tifrs-ar:AccountantsReportBody", "A", "關鍵查核事項　存貨評價"),
        # Only English: the block is not there.
        fact("tifrs-ar:DescriptionEmphasizeItemBody", "A", "Going concern", lang="en"),
        # A placeholder (3 letters or fewer, no language) is Chinese filing text.
        fact("tifrs-ar:DescriptionOtherItemBody", "A", "N"),
        fact("tifrs-notes:IncomeTax", "Y", "所得稅\n\n費用  依稅法"),
        fact("tifrs-notes:RevenueRecognition", "Y", "   "),
        group(
            "tifrs-notes:Others",
            fact("tifrs-notes:Item", "Y", "退職後福利"),
            fact("tifrs-notes:Description", "Y", "確定提撥"),
        ),
        group(
            "tifrs-notes:Others",
            fact("tifrs-notes:Item", "Y", "員工認股權"),
            fact("tifrs-notes:Description", "Y", "公允價值 衡量"),
        ),
        group(
            "tifrs-notes:TheConsolidatedEntities",
            fact("tifrs-notes:Description", "Y", "子公司的業務，不是政策"),
        ),
        group(
            f"tifrs-notes:{INVESTEES}",
            fact("tifrs-notes:CompanyNameOfTheInvestor", "Y", "甲公司     "),
            fact("tifrs-notes:CompanyNameOfTheInvestee", "Y", "ABC HOLDING LTD.  "),
            fact("tifrs-notes:LocationCode", "Y", "219       "),
            fact("tifrs-notes:Location", "Y", "薩摩亞    "),
            fact("tifrs-notes:MainBusinessesAndProducts", "Y", "控　　股"),
            group(
                "tifrs-notes:OriginalInvestmentAmount",
                fact("tifrs-notes:EndingBalance3", "I", "35200000", "TWD"),
                fact("tifrs-notes:BeginningBalance", "I", "30000000", "TWD"),
            ),
            group(
                "tifrs-notes:InvestmentsAtTheEndOfThePeriod",
                fact("tifrs-notes:NumberOfShares1", "I", "1100000", "Shares"),
                fact("tifrs-notes:PercentageOfOwnership1", "I", "1.0000", "Pure"),
                fact("tifrs-notes:BookValue1", "I", first_book, "TWD"),
            ),
            fact("tifrs-notes:NetIncomeLossesOfTheInvestee", "Y", "3720000", "TWD"),
            fact(
                "tifrs-notes:InvestmentIncomeLossesRecognized1",
                "Y",
                first_income,
                "TWD",
            ),
        ),
        group(
            f"tifrs-notes:{INVESTEES}",
            fact("tifrs-notes:CompanyNameOfTheInvestor", "Y", "甲公司"),
            fact("tifrs-notes:CompanyNameOfTheInvestee", "Y", "越南廠"),
            fact("tifrs-notes:LocationCode", "Y", "9999"),
            fact("tifrs-notes:Location", "Y", "某地"),
            group(
                "tifrs-notes:InvestmentsAtTheEndOfThePeriod",
                fact("tifrs-notes:PercentageOfOwnership1", "I", "0.7723", "Pure"),
            ),
            fact("tifrs-notes:NetIncomeLossesOfTheInvestee", "Y", "0", "TWD"),
        ),
        group(
            "tifrs-notes:InformationOfInvestmentInMainlandChina",
            fact(
                "tifrs-notes:CompanyNameOfTheInvesteeInMainlandChina",
                "Y",
                "德麥貿易（上海）有限公司   ",
            ),
            fact("tifrs-notes:MainBusinessesAndProducts", "Y", "批發"),
            fact("tifrs-notes:TotalAmountOfPaid-inCapital", "I", "35200000", "TWD"),
            fact("tifrs-notes:MethodOfInvestment", "Y", "2    "),
            fact(
                "tifrs-notes:AccumulatedOutflowOfInvestmentFromTaiwanAtTheBeginningOfThePeriod",
                "I",
                "30000000",
                "TWD",
            ),
            group(
                "tifrs-notes:InvestmentFlowsForThePeriod",
                fact("tifrs-notes:Outflow", "Y", "5200000", "TWD"),
                fact("tifrs-notes:Inflow", "Y", "0", "TWD"),
            ),
            fact(
                "tifrs-notes:AccumulatedOutflowOfInvestmentFromTaiwanAtTheEndOfThePeriod",
                "I",
                "35200000",
                "TWD",
            ),
            fact("tifrs-notes:NetIncomeLossesOfTheInvestee", "Y", "3720000", "TWD"),
            fact(
                "tifrs-notes:PercentageOfOwnershipThroughDirectAndIndirectInvestmentByTheCompany",
                "I",
                "0.5500",
                "Pure",
            ),
            fact(
                "tifrs-notes:InvestmentIncomeLossesRecognized2", "Y", "2046000", "TWD"
            ),
            fact("tifrs-notes:BookValueAtTheEndOfThePeriod", "I", "44648000", "TWD"),
        ),
        group(
            "tifrs-notes:LimitOnInvestmentInMainlandChina",
            fact("tifrs-notes:NameOfTheCompany", "Y", "甲公司"),
            fact(
                "tifrs-notes:AccumulatedInvestmentInMainlandChinaAtTheEndOfThePeriod",
                "I",
                "35200000",
                "TWD",
            ),
            fact(
                "tifrs-notes:InvestmentAmountAuthorizedByTheInvestmentCommissionOfMOEA",
                "Y",
                "185200000",
                "TWD",
            ),
            fact(
                "tifrs-notes:UpperLimitOnInvestmentInMainlandChinaImposedByTheInvestmentCommissionOfMOEA",
                "Y",
                "758733000",
                "TWD",
            ),
        ),
        *(
            group(
                "tifrs-notes:EndorsementGuaranteeProvidedToOthers",
                fact("tifrs-notes:CompanyNameOfTheEndorserGuarantor", "Y", "甲公司"),
                group(
                    "tifrs-notes:Counterparty2",
                    fact("tifrs-notes:NameOfTheCompany", "Y", counterparty),
                ),
                fact("tifrs-notes:EndingBalance2", "I", balance, "TWD"),
                fact("tifrs-notes:ActualAmountProvided", "Y", "0", "TWD"),
                fact(
                    "tifrs-notes:EndorsementsGuaranteesProvidedToCompanyInMainlandChina",
                    "Y",
                    flag,
                ),
            )
            for counterparty, balance, flag in (
                ("上海子公司", "15372000", "Y"),
                ("香港子公司", "1000000", "N"),
                ("不明", "2000000", " "),
            )
        ),
        *extra,
    ]


def _contexts_xml(quarter: Quarter) -> str:
    end = quarter.period_end.isoformat()
    year = f"<startDate>{quarter.year}-01-01</startDate><endDate>{end}</endDate>"
    return "".join(
        f'<context id="{cid}"><entity><identifier scheme="s">1</identifier></entity>'
        f"<period>{period}</period></context>"
        for cid, period in (
            ("Y", year),
            ("I", f"<instant>{end}</instant>"),
            ("A", f"<instant>{quarter.year + 1}-03-07</instant>"),
        )
    )


def _xml_nodes(nodes) -> str:
    out = ""
    for node in nodes:
        if node[0] == "tuple":
            out += f"<{node[1]}>{_xml_nodes(node[2])}</{node[1]}>"
            continue
        _kind, name, context, text, unit, _lang = node
        if unit is None:
            out += f'<{name} contextRef="{context}"><![CDATA[{text}]]></{name}>'
        else:
            decimals = "4" if unit == "Pure" else "-3"
            out += (
                f'<{name} contextRef="{context}" decimals="{decimals}" '
                f'unitRef="{unit}">{text}</{name}>'
            )
    return out


def notes_xml(nodes, quarter: Quarter = Q) -> bytes:
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<xbrl xmlns="http://www.xbrl.org/2003/instance"'
        ' xmlns:ifrs="http://www.xbrl.org/ifrs"'
        f' xmlns:tifrs-notes="{NOTES_NS}" xmlns:tifrs-ar="{AR_NS}">'
        f"{_contexts_xml(quarter)}{_xml_nodes(nodes)}</xbrl>"
    ).encode("utf-8")


def _inline_number(text: str, unit: str) -> tuple[str, str]:
    """(attributes, text) of an NTD or ratio number the way MOPS writes it inline."""

    if unit == "EPS":
        return 'format="ixt:numdotdecimal" decimals="2"', text
    if unit == "Pure":
        return (
            'format="ixt:numdotdecimal" scale="-2" decimals="4"',
            f"{float(text) * 100:.2f}",
        )
    if unit == "Shares":
        return 'format="ixt:numdotdecimal" decimals="0"', f"{int(text):,}"
    value = int(text)
    shown = f"{abs(value) // 1000:,}"
    sign = ' sign="-"' if value < 0 else ""
    return f'format="ixt:numdotdecimal" scale="3" decimals="-3"{sign}', shown


def _inline_nodes(nodes) -> str:
    out = ""
    for node in nodes:
        if node[0] == "tuple":
            out += (
                f'<ix:tuple name="{node[1]}"><tr><td>{_inline_nodes(node[2])}</td></tr>'
                "</ix:tuple>"
            )
            continue
        _kind, name, context, text, unit, lang = node
        if unit is None:
            lang = f' xml:lang="{lang}"' if lang else ""
            out += (
                f'<td><pre><ix:nonNumeric name="{name}" contextRef="{context}"'
                f'{lang} escape="true">{text}</ix:nonNumeric></pre></td>'
            )
        else:
            attributes, shown = _inline_number(text, unit)
            out += (
                f'<td><ix:nonFraction name="{name}" contextRef="{context}"'
                f' unitRef="{unit}" {attributes}>{shown}</ix:nonFraction> </td>'
            )
    return out


def notes_inline(nodes, quarter: Quarter = Q_INLINE) -> bytes:
    end = quarter.period_end.isoformat()

    def context(cid, period):
        return (
            f'<xbrli:context id="{cid}"><xbrli:entity><xbrli:identifier scheme="s">1'
            f"</xbrli:identifier></xbrli:entity><xbrli:period>{period}"
            "</xbrli:period></xbrli:context>"
        )

    contexts = (
        context(
            "Y",
            f"<xbrli:startDate>{quarter.year}-01-01</xbrli:startDate>"
            f"<xbrli:endDate>{end}</xbrli:endDate>",
        )
        + context("I", f"<xbrli:instant>{end}</xbrli:instant>")
        + context("A", f"<xbrli:instant>{quarter.year + 1}-03-07</xbrli:instant>")
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<html xmlns="http://www.w3.org/1999/xhtml"'
        ' xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"'
        ' xmlns:xbrli="http://www.xbrl.org/2003/instance">'
        f'<body><div style="display:none"><ix:header><ix:resources>{contexts}'
        f"</ix:resources></ix:header></div><table>{_inline_nodes(nodes)}</table>"
        "</body></html>"
    ).encode("utf-8")


def sha(*pieces: str) -> str:
    return hashlib.sha256("\n".join(pieces).encode("utf-8")).hexdigest()


# --- parsing --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "data, inline, quarter",
    [
        (notes_xml(notes_document()), False, Q),
        (notes_inline(notes_document()), True, Q_INLINE),
    ],
    ids=["xml", "inline"],
)
def test_the_hand_made_notes_read_the_same_in_xml_and_inline(data, inline, quarter):
    notes = xn.parse_notes(data, quarter, inline=inline)
    assert notes.eps == 1.5
    first, second = notes.investees
    assert first == (
        "general",
        1,
        {
            "investor_name": "甲公司",
            "investee_name": "ABC HOLDING LTD.",
            "location_code": "219",
            "location_name": "薩摩亞",
            "main_business": "控 股",  # whitespace runs as one space
            "original_investment_end": 35200.0,
            "original_investment_begin": 30000.0,
            "shares": 1100000.0,
            "ownership": 1.0,
            "book_value": 44648.0,
            "investee_net_income": 3720.0,
            "investment_income": -1500.0,
        },
    )
    # Cells not filed are None, never 0; a filed 0 is 0.
    assert second[:2] == ("general", 2)
    assert second[2]["location_code"] == "9999"
    assert second[2]["ownership"] == 0.7723
    assert second[2]["investee_net_income"] == 0.0
    for column in (
        "main_business",
        "original_investment_end",
        "original_investment_begin",
        "shares",
        "book_value",
        "investment_income",
    ):
        assert second[2][column] is None
    kinds = [(kind, order) for kind, order, _row in notes.mainland]
    assert kinds == [("investee", 1), ("limit", 1), ("guarantee", 1)]
    investee, limit, guarantee = (row for _kind, _order, row in notes.mainland)
    assert investee == {
        "name": "德麥貿易（上海）有限公司",
        "main_business": "批發",
        "paid_in_capital": 35200.0,
        "investment_method": "2",
        "outflow_begin": 30000.0,
        "outflow": 5200.0,
        "inflow": 0.0,
        "outflow_end": 35200.0,
        "investee_net_income": 3720.0,
        "ownership": 0.55,
        "investment_income": 2046.0,
        "book_value": 44648.0,
        "repatriated_end": None,
    }
    assert limit == {
        "name": "甲公司",
        "limit_accumulated": 35200.0,
        "limit_authorized": 185200.0,
        "limit_upper": 758733.0,
    }
    # Only the guarantee flagged Y is a row; the others are counted.
    assert guarantee == {
        "investor_name": "甲公司",
        "name": "上海子公司",
        "guarantee_balance": 15372.0,
        "guarantee_used": 0.0,
    }
    assert notes.guarantee_flags == {"Y": 1, "N": 1, "": 1}
    texts = notes.texts
    assert set(texts) == set(xn.TEXT_ELEMENTS)
    report = texts["AccountantsReportBody"]
    # Two Chinese pieces, both kept; the English one between them left out.
    assert report.present and report.pieces == 2
    assert report.sha256 == sha("查核意見： 允當表達。", "關鍵查核事項 存貨評價")
    assert (
        report.chars
        == len("查核意見： 允當表達。") + len("關鍵查核事項 存貨評價")
        == 22
    )
    tax = texts["IncomeTax"]
    assert (tax.sha256, tax.chars, tax.pieces) == (sha("所得稅 費用 依稅法"), 10, 1)
    # Description is read only in the Others tuples (the accounting policies).
    description = texts["Description"]
    assert description.sha256 == sha("確定提撥", "公允價值 衡量")
    assert (description.chars, description.pieces) == (11, 2)
    # A blank block, one not filed and one only in English are all absent.
    for name in (
        "RevenueRecognition",
        "HistoryAndOrganization",
        "DescriptionEmphasizeItemBody",
    ):
        assert texts[name] == xn.TextBlock(False, None, None, 0)
    assert notes.english == {
        "AccountantsReportBody": 1,
        "DescriptionEmphasizeItemBody": 1,
    }
    # The placeholder "N" is the filing's own text.
    assert texts["DescriptionOtherItemBody"] == xn.TextBlock(True, sha("N"), 1, 1)


def test_a_bank_s_investee_table_is_its_own_kind():
    bank = group(
        "tifrs-notes:InformationOnInvesteeCompanies",
        fact("tifrs-notes:CompanyNameOfTheInvestor", "Y", "某銀行"),
        fact("tifrs-notes:CompanyNameOfTheInvestee", "Y", "某證券"),
        fact("tifrs-notes:LocationCode", "Y", "0"),
        fact("tifrs-notes:Location", "Y", "臺灣"),
        fact(
            "tifrs-notes:PercentageOfOwnershipAtTheEndingOfThePeriod",
            "I",
            "1.0",
            "Pure",
        ),
        fact("tifrs-notes:BookValueOfInvestment", "I", "9000000", "TWD"),
        fact("tifrs-notes:InvestmentIncomeLossesRecognized1", "Y", "300000", "TWD"),
        group(
            "tifrs-notes:OwnershipsOfTheCompanyAndRelatedParties",
            group(
                "tifrs-notes:Total2",
                fact("tifrs-notes:NumberOfShares1", "I", "5000", "Shares"),
            ),
        ),
    )
    for data, inline, quarter in (
        (notes_xml([bank]), False, Q),
        (notes_inline([bank]), True, Q_INLINE),
    ):
        notes = xn.parse_notes(data, quarter, inline=inline)
        assert notes.investees == [
            (
                "bank",
                1,
                {
                    "investor_name": "某銀行",
                    "investee_name": "某證券",
                    "location_code": "0",
                    "location_name": "臺灣",
                    "main_business": None,
                    "ownership": 1.0,
                    "book_value": 9000.0,
                    "investment_income": 300.0,
                },
            )
        ]


def test_facts_of_one_row_that_disagree_make_the_member_unreadable():
    twice = group(
        f"tifrs-notes:{INVESTEES}",
        fact("tifrs-notes:CompanyNameOfTheInvestee", "Y", "A"),
        fact("tifrs-notes:BookValue1", "I", "1000", "TWD"),
        fact("tifrs-notes:BookValue1", "I", "2000", "TWD"),
    )
    with pytest.raises(xn.MemberError, match="disagree"):
        xn.parse_notes(notes_xml([twice]), Q, inline=False)


def test_an_inline_fact_naming_its_tuple_by_reference_is_refused():
    data = notes_inline([fact("tifrs-notes:IncomeTax", "Y", "x")]).replace(
        b'name="tifrs-notes:IncomeTax"', b'name="tifrs-notes:IncomeTax" tupleRef="t1"'
    )
    with pytest.raises(xn.MemberError, match="tupleRef"):
        xn.parse_notes(data, Q_INLINE, inline=True)


def _with_inline(markup: str) -> bytes:
    data = notes_inline(notes_document())
    return data.replace(b"</table>", markup.encode("utf-8") + b"</table>", 1)


# The banks' 逾期放款 table (2880 and the other holding companies, 1409 and 1718 in
# 2022Q4 and 2023Q4): tuples placed by tupleRef, a tuple nested in one of them.
NPL = (
    '<ix:tuple name="tifrs-notes:NonPerformingLoans" tupleID="NPL1"/>'
    '<ix:tuple name="tifrs-notes:CorporateFinance" tupleID="CPF" tupleRef="NPL1" order="1">'
    '<ix:tuple name="tifrs-notes:Inner" tupleID="IN"/></ix:tuple>'
    '<ix:nonFraction name="tifrs-notes:AmountOfNonPerformingLoans" contextRef="I"'
    ' unitRef="TWD" decimals="-3" scale="3" format="ixt:numdotdecimal"'
    ' tupleRef="IN" order="1">5</ix:nonFraction>'
)


def test_a_tuple_reference_outside_the_tables_read_here_is_left_alone():
    expected = xn.parse_notes(notes_inline(notes_document()), Q_INLINE, inline=True)
    notes = xn.parse_notes(_with_inline(NPL), Q_INLINE, inline=True)
    assert notes.investees == expected.investees
    assert notes.mainland == expected.mainland
    assert notes.texts == expected.texts


@pytest.mark.parametrize(
    "markup, message",
    [
        # Into the investee table: its facts would be missed.
        (
            f'<ix:tuple name="tifrs-notes:{INVESTEES}" tupleID="INV"/>'
            '<ix:nonNumeric name="tifrs-notes:CompanyNameOfTheInvestee" contextRef="Y"'
            ' tupleRef="INV" order="1">B</ix:nonNumeric>',
            "inside " + INVESTEES,
        ),
        # Through a referenced tuple into the mainland table.
        (
            '<ix:tuple name="tifrs-notes:InformationOfInvestmentInMainlandChina" tupleID="M"/>'
            '<ix:tuple name="tifrs-notes:InvestmentFlowsForThePeriod" tupleID="F"'
            ' tupleRef="M" order="1"/>'
            '<ix:nonFraction name="tifrs-notes:Outflow" contextRef="Y" unitRef="TWD"'
            ' decimals="-3" scale="3" format="ixt:numdotdecimal" tupleRef="F"'
            ' order="1">5</ix:nonFraction>',
            "inside InformationOfInvestmentInMainlandChina",
        ),
        # To no tuple at all.
        (
            '<ix:nonNumeric name="tifrs-notes:Other" contextRef="Y" tupleRef="NONE"'
            ' order="1">x</ix:nonNumeric>',
            "not there",
        ),
    ],
    ids=["investee", "mainland-through-a-tuple", "dangling"],
)
def test_a_tuple_reference_into_a_table_read_here_is_refused(markup, message):
    with pytest.raises(xn.MemberError, match=message):
        xn.parse_notes(_with_inline(NPL + markup), Q_INLINE, inline=True)


@pytest.mark.parametrize(
    "text, english",
    [
        ("Emphasis of Matter", True),
        ("Independent Auditors' Report", True),
        # Placeholders: at most 3 Latin letters, the filing's own text.
        ("N", False),
        ("(a)", False),
        ("NA", False),
        ("－", False),
        # Any CJK character: Chinese, however much English it quotes.
        ("ALLOY TOOL STEEL. INC於1974年成立於美國加州", False),
    ],
)
def test_an_xml_fact_is_english_with_no_cjk_and_four_latin_letters(text, english):
    data = notes_xml(
        notes_document() + [fact("tifrs-notes:HistoryAndOrganization", "Y", text)]
    )
    notes = xn.parse_notes(data, Q, inline=False)
    assert notes.texts["HistoryAndOrganization"].present is not english
    assert ("HistoryAndOrganization" in notes.english) is english


@pytest.mark.parametrize(
    "lang, english", [("en", True), ("en-US", True), ("zh", False), (None, False)]
)
def test_an_inline_fact_is_english_by_its_xml_lang(lang, english):
    # Inline goes by the language alone, even for text with CJK characters.
    data = notes_inline(
        notes_document()
        + [fact("tifrs-notes:HistoryAndOrganization", "Y", "沿革 History", lang=lang)]
    )
    notes = xn.parse_notes(data, Q_INLINE, inline=True)
    assert notes.texts["HistoryAndOrganization"].present is not english


@pytest.mark.parametrize(
    "before, after",
    [
        (
            b'name="tifrs-notes:IncomeTax"',
            b'name="tifrs-notes:IncomeTax" continuedAt="c1"',
        ),
        (
            b"\xe8\xb2\xbb\xe7\x94\xa8",
            b"<ix:exclude>\xe8\xb2\xbb\xe7\x94\xa8</ix:exclude>",
        ),
    ],
    ids=["continuedAt", "exclude"],
)
def test_an_inline_fact_split_or_cut_is_refused(before, after):
    data = notes_inline(notes_document())
    assert data.count(before) == 1
    with pytest.raises(xn.MemberError, match="split"):
        xn.parse_notes(data.replace(before, after), Q_INLINE, inline=True)


def test_a_table_row_without_the_investee_name_is_counted_not_written():
    nameless = group(
        f"tifrs-notes:{INVESTEES}", fact("tifrs-notes:LocationCode", "Y", "219")
    )
    notes = xn.parse_notes(notes_xml([nameless]), Q, inline=False)
    assert notes.investees == [] and notes.tuples_without_name == 1


def test_the_location_file_flags_the_nine_tax_havens():
    stored = json.loads(xn.LOCATION_FILE.read_text(encoding="utf-8"))
    havens = {
        "219": "薩摩亞",
        "226": "英屬維京群島",
        "32": "開曼",
        "176": "塞席爾",
        "129": "馬紹爾",
        "132": "模里西斯",
        "158": "巴拿馬",
        "229": "安奎拉",
        "194": "史瓦濟蘭",
    }
    codes = xn.load_location_codes()
    assert {code for code, haven in codes.items() if haven} == set(havens)
    for code, name in havens.items():
        assert name in stored["codes"][code]["name"]
    assert codes["0"] is False and codes["230"] is False  # 台灣, 中國大陸
    assert "0 個請求" in stored["source"]


# --- the database ---------------------------------------------------------------------------


@pytest.fixture
def factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'notes.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    made = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    yield made
    engine.dispose()


def add_instrument(db, symbol, *, status="active", exchange="TWSE", bar_days=None):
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
    if bar_days is not None:
        db.add(
            MarketBar(
                instrument_id=item.id,
                trading_date=Q.period_end + timedelta(days=bar_days),
                open=10,
                high=10,
                low=10,
                close=10,
                adj_close=10,
                volume=1000,
            )
        )
    return item


def add_eps(db, item, eps):
    db.add(
        FundamentalSnapshot(
            instrument_id=item.id,
            period_end=Q.period_end,
            fiscal_period="Q4",
            announcement_date=date(2014, 3, 31),
            eps=eps,
            data_json={},
            source=qx.T163SB04_SOURCE,
            data_as_of=Q.period_end.isoformat(),
        )
    )


def add_filing(db, item, uploaded, kind="IFRSs合併財報"):
    raw = RawPayload(source="twse_doc", endpoint="t57sb01", collected_at=NOW)
    db.add(raw)
    db.flush()
    db.add(
        FinancialReportFiling(
            instrument_id=item.id,
            period_end=Q.period_end,
            fiscal_period="Q4",
            report_kind=kind,
            uploaded_at=uploaded,
            file_name=f"201304_{item.symbol}_{kind}.pdf",
            file_size=1,
            correction="無",
            source="twse_doc_t57sb01",
            data_as_of=date(2026, 11, 27),
            raw_payload_id=raw.id,
            collected_at=NOW,
        )
    )


def member(symbol, data, *, kind="cr", industry="ci", quarter=Q):
    return f"tifrs-fr0-m1-{industry}-{kind}-{symbol}-{quarter.label}.xml", data


def archive(members: dict[str, bytes]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as handle:
        for name, data in members.items():
            handle.writestr(name, data)
    return buffer.getvalue()


def store(directory: Path, quarter: Quarter, data: bytes) -> None:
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


def seed(db):
    """Active 2330 (t163sb04 EPS 1.50, uploaded), delisted 2475 (bar in the window),
    delisted 2499 (no bar in it), active 9105 (no t163sb04 row), active 1101 (another
    EPS: another company under the code)."""

    survivor = add_instrument(db, "2330")
    add_eps(db, survivor, 1.5)
    # Friday 2014-03-28 15:00 Taipei: usable from Monday 2014-03-31.
    add_filing(db, survivor, datetime(2014, 3, 28, 15, 0))
    add_filing(db, survivor, datetime(2014, 3, 20, 9, 0), kind="IFRSs英文版-合併財報")
    add_instrument(db, "2475", status="delisted", bar_days=10)
    add_instrument(db, "2499", status="delisted", bar_days=700)
    add_instrument(db, "9105")
    other = add_instrument(db, "1101")
    add_eps(db, other, 9.0)
    db.commit()


SEED_ARCHIVE = dict(
    [
        member("2330", notes_xml(notes_document())),
        # The individual report of 2330 is not read: the consolidated one is.
        member("2330", notes_xml(notes_document(first_book="1")), kind="ir"),
        member("2475", notes_xml(notes_document(eps="-0.31"))),
        member("2499", notes_xml(notes_document())),
        member("9105", notes_xml(notes_document())),
        member("1101", notes_xml(notes_document())),
        member("8888", notes_xml(notes_document())),  # not in the database
        member("7777", b"<xbrl"),  # unreadable
    ]
)


def apply(factory, directory, **kwargs):
    with factory() as db:
        return xn.apply_notes(db, directory, Q, Q, **kwargs)


def rows(db, model):
    query = select(Instrument.symbol, model).join(
        Instrument, Instrument.id == model.instrument_id
    )
    return db.execute(query).all()


def test_the_quarter_is_written_to_who_1083_writes_and_the_rerun_changes_nothing(
    factory, tmp_path
):
    with factory() as db:
        seed(db)
    store(tmp_path, Q, archive(SEED_ARCHIVE))
    result = apply(factory, tmp_path)
    assert result["status"] == "success", result
    quarter = result["quarters"]["2013Q4"]
    assert quarter["members"] == 8 and quarter["companies"] == 7
    assert quarter["unreadable"] == 1 and "7777" in quarter["errors"][0]
    assert quarter["not_in_db"] == 1
    assert quarter["outside_window"] == 1
    assert quarter["no_identity_row"] == 1
    assert quarter["eps_different"] == 1
    assert quarter["written_companies"] == 2
    assert quarter["groups"] == {"active": 1, "delisted": 1}
    assert quarter["basis"] == {"filing_upload": 1, "statutory_deadline": 1}
    # The archive's totals count every readable company, in the database or not.
    assert quarter["archive_investee_rows"] == 6 * 2
    assert quarter["archive_mainland_rows"] == {
        "investee": 6,
        "limit": 6,
        "guarantee": 6,
    }
    assert quarter["archive_text_present"]["AccountantsReportBody"] == 6
    assert quarter["archive_text_present"]["RevenueRecognition"] == 0
    # English facts left out, every readable company (6) one of each.
    assert quarter["archive_english_facts"] == {
        "AccountantsReportBody": 6,
        "DescriptionEmphasizeItemBody": 6,
    }
    assert quarter["guarantee_flags"] == {"Y": 6, "N": 6, "": 6}
    # One tax haven row and one unknown code a company written.
    assert quarter["tax_haven_rows"] == 2
    assert quarter["unknown_location_codes"] == {"9999": 2}
    assert quarter["rows"] == {
        "xbrl_investees": {"inserted": 4, "updated": 0, "unchanged": 0, "deleted": 0},
        "xbrl_mainland_investees": {
            "inserted": 6,
            "updated": 0,
            "unchanged": 0,
            "deleted": 0,
        },
        "xbrl_text_blocks": {
            "inserted": 26,
            "updated": 0,
            "unchanged": 0,
            "deleted": 0,
        },
    }
    assert result["changed"] == 36
    with factory() as db:
        investees = {
            (symbol, row.row_order): row for symbol, row in rows(db, XbrlInvestee)
        }
        assert set(investees) == {("2330", 1), ("2330", 2), ("2475", 1), ("2475", 2)}
        first = investees[("2330", 1)]
        assert first.book_value == 44648.0  # the consolidated report's, not 1
        assert first.location_tax_haven is True
        assert investees[("2330", 2)].location_tax_haven is None  # 9999 unknown
        assert first.table_kind == "general" and first.report_kind == "cr"
        assert first.industry_code == "ci" and first.source == "mops_tifrs_zip"
        assert first.period_end == Q.period_end and first.fiscal_period == "Q4"
        assert first.data_as_of == Q.period_end
        assert first.announcement_basis == "filing_upload"
        assert first.announcement_date == date(2014, 3, 31)
        delisted = investees[("2475", 1)]
        # No upload: the first session after the 3/31 deadline (no holiday schedule).
        assert delisted.announcement_basis == "statutory_deadline"
        assert delisted.announcement_date == date(2014, 4, 1)
        raw = db.get(RawPayload, first.raw_payload_id)
        assert raw.source == qx.RAW_SOURCE and raw.endpoint == qx.archive_url(Q)
        mainland = {
            (symbol, row.row_kind): row
            for symbol, row in rows(db, XbrlMainlandInvestee)
        }
        limit = mainland[("2330", "limit")]
        assert limit.limit_upper == 758733.0 and limit.outflow_end is None
        assert mainland[("2330", "investee")].limit_upper is None
        assert mainland[("2330", "guarantee")].guarantee_balance == 15372.0
        texts = {(symbol, row.element): row for symbol, row in rows(db, XbrlTextBlock)}
        assert len(texts) == 26
        assert texts[("2330", "IncomeTax")].sha256 == sha("所得稅 費用 依稅法")
        absent = texts[("2475", "RevenueRecognition")]
        assert (
            absent.present is False and absent.sha256 is None and absent.chars is None
        )
        run = db.get(IngestionRun, result["run_id"])
        assert run.run_type == xn.RUN_TYPE and run.status == "success"
        assert run.records == 36
        before = {key: row.collected_at for key, row in texts.items()}
    again = apply(factory, tmp_path)
    assert again["status"] == "success" and again["changed"] == 0
    assert again["quarters"]["2013Q4"]["rows"]["xbrl_text_blocks"]["unchanged"] == 26
    with factory() as db:
        after = {(s, r.element): r.collected_at for s, r in rows(db, XbrlTextBlock)}
        assert after == before
        assert db.scalar(
            select(RawPayload.id).where(RawPayload.source == qx.RAW_SOURCE)
        )


def test_a_changed_archive_updates_and_deletes_only_what_changed(factory, tmp_path):
    with factory() as db:
        seed(db)
    store(tmp_path, Q, archive(SEED_ARCHIVE))
    assert apply(factory, tmp_path)["status"] == "success"
    # 2330 files one investee less, another book value, and no limit table.
    document = [
        node
        for node in notes_document(first_book="50000000")
        if not (
            node[0] == "tuple" and node[1].endswith("LimitOnInvestmentInMainlandChina")
        )
    ]
    document = [
        node
        for node in document
        if not (
            node[0] == "tuple"
            and node[1].endswith(INVESTEES)
            and any(child[3] == "越南廠" for child in node[2] if child[0] == "fact")
        )
    ]
    changed = dict(SEED_ARCHIVE)
    changed.update(dict([member("2330", notes_xml(document))]))
    store(tmp_path, Q, archive(changed))
    result = apply(factory, tmp_path)
    counts = result["quarters"]["2013Q4"]["rows"]
    assert counts["xbrl_investees"] == {
        "inserted": 0,
        "updated": 1,
        "unchanged": 2,
        "deleted": 1,
    }
    assert counts["xbrl_mainland_investees"]["deleted"] == 1
    assert counts["xbrl_text_blocks"]["unchanged"] == 26
    assert result["changed"] == 3
    with factory() as db:
        books = sorted(
            (symbol, row.row_order, row.book_value)
            for symbol, row in rows(db, XbrlInvestee)
        )
        assert books == [("2330", 1, 50000.0), ("2475", 1, 44648.0), ("2475", 2, None)]


def test_the_inline_archive_is_written_like_the_xml_one(factory, tmp_path):
    with factory() as db:
        item = add_instrument(db, "6666", status="active")
        db.add(
            FundamentalSnapshot(
                instrument_id=item.id,
                period_end=Q_INLINE.period_end,
                fiscal_period="Q4",
                announcement_date=date(2024, 3, 31),
                eps=1.5,
                data_json={},
                source=qx.T163SB04_SOURCE,
                data_as_of=Q_INLINE.period_end.isoformat(),
            )
        )
        db.commit()
    data = archive(
        {
            f"tifrs-fr1-m1-ci-cr-6666-{Q_INLINE.label}.html": notes_inline(
                notes_document()
            )
        }
    )
    store(tmp_path, Q_INLINE, data)
    with factory() as db:
        result = xn.apply_notes(db, tmp_path, Q_INLINE, Q_INLINE)
    assert result["status"] == "success", result
    with factory() as db:
        (symbol, first), *_ = sorted(
            rows(db, XbrlInvestee), key=lambda item: item[1].row_order
        )
        assert first.ownership == 1.0 and first.investment_income == -1500.0
        assert first.original_investment_end == 35200.0
        # No upload: the day after the 2024-03-31 deadline, Monday 04-01.
        assert first.announcement_date == date(2024, 4, 1)
        text = {row.element: row for _s, row in rows(db, XbrlTextBlock)}
        assert text["AccountantsReportBody"].sha256 == sha(
            "查核意見： 允當表達。", "關鍵查核事項 存貨評價"
        )
        assert text["AccountantsReportBody"].chars == 22
        assert not text["DescriptionEmphasizeItemBody"].present
    quarter = result["quarters"][Q_INLINE.label]
    assert quarter["tax_haven_rows"] == 1
    assert quarter["unknown_location_codes"] == {"9999": 1}
    assert quarter["archive_english_facts"] == {
        "AccountantsReportBody": 1,
        "DescriptionEmphasizeItemBody": 1,
    }
    # The rerun of the same archive changes nothing.
    with factory() as db:
        again = xn.apply_notes(db, tmp_path, Q_INLINE, Q_INLINE)
    assert again["status"] == "success" and again["changed"] == 0
    for outcome in again["quarters"][Q_INLINE.label]["rows"].values():
        assert outcome["inserted"] == outcome["updated"] == outcome["deleted"] == 0


def test_only_q4_reads_the_fourth_quarters_and_a_dry_run_writes_nothing(
    factory, tmp_path
):
    with factory() as db:
        seed(db)
    store(tmp_path, Q, archive(SEED_ARCHIVE))
    with factory() as db:
        result = xn.apply_notes(
            db, tmp_path, Quarter(2013, 3), Quarter(2014, 1), only_q4=True, dry_run=True
        )
    assert result["status"] == "success", result
    assert result["quarters_read"] == ["2013Q4"]
    assert result["run_id"] is None and result["changed"] == 0
    assert result["quarters"]["2013Q4"]["written_companies"] == 2
    with factory() as db:
        assert db.scalar(select(XbrlTextBlock.id)) is None
        assert db.scalar(select(IngestionRun.id)) is None


def test_a_quarter_other_than_the_fourth_is_refused(factory, tmp_path):
    with factory() as db:
        seed(db)
    store(tmp_path, Q, archive(SEED_ARCHIVE))
    with factory() as db:
        result = xn.apply_notes(db, tmp_path, Quarter(2013, 3), Quarter(2013, 4))
    assert result["status"] == "failed"
    assert "only fourth quarters" in result["error"] and "2013Q3" in result["error"]
    with factory() as db:
        assert db.scalar(select(IngestionRun.id)) is None


def test_a_missing_archive_or_another_sha256_stops(factory, tmp_path):
    with factory() as db:
        seed(db)
    assert "not downloaded: 2013Q4" in apply(factory, tmp_path)["error"]
    store(tmp_path, Q, archive(SEED_ARCHIVE))
    (tmp_path / qx.archive_name(Q)).write_bytes(archive({}))
    result = apply(factory, tmp_path)
    assert result["status"] == "failed"
    assert "is not the manifest's" in result["aborted"]
    with factory() as db:
        assert db.scalar(select(XbrlInvestee.id)) is None


# --- the command ------------------------------------------------------------------------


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
    "xbrl-notes-apply",
    "--start",
    "2013Q4",
    "--end",
    "2013Q4",
]


@pytest.mark.parametrize("dry_run", [False, True])
def test_the_command_refuses_without_the_research_marker(
    monkeypatch, tmp_path, capsys, dry_run
):
    import worker.cli as cli_module

    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr(cli_module, "DB_PATH", tmp_path / "stock.db")

    def never(*args, **kwargs):
        raise AssertionError("no session without the research marker")

    monkeypatch.setattr(cli_module, "run_notes_apply", never)
    argv = APPLY_ARGV + ["--dir", str(tmp_path)] + (["--dry-run"] if dry_run else [])
    assert _cli(monkeypatch, argv) == 2
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "refused" and "research-db.json" in out["error"]


def test_the_command_holds_maintenance_mode_and_a_dry_run_does_not():
    import argparse

    import worker.cli as cli_module

    def args(dry_run):
        return argparse.Namespace(
            command="fundamentals",
            fundamentals_command="xbrl-notes-apply",
            dry_run=dry_run,
        )

    assert (
        cli_module.maintenance_guarded(args(False)) == "fundamentals xbrl-notes-apply"
    )
    assert cli_module.maintenance_guarded(args(True)) is None


def test_the_cli_parses_the_command(monkeypatch, tmp_path):
    import worker.cli as cli_module

    (tmp_path / "stock.db").write_bytes(b"")
    (tmp_path / "research-db.json").write_text('{"purpose": "research_history"}')
    monkeypatch.setattr(cli_module, "DB_PATH", tmp_path / "stock.db")
    seen = []
    monkeypatch.setattr(
        cli_module,
        "run_notes_apply",
        lambda *a, **k: seen.append((a, k)) or {"status": "success"},
    )
    base = ["--start", "2013Q4", "--end", "2025Q4", "--dir", "/x"]
    assert _cli(monkeypatch, ["fundamentals", "xbrl-notes-apply", *base]) == 0
    argv = ["fundamentals", "xbrl-notes-apply", *base, "--only-q4", "--dry-run"]
    assert _cli(monkeypatch, argv) == 0
    assert seen == [
        (("/x", "2013Q4", "2025Q4"), {"only_q4": False, "dry_run": False}),
        (("/x", "2013Q4", "2025Q4"), {"only_q4": True, "dry_run": True}),
    ]
