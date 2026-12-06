"""#1316 AC-3 歷史段（決定 7451814057 第 7 點，Q7 甲）：一次性，不進 repo。

讀 pr-assets 既有的探索段、驗證段 equity.csv（五個成分凍結定義那幾次的輸出），
照 C1 的合成法（forward_watch.combine，等權 1/5、第一筆買進前兩邊記 0）列出：
組合對母體超額日均與 t、各成分同窗口的 t、兩兩相關、最大回落、最長水下日數。
窗口：五個成分都已有部位的日子（第一個淨值 ≠ 1 的日子）起到段尾。已用段，只列出。

用法：python3.12 -I combo_history.py <worktree> <out dir>
"""

from __future__ import annotations

import csv
import io
import json
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

WORKTREE = Path(sys.argv[1])
OUT = Path(sys.argv[2])
sys.path.insert(0, str(WORKTREE / "tools" / "research"))
import forward_watch as fw  # noqa: E402
import portfolio_research as pr  # noqa: E402

SOURCES = {
    "exploration": {
        "H2": ("864", "exploration/X2", "X2"),
        "X4": ("867", "explore-x/X4", "X4"),
        "F2": ("944", "exploration/F2", "F2"),
        "P2": ("986", "exploration/P2", "P2"),
        "A1": ("1011", "exploration/A1", "A1"),
    },
    "validation": {
        "H2": ("864", "validation/X2", "X2"),
        "X4": ("867", "validate-x4/X4", "X4"),
        "F2": ("944", "validation/F2", "F2"),
        "P2": ("986", "validation/P2", "P2"),
        "A1": ("1011", "validation/A1", "A1"),
    },
}
NAMES = {"exploration": "探索段", "validation": "驗證段"}


