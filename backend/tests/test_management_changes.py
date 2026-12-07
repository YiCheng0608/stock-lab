"""Management changes of the research DB, from material-information subjects (#1324, #1355).

The subjects are made up in the shape of the research DB's ``events`` rows of
MOPS material information (``source=mops_material_information``,
``event_type=material_information``, ``details_json`` with 發言時間 as
``153655`` or ``15:36:55``).
"""

from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path

import pytest
from sqlalchemy import create_engine, inspect, select
from sqlalchemy.orm import sessionmaker

from app.db import enable_sqlite_foreign_keys
from app.migrations import upgrade_database
from app.models import Event, Instrument, ManagementChange
from worker import management_changes as mc

# --- the subject rules ------------------------------------------------------------


@pytest.mark.parametrize(
    "title, roles",
    [
        ("公告本公司總經理異動", ("總經理",)),
        ("公告本公司執行長辭任", ("執行長",)),
        ("本公司財務主管及會計主管異動", ("財務主管", "會計主管")),
        # 財會主管 is the two officers (#1355 decision 7483459062).
        ("公告本公司財會主管變更", ("財務主管", "會計主管")),
        ("公告本公司稽核主管異動", ("稽核主管",)),
        ("公告本公司研發主管異動", ("研發主管",)),
        ("公告本公司董事長變動", ("董事長",)),
        ("公告本公司發言人異動", ("發言人",)),
        # The longer name first: 代理發言人 is not also 發言人.
        ("公告本公司代理發言人異動", ("代理發言人",)),
        ("公告本公司發言人及代理發言人異動", ("發言人", "代理發言人")),
        # 副總經理 and 副董事長 are not 總經理 and 董事長.
        ("公告本公司副總經理異動", None),
        ("公告本公司副董事長辭任", None),
        ("公告本公司副總經理及總經理異動", ("總經理",)),
        ("公告本公司董事長暨總經理退休", ("董事長", "總經理")),
        # No change word, or one across a sentence break.
        ("本公司總經理出席法說會", None),
        ("異動公告：本公司總經理", None),
        ("公告本公司董事會決議股利分派", None),
        # Whitespace and line breaks are removed first.
        ("公告 本公司\n總經理  異動", ("總經理",)),
        # One role is one row even when written twice.
        ("總經理異動及新任總經理就任", ("總經理",)),
    ],
)
def test_the_roles_a_subject_names_with_a_change(title, roles):
    subject = mc.classify(title)
    if roles is None:
        assert subject is None
    else:
        assert subject is not None and subject.roles == roles


def test_the_change_word_starts_within_twelve_characters_after_the_officer():
    # 12 characters between them count; 13 do not.
    assert mc.classify("總經理" + "甲" * 12 + "異動").roles == ("總經理",)
    assert mc.classify("總經理" + "甲" * 13 + "異動") is None
    # 執行長暨副總經理及公司治理主管 + 異動: exactly 12 between.
    assert mc.classify("公告本公司共同執行長暨副總經理及公司治理主管異動").roles == (
        "執行長",
    )


# --- management_change_v2 (#1355 scope 1) -----------------------------------------


