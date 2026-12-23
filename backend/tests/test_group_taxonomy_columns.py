"""The product groups' taxonomy gate reads columns, not whole rows (#1794), and answers as it did.

``reference_statuses`` is ``app.api._product_group_taxonomy_statuses`` as it was before #1794.
"""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import event, select

from app.api import _product_group_taxonomy_statuses
from app.models import GroupMembership, Instrument, ThemeGroup
from app.news import _is_verified_theme_for_instrument, is_verified_theme
from app.taxonomy import INDUSTRY_DISPLAY_ZH, canonical_group_id
from test_plan_tracking import fresh_session

AS_OF = date(2026, 12, 18)
OPEN = date(2026, 9, 8)
OFFICIAL = "TWSE official OpenAPI;exchange=TWSE"


def reference_statuses(db, as_of):
    groups = db.scalars(
        select(ThemeGroup).where(
            ThemeGroup.active.is_(True), ThemeGroup.source.like("%official OpenAPI%")
        )
    ).all()
    statuses = {group.id: bool(is_verified_theme(group)) for group in groups}
    seen = {group_id: 0 for group_id in statuses}
    rows = db.execute(
        select(GroupMembership, Instrument, ThemeGroup)
        .join(Instrument, Instrument.id == GroupMembership.instrument_id)
        .join(ThemeGroup, ThemeGroup.id == GroupMembership.group_id)
        .where(
            GroupMembership.group_id.in_(list(statuses)),
            GroupMembership.valid_from <= as_of,
            GroupMembership.valid_to.is_(None) | (GroupMembership.valid_to >= as_of),
            Instrument.status == "active",
        )
    ).all()
    for membership, instrument, group in rows:
        if "official OpenAPI" not in str(membership.source or ""):
            continue
        seen[group.id] += 1
        statuses[group.id] = statuses[group.id] and _is_verified_theme_for_instrument(
            group, membership, instrument
        )
    return {
        group_id: status and seen[group_id] > 0 for group_id, status in statuses.items()
    }


def _industry(db, label, **extra):
    values = dict(
        id=canonical_group_id("industry", label),
        name=f"Industry · {label}",
        display_name_zh=INDUSTRY_DISPLAY_ZH[label],
        name_status="official",
        group_type="official_industry",
        source="official OpenAPI",
        active=True,
    )
    group = ThemeGroup(**{**values, **extra})
    db.add(group)
    db.flush()
    return group


def _member(db, group, symbol, industry, *, source=OFFICIAL, valid_to=None, **extra):
    values = dict(
        market="TW", exchange="TWSE", symbol=symbol, name=symbol,
        instrument_type="stock", status="active", industry=industry,
    )  # fmt: skip
    instrument = Instrument(**{**values, **extra})
    db.add(instrument)
    db.flush()
    db.add(
        GroupMembership(
            group_id=group.id,
            instrument_id=instrument.id,
            source=source,
            valid_from=OPEN,
            valid_to=valid_to,
        )
    )
    db.flush()


@pytest.fixture
def groups(db):
    """name -> (group, whether the gate passes it)."""
    good = _industry(db, "Semiconductor")
    _member(db, good, "2330", "24")
    # Rows the gate does not read: a legacy source, a closed membership, a delisted stock.
    _member(db, good, "9001", "01", source="legacy")
    _member(db, good, "9002", "01", valid_to=date(2026, 12, 1))
    _member(db, good, "9003", "01", status="delisted")
    wrong_code = _industry(db, "Cement")
    _member(db, wrong_code, "1101", "01")
    _member(db, wrong_code, "2331", "24")
    wrong_exchange = _industry(db, "Construction")
    _member(db, wrong_exchange, "5508", "14", source=OFFICIAL.replace("=TWSE", "=TPEx"))
    unnamed = _industry(db, "Food", display_name_zh="")
    _member(db, unnamed, "1201", "02")
    empty = _industry(db, "Tourism")
    etf = ThemeGroup(
        id=canonical_group_id("etf", "bond"), name="ETF · bond", display_name_zh="債券 ETF",
        name_status="official", group_type="etf", source="official OpenAPI", active=True,
    )  # fmt: skip
    db.add(etf)
    db.flush()
    _member(db, etf, "00679B", None, instrument_type="etf", etf_category="bond")
    db.commit()
    return {
        "good": (good.id, True),
        "wrong_code": (wrong_code.id, False),
        "wrong_exchange": (wrong_exchange.id, False),
        "unnamed": (unnamed.id, False),
        "empty": (empty.id, False),
        "etf": (etf.id, True),
    }


@pytest.fixture
def db():
    with fresh_session() as session:
        yield session


def test_the_gate_answers_as_before_for_every_kind_of_group(db, groups):
    db.expunge_all()
    statuses = _product_group_taxonomy_statuses(db, AS_OF)
    assert {name: statuses[key] for name, (key, _) in groups.items()} == {
        name: passes for name, (_, passes) in groups.items()
    }
    assert statuses == reference_statuses(db, AS_OF)


def _loaded_whole(db, read):
    """The classes whose rows READ makes objects of; counted as they load, since the session keeps none alive."""
    db.expunge_all()
    loaded = set()

    event.listen(db, "loaded_as_persistent", lambda _s, row: loaded.add(type(row)))
    read(db, AS_OF)
    return loaded


def test_no_member_row_is_loaded_whole(db, groups):
    assert _loaded_whole(db, _product_group_taxonomy_statuses) == {ThemeGroup}


def test_the_check_above_sees_the_rows_the_old_reading_loaded(db, groups):
    assert _loaded_whole(db, reference_statuses) == {
        ThemeGroup,
        GroupMembership,
        Instrument,
    }
