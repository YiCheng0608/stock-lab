"""tools/audit/filing_list.py: the new MOPS site's list of today's filings (#1882)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import sqlite3
import sys
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pytest

from worker.monthly_revenue import Month, page_url

ROOT = Path(__file__).resolve().parents[2]


def _tool():
    path = ROOT / "tools" / "audit" / "filing_list.py"
    spec = importlib.util.spec_from_file_location("filing_list", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["filing_list"] = module
    spec.loader.exec_module(module)
    return module


tool = _tool()
TAIPEI = tool.TAIPEI
FIRST = date(2026, 12, 31)


def taipei(day: date, text: str) -> datetime:
    return datetime.combine(day, time.fromisoformat(text), TAIPEI)


def row(symbol="2330", at="15:01", subject="115年12月營收") -> dict:
    return {
        "companyId": symbol,
        "companyAbbreviation": "名",
        "time": at,
        "subject": subject,
        "url": "u",
    }


def body(day: date, rows=(), **changes) -> bytes:
    payload = {
        "code": 200,
        "message": "查詢成功",
        "result": {"data": list(rows)},
        "datetime": f"{day.year - 1911}/{day:%m/%d} 16:00:00",
        **changes,
    }
    return json.dumps(payload, ensure_ascii=False).encode()


class World:
    """A clock that only sleeping and asking move, and a site to ask."""

    def __init__(self, start: datetime, answer=None) -> None:
        self.at = start
        self.asked: list[tuple[datetime, str]] = []
        self.answer = answer or (lambda world, kind: self.ok())

    def ok(self, rows=()):
        return tool.Fetched(200, body(self.at.astimezone(TAIPEI).date(), rows))

    def now(self) -> datetime:
        return self.at.astimezone(timezone.utc)

    def sleep(self, seconds: float) -> None:
        assert seconds > 0
        self.at += timedelta(seconds=seconds)

    def post(self, kind: str):
        self.asked.append((self.at, kind))
        self.at += timedelta(seconds=1)
        return self.answer(self, kind)

    def collect(self, out: Path, first=FIRST, last=FIRST, times=tool.SLOTS) -> int:
        plan = tool.slots(first, last, times)
        return tool.collect(out, plan, post=self.post, now=self.now, sleep=self.sleep)


def events(out: Path, name: str) -> list[dict]:
    return [entry for entry in tool.read_log(out) if entry["event"] == name]


# --- collect ----------------------------------------------------------------------------


def test_one_start_runs_every_slot_of_the_period(tmp_path):
    world = World(taipei(FIRST, "09:00"), lambda w, kind: w.ok([row()] if kind else []))
    last = date(2027, 1, 2)
    assert world.collect(tmp_path, last=last) == tool.DONE
    assert len(world.asked) == 3 * len(tool.SLOTS) * len(tool.LISTS)
    assert [kind for _, kind in world.asked[:3]] == ["sii", "otc", ""]
    for before, after in zip(world.asked, world.asked[1:]):
        assert (after[0] - before[0]).total_seconds() >= 5
    for at, _ in world.asked:
        assert tool.quiet_until(at) is None
    stored = tmp_path / "raw" / "2027-01-02" / "2347-sii.json"
    assert tool.read_answer(stored.read_bytes(), last) == [row()]
    assert events(tmp_path, "answer")[2]["rows"] == 0  # an empty list is an answer


def test_a_rerun_goes_on_and_asks_no_slot_twice(tmp_path):
    def interrupted(world, kind):
        if len(world.asked) == 5:
            raise tool.Interrupted
        return world.ok()

    world = World(taipei(FIRST, "15:00"), interrupted)
    assert world.collect(tmp_path) == tool.INTERRUPTED
    with open(tmp_path / tool.REQUESTS_NAME, "a") as handle:
        handle.write('{"cut')  # a line the interruption cut
    again = World(world.at)
    # The fifth request was sent: it is not sent again, and its answer is lost.
    assert again.collect(tmp_path) == tool.INCOMPLETE
    assert len(world.asked) + len(again.asked) == 12
    assert (again.asked[0][0] - world.asked[-1][0]).total_seconds() >= 5
    assert events(tmp_path, "finished")[0]["without_answer"] == 1
    assert World(again.at).collect(tmp_path) == tool.INCOMPLETE
    assert len(events(tmp_path, "sending")) == 12


def test_a_slot_that_has_closed_is_missed_not_asked_late(tmp_path):
    world = World(taipei(FIRST, "21:20"))
    assert world.collect(tmp_path) == tool.INCOMPLETE
    assert {at.strftime("%H:%M") for at, _ in world.asked} == {"23:32", "23:47"}
    assert len(events(tmp_path, "missed")) == 6


@pytest.mark.parametrize(
    "answer, error",
    [
        (lambda w: tool.Fetched(500, b"oops"), "HTTP 500"),
        (lambda w: tool.Fetched(200, b"<html>"), "not JSON"),
        (
            lambda w: w.ok([{k: v for k, v in row().items() if k != "time"}]),
            "without ['time']",
        ),
        (lambda w: tool.Fetched(200, body(FIRST, result={})), "no result.data"),
        (lambda w: tool.Fetched(200, body(FIRST, datetime=None)), "no date"),
        (lambda w: tool.Fetched(200, body(FIRST, code=500)), "code 500"),
        (
            lambda w: tool.Fetched(200, body(FIRST + timedelta(days=1))),
            "answered on 2027-01-01",
        ),
    ],
)
def test_failures_in_a_row_stop_and_stay_stopped(tmp_path, answer, error):
    world = World(taipei(FIRST, "15:00"), lambda w, kind: answer(w))
    assert world.collect(tmp_path) == tool.STOPPED
    assert len(world.asked) == tool.FAILURES_TO_STOP
    failed = events(tmp_path, "answer")
    assert all(error in entry["error"] for entry in failed)
    assert (tmp_path / failed[0]["file"]).parts[-3] == "failed"
    again = World(world.at)
    assert again.collect(tmp_path) == tool.STOPPED and not again.asked


def test_an_answer_resets_the_failures_and_a_failure_is_not_retried(tmp_path):
    world = World(
        taipei(FIRST, "15:00"),
        lambda w, kind: w.ok() if kind == "" else tool.Fetched(502, b""),
    )
    assert world.collect(tmp_path) == tool.INCOMPLETE
    assert len(world.asked) == 12


@pytest.mark.parametrize(
    "answer",
    [
        lambda: tool.Fetched(403, b""),
        lambda: tool.Fetched(429, b""),
        lambda: tool.Fetched(200, "查詢過於頻繁".encode()),
    ],
)
def test_the_first_refusal_stops(tmp_path, answer):
    world = World(taipei(FIRST, "15:00"), lambda w, kind: answer())
    assert world.collect(tmp_path) == tool.STOPPED
    assert len(world.asked) == 1
    assert (tmp_path / tool.STOPPED_NAME).is_file()


def test_no_data_code_is_an_empty_list():
    assert tool.read_answer(body(FIRST, code=406, message="查無相符資料"), FIRST) == []


def test_quiet_times_and_slots():
    def ends(text):
        found = tool.quiet_until(taipei(FIRST, text))
        return found and found.strftime("%H:%M")

    assert [ends(t) for t in ("13:49", "13:50", "14:09", "14:10")] == [
        None,
        "14:10",
        "14:10",
        None,
    ]
    assert [ends(t) for t in ("21:14", "21:15", "23:29", "23:30")] == [
        None,
        "23:30",
        "23:30",
        None,
    ]
    assert ends("23:50") == "00:10"
    closes = [s.end.strftime("%H:%M") for s in tool.slots(FIRST, FIRST)]
    assert closes == ["15:50", "21:15", "23:47", "23:50"]
    with pytest.raises(ValueError):
        tool.slots(FIRST, FIRST, (time(22, 0),))


# --- the lists --------------------------------------------------------------------------


def test_read_lists_covers_a_day_by_a_late_answer_of_both_markets(tmp_path):
    def answer(world, kind):
        day, clock = world.at.date(), world.at.time()
        if day == date(2027, 1, 2) and clock > time(23) and kind == "otc":
            return tool.Fetched(500, b"")
        early = [row("1101", "09:00")] if clock < time(22) else []
        return world.ok(early + [row("2330", "10:00")] if kind == "sii" else [])

    world = World(taipei(FIRST, "09:00"), answer)
    world.collect(tmp_path, last=date(2027, 1, 2))
    lists = tool.read_lists(tmp_path, date(2027, 1, 1))
    assert lists.covered == {date(2027, 1, 1)}
    # 12-31 is before the month opens: its rows are not read.
    assert {f.at.date() for f in lists.every()} == {
        date(2027, 1, 1),
        date(2027, 1, 2),
    }
    assert lists.vanished == 2  # 1101, once a day
    assert lists.not_in_all == 12  # the all list was empty every time
    (tmp_path / "raw/2027-01-01/1530-sii.json").write_bytes(b"{}")
    with pytest.raises(ValueError):
        tool.read_lists(tmp_path, date(2027, 1, 1))


def test_subjects_and_times():
    assert tool.subject_kind("115年12月營收") == tool.REVENUE
    assert tool.subject_kind("115年第4季財務報告") == tool.STATEMENT
    assert tool.subject_kind("其他") == tool.UNKNOWN
    assert tool.subject_month("115年12月營業收入") == (2026, 12)
    day = date(2027, 1, 4)
    assert tool.filed_at("08:05", day) == taipei(day, "08:05")
    assert tool.filed_at("116/01/04 08:05:09", day) == taipei(day, "08:05:09")
    for text in ("116/01/03 08:05", "", "25:00"):
        assert tool.filed_at(text, day) is None


@pytest.mark.parametrize(
    "subject, month",
    [
        ("11512-營業收入資訊", (2026, 12)),
        ("11511-營業收入資訊", (2026, 11)),
        ("11601-營業收入資訊", (2027, 1)),
        ("11502-IFRSs資產負債表", None),  # a quarter
        ("11502-財務報告", None),
        ("11500-營業收入資訊", None),
        ("11513-營業收入資訊", None),
        ("更正11511-營業收入資訊", None),
        ("111511-營業收入資訊", None),
        ("11511營業收入資訊", None),
        ("115年12月營收", (2026, 12)),
        ("11511-115年12月營業收入", (2026, 12)),
    ],
)
def test_compact_month_is_read_only_at_the_start_of_a_revenue_subject(subject, month):
    day = date(2027, 1, 4)
    assert tool.filing(row(subject=subject), day, compact=True).month == month
    # Not asked for, only 「115年12月」 reads.
    plain = (2026, 12) if "年" in subject else None
    assert tool.filing(row(subject=subject), day).month == plain


# --- one company ------------------------------------------------------------------------

AFTER = taipei(date(2027, 1, 4), "21:50:30")
UNTIL = taipei(date(2027, 1, 5), "21:52:10")


@pytest.mark.parametrize(
    "day, at, subject, outcome",
    [
        (5, "21:52", "115年12月營收", "listed"),  # the capture's own minute
        (5, "21:53", "115年12月營收", "listed_later"),
        (4, "21:51", "營收", "listed"),
        (4, "21:50", "營收", "listed_lag"),
        (4, "21:21", "營收", "listed_lag"),
        (4, "21:20", "營收", "listed_earlier"),
        (5, "10:00", "115年11月營收", "other_month"),
        (5, "10:00", "115年第4季財務報告", "absent"),
        (5, "10:00", "看不懂", "unread"),
        (3, "10:00", "看不懂", "absent"),
        (5, "幾點", "營收", "unread"),
    ],
)
def test_match_cuts_time_at_the_two_captures(day, at, subject, outcome):
    found = [tool.filing(row(at=at, subject=subject), date(2027, 1, day))]
    assert tool.match("2330", AFTER, UNTIL, found, (2026, 12)) == outcome


def test_the_first_night_starts_at_midnight_without_a_lag():
    opened = taipei(date(2027, 1, 1), "00:00")
    found = [tool.filing(row(at="00:00"), date(2027, 1, 1))]
    zero = timedelta(0)
    assert tool.match("2330", opened, UNTIL, found, (2026, 12), zero) == "listed"


# --- the verdict ------------------------------------------------------------------------


def night(day, expected=300, missing=0, unread=0, covered=True) -> dict:
    return {
        "day": f"2027-01-{day:02d}",
        "expected": expected,
        "missing": missing,
        "unread": unread,
        "covered": covered,
    }


def judged(nights, list_only=0, passed=True) -> str:
    return tool.judge(nights, list_only, passed)[0]


def test_the_verdict_at_its_limits():
    days = [4, 5, 6, 7, 8]
    good = [night(d) for d in days]
    assert judged(good) == tool.REPLACES
    assert judged(good, list_only=10) == tool.REPLACES
    assert judged([night(d, missing=2) for d in days]) == tool.REPLACES
    assert judged([night(4, missing=3), *good[1:]]) == tool.REPLACES
    # 不行: over a limit on covered nights, whatever else is lacking.
    assert judged([night(4, missing=4), *good[1:]]) == tool.FAILS
    assert judged([night(4, missing=4)], passed=False) == tool.FAILS
    assert judged([night(d, missing=3) for d in days[:4]] + good[4:]) == tool.FAILS
    # 判不了.
    assert judged([night(4, 100, missing=4, covered=False), *good]) == tool.REPLACES
    assert judged([night(11, 700, covered=False), *good]) == tool.UNDECIDED
    assert judged(good[:4] + [night(8, 299)]) == tool.UNDECIDED
    assert judged([night(d, 500) for d in days[:4]]) == tool.UNDECIDED
    assert judged(good, list_only=11) == tool.UNDECIDED
    assert judged(good, passed=False) == tool.UNDECIDED
    assert judged([night(4, missing=2, unread=2), *good[1:]]) == tool.UNDECIDED
    assert judged([]) == tool.UNDECIDED


def test_the_approved_numbers():
    """#1882 decision 8044238822; docs/DATA_SOURCES.md states them too."""

    assert [at.strftime("%H:%M") for at in tool.SLOTS] == [
        "15:30",
        "21:05",
        "23:32",
        "23:47",
    ]
    assert tool.COVERS_FROM == time(23, 30)
    assert tool.PAGE_LAG == timedelta(minutes=30)
    assert (tool.MAX_MISSING, tool.MAX_MISSING_NIGHT, tool.MAX_LIST_ONLY) == (10, 3, 10)
    assert (tool.MIN_NIGHTS, tool.MIN_COMPANIES) == (5, 1500)


