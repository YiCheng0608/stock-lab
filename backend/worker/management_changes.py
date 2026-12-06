"""Management changes of the research DB, from material-information subjects (Issue #1324).

``worker.cli management-changes backfill`` reads the 主旨 of the research DB's
``events`` rows of MOPS material information (``source`` ``SOURCE``,
``event_type`` ``EVENT_TYPE``; 發言日期 ``FIRST_DAY`` onwards) and keeps each
officer a subject names with a change word in ``management_changes``: one row
an announcement and officer.  #1319 chose this (report 7452957149, decision
7453054574): the subjects are already stored, the details (``t05st01``, one
request an announcement) are not fetched.

Sends no request and does not change ``events``.

- **Rules** (``classify``, ``RULE_VERSION``): whitespace is removed first.  An
  officer of ``ROLES`` counts when one of ``CHANGE_WORDS`` starts within
  ``WINDOW`` characters after it.  The longest name is taken first, so
  代理發言人 is not also 發言人, and 副總經理／副董事長 (``NOT_ROLES``) are not
  總經理／董事長.  A subject naming a 子公司 (代重要子公司, 代本公司之子公司,
  公告子公司...) is counted (``subsidiary``; those that also say 本公司,
  ``subsidiary_with_own``), never written (#1324 decision 7456701049).  A subject with 補充, 更正 or 簡歷 is written with ``amendment``.
  ``change_hint`` is the subject's own ``HINT_WORDS`` in the order written
  (joined with 、), NULL when it has none.
- **Rows**: the key is ``(event_id, role)``; the instrument and 發言日期 are the
  event's, 發言時間 the event's ``details_json`` time as HH:MM:SS (NULL when it
  has none).  A rerun writes nothing (``unchanged``); a row the rules no longer
  give is removed; an event removed takes its rows with it (``ON DELETE
  CASCADE``).
- **Rule versions**: the table holds one version.  When rows anywhere in the
  table are of another ``rule_version``, the run fails before writing: rows
  outside the range always (rerun over a range that holds them), rows in it
  unless ``reapply``,
  which rewrites them as this version (the old version's rows are not kept;
  the old rules are in the history of this file).
- **Commits**: one a calendar year, so a stopped run leaves whole years; a
  rerun finishes the rest.

Only on the research database (``quarterly_xbrl.research_refusal``), holding
maintenance mode (``worker.cli``).
"""

from __future__ import annotations

import json
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

from sqlalchemy import String, Text, func, inspect, literal, select, type_coerce
from sqlalchemy.orm import Session

from app.models import Event, ManagementChange
from worker.pipeline import _base_event_title
from worker.quarterly_xbrl import research_refusal

SOURCE = "mops_material_information"
EVENT_TYPE = "material_information"
FIRST_DAY = date(2004, 2, 1)
MAX_LISTED = 20


# --- the subject rules (#1324 scope 1; docs/DATA_SOURCES.md) ---------------------

RULE_VERSION = "management_change_v1"
ROLES = (
    "總經理",
    "執行長",
    "財務主管",
    "會計主管",
    "財會主管",
    "發言人",
    "代理發言人",
    "稽核主管",
    "研發主管",
    "董事長",
)
# Longer names that hold an officer's name but are another officer.
NOT_ROLES = ("副總經理", "副董事長")
CHANGE_WORDS = (
    "異動",
    "變動",
    "變更",
    "辭任",
    "辭職",
    "解任",
    "新任",
    "退休",
    "請辭",
)
# Characters between the officer and the change word, at most.
WINDOW = 12
# Any subject naming a subsidiary: a literal 代子公司 would keep 代重要子公司
# and the like as the company's own (#1324 question 7456682758).
SUBSIDIARY = "子公司"
OWN = "本公司"
AMENDMENT_WORDS = ("補充", "更正", "簡歷")
HINT_WORDS = ("辭任", "辭職", "請辭", "解任", "退休", "新任")

_SPACE = re.compile(r"\s+")
# Longest first: at one position the longer name wins.
_NAMES = re.compile(
    "|".join(sorted(ROLES + NOT_ROLES, key=lambda name: (-len(name), name)))
)
_CHANGE_AFTER = re.compile(rf".{{0,{WINDOW}}}?(?:{'|'.join(CHANGE_WORDS)})")
_HINTS = re.compile("|".join(HINT_WORDS))


@dataclass(frozen=True)
class Subject:
    """What the rules read in one 主旨."""

    roles: tuple[str, ...]
    change_hint: str | None
    amendment: bool
    subsidiary: bool


def normalised(title: str | None) -> str:
    return _SPACE.sub("", title or "")


def base_title(title: str) -> str:
    """The subject without the same-day suffixes the collect adds (#204).

    「（發言時間 HH:MM:SS）」 and 「（#N）」: the collect's own rule
    (``pipeline._base_event_title``), so the two never drift apart.
    """

    return _base_event_title(title)