@pytest.mark.parametrize(
    "title, roles",
    [
        # The change word before the officer.
        ("公告本公司新任總經理", ("總經理",)),
        ("公告本公司變更發言人", ("發言人",)),
        ("變更本公司內部稽核主管", ("稽核主管",)),
        ("本公司董事會委任王大明先生擔任總經理", ("總經理",)),
        ("公告變更本公司發言人及代理發言人", ("發言人", "代理發言人")),
        # ...within WINDOW_BEFORE characters: 12 count, 13 do not.
        ("新任" + "甲" * 12 + "總經理", ("總經理",)),
        ("新任" + "甲" * 13 + "總經理", None),
        # ...not across a sentence break or 由, nor another post's change, nor
        # staying on, nor another matter.
        ("總經理辭任並由財務主管代理", ("總經理",)),
        ("公告新任，本公司總經理", None),
        ("公告本公司第七屆新任董事推選董事長", None),
        ("董事會決議委任謝志偉續任總經理", None),
        ("公告變更113/8/12授權董事長於美國購置不動產案", None),
        ("本公司即日起辭任兆基屋管股份有限公司之董事長及法人董事", None),
        ("變更公司發言人", ("發言人",)),
        # ...and not the change word right after another officer.
        ("董事長辭任總經理代理", ("董事長",)),
        ("公告本公司董事長辭任及新任總經理", ("董事長", "總經理")),
        # Change words added in v2.
        ("公告本公司研發主管離職", ("研發主管",)),
        ("公告本公司研發主管卸任", ("研發主管",)),
        ("公告本公司更換財務主管", ("財務主管",)),
        ("公告本公司董事會通過總經理任命案", ("總經理",)),
        ("公告本公司董事會通過總經理委任案", ("總經理",)),
        ("本公司董事會通過總經理聘任案", ("總經理",)),
        ("公告本公司董事長由總經理吳敏求先生接任", ("董事長", "總經理")),
        ("本公司內部稽核主管調任案", ("稽核主管",)),
        ("公告本公司董事長改派代表人", ("董事長",)),
        # 選任、當選、推選 are not (#1355 decision 7483457745).
        ("公告本公司董事會選任董事長", None),
        ("公告本公司董事會推選李三蓮續任董事長", None),
        ("本公司董事當選董事長", None),
        # One name for two officers.
        ("公告本公司財務暨會計主管異動", ("財務主管", "會計主管")),
        ("公告本公司財務及會計主管異動", ("財務主管", "會計主管")),
        ("公告本公司財務、會計主管異動", ("財務主管", "會計主管")),
        ("公告本公司財務會計主管異動", ("財務主管", "會計主管")),
        ("公告本公司會計/財務主管異動", ("會計主管", "財務主管")),
        ("公告本公司會計暨財務主管異動", ("會計主管", "財務主管")),
        ("公告本公司財會主管異動", ("財務主管", "會計主管")),
        ("公告本公司財務長異動", None),
        # A list: every officer, however long (v1 stopped at 12 characters).
        (
            "公告本公司會計主管、代理發言人及公司治理主管異動",
            ("會計主管", "代理發言人"),
        ),
        (
            "公告本公司發言人暨財務主管兼任會計主管及代理發言人異動事宜",
            ("發言人", "財務主管", "會計主管", "代理發言人"),
        ),
        (
            "公告本公司之公司治理主管、財務主管、會計主管、發言人及代理發言人異動",
            ("財務主管", "會計主管", "發言人", "代理發言人"),
        ),
        # ...a list is joined by 、及暨與和/兼並或: a long gap without one, or a
        # change word or a sentence break in it, is no list.
        ("總經理" + "甲" * 13 + "發言人異動", ("發言人",)),
        ("總經理及獨立董事出席法說會，發言人異動", ("發言人",)),
        # ...a list right after an officer may hold other posts, each at most
        # WINDOW characters.
        (
            "公告本公司代理發言人、公司治理主管、資訊安全專責主管異動",
            ("代理發言人",),
        ),
        ("公告本公司發言人、" + "甲" * 12 + "、" + "乙" * 12 + "異動", ("發言人",)),
        ("公告本公司發言人、" + "甲" * 13 + "異動", None),
        ("公告本公司董事長訂定減資基準日(僅作為申請辦理減資變更登記之用)", None),
        # Near names: rooms, assistants, honorary and vice posts.
        ("公告本公司總經理室營運長職務異動", None),
        ("公告本公司董事長室副總經理退休", None),
        ("公告本公司董事長特助異動", None),
        ("公告本公司董事長特別助理異動", None),
        ("公告本公司榮譽董事長異動", None),
        ("本公司董事會決議聘任劉大光董事為榮譽董事長", None),
        ("公告本公司副執行長退休", None),
        # 代理 + an officer is not the officer (#1355 decision 7483458407).
        ("公告本公司代理總經理異動", None),
        ("公告本公司代理財務主管、代理會計主管異動", None),
        ("公告本公司新任代理總經理事宜", None),
        ("公告本公司新任代總經理", None),
        ("公告本公司副董事長及暫代總經理異動", None),
        ("公告本公司變更代發言人", None),
        ("公告本公司代理財務及會計主管異動", None),
        ("公告本公司總經理辭任並由財務主管代理總經理職務", ("總經理",)),
    ],
)
def test_the_v2_rules(title, roles):
    subject = mc.classify(title)
    if roles is None:
        assert subject is None
    else:
        assert subject is not None and subject.roles == roles


def test_the_v2_rules_keep_the_v1_marks():
    # The v1 marks are the same on what v2 adds.
    assert mc.classify("代重要子公司公告新任總經理").subsidiary is True
    assert mc.classify("更正本公司新任財務及會計主管").amendment is True
    assert mc.RULE_VERSION == "management_change_v2"
    assert "財會主管" not in mc.ROLES
    assert not set(mc.CHANGE_WORDS) & {"選任", "當選", "推選"}