# --- the old site's pages, end to end ---------------------------------------------------

HEADER = (
    "公司代號,公司名稱,當月營收,上月營收,去年當月營收,上月比較增減(%),"
    "去年同月增減(%),當月累計營收,去年累計營收,前期比較增減(%)"
).split(",")


def page_html(market: str, month: Month, page: int, companies: dict[str, int]) -> str:
    name = {"sii": "上市", "otc": "上櫃"}[market]
    title = f"{name}公司{month.year - 1911}年{month.month}月份"
    if not companies:
        return f"<html>{title}查無資料</html>"
    lines = [HEADER] + [
        [symbol, "名", str(value), "1", "1", "0", "0", str(value), "1", "0", "-"]
        for symbol, value in companies.items()
    ]
    cells = "".join(
        "<tr>" + "".join(f"<td>{cell}</td>" for cell in line) + "</tr>"
        for line in lines
    )
    where = {0: "國內", 1: "國外"}[page]
    return f"<html>{title}<table>{cells}</table>全部{where}{name}公司合計</html>"


class Pages:
    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path / "pages"
        self.root.mkdir()
        self.db = tmp_path / "stock.db"
        self.con = sqlite3.connect(self.db)
        self.con.execute(
            "CREATE TABLE raw_payloads (id INTEGER PRIMARY KEY, source, endpoint, "
            "payload_path, sha256, collected_at)"
        )

    def store(self, day: date, month: Month, listed: dict[str, int]) -> None:
        """One evening's four pages: LISTED on the listed domestic page."""

        for market in ("sii", "otc"):
            for page in (0, 1):
                found = listed if (market, page) == ("sii", 0) else {}
                content = json.dumps(
                    {"html": page_html(market, month, page, found)}, ensure_ascii=False
                ).encode()
                digest = hashlib.sha256(content).hexdigest()
                path = self.root / f"{digest}.json"
                path.write_bytes(content)
                at = taipei(day, "21:50").astimezone(timezone.utc)
                self.con.execute(
                    "INSERT INTO raw_payloads (source, endpoint, payload_path, sha256, "
                    "collected_at) VALUES ('mops', ?, ?, ?, ?)",
                    (
                        page_url(market, month, page),
                        str(path),
                        digest,
                        at.replace(tzinfo=None).isoformat(sep=" "),
                    ),
                )
        self.con.commit()


