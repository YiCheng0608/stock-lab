"""The index of research topics already done, failed or refused, and its checks (#1876).

    python3.12 tools/research/topic_index.py build [--refresh] [--check]
    python3.12 tools/research/topic_index.py check TOPIC.json [--input ANSWER.json | --offline]
    python3.12 tools/research/topic_index.py next [--input ANSWER.json]
    python3.12 tools/research/topic_index.py coverage SOURCE
    python3.12 tools/research/topic_index.py screen freeze|results DIRECTORY PAYLOAD.json
    python3.12 tools/research/topic_index.py week [2026-W52]

build    writes topic_index.json from the registration tables, the 狀態紀錄 table and the
         「XX 不登記」 items of docs/spec/evidence.md, the two 評估過 sections of
         docs/DATA_SOURCES.md, topic_github.json (the rows of #1314 and the hours of their
         Issues; --refresh reads GitHub again) and topic_notes.json (what no table states).
         A sentence of the notes that says 分不出來 or 含 0 without its interval fails
         both (#1999). --check writes nothing: exit 1 when the committed index is not what the sources
         give. checks.py repository runs the same comparison.
check    a new topic against the index: 0 new or allowed, 1 a repeat, 3 looks like one and
         a person must read it, 64 too little to judge. Never passes in silence. Online it
         also reads every comment of #1314 (#1970): the coordinator's that has a keyword or a
         paper of the topic makes it 3. An --input file has their pages in "comments"; without
         that, and with --offline, it says that no comment was read.
next     what research-loop does next; prints only, opens and registers nothing.
         0 a row or the places to look, 10 a product Issue goes first, 11 two research Issues
         are open, 12 two rounds in a row without evidence.
week     the Issues of #1314 closed in each ISO week (台北): hours open and the result.

A topic is compared by its mechanism: topic_lexicon.json turns the words of both sides into
concepts. Title, code and parameters are not compared, so a new name or a tuned parameter
lands on the same concepts. hours is from an Issue's opening to its closing, waiting
included; what a source does not state is null.

Only the standard library: the repository job has nothing installed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import subprocess
import sys
import traceback
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
INDEX, GITHUB = "topic_index.json", "topic_github.json"
NOTES, LEXICON = "topic_notes.json", "topic_lexicon.json"
LEDGER = "explore_ledger.json"
EVIDENCE, SOURCES = "docs/spec/evidence.md", "docs/DATA_SOURCES.md"
SEARCHED = (EVIDENCE, SOURCES, "docs/ops/RESEARCH_DB.md")
BUILD = "python3.12 tools/research/topic_index.py build"
LIST_ISSUE = 1314
TAIPEI = timezone(timedelta(hours=8))

NEW, REPEAT, SUSPECT, UNJUDGED = 0, 1, 3, 64
YIELD, FULL, STOP = 10, 11, 12
# Written down before the history was replayed (#1876 回報 8041142992); not tuned after it.
RARE = 10  # a concept in at most this many entries is enough for 疑似 on its own
SHARED = 2  # otherwise this many shared concepts
COMMENTS = 5  # comments of #1314 listed for a topic at most; the rest are counted
RESEARCH_LIMIT = 2  # open research-loop Issues at most (SKILL.md 1.)

HYPOTHESIS, CANDIDATE, DATA, ROW = "假設", "不登記的候選", "資料", "清單的列"
FIELDS = (
    "id kind round mechanism data params issues state segments reopen no_reopen hours "
    "conclusion date papers source"
).split()
ROLES = ("排除", "補席", "排序", "部位", "進出場")
TOPIC_KINDS = (HYPOTHESIS, DATA, "工具", "診斷", "初篩")
SEGMENTS = {"探索段": "exploration", "驗證段": "validation"}
PLACES = (
    "研究 DB 沒有的資料（evidence.md 各輪「研究 DB 沒有的」）",
    "新補進、還沒被登記用過的資料（RESEARCH_DB.md 最近的回補節）",
    "前瞻觀察的對象（forward_watch.py 的 WATCHES）",
    "文獻異象清單對照（#1580、#1581、#1637 的 catalog.csv）",
    "從沒列過的資料（開下一批資料評估）",
    "從績效缺口找外部文獻（先看 SKILL.md 的預算、停搜條件與多久可以再搜）",
)

_LINK = re.compile(r"\[((?:[^\[\]]|\[[^\]]*\])*)\]\([^)\s]*\)")
_CELL = re.compile(r"(?<!\\)\|")
_CODE = r"[A-Z]{1,2}\d{1,2}"
_PAPER = re.compile(r"\b([A-Z][a-zà-ÿ]+)\b[^()\d。；]{0,80}?[ (（]((?:19|20)\d\d)\b")
_DECISION = re.compile(
    r"https://github\.com/YiCheng0608/stock-lab/(?:issues|pull)/\d+#issuecomment-\d+"
)
_REFERENCE = re.compile(
    r"(?:https://github\.com/YiCheng0608/stock-lab/(?:issues|pull)/|#)(\d+)(?:#[\w-]+)?"
)
_CHINESE = "[一二三四五六七八九十]+"
# 「**考慮過、不登記的**」, the list some rounds keep their refused topics in.
_CONSIDERED = re.compile(r"(?:\*\*|#+ )(?:[^*]*考慮過[^*]*不登記|不登記的)")
_DIGITS = {c: i for i, c in enumerate("零一二三四五六七八九")}


class SourceError(Exception):
    """The sources do not say enough to build the index; the message is what to do."""


def plain(text: str) -> str:
    return _LINK.sub(r"\1", text).replace("**", "").replace("~~", "").strip()


def cut(text: str, width: int = 240) -> str:
    text = " ".join(text.split())
    return text if len(text) <= width else text[: width - 1] + "…"


def cells(line: str) -> list[str]:
    return [plain(c) for c in _CELL.split(line)[1:-1]]


def number(chinese: str) -> int:
    tens, _, ones = chinese.rpartition("十")
    if "十" not in chinese:
        return _DIGITS[chinese]
    return (_DIGITS[tens] if tens else 1) * 10 + (_DIGITS[ones] if ones else 0)


def papers(text: str) -> set[str]:
    return {f"{name} {year}" for name, year in _PAPER.findall(text)}


def entry(**known) -> dict:
    return {name: known.get(name) for name in FIELDS} | {
        "issues": sorted(set(known.get("issues") or [])),
        "papers": sorted(set(known.get("papers") or [])),
    }


# --- docs/spec/evidence.md --------------------------------------------------------------


def rounds(text: str) -> list[tuple[int, str, list[str]]]:
    """(round, heading, lines) of every 「### 第N輪：…」 section."""
    found, lines = [], None
    for line in text.splitlines():
        head = re.match(rf"### 第({_CHINESE})輪：(.*)", line)
        if head:
            lines = []
            found.append((number(head[1]), head[2].strip(), lines))
        elif re.match(r"#{1,3} ", line) and not line.startswith("#### "):
            # A comment in a fenced block of an earlier section is no heading of these.
            lines = None
        elif lines is not None:
            lines.append(line)
    return found


def statuses(text: str) -> dict[tuple[str, int], dict]:
    """The 狀態紀錄 table by (code, round); a later line of the same code replaces."""
    found, inside, last = {}, False, ""
    for line in text.splitlines():
        if line.startswith("| 代號 | 輪 | 狀態 |"):
            inside = True
        elif inside and not line.startswith("|"):
            break
        elif inside and not line.startswith("| ---"):
            code, round_, state, date, t, report = cells(line)[:6]
            if report == "同上":
                report = last
            last = report
            if re.fullmatch(_CODE, code) and not code.startswith("H"):
                found[code, int(round_)] = {
                    "state": state,
                    "date": date,
                    "conclusion": f"對母體 t {t}",
                    "issues": [int(n) for n in re.findall(r"#(\d+)", report)],
                }
    return found


def registered(round_: int, lines: list[str]) -> dict[str, dict]:
    """The hypotheses of a round's registration table (the first with 代號 and a
    definition), by code: what is chosen, the data and N／K."""
    found: dict[str, dict] = {}
    head = None
    for line in lines:
        if not line.startswith("|"):
            head = None
            continue
        row = cells(line)
        if row[0] == "代號":
            head = row
        elif head and re.fullmatch(_CODE, row[0]) and row[0] not in found:
            named = dict(zip(head, row))
            if "定義" in named:
                what = f"{row[1]}：{row[2]}"
            elif "理由" in named or "理由（事先寫）" in named or "池" in named:
                what = "：".join(row[1:])
            else:
                continue
            found[row[0]] = {
                "mechanism": what.replace("（見下）", ""),
                "data": named.get("需要的資料") or named.get("讀的函式"),
                "params": named.get("N／K") or named.get("N／持有") or named.get("K"),
            }
    for code, item in found.items():
        same = re.search(rf"同 ({_CODE})$", item["mechanism"])
        if same and same[1] in found:
            item["mechanism"] += f"（{found[same[1]]['mechanism']}）"
    return found