@pytest.mark.parametrize(
    "title, hint",
    [
        ("公告本公司總經理異動", None),
        ("公告本公司總經理變更", None),
        ("公告本公司總經理辭任", "辭任"),
        ("公告本公司總經理辭職", "辭職"),
        ("公告本公司總經理請辭", "請辭"),
        ("公告本公司總經理解任", "解任"),
        ("公告本公司總經理退休", "退休"),
        ("公告本公司新任總經理", "新任"),
        ("公告本公司總經理新任", "新任"),
        ("公告本公司董事長辭任及新任董事長", "辭任、新任"),
        ("公告本公司研發主管離職", "離職"),
        ("公告本公司研發主管卸任", "卸任"),
        ("公告本公司更換發言人", None),
        ("公告本公司董事會通過總經理任命案", None),
    ],
)
def test_the_change_hint_is_only_what_the_subject_says(title, hint):
    assert mc.classify(title).change_hint == hint


@pytest.mark.parametrize(
    "title, amendment, subsidiary",
    [
        ("公告本公司總經理異動", False, False),
        ("補充公告本公司總經理異動", True, False),
        ("更正本公司財務主管異動公告", True, False),
        ("公告本公司新任總經理之簡歷變更", True, False),
        ("代子公司公告總經理異動", False, True),
        ("代子公司更正總經理異動", True, True),
        # Any subsidiary, not only the literal 代子公司 (#1324 decision 7456701049).
        ("代重要子公司威友光電(蘇州)有限公司補公告總經理異動", False, True),
        ("代本公司之子公司旺洲建設有限公司公告董事長異動案", False, True),
        ("公告本公司及轉投資子公司-嘉興和新精沖科技有限公司研發主管異動", False, True),
        # The other companies v2 adds (#1355 question 7483826018).
        ("代孫公司新松營造公告董事長異動", False, True),
        ("代曾孫公司廈門吉致電子有限公司公告總經理異動", False, True),
        ("代日本子行東京之星銀行公告財務主管異動", False, True),
        ("公告本公司之母公司李長榮化學工業股份有限公司發言人退休", False, True),
        # Announcing for another company without saying how it is related
        # (#1355 question 7483965472)...
        ("富邦金控代越南富邦人壽保險責任有限公司公告董事長異動", False, True),
        ("代國泰期貨公告總經理異動", False, True),
        ("本公司代太平洋崇光百貨股份有限公司公告內部稽核主管異動", False, True),
        (
            "中華開發金融控股股份有限公司代成熙一資產管理股份有限公司申報董事長變動事宜",
            False,
            True,
        ),
        # ...not 代工, 代理, 代行, nor a 代…公告 far into the subject.
        ("本公司聘任代工產品事業群總經理公告", False, False),
        ("公告本公司代理發言人異動", False, False),
        ("公告本公司總經理異動並由副總經理代行職務暨公告", False, False),
        ("公告本公司董事會通過總經理異動案及代子公司公告", False, True),
        # 代 at character 23 of the subject: past PROXY_WITHIN.
        (
            "公告本公司第十屆第三次董事會通過總經理異動案及代某某有限公司公告",
            False,
            False,
        ),
        # 轉投資 alone is not another company's officer.
        (
            "本公司黃總經理為專心開發本公司大陸地區轉投資業務擬請辭總經理職務",
            False,
            False,
        ),
    ],
)
def test_amendments_and_subsidiaries_are_marked(title, amendment, subsidiary):
    subject = mc.classify(title)
    assert (subject.amendment, subject.subsidiary) == (amendment, subsidiary)


@pytest.mark.parametrize(
    "title, base",
    [
        ("公告本公司總經理異動", "公告本公司總經理異動"),
        ("公告本公司總經理異動（發言時間 17:01:02）", "公告本公司總經理異動"),
        ("公告本公司總經理異動（#2）", "公告本公司總經理異動"),
    ],
)
def test_the_same_day_suffixes_are_the_collects(title, base):
    from worker.pipeline import _base_event_title

    assert mc.base_title(title) == base == _base_event_title(title)


@pytest.mark.parametrize(
    "value, clock",
    [
        ("153655", "15:36:55"),
        ("15:36:55", "15:36:55"),
        ("93655", "09:36:55"),
        ("", None),
        (None, None),
        ("1536", None),
    ],
)
def test_the_announcement_time(value, clock):
    assert mc.announcement_time(value) == clock


