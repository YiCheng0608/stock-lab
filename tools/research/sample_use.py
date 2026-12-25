"""Which stretch of history was read by whom, how, and how often (#1897).

    python3.12 tools/research/sample_use.py [--out DIR]

An account of records, never a test: no price, no return and no database is
read.  docs/spec/evidence.md「60 日前瞻門檻」holds the tables of the day it was
written; this command gives today's.

- **Registered hypotheses** come from ``explore_ledger.json`` (which segments
  ran) and the registration tables of evidence.md (the first signal date).
  The ledger and the 狀態紀錄 table must agree.
- **Everything else** comes from ``sample_use.json``, written by hand: each row
  quotes the sentence it rests on, and a quote that is no longer in its source
  stops the command.  A number of runs no record states is null and prints as
  不明.  A tool of tools/research in neither place is listed as 不明 too.
- A read is ``judged`` (a verdict was given), ``listed`` (returns were shown,
  no verdict) or ``input`` (only ranking or warm-up, no return).  The warm-up
  of the registered hypotheses is not counted one by one.
- **Folds**: the walk-forward cut of ``FOLDS`` and the signal dates kept out
  before each validation, with who has read each fold already.

Standard library only; no clock in the output, so a rerun is byte-identical.
Exit 1 when a source does not say what the account says it does.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import topic_index as ti  # noqa: E402

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MANUAL = "sample_use.json"

# The zones can be rebuilt from 2014-12-05 (backtest_data.md 可重建的範圍), so
# that is where 2014-12 以前 ends; the rest is evidence.md 分段.
SEGMENTS: dict[str, tuple[str, date | None, date | None]] = {
    "pre": ("2014-12 以前", None, date(2014, 12, 4)),
    "explore": ("探索段", date(2014, 12, 5), date(2019, 12, 31)),
    "validation": ("驗證段", date(2020, 1, 2), date(2024, 9, 27)),
    "used": ("已用段", date(2024, 9, 30), date(2026, 11, 13)),
    "reserve": ("保留段", date(2026, 11, 14), None),
}
WAYS = {"judged": "拿來判定", "listed": "只列不判", "input": "只當輸入"}
UNKNOWN = "不明"
# Tools that read no segment's prices: libraries, collectors, lists of names.
NO_SAMPLE = frozenset(
    "forward_gate history_backfill industry_members industry_members_later "
    "model_features news_full_name_aliases news_relation_diff news_two_char_hits "
    "overnight_news_sample prompt_proposal read_db research_report "
    "restore_instruments sample_use synthetic_history topic_index topic_replay".split()
)

# Walk-forward: each year is validated once, trained on everything before it.
# (last session before the year, first session, last session of the year)
FOLDS = (
    (date(2016, 12, 30), date(2017, 1, 3), date(2017, 12, 29)),
    (date(2017, 12, 29), date(2018, 1, 2), date(2018, 12, 28)),
    (date(2018, 12, 28), date(2019, 1, 2), date(2019, 12, 31)),
    (date(2019, 12, 31), date(2020, 1, 2), date(2020, 12, 31)),
    (date(2020, 12, 31), date(2021, 1, 4), date(2021, 12, 30)),
    (date(2021, 12, 30), date(2022, 1, 3), date(2022, 12, 30)),
    (date(2022, 12, 30), date(2023, 1, 3), date(2023, 12, 29)),
    (date(2023, 12, 29), date(2024, 1, 2), date(2024, 9, 27)),
)
TRAIN_FIRST = SEGMENTS["explore"][1]
HOLDS = (5, 10, 20)


class AccountError(Exception):
    """A source does not say what the account says it does."""


# --- the registered hypotheses ------------------------------------------------------


def start_day(text: str) -> date | None:
    """The first signal date a 起日 cell states.  「第 N 個交易日」is put on the
    calendar at 245 sessions a year: only which side of 2014-12-05 is used."""

    full = re.search(r"(\d{4})-(\d\d)-(\d\d)", text)
    month = re.search(r"(\d{4})-(\d\d)(?!\d)", text)
    quarter = re.search(r"(\d{4})Q([1-4])", text)
    if full:
        day = date(*map(int, full.groups()))
    elif month:
        day = date(int(month[1]), int(month[2]), 1)
    elif quarter:
        day = date(int(quarter[1]), 3 * int(quarter[2]) - 2, 1)
    else:
        return None
    nth = re.search(r"起第 ?([\d,]+) ?個交易日", text)
    sessions = int(nth[1].replace(",", "")) - 1 if nth else 0
    return day + timedelta(days=round(sessions * 365.25 / 245))


def registered_starts(evidence: str) -> dict[tuple[str, int], str]:
    """{(code, round): its 起日 cell} of the tables whose last column is 起日."""

    found: dict[tuple[str, int], str] = {}
    for number, _title, lines in ti.rounds(evidence):
        inside = False
        for line in lines:
            if line.startswith("| 代號 |") and line.rstrip().endswith("起日 |"):
                inside = True
            elif not line.startswith("|"):
                inside = False
            elif inside and not line.startswith("| ---"):
                row = ti.cells(line)
                same = re.match(r"同 ([A-Z]{1,2}\d)", row[-1])
                text = found[same[1], number] if same else row[-1]
                found[row[0], number] = text
    return found


def overlapping(first: date | None, last: date) -> list[str]:
    """The segments a run from ``first`` (None: not known) to ``last`` touches."""

    names = []
    for name, (_label, begin, end) in SEGMENTS.items():
        if begin is not None and begin > last:
            continue
        if first is not None and end is not None and end < first:
            continue
        if first is None and end is not None and end < last:
            continue
        names.append(name)
    return names


def hypothesis_reads(
    ledger: Mapping[str, Any], evidence: str, manual: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """One row a ledger entry: the hypothesis, its stage and the segments read."""

    states = ti.statuses(evidence)
    runs = ti.ledger(ledger)
    if set(states) != set(runs):
        raise AccountError(
            f"狀態紀錄與 {ti.LEDGER} 的假設不同：{sorted(set(states) ^ set(runs))}"
        )
    for key, stages in runs.items():
        shown = len(states[key]["conclusion"].split("（")[0].split("／"))
        if shown != len(stages):
            raise AccountError(
                f"{key} 狀態紀錄的 t 有 {shown} 段，紀錄檔 {len(stages)}"
            )
    starts = registered_starts(evidence)
    by_round = {row["round"]: row for row in manual["starts"]}
    own = {row["round"]: row for row in manual["own_segments"]}
    rows = []
    for entry in ledger["entries"]:
        code, number, stage = entry["hypothesis"], entry["round"], entry["segment"]
        text = starts.get((code, number)) or by_round.get(number, {}).get("start")
        start = start_day(text) if text else None
        note = None
        if number in own:
            first, last = map(date.fromisoformat, own[number][stage])
            note = f"另訂分段：它的{'探索' if stage == 'exploration' else '驗證'}段是 {first}～{last}"
        elif stage == "exploration":
            first, last = start, SEGMENTS["explore"][2]
        else:
            first, last = SEGMENTS["validation"][1:]
        rows.append(
            {
                "hypothesis": code,
                "round": number,
                "stage": stage,
                "start": text or UNKNOWN,
                "segments": overlapping(first, last),
                "first": first.isoformat() if first else None,
                "last": last.isoformat(),
                "verdict": entry.get("verdict"),
                "note": note,
            }
        )
    return rows


# --- everything else ------------------------------------------------------------------


def check_quotes(manual: Mapping[str, Any], root: Path) -> None:
    """Every hand-written row's sentence is still in the file it names."""

    texts: dict[str, str] = {}
    gone = []
    for group in ("starts", "own_segments", "reads"):
        for row in manual[group]:
            source = row["source"]
            if source not in texts:
                path = root / source
                texts[source] = (
                    path.read_text(encoding="utf-8") if path.is_file() else ""
                )
            if not row["quote"] or row["quote"] not in texts[source]:
                gone.append(f"{row.get('name') or row['round']}：{source}")
    if gone:
        raise AccountError(f"{MANUAL} 的引文在來源裡找不到：" + "；".join(gone))
    for row in manual["reads"]:
        if not row["use"] or set(row["use"]) - set(SEGMENTS):
            raise AccountError(f"{row['name']} 的段不對：{sorted(row['use'])}")
        if set(row["use"].values()) - set(WAYS):
            raise AccountError(f"{row['name']} 的讀法不對：{row['use']}")
        for zone, segments in row.get("zones", {}).items():
            if zone not in manual["zones"] or set(segments) - set(row["use"]):
                raise AccountError(f"{row['name']} 的 {zone} 區不在它讀的段裡")