def run_compare(capsys, *args) -> dict:
    capsys.readouterr()  # what a collect printed
    assert tool.main(["compare", *map(str, args)]) == 0
    return json.loads(capsys.readouterr().out)


def test_compare_from_the_stored_pages(tmp_path, capsys):
    pages = Pages(tmp_path)
    december, november = Month(2026, 12), Month(2026, 11)
    pages.store(date(2026, 12, 18), november, {"1101": 1, "1102": 1, "1103": 1})
    old = {"1101": 1, "1102": 1, "1103": 1}
    pages.store(date(2027, 1, 4), november, old)
    pages.store(date(2027, 1, 4), december, {"1101": 5})
    pages.store(date(2027, 1, 5), november, {**old, "9999": 1})
    pages.store(
        date(2027, 1, 5), december, {"1101": 6, "1102": 5, "1103": 5, "9999": 5}
    )

    def answer(world, kind):
        filed = {
            date(2027, 1, 1): [row("1101", "10:00")],
            date(2027, 1, 5): [row("1102", "11:00", "合併營業額"), row("8888", "9:00")],
        }.get(world.at.date(), [])
        return world.ok(filed if kind == "sii" else [])

    out = tmp_path / "list"
    world = World(taipei(FIRST, "09:00"), answer)
    assert world.collect(out, last=date(2027, 1, 5)) == tool.DONE

    base = ("--db", pages.db, "--month", "2026-12")
    alone = run_compare(capsys, *base)
    assert [n["new"]["sii"] for n in alone["nights"]] == [1, 3]
    assert alone["sum_of_new_equals_last_total"] == {"sii": True, "otc": True}
    assert "verdict" not in alone

    result = run_compare(capsys, *base, "--list", out)
    first, second = result["nights"]
    assert first["covered"] and first["outcomes"] == {"listed": 1}
    assert second["newly_listed"] == ["9999"] and second["corrected"] == ["1101"]
    assert second["outcomes"] == {"unread": 1, "absent": 1}
    assert second["not_listed_that_night"][0] == {
        "symbol": "1102",
        "market": "sii",
        "night": "2027-01-05",
        "outcome": "unread",
        "first_in_list": "2027-01-05T11:00:00+08:00",
    }
    assert result["only_in_list"] == ["8888"]
    assert result["verdict"] == tool.UNDECIDED

    rules = tmp_path / "rules.json"
    words = {"revenue": ["營收", "營業額"], "statement": ["財務報"]}
    rules.write_text(json.dumps(words))
    both = run_compare(capsys, *base, "--list", out, "--subject-rules", rules)
    assert both["before"]["nights"] == result["nights"]
    assert both["after"]["nights"][1]["outcomes"] == {"listed": 1, "absent": 1}
    assert both["subjects_read_differently"] == [
        {"subject": "合併營業額", "before": "unknown", "after": "revenue", "rows": 1}
    ]