# --- the backfill -----------------------------------------------------------------


@pytest.fixture
def factory(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'research.db'}")
    enable_sqlite_foreign_keys(engine)
    upgrade_database(engine)
    yield sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    engine.dispose()


def add_instrument(db, symbol):
    instrument = Instrument(
        market="TW",
        exchange="TWSE",
        symbol=symbol,
        name=symbol,
        instrument_type="stock",
        status="active",
    )
    db.add(instrument)
    db.flush()
    return instrument.id


def add_event(
    db,
    instrument_id,
    day,
    title,
    *,
    clock="153655",
    source=mc.SOURCE,
    event_type=mc.EVENT_TYPE,
):
    details = {"主旨": title}
    if clock is not None:
        details["發言時間"] = clock
    event = Event(
        instrument_id=instrument_id,
        event_date=day,
        event_type=event_type,
        title=title,
        details_json=details,
        source=source,
    )
    db.add(event)
    db.flush()
    return event.id


def rows(factory):
    with factory() as db:
        return {
            (row.event_id, row.role): (
                row.instrument_id,
                row.announced_date,
                row.announced_time,
                row.change_hint,
                row.amendment,
                row.title,
                row.rule_version,
            )
            for row in db.scalars(select(ManagementChange))
        }


def events_snapshot(factory):
    with factory() as db:
        return [
            (e.id, e.instrument_id, e.event_date, e.title, e.details_json, e.source)
            for e in db.scalars(select(Event).order_by(Event.id))
        ]


# A later rule version, for the version checks.
CURRENT = mc.RULE_VERSION
NEXT = "management_change_next"
D1 = date(2010, 3, 15)
D2 = date(2016, 6, 1)
D3 = date(2023, 11, 20)


@pytest.fixture
def seeded(factory):
    with factory() as db:
        a = add_instrument(db, "1101")
        b = add_instrument(db, "2330")
        ids = {
            "ceo": add_event(db, a, D1, "公告本公司總經理辭任"),
            "two": add_event(
                db, b, D2, "公告本公司財務主管及會計主管異動", clock="16:05:00"
            ),
            "vice": add_event(db, a, D2, "公告本公司副總經理異動"),
            "deputy": add_event(db, b, D3, "公告本公司代理發言人異動", clock=None),
            "sub": add_event(db, a, D3, "代子公司公告總經理異動"),
            "sub_own": add_event(db, b, D3, "公告本公司及轉投資子公司研發主管異動"),
            "amend": add_event(db, b, D3, "補充公告本公司董事長異動"),
            "suffix": add_event(
                db, a, D3, "公告本公司稽核主管異動（發言時間 17:01:02）", clock="170102"
            ),
            "other": add_event(db, a, D3, "公告本公司董事會決議股利分派"),
            "early": add_event(db, a, date(2004, 1, 31), "公告本公司總經理異動"),
            "halt": add_event(
                db,
                a,
                D3,
                "總經理異動",
                source="tpex_suspension_history",
                event_type="suspension",
            ),
        }
        db.commit()
    return a, b, ids


def test_each_officer_of_each_announcement_is_one_row(factory, seeded):
    a, b, ids = seeded
    before = events_snapshot(factory)
    with factory() as db:
        result = mc.backfill(db)
    assert result["status"] == "success" and result["requests"] == 0
    assert result["start"] == "2004-02-01" and result["end"] == D3.isoformat()
    v = mc.RULE_VERSION
    assert rows(factory) == {
        (ids["ceo"], "總經理"): (
            a,
            D1,
            "15:36:55",
            "辭任",
            False,
            "公告本公司總經理辭任",
            v,
        ),
        (ids["two"], "財務主管"): (
            b,
            D2,
            "16:05:00",
            None,
            False,
            "公告本公司財務主管及會計主管異動",
            v,
        ),
        (ids["two"], "會計主管"): (
            b,
            D2,
            "16:05:00",
            None,
            False,
            "公告本公司財務主管及會計主管異動",
            v,
        ),
        (ids["deputy"], "代理發言人"): (
            b,
            D3,
            None,
            None,
            False,
            "公告本公司代理發言人異動",
            v,
        ),
        (ids["amend"], "董事長"): (
            b,
            D3,
            "15:36:55",
            None,
            True,
            "補充公告本公司董事長異動",
            v,
        ),
        # The same-day suffix is not part of the subject.
        (ids["suffix"], "稽核主管"): (
            a,
            D3,
            "17:01:02",
            None,
            False,
            "公告本公司稽核主管異動",
            v,
        ),
    }
    assert result["subsidiary_not_written"] == 2
    assert result["subsidiary_with_own"] == 1
    assert result["announcements"] == 5 and result["amendments"] == 1
    assert result["own_announcements"] == 4 and result["rows"] == 6
    assert result["inserted"] == 6 and result["changed"] == 6
    assert result["roles"]["財務主管"] == 1 and "發言人" not in result["roles"]
    assert result["change_hints_own"] == {"none": 3, "辭任": 1}
    assert result["by_year"]["2023"] == {
        "announcements": 3,
        "own_announcements": 2,
        "own_companies": 2,
        "amendments": 1,
        "subsidiary": 2,
        "subsidiary_with_own": 1,
        "rows": 3,
    }
    assert set(result["by_year"]) == {str(year) for year in range(2004, 2024)}
    # events is read only.
    assert events_snapshot(factory) == before