def unlisted_tools(
    manual: Mapping[str, Any], tools: Iterable[str], registered: Iterable[int]
) -> dict[str, str]:
    """Tools whose use of the segments nothing states: {name: why}."""

    named = {name for row in manual["reads"] for name in row["tools"]}
    # Only a round in the ledger is counted through it; another round's tool
    # is listed like any other.
    numbers = "|".join(map(str, sorted(set(registered))))
    rounds = re.compile(
        rf"round({numbers})_|(explore|mainstream|model|trade)_research$"
    )
    return {
        name: manual["unrecorded"].get(name, "沒有列進使用帳")
        for name in sorted(tools)
        if name not in named and name not in NO_SAMPLE and not rounds.match(name)
    }


def account(root: Path = ROOT) -> dict[str, Any]:
    """The whole account, from the files under ``root``."""

    research = root / "tools/research"
    manual = json.loads((research / MANUAL).read_text(encoding="utf-8"))
    ledger = json.loads((research / ti.LEDGER).read_text(encoding="utf-8"))
    evidence = (root / ti.EVIDENCE).read_text(encoding="utf-8")
    check_quotes(manual, root)
    hypotheses = hypothesis_reads(ledger, evidence, manual)
    others = manual["reads"]
    segments = {}
    for name, (label, first, last) in SEGMENTS.items():
        read = [row for row in hypotheses if name in row["segments"]]
        used = [row for row in others if name in row["use"]]
        ways = Counter(row["use"][name] for row in used)
        known = [row["runs"] for row in used if row["runs"] is not None]
        segments[name] = {
            "label": label,
            "first": first.isoformat() if first else None,
            "last": last.isoformat() if last else None,
            "hypotheses": len({(r["hypothesis"], r["round"]) for r in read}),
            "hypothesis_runs": len(read),
            "others": {way: ways[way] for way in WAYS},
            "known_runs": sum(known),
            "unknown_runs": len(used) - len(known),
        }
    return {
        "segments": segments,
        "hypotheses": hypotheses,
        "others": others,
        "zones": {
            zone: zone_use(zone, spec, hypotheses, others)
            for zone, spec in manual["zones"].items()
        },
        "unlisted": unlisted_tools(
            manual,
            (p.stem for p in research.glob("*.py")),
            (entry["round"] for entry in ledger["entries"]),
        ),
        "folds": folds(hypotheses, others),
    }


