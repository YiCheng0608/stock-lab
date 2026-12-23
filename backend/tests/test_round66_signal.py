"""tools/research/round66_research.py: CK1's ``trat`` by hand (#1822).

docs/spec/evidence.md 第六十六輪：CK1, points 2～6, 11 and 13, and
第六十六輪實作釋義: the trademarks read, the companies, the total assets, the
three missing reasons and the registered matching (made-up rows, the expected
numbers worked out in the test).  The lists are in test_round66_plan.py, the
runs in test_round66_runs.py, the hash in test_round66_definitions.py.
"""

from __future__ import annotations

import hashlib
import sqlite3
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest
from test_round64_links import _tool

tool = _tool("round66_research")
T = date(2015, 6, 30)
FIRST, LAST = date(2014, 1, 1), date(2014, 12, 31)
KNOWN = "second_session_after_announce"
COLUMNS = (*tool.MARK_FIELDS, "classes")


def row(number, own=1, parent=None, day="2014-03-01", available="2014-03-04", kind="0",
        rule=KNOWN, seq=0, issue=5, volume=41, classes="009"):  # fmt: skip
    return (
        volume,
        issue,
        number,
        seq,
        kind,
        day,
        available,
        rule,
        own,
        parent,
        classes,
    )


def mark_db(path: Path, rows, statements=()) -> Path:
    con = sqlite3.connect(path)
    con.execute(
        f"create table {tool.MARK_TABLE} (volume integer, issue integer, register_number "
        "text, owner_seq integer, mark_type text, announce_date text, available_date "
        "text, available_rule text, instrument_id integer, parent_instrument_id integer, "
        "classes text)"
    )
    con.executemany(
        f"insert into {tool.MARK_TABLE} ({', '.join(COLUMNS)}) "
        f"values ({', '.join('?' * len(COLUMNS))})",
        rows,
    )
    con.execute(
        "create table quarterly_statements (instrument_id integer, period_end text, "
        "fiscal_period text, announcement_date text, total_assets real, source text)"
    )
    con.executemany(
        "insert into quarterly_statements values (?, ?, ?, ?, ?, ?)", statements
    )
    con.commit()
    con.close()
    return path


def counts(db: Path, day=T, moved=None) -> dict[int, int]:
    marks, _checks = tool.load_marks(db, FIRST, date(2015, 12, 31), moved or {})
    return {i: len(mine) for i, mine in tool.marks_on(marks, day)[0].items()}


# --- 第 2 點: the trademarks ----------------------------------------------------------------


@pytest.mark.parametrize(
    "day, used",
    [("2013-12-31", 0), ("2014-01-01", 1), ("2014-12-31", 1), ("2015-01-01", 0)],
)
def test_the_window_is_the_calendar_year_before_ts(tmp_path, day, used):
    assert tool.window_of(T) == (FIRST, LAST)
    db = mark_db(tmp_path / "a.db", [row("A", day=day)])
    marks, _checks = tool.load_marks(db, date(2013, 1, 1), T, {})
    assert len(marks) == 1  # read, then the window
    mine, late = tool.marks_on(marks, T)
    assert (len(mine.get(1, ())), late) == (used, 0)


def test_a_mark_of_the_window_not_available_on_t_does_not_count(tmp_path):
    rows = [row("on", available=T.isoformat()), row("after", available="2015-07-01"),
            row("none", available=None)]  # fmt: skip
    marks, checks = tool.load_marks(mark_db(tmp_path / "a.db", rows), FIRST, T, {})
    mine, late = tool.marks_on(marks, T)
    assert (list(mine[1]), late) == (["on"], 2)
    assert checks["rules"] == 1  # the one without a date


def test_only_type_0_counts_and_nothing_after_the_end_is_read(tmp_path):
    rows = [row("A"), row("B", kind="1"), row("C", kind="2"), row("D", kind=None),
            row("E", day="2015-07-01"), row("F", own=None)]  # fmt: skip
    marks, checks = tool.load_marks(mark_db(tmp_path / "a.db", rows), FIRST, T, {})
    assert [m.number for m in marks] == ["A"]
    assert (checks["marks"], checks["other_type"]) == (1, 3)


# --- 第 3、11 點: the companies --------------------------------------------------------------