def refused(lines: list[str]) -> list[tuple[str, str, str]]:
    """(code, mechanism, reason) of the refused topics of a round: the 「XX 不登記」 items,
    where XX is a code or one letter, and the list 「考慮過、不登記的」, whose items without
    a code are 「考慮過 N」."""
    found, listed, nth = [], False, 0
    for at, line in enumerate(lines):
        text = plain(line)
        if _CONSIDERED.match(line):
            listed, nth = True, 0
            continue
        if listed and not line.startswith(("- ", "  ")) and (nth or line.strip()):
            listed = False  # a blank line or a new paragraph ends the list
        item = re.match(rf"- ({_CODE}|[A-Z]) 不登記(（.*)", text)
        asked = "提問裡的" in text and "不登記" in text and line.startswith("- ")
        if item:
            pairs = [(item[1], *_bracket(item[2]))]
        elif listed and line.startswith("- "):
            nth += 1
            if re.match(r"- 第 [\d、]+ 個：", text):
                continue  # 「第 4、5 個：寫不出…不湊數」 is no topic
            coded = re.match(rf"- ({_CODE})(（.*)", text)
            if coded:
                pairs = [(coded[1], *_bracket(coded[2]))]
            else:
                pairs = [(f"考慮過 {nth}", *_colon(text[2:]))]
        elif asked:
            tail = text.split("不登記", 1)
            pairs = [
                (code, what, tail[1])
                for code, what in re.findall(rf"({_CODE})（([^（）]*)）", tail[0])
            ]
        else:
            continue
        below = []
        for more in lines[at + 1 :]:
            if not more.startswith("  "):
                break
            below.append(plain(more).lstrip("- "))
        for code, what, reason in pairs:
            reason = " ".join([reason.lstrip("：:。 "), *below])
            found.append((code, what, reason))
    return found


def unread(lines: list[str]) -> list[str]:
    """The lines of a round that refuse a topic in a form refused() does not read."""
    found = []
    for at, line in enumerate(lines):
        if _CONSIDERED.match(line):
            below = next((x for x in lines[at + 1 :] if x.strip()), "")
            if not below.startswith("- "):
                found.append(line)
        elif re.match(
            r"- (?:\*\*)?[^*（：，。]{1,30}不登記(?:\*\*|（|：|$)", line
        ) or re.match(
            rf"(?:- )?{_CODE}[^（：，。]{{0,12}}不登記(?!的|理由)", plain(line)
        ):
            if not refused([line]):
                found.append(line)
    return found


def _colon(text: str) -> tuple[str, str]:
    """「what（a：b）：why」 as ("what（a：b）", "why")."""
    depth = 0
    for at, char in enumerate(text):
        depth += (char == "（") - (char == "）")
        if char == "：" and depth == 0:
            return text[:at], text[at + 1 :]
    return text, ""


def _bracket(text: str) -> tuple[str, str]:
    """「（a（b）c）rest」 as ("a（b）c", "rest")."""
    depth = 0
    for at, char in enumerate(text):
        depth += (char == "（") - (char == "）")
        if depth == 0:
            return text[1:at], text[at + 1 :]
    return text[1:], ""


def cited_by(lines: list[str], codes: list[str]) -> dict[str, set[str]]:
    """The papers a round cites for each hypothesis it registers. A line is about the codes
    it names, else those of the line it is under, else all of the round's. What the round
    refused, or lists as considered before, is not about them."""
    found: dict[str, set[str]] = {code: set() for code in codes}
    above: list[tuple[int, set[str]]] = []
    heading: set[str] = set()
    skip = None
    listed = False
    for line in lines:
        text = plain(line)
        if not text:
            listed = False
            continue
        depth = len(line) - len(line.lstrip())
        bullet = line.lstrip().startswith("- ")
        named = {c for c in codes if re.search(rf"\b{c}\b", text)}
        if depth == 0 and not bullet:
            above, skip, listed = [], None, bool(_CONSIDERED.match(line))
            if not line.startswith("|"):
                heading = named
        if listed or (skip is not None and depth > skip):
            continue
        skip = None
        if bullet:
            above = [a for a in above if a[0] < depth]
            if _NOT_OURS.search(text.lstrip("- ")[:60]):
                skip = depth
                continue
        under = next((names for _, names in reversed(above) if names), None)
        for code in named or under or heading or codes:
            found[code] |= papers(text)
        if bullet:
            above.append((depth, named))
    return found


_NOT_OURS = re.compile(
    rf"^(?:{_CODE}|[A-Z]) 不登記|提問裡的|(?:前幾輪|提問時|另外).*(?:考慮過|沒排|沒列)"
)


def round_issue(body: str) -> list[int]:
    """The Issue the round was asked and decided in: its candidate list, or else the PR
    that registered it."""
    for lead in ("候選清單：", "加入本段的 PR（"):
        named = re.search(rf"{lead}#(\d+)", plain(body))
        if named and int(named[1]) != 1:  # #1 holds the decisions, not a round
            return [int(named[1])]
    return []


def evidence_entries(text: str) -> list[dict]:
    states, found = statuses(text), []
    for round_, heading, lines in rounds(text):
        body = "\n".join(lines)
        where = f"{EVIDENCE} 第 {round_} 輪"
        known, asked = registered(round_, lines), round_issue(body)
        cited = cited_by(lines, list(known))
        for code, item in known.items():
            stop = re.search(rf"\*\*{code} 沒過就到此為止\*\*：([^\n]*)", body)
            state = dict(states.get((code, round_), {"state": "已登記，還沒有結果"}))
            state["issues"] = [*state.get("issues", []), *asked]
            found.append(
                entry(
                    id=code,
                    kind=HYPOTHESIS,
                    round=round_,
                    **item,
                    **state,
                    no_reopen=stop and cut(f"沒過就到此為止：{plain(stop[1])}"),
                    papers=cited[code],
                    source=where,
                )
            )
        for code, what, reason in refused(lines):
            if not re.fullmatch(_CODE, code):
                code = f"第 {round_} 輪{'' if code.startswith('考') else ' '}{code}"
            elif code in known:
                code = f"{code}（第 {round_} 輪提問）"
            found.append(
                entry(
                    id=code,
                    kind=CANDIDATE,
                    round=round_,
                    mechanism=what,
                    state="不登記",
                    issues=asked,
                    conclusion=cut(reason),
                    papers=papers(f"{what} ; {reason}"),
                    source=where,
                )
            )
    return found


# --- docs/DATA_SOURCES.md ---------------------------------------------------------------


def data_entries(text: str) -> list[dict]:
    found, state, issue, head = [], None, None, None
    for line in text.splitlines():
        if line.startswith("### "):
            state = {
                "### 評估過暫不收的來源": "評估過，暫不收",
                "### 評估過沒有免費來源的資料": "評估過，沒有免費來源",
            }.get(line.strip())
            issue = head = None
            continue
        if state is None:
            if found and line.startswith("## "):
                break
            continue
        lead = re.match(r"\[#(\d+)\]", line)
        if lead:
            issue, head = int(lead[1]), None
        name = why = None
        if not line.startswith("|"):
            head = None  # the next table has its own header
        if line.startswith("| ") and issue:
            row = cells(line)
            if head is None:
                head = row
            elif row[0].startswith("---") or not re.match("為什麼.*不收", head[-1]):
                continue  # a table of something else, such as the hours data arrive
            else:
                name, why = row[0], row[-1]
        elif line.startswith("- **") and issue and "沒有免費" in state:
            bold = re.match(r"- \*\*(.*?)\*\*(.*)", line)
            name, why = plain(bold[1]), plain(bold[2]).lstrip("：:")
        if name:
            found.append(
                entry(
                    id=f"資料 #{issue}：{name}",
                    kind=DATA,
                    mechanism=name,
                    data=name,
                    issues=[issue],
                    state=state,
                    conclusion=cut(why),
                    papers=papers(line),
                    source=f"{SOURCES}「{state}」",
                )
            )
    return found


# --- #1314 ------------------------------------------------------------------------------


def list_rows(body: str) -> list[dict]:
    """The candidate table of #1314."""
    found = []
    for line in body.splitlines():
        numbered = re.match(r"\s*\|\s*(\d+)\s*\|", line)
        if not numbered:
            continue
        row = cells(line.strip())
        if len(row) != 5:
            raise SourceError(
                f"#{LIST_ISSUE} 第 {numbered[1]} 項有 {len(row)} 欄，要 5 欄"
                "（欄內的 | 要寫成 \\|）"
            )
        no, item, type_, basis, state = row
        lead = re.split(r"[：（]", state, maxsplit=1)
        found.append(
            {
                "row": int(no),
                "item": item,
                "type": type_,
                "basis": cut(basis),
                "state": re.match(r"完成|進行中|候選|不做|等|\S*", state)[0],
                "issues": [int(n) for n in re.findall(r"#(\d+)", lead[0])],
                "conclusion": cut(lead[1], 400) if len(lead) > 1 else None,
            }
        )
    if not found:
        raise SourceError(f"#{LIST_ISSUE} 的本文讀不到候選表")
    return found