def zone_use(
    zone: str,
    spec: Mapping[str, Any],
    hypotheses: Sequence[Mapping[str, Any]],
    others: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """What the zone's present definition itself was run on, by segment."""

    use: dict[str, list[dict[str, Any]]] = {name: [] for name in SEGMENTS}
    for row in hypotheses:
        if row["hypothesis"] == spec["hypothesis"]:
            for name in row["segments"]:
                use[name].append({"name": row["hypothesis"], "way": "judged"})
    for row in others:
        for name in row.get("zones", {}).get(zone, ()):
            use[name].append({"name": row["name"], "way": row["use"][name]})
    return {"name": spec["name"], "definition": spec["definition"], "use": use}


# --- the walk-forward cut ---------------------------------------------------------------


def back(day: date, sessions: int) -> date:
    """``sessions`` weekdays before ``day``: an estimate, with no calendar read.
    December has no weekday holiday in ``FOLDS``; a Saturday make-up session is
    not counted, which only puts the cut a session early.  A run would count
    the database's own sessions."""

    while sessions:
        day -= timedelta(days=1)
        sessions -= day.weekday() < 5
    return day


def folds(
    hypotheses: Sequence[Mapping[str, Any]], others: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """Each fold's dates and who has already read its validation year.

    A signal of T is bought at T+1's open and sold at T+K's close.  With L the
    last session before the validation, the training keeps T ≤ L − K: its last
    sale is L's close, and the validation's first buy is the next open."""

    rows = []
    for before, first, last in FOLDS:
        judged = {
            (row["hypothesis"], row["round"])
            for row in hypotheses
            if (row["first"] is None or date.fromisoformat(row["first"]) <= last)
            and date.fromisoformat(row["last"]) >= first
        }
        where = overlapping(first, last)[0]
        seen = [r for r in others if r["use"].get(where) in ("judged", "listed")]
        rows.append(
            {
                "train": [TRAIN_FIRST.isoformat(), before.isoformat()],
                "last_training_signal": {
                    str(k): back(before, k).isoformat() for k in HOLDS
                },
                "validation": [first.isoformat(), last.isoformat()],
                "segment": where,
                "hypotheses": len(judged),
                "others": len(seen),
                "zones": sorted(
                    {zone for r in seen for zone, s in r.get("zones", {}).items() if where in s}
                    | ({"trend"} if ("CC3", 60) in judged else set())
                ),
            }
        )  # fmt: skip
    return rows


# --- the report ---------------------------------------------------------------------------


def table(head: Sequence[str], rows: Iterable[Sequence[Any]]) -> list[str]:
    return [
        "| " + " | ".join(head) + " |",
        "| " + " | ".join("---" for _ in head) + " |",
        *("| " + " | ".join(str(c) for c in row) + " |" for row in rows),
    ]


def span(row: Mapping[str, Any]) -> str:
    return f"{row['first'] or ''}～{row['last'] or ''}"


def markdown(result: Mapping[str, Any]) -> str:
    lines = ["# 樣本使用帳", "", "## 每一段被誰讀過", ""]
    lines += table(
        ("段", "期間", "登記的假設（判定）", "其他：判定", "其他：只列不判",
         "其他：只當輸入", "其他：紀錄得出的次數", "其他：次數不明的項數"),
        (
            (s["label"], span(s), s["hypotheses"],
             *(s["others"][way] for way in WAYS), s["known_runs"], s["unknown_runs"])
            for s in result["segments"].values()
        ),
    )  # fmt: skip
    lines += ["", "## 三區的現行定義", ""]
    lines += table(
        ("區", "定義", *(s["label"] for s in result["segments"].values())),
        (
            (z["name"], z["definition"], *(zone_cell(z["use"][n]) for n in SEGMENTS))
            for z in result["zones"].values()
        ),
    )
    lines += ["", "## 登記假設以外的讀取", ""]
    lines += table(
        ("誰", "Issue", *(label for label, *_ in SEGMENTS.values()), "次數", "來源"),
        (
            (r["name"], f"#{r['issue']}",
             *(WAYS[r["use"][n]] if n in r["use"] else "—" for n in SEGMENTS),
             UNKNOWN if r["runs"] is None else r["runs"], r["source"])
            for r in result["others"]
        ),
    )  # fmt: skip
    lines += ["", "讀了哪幾段沒有紀錄的工具：", ""]
    lines += [f"- `{name}`：{UNKNOWN}（{why}）" for name, why in result["unlisted"].items()]  # fmt: skip
    lines += ["", "## 滾動分折", ""]
    lines += table(
        ("折", "訓練段", *(f"最後的訓練訊號日 K＝{k}" for k in HOLDS), "驗證段",
         "讀過它的假設", "讀過它的其他項", "讀過它的現行區"),
        (
            (i, "～".join(f["train"]), *f["last_training_signal"].values(),
             "～".join(f["validation"]), f["hypotheses"], f["others"],
             "、".join(result["zones"][z]["name"] for z in result["zones"] if z in f["zones"]))
            for i, f in enumerate(result["folds"], 1)
        ),
    )  # fmt: skip
    lines += ["", "## 登記的假設", ""]
    lines += table(
        ("代號", "輪", "階段", "起日（登記表）", "讀到的段", "結果", "備註"),
        (
            (h["hypothesis"], h["round"], "探索" if h["stage"] == "exploration" else "驗證",
             h["start"], "、".join(SEGMENTS[n][0] for n in h["segments"]),
             h["verdict"], h["note"] or "")
            for h in result["hypotheses"]
        ),
    )  # fmt: skip
    return "\n".join(lines) + "\n"


def zone_cell(rows: Sequence[Mapping[str, str]]) -> str:
    ways = Counter(row["way"] for row in rows)
    return "、".join(f"{WAYS[w]} {ways[w]}" for w in WAYS if ways[w]) or "沒有讀過"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=__doc__.splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--out", type=Path, help="寫 sample_use.md 與 .json")
    args = parser.parse_args(argv)
    try:
        result = account()
    except (AccountError, ti.SourceError) as exc:
        print(f"sample_use: {exc}", file=sys.stderr)
        return 1
    text = markdown(result)
    if args.out is None:
        print(text, end="")
        return 0
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "sample_use.md").write_text(text, encoding="utf-8")
    (args.out / "sample_use.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