def test_a_mark_counts_once_a_company(tmp_path):
    """A: three classes; B: company 1 twice, itself and its subsidiary; C: 1
    and 2; D: a subsidiary of 2 only; E: both ids of a joined transfer."""

    rows = [
        row("A", classes="009,035,042"),
        row("B"), row("B", own=None, parent=1, seq=1),
        row("C"), row("C", own=2, seq=1),
        row("D", own=None, parent=2),
        row("E", own=5), row("E", own=6, seq=1), row("F", own=5),
    ]  # fmt: skip
    db = mark_db(tmp_path / "a.db", rows)
    assert counts(db) == {1: 3, 2: 2, 5: 2, 6: 1}
    assert counts(db, moved={5: 6}) == {1: 3, 2: 2, 6: 2}
    marks, checks = tool.load_marks(db, FIRST, T, {5: 6})
    assert (checks["marks"], checks["companies"], checks["repeated"]) == (6, 1, 2)
    mine, _late = tool.marks_on(marks, T)
    assert mine[2] == {"C": True, "D": False} and mine[1]["B"] is True


def test_the_rows_beyond_one_a_mark_are_explained(tmp_path):
    """決定 7990714486 第 4 點, by hand: A 3 rows of company 1 (2 more), B of 1
    and 2 (1 more), C twice 1 and once 2 (1 + 1 more): 5 rows beyond 4 marks."""

    rows = [row("A", seq=k) for k in range(3)]
    rows += [row("B"), row("B", own=None, parent=2, seq=1)]
    rows += [row("C"), row("C", seq=1), row("C", own=2, seq=2), row("D"),
             row("X", own=None)]  # fmt: skip
    db = mark_db(tmp_path / "a.db", rows)
    assert tool.extra_rows(db) == {
        "extra": 5, "extra_companies": 2, "extra_same": 3, "same_twice": 1,
        "same_more": 1, "unexplained": 0,
    }  # fmt: skip
    con = sqlite3.connect(db)
    con.execute(f"update {tool.MARK_TABLE} set issue = 6 where register_number = 'C' "
                "and owner_seq = 2")  # fmt: skip
    con.commit()
    con.close()
    found = tool.extra_rows(db)  # C in two issues
    assert (found["extra"], found["unexplained"]) == (5, 1)
    assert "unexplained" in tool.ASKED_CHECKS


def test_the_checks_of_the_whole_table(tmp_path):
    rows = [row("A", parent=2), row("B", rule="same_day"), row("C", day="2030-01-01")]
    _marks, checks = tool.load_marks(mark_db(tmp_path / "a.db", rows), FIRST, T, {})
    assert (checks["both"], checks["rules"]) == (1, 1)


# --- 第 4 點: the total assets --------------------------------------------------------------


def test_the_total_assets_are_the_year_ends_announced_by_t(tmp_path):
    source = "mops_tifrs_zip"
    statements = [
        (1, "2014-12-31", "Q4", "2015-03-31", 100.0, source),
        (1, "2013-12-31", "Q4", "2014-03-31", 50.0, source),
        (1, "2015-03-31", "Q1", "2015-05-15", 70.0, source),
        (1, "2014-12-31", "FY", "2015-03-31", 7.0, source),
        (2, "2014-12-31", "Q4", "2015-03-31", 7.0, "another"),
        (3, "2014-12-31", "Q4", T.isoformat(), 30.0, source),
        (4, "2014-12-31", "Q4", "2015-07-01", 40.0, source),  # after T
        (4, "2013-12-31", "Q4", "2014-03-31", 45.0, source),  # not used instead
        (5, "2014-12-31", "Q4", "2015-03-31", None, source),
        (6, "2014-12-31", "Q4", "2015-03-31", 0.0, source),
        (7, "2014-12-31", "Q4", "2015-03-31", -1.0, source),
    ]
    rows = tool.load_assets(
        mark_db(tmp_path / "a.db", [], statements), date(2015, 12, 31)
    )
    found = {i: tool.assets_on(rows.get(i), T) for i in range(1, 9)}
    assert found == {1: 100.0, 2: None, 3: 30.0, 4: None, 5: None, 6: None, 7: None,
                     8: None}  # fmt: skip
    assert 4 not in tool.load_assets(tmp_path / "a.db", date(2014, 3, 30))


def test_a_joined_transfer_uses_the_new_ids_row():
    ended, other = LAST, date(2013, 12, 31)
    rows = {5: {ended: (ended, 1.0), other: (other, 2.0)}, 6: {ended: (ended, 9.0)}}
    assert tool.r61.joined_q4(rows, {5: 6}) == {
        6: {ended: (ended, 9.0), other: (other, 2.0)}
    }