def classify(title: str | None) -> Subject | None:
    """The officers a 主旨 names with a change word, or None when it names none.

    ``roles`` are in the order written, each once.  A 子公司 subject is
    returned with ``subsidiary`` so it can be counted; it is not written.
    """

    text = normalised(title)
    roles: list[str] = []
    for found in _NAMES.finditer(text):
        name = found.group()
        if name in NOT_ROLES or name in roles:
            continue
        if _CHANGE_AFTER.match(text, found.end()):
            roles.append(name)
    if not roles:
        return None
    hints: list[str] = []
    for found in _HINTS.finditer(text):
        if found.group() not in hints:
            hints.append(found.group())
    return Subject(
        roles=tuple(roles),
        change_hint="、".join(hints) or None,
        amendment=any(word in text for word in AMENDMENT_WORDS),
        subsidiary=SUBSIDIARY in text,
    )


def announcement_time(value: Any) -> str | None:
    """發言時間 as HH:MM:SS (``153655``, ``15:36:55``, ``93655``), else None."""

    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    if len(digits) not in {5, 6}:
        return None
    digits = digits.zfill(6)
    return f"{digits[:2]}:{digits[2:4]}:{digits[4:]}"


# --- the backfill ------------------------------------------------------------------


def _time_column():
    """發言時間 of ``details_json``, read in SQLite.

    SQLite's ``json_extract`` matches a key as written in the stored text, and
    the ORM stores 發言時間 escaped (``\\u767c...``): both spellings are tried.
    The paths are plain text binds (a JSON-typed one is sent JSON-encoded).
    """

    details = type_coerce(Event.details_json, Text)
    paths = []
    for key in ("發言時間", "SpeechTime", "AnnouncementTime"):
        escaped = key.encode("ascii", "backslashreplace").decode("ascii")
        paths.extend(dict.fromkeys((key, escaped)))
    return func.coalesce(
        *(func.json_extract(details, literal(f'$."{key}"', String)) for key in paths)
    )


def _years(start: date, end: date) -> list[tuple[date, date]]:
    return [
        (max(start, date(year, 1, 1)), min(end, date(year, 12, 31)))
        for year in range(start.year, end.year + 1)
    ]


def _write_year(db: Session, first: date, last: date) -> dict[str, Any]:
    events = db.execute(
        select(
            Event.id,
            Event.instrument_id,
            Event.event_date,
            Event.title,
            _time_column(),
        )
        .where(
            Event.source == SOURCE,
            Event.event_type == EVENT_TYPE,
            Event.event_date >= first,
            Event.event_date <= last,
        )
        .order_by(Event.id)
    ).all()
    wanted: dict[tuple[int, str], dict[str, Any]] = {}
    counts: Counter[str] = Counter()
    roles: Counter[str] = Counter()
    hints: Counter[str] = Counter()
    companies: set[int] = set()
    for event_id, instrument_id, event_date, title, clock in events:
        subject_title = base_title(title or "")
        subject = classify(subject_title)
        if subject is None:
            continue
        if subject.subsidiary:
            counts["subsidiary"] += 1
            if OWN in normalised(subject_title):
                # What the exclusion may cost: 本公司及轉投資子公司… (also counts
                # 代本公司之子公司…; the samples tell them apart).
                counts["subsidiary_with_own"] += 1
            continue
        counts["announcements"] += 1
        if subject.amendment:
            counts["amendments"] += 1
        else:
            hints[subject.change_hint or "none"] += 1
            if instrument_id is not None:
                companies.add(instrument_id)
        for role in subject.roles:
            roles[role] += 1
            wanted[(event_id, role)] = {
                "event_id": event_id,
                "instrument_id": instrument_id,
                "announced_date": event_date,
                "announced_time": announcement_time(clock),
                "role": role,
                "change_hint": subject.change_hint,
                "amendment": subject.amendment,
                "title": subject_title,
                "rule_version": RULE_VERSION,
            }
    held = {
        (row.event_id, row.role): row
        for row in db.scalars(
            select(ManagementChange).where(
                ManagementChange.announced_date >= first,
                ManagementChange.announced_date <= last,
            )
        )
    }
    for key, fields in wanted.items():
        row = held.get(key)
        if row is None:
            db.add(ManagementChange(**fields))
            counts["inserted"] += 1
        elif any(getattr(row, name) != value for name, value in fields.items()):
            for name, value in fields.items():
                setattr(row, name, value)
            counts["updated"] += 1
        else:
            counts["unchanged"] += 1
    for key, row in held.items():
        if key not in wanted:
            db.delete(row)
            counts["removed"] += 1
    return {
        "events": len(events),
        "announcements": counts["announcements"],
        # Announcements without 補充／更正／簡歷, and their instruments.
        "own_announcements": counts["announcements"] - counts["amendments"],
        "own_companies": len(companies),
        "amendments": counts["amendments"],
        "subsidiary": counts["subsidiary"],
        "subsidiary_with_own": counts["subsidiary_with_own"],
        "rows": len(wanted),
        **{k: counts[k] for k in ("inserted", "updated", "removed", "unchanged")},
        "roles": dict(roles),
        "change_hints": dict(hints),
    }


