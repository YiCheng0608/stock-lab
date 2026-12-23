"""tools/research/round65_research.py: CJ1's ``orig`` by hand (#1810).

docs/spec/evidence.md 第六十五輪：CJ1, points 2～6 and 10, and
第六十五輪實作釋義「名稱對照」: the patents read, the classes of what they cite,
the companies and the mean (made-up patents, the expected numbers worked out in
the test).  The list is in test_round65_plan.py, the runs in
test_round65_runs.py, the hash in test_round65_definitions.py.
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import date
from pathlib import Path

import pytest
from test_round61_signal import patent_db
from test_round64_links import _tool

tool = _tool("round65_research")
T = date(2013, 6, 28)
DAY = date(2012, 3, 6)
NOW = "cpc_current"
OURS = tool.REGISTERED_CLASSES


def read(db: Path, moved=None, end=T):
    return tool.load_patents(db, date(2008, 1, 1), end, moved or {})


def values(db: Path, moved=None) -> dict[str, int]:
    """Each patent's originality, 0 for none."""

    return {p.patent_id: p.cited.get(OURS, (0, 0))[0] for p in read(db, moved)[0]}


def db_of(tmp_path, cites: dict[str, dict[str, list[str]]], owners=None, own=()):
    """``cites``: {patent: {cited patent: its classes}}, all of company 1."""

    classes = {(c, code) for cited in cites.values() for c, codes in cited.items()
               for code in codes}  # fmt: skip
    numbered: dict[str, int] = {}
    rows = []
    for cited, code in sorted(classes):
        numbered[cited] = numbered.get(cited, -1) + 1
        rows.append((cited, NOW, code, numbered[cited]))
    return patent_db(
        tmp_path / "a.db",
        [(p, DAY, "utility") for p in cites],
        owners or [(p, 0, 1, None) for p in cites],
        [*rows, *own],
        [(p, c) for p, cited in cites.items() for c in cited],
    )


# --- 第 2 點: the patents ------------------------------------------------------------------


def patent(day: date, value=3, rule=None, available=None, companies=(1,), pid="P"):
    return tool.Patent(
        pid, day, available, rule or tool.ALWAYS_AVAILABLE, companies,
        {OURS: (value, 1)},
    )  # fmt: skip


@pytest.mark.parametrize(
    "day, used",
    [(date(2007, 12, 31), 0), (date(2008, 1, 1), 1), (date(2012, 12, 31), 1),
     (date(2013, 1, 1), 0)],
)  # fmt: skip
def test_the_window_is_the_five_calendar_years_before_ts(day, used):
    assert tool.window_of(T) == (date(2008, 1, 1), date(2012, 12, 31))
    found, late = tool.patents_on([patent(day)], T)
    assert (len(found.get(1, ())), late) == (used, 0)


def test_a_patent_is_known_by_its_date_or_before_the_first_session():
    dated = "second_session_after_grant"
    rows = [
        patent(DAY, rule=dated, available=T, pid="on"),
        patent(DAY, rule=dated, available=date(2013, 6, 29), pid="after"),
        patent(DAY, rule=dated, available=None, pid="none"),
        patent(DAY, rule=tool.ALWAYS_AVAILABLE, available=None, pid="always"),
    ]
    found, late = tool.patents_on(rows, T)
    assert [p.patent_id for p in found[1]] == ["on", "always"] and late == 2


def test_only_the_utility_patents_with_a_company_are_read(tmp_path):
    db = patent_db(
        tmp_path / "a.db",
        [("P1", DAY, "utility"), ("P2", DAY, "design"), ("P3", DAY, "reissue"),
         ("P4", DAY, "utility"), ("P5", date(2007, 12, 31), "utility"),
         ("P6", date(2013, 7, 2), "utility")],
        [("P1", 0, 1, None), ("P2", 0, 1, None), ("P3", 0, 1, None),
         ("P4", 0, None, None), ("P5", 0, 1, None), ("P6", 0, 1, None)],
        [("C1", NOW, "A61K", 0)],
        [(f"P{n}", "C1") for n in range(1, 7)],
    )  # fmt: skip
    patents, checks = read(db)
    assert [p.patent_id for p in patents] == ["P1"]  # with no class of its own
    assert (checks["patents"], checks["citations"]) == (1, 1)