# --- 第 5、6 點: trat and the missing ----------------------------------------------------------


def test_trat_is_the_marks_over_the_total_assets():
    signal = tool.signal_of(3, 200.0, False)  # a count is enough without a name
    assert (signal.value, signal.reason) == (3 / 200, None)
    assert tool.signal_of(1, 3.0, True).value == 1 / 3  # not rounded


@pytest.mark.parametrize(
    "marks, assets, named, reason",
    [(0, 100.0, True, "zero"), (0, None, True, "zero"), (0, 100.0, False, "unknown"),
     (0, None, False, "unknown"), (2, None, True, "no_assets"),
     (2, None, False, "no_assets")],
)  # fmt: skip
def test_each_missing_name_has_one_reason(marks, assets, named, reason):
    signal = tool.signal_of(marks, assets, named)
    assert (signal.value, signal.reason) == (None, reason)


@pytest.mark.parametrize(
    "periods, named",
    [([(None, None)], True), ([(None, FIRST)], True), ([(LAST, None)], True),
     ([(None, date(2013, 12, 31))], False), ([(date(2015, 1, 1), None)], False),
     ([(None, date(2013, 5, 1)), (date(2015, 2, 1), None)], False), ([], False)],
)  # fmt: skip
def test_a_name_of_other_years_is_no_name(periods, named):
    """決定 7990714486 第 2 點: with one, but none over the window: unknown."""

    assert tool.named_in(periods, tool.window_of(T)) is named


def test_only_the_companys_own_names_are_kept():
    def entry(symbol, relation):
        return SimpleNamespace(symbol=symbol, relation=relation, valid_from=FIRST,
                               valid_to=None)  # fmt: skip

    entries = [entry("ZX1", "self"), entry("ZX1", "self"), entry("ZX2", "subsidiary")]
    assert tool.names_of(entries) == {"ZX1": [(FIRST, None)] * 2}


# --- 第 13 點: the registered matching ------------------------------------------------------------


def test_the_digest_by_hand(tmp_path, monkeypatch):
    """決定 7990714486 第 1 點: 9 before 10 for the integers, "10" before "9"
    for the register number's text."""

    rows = [
        row("9", volume=9, issue=10), row("9", volume=10), row("10", volume=10),
        row("9", volume=9, issue=9, seq=10), row("9", volume=9, issue=9, seq=9),
        row("7", volume=1, own=None), row("8", volume=11, own=None, parent=4,
                                           available=None),
    ]  # fmt: skip
    db = mark_db(tmp_path / "a.db", rows)
    tail = f"|0|2014-03-01|2014-03-04|{KNOWN}|1|\n"
    text = "".join(f"{key}{tail}" for key in ("9|9|9|9", "9|9|9|10", "9|10|9|0",
                                              "10|5|10|0", "10|5|9|0"))  # fmt: skip
    text += f"11|5|8|0|0|2014-03-01||{KNOWN}||4\n"
    digest = hashlib.sha256(text.encode()).hexdigest()
    found = {"rows": 7, "matched": 6, "marks": 3}
    assert tool.marks_digest(db) == (found, digest)
    monkeypatch.setattr(tool, "REGISTERED_ROWS", found)
    monkeypatch.setattr(tool, "MARKS_SHA256", digest)
    assert tool.matching_problems(db) == []


@pytest.mark.parametrize(
    "change, words",
    [("set instrument_id = 3 where register_number = 'A'", "matching was run again"),
     ("set mark_type = '1' where register_number = 'A'", "read again"),
     ("set announce_date = '2014-03-02' where register_number = 'A'", "read again"),
     ("set available_date = '2014-03-05' where register_number = 'A'", "read again"),
     ("set instrument_id = null where register_number = 'A'", "1 matched, 2 registered")],
)  # fmt: skip
def test_another_matching_or_issue_is_a_problem(tmp_path, monkeypatch, change, words):
    db = mark_db(tmp_path / "a.db", [row("A"), row("B"), row("C", own=None)])
    found, digest = tool.marks_digest(db)
    monkeypatch.setattr(tool, "REGISTERED_ROWS", found)
    monkeypatch.setattr(tool, "MARKS_SHA256", digest)
    con = sqlite3.connect(db)
    con.execute(f"update {tool.MARK_TABLE} {change}")
    con.commit()
    con.close()
    lines = tool.matching_problems(db)
    assert any(words in line for line in lines), lines