def test_compact_month_gives_both_verdicts(tmp_path, capsys):
    pages = Pages(tmp_path)
    december = Month(2026, 12)
    pages.store(date(2027, 1, 4), december, {"1101": 5})
    late = {"1102": 5, "1103": 5, "1104": 5}
    pages.store(date(2027, 1, 5), december, {"1101": 5, **late})
    november = "11511-營業收入資訊"
    filed = {
        date(2027, 1, 1): [row("1101", "10:00", "11512-營業收入資訊")],
        date(2027, 1, 5): [
            row("1102", "11:00", november),
            row("1103", "11:05", november),
            row("1103", "11:10", "11504-IFRSs資產負債表"),
            row("1104", "11:15", "11511-合併營業額"),
        ],
    }
    world = World(
        taipei(FIRST, "09:00"),
        lambda w, kind: w.ok(filed.get(w.at.date(), []) if kind == "sii" else []),
    )
    out = tmp_path / "list"
    assert world.collect(out, last=date(2027, 1, 5)) == tool.DONE

    base = ("--db", pages.db, "--month", "2026-12", "--list", out)
    alone = run_compare(capsys, *base)
    # November's correction counts as December's filing.
    assert alone["nights"][1]["outcomes"] == {"listed": 2, "unread": 1}

    both = run_compare(capsys, *base, "--compact-month")
    assert both["before"]["nights"] == alone["nights"]
    assert both["verdict_before"] == both["before"]["verdict"] == alone["verdict"]
    assert both["verdict_after"] == both["after"]["verdict"]
    first, second = both["after"]["nights"]
    assert first["outcomes"] == {"listed": 1}
    assert second["outcomes"] == {"other_month": 1, "unread": 2}
    assert second["missing"] == 1
    months = [
        {"subject": november, "before": None, "after": "2026-11", "rows": 2},
        {
            "subject": "11512-營業收入資訊",
            "before": None,
            "after": "2026-12",
            "rows": 1,
        },
    ]
    assert both["months_read_differently"] == months
    assert "subjects_read_differently" not in both

    # With other words too, the second verdict has both, on the rows they make revenue.
    rules = tmp_path / "rules.json"
    words = {"revenue": ["營業收入", "營業額"], "statement": ["IFRSs"]}
    rules.write_text(json.dumps(words))
    both = run_compare(capsys, *base, "--compact-month", "--subject-rules", rules)
    assert both["before"]["nights"] == alone["nights"]
    assert both["after"]["nights"][1]["outcomes"] == {"other_month": 3}
    assert {item["subject"] for item in both["subjects_read_differently"]} == {
        "11504-IFRSs資產負債表",
        "11511-合併營業額",
    }
    other = {**months[0], "subject": "11511-合併營業額", "rows": 1}
    assert both["months_read_differently"] == [months[0], other, months[1]]


