"""Management changes of the research DB, from material-information subjects (#1324, #1355).

``worker.cli management-changes backfill`` reads the 主旨 of the research DB's
``events`` rows of MOPS material information (``source`` ``SOURCE``,
``event_type`` ``EVENT_TYPE``; 發言日期 ``FIRST_DAY`` onwards) and keeps each
officer a subject names with a change word in ``management_changes``: one row
an announcement and officer.  #1319 chose this (report 7452957149, decision
7453054574): the subjects are already stored, the details (``t05st01``, one
request an announcement) are not fetched.

Sends no request and does not change ``events``.

- **Rules** (``classify``, ``RULE_VERSION`` ``management_change_v2``,
  #1355; v1 is in the history of this file): whitespace is removed first.
  An officer of ``ROLES`` counts when one of ``CHANGE_WORDS`` starts within
  ``WINDOW`` characters after it, or ends within ``WINDOW_BEFORE`` before it
  (新任總經理); officers of one list share it (財務主管、會計主管及代理發言人
  異動).  The longest name is taken first, so 代理發言人 is not also 發言人;
  ``NOT_ROLES`` (副總經理, 總經理室, 董事長特助...) and 代理＋an officer are
  not the officer; ``JOINT_ROLES`` (財務及會計主管, 財會主管...) are two.  A
  subject naming a 子公司, 孫公司, 子行 or 母公司 (``SUBSIDIARY``), or
  announcing for another company (``PROXY``), is counted
  (``subsidiary``; those that also say 本公司, ``subsidiary_with_own``), never
  written (#1324 decision 7456701049).  A subject with 補充, 更正 or 簡歷 is
  written with ``amendment``.  ``change_hint`` is the subject's own
  ``HINT_WORDS`` in the order written (joined with 、), NULL when it has none.
  A subject about a share or capital matter (``_CAPITAL``: 董事長決議變更…
  減資基準日) is counted (``capital_matter``), never written.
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


# --- the subject rules (#1355 scope 1; docs/DATA_SOURCES.md) ----------------------

RULE_VERSION = "management_change_v2"
ROLES = (
    "總經理",
    "執行長",
    "財務主管",
    "會計主管",
    "發言人",
    "代理發言人",
    "稽核主管",
    "研發主管",
    "董事長",
)
# Names that hold an officer's name but are another post, or a room: never
# an officer of ``ROLES`` (#1324 decision 7471088492 3).
NOT_ROLES = (
    "副總經理",
    "副董事長",
    "副執行長",
    "榮譽董事長",
    "名譽董事長",
    "總經理室",
    "董事長室",
    "董事長特助",
    "董事長特別助理",
    "總經理特助",
    "總經理特別助理",
)
# One name for two officers: 財務及會計主管, 會計暨財務主管, 財會主管...
_JOINERS = ("", "及", "暨", "與", "和", "、", "/", "／", "兼", "兼任", "或", "&", "＆")
JOINT_ROLES: dict[str, tuple[str, ...]] = {
    "財會主管": ("財務主管", "會計主管"),
    **{
        f"{first}{joiner}{second}主管": (f"{first}主管", f"{second}主管")
        for first, second in (("財務", "會計"), ("會計", "財務"))
        for joiner in _JOINERS
    },
}
# 代理總經理, 暫代財務主管, 代總經理...: the acting officer is not the
# officer (代理發言人 is its own officer; #1355 decision 7483458407).
ACTING = ("代理", "暫代", "代")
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
    "離職",
    "卸任",
    "更換",
    "任命",
    "委任",
    "聘任",
    "接任",
    "調任",
    "改派",
)
# Characters between the officer and a change word after it, at most; also
# between two officers of one list (whose change word comes after the last).
WINDOW = 12
# Characters between a change word and the officer after it (新任總經理,
# 變更本公司發言人, 聘任某某先生為總經理), at most.
WINDOW_BEFORE = 12
# Between two officers of one list there is one of these, and none of
# ``_BREAKS``.
_LIST = re.compile("、|及|暨|與|和|/|／|兼|並|或|&|＆")
# A sentence break, or 由 (財務主管辭任，由總經理代理; 辭任並由會計主管代理):
# a change word does not reach an officer across them.
_BREAKS = re.compile("[，,。；;：:()（）「」【】\\[\\]<>《》]|由")
# Between a change word and the officer after it: another post's change
# (新任董事推選董事長), staying on (委任某某續任總經理), or another matter
# (變更…授權董事長購置不動產), or another company's post (辭任某某股份有限公司
# 之董事長).
_NOT_BEFORE = re.compile("董事|監察人|續任|連任|續聘|留任|授權|股份|有限公司")
# Any subject naming a subsidiary: a literal 代子公司 would keep 代重要子公司
# and the like as the company's own (#1324 question 7456682758).  v2 adds
# the other companies a subject names the same way: 代孫公司, 代日本子行,
# 本公司之母公司 (#1355 question 7483826018).
SUBSIDIARY = ("子公司", "孫公司", "子行", "母公司")
# A subject announcing for another company without saying how it is related
# (富邦金控代越南富邦人壽…公告董事長異動, 代國泰期貨公告總經理異動), its 代 at
# index ``PROXY_WITHIN`` at most (the 1st to 21st character): counted as
# ``PROXY`` (#1355 question 7483965472).  Not 代理, 代表, 代為, 代行, 代總經理, 代董事長
# (acting) or 代工 (本公司代工產品事業群總經理).
PROXY = "代公告"
_PROXY = re.compile("代(?!理|表|為|行|總|董|工)[^，。；：]{2,25}?(?:公告|申報)")
PROXY_WITHIN = 20
# A subject about a share or capital matter: the officer decides it (董事長決議
# 變更…減資基準日, 董事長依股東會授權變更每股配股率), it is no change of
# the officer (#1355 question 7484313892).  Counted, not written.
_CAPITAL = re.compile(
    "基準日|減資|增資|股利|除息|除權|配息|配股|轉換公司債|庫藏股|註銷|股票|發行"
    "|資金貸與|背書|取得|處分|不動產|額度"
)
OWN = "本公司"
AMENDMENT_WORDS = ("補充", "更正", "簡歷")
HINT_WORDS = ("辭任", "辭職", "請辭", "解任", "退休", "新任", "離職", "卸任")

_SPACE = re.compile(r"\s+")
_ROLES_OF: dict[str, tuple[str, ...]] = {
    **{name: (name,) for name in ROLES},
    **{name: () for name in NOT_ROLES},
    **JOINT_ROLES,
}
# Longest first: at one position the longer name wins.
_NAMES = re.compile(
    "|".join(re.escape(name) for name in sorted(_ROLES_OF, key=lambda n: (-len(n), n)))
)
_CHANGES = re.compile("|".join(CHANGE_WORDS))
_HINTS = re.compile("|".join(HINT_WORDS))


@dataclass(frozen=True)
class Subject:
    """What the rules read in one 主旨."""

    roles: tuple[str, ...]
    change_hint: str | None
    amendment: bool
    subsidiary: bool
    capital_matter: bool = False


@dataclass(frozen=True)
class _Mention:
    start: int
    end: int
    roles: tuple[str, ...]


def normalised(title: str | None) -> str:
    return _SPACE.sub("", title or "")


def base_title(title: str) -> str:
    """The subject without the same-day suffixes the collect adds (#204).

    「（發言時間 HH:MM:SS）」 and 「（#N）」: the collect's own rule
    (``pipeline._base_event_title``), so the two never drift apart.
    """

    return _base_event_title(title)


def _mentions(text: str) -> list[_Mention]:
    found = []
    for match in _NAMES.finditer(text):
        roles = _ROLES_OF[match.group()]
        if text.endswith(ACTING, 0, match.start()):
            roles = ()
        found.append(_Mention(match.start(), match.end(), roles))
    return found


def _listed(text: str, left: _Mention, right: _Mention) -> bool:
    """Whether two officers next to each other are one list (財務主管、會計主管)."""

    gap = text[left.end : right.start]
    return (
        len(gap) <= WINDOW
        and _LIST.search(gap) is not None
        and _BREAKS.search(gap) is None
        and _CHANGES.search(gap) is None
    )


def _list_then_change(text: str, end: int) -> bool:
    """Whether a list starts right after an officer and ends in a change word.

    公告本公司代理發言人、公司治理主管、資訊安全專責主管異動: the items
    may be posts outside ``ROLES``; each is at most ``WINDOW`` characters.
    """

    change = _CHANGES.search(text, end)
    if change is None:
        return False
    gap = text[end : change.start()]
    return (
        _LIST.match(gap) is not None
        and _BREAKS.search(gap) is None
        and all(len(item) <= WINDOW for item in _LIST.split(gap))
    )


def other_companies(text: str) -> tuple[str, ...]:
    """The words of ``SUBSIDIARY`` a normalised 主旨 holds, else ``PROXY`` or none."""

    words = tuple(word for word in SUBSIDIARY if word in text)
    if words:
        return words
    found = _PROXY.search(text)
    return (PROXY,) if found is not None and found.start() <= PROXY_WITHIN else ()


def classify(title: str | None) -> Subject | None:
    """The officers a 主旨 names with a change word, or None when it names none.

    An officer counts when a change word starts within ``WINDOW`` characters
    after it (v1), or ends within ``WINDOW_BEFORE`` before it with no
    sentence break, 由, ``_NOT_BEFORE`` or other officer between, and is not
    one officer's own (董事長辭任總經理…: 辭任 is the 董事長's).  Officers
    of one list share
    the change word: the one after the last (財務主管、會計主管及代理發言人異動)
    and the one before the first (變更發言人及代理發言人); a list right after
    an officer may also hold posts outside ``ROLES`` (``_list_then_change``).
    ``roles`` are in the order written, each once.  A 子公司 subject is returned with
    ``subsidiary`` so it can be counted; it is not written.
    """

    text = normalised(title)
    mentions = _mentions(text)
    if not mentions:
        return None
    changes = [(m.start(), m.end()) for m in _CHANGES.finditer(text)]
    ends = {mention.end for mention in mentions}
    after = [
        any(mention.end <= start <= mention.end + WINDOW for start, _ in changes)
        or _list_then_change(text, mention.end)
        for mention in mentions
    ]
    before = []
    for index, mention in enumerate(mentions):
        floor = mentions[index - 1].end if index else 0
        before.append(
            any(
                floor <= end <= mention.start
                and mention.start - end <= WINDOW_BEFORE
                and start not in ends
                and _BREAKS.search(text, end, mention.start) is None
                and _NOT_BEFORE.search(text, end, mention.start) is None
                for start, end in changes
            )
        )
    listed = [
        _listed(text, mentions[index], mentions[index + 1])
        for index in range(len(mentions) - 1)
    ]
    for index in range(len(mentions) - 2, -1, -1):
        after[index] = after[index] or (listed[index] and after[index + 1])
    for index in range(1, len(mentions)):
        before[index] = before[index] or (listed[index - 1] and before[index - 1])
    roles: list[str] = []
    for index, mention in enumerate(mentions):
        if after[index] or before[index]:
            roles.extend(role for role in mention.roles if role not in roles)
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
        subsidiary=bool(other_companies(text)),
        capital_matter=_CAPITAL.search(text) is not None,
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

    details = type_coerce(func.sl_json(Event.details_json), Text)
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
    by_word: dict[str, Counter[str]] = {
        word: Counter() for word in (*SUBSIDIARY, PROXY)
    }
    for event_id, instrument_id, event_date, title, clock in events:
        subject_title = base_title(title or "")
        subject = classify(subject_title)
        if subject is None:
            continue
        if subject.subsidiary:
            text = normalised(subject_title)
            with_own = OWN in text
            counts["subsidiary"] += 1
            if with_own:
                # What the exclusion may cost: 本公司及轉投資子公司… (also counts
                # 代本公司之子公司…; the samples tell them apart).
                counts["subsidiary_with_own"] += 1
            # Each word apart (#1355 decision 7483846628); a subject naming
            # two counts under both.
            for word in other_companies(text):
                by_word[word]["announcements"] += 1
                by_word[word]["with_own"] += with_own
            continue
        if subject.capital_matter:
            counts["capital_matter"] += 1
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
        "subsidiary_by_word": by_word,
        "capital_matter": counts["capital_matter"],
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
    by_word: dict[str, Counter[str]] = {
        word: Counter() for word in (*SUBSIDIARY, PROXY)
    }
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
            "capital_matter",
            "rows",
            "inserted",
            "updated",
            "removed",
            "unchanged",
        ):
            totals[key] += written[key]
        roles.update(written["roles"])
        hints.update(written["change_hints"])
        for word, counted in written["subsidiary_by_word"].items():
            by_word[word].update(counted)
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
        "capital_matter_not_written": totals["capital_matter"],
        "subsidiary_by_word": {
            word: {key: by_word[word][key] for key in ("announcements", "with_own")}
            for word in (*SUBSIDIARY, PROXY)
        },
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