def hours(times: dict | None) -> float | None:
    if not times or not times.get("closed"):
        return None
    start, end = (
        datetime.fromisoformat(times[k].replace("Z", "+00:00"))
        for k in ("created", "closed")
    )
    return round((end - start).total_seconds() / 3600, 1)


def row_entries(snapshot: dict) -> list[dict]:
    found = []
    for row in snapshot["rows"]:
        times = [snapshot["issues"].get(str(n)) for n in row["issues"]]
        spent = [h for h in map(hours, times) if h is not None]
        closed = [t["closed"] for t in times if t and t.get("closed")]
        found.append(
            entry(
                id=f"#{LIST_ISSUE} 第 {row['row']} 項",
                kind=ROW,
                mechanism=row["item"],
                data=row["type"],
                issues=row["issues"],
                state=row["state"],
                hours=round(sum(spent), 1) if spent else None,
                conclusion=row["conclusion"],
                papers=papers(
                    " ; ".join([row["item"], row["basis"], row["conclusion"] or ""])
                ),
                date=_taipei(max(closed)).date().isoformat() if closed else None,
                source=f"#{LIST_ISSUE} 第 {row['row']} 項",
            )
        )
    return found


def _taipei(stamp: str) -> datetime:
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(TAIPEI)


# --- the index --------------------------------------------------------------------------


def load(name: str, root: Path = ROOT):
    return json.loads((root / "tools/research" / name).read_text(encoding="utf-8"))


def build(root: Path = ROOT) -> list[dict]:
    """The index the sources give; SourceError when one of them says too little."""
    evidence = (root / EVIDENCE).read_text(encoding="utf-8")
    sources = (root / SOURCES).read_text(encoding="utf-8")
    segments = ledger(load(LEDGER, root))
    notes, snapshot, lexicon = (
        load(NOTES, root),
        load(GITHUB, root),
        load(LEXICON, root),
    )
    found = evidence_entries(evidence)
    states = statuses(evidence)
    for note in notes["entries"]:
        known = {**states.get((note["id"], note.get("round")), {}), **note}
        known["papers"] = papers(note["mechanism"])
        found.append(entry(**known))
    found += data_entries(sources)
    for item in found:
        item["mechanism"] = notes["mechanism"].get(item["id"], item["mechanism"])
        item["papers"] = sorted({*item["papers"], *papers(item["mechanism"])})
    _follow(found, lexicon)
    rows = row_entries(snapshot)
    problems = []
    for item in found:
        if item["kind"] == HYPOTHESIS:
            item["segments"] = segments.get((item["id"], item["round"]))
        if item["kind"] in (HYPOTHESIS, CANDIDATE):
            if item["kind"] == HYPOTHESIS:
                # Its other Issues: the rows of #1314 about it, not those that compare
                # themselves with it (「登記時寫明和 M1 的相關」).
                about = re.compile(
                    rf"輪(?:只?登記)? ?{item['id']}\b|(?<!不)登記 ?{item['id']}\b"
                )
                more = [
                    n
                    for r in rows
                    if about.search(f"{r['mechanism']} {r['conclusion']}")
                    for n in r["issues"]
                ]
                item["issues"] = sorted({*item["issues"], *more})
            spent = [
                h
                for n in item["issues"]
                if (h := hours(snapshot["issues"].get(str(n)))) is not None
            ]
            item["hours"] = round(sum(spent), 1) if spent else None
            closed = [
                t["closed"]
                for n in item["issues"]
                if (t := snapshot["issues"].get(str(n))) and t["closed"]
            ]
            if item["date"] is None and closed:
                item["date"] = _taipei(max(closed)).date().isoformat()
            if not concepts(item["mechanism"], lexicon):
                problems.append(
                    f"{item['id']}（第 {item['round']} 輪）讀不出機制，永遠比不到："
                    f"在 {LEXICON} 補同義詞（{cut(item['mechanism'], 60)}）"
                )
    found += rows
    ids = [item["id"] for item in found]
    problems += [
        f"{i} 重複：同一個代號讀到兩次。只是再提一次的，不要寫成行首的「{i}（…）」，"
        f"改成「同 {i}：…」；是新題就換沒用過的代號"
        for i in sorted({i for i in ids if ids.count(i) > 1})
    ]
    by_id = {item["id"]: item for item in found}
    for id_, reopen in notes["reopen"].items():
        if id_ not in by_id:
            problems.append(f"{NOTES} 的重開條件指到不存在的 {id_}")
            continue
        by_id[id_]["reopen"] = reopen["conditions"]
        by_id[id_]["no_reopen"] = reopen.get("no_reopen") or by_id[id_]["no_reopen"]
    problems += _missing(evidence, sources, found, states)
    problems += _without_interval(notes)
    if problems:
        raise SourceError("\n".join(problems))
    return found


def _follow(found: list[dict], lexicon: dict) -> None:
    """A refused topic that says its mechanism by another one's: 「同 BG2，只取…」 names it;
    「B 不登記（分母用市值）」 and 「不設門檻」 are variants of what their round is about. Add
    that one's words."""
    said = {e["id"]: e["mechanism"] for e in found if e["kind"] != DATA}
    for e in found:
        if e["kind"] != CANDIDATE:
            continue
        lettered = re.fullmatch(r"第 \d+ 輪 [A-Z]", e["id"])
        if concepts(e["mechanism"], lexicon) and not lettered:
            continue
        own = [
            o["id"]
            for o in found
            if o["round"] == e["round"]
            and (o["kind"] == HYPOTHESIS or re.fullmatch(r"第 \d+ 輪（.*）", o["id"]))
        ]
        of_round = own if len(own) == 1 else []
        named = re.findall(_CODE, e["mechanism"])
        if e["id"].startswith("第"):
            named += of_round + re.findall(_CODE, e["conclusion"] or "")
        elif not named:
            named = of_round
        if lettered:
            named = of_round + named
        for code in named:
            if code != e["id"] and concepts(said.get(code), lexicon):
                e["mechanism"] += f"（{code}：{cut(said[code], 120)}）"
                break


def _missing(evidence: str, sources: str, found: list[dict], states: dict) -> list[str]:
    """What the documents have and the index does not."""
    problems = []
    have = {(i["id"], i["round"]) for i in found if i["kind"] == HYPOTHESIS}
    problems += [
        f"狀態紀錄的 {code}（第 {r} 輪）沒有登記表可讀：補進 {NOTES}"
        for code, r in states
        if (code, r) not in have
    ]
    covered = {i["round"] for i in found}
    written = {i["round"] for i in found if i["reopen"]}
    for round_, _, lines in rounds(evidence):
        if round_ not in covered:
            problems.append(
                f"第 {round_} 輪沒有一筆讀得出來：把沒有登記的題目補進 {NOTES}"
            )
        problems += [
            f"第 {round_} 輪有讀不出來的不登記，refused() 要補讀：{cut(x, 60)}"
            for x in unread(lines)
        ]
        if any("**重開的條件**" in x for x in lines) and round_ not in written:
            problems.append(f"第 {round_} 輪寫了重開的條件，{NOTES} 沒有")
    for item in data_entries(sources):
        here = next(i for i in found if i["id"] == item["id"])
        line = next((x for x in sources.splitlines() if f"| {item['data']} |" in x), "")
        if "**重開條件**" in line and not here["reopen"]:
            problems.append(f"{item['id']} 寫了重開條件，{NOTES} 沒有")
    return problems


# 「−0.087～+0.038」; a range of dates (2026-11-24～2026-12-17) is none.
_INTERVAL = re.compile(r"(?<![\d.,+\-−])[+\-−]?\d[\d,]*(?:\.\d+)?%?～[+\-−]?\d")


def _texts(value) -> list[str]:
    """Every string in a value of topic_notes.json."""
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [text for v in value for text in _texts(v)]
    return [value] if isinstance(value, str) else []


def _without_interval(notes: dict) -> list[str]:
    """The sentences that say 「分不出來」 or 「含 0」 and give no interval (#1999)."""
    said = [(note["id"], note) for note in notes["entries"]]
    said += [*notes["mechanism"].items(), *notes["reopen"].items()]
    return [
        f"{NOTES} 的 {id_} 寫了「含 0」或「分不出來」，同一句沒有附區間（a～b）："
        f"「{sentence.strip()}」。照 {EVIDENCE} 研究規則第 8 條補上已公布的區間"
        for id_, note in said
        for text in _texts(note)
        for sentence in re.split("[。；]", text)
        if re.search("含 0|分不出來", sentence) and not _INTERVAL.search(sentence)
    ]


def ledger(doc: dict) -> dict[tuple[str, int], dict[str, str]]:
    """The verdict of each segment run, by hypothesis and round (explore_ledger.json)."""
    found: dict = {}
    for run in doc["entries"]:
        verdict = run.get("verdict") or run["status"]
        found.setdefault((run["hypothesis"], run["round"]), {})[run["segment"]] = (
            verdict
        )
    return found


def dump(entries: list[dict]) -> str:
    """One entry a line, so two branches that add different topics merge."""
    lines = ",\n".join(json.dumps(e, ensure_ascii=False) for e in entries)
    return f"[\n{lines}\n]\n"


