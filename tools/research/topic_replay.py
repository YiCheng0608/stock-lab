"""AC-4 of #1876 again: what topic_index.py check would have said of the topics already seen.

    python3.12 tools/research/topic_replay.py [--literature] [--names]

Each registered or refused topic of rounds 2 on is judged against the topics of earlier rounds
only, and each data row of #1314 against the data entries with smaller Issue numbers, by the
same matches() as check. The keywords are left out: the documents already name every one of
these topics. --literature gives each topic the papers its round cites, as a careful author of
a new one would; the default compares mechanisms alone. --names prints which topics.

「同一機制」 is read off the words of the refusal, so that row is approximate; the lexicon was
written after reading these topics, so a new topic may be missed more often than here.
"""

from __future__ import annotations

import argparse
import re
import statistics
import sys
from collections import defaultdict
from functools import lru_cache
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import topic_index as ti  # noqa: E402

SAME = re.compile(
    "同一個?機制|同機制|變形|同一類|同類|同一族|同屬|就是它|重提|同一個分子|同一條主旨|"
    "分不開|分不出|狀態已知"
)
VERDICTS = ("重複", "疑似", "放行")


def verdict(found: list[dict]) -> str:
    if any(m["verdict"] == ti.REPEAT for m in found):
        return "重複"
    return "疑似" if found else "放行"


def replay(entries: list[dict], lexicon: dict, literature: bool = False) -> list[dict]:
    """One result a topic: its group, verdict, how many 疑似, and the closest originals."""
    asked = [e for e in entries if e["kind"] in (ti.HYPOTHESIS, ti.CANDIDATE)]
    rows = [e for e in entries if e["kind"] == ti.ROW and ti._row_kind(e) == ti.DATA]
    data = [e for e in entries if e["kind"] == ti.DATA] + rows
    results = []
    for e in asked + rows:
        if e["kind"] == ti.ROW:
            if not e["issues"]:
                continue
            group, kind = "#1314 的資料類列", ti.DATA
            first = min(e["issues"])
            prior = [x for x in data if x["issues"] and max(x["issues"]) < first]
        else:
            if e["round"] < 2:
                continue
            kind = ti.HYPOTHESIS
            prior = [x for x in asked if x["round"] < e["round"]]
            why = f"{e['mechanism']} {e['conclusion']}"
            group = "當時登記的"
            if e["kind"] == ti.CANDIDATE:
                group = (
                    "因同一機制不登記的" if SAME.search(why) else "因別的理由不登記的"
                )
        topic = {"kind": kind, "mechanism": e["mechanism"], "data": "", "keywords": []}
        if literature:
            cited = (p.rsplit(" ", 1) for p in e["papers"])
            topic["literature"] = [f"{name} ({year})" for name, year in cited]
        found = ti.matches(topic, prior, lexicon)
        results.append(
            {
                "id": e["id"],
                "group": group,
                "verdict": verdict(found),
                "suspects": sum(m["verdict"] == ti.SUSPECT for m in found),
                "closest": [m["entry"]["id"] for m in found[:3]],
            }
        )
    return results


def table(results: list[dict]) -> list[str]:
    counts: dict = defaultdict(lambda: dict.fromkeys(VERDICTS, 0))
    for r in results:
        counts[r["group"]][r["verdict"]] += 1
    lines = ["| 樣本 | 題數 | 重複（擋） | 疑似（要人看） | 放行 |"]
    lines.append("| --- | ---: | ---: | ---: | ---: |")
    for group, by in counts.items():
        cells = " | ".join(str(by[v]) for v in VERDICTS)
        lines.append(f"| {group} | {sum(by.values())} | {cells} |")
    studied = [r["suspects"] for r in results if not r["group"].startswith("#")]
    some = [n for n in studied if n]
    if some:
        lines.append(
            f"有疑似的 {len(some)} 題：平均 {statistics.mean(some):.1f} 筆、"
            f"中位 {statistics.median(some):g}、最多 {max(some)}；"
            f"全部 {len(studied)} 題平均 {statistics.mean(studied):.1f} 筆"
        )
    return lines


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="用歷史題目重播查重複（#1876 AC-4）")
    parser.add_argument("--literature", action="store_true", help="連文獻一起比")
    parser.add_argument("--names", action="store_true", help="列出是哪幾題")
    args = parser.parse_args(argv)
    # The same mechanisms are read again for every topic.
    lexicon = ti.load(ti.LEXICON)
    read = ti.concepts
    once = lru_cache(maxsize=None)(lambda text: read(text, lexicon))
    ti.concepts = lambda text, _: once(text)
    results = replay(ti.load(ti.INDEX), lexicon, args.literature)
    print("\n".join(table(results)))
    if args.names:
        by: dict = defaultdict(list)
        for r in results:
            by[r["group"], r["verdict"]].append(
                f"  {r['id']}"
                + (f" → {'、'.join(r['closest'])}" if r["closest"] else "")
            )
        for (group, said), names in by.items():
            print(f"\n{group}，{said}（{len(names)}）", *names, sep="\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