def test_a_rerun_writes_nothing(factory, seeded):
    with factory() as db:
        first = mc.backfill(db)
    kept = rows(factory)
    with factory() as db:
        second = mc.backfill(db)
    assert second["inserted"] == second["updated"] == second["removed"] == 0
    assert second["changed"] == 0
    assert second["unchanged"] == first["rows"] == 6
    assert rows(factory) == kept


def test_another_rule_version_needs_reapply(factory, seeded, monkeypatch):
    with factory() as db:
        mc.backfill(db)
    kept = rows(factory)
    monkeypatch.setattr(mc, "RULE_VERSION", NEXT)
    with factory() as db:
        with pytest.raises(ValueError, match="--reapply"):
            mc.backfill(db)
    assert rows(factory) == kept
    with factory() as db:
        result = mc.backfill(db, reapply=True)
    assert result["replaced_rule_versions"] == {CURRENT: 6}
    assert result["updated"] == 6 and result["inserted"] == 0
    assert {value[-1] for value in rows(factory).values()} == {NEXT}
    # Rewritten, a rerun is unchanged, with or without --reapply.
    with factory() as db:
        assert mc.backfill(db)["changed"] == 0
    with factory() as db:
        assert mc.backfill(db, reapply=True)["changed"] == 0


def test_another_rule_version_outside_the_range_stops_any_run(
    factory, seeded, monkeypatch
):
    # A short range under a new version must not leave two versions in the
    # table (#1325 review 7457554660 1).
    with factory() as db:
        mc.backfill(db)
    kept = rows(factory)
    monkeypatch.setattr(mc, "RULE_VERSION", NEXT)
    for reapply in (False, True):
        with factory() as db:
            with pytest.raises(ValueError, match="outside 2016-01-01..2016-12-31"):
                mc.backfill(db, date(2016, 1, 1), date(2016, 12, 31), reapply=reapply)
    assert rows(factory) == kept
    # Over the whole table --reapply rewrites them all.
    with factory() as db:
        result = mc.backfill(db, reapply=True)
    assert result["replaced_rule_versions"] == {CURRENT: 6}
    assert {value[-1] for value in rows(factory).values()} == {NEXT}


def test_reapply_removes_what_a_new_rule_no_longer_gives(factory, seeded, monkeypatch):
    a, b, ids = seeded
    with factory() as db:
        mc.backfill(db)
    monkeypatch.setattr(mc, "RULE_VERSION", NEXT)
    monkeypatch.setattr(
        mc,
        "_NAMES",
        mc.re.compile("代理發言人|副總經理|副董事長|財務主管|稽核主管|總經理|董事長"),
    )
    with factory() as db:
        result = mc.backfill(db, reapply=True)
    assert result["removed"] == 1
    assert (ids["two"], "會計主管") not in rows(factory)
    assert (ids["two"], "財務主管") in rows(factory)


@pytest.mark.parametrize(
    "title, capital",
    [
        ("本公司董事長決議變更註銷限制員工權利新股減資基準日", True),
        ("公告本公司董事長依股東會授權變更每股配股(息)率", True),
        ("公告本公司董事長決議變更現金股利發放日事宜", True),
        ("公告本公司董事長異動", False),
    ],
)
def test_share_and_capital_matters_are_marked(title, capital):
    # #1355 question 7484313892.
    assert mc.classify(title).capital_matter is capital