def index_errors(root: Path = ROOT) -> list[str]:
    """For checks.py repository: why the committed index is stale, or []."""
    try:
        wanted = build(root)
    except SourceError as error:
        return [f"研究題目索引：{line}" for line in str(error).splitlines()]
    have = {e["id"]: e for e in load(INDEX, root)}
    want = {e["id"]: e for e in wanted}
    if (root / "tools/research" / INDEX).read_text(encoding="utf-8") == dump(wanted):
        return []
    changed = [i for i in want if have.get(i) != want[i]] + [
        i for i in have if i not in want
    ]
    names = "、".join(changed[:8]) or "順序或格式"
    return [f"研究題目索引過期（{len(changed)} 筆：{names}）。請跑 {BUILD} 後 commit"]


# --- check ------------------------------------------------------------------------------


@lru_cache(maxsize=None)
def _word(term: str) -> re.Pattern:
    """An ASCII term matches from the start of a word to its end, a plural or a `_`, so
    `pb` is not in `pbx`; a term that ends in `_` or `` ` `` is a prefix or a column."""
    end = r"(?:s|(?=_)|(?![a-z0-9]))" if re.search(r"[a-z0-9]$", term) else ""
    return re.compile(rf"(?<![a-z0-9]){re.escape(term)}{end}")


def _has(low: str, term: str) -> bool:
    term = term.lower()
    if term not in low:
        return False
    return not re.match(r"[a-z0-9]", term) or bool(_word(term).search(low))


def concepts(text: str | None, lexicon: dict) -> frozenset[str]:
    low = (text or "").lower()
    return frozenset(
        name for name, terms in lexicon.items() if any(_has(low, x) for x in terms)
    )


def comparable(kind: str, entries: list[dict], row: int | None = None) -> list[dict]:
    """The entries a topic of this kind can repeat. A row of #1314 whose Issues another
    entry already has says the same thing twice and is left out, but for a tool: there the
    row is the earlier tool."""
    told = {n for e in entries if e["kind"] != ROW for n in e["issues"]}
    tool = kind not in (HYPOTHESIS, DATA)
    kept = []
    for e in entries:
        if e["kind"] == ROW:
            if e["id"] == f"#{LIST_ISSUE} 第 {row} 項" or (
                kind != "初篩"
                and not (kind == HYPOTHESIS and e["data"] == "初篩")
                and _row_kind(e) != ("工具" if tool else kind)
            ):
                continue
            if (
                not tool
                and e["data"] != "初篩"
                and e["issues"]
                and set(e["issues"]) <= told
            ):
                continue
        elif kind == DATA and e["kind"] != DATA:
            continue
        kept.append(e)
    return kept


def _row_kind(e: dict) -> str:
    type_ = e["data"] or ""
    if type_.startswith("資料"):
        return DATA
    return HYPOTHESIS if type_ == "新一輪" else "工具"


def matches(topic: dict, entries: list[dict], lexicon: dict) -> list[dict]:
    """The entries the topic repeats or may repeat, the closest first."""
    data_topic = topic["kind"] == DATA
    tool = topic["kind"] not in (HYPOTHESIS, DATA)
    main = f"{topic['mechanism']} {topic['data']}" if data_topic else topic["mechanism"]
    core = concepts(main, lexicon)
    wide = core | concepts(" ".join(topic["keywords"]), lexicon)
    cited = papers(" ; ".join(topic.get("literature") or []))
    has = {id(e): concepts(e["mechanism"], lexicon) for e in entries}
    spread = {c: sum(c in s for s in has.values()) for c in wide}
    found = []
    for e in entries:
        same = wide & has[id(e)]
        rare = {c for c in same if spread[c] <= RARE}
        paper = cited & set(e["papers"])
        original = re.sub(r"^【[^】]+】", "", e["mechanism"]).strip()
        if (core and core <= has[id(e)]) or (
            topic.get("role") and main.strip() == original
        ):
            # A tool or a diagnosis registers nothing: at most 疑似 with a hypothesis.
            verdict = REPEAT if e["kind"] == ROW or not tool else SUSPECT
            if topic.get("role"):
                # Rows encode the role in the item, preserved by build and live refresh.
                prior = next(
                    (r for r in ROLES if e["mechanism"].startswith(f"【{r}】")), None
                )
                if prior is None:
                    if (e["kind"], e["id"]) in {
                        (HYPOTHESIS, "S3"),
                        (HYPOTHESIS, "C4"),
                        (CANDIDATE, "CP1～CP4"),
                    }:
                        prior = "進出場"
                    elif e["kind"] == HYPOTHESIS:
                        prior = "排序"
                if e["kind"] == ROW and (
                    not prior or e["data"] in ("工具", "資料", "資料回補", "資料評估")
                ):
                    verdict = SUSPECT
                elif prior:
                    verdict = REPEAT if prior == topic["role"] else SUSPECT
        elif rare or len(same) >= SHARED or paper:
            verdict = SUSPECT
        else:
            continue
        found.append(
            {
                "entry": e,
                "verdict": verdict,
                "same": sorted(same),
                "paper": sorted(paper),
                # The closest first: the most shared, then the least else in it.
                "rank": (
                    verdict != REPEAT,
                    -len(same) - 2 * bool(paper),
                    len(has[id(e)] - wide),
                    -len(rare),
                ),
            }
        )
    return sorted(found, key=lambda m: m["rank"])


def continued(claim: dict, topic: dict, entries: list[dict], lexicon: dict):
    """(allowed, why) of a topic that is the next segment of a registered hypothesis."""
    id_, segment = claim.get("id"), claim.get("segment")
    e = next((e for e in entries if e["id"] == id_ and e["kind"] == HYPOTHESIS), None)
    if e is None:
        return False, f"{id_} 不是登記過的假設，沒有下一段"
    core = concepts(topic["mechanism"], lexicon)
    if not core:
        return False, f"讀不出新題的機制，不能確定是 {id_} 的下一段"
    if not core <= concepts(e["mechanism"], lexicon):
        return False, f"機制和 {id_} 的登記不一樣，不是它的下一段"
    ran = e["segments"] or {}
    first = ran.get("exploration")
    if segment == "探索段":
        ok = not ran and "還沒有結果" in e["state"]
        now = "登記了、探索段還沒跑"
    else:
        ok = first == "探索通過" and "validation" not in ran
        now = "探索段通過、驗證段還沒跑"
    if ok:
        return True, f"{id_} {now}，這是它的{segment}（{e['source']}）"
    done = "、".join(f"{n} {ran[k]}" for n, k in SEGMENTS.items() if k in ran)
    return (
        False,
        f"{id_} 是「{e['state']}」（{done or '沒有跑過的紀錄'}），不能再跑{segment}",
    )


def decided(topic: dict) -> str | None:
    """The link of the coordinator's 決定 that lets a repeat with no condition through."""
    link = topic.get("decision")
    return link if isinstance(link, str) and _DECISION.fullmatch(link) else None


def reopened(claim: dict, e: dict) -> tuple[bool, str]:
    """(allowed, why) of a claim that a condition of the entry holds now."""
    if not e["reopen"]:
        return (
            False,
            "索引沒有記重開條件，請看原單；要開，附統籌 `決定：` 的留言連結（decision）",
        )
    wanted = next((c for c in e["reopen"] if c["n"] == claim.get("n")), None)
    if wanted is None:
        return False, f"沒有第 {claim.get('n')} 項重開條件"
    text = f"第 {wanted['n']} 項「{wanted['text']}」"
    for name, least in (wanted.get("at_least") or {}).items():
        value = (claim.get("measured") or {}).get(name)
        if not _finite(value):
            return False, f"{text}：沒有給 {name} 的數字，要 ≥ {least}"
        if value < least:
            return False, f"{text}：{name} 要 ≥ {least}，你給 {value}"
    proof = claim.get("evidence") or ""
    ref = _REFERENCE.fullmatch(proof.strip())
    if not ref:
        return False, f"{text}：沒有附憑據（本 repo 的 Issue、PR 或留言連結，只寫一個）"
    if int(ref[1]) in e["issues"]:
        return False, f"{text}：#{ref[1]} 是原單自己，不是新的憑據"
    for old in wanted.get("checked") or []:
        if int(ref[1]) in old["evidence"]:
            return False, f"{text}：這個憑據 #{old['by']} 檢查過，{old['result']}"
    given = "、".join(f"{k}＝{v}" for k, v in (claim.get("measured") or {}).items())
    return True, f"{text}，憑 {proof}" + (f"（{given}）" if given else "")


def _finite(value) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )


def mentions(keywords: list[str], root: Path = ROOT) -> list[str]:
    """Where the documents already use one of the keywords, at most 3 lines each."""
    found = []
    for name in SEARCHED:
        lines = (root / name).read_text(encoding="utf-8").splitlines()
        for word in keywords:
            hits = [n for n, x in enumerate(lines, 1) if word.lower() in x.lower()]
            if hits:
                shown = "、".join(f"{name}:{n}" for n in hits[:3])
                found.append(f"「{word}」{len(hits)} 處：{shown}")
    return found