def read(issue: str, path: str) -> list[dict]:
    text = subprocess.run(
        [
            "git",
            "-C",
            str(WORKTREE),
            "show",
            f"refs/remotes/origin/pr-assets/{issue}:{path}/equity.csv",
        ],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return list(csv.DictReader(io.StringIO(text)))


def series(rows: list[dict], column: str) -> dict:
    dates = [date.fromisoformat(r["date"]) for r in rows]
    mine = pr.daily_returns([float(r[column]) for r in rows])
    other = pr.daily_returns([float(r["population"]) for r in rows])
    first = next(
        (d for d, r in zip(dates, rows) if abs(float(r[column]) - 1.0) > 1e-12), None
    )
    zero = {d: 0.0 for d in dates}
    return {
        "dates": dates,
        "returns": dict(zip(dates, mine)),
        "population": dict(zip(dates, other)),
        "invested": (zero, zero),
        "turnover": (zero, zero),
        "first_buy": first,
        "range": (dates[0].isoformat(), dates[-1].isoformat()),
    }


def segment(name: str) -> dict:
    parts = {}
    for key, (issue, path, column) in SOURCES[name].items():
        parts[key] = series(read(issue, path), column)
    start = max(s["first_buy"] for s in parts.values())
    end = min(s["dates"][-1] for s in parts.values())
    dates = [d for d in parts["H2"]["dates"] if start <= d <= end]
    for key, s in parts.items():
        missing = [d for d in dates if d not in s["returns"]]
        assert not missing, (key, missing[:3])
    keys = list(parts)
    combined = fw.combine(dates, parts, {k: 1.0 / len(keys) for k in keys})
    listed = fw.combo_listed(combined, keys)
    mine, other = combined["returns"], combined["benchmark"]
    return {
        "segment": NAMES[name],
        "window": [dates[0].isoformat(), dates[-1].isoformat()],
        "days": len(dates),
        "sources": {
            k: {
                "pr_assets": f"pr-assets/{v[0]}/{v[1]}/equity.csv",
                "range": parts[k]["range"],
                "first_buy": parts[k]["first_buy"].isoformat(),
            }
            for k, v in SOURCES[name].items()
        },
        "combo": {
            "excess": pr.excess_metrics([a - b for a, b in zip(mine, other)]),
            "curve": pr.curve_metrics(mine, [0.0], [0.0]),
            "underwater_days": fw.underwater_days(mine),
            "benchmark_curve": pr.curve_metrics(other, [0.0], [0.0]),
            "benchmark_underwater_days": fw.underwater_days(other),
        },
        "components": listed["parts"],
        "pairs": listed["pairs"],
    }


def pct(v, d=3):
    return "—" if v is None else f"{v * 100:.{d}f}%"


def num(v, d=2):
    return "—" if v is None else f"{v:.{d}f}"


def markdown(results: list[dict], elapsed: float) -> str:
    lines = [
        "# C1 的歷史段（已用段，只列出）（#1316 AC-3，決定 7451814057 第 7 點）",
        "",
        "- **已用段，只列出，不進判定。**",
        "- **選擇偏差**：成分是因為在這兩段表現好才被選出來的，組合在這兩段的數字會偏高，不能當證據。",
        "- 各成分在自己的段首重新開帳戶（例如 X4 探索段從 2014-08-15 才開始，K＝60 的子帳戶要 60 日才滿倉）；"
        "窗口取五個成分都已有部位的日子（第一個淨值 ≠ 1 的日子）起到段尾，窗口內五個都有部位。",
        "- 合成法同 C1（`forward_watch.combine`）：每日各成分日報酬 × 1/5 的和，每天回到等權，再平衡不計成本；"
        "基準是各成分母體日報酬照同樣權重合成。資料是 pr-assets 既有的 `equity.csv`（成分與母體的每日淨值），"
        "各來源 `explore.json` 的 `definitions_sha256` 與 `WATCHES` 凍結的相同。",
        "- 各成分的數字只取上面的共同窗口，和各自探索、驗證報告的段（起點較早、判定口徑是各自工具的）不同，不能拿來改寫那些判定。",
        f"- 耗時 {elapsed:.1f} 秒，不讀 DB。",
        "",
    ]
    for r in results:
        c = r["combo"]
        lines += [
            f"## {r['segment']}（{r['window'][0]}～{r['window'][1]}，{r['days']} 日）",
            "",
            "| 對象 | 有部位的日數 | 對母體超額日均 | t | 最大回撤 | 最長水下日數 |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
            f"| **C1（組合）** | {r['days']} | {pct(c['excess']['mean'])} | {num(c['excess']['t'])} "
            f"| {pct(c['curve']['max_drawdown'], 2)} | {c['underwater_days']} |",
            f"| 合成的母體（基準） | {r['days']} | — | — | "
            f"{pct(c['benchmark_curve']['max_drawdown'], 2)} | {c['benchmark_underwater_days']} |",
        ]
        for key, p in r["components"].items():
            lines.append(
                f"| {key} | {p['held_days']} | {pct(p['excess']['mean'])} | {num(p['excess']['t'])} "
                f"| {pct(p['max_drawdown'], 2)} | {p['underwater_days']} |"
            )
        lines += [
            "",
            f"組合年化報酬 {pct(c['curve']['annual'], 2)}、年化波動 {pct(c['curve']['volatility'], 2)}；"
            f"合成的母體年化報酬 {pct(c['benchmark_curve']['annual'], 2)}、年化波動 "
            f"{pct(c['benchmark_curve']['volatility'], 2)}。",
            "",
            "兩兩的日超額相關：",
            "",
            "| 成分 | 日數 | 相關係數 |",
            "| --- | ---: | ---: |",
        ]
        for p in r["pairs"]:
            lines.append(f"| {p['a']}–{p['b']} | {p['days']} | {num(p['correlation'])} |")
        lines += ["", "來源：", ""]
        for key, s in r["sources"].items():
            lines.append(
                f"- {key}：`{s['pr_assets']}`（{s['range'][0]}～{s['range'][1]}，"
                f"第一筆買進 {s['first_buy']}）"
            )
        lines.append("")
    return "\n".join(lines)


def main() -> None:
    started = time.monotonic()
    results = [segment(name) for name in SOURCES]
    elapsed = time.monotonic() - started
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "history.json").write_text(
        json.dumps(results, ensure_ascii=False, indent=2, default=str) + "\n",
        encoding="utf-8",
    )
    (OUT / "history.md").write_text(markdown(results, elapsed), encoding="utf-8")
    print(json.dumps({"elapsed_seconds": round(elapsed, 1)}))


if __name__ == "__main__":
    main()