def test_the_proxy_word_is_within_the_first_21_characters():
    # 代 at index PROXY_WITHIN (the 21st character) counts; one further does not.
    assert mc.PROXY_WITHIN == 20
    assert mc.other_companies("甲" * 20 + "代某某公司公告總經理異動") == (mc.PROXY,)
    assert mc.other_companies("甲" * 21 + "代某某公司公告總經理異動") == ()


def test_the_counts_by_word_add_up_over_years(factory):
    with factory() as db:
        a = add_instrument(db, "1101")
        add_event(db, a, D2, "代孫公司甲公司公告董事長異動")
        add_event(db, a, D3, "代孫公司乙公司公告總經理異動")
        add_event(db, a, D3, "本公司代富邦期貨公告總經理異動")
        db.commit()
    with factory() as db:
        result = mc.backfill(db)
    assert result["subsidiary_not_written"] == 3
    assert result["subsidiary_by_word"]["孫公司"] == {"announcements": 2, "with_own": 0}
    assert result["subsidiary_by_word"][mc.PROXY] == {"announcements": 1, "with_own": 1}
    assert result["by_year"]["2016"]["subsidiary"] == 1
    assert result["by_year"]["2023"]["subsidiary"] == 2


def test_another_company_comes_before_a_capital_matter(factory):
    # Both: counted as another company's, not as a capital matter.
    title = "代子公司公告董事長決議變更現金股利發放日"
    subject = mc.classify(title)
    assert subject.subsidiary and subject.capital_matter
    with factory() as db:
        a = add_instrument(db, "1101")
        add_event(db, a, D3, title)
        db.commit()
    with factory() as db:
        result = mc.backfill(db)
    assert rows(factory) == {}
    assert result["subsidiary_not_written"] == 1
    assert result["capital_matter_not_written"] == 0


def test_share_and_capital_matters_are_counted_and_not_written(factory):
    with factory() as db:
        a = add_instrument(db, "1101")
        own = add_event(db, a, D3, "公告本公司董事長異動")
        add_event(db, a, D3, "公告本公司董事長決議變更現金股利發放日事宜")
        db.commit()
    with factory() as db:
        result = mc.backfill(db)
    assert set(rows(factory)) == {(own, "董事長")}
    assert result["capital_matter_not_written"] == 1
    assert result["announcements"] == 1 and result["subsidiary_not_written"] == 0


def test_acting_and_contract_work_are_not_announcements_for_another_company():
    # #1355 decision 7484002732: 代理總經理 is not the officer (decision
    # 7483458407), not a 代公告; 代工 keeps the other rules.
    assert mc.other_companies("公告本公司代理總經理異動") == ()
    assert mc.classify("公告本公司代理總經理異動") is None
    subject = mc.classify("公告本公司代工產品事業群總經理異動")
    assert subject.roles == ("總經理",) and subject.subsidiary is False
    assert mc.other_companies("代國泰期貨公告總經理異動") == (mc.PROXY,)
    assert mc.other_companies("代子公司及孫公司公告董事長異動") == ("子公司", "孫公司")


def test_other_companies_are_counted_by_word_and_not_written(factory):
    # #1355 decision 7483846628: 孫公司, 子行 and 母公司 as 子公司, each
    # counted apart.
    titles = [
        "代孫公司新松營造公告董事長異動",
        "代曾孫公司廈門吉致電子有限公司公告總經理異動",
        "本公司代孫公司美國第一銀行公告總經理異動",
        "代日本子行東京之星銀行公告財務主管異動",
        "公告本公司之母公司李長榮化學工業股份有限公司發言人退休",
        "代子公司公告總經理異動",
        "代子公司及孫公司公告董事長異動",
        "富邦金控代富邦期貨公告總經理異動",
        "本公司黃總經理為專心開發本公司大陸地區轉投資業務擬請辭總經理職務",
    ]
    with factory() as db:
        a = add_instrument(db, "1101")
        ids = [add_event(db, a, D3, title) for title in titles]
        db.commit()
    with factory() as db:
        result = mc.backfill(db)
    assert set(rows(factory)) == {(ids[-1], "總經理")}
    assert result["subsidiary_not_written"] == 8
    assert result["subsidiary_with_own"] == 2
    assert result["subsidiary_by_word"] == {
        "子公司": {"announcements": 2, "with_own": 0},
        "孫公司": {"announcements": 4, "with_own": 1},
        "子行": {"announcements": 1, "with_own": 0},
        "母公司": {"announcements": 1, "with_own": 1},
        "代公告": {"announcements": 1, "with_own": 0},
    }