def test_a_damaged_or_missing_page_leaves_the_night_out(tmp_path, capsys):
    pages = Pages(tmp_path)
    month = Month(2026, 12)
    pages.store(date(2027, 1, 4), month, {"1101": 1})
    pages.store(date(2027, 1, 5), month, {"1101": 1, "1102": 1})
    pages.store(date(2027, 1, 6), month, {"1101": 1, "1102": 1, "1103": 1})
    pages.con.execute("UPDATE raw_payloads SET sha256 = 'x' WHERE id = 5")
    pages.con.execute("DELETE FROM raw_payloads WHERE id = 1")
    pages.con.commit()
    result = run_compare(capsys, "--db", pages.db, "--month", "2026-12")
    assert [n["day"] for n in result["nights"]] == ["2027-01-06"]
    assert len(result["left_out"]) == 2


def test_refusals(tmp_path, capsys):
    missing = str(tmp_path / "none.db")
    assert tool.main(["compare", "--db", missing, "--month", "2026-12"]) == 2
    empty = tmp_path / "empty.db"
    empty.touch()
    base = ["compare", "--db", str(empty), "--month", "2026-12"]
    capsys.readouterr()
    assert tool.main([*base, "--compact-month"]) == 2
    assert "--compact-month needs --list" in capsys.readouterr().out
    days = ["--start", "2027-01-02", "--end", "2027-01-01"]
    assert tool.main(["collect", "--out", str(tmp_path / "o"), *days]) == 2
    days = ["--start", "2027-01-01", "--end", "2027-01-01", "--times", "22:00"]
    assert tool.main(["collect", "--out", str(tmp_path / "o"), *days]) == 2
    assert not (tmp_path / "o").exists()
