"""P2's and A1's statement fields for the quarters the daily snapshot wrote (#1986).

The frozen readings (``round15_research.margins_up``, ``round17_research.net_issue``)
take their fields from ``fundamental_snapshots.data_json``, as MOPS ``t163sb04``
writes them.  From 2026Q2 on that row is the daily OpenAPI snapshot's
(``source=mops_fundamental``): no gross profit, no net income to the parent and no
``report_format``, so every company lacked the fields.  Here only those rows are
filled, from ``quarterly_statements`` (#1986 決定 8234885804, 接法甲); the
definitions, their ``definitions_sha256`` and the source tools are not touched:

- only a ``mops_fundamental`` row is filled.  A ``t163sb04`` row stays as it is, and
  so does an archive row (``mops_tifrs_zip``, the delisted companies' EPS): it
  counted as missing when P2 and A1 were judged;
- revenue and EPS are the snapshot row's own columns; gross profit, operating
  income, net income (P2) and net income to the parent (A1) are
  ``quarterly_statements``'.  All year to date, thousand NTD, as ``t163sb04``;
- an individual report has no line for the parent's share: ``t163sb04`` prints
  ``--``, ``quarterly_statements`` holds the whole net income instead
  (``data_json.fallbacks``; the archive's ``report_kind`` ``ir``／``er``).  It is
  missing here, as it was;
- ``report_format`` is the row's own (the OpenAPI feeds' codes named as
  ``t163sb04`` does).  A row read from the company's pages (``mops_t164sb03_04``,
  all of 2026Q2) has none: the company's quarter before gives it, else the quarter
  after, and ``general`` only with a gross profit; otherwise it is missing;
- the availability date stays ``fundamental_snapshots``': ``quarterly_statements``
  holds the day it was first fetched, for 2026Q2 months after the event day.

``check`` stops a run whose event day lacks too many of the fields (``LIMITS``).
The command line lists P2's and A1's names and missing shares of the event days,
read only; no return is read:

    python tools/research/forward_statements.py --db <stock.db> --from 2026-08-01 --to 2026-12-31
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import evidence_lib as lib  # noqa: E402
import explore_research as er  # noqa: E402
import portfolio_research as pr  # noqa: E402
import round5_research as r5  # noqa: E402
import round14_research as r14  # noqa: E402
import round15_research as r15  # noqa: E402
import round17_research as r17  # noqa: E402

SNAPSHOT = "mops_fundamental"
T163SB04 = "mops_t163sb04"
GENERAL = r15.REPORT_FORMAT
PARENT = "net_income_parent_ytd"
INDIVIDUAL_KINDS = ("ir", "er")
CODES = ("P2", "A1")
# An event day whose (stale + fields) ÷ members is above this stops the run: the
# largest share of the event days 2014-05-15 .. 2026-05-15 (2014Q1 .. 2026Q1) plus
# 10 points, rounded up to a whole point (#1986 決定 8234885804 第 4 點).  Of the
# 49 event days in the research database the largest is 2015-08-14's (2015Q2):
# P2 70 of 372 (18.82%), A1 76 of 372 (20.43%).  Fixed before 2026Q2 was read.
LIMITS = {"P2": 0.29, "A1": 0.31}
# the fields margins_up／net_issue needs, by the statement's attribute
LABELS = {
    "revenue": "營業收入",
    "gross": "營業毛利",
    "operating": "營業利益",
    "eps": "基本每股盈餘",
}
NET_LABELS = {"P2": "本期淨利", "A1": "歸屬母公司淨利"}
ATTRIBUTES = {"P2": r15.FIELDS, "A1": ("net", "eps")}
NEXT_STEP = "等每日大項換到這一季後重跑"
# the daily feeds only have the latest quarter: an older one does not come back
OLDER_STEP = (
    "較早的季每日大項不會再換回去，先查 `quarterly_statements` 那一季、補齊再重跑"
)
COUNT_KEYS = ("replaced", "previous", "next", "no_format", "no_row")
# the command line's panel starts this many days before its first day: the 20
# bars of the universe's mean volume
WARMUP_DAYS = 400


class MissingFields(Exception):
    """Too many of an event day's companies lack the fields: no list is written."""


@dataclass
class Filled:
    """What ``fill`` replaced: counts by the quarter's end (``COUNT_KEYS``)."""

    quarters: dict[str, dict[str, int]] = field(default_factory=dict)

    def add(self, end: date, key: str) -> None:
        row = self.quarters.setdefault(end.isoformat(), dict.fromkeys(COUNT_KEYS, 0))
        row[key] += 1

    def listed(self) -> dict[str, dict[str, int]]:
        return dict(sorted(self.quarters.items()))