# --- 第 4、5 點: the classes of the cited ------------------------------------------------------


def test_every_class_of_every_cited_patent_counts_once(tmp_path):
    db = db_of(
        tmp_path,
        {"P1": {"C1": ["A61K", "G06F", "H04L"], "C2": ["G06F", "B60R"]}},
        own=[("P1", NOW, "F21V", 0), ("C1", "cpc_at_issue", "C07D", 0)],
    )
    # its own F21V and the class at issue are not added
    assert values(db) == {"P1": 4}
    assert read(db)[0][0].cited[OURS] == (4, 2)


def test_the_own_class_counts_when_a_cited_patent_has_it(tmp_path):
    db = db_of(tmp_path, {"P1": {"C1": ["A61K", "F21V"]}}, own=[("P1", NOW, "F21V", 0)])
    assert values(db) == {"P1": 2}


@pytest.mark.parametrize(
    "cited, count",
    [({"C1": ["A61K", "Y02E", "Y10T"]}, 1),
     ({"C1": ["H01L", "H10B"]}, 1),  # one cited patent
     ({"C1": ["H01L"], "C2": ["H10K"]}, 1),  # two
     ({"C1": ["H10B", "H10K"], "C2": ["H10N"]}, 1),
     ({"C1": ["H10B", "H01M"], "C2": ["H04L"]}, 3),
     ({"C1": ["Y02E"], "C2": ["A61K", "G06F"]}, 2)],
)  # fmt: skip
def test_section_y_is_left_out_and_h10_is_h01l(cited, count):
    assert tool.originality(cited, OURS)[0] == count


def test_the_other_treatments_by_hand():
    cited = {"C1": ["H01L", "H10B", "Y02E"], "C2": ["Y10T"], "C3": []}
    ways = tool.OTHER_CLASSES
    assert tool.originality(cited, OURS) == (1, 1)
    assert tool.originality(cited, ways["with_y"]) == (3, 2)  # H01L, Y02E, Y10T
    assert tool.originality(cited, ways["split_h10"]) == (2, 1)
    assert tool.originality(cited, ways["neither"]) == (4, 2)


def test_a_patent_without_a_class_left_has_no_value_and_one_in_part_has(tmp_path):
    db = db_of(
        tmp_path,
        {"P1": {}, "P2": {"C1": [], "C2": []}, "P3": {"C3": ["Y02E"]},
         "P4": {"C1": [], "C4": ["A61K", "G06F"]}},
    )  # fmt: skip
    assert values(db) == {"P1": 0, "P2": 0, "P3": 0, "P4": 2}
    checks = read(db)[1]
    assert {k: checks[k] for k in ("patents", "citations", "unclassed", "no_citation",
                                   "no_class", "partly", "self_cited")} == {
        "patents": 4, "citations": 5, "unclassed": 3, "no_citation": 1, "no_class": 2,
        "partly": 1, "self_cited": 0,
    }  # fmt: skip


def test_the_checks_count_a_patent_citing_itself_and_the_companies(tmp_path):
    db = db_of(
        tmp_path,
        {"P1": {"P1": ["A61K"]}, "P2": {"C1": ["A61K"]}, "P3": {"C1": ["A61K"]}},
        owners=[("P1", 0, 1, None), ("P2", 0, 1, None), ("P2", 1, None, 1),
                ("P3", 0, 1, None), ("P3", 1, 2, None), ("P3", 2, 2, 1)],
    )  # fmt: skip
    checks = read(db)[1]
    assert (checks["self_cited"], checks["repeated"], checks["companies"]) == (1, 2, 1)
    assert (checks["both"], checks["rules"]) == (1, 0)


# --- 第 3、10 點: the companies ---------------------------------------------------------------