def remarks(topic: dict, comments: list[dict]) -> list[dict]:
    """The coordinator's comments of #1314 with a keyword or a paper of the topic, those
    with the most of them first, then the newest. Literal: the same words may be about
    another mechanism, so a comment is only ever 疑似."""
    # A line can have other names before the author, so papers() of the line is not enough.
    cited = {
        paper: re.compile(
            r"\b{}\b[^()\d。；]{{0,80}}?[ (（]{}\b".format(*paper.split())
        )
        for paper in papers(" ; ".join(topic.get("literature") or []))
    }
    words = list(dict.fromkeys(topic["keywords"]))
    found = []
    for comment in comments:
        best, every = ([], ""), set()
        for line in map(plain, comment["body"].splitlines()):
            has = [w for w in words if _has(line.lower(), w)]
            has += [paper for paper, form in cited.items() if form.search(line)]
            every.update(has)
            if len(has) > len(best[0]):
                best = (has, line)
        if every:
            found.append(
                {
                    "id": comment["id"],
                    "date": comment["date"],
                    "same": [w for w in [*words, *cited] if w in every],
                    "line": _around(best[1], best[0][0]),
                }
            )
    found.sort(key=lambda m: int(m["id"]), reverse=True)
    return sorted(found, key=lambda m: -len(m["same"]))