def test_reapply_rewrites_the_v1_rows_as_v2(factory):
    # The research DB holds management_change_v1 rows (#1324): --reapply
    # rewrites them under the v2 rules (#1355 scope 4).
    titles = {
        "same": "公告本公司總經理辭任",
        "fk": "公告本公司財會主管異動",
        "joint": "公告本公司財務暨會計主管異動",
        "acting": "公告本公司代理總經理異動",
        "before": "公告本公司新任總經理",
    }
    v1_roles = {
        "same": ("總經理",),
        "fk": ("財會主管",),
        "joint": ("會計主管",),
        "acting": ("總經理",),
        "before": (),
    }
    with factory() as db:
        a = add_instrument(db, "1101")
        ids = {key: add_event(db, a, D3, title) for key, title in titles.items()}
        for key, roles in v1_roles.items():
            for role in roles:
                db.add(
                    ManagementChange(
                        event_id=ids[key],
                        instrument_id=a,
                        announced_date=D3,
                        announced_time="15:36:55",
                        role=role,
                        change_hint="辭任" if key == "same" else None,
                        amendment=False,
                        title=titles[key],
                        rule_version="management_change_v1",
                    )
                )
        db.commit()
    with factory() as db:
        with pytest.raises(ValueError, match="--reapply"):
            mc.backfill(db)
    with factory() as db:
        result = mc.backfill(db, reapply=True)
    assert result["replaced_rule_versions"] == {"management_change_v1": 4}
    assert {key: value[-1] for key, value in rows(factory).items()} == {
        (ids["same"], "總經理"): "management_change_v2",
        (ids["fk"], "財務主管"): "management_change_v2",
        (ids["fk"], "會計主管"): "management_change_v2",
        (ids["joint"], "財務主管"): "management_change_v2",
        (ids["joint"], "會計主管"): "management_change_v2",
        (ids["before"], "總經理"): "management_change_v2",
    }
    # same and joint's 會計主管 updated; fk's 財會主管 and acting's 總經理
    # removed; fk's two, joint's 財務主管 and before's 總經理 inserted.
    assert (result["updated"], result["removed"], result["inserted"]) == (2, 2, 4)
    assert rows(factory)[(ids["before"], "總經理")][3] == "新任"
    with factory() as db:
        assert mc.backfill(db)["changed"] == 0


def test_the_range_takes_only_its_dates(factory, seeded):
    a, b, ids = seeded
    with factory() as db:
        result = mc.backfill(db, D2, D2)
    assert set(rows(factory)) == {(ids["two"], "財務主管"), (ids["two"], "會計主管")}
    assert list(result["by_year"]) == ["2016"]
    # A later wider run adds the rest and leaves these as they are.
    with factory() as db:
        result = mc.backfill(db)
    assert result["unchanged"] == 2 and result["inserted"] == 4


def test_a_removed_event_takes_its_rows_with_it(factory, seeded):
    a, b, ids = seeded
    with factory() as db:
        mc.backfill(db)
    with factory() as db:
        db.delete(db.get(Event, ids["two"]))
        db.commit()
    assert {key for key in rows(factory) if key[0] == ids["two"]} == set()


def test_the_table_must_exist_and_the_dates_be_in_order(tmp_path, factory):
    engine = create_engine(f"sqlite:///{tmp_path / 'empty.db'}")
    with sessionmaker(bind=engine)() as db:
        with pytest.raises(ValueError, match="management_changes"):
            mc.backfill(db)
    engine.dispose()
    with factory() as db:
        with pytest.raises(ValueError, match="2004-02-01"):
            mc.backfill(db, date(2004, 1, 1), D1)
        with pytest.raises(ValueError, match="before"):
            mc.backfill(db, D2, D1)
        # No material information at all: no last day to stop at.
        with pytest.raises(ValueError, match="no mops_material_information"):
            mc.backfill(db)


# --- the command ----------------------------------------------------------------------


def test_the_command_refuses_a_database_without_the_research_marker(
    tmp_path, monkeypatch, capsys
):
    from worker import cli

    monkeypatch.setattr(cli, "DB_PATH", tmp_path / "stock.db")
    (tmp_path / "stock.db").write_bytes(b"")
    monkeypatch.setattr("sys.argv", ["worker.cli", "management-changes", "backfill"])
    monkeypatch.setattr(
        cli,
        "run_management_changes_backfill",
        lambda *a, **k: pytest.fail("ran without the marker"),
    )
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == 2
    out = json.loads(capsys.readouterr().out)
    assert out["status"] == "refused" and "research-db.json" in out["error"]


