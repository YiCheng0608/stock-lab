"""Quarterly revenue of delisted and transferred companies from the XBRL archives (#1647).

``fundamentals xbrl-revenue`` fills the empty ``revenue`` of the rows ``xbrl-apply``
wrote (``source=mops_tifrs_zip``), after checking the quarter's revenue against
``t163sb04``.  The elements are #1645 AC-1's table (7839797989 section 3).  Instances
are small ones written here, ``.xml`` (2013–2018) and inline ``.html`` (2019 on).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import socket
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import FundamentalSnapshot, IngestionRun, Instrument, MarketBar
from test_quarterly_xbrl import _cli, archive, store
from worker import quarterly_xbrl as qx
from worker import sources
from worker.quarterly_fundamentals import Quarter
from worker.quarterly_xbrl import MemberError

Q = Quarter(2014, 2)
NEW = Quarter(2024, 3)
IFRS17 = Quarter(2026, 1)

TIFRS = "http://www.xbrl.org/tifrs/bsci/{industry}/2014-03-31"
IASB_2010 = "http://xbrl.iasb.org/taxonomy/2010-04-30/ifrs"
IASB_2017 = "http://xbrl.ifrs.org/taxonomy/2017-03-09/ifrs-full"
NOTES = "http://www.xbrl.org/tifrs/notes/2014-03-31"
EPS = ("ifrs", IASB_2010, "BasicEarningsLossPerShare")


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch, frozen_utcnow):
    def forbidden(*args, **kwargs):
        raise AssertionError("network forbidden in XBRL archive tests")

    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)
    monkeypatch.setattr(sources, "RAW_DIR", tmp_path / "raw")
    frozen_utcnow.at = datetime(2026, 12, 19, 5, 0)


@pytest.fixture
def factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'xbrl.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


# --- instances ---------------------------------------------------------------------------


def _contexts(quarter: Quarter, xbrli: str = "") -> str:
    start, end = f"{quarter.year}-01-01", quarter.period_end.isoformat()
    three = (quarter.period_end - timedelta(days=80)).replace(day=1).isoformat()
    p = xbrli

    def context(ident: str, begin: str, segment: str = "") -> str:
        return (
            f'<{p}context id="{ident}"><{p}entity><{p}identifier scheme="s">1'
            f"</{p}identifier>{segment}</{p}entity><{p}period>"
            f"<{p}startDate>{begin}</{p}startDate><{p}endDate>{end}</{p}endDate>"
            f"</{p}period></{p}context>"
        )

    dim = (
        f'<{p}segment><xbrldi:explicitMember dimension="d">m'
        f"</xbrldi:explicitMember></{p}segment>"
    )
    return (
        context("YTD", start) + context("QTR", three) + context("YTD_dim", start, dim)
    )


def xml_instance(
    quarter: Quarter, facts: list[tuple[str, str, str, str, str]]
) -> bytes:
    """An ``.xml`` instance; FACTS are (prefix, namespace, element, context, text)."""

    namespaces = {prefix: uri for prefix, uri, *_ in facts}
    declared = "".join(f' xmlns:{p}="{uri}"' for p, uri in namespaces.items())
    body = "".join(
        f'<{p}:{element} contextRef="{context}" decimals="-3" unitRef="TWD">'
        f"{text}</{p}:{element}>"
        for p, _uri, element, context, text in facts
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<xbrl xmlns="http://www.xbrl.org/2003/instance"'
        f' xmlns:xbrldi="http://xbrl.org/2006/xbrldi"{declared}>'
        f"{_contexts(quarter)}{body}</xbrl>"
    ).encode("utf-8")


def inline_instance(quarter: Quarter, facts: list[tuple[str, str, str, str]]) -> bytes:
    """An inline ``.html`` instance; FACTS are (name, context, attributes, text)."""

    body = "".join(
        f'<ix:nonFraction name="{name}" contextRef="{context}" unitRef="TWD"'
        f' decimals="-3" {attributes}>{text}</ix:nonFraction>'
        for name, context, attributes, text in facts
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<html xmlns="http://www.w3.org/1999/xhtml"'
        ' xmlns:ix="http://www.xbrl.org/2013/inlineXBRL"'
        ' xmlns:xbrli="http://www.xbrl.org/2003/instance"'
        ' xmlns:xbrldi="http://xbrl.org/2006/xbrldi"'
        ' xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"><body>'
        f"{_contexts(quarter, 'xbrli:')}{body}</body></html>"
    ).encode("utf-8")


def name_of(symbol, quarter, *, industry="ci", kind="cr", ext="xml"):
    return f"tifrs-fr1-m1-{industry}-{kind}-{symbol}-{quarter.label}.{ext}"


def old_member(symbol, revenue, *, eps="1.00", industry="ci", quarter=Q):
    """A 2013–2017 ``.xml`` member: its TIFRS revenue element and EPS."""

    (prefix, uri), element = _OLD[industry]
    facts = [
        (*EPS, "YTD", eps),
        (prefix, uri.format(industry=industry), element, "YTD", revenue),
        # A three-month figure (a first quarter's is its year to date) and a
        # dimension's are not read.
        (
            prefix,
            uri.format(industry=industry),
            element,
            "QTR",
            revenue if quarter.quarter == 1 else "1",
        ),
        (prefix, uri.format(industry=industry), element, "YTD_dim", "2"),
    ]
    return name_of(symbol, quarter, industry=industry), xml_instance(quarter, facts)


def new_member(symbol, revenue, *, eps="1.00", industry="ci", quarter=NEW):
    """A 2019-on inline member: its revenue element and EPS."""

    name = _NEW[industry]
    facts = [
        ("ifrs-full:BasicEarningsLossPerShare", "YTD", "", eps),
        (name, "YTD", "", revenue),
        (name, "QTR", "", revenue if quarter.quarter == 1 else "1"),
    ]
    return (
        name_of(symbol, quarter, industry=industry, ext="html"),
        inline_instance(quarter, facts),
    )


_OLD = {
    "ci": (("tifrs-bsci-ci", TIFRS), "OperatingRevenue"),
    "mim": (("ifrs", IASB_2010), "Revenue"),
    "bd": (("tifrs-bsci-bd", TIFRS), "TotalRevenue"),
    "basi": (("tifrs-bsci-basi", TIFRS), "NetIncome"),
    "fh": (("tifrs-bsci-fh", TIFRS), "NetIncomeLoss"),
    "ins": (("tifrs-bsci-ins", TIFRS), "OperatingRevenue"),
}
_NEW = {
    "ci": "ifrs-full:Revenue",
    "mim": "ifrs-full:Revenue",
    "bd": "ifrs-full:Revenue",
    "basi": "tifrs-bsci-basi:NetIncome",
    "fh": "tifrs-bsci-fh:NetIncomeLoss",
    "ins": "tifrs-bsci-ins:OperatingRevenue",
}


def revenue(data: bytes, quarter: Quarter, industry: str = "ci"):
    return qx.revenue_of(qx.parse_instance(data), quarter, industry)


# --- reading ------------------------------------------------------------------------------


@pytest.mark.parametrize("industry", sorted(_OLD))
def test_each_format_reads_its_2013_to_2017_element(industry):
    _name, data = old_member("1101", "1234567000", industry=industry)
    fact = revenue(data, Q, industry)
    assert fact.thousands == 1_234_567.0 and fact.context == "YTD"
    # The 2013–2017 ``ifrs`` namespace is the IASB's, named ifrs-full.
    prefix = "ifrs-full" if industry == "mim" else _OLD[industry][0][0]
    assert fact.element == f"{prefix}:{_OLD[industry][1]}"


@pytest.mark.parametrize("industry", sorted(_NEW))
def test_each_format_reads_its_2018_on_element_inline(industry):
    _name, data = new_member("1101", "2,345,678,000", industry=industry)
    fact = revenue(data, NEW, industry)
    assert fact.thousands == 2_345_678.0 and fact.element == _NEW[industry]


def test_the_2018_xml_names_the_iasb_namespace_ifrs_full():
    quarter = Quarter(2018, 2)
    data = xml_instance(quarter, [("ifrs-full", IASB_2017, "Revenue", "YTD", "5000")])
    assert revenue(data, quarter).thousands == 5.0
    # 2018 on, the TIFRS name of a general company is not read.
    old = xml_instance(
        quarter,
        [
            (
                "tifrs-bsci-ci",
                TIFRS.format(industry="ci"),
                "OperatingRevenue",
                "YTD",
                "9",
            )
        ],
    )
    assert revenue(old, quarter).thousands is None


@pytest.mark.parametrize(
    "prefix, uri, element",
    [
        # lines of revenue, equal to it for some companies only
        ("ifrs", IASB_2010, "RevenueFromSaleOfGoods"),
        ("tifrs-bsci-ci", TIFRS.format(industry="ci"), "SalesRevenue"),
        # the right name in a note's or another taxonomy
        ("tifrs-notes", NOTES, "OperatingRevenue"),
        ("tifrs-ar", "http://www.xbrl.org/tifrs/ar/2014-03-31", "OperatingRevenue"),
        ("ifrs", IASB_2010, "Revenue"),  # a general company's is TIFRS to 2017
        ("other", "http://example.com/ifrs-full", "OperatingRevenue"),
    ],
)
def test_only_the_element_of_its_own_taxonomy_is_read(prefix, uri, element):
    data = xml_instance(Q, [(prefix, uri, element, "YTD", "7000")])
    fact = revenue(data, Q)
    assert fact.thousands is None and fact.context is None


@pytest.mark.parametrize(
    "name",
    [
        "tifrs-notes:OperatingRevenue",
        "tifrs-bsci-ci-notes:Revenue",
        "tifrs-ar:Revenue",
        "ifrs-full:RevenueFromContractsWithCustomers",
    ],
)
def test_inline_prefixes_other_than_its_own_are_not_read(name):
    data = inline_instance(NEW, [(name, "YTD", "", "7,000")])
    assert revenue(data, NEW).thousands is None


def test_an_insurer_has_no_revenue_from_ifrs_17():
    name, data = new_member("2867", "9,000", industry="ins", quarter=IFRS17)
    assert revenue(data, IFRS17, "ins") is None
    assert qx.revenue_element("ins", IFRS17) is None
    assert qx.revenue_element("ins", IFRS17.previous()) is not None
    assert qx.revenue_element("zz", Q) is None


def test_revenue_facts_must_agree_and_scale_and_sign_apply():
    data = inline_instance(
        NEW,
        [
            ("ifrs-full:Revenue", "YTD", 'scale="3"', "1,500"),
            ("ifrs-full:Revenue", "YTD", "", "1,500,000"),
        ],
    )
    assert revenue(data, NEW).thousands == 1500.0
    negative = inline_instance(NEW, [("ifrs-full:Revenue", "YTD", 'sign="-"', "2,000")])
    assert revenue(negative, NEW).thousands == -2.0
    clash = inline_instance(
        NEW,
        [
            ("ifrs-full:Revenue", "YTD", "", "1,000"),
            ("ifrs-full:Revenue", "YTD", "", "2"),
        ],
    )
    with pytest.raises(MemberError):
        revenue(clash, NEW)


def test_a_first_quarters_three_months_are_its_year_to_date():
    quarter = Quarter(2014, 1)
    data = xml_instance(
        quarter,
        [
            (
                "tifrs-bsci-ci",
                TIFRS.format(industry="ci"),
                "OperatingRevenue",
                "YTD",
                "3000",
            ),
            (
                "tifrs-bsci-ci",
                TIFRS.format(industry="ci"),
                "OperatingRevenue",
                "QTR",
                "3000",
            ),
        ],
    )
    fact = revenue(data, quarter)
    assert fact.thousands == 3.0 and fact.context == "QTR,YTD"


@pytest.mark.parametrize(
    "where, expected",
    [
        ("ifrs", "ifrs-full"),
        ("ifrs-full", "ifrs-full"),
        ("tifrs-bsci-ci", "tifrs-bsci-ci"),
        (IASB_2010, "ifrs-full"),
        (IASB_2017, "ifrs-full"),
        ("http://xbrl.ifrs.org/taxonomy/2017-03-09/ifrs-smes", None),
        ("http://www.xbrl.org/tifrs/bsci/bd/2013-03-31", "tifrs-bsci-bd"),
        # 2013Q1: 119 instances name the date of the taxonomy so
        ("http://www.xbrl.org/tifrs/bsci/ci/****_**_**", "tifrs-bsci-ci"),
        ("http://www.xbrl.org/tifrs/bsci/ci", None),
        (NOTES, "tifrs-notes"),
        ("http://example.com/tifrs/bsci/ci/2014-03-31", None),
        ("", None),
    ],
)
def test_the_taxonomy_of_a_prefix_or_namespace(where, expected):
    assert qx.taxonomy_of(where) == expected


# --- the database -------------------------------------------------------------------------


def add_company(db, symbol, *, status="delisted", exchange="TWSE", bars_after=None):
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
    if bars_after is not None:
        db.add(
            MarketBar(
                instrument_id=item.id,
                trading_date=bars_after.period_end + timedelta(days=10),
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


def add_t163(db, item, quarter, revenue, *, eps=1.0, report_format="general"):
    db.add(
        FundamentalSnapshot(
            instrument_id=item.id,
            period_end=quarter.period_end,
            fiscal_period=f"Q{quarter.quarter}",
            announcement_date=quarter.period_end + timedelta(days=45),
            revenue=revenue,
            eps=eps,
            data_json={"report_format": report_format},
            source=qx.T163SB04_SOURCE,
            data_as_of=quarter.period_end.isoformat(),
        )
    )


def add_zip_row(db, item, quarter, member):
    """A row as ``xbrl-apply`` writes it, citing MEMBER (name, bytes)."""

    row = FundamentalSnapshot(
        instrument_id=item.id,
        period_end=quarter.period_end,
        fiscal_period=f"Q{quarter.quarter}",
        announcement_date=quarter.period_end + timedelta(days=45),
        eps=1.0,
        data_json={
            "member": member[0],
            "member_sha256": hashlib.sha256(member[1]).hexdigest(),
            "announcement_basis": "statutory_deadline",
        },
        source=qx.SOURCE,
        data_as_of=quarter.period_end.isoformat(),
        collected_at=datetime(2026, 11, 16, 3, 0),
    )
    db.add(row)
    db.flush()
    return row


def fill(factory, directory, start=Q, end=Q, **kwargs):
    with factory() as db:
        return qx.fill_revenue(db, directory, start, end, **kwargs)


def zip_rows(db):
    query = (
        select(Instrument.symbol, FundamentalSnapshot)
        .join(Instrument, Instrument.id == FundamentalSnapshot.instrument_id)
        .where(FundamentalSnapshot.source == qx.SOURCE)
    )
    return {symbol: row for symbol, row in db.execute(query).all()}


SURVIVOR = old_member("2330", "5000000", eps="4.00")
DELISTED = old_member("2475", "1234567890", eps="-0.31")


def seed_old(factory, tmp_path, extra=()):
    """2014Q2: active 2330 in t163sb04, delisted 2475 with an EPS row of the archive."""

    with factory() as db:
        survivor = add_company(db, "2330", status="active")
        add_t163(db, survivor, Q, 5000.0, eps=4.0)
        add_zip_row(db, add_company(db, "2475"), Q, DELISTED)
        db.commit()
    directory = tmp_path / "xbrl"
    store(directory, Q, archive(dict([SURVIVOR, DELISTED, *extra])))
    return directory


def test_the_fill_checks_then_fills_only_the_revenue(factory, tmp_path):
    directory = seed_old(factory, tmp_path)
    with factory() as db:
        before = zip_rows(db)["2475"]
        kept = (
            before.eps,
            before.announcement_date,
            before.raw_payload_id,
            before.collected_at,
            dict(before.data_json),
        )
    result = fill(factory, directory)
    assert result["status"] == "success", result
    counts = result["quarters"]["2014Q2"]
    assert (counts["check_same"], counts["check_different"]) == (1, 0)
    assert (counts["rows"], counts["updated"]) == (1, 1)
    with factory() as db:
        row = zip_rows(db)["2475"]
        assert row.revenue == 1_234_567.89
        assert (
            row.eps,
            row.announcement_date,
            row.raw_payload_id,
            row.collected_at,
        ) == kept[:4]
        assert row.data_json == {
            **kept[4],
            "revenue_element": "tifrs-bsci-ci:OperatingRevenue",
            "revenue_context": "YTD",
        }
        assert (
            db.scalar(
                select(FundamentalSnapshot.id).where(FundamentalSnapshot.id > row.id)
            )
            is None
        )  # no row added
        run = db.get(IngestionRun, result["run_id"])
        assert run.run_type == qx.REVENUE_RUN_TYPE and run.status == "success"
        assert run.records == 1
        assert run.metadata_json["coverage_manifest"]["2014Q2"]["updated"] == 1


def test_a_rerun_changes_nothing(factory, tmp_path):
    directory = seed_old(factory, tmp_path)
    assert fill(factory, directory)["totals"]["updated"] == 1
    again = fill(factory, directory)
    assert again["status"] == "success"
    assert again["totals"]["updated"] == 0 and again["totals"]["already_filled"] == 1
    with factory() as db:
        assert db.get(IngestionRun, again["run_id"]).records == 0


def test_a_rerun_of_xbrl_apply_keeps_the_filled_revenue(factory, tmp_path):
    with factory() as db:
        survivor = add_company(db, "2330", status="active")
        add_t163(db, survivor, Q, 5000.0, eps=4.0)
        add_company(db, "2475", bars_after=Q)
        db.commit()
    directory = tmp_path / "xbrl"
    store(directory, Q, archive(dict([SURVIVOR, DELISTED])))
    with factory() as db:
        first = qx.apply_archives(db, directory, Q, Q)
    assert first["quarters"]["2014Q2"]["inserted"] == 1
    assert fill(factory, directory)["totals"]["updated"] == 1
    with factory() as db:
        again = qx.apply_archives(db, directory, Q, Q)
    assert again["quarters"]["2014Q2"]["unchanged"] == 1
    with factory() as db:
        row = zip_rows(db)["2475"]
        assert row.revenue == 1_234_567.89 and row.eps == -0.31
        assert row.data_json["revenue_element"] == "tifrs-bsci-ci:OperatingRevenue"


def test_a_dry_run_writes_nothing(factory, tmp_path):
    directory = seed_old(factory, tmp_path)
    result = fill(factory, directory, dry_run=True)
    assert result["status"] == "success" and result["run_id"] is None
    counts = result["quarters"]["2014Q2"]
    assert (counts["would_update"], counts["updated"]) == (1, 0)
    with factory() as db:
        assert zip_rows(db)["2475"].revenue is None
        assert db.scalar(select(IngestionRun.id)) is None


def test_a_different_revenue_stops_before_the_quarter_is_written(factory, tmp_path):
    with factory() as db:
        survivor = add_company(db, "2330", status="active")
        add_t163(db, survivor, Q, 5002.0, eps=4.0)  # 2 thousand off
        add_zip_row(db, add_company(db, "2475"), Q, DELISTED)
        db.commit()
    directory = tmp_path / "xbrl"
    store(directory, Q, archive(dict([SURVIVOR, DELISTED])))
    result = fill(factory, directory)
    assert result["status"] == "failed" and "different 1" in result["aborted"]
    assert "revenue" in result["aborted"]
    assert result["quarters"]["2014Q2"]["differences"] == [
        "2330 tifrs-bsci-ci:OperatingRevenue 5000.0 != 5002.0"
    ]
    with factory() as db:
        assert zip_rows(db)["2475"].revenue is None
        run = db.get(IngestionRun, result["run_id"])
        assert run.status == "failed" and run.records == 0


def test_one_thousand_off_is_the_same(factory, tmp_path):
    with factory() as db:
        survivor = add_company(db, "2330", status="active")
        add_t163(db, survivor, Q, 5001.0, eps=4.0)
        db.commit()
    directory = tmp_path / "xbrl"
    store(directory, Q, archive(dict([SURVIVOR])))
    assert fill(factory, directory)["quarters"]["2014Q2"]["check_same"] == 1


def test_a_later_quarter_is_not_reached_after_a_stop(factory, tmp_path):
    earlier = Quarter(2014, 1)
    with factory() as db:
        survivor = add_company(db, "2330", status="active")
        add_t163(db, survivor, earlier, 9.0)  # the archive says 5,000
        add_t163(db, survivor, Q, 5000.0)
        add_zip_row(db, add_company(db, "2475"), Q, DELISTED)
        db.commit()
    directory = tmp_path / "xbrl"
    store(
        directory,
        earlier,
        archive(dict([old_member("2330", "5000000", quarter=earlier)])),
    )
    store(directory, Q, archive(dict([SURVIVOR, DELISTED])))
    result = fill(factory, directory, start=earlier, end=Q)
    assert result["status"] == "failed" and sorted(result["quarters"]) == ["2014Q1"]
    with factory() as db:
        assert zip_rows(db)["2475"].revenue is None


def test_more_than_one_percent_missing_in_the_check_stops(factory, tmp_path):
    with factory() as db:
        for symbol in ("2330", "2317"):
            add_t163(db, add_company(db, symbol, status="active"), Q, 5000.0)
        db.commit()
    directory = tmp_path / "xbrl"
    store(directory, Q, archive(dict([SURVIVOR])))  # 2317 is not in it
    result = fill(factory, directory)
    assert result["status"] == "failed" and "missing 1" in result["aborted"]


def test_a_check_that_compared_nothing_stops(factory, tmp_path):
    with factory() as db:
        add_zip_row(db, add_company(db, "2475"), Q, DELISTED)
        db.commit()
    directory = tmp_path / "xbrl"
    store(directory, Q, archive(dict([DELISTED])))
    result = fill(factory, directory)
    assert result["status"] == "failed" and "same 0" in result["aborted"]


def test_a_different_report_format_stops(factory, tmp_path):
    with factory() as db:
        survivor = add_company(db, "2330", status="active")
        add_t163(db, survivor, Q, 5000.0, report_format="bank")
        db.commit()
    directory = tmp_path / "xbrl"
    store(directory, Q, archive(dict([SURVIVOR])))
    result = fill(factory, directory)
    assert result["status"] == "failed" and "format mismatch 1" in result["aborted"]


def test_rows_left_empty_are_counted_by_reason(factory, tmp_path):
    no_revenue = (
        name_of("6497", Q),
        xml_instance(Q, [(*EPS, "YTD", "-1.00")]),
    )
    changed = old_member("1333", "1000")
    with factory() as db:
        survivor = add_company(db, "2330", status="active")
        add_t163(db, survivor, Q, 5000.0, eps=4.0)
        add_zip_row(db, add_company(db, "6497"), Q, no_revenue)
        add_zip_row(db, add_company(db, "3087"), Q, old_member("3087", "1000"))
        add_zip_row(db, add_company(db, "1333"), Q, (changed[0], b"another file"))
        add_zip_row(db, add_company(db, "2475"), Q, DELISTED)
        db.commit()
    directory = tmp_path / "xbrl"
    # 3087 filed nothing for the quarter.
    store(directory, Q, archive(dict([SURVIVOR, DELISTED, no_revenue, changed])))
    result = fill(factory, directory)
    counts = result["quarters"]["2014Q2"]
    assert (counts["rows"], counts["updated"]) == (4, 1)
    assert (counts["no_revenue"], counts["no_member"], counts["member_changed"]) == (
        1,
        1,
        1,
    )
    assert counts["left_empty"] == {
        "member_changed": ["1333"],
        "no_member": ["3087"],
        "no_revenue": ["6497"],
    }
    with factory() as db:
        rows = zip_rows(db)
        assert rows["2475"].revenue == 1_234_567.89
        assert all(rows[s].revenue is None for s in ("6497", "3087", "1333"))


def test_an_ifrs_17_insurer_stays_empty_and_is_counted(factory, tmp_path):
    insurer = new_member("2867", "9,000,000", industry="ins", quarter=IFRS17)
    general = new_member("2330", "5,000,000", quarter=IFRS17)
    gone = new_member("2475", "1,234,567,890", quarter=IFRS17)
    with factory() as db:
        survivor = add_company(db, "2330", status="active")
        add_t163(db, survivor, IFRS17, 5000.0)
        # t163sb04's IFRS 17 insurers have no revenue: not in the check.
        active_insurer = add_company(db, "2882", status="active")
        add_t163(db, active_insurer, IFRS17, None, report_format="insurance")
        add_zip_row(db, add_company(db, "2867"), IFRS17, insurer)
        add_zip_row(db, add_company(db, "2475"), IFRS17, gone)
        db.commit()
    directory = tmp_path / "xbrl"
    store(directory, IFRS17, archive(dict([insurer, general, gone])))
    result = fill(factory, directory, start=IFRS17, end=IFRS17)
    assert result["status"] == "success", result
    counts = result["quarters"]["2026Q1"]
    assert (counts["check_same"], counts["check_missing"]) == (1, 0)
    assert (counts["not_applicable"], counts["updated"]) == (1, 1)
    assert counts["left_empty"] == {"not_applicable": ["2867"]}
    with factory() as db:
        rows = zip_rows(db)
        assert rows["2867"].revenue is None
        assert rows["2475"].revenue == 1_234_567.89
        assert rows["2475"].data_json["revenue_element"] == "ifrs-full:Revenue"


def test_an_unreadable_member_is_counted_and_left_empty(factory, tmp_path):
    broken = (name_of("1501", Q), b"<xbrl><unclosed></xbrl>")
    with factory() as db:
        survivor = add_company(db, "2330", status="active")
        add_t163(db, survivor, Q, 5000.0)
        add_zip_row(db, add_company(db, "1501"), Q, broken)
        db.commit()
    directory = tmp_path / "xbrl"
    store(directory, Q, archive(dict([SURVIVOR, broken])))
    counts = fill(factory, directory)["quarters"]["2014Q2"]
    assert counts["unreadable"] == 1 and counts["left_empty"] == {
        "unreadable": ["1501"]
    }


# --- the command --------------------------------------------------------------------------

REVENUE_ARGV = ["fundamentals", "xbrl-revenue", "--start", "2013Q1", "--end", "2026Q3"]


def test_the_cli_parses_the_command_and_holds_maintenance_only_to_write(
    monkeypatch, tmp_path
):
    import worker.cli as cli_module

    (tmp_path / "stock.db").write_bytes(b"")
    (tmp_path / "research-db.json").write_text('{"purpose": "research_history"}')
    monkeypatch.setattr(cli_module, "DB_PATH", tmp_path / "stock.db")
    seen = []
    monkeypatch.setattr(
        cli_module,
        "run_xbrl_revenue",
        lambda *args, **kwargs: seen.append((args, kwargs)) or {"status": "success"},
    )

    class NoHold:
        def __init__(self, *args, **kwargs):
            raise AssertionError("a dry run holds no maintenance mode")

    monkeypatch.setattr(cli_module.scheduled_job, "MaintenanceHold", NoHold)
    assert _cli(monkeypatch, REVENUE_ARGV + ["--dir", "/x", "--dry-run"]) == 0
    assert seen == [(("/x", "2013Q1", "2026Q3"), {"dry_run": True})]
    parser_args = argparse.Namespace(
        command="fundamentals", fundamentals_command="xbrl-revenue", dry_run=False
    )
    assert cli_module.maintenance_guarded(parser_args) == "fundamentals xbrl-revenue"
    parser_args.dry_run = True
    assert cli_module.maintenance_guarded(parser_args) is None


@pytest.mark.parametrize("dry_run", [False, True])
def test_the_command_refuses_without_the_research_marker(
    monkeypatch, tmp_path, capsys, dry_run
):
    import worker.cli as cli_module

    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr(cli_module, "DB_PATH", tmp_path / "stock.db")

    def never(*args, **kwargs):
        raise AssertionError("no session without the research marker")

    monkeypatch.setattr(cli_module, "run_xbrl_revenue", never)
    argv = REVENUE_ARGV + ["--dir", str(tmp_path)] + (["--dry-run"] if dry_run else [])
    assert _cli(monkeypatch, argv) == 2
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "refused" and "research-db.json" in out["error"]


def test_a_failed_fill_exits_1(monkeypatch, tmp_path):
    import worker.cli as cli_module

    (tmp_path / "stock.db").write_bytes(b"")
    (tmp_path / "research-db.json").write_text('{"purpose": "research_history"}')
    monkeypatch.setattr(cli_module, "DB_PATH", tmp_path / "stock.db")
    monkeypatch.setattr(
        cli_module, "run_xbrl_revenue", lambda *a, **k: {"status": "failed"}
    )
    assert _cli(monkeypatch, REVENUE_ARGV + ["--dir", "/x", "--dry-run"]) == 1


def test_a_bad_quarter_is_a_failed_result():
    assert qx.run_xbrl_revenue("/x", "2013Q5", "2014Q1")["status"] == "failed"


# --- review of PR #1658 -------------------------------------------------------------------


def test_a_format_none_of_whose_companies_is_the_same_stops(factory, tmp_path):
    """101 general companies the same and one bank read nowhere: under 1% missing."""

    members = {}
    with factory() as db:
        for number in range(101):
            symbol = f"{1100 + number}"
            add_t163(db, add_company(db, symbol, status="active"), Q, 5000.0)
            members.update([old_member(symbol, "5000000")])
        bank = add_company(db, "2801", status="active")
        add_t163(db, bank, Q, 900.0, report_format="bank")
        add_zip_row(db, add_company(db, "2475"), Q, DELISTED)
        db.commit()
    # The bank's revenue only in a note's taxonomy: not read.
    members[name_of("2801", Q, industry="basi")] = xml_instance(
        Q, [("tifrs-notes", NOTES, "NetIncome", "YTD", "900000")]
    )
    members.update([DELISTED])
    directory = tmp_path / "xbrl"
    store(directory, Q, archive(members))
    result = fill(factory, directory)
    assert result["status"] == "failed", result
    assert "formats with none the same ['bank']" in result["aborted"]
    counts = result["quarters"]["2014Q2"]
    assert counts["check_by_format"] == {"bank": [1, 0], "general": [101, 101]}
    assert counts["check_missing"] == 1 and counts["check_unmatched_formats"] == [
        "bank"
    ]
    with factory() as db:
        assert zip_rows(db)["2475"].revenue is None


def test_the_counts_by_format_are_in_the_output(factory, tmp_path):
    directory = seed_old(factory, tmp_path)
    counts = fill(factory, directory)["quarters"]["2014Q2"]
    assert counts["check_by_format"] == {"general": [1, 1]}
    assert counts["check_unmatched_formats"] == []


def test_a_revenue_already_there_is_never_overwritten(factory, tmp_path):
    directory = seed_old(factory, tmp_path)
    with factory() as db:
        row = zip_rows(db)["2475"]
        row.revenue = 42.0  # differs from the archive's 1,234,567.89
        details = dict(row.data_json)
        db.commit()
    counts = fill(factory, directory)["quarters"]["2014Q2"]
    assert (counts["already_filled"], counts["updated"]) == (1, 0)
    with factory() as db:
        row = zip_rows(db)["2475"]
        assert row.revenue == 42.0 and row.data_json == details


def test_a_row_of_another_source_is_left_alone(factory, tmp_path):
    """A delisted company's t163sb04 row with no revenue, its member in the archive."""

    other_member = old_member("2476", "777000")
    with factory() as db:
        survivor = add_company(db, "2330", status="active")
        add_t163(db, survivor, Q, 5000.0, eps=4.0)
        add_zip_row(db, add_company(db, "2475"), Q, DELISTED)
        add_t163(db, add_company(db, "2476"), Q, None)
        db.commit()
    directory = tmp_path / "xbrl"
    store(directory, Q, archive(dict([SURVIVOR, DELISTED, other_member])))
    result = fill(factory, directory)
    assert result["totals"]["updated"] == 1 and result["totals"]["rows"] == 1
    with factory() as db:
        kept = db.scalar(
            select(FundamentalSnapshot)
            .join(Instrument, Instrument.id == FundamentalSnapshot.instrument_id)
            .where(Instrument.symbol == "2476")
        )
        assert kept.source == qx.T163SB04_SOURCE and kept.revenue is None
        assert kept.data_json == {"report_format": "general"}