def format_name(code: str | None, end: date) -> str | None:
    """``t163sb04``'s name of a format: the OpenAPI feeds file ``ci``, ``ins``…,
    the archive's rows already hold the name."""

    from worker.quarterly_fundamentals import Quarter
    from worker.quarterly_xbrl import INDUSTRY_FORMATS, report_format_of

    if code in INDUSTRY_FORMATS:
        return report_format_of(code, Quarter(end.year, end.month // 3))
    return code


def _next_quarter(end: date) -> date:
    month = end.month + 3
    if month > 12:
        return date(end.year + 1, 3, 31)
    return date(end.year, month, 31 if month == 12 else 30)


@dataclass(frozen=True)
class Row:
    """One ``quarterly_statements`` row; ``report_format`` None when not stored."""

    report_format: str | None
    gross: float | None
    operating: float | None
    net: float | None
    parent: float | None  # None for an individual report


def _rows(con, start: date, end: date) -> dict[tuple[int, date], Row]:
    out = {}
    for instrument_id, period, gross, operating, net, parent, text in con.execute(
        "select instrument_id, period_end, gross_profit_ytd, operating_income_ytd, "
        "net_income_ytd, net_income_parent_ytd, sl_json(data_json) "
        "from quarterly_statements where period_end >= ? and period_end <= ?",
        (start.isoformat(), end.isoformat()),
    ):
        data = json.loads(text) if text else {}
        whole = (
            PARENT in (data.get("fallbacks") or ())
            or data.get("report_kind") in INDIVIDUAL_KINDS
        )
        quarter = date.fromisoformat(period)
        out[instrument_id, quarter] = Row(
            format_name(data.get("report_format"), quarter),
            gross,
            operating,
            net,
            None if whole else parent,
        )
    return out


def _formats(con, start: date, end: date) -> dict[tuple[int, date], str]:
    """The formats ``fundamental_snapshots`` holds (t163sb04's, the archive's)."""

    return {
        (instrument_id, date.fromisoformat(period)): name
        for instrument_id, period, name in con.execute(
            "select instrument_id, period_end, "
            "json_extract(sl_json(data_json), '$.report_format') "
            "from fundamental_snapshots where source != ? "
            "and period_end >= ? and period_end <= ?",
            (SNAPSHOT, start.isoformat(), end.isoformat()),
        )
        if name is not None
    }


def _format_of(
    key: tuple[int, date], rows: dict, formats: dict
) -> tuple[str | None, str | None]:
    """(the format, where it came from: None the row's own, ``previous``,
    ``next`` or ``no_format``).  The caller goes through a company's quarters
    oldest first and keeps each answer in ``formats``."""

    row = rows[key]
    if row.report_format is not None:
        return row.report_format, None
    instrument_id, end = key
    for where, other in (
        ("previous", r15._quarter_before(end)),
        ("next", _next_quarter(end)),
    ):
        near = (instrument_id, other)
        name = formats.get(near) or (rows[near].report_format if near in rows else None)
        if name is None:
            continue
        # only the general format has a gross profit
        if (name == GENERAL) != (row.gross is not None):
            return None, "no_format"
        return name, where
    return None, "no_format"


def fill(
    db: Path, code: str, statements: dict[int, list], end: date, every: bool = False
) -> tuple[dict[int, list], Filled]:
    """``statements`` (``round15_research.load_statements``' for P2,
    ``round17_research.load_share_statements``' for A1) with the snapshot's rows
    filled; the other rows are the same objects.  A row ``quarterly_statements``
    does not have stays as it was (missing).

    ``every`` also replaces ``t163sb04``'s rows: the check that both sources give
    the same names (AC-4), never a run's reading.
    """

    sources = (SNAPSHOT, T163SB04) if every else (SNAPSHOT,)
    filled = Filled()
    con = lib.connect_read_only(db)
    try:
        wanted = {
            (instrument_id, date.fromisoformat(period)): (revenue, eps)
            for instrument_id, period, revenue, eps in con.execute(
                "select instrument_id, period_end, revenue, eps "
                "from fundamental_snapshots where announcement_date is not null "
                f"and announcement_date <= ? and source in ({','.join('?' * len(sources))})",
                (end.isoformat(), *sources),
            )
            if instrument_id in statements
        }
        if not wanted:
            return statements, filled
        # from the quarter before the first one replaced (its format)
        start = r15._quarter_before(min(period for _id, period in wanted))
        rows, formats = _rows(con, start, end), _formats(con, start, end)
    finally:
        con.close()
    names: dict[tuple[int, date], str | None] = {}
    for key in sorted(wanted, key=lambda item: (item[1], item[0])):
        if key not in rows:
            filled.add(key[1], "no_row")
            continue
        name, where = _format_of(key, rows, formats)
        names[key] = name
        if name is not None:
            formats.setdefault(key, name)
        filled.add(key[1], "replaced")
        if where is not None:
            filled.add(key[1], where)

    def one(instrument_id: int, old: Any) -> Any:
        key = (instrument_id, old.period_end)
        if key not in names:
            return old
        row, (revenue, eps) = rows[key], wanted[key]
        if code == "P2":
            return r15.Statement(
                old.announced, old.period_end, names[key],
                revenue, row.gross, row.operating, row.net,
            )  # fmt: skip
        return r17.ShareStatement(
            old.announced, old.period_end, names[key], row.parent, eps
        )

    return {
        instrument_id: [one(instrument_id, old) for old in history]
        for instrument_id, history in statements.items()
    }, filled


# --- the check --------------------------------------------------------------------


def label(end: date) -> str:
    return f"{end.year}Q{end.month // 3}"


def needed(code: str, quarter: date) -> list[date]:
    if code == "P2":
        return r15._needed(quarter)
    return [quarter, r15._quarter_back(quarter, r17.LAG)]


def missing_share(event: dict[str, Any]) -> float:
    """(the latest quarter not the deadline's + a field missing) ÷ the members."""

    if not event["members"]:
        return 0.0
    return (event["stale"] + event["fields"]) / event["members"]


def gaps(
    code: str, statements: dict[int, list], ids: list[int], day: date, quarter: date
) -> list[tuple[date, str, int]]:
    """(quarter, field, companies without it), the most first.  A company of
    another format has no such field and is not counted."""

    counts: Counter = Counter()
    for instrument_id in ids:
        known = r15._known(statements.get(instrument_id, []), day)
        for end in needed(code, quarter):
            row = known.get(end)
            if row is None:
                counts[end, "整列"] += 1
                continue
            if row.report_format is None:
                counts[end, "報表格式"] += 1
            elif row.report_format != GENERAL:
                continue
            for name in ATTRIBUTES[code]:
                if getattr(row, name) is None:
                    text = NET_LABELS[code] if name == "net" else LABELS[name]
                    counts[end, text] += 1
    return sorted(
        ((end, text, n) for (end, text), n in counts.items()),
        key=lambda item: (-item[2], item[0], item[1]),
    )


def check(
    code: str, panel: Any, statements: dict[int, list], coverage: dict[str, Any]
) -> None:
    """Raise ``MissingFields`` on the first event day above ``LIMITS``; called
    on the plan, before any trade is simulated."""

    limit = LIMITS[code]
    events = [e for _y, year in sorted(coverage.items()) for e in year["events"]]
    for event in events:
        share = missing_share(event)
        if share <= limit:
            continue
        day = date.fromisoformat(event["signal_date"])
        quarter = date.fromisoformat(event["quarter"])
        ids = [
            item.instrument_id for item, _at in lib.universe(panel, day, r15.MIN_LOTS)
        ]
        found = gaps(code, statements, ids, day, quarter)
        # what alone is above the limit; the largest when none is
        large = [g for g in found if g[2] > limit * len(ids)] or found[:3]
        where = "、".join(f"{label(end)} {text} {n:,} 家" for end, text, n in large)
        ends = sorted({g[0] for g in large})
        step = f"{NEXT_STEP}（{label(quarter)}）" if quarter in ends else ""
        older = "、".join(label(end) for end in ends if end != quarter)
        if older:
            step += ("；" if step else "") + f"{OLDER_STEP}（{older}）"
        raise MissingFields(
            f"{code} 的事件日 {day}（{label(quarter)}）缺欄位 {share:.1%}，"
            f"超過門檻 {limit:.0%}（母體 {len(ids):,} 檔），不輸出名單；"
            f"缺的是 {where}。{step}"
        )


def lines(quarters: dict[str, dict[str, int]]) -> list[str]:
    """``summary.md``'s table of what was filled."""

    out = [
        "`fundamental_snapshots` 是每日快照（`mops_fundamental`）的列，毛利、營業利益、淨利改讀 "
        "`quarterly_statements`（#1986）；定義與 `definitions_sha256` 不變。全部標的，不只母體。",
        "",
        "| 季 | 換掉的列 | 格式用前一季補 | 格式用後一季補 | 格式補不出（當缺值） | 新表沒有列（照舊缺值） |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for end, row in quarters.items():
        cells = " | ".join(f"{row[key]:,}" for key in COUNT_KEYS)
        out.append(f"| {label(date.fromisoformat(end))} | {cells} |")
    return out


# --- the command line: the names and the missing shares, no return ----------------


def event_names(
    code: str,
    panel: Any,
    statements: dict[int, list],
    dividends: dict[int, list],
    day: date,
    quarter: date,
) -> dict[str, Any]:
    """One event day's list as ``plan_p2``／``plan_a1`` choose it (a test holds
    them equal), without the overlaps, the reference and the trades."""

    ctx = SimpleNamespace(statements=statements, dividends=dividends)
    members = [item for item, _at in lib.universe(panel, day, r15.MIN_LOTS)]
    reasons: Counter = Counter()
    ranked = []
    for item in members:
        tie = pr.tie_break(day, item.instrument_id)
        if code == "P2":
            got = r15.margins_up(ctx, item, day, quarter)
            if got.qualifies:
                ranked.append((tie, item.instrument_id))
        else:
            got = r17.net_issue(ctx, item, day, quarter)
            keys = tuple(r17.HYPOTHESES["A1"]["keys"])
            order = r5.order_key({keys[0][0]: got.value}, keys, tie)
            ranked.append((order, item.instrument_id))
        reasons[got.reason or "valued"] += 1
    ranked.sort(key=lambda row: row[0])
    source = r15 if code == "P2" else r17
    names = [key for _order, key in ranked[: source.HYPOTHESES[code]["top"]]]
    event = {
        "code": code,
        "signal_date": day.isoformat(),
        "quarter": label(quarter),
        "members": len(members),
        "hits": reasons["valued"],
        **{key: reasons[key] for key in ("stale", "format", "fields")},
        "names": names,
    }
    return {**event, "missing": missing_share(event)}


def inspect(
    db: Path, first: date, last: date, raw_dir: Path, compare: bool = False
) -> dict[str, Any]:
    """The event days from ``first`` to ``last``: P2's and A1's names and missing
    shares by the reading of a run; ``compare`` also by the frozen reading alone
    and with every ``t163sb04`` row replaced."""

    base = er.load_context(db, first - timedelta(days=WARMUP_DAYS), last, raw_dir)
    panel = base.market.panel
    raw = {
        "P2": r15.load_statements(db, panel.series, last),
        "A1": r17.load_share_statements(db, panel.series, last),
    }
    dividends = r17.load_stock_dividends(db, panel.series, last)
    days = [
        (panel.sessions[at], quarter)
        for at, quarter in r14.quarter_events(panel.sessions)
        if first <= panel.sessions[at] <= last
    ]
    readings: dict[str, dict[str, Any]] = {}
    filled = {}
    for code in CODES:
        now, counts = fill(db, code, raw[code], last)
        filled[code] = counts.listed()
        readings[code] = {"run": now}
        if compare:
            readings[code]["frozen"] = raw[code]
            readings[code]["replaced"] = fill(db, code, raw[code], last, every=True)[0]
    con = lib.connect_read_only(db)
    try:
        symbols = dict(con.execute("select id, symbol from instruments"))
    finally:
        con.close()
    events = []
    for day, quarter in days:
        for code in CODES:
            for reading, statements in readings[code].items():
                event = event_names(code, panel, statements, dividends, day, quarter)
                event["names"] = [symbols[key] for key in event["names"]]
                events.append({"reading": reading, **event})
    return {"filled": filled, "events": events}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="forward_statements.py", description=__doc__)
    parser.add_argument("--db", required=True)
    parser.add_argument("--from", dest="first", type=date.fromisoformat, required=True)
    parser.add_argument("--to", dest="last", type=date.fromisoformat, required=True)
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--json", action="store_true", help="the names too")
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory() as raw_dir:
        result = inspect(
            Path(args.db), args.first, args.last, Path(raw_dir), args.compare
        )
    if args.json:
        print(json.dumps(result, ensure_ascii=False))
        return 0
    for code, quarters in result["filled"].items():
        for end, row in quarters.items():
            print(code, label(date.fromisoformat(end)), json.dumps(row))
    print(
        "對象 | 讀法 | 事件日 | 季 | 母體 | 符合或有值 | 名單 | 最新一季不對 | 其他格式 | 欄位缺 | 缺欄位比例"
    )
    for e in result["events"]:
        print(
            f"{e['code']} | {e['reading']} | {e['signal_date']} | {e['quarter']} "
            f"| {e['members']} | {e['hits']} | {len(e['names'])} | {e['stale']} "
            f"| {e['format']} | {e['fields']} | {e['missing']:.2%}"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