def test_the_companies_of_a_patent(tmp_path):
    """A subsidiary's is its parent's; once a company; once for each of two;
    a joined transfer's two ids are one."""

    cites = {f"P{n}": {"C1": ["A61K"]} for n in range(1, 5)}
    db = db_of(
        tmp_path, cites,
        owners=[("P1", 0, None, 2), ("P2", 0, 1, None), ("P2", 1, None, 1),
                ("P3", 0, 1, None), ("P3", 1, 2, None), ("P4", 0, 5, None),
                ("P4", 1, 6, None)],
    )  # fmt: skip
    found = {p.patent_id: p.companies for p in read(db)[0]}
    assert found == {"P1": (2,), "P2": (1,), "P3": (1, 2), "P4": (5, 6)}
    patents, _checks = read(db, {5: 6})
    assert {p.patent_id: p.companies for p in patents}["P4"] == (6,)
    mine, _late = tool.patents_on(patents, T)
    assert {i: len(rows) for i, rows in mine.items()} == {1: 2, 2: 2, 6: 1}


# --- 第 6 點: the mean --------------------------------------------------------------------------


def of(*counts: int) -> list:
    return [patent(DAY, n) for n in counts]


def test_orig_is_the_plain_mean_of_the_patents_with_a_value():
    signal = tool.orig_of(of(1, 2, 3, 4, 6))
    assert (signal.value, signal.reason, signal.patents) == (3.2, None, 5)
    # the ones without a value are in neither part
    assert tool.orig_of(of(1, 2, 3, 4, 6, 0, 0)).value == 3.2


def test_five_with_a_value_are_enough_and_four_are_not():
    assert tool.orig_of(of(2, 2, 2, 2, 2)).value == 2.0
    few = tool.orig_of(of(9, 9, 9, 9, 0, 0, 0))
    assert (few.value, few.reason, few.patents) == (None, "few", 4)
    none = tool.orig_of(of(0, 0, 0, 0, 0))
    assert (none.value, none.reason, none.citations) == (None, "few", None)
    assert tool.orig_of([]).reason == "no_patent"


def test_the_mean_is_rounded_to_ten_decimals():
    assert tool.orig_of(of(1, 1, 1, 1, 1, 2)).value == 1.1666666667


def test_the_mean_of_the_citations_is_of_the_valued_patents():
    rows = [
        tool.Patent("P", DAY, None, tool.ALWAYS_AVAILABLE, (1,), {OURS: pair})
        for pair in [(1, 1), (2, 2), (3, 3), (4, 4), (5, 10), (0, 0)]
    ]
    assert tool.orig_of(rows).citations == 4.0


# --- the registered matching ----------------------------------------------------------------------


def test_the_digest_of_the_companies_by_hand(tmp_path, monkeypatch):
    db = db_of(
        tmp_path, {"P2": {"C1": ["A61K"]}, "P1": {}},
        owners=[("P2", 0, 1, None), ("P1", 1, None, 2), ("P1", 0, None, None)],
    )  # fmt: skip
    text = "P1|1||2\nP2|0|1|\n"
    digest = hashlib.sha256(text.encode()).hexdigest()
    assert tool.assignee_digest(db) == digest
    rows = {tool.PATENT_TABLE: 2, tool.ASSIGNEE_TABLE: 3, tool.CITATION_TABLE: 1,
            tool.CLASS_TABLE: 1}  # fmt: skip
    monkeypatch.setattr(tool, "REGISTERED_ROWS", rows)
    monkeypatch.setattr(tool, "ASSIGNEE_SHA256", digest)
    assert tool.matching_problems(db) == []
    con = sqlite3.connect(db)
    con.execute(
        f"update {tool.ASSIGNEE_TABLE} set instrument_id = 3 where patent_id = 'P2'"
    )
    con.commit()
    (line,) = tool.matching_problems(db)
    assert "matching was run again" in line
    con.execute(
        f"update {tool.ASSIGNEE_TABLE} set instrument_id = 1 where patent_id = 'P2'"
    )
    con.execute(f"delete from {tool.CLASS_TABLE}")  # a cited patent's class
    con.commit()
    con.close()
    (line,) = tool.matching_problems(db)
    assert f"{tool.CLASS_TABLE} has 0 rows, 1 registered" in line