def test_the_runner_refuses_too(tmp_path):
    (tmp_path / "stock.db").write_bytes(b"")
    result = mc.run_management_changes_backfill(db_path=tmp_path / "stock.db")
    assert result["status"] == "refused"


def test_the_command_holds_maintenance_and_sends_no_request():
    from worker import cli

    args = argparse.Namespace(
        command="management-changes", management_changes_command="backfill"
    )
    assert cli.maintenance_guarded(args) == "management-changes backfill"
    assert cli.backfill_command(args) is None


@pytest.mark.parametrize(
    "status, code", [("success", None), ("failed", 1), ("refused", 2)]
)
def test_the_command_passes_its_arguments_and_exits_by_status(
    monkeypatch, capsys, status, code
):
    from worker import cli

    seen = {}

    def fake(start, end, *, reapply, db_path):
        seen.update(start=start, end=end, reapply=reapply)
        return {"status": status}

    monkeypatch.setattr(cli, "research_command_refusal", lambda args: None)
    monkeypatch.setattr(cli, "maintenance_guarded", lambda args: None)
    monkeypatch.setattr(cli, "run_management_changes_backfill", fake)
    monkeypatch.setattr(
        "sys.argv",
        [
            "worker.cli",
            "management-changes",
            "backfill",
            "--start",
            "2010-01-01",
            "--end",
            "2010-12-31",
            "--reapply",
        ],
    )
    if code is None:
        cli.main()
    else:
        with pytest.raises(SystemExit) as stopped:
            cli.main()
        assert stopped.value.code == code
    assert seen == {"start": "2010-01-01", "end": "2010-12-31", "reapply": True}
    assert json.loads(capsys.readouterr().out)["status"] == status


# --- the migration --------------------------------------------------------------------


def test_the_migration_adds_an_empty_table_and_goes_down_again(tmp_path):
    pytest.importorskip("alembic")
    from alembic import command
    from alembic.config import Config

    from app import migrations
    from app.migration_revisions import REVISIONS

    revision = "0060_management_changes"
    previous = REVISIONS[REVISIONS.index(revision) - 1]
    assert previous == "0059_capital_reduction_terms"
    engine = create_engine(f"sqlite:///{(tmp_path / 'm.db').as_posix()}")
    enable_sqlite_foreign_keys(engine)
    config = Config(str(migrations.ALEMBIC_CONFIG_PATH))
    config.set_main_option(
        "script_location", str(Path(migrations.ALEMBIC_CONFIG_PATH).parent / "alembic")
    )
    config.attributes["connection"] = engine
    table = "management_changes"
    try:
        command.upgrade(config, revision)
        assert table in inspect(engine).get_table_names()
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql(f"SELECT count(*) FROM {table}").scalar()
                == 0
            )
        unique = inspect(engine).get_unique_constraints(table)
        assert [item["column_names"] for item in unique] == [["event_id", "role"]]
        foreign = {
            item["referred_table"]: item
            for item in inspect(engine).get_foreign_keys(table)
        }
        assert foreign["events"]["options"].get("ondelete") == "CASCADE"
        assert not foreign["instruments"]["options"].get("ondelete")
        assert {item["name"] for item in inspect(engine).get_indexes(table)} == {
            f"ix_{table}_{column}"
            for column in ("instrument_id", "announced_date", "role")
        }
        command.downgrade(config, previous)
        assert table not in inspect(engine).get_table_names()
        command.upgrade(config, revision)
        assert table in inspect(engine).get_table_names()
    finally:
        engine.dispose()


def test_the_fallback_upgrade_makes_the_same_table(tmp_path, monkeypatch):
    from app import migrations

    monkeypatch.setattr(migrations, "ALEMBIC_CONFIG_PATH", tmp_path / "absent.ini")
    engine = create_engine(f"sqlite:///{tmp_path / 'f.db'}")
    enable_sqlite_foreign_keys(engine)
    try:
        migrations.upgrade_database(engine)
        columns = {
            item["name"] for item in inspect(engine).get_columns("management_changes")
        }
        assert columns == {
            "id",
            "event_id",
            "instrument_id",
            "announced_date",
            "announced_time",
            "role",
            "change_hint",
            "amendment",
            "title",
            "rule_version",
        }
        with engine.connect() as connection:
            assert (
                connection.exec_driver_sql(
                    "SELECT count(*) FROM schema_migrations "
                    "WHERE version='0060_management_changes'"
                ).scalar()
                == 1
            )
    finally:
        engine.dispose()