def backfill(
    db: Session,
    start: date | None = None,
    end: date | None = None,
    *,
    reapply: bool = False,
) -> dict[str, Any]:
    if not inspect(db.get_bind()).has_table(ManagementChange.__tablename__):
        raise ValueError(f"{ManagementChange.__tablename__} is missing: run init-db")
    start = start or FIRST_DAY
    if start < FIRST_DAY:
        raise ValueError(
            f"--start is before {FIRST_DAY.isoformat()}, where the rules start"
        )
    if end is None:
        end = db.scalar(
            select(func.max(Event.event_date)).where(
                Event.source == SOURCE, Event.event_type == EVENT_TYPE
            )
        )
        if end is None:
            raise ValueError(f"events has no {SOURCE} row")
    if end < start:
        raise ValueError("--end is before --start")
    # The whole table holds one version: rows of another one anywhere stop the
    # run, so a short range cannot leave two versions side by side (#1325
    # review 7457554660 1).
    in_range = ManagementChange.announced_date.between(start, end)
    stale: dict[str, int] = {}
    stale_outside: dict[str, int] = {}
    for version, inside, count in db.execute(
        select(ManagementChange.rule_version, in_range, func.count())
        .where(ManagementChange.rule_version != RULE_VERSION)
        .group_by(ManagementChange.rule_version, in_range)
    ):
        (stale if inside else stale_outside)[version] = count
    if stale_outside:
        raise ValueError(
            f"rows of another rule_version {stale_outside} outside "
            f"{start.isoformat()}..{end.isoformat()}: rerun with --reapply over "
            f"a range that holds them (no --start／--end is the whole table)"
        )
    if stale and not reapply:
        raise ValueError(
            f"rows of another rule_version {stale}: rerun with --reapply "
            f"to rewrite them as {RULE_VERSION}"
        )
    started = time.monotonic()
    totals: Counter[str] = Counter()
    roles: Counter[str] = Counter()
    hints: Counter[str] = Counter()
    by_year: dict[str, dict[str, Any]] = {}
    for first, last in _years(start, end):
        written = _write_year(db, first, last)
        db.commit()
        for key in (
            "events",
            "announcements",
            "own_announcements",
            "amendments",
            "subsidiary",
            "subsidiary_with_own",
            "rows",
            "inserted",
            "updated",
            "removed",
            "unchanged",
        ):
            totals[key] += written[key]
        roles.update(written["roles"])
        hints.update(written["change_hints"])
        by_year[str(first.year)] = {
            key: written[key]
            for key in (
                "announcements",
                "own_announcements",
                "own_companies",
                "amendments",
                "subsidiary",
                "subsidiary_with_own",
                "rows",
            )
        }
        _progress(first.year, totals, started)
    return {
        "status": "success",
        "start": start.isoformat(),
        "end": end.isoformat(),
        "requests": 0,
        "reapply": reapply,
        "rule_version": RULE_VERSION,
        "replaced_rule_versions": stale,
        "events_read": totals["events"],
        "announcements": totals["announcements"],
        "own_announcements": totals["own_announcements"],
        "amendments": totals["amendments"],
        "subsidiary_not_written": totals["subsidiary"],
        "subsidiary_with_own": totals["subsidiary_with_own"],
        "rows": totals["rows"],
        "inserted": totals["inserted"],
        "updated": totals["updated"],
        "removed": totals["removed"],
        "unchanged": totals["unchanged"],
        "changed": totals["inserted"] + totals["updated"] + totals["removed"],
        "roles": dict(sorted(roles.items(), key=lambda item: -item[1])),
        "change_hints_own": dict(sorted(hints.items(), key=lambda item: -item[1])),
        "by_year": by_year,
        "duration_seconds": round(time.monotonic() - started, 1),
    }


def _progress(year: int, totals: Counter[str], started: float) -> None:
    # One line a year on stderr; stdout keeps the one JSON result.
    print(
        json.dumps(
            {
                "year": year,
                "rows": totals["rows"],
                "changed": totals["inserted"] + totals["updated"] + totals["removed"],
                "seconds": round(time.monotonic() - started, 1),
            }
        ),
        file=sys.stderr,
        flush=True,
    )


def run_management_changes_backfill(
    start: str | None = None,
    end: str | None = None,
    *,
    reapply: bool = False,
    db_path: Path | None = None,
) -> dict[str, Any]:
    """``worker.cli management-changes backfill``: refused (exit 2) off the research DB."""

    from app.db import SessionLocal

    refused = research_refusal(db_path)
    if refused is not None:
        return {"status": "refused", "error": refused}
    try:
        first = date.fromisoformat(start) if start else None
        last = date.fromisoformat(end) if end else None
    except ValueError as exc:
        return {"status": "failed", "error": str(exc)}
    with SessionLocal() as db:
        try:
            return backfill(db, first, last, reapply=reapply)
        except ValueError as exc:
            db.rollback()
            return {"status": "failed", "error": str(exc)}