def _around(line: str, word: str, width: int = 160) -> str:
    """The part of a long line the word (of a paper, its author) is in."""
    line = " ".join(line.split())
    at = line.lower().find(word.lower())
    if at < 0:
        at = max(line.find(word.split()[0]), 0)
    start = max(at - width // 3, 0) if len(line) > width else 0
    return ("…" if start else "") + cut(line[start:], width)


def _remarked(found: list[dict], different: dict[str, str]) -> tuple[int, list[str]]:
    """How many comments still need a person, and the lines about all of them."""
    left = [m for m in found if m["id"] not in different]
    lines = [
        f"留言 {m['id']} 已說明不同：{different[m['id']]}"
        for m in found
        if m["id"] in different
    ]
    for m in left[:COMMENTS]:
        lines += [
            f"疑似：#{LIST_ISSUE} 留言 {m['id']}（{m['date']}）提過 {'、'.join(m['same'])}",
            f"  {m['line']}",
        ]
    if left:
        lines.append(
            f'  看過不同就在 not_same 寫留言 id，例如 {{"id": "{left[0]["id"]}", …}}'
        )
    if len(left) > COMMENTS:
        count: dict[str, int] = {}
        for m in left:
            for word in m["same"]:
                count[word] = count.get(word, 0) + 1
        each = "、".join(f"{w} {n} 則" for w, n in count.items())
        lines.append(
            f"  另有 {len(left) - COMMENTS} 則沒列，也算疑似（{each}）："
            "說明完上面的再跑會列出來"
        )
    return len(left), lines


def _text(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _words(value) -> bool:
    return isinstance(value, list) and all(_text(x) for x in value)


def _whole(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _items(value, **fields) -> bool:
    return isinstance(value, list) and all(_item(x, **fields) for x in value)


def _item(value, **fields) -> bool:
    """An object with these fields and no other; evidence and measured may be absent."""
    return (
        isinstance(value, dict)
        and set(value) <= set(fields)
        and all(
            good(value[k]) if k in value else k in ("evidence", "measured")
            for k, good in fields.items()
        )
    )


_NEEDED = {
    "title": (_text, "字串"),
    "kind": (lambda v: v in TOPIC_KINDS, f"「{'」「'.join(TOPIC_KINDS)}」其中一個"),
    "mechanism": (_text, "字串"),
    "data": (_text, "字串"),
    "keywords": (
        lambda v: _words(v) and len({w for w in v if len(w) > 1}) >= 2,
        "字串的清單，至少 2 個（中文、英文或文獻的名稱），每個至少 2 個字",
    ),
}
_OPTIONAL = {
    "role": (lambda r: r in ROLES, "、".join(ROLES)),
    "params": (lambda v: isinstance(v, str), "字串"),
    "literature": (
        lambda v: _words(v) and all(map(papers, v)),
        '字串的清單，每筆讀得出作者與年，例如 ["Huang (2015)"]；中文文獻放 keywords',
    ),
    "row": (_whole, "整數"),
    "continues": (
        lambda v: _item(v, id=_text, segment=lambda x: _text(x) and x in SEGMENTS),
        '{"id", "segment"}，segment 是「探索段」或「驗證段」',
    ),
    "reopen": (
        lambda v: _items(
            v,
            id=_text,
            n=_whole,
            evidence=lambda x: isinstance(x, str),
            measured=lambda x: isinstance(x, dict),
        ),
        '[{"id", "n", "evidence", "measured"}]，n 是整數',
    ),
    "not_same": (
        lambda v: _items(v, id=_text, why=lambda x: isinstance(x, str)),
        '[{"id", "why"}]',
    ),
    "decision": (lambda v: isinstance(v, str), "字串"),
}


def unjudged(topic) -> list[str]:
    """What keeps a topic from being judged: a field missing, of the wrong type, or with a
    name nobody reads (a misspelt one would be ignored in silence)."""
    if not isinstance(topic, dict):
        return ["不是 JSON 物件"]
    if topic.get("kind") == "初篩" and topic.get("role") not in ROLES:
        return ["初篩要有角色"]
    wrong = [f"缺 {name}" for name in _NEEDED if name not in topic]
    for name, value in topic.items():
        good, what = (_NEEDED | _OPTIONAL).get(name, (None, ""))
        if good is None:
            wrong.append(f"沒有 {name} 這一欄")
        elif value is None and name in _OPTIONAL:
            continue
        elif not good(value):
            wrong.append(f"{name} 要是{what}")
    return wrong


def judge(
    topic, entries: list[dict], lexicon: dict, found_in, comments: list[dict] = ()
) -> tuple[int, list[str]]:
    """The exit code and the lines; found_in(keywords) gives the documents' mentions,
    comments are the coordinator's on #1314 (coordinators)."""
    missing = unjudged(topic)
    if missing:
        return UNJUDGED, ["判不了：" + "；".join(missing)]
    claims = {c["id"]: c for c in topic.get("reopen") or []}
    # The originals the topic names itself: it says it is the same, so each is 重複 whatever
    # words its mechanism uses, and only a claim that holds or a 決定 lets it through.
    named = set(claims)
    if topic.get("continues"):
        named.add(topic["continues"]["id"])
    unknown = sorted(named - {e["id"] for e in entries})
    if unknown:
        return UNJUDGED, [f"判不了：索引沒有 {'、'.join(unknown)}，id 照索引的寫"]
    if topic.get("continues"):
        ok, why = continued(topic["continues"], topic, entries, lexicon)
        if ok:
            return NEW, [f"結果：放行，同一個假設的下一段：{why}"]
        lines = [f"不是可以接著跑的下一段：{why}"]
    else:
        lines = []
    decision = decided(topic)
    if topic.get("decision") and not decision:
        lines.append("decision 不是本 repo 的留言連結（…#issuecomment-<id>），不採")
    different = {
        d["id"]: d["why"]
        for d in topic.get("not_same") or []
        if d.get("why", "").strip()
    }
    found = matches(
        topic, comparable(topic["kind"], entries, topic.get("row")), lexicon
    )
    met = {m["entry"]["id"]: m for m in found}
    said = [
        {**met.get(e["id"], {"entry": e, "same": [], "paper": []}), "verdict": REPEAT}
        for e in entries
        if e["id"] in named
    ]
    found = said + [m for m in found if m["entry"]["id"] not in named]
    code, left = NEW, {REPEAT: 0, SUSPECT: 0}
    for m in found:
        e = m["entry"]
        ok = False
        why = None
        if m["verdict"] == REPEAT and not e["reopen"] and decision:
            ok, why = True, f"放行：索引沒有記重開條件，統籌決定 {decision}"
        elif e["id"] in claims:
            ok, why = reopened(claims[e["id"]], e)
            why = ("放行：符合重開條件，" if ok else "不放行：") + why
        elif m["verdict"] == SUSPECT and e["id"] in different:
            ok, why = True, f"已說明不同：{different[e['id']]}"
        if not ok:
            left[m["verdict"]] += 1
        label = "重複" if m["verdict"] == REPEAT else "疑似"
        lines += _describe(label, m, why)
    core = concepts(topic["mechanism"], lexicon)
    hits = found_in(topic["keywords"])
    if hits and "文件" not in different:
        left[SUSPECT] += 1
        lines.append("疑似：文件提過 keywords（看過不同就在 not_same 寫 id「文件」）")
        lines += [f"  {h}" for h in hits]
    elif hits:
        lines.append(f"文件提過 keywords，已說明不同：{different['文件']}")
    remarked = remarks(topic, comments)
    unread_yet, more = _remarked(remarked, different)
    left[SUSPECT] += unread_yet
    lines += more
    if left[REPEAT]:
        code = REPEAT
        end = f"結果：重複 {left[REPEAT]} 筆、疑似 {left[SUSPECT]} 筆，不開單"
        end += "。名稱、代號與參數不列入比較，改名或調參仍是同一題"
    elif left[SUSPECT]:
        code = SUSPECT
        end = (
            f"結果：疑似 {left[SUSPECT]} 筆，請人看原單或留言；不同的逐筆寫進 not_same"
        )
    elif found or hits or remarked:
        end = "結果：放行，憑上面寫的重開條件或不同之處，請統籌核對"
    else:
        end = "結果：新題，索引沒有相同的機制"
        end += "" if core else "（同義詞表也沒有，開單時補一個）"
    return code, [*lines, end]


def _describe(label: str, m: dict, why: str | None) -> list[str]:
    e = m["entry"]
    issues = "、".join(f"#{n}" for n in e["issues"]) or "（沒有單號）"
    basis = [f"相同：{'、'.join(m['same'])}"] if m["same"] else []
    basis += [f"同一篇文獻：{'、'.join(m['paper'])}"] if m["paper"] else []
    basis = basis or ["新題自己指名"]
    lines = [
        f"{label}：{e['id']}［{e['state']}］{cut(e['mechanism'], 70)}",
        f"  原單 {issues}；{e['source']}；{'；'.join(basis)}",
    ]
    if m["verdict"] == REPEAT or e["reopen"]:
        for c in e["reopen"] or []:
            lines.append(f"  重開條件 {c['n']}：{c['text']}")
        if not e["reopen"]:
            lines.append("  重開條件：索引沒有記，請看原單")
        if e["no_reopen"]:
            lines.append(f"  不重開：{e['no_reopen']}")
    return lines + ([f"  {why}"] if why else [])


# --- GitHub -----------------------------------------------------------------------------


def query() -> str:
    """One call reads what next and check need: #1314, the open research Issues, the open
    numbers and the 待辦 of the board (the fields slots.dependencies reads)."""
    return (
        "query($owner:String!,$name:String!,$project:Int!){"
        "repository(owner:$owner,name:$name){"
        f"list:issue(number:{LIST_ISSUE}){{body}} "
        'research:issues(states:OPEN,labels:["research-loop"],first:20)'
        "{totalCount nodes{number title}}"
        "issues(states:OPEN,first:100){totalCount nodes{number}}"
        "pullRequests(states:OPEN,first:100){totalCount nodes{number}}}"
        "user(login:$owner){projectV2(number:$project){"
        'items(first:50,query:"is:open status:\\u5f85\\u8fa6",'
        "orderBy:{field:POSITION,direction:ASC}){totalCount nodes{content{__typename "
        "... on Issue{number title state body labels(first:20){nodes{name}} "
        "blockedBy(first:10){totalCount nodes{number state}}}}}}}}}"
    )


def _slots():
    sys.path.insert(0, str(ROOT / "tools/ops"))
    try:
        import slots
    finally:
        sys.path.pop(0)
    return slots


def graphql(text: str, **fields) -> dict:
    config = _slots().WORKFLOW
    owner, name = config["github_owner"], config["github_repo"]
    command = ["gh", "api", "graphql", "-f", f"query={text}"]
    for key, value in {"owner": owner, "name": name, **fields}.items():
        command += ["-F", f"{key}={value}"]
    ran = subprocess.run(command, capture_output=True, text=True, encoding="utf-8")
    if ran.returncode:
        raise SourceError(f"GitHub 沒讀到：{ran.stderr.strip()[:300]}")
    return json.loads(ran.stdout)


def answer(path: str | None) -> dict:
    if path:
        try:
            return json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise SourceError(f"讀不了 {path}：{error}") from error
    return graphql(query(), project=_slots().WORKFLOW["project_number"])


def comment_pages() -> list[dict]:
    """The answers with every comment of #1314, 100 a page; for check only."""
    text = (
        "query($owner:String!,$name:String!,$after:String){"
        "repository(owner:$owner,name:$name){"
        f"list:issue(number:{LIST_ISSUE}){{comments(first:100,after:$after){{"
        "totalCount pageInfo{hasNextPage endCursor} "
        "nodes{databaseId createdAt body}}}}}"
    )
    pages: list[dict] = []
    after = None
    while True:
        page = graphql(text, **({"after": after} if after else {}))
        pages.append(page)
        info = _connection(page)["pageInfo"]
        if not info["hasNextPage"]:
            return pages
        if not info["endCursor"] or info["endCursor"] == after:
            raise SourceError(f"#{LIST_ISSUE} 的留言讀不到下一頁")
        after = info["endCursor"]


def _connection(page: dict) -> dict:
    """The comments of one answer; SourceError when GitHub gave only a part of it."""
    try:
        found = page["data"]["repository"]["list"]["comments"]
        whole = (
            not page.get("errors")
            and isinstance(found["totalCount"], int)
            and {"hasNextPage", "endCursor"} <= set(found["pageInfo"])
            and all(
                n["databaseId"] and n["createdAt"] and isinstance(n["body"], str)
                for n in found["nodes"]
            )
        )
    except (AttributeError, KeyError, TypeError):
        whole = False
    if not whole:
        raise SourceError(f"#{LIST_ISSUE} 的留言 GitHub 只回了一部分，不判")
    return found


def coordinators(pages: list[dict]) -> tuple[list[dict], int]:
    """The coordinator's comments and the number of all; SourceError unless the pages have
    every comment, so one that was not read never looks like one that is not there."""
    read = [_connection(page) for page in pages or []]
    if not read or read[-1]["pageInfo"]["hasNextPage"]:
        raise SourceError(f"#{LIST_ISSUE} 的留言沒有讀到最後一頁，不判")
    nodes = {n["databaseId"]: n for part in read for n in part["nodes"]}
    total = read[-1]["totalCount"]
    if len(nodes) != total:
        raise SourceError(
            f"#{LIST_ISSUE} 的留言讀到 {len(nodes)} 則，GitHub 說有 {total} 則，不判；"
            "剛好有人留言或刪留言時，再跑一次"
        )
    marked = _slots().coordinator_comment
    found = [
        {
            "id": str(n["databaseId"]),
            "date": _taipei(n["createdAt"]).date().isoformat(),
            "body": n["body"],
        }
        for n in nodes.values()
        if marked(n["body"])
    ]
    return found, total


def refresh() -> dict:
    """topic_github.json again: the rows of #1314 and the times of every original Issue."""
    rows = list_rows(answer(None)["data"]["repository"]["list"]["body"])
    evidence = (ROOT / EVIDENCE).read_text(encoding="utf-8")
    told = evidence_entries(evidence) + load(NOTES)["entries"]
    numbers = {n for e in [*rows, *told] for n in e.get("issues") or []}
    numbers |= {n for s in statuses(evidence).values() for n in s["issues"]}
    numbers = sorted(numbers)
    times = {}
    for at in range(0, len(numbers), 100):
        asked = " ".join(
            f"i{n}:issue(number:{n}){{createdAt closedAt}}"
            for n in numbers[at : at + 100]
        )
        doc = graphql(
            "query($owner:String!,$name:String!)"
            f"{{repository(owner:$owner,name:$name){{{asked}}}}}"
        )
        for key, value in doc["data"]["repository"].items():
            times[key[1:]] = {
                "created": value["createdAt"],
                "closed": value["closedAt"],
            }
    return {"rows": rows, "issues": times}


def dump_github(snapshot: dict) -> str:
    rows = ",\n".join(json.dumps(r, ensure_ascii=False) for r in snapshot["rows"])
    times = ",\n".join(
        f'"{n}": {json.dumps(t)}' for n, t in sorted(snapshot["issues"].items())
    )
    return f'{{"rows": [\n{rows}\n],\n"issues": {{\n{times}\n}}}}\n'


def with_live_rows(
    entries: list[dict], live: list[dict]
) -> tuple[list[dict], list[int]]:
    """The entries with #1314 as it is now, and the rows the committed index lacks."""
    old = {e["id"]: e for e in entries if e["kind"] == ROW}
    fresh = row_entries({"rows": live, "issues": {}})
    for e in fresh:
        e["hours"] = (old.get(e["id"]) or e)["hours"]
    stale = [
        r["row"]
        for r, e in zip(live, fresh)
        if (o := old.get(e["id"])) is None or o["conclusion"] != e["conclusion"]
    ]
    return [e for e in entries if e["kind"] != ROW] + fresh, stale


# --- next -------------------------------------------------------------------------------


def pending(e: dict) -> bool:
    """A registered hypothesis with a segment still to run."""
    ran, state = e.get("segments") or {}, e["state"] or ""
    return e.get("kind", HYPOTHESIS) == HYPOTHESIS and (
        "還沒有結果" in state
        or (ran.get("exploration") == "探索通過" and "validation" not in ran)
    )


def ongoing(row: dict, entries: list[dict]) -> bool:
    """A row that carries on a registered round (「第六十六輪 CK1 的探索段」): it starts with
    that round or code, and the round waits for a segment."""
    lead = re.match(
        rf"(?:第 ?({_CHINESE}|\d+) ?輪)?[ （`]*({_CODE})?", row["item"].strip()
    )
    if lead[1]:
        n = int(lead[1]) if lead[1].isdigit() else number(lead[1])
        return any(pending(e) for e in entries if e["round"] == n)
    return any(pending(e) for e in entries if e["id"] == lead[2])


def barren(entries: list[dict]) -> list[int]:
    """The latest rounds in a row with a result and no 「通過」, the newest first. A round
    still waiting for a result is skipped; 前瞻觀察 is not 通過 (evidence.md 判定)."""
    states: dict[int, list[str]] = {}
    for e in entries:
        if e["round"]:
            states.setdefault(e["round"], []).append(e["state"] or "")
    waiting = {e["round"] for e in entries if pending(e)}
    found = []
    for round_ in sorted(states, reverse=True):
        if round_ in waiting:
            continue
        if any(s.startswith("通過") for s in states[round_]):
            break
        found.append(round_)
    return found


# Each action needs an observable input and a falsifiable contrast. Do not fill the
# Cartesian product with parameter variants. A completed frozen comparison supplies
# the inputs, never its returns. The list itself records occupied cells.
ACTIONS = {
    "補席": "三榜輪流取未選股，檢查共同日能否滿席及換股數",
    "排除": "排除另榜末位交集，對照同日同數隨機排除，先數交集",
    "排序": "依兩榜較差的名次優先取最小值，先數共同入榜與順位變動",
    "部位": "依入選來源均分席次權重，先數各榜獨有席次與集中度",
    "進出場": "另一榜接續入選才續持，先數到期日有無接續訊號",
}


def directions(rows: list[dict]) -> dict[str, str]:
    """Cross available frozen lists with roles, excluding occupied cells."""
    groups = {}
    occupied = set()
    for row in rows:
        item = row["item"]
        if row["state"] == "完成":
            # #1985: these three, unlike the other two, share the 60-day horizon.
            if "凍結" in item and all(n in item for n in ("H2", "X4", "F2")):
                groups.setdefault("H2/X4/F2", row["row"])
            for group in re.findall(
                r"【同持期三榜：([A-Z]+\d+/[A-Z]+\d+/[A-Z]+\d+)】", item
            ):
                if len(set(group.split("/"))) == 3:
                    groups.setdefault(group, row["row"])
        for role in ROLES:
            for group in re.findall(
                rf"【{role}】([A-Z]+\d+/[A-Z]+\d+/[A-Z]+\d+)", item
            ):
                occupied.add((role, group))
            # First batch predates the structured tags.
            if (
                "初篩" in item
                and all(n in item for n in ("H2", "X4", "F2"))
                and ("輪流取榜" if role == "補席" else role) in item
            ):
                occupied.add((role, "H2/X4/F2"))
    # Previously evaluated signals retain their role even before structured tags.
    used = {("排除", "融資"), ("進出場", "月營收")}
    if any(
        2004 in row.get("issues", []) or "第一批歷史初篩" in row["item"] for row in rows
    ):
        used.update(("排除", name) for name in ("月營收", "股價淨值比", "三大法人"))
    signals = {
        "月營收": "年增轉負",
        "股價淨值比": "高於同業中位數",
        "三大法人": "合計淨賣超",
        "融資": "餘額增加",
        "董監持股": "持股比例下降",
    }
    cells = {}
    for group, source in groups.items():
        for role, action in ACTIONS.items():
            tag = f"【{role}】{group}"
            if role in ("排除", "進出場"):
                for name, condition in signals.items():
                    key = f"{tag}【{name}】"
                    if (role, name) in used or any(key in r["item"] for r in rows):
                        continue
                    step = "跳過並遞補" if role == "排除" else "提前換股"
                    cells[hashlib.sha256(key.encode()).hexdigest()[:16]] = (
                        f"{key} 已公布資料{condition}才{step}，先數觸發席次；對照同日同數隨機{step}，無差異就停，來源第 {source} 項"
                    )
            elif (role, group) not in occupied:
                cells[hashlib.sha256(tag.encode()).hexdigest()[:16]] = (
                    f"{tag} {action}；對 {group.split('/')[0]} 同日同檔數，來源第 {source} 項"
                )
    return cells


def next_step(doc: dict, entries: list[dict]) -> tuple[int, list[str]]:
    repo = doc["data"]["repository"]
    if doc.get("errors"):
        raise SourceError("GitHub 只回了一部分，不判")
    numbers = None
    if all(repo[k]["totalCount"] <= len(repo[k]["nodes"]) for k in _OPEN):
        numbers = {n["number"] for k in _OPEN for n in repo[k]["nodes"]}
    waits = _slots().dependencies
    board = doc["data"]["user"]["projectV2"]["items"]
    product = [
        item["number"]
        for node in board["nodes"]
        if (item := node.get("content") or {}).get("__typename") == "Issue"
        and item["title"].startswith("[任務]")
        and "research-loop" not in {x["name"] for x in item["labels"]["nodes"]}
        and not waits(item, numbers)
    ]
    if product:
        picks = "、".join(f"#{n}" for n in product[:3])
        return YIELD, [f"先讓位：看板有可派的產品單 {picks}，這次不開研究單"]
    count = repo["research"]["totalCount"]
    if count >= RESEARCH_LIMIT:
        picks = "、".join(f"#{n['number']}" for n in repo["research"]["nodes"])
        return FULL, [f"停：研究單已開 {count}／{RESEARCH_LIMIT} 張（{picks}）"]
    unread = board["totalCount"] - len(board["nodes"])
    lines = [f"（看板另有 {unread} 張待辦沒讀到）"] if unread > 0 else []
    lines.append(f"產品單沒有可派的，研究單 {count}／{RESEARCH_LIMIT} 張")
    rows = list_rows(repo["list"]["body"])
    open_rows = [r for r in rows if r["state"] == "候選"]
    if len(open_rows) < 2:
        lines.append("初篩候補請看 patrol.sh 的即時領取命令（含歷次退題）")
    streak = barren(entries)
    stop = len(streak) >= 2
    if stop:
        lines.append(
            f"停手提示：第 {streak[1]}、{streak[0]} 輪都沒有新的「有證據」"
            f"（連續 {len(streak)} 輪沒有通過）。照 evidence.md 研究規則第 6 條，"
            "不接著開同一類的新一輪，在 #1 回報並提出換方向或補資料"
        )
    held = [
        r
        for r in open_rows
        if stop and r["type"] == "新一輪" and not ongoing(r, entries)
    ]
    first = open_rows[0] if open_rows else None
    if first in held:
        lines.append(f"被停手提示擋住：{_row(first)}")
        other = next((r for r in open_rows if r not in held), None)
        if other:
            lines.append(f"不受停手限制的下一項：{_row(other)}")
        return STOP, lines
    if first:
        lines.append(f"下一項：{_row(first)}")
    else:
        lines.append(f"#{LIST_ISSUE} 沒有「候選」的列，依序從這幾處找，加列後再取：")
        lines += [f"  {n}. {p}" for n, p in enumerate(PLACES, 1)]
    lines.append("開單前先跑 check。指數條件不重開（#567、#1821）；不產生參數變形")
    return NEW, lines


_OPEN = ("issues", "pullRequests")


def _row(r: dict) -> str:
    return f"第 {r['row']} 項［{r['type']}］{cut(r['item'], 100)}"


# --- week -------------------------------------------------------------------------------


def weeks(snapshot: dict, only: str | None = None) -> list[str]:
    """The Issues of #1314 by the ISO week they closed in, each counted once."""
    found: dict[str, dict[int, dict]] = {}
    for row in snapshot["rows"]:
        for n in row["issues"]:
            times = snapshot["issues"].get(str(n)) or {}
            if times.get("closed"):
                year, week, _ = _taipei(times["closed"]).isocalendar()
                found.setdefault(f"{year}-W{week:02}", {}).setdefault(n, row)
    lines = []
    for week in sorted(found):
        if only and week != only:
            continue
        spent = {n: hours(snapshot["issues"][str(n)]) for n in found[week]}
        lines.append(
            f"{week}：{len(spent)} 張，開單到關單（含等待）共 {sum(spent.values()):.1f} 小時"
        )
        if only:
            for n, row in sorted(found[week].items()):
                result = cut(row["conclusion"] or "（沒有寫）", 110)
                lines.append(
                    f"  #{n}［{row['type']}］開單到關單（含等待）{spent[n]} 小時：{result}"
                )
    return lines or [f"沒有 {only} 關的單" if only else "沒有已關的單"]


# --- command line -----------------------------------------------------------------------


def coverage(source: Path) -> dict:
    """#1985 frozen 60-session lists. Only the four leading fields are inputs."""
    lists = []
    digest = hashlib.sha256()
    for folder in ("864/exploration/X2", "867/explore-x/X4", "944/exploration/F2"):
        picks = source / folder / "picks.csv"
        if not picks.resolve().is_relative_to(source.resolve()) or picks.is_symlink():
            raise SourceError("名單路徑超出來源")
        days = {}
        digest.update(folder.encode())
        with picks.open(encoding="utf-8-sig") as handle:
            if handle.readline().strip().split(",")[:4] != [
                "signal_date",
                "rank",
                "exchange",
                "symbol",
            ]:
                raise SourceError("名單欄位不符")
            for line in handle:
                day, rank, exchange, symbol = line.strip().split(",", 4)[:4]
                if datetime.strptime(day, "%Y-%m-%d").date().isoformat() > "2019-12-31":
                    raise SourceError("超出探索段")
                stock = exchange, symbol
                order = days.setdefault(day, {})
                if (
                    not exchange
                    or not symbol
                    or int(rank) <= 0
                    or int(rank) in order
                    or stock in order.values()
                ):
                    raise SourceError("名單缺值或排名、標的重複")
                order[int(rank)] = stock
                digest.update(f"{day},{rank},{exchange},{symbol}\n".encode())
        lists.append(days)
    common = set.intersection(*(set(days) for days in lists))
    full = changed = 0
    for day in common:
        ranks = [sorted(days[day].items()) for days in lists]
        seats = list(
            dict.fromkeys(
                stock
                for _, _, stock in sorted(
                    (rank, i, stock)
                    for i, order in enumerate(ranks)
                    for rank, stock in order
                )
            )
        )[:20]
        if len(seats) == 20 and len(ranks[0]) >= 20:
            full += 1
            changed += len(set(seats) - {stock for _, stock in ranks[0][:20]})
    return {
        "scope": "名單盤點",
        "first_signal": min(common, default=None),
        "last_signal": max(common, default=None),
        "source_sha256": digest.hexdigest(),
        "common_days": len(common),
        "paired_days": full,
        "changed_seats": changed,
    }


def definition_hash(batch: dict) -> str:
    """Validate the complete precommitment, including the random control."""

    def positive(n):
        return _whole(n) and n > 0

    if not _item(
        batch,
        batch=_text,
        decision=_text,
        base=_text,
        seed=_whole,
        control=_text,
        size=positive,
        days=positive,
        validation_seen=lambda x: type(x) is bool,
        definitions=lambda ds: isinstance(ds, list)
        and all(
            isinstance(d, dict)
            and _item(
                {"control_only": False, **d},
                id=_text,
                signal=_text,
                direction=_text,
                role=lambda r: r in ROLES,
                control_only=lambda x: type(x) is bool,
            )
            for d in ds
        ),
    ) or not decided(batch):
        raise SourceError("初篩缺定義、對照或統籌決定")
    ds = batch["definitions"]
    if (
        not 1 <= len(ds) <= 8
        or len({d["id"] for d in ds}) != len(ds)
        or len({(d["role"], d["signal"].strip(), d["direction"].strip()) for d in ds})
        != len(ds)
    ):
        raise SourceError("初篩每批 1～8 個不同定義，代號不可重複")
    return hashlib.sha256(
        json.dumps(batch, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def screen(directory: Path, stage: str, payload: dict) -> dict:
    """One exclusive freeze and one complete report per batch directory, never a verdict."""
    frozen = directory / "freeze.json"
    if stage not in ("freeze", "results"):
        raise SourceError("只接受初篩凍結或整批結果")
    if stage == "freeze":
        record = {
            "definition": payload,
            "sha256": definition_hash(payload),
            "count": len(payload["definitions"]),
        }
        target = frozen
    else:
        manifest = json.loads(frozen.read_text(encoding="utf-8"))
        batch = manifest["definition"]
        digest = definition_hash(batch)
        ids = {d["id"] for d in batch["definitions"]}
        if (
            manifest["sha256"] != digest
            or manifest["count"] != len(ids)
            or not _item(
                payload,
                batch=_text,
                sha256=_text,
                segment=lambda x: x == "探索段",
                best_random_p95=_finite,
                results=lambda x: isinstance(x, dict),
            )
            or payload["batch"] != batch["batch"]
            or payload["sha256"] != digest
            or set(payload["results"]) != ids
        ):
            raise SourceError("只收與凍結雜湊相符、完整的探索段初篩結果")
        controls = {d["id"] for d in batch["definitions"] if d.get("control_only")}
        eligible = []
        for key, row in payload["results"].items():
            if not _item(
                row,
                score=_finite,
                first_delta=_finite,
                second_delta=_finite,
                mean_delta=_finite,
                win_rate=_finite,
                drawdown=_finite,
                turnover=_finite,
                coverage=_finite,
                beat_20d=lambda x: x is None or _finite(x),
            ):
                raise SourceError(f"{key} 初篩欄位不符，不接受正式判定")
            if (
                min(row["first_delta"], row["second_delta"]) > 0
                and key not in controls
                and row["score"] > payload["best_random_p95"]
            ):
                eligible.append((row["mean_delta"], key))
        record = {
            **payload,
            "nominee": max(eligible)[1] if eligible else None,
            "forward_only": batch["validation_seen"],
        }
        target = directory / "results.json"
    with target.open("x", encoding="utf-8") as handle:
        json.dump(record, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return record


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="研究題目索引（#1876）")
    commands = parser.add_subparsers(dest="command", required=True)
    sub = commands.add_parser("coverage", help="盤點 #1985 探索段凍結名單")
    sub.add_argument("source", type=Path)
    sub = commands.add_parser("screen", help="凍結或記錄一批歷史初篩")
    sub.add_argument("stage", choices=["freeze", "results"])
    sub.add_argument("directory", type=Path)
    sub.add_argument("payload", type=Path)
    sub = commands.add_parser("build", help="重建索引")
    sub.add_argument("--refresh", action="store_true", help="先重讀 GitHub")
    sub.add_argument("--check", action="store_true", help="只比對，不寫檔")
    sub = commands.add_parser("check", help="新題有沒有重複")
    sub.add_argument("topic", help="新題的 JSON，- 是 stdin")
    sub.add_argument("--input", help="存好的 GitHub 回應，離線重播")
    sub.add_argument("--offline", action="store_true", help="只用 commit 的索引")
    sub = commands.add_parser("next", help="下一步，只印提示")
    sub.add_argument("--input", help="存好的 GitHub 回應，離線重播")
    sub = commands.add_parser("week", help="每週投入與結果")
    sub.add_argument("week", nargs="?", help="例如 2026-W52，列出每一張")
    args = parser.parse_args(argv)
    try:
        return _run(args)
    except SourceError as error:
        print(error, file=sys.stderr)
        return UNJUDGED
    except Exception:  # a crash must not leave with 1, which says 重複
        traceback.print_exc()
        return UNJUDGED


def _run(args) -> int:
    if args.command == "coverage":
        print(json.dumps(coverage(args.source), ensure_ascii=False))
        return NEW
    if args.command == "screen":
        try:
            print(
                json.dumps(
                    screen(
                        args.directory,
                        args.stage,
                        json.loads(args.payload.read_text(encoding="utf-8")),
                    ),
                    ensure_ascii=False,
                )
            )
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise SourceError(f"初篩紀錄失敗：{exc}") from exc
        return NEW
    if args.command == "build":
        if args.check:
            errors = index_errors()
            print("\n".join(errors) or "研究題目索引是最新的")
            return 1 if errors else 0
        if args.refresh:
            (HERE / GITHUB).write_text(dump_github(refresh()), encoding="utf-8")
        entries = build()
        (HERE / INDEX).write_text(dump(entries), encoding="utf-8")
        print(f"{INDEX}：{len(entries)} 筆")
        return 0
    if args.command == "week":
        print("\n".join(weeks(load(GITHUB), args.week)))
        return 0
    entries, stale = load(INDEX), []
    if args.command == "next":
        doc = answer(args.input)
        entries, stale = with_live_rows(entries, _live(doc))
        code, lines = next_step(doc, entries)
    else:
        try:
            topic = json.loads(
                sys.stdin.read()
                if args.topic == "-"
                else Path(args.topic).read_text("utf-8")
            )
        except (OSError, ValueError) as error:
            print(f"判不了：讀不了題目檔，或不是 JSON（{error}）")
            return UNJUDGED
        if wrong := unjudged(topic):  # before GitHub is asked
            print("判不了：" + "；".join(wrong))
            return UNJUDGED
        comments = []
        note = f"（沒查 #{LIST_ISSUE} 的留言，不代表留言裡沒有裁過："
        if args.offline:
            note += "--offline 只用 commit 的索引）"
        else:
            doc = answer(args.input)
            entries, stale = with_live_rows(entries, _live(doc))
            if args.input and "comments" not in doc:
                note += "--input 的檔沒有 comments）"
            else:
                pages = doc["comments"] if args.input else comment_pages()
                comments, total = coordinators(pages)
                note = (
                    f"（#{LIST_ISSUE} 的留言 {total} 則都讀了，"
                    f"比對其中統籌寫的 {len(comments)} 則）"
                )
        code, lines = judge(topic, entries, load(LEXICON), mentions, comments)
        lines.append(note)
    print("\n".join(lines))
    if stale:
        rows = "、".join(map(str, stale[:8]))
        print(
            f"（索引的 #{LIST_ISSUE} 快照過期，這次已用線上的列：第 {rows} 項。"
            f"下一個 PR 跑 {BUILD} --refresh）"
        )
    return code


def _live(doc: dict) -> list[dict]:
    return list_rows(doc["data"]["repository"]["list"]["body"])


if __name__ == "__main__":
    sys.exit(main())
