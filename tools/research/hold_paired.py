"""Holding 5, 10 and 20 sessions paired against the current baseline, on
non-overlapping 60/120-session windows (#1832, #1695 P0).

只列不判: a description of #1697's stored output, never a test.  No
hypothesis, no t or p value; the validation segment is refused.

The definitions are docs/spec/backtest_data.md「持有期配對比較」, fixed before
the first output (``DECISION``):

- baseline: short pool K=5, candidate pool K=20, the top 5 of each;
- pair: same pool, segment and window (same start and end), the K's window
  excess minus the baseline K's, against the pool and against TAIEX;
- windows: every 3rd (60 sessions) or 6th (120) window end from the segment's
  first; the segment's last window is off the 20-session step and is dropped
  when it overlaps the window one stride before it.

Reads ``<evidence>/run/{grid,rolling}.csv`` and ``tables.json`` after checking
``SHA256SUMS``; standard library only, no database.  The output carries no
clock, so a rerun is byte-identical.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import statistics
import sys
from pathlib import Path
from typing import Any, Mapping, Sequence

DECISION = (
    "https://github.com/YiCheng0608/stock-lab/issues/1832#issuecomment-7999550774"
)
LABEL = "只列不判，探索段與已用段都看過，不能當成樣本外證據。"
SEGMENTS = {"explore": "探索段", "used": "已用段"}
POOLS = {"short_pool": "短線池", "candidate_pool": "候選池"}
BASELINE = {"short_pool": 5, "candidate_pool": 20}
HOLDS = (5, 10, 20)
STRIDES = {60: 3, 120: 6}  # window length: window ends (20 sessions apart) per step
VARIANT = "top5"
MIN_WINDOWS = 10
THIN = "樣本不足"
MARKS = ("excess_vs_taiex", "excess_vs_pool")
INPUTS = ("run/grid.csv", "run/rolling.csv", "run/tables.json")

Window = tuple[str, str]  # start and end, ISO dates (they compare as text)


class PairedError(Exception):
    """The input does not allow the comparison as defined."""


def verify_inputs(evidence: Path) -> dict[str, str]:
    """{file: sha256} of ``INPUTS``, each equal to ``SHA256SUMS``."""

    listed = {}
    for line in (evidence / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        if line.strip():
            digest, name = line.split(maxsplit=1)
            listed[name.lstrip("*").removeprefix("./")] = digest
    out = {}
    for name in INPUTS:
        actual = hashlib.sha256((evidence / name).read_bytes()).hexdigest()
        if listed.get(name) != actual:
            raise PairedError(f"{name}: sha256 differs from SHA256SUMS")
        out[name] = actual
    return out


def read_rows(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.DictReader(handle))
    unknown = {row["segment"] for row in rows} - set(SEGMENTS)
    if unknown:
        raise PairedError(f"{path.name}: segment not allowed: {sorted(unknown)}")
    return rows


def pick_windows(windows: Sequence[Window], stride: int, offset: int) -> list[int]:
    """Indexes of every ``stride``-th window from ``offset``, none overlapping."""

    picked = list(range(offset, len(windows), stride))

    def overlaps(before: int, after: int) -> bool:
        return windows[after][0] <= windows[before][1]

    if (
        len(picked) > 1
        and picked[-1] == len(windows) - 1
        and overlaps(picked[-2], picked[-1])
    ):
        picked.pop()  # the segment's last day, off the 20-session step
    for before, after in zip(picked, picked[1:]):
        if overlaps(before, after):
            raise PairedError(f"windows overlap: {windows[before]} {windows[after]}")
    return picked


def series(
    rows: Sequence[Mapping[str, str]], segment: str, pool: str, hold: int, width: int
) -> dict[Window, Mapping[str, str]]:
    """The top-5 windows of one cell in date order."""

    want = (segment, pool, str(hold), VARIANT, str(width))
    chosen = [
        row
        for row in rows
        if tuple(row[k] for k in ("segment", "pool", "hold", "variant", "window"))
        == want
    ]
    out = {
        (row["start"], row["end"]): row
        for row in sorted(chosen, key=lambda r: r["end"])
    }
    if not out or len(out) != len(chosen):
        raise PairedError(f"rolling.csv: no or repeated windows for {want}")
    return out


def differences(
    mine: Mapping[Window, Mapping[str, str]],
    base: Mapping[Window, Mapping[str, str]],
    column: str,
) -> list[float]:
    """Mine minus the baseline, window by window (a fraction, not percent)."""

    if list(mine) != list(base):
        raise PairedError("the two holding periods do not have the same windows")
    out = []
    for window in base:
        pair = (mine[window][column], base[window][column])
        if "" in pair:
            raise PairedError(f"{column} is empty at {window}")
        # Rounded so an equal pair is 0 and not a float residue (not a win).
        out.append(round(float(pair[0]) - float(pair[1]), 12))
    return out


def summarize(
    values: Sequence[float], windows: Sequence[Window], stride: int
) -> dict[str, Any]:
    """The main start (the segment's first window), the same without its first
    window, and the range over every start (the main one included)."""

    starts = [
        picked
        for picked in (pick_windows(windows, stride, k) for k in range(stride))
        if picked
    ]
    main = starts[0]
    worst = min(main, key=lambda i: values[i])
    medians = [statistics.median(values[i] for i in picked) for picked in starts]
    shares = [sum(values[i] > 0 for i in picked) / len(picked) for picked in starts]
    rest = [values[i] for i in main[1:]]
    return {
        "median": medians[0],
        "worst": values[worst],
        "worst_start": windows[worst][0],
        "worst_end": windows[worst][1],
        "wins": sum(values[i] > 0 for i in main),
        "median_without_first": statistics.median(rest) if rest else None,
        "median_low": min(medians),
        "median_high": max(medians),
        "win_share_low": min(shares),
        "win_share_high": max(shares),
    }


def paired(rows: Sequence[Mapping[str, str]]) -> list[dict[str, Any]]:
    """One entry per segment × pool × window length × K."""

    out = []
    for segment in SEGMENTS:
        for pool, base_hold in BASELINE.items():
            for width, stride in STRIDES.items():
                base = series(rows, segment, pool, base_hold, width)
                windows = list(base)
                count = len(pick_windows(windows, stride, 0))
                for hold in HOLDS:
                    entry: dict[str, Any] = {
                        "segment": segment,
                        "pool": pool,
                        "window": width,
                        "hold": hold,
                        "baseline": base_hold,
                        "windows": count,
                        "thin": count < MIN_WINDOWS,
                    }
                    mine = series(rows, segment, pool, hold, width)
                    for mark in MARKS:
                        values = differences(mine, base, mark)
                        entry[mark] = (
                            None
                            if hold == base_hold
                            else summarize(values, windows, stride)
                        )
                    out.append(entry)
    return out


def grid_cells(rows: Sequence[Mapping[str, str]]) -> list[Mapping[str, str]]:
    cells = {
        (r["segment"], r["pool"], int(r["hold"])): r
        for r in rows
        if r["variant"] == VARIANT
    }
    try:
        return [cells[s, p, k] for s in SEGMENTS for p in POOLS for k in HOLDS]
    except KeyError as error:
        raise PairedError(f"grid.csv: no row for {error}") from None


def pct(value: float | str, digits: int = 2) -> str:
    return f"{float(value) * 100:.{digits}f}%"


def points(value: float | None) -> str:
    return "無" if value is None else f"{value * 100:+.2f}"


# grid.csv column: (the document's column, its digits)
DOC_COLUMNS = {
    "win_rate": ("勝率", 1),
    "expectancy": ("淨期望", 2),
    "max_drawdown": ("前 5 名最大回撤", 2),
    "fill_rate": ("成交率", 1),
}


def compare_document(
    text: str, cells: Sequence[Mapping[str, str]]
) -> list[dict[str, Any]]:
    """AC-3: each cell against the published table (「**段・池**」 headings)."""

    published: dict[tuple[str, str, str], dict[str, str]] = {}
    title, header = None, None
    for line in text.splitlines():
        if line.startswith("**") and line.endswith("**") and "・" in line:
            title, header = tuple(line.strip("*").split("・")), None
        elif line.startswith("#"):
            title = None
        elif title and line.startswith("|"):
            values = [v.strip() for v in line.strip("|").split("|")]
            if header is None:
                header = values
            elif len(title) == 2 and header[0] == "K" and values[0].isdigit():
                published[title[0], title[1], values[0]] = dict(zip(header, values))
    out = []
    for cell in cells:
        key = (SEGMENTS[cell["segment"]], POOLS[cell["pool"]], cell["hold"])
        row = published.get(key)
        if row is None:
            raise PairedError(f"document: no row for {key}")
        mine = {doc: pct(cell[c], d) for c, (doc, d) in DOC_COLUMNS.items()}
        theirs = {doc: row[doc] for doc, _ in DOC_COLUMNS.values()}
        out.append(
            {"cell": key, "grid": mine, "document": theirs, "same": mine == theirs}
        )
    return out


def table(header: Sequence[str], rows: Sequence[Sequence[Any]]) -> list[str]:
    return [
        "| " + " | ".join(str(v) for v in line) + " |"
        for line in (header, ["---"] * len(header), *rows)
    ]


def markdown(
    cells: Sequence[Mapping[str, str]],
    pairs: Sequence[Mapping[str, Any]],
    source: Mapping[str, Any],
    hashes: Mapping[str, str],
    checks: Sequence[Mapping[str, Any]] | None,
) -> str:
    lines = [
        f"**{LABEL}**",
        "",
        f"- 定義：{DECISION}",
        f"- 輸入的 `tool_commit` `{source['tool_commit']}`、"
        f"`definitions_sha256` `{source['definitions_sha256']}`",
        *(f"- `{name}` sha256 `{digest}`" for name, digest in hashes.items()),
        "",
        "### 表一：每個持有期（整段，前 5 名）",
        "",
    ]
    lines += table(
        ["段", "池", "K", "獨立樣本", "勝率", "淨期望", "最大回撤", "應買", "買進"]
        + ["成交率", "鎖漲停", "停牌或無日線", "買進前已過最後一根"],
        [
            [SEGMENTS[c["segment"]], POOLS[c["pool"]]]
            + [
                c["hold"]
                + ("（基準）" if BASELINE[c["pool"]] == int(c["hold"]) else "")
            ]
            + [c["independent"], pct(c["win_rate"], 1), pct(c["expectancy"])]
            + [pct(c["max_drawdown"]), c["due"], c["bought"], pct(c["fill_rate"], 1)]
            + [c["limit_up"], c["not_tradable"], c["gone_before_buy"]]
            for c in cells
        ],
    )
    names = {
        "excess_vs_taiex": "對加權指數（＝兩個持有期的淨報酬差）",
        "excess_vs_pool": "對同池（只看排序的貢獻）",
    }
    for mark, name in names.items():
        lines += ["", f"### 表二：配對差，{name}，百分點", ""]
        body = []
        for p in pairs:
            head = [SEGMENTS[p["segment"]], POOLS[p["pool"]], p["window"]]
            note = THIN if p["thin"] else ""
            s = p[mark]
            if s is None:
                body.append(
                    [*head, f"{p['hold']}（基準）", p["windows"], *["—"] * 6, note]
                )
                continue
            body.append(
                [*head, f"{p['hold']}−{p['baseline']}", p["windows"]]
                + [points(s["median"])]
                + [f"{points(s['worst'])}（{s['worst_start']}～{s['worst_end']}）"]
                + [f"{s['wins']}/{p['windows']}", points(s["median_without_first"])]
                + [f"{points(s['median_low'])}～{points(s['median_high'])}"]
                + [f"{pct(s['win_share_low'], 0)}～{pct(s['win_share_high'], 0)}", note]
            )
        lines += table(
            ["段", "池", "窗", "K", "不重疊窗", "中位數", "最差窗", "贏的窗"]
            + ["拿掉第一個窗的中位數", "各起點中位數", "各起點贏的比例", "標示"],
            body,
        )
    if checks is not None:
        same = sum(c["same"] for c in checks)
        lines += ["", f"### 和現有的表對照：{same}/{len(checks)} 格相同", ""]
        lines += table(
            [
                "格",
                *(f"{doc}（grid／文件）" for doc, _ in DOC_COLUMNS.values()),
                "相同",
            ],
            [
                ["・".join(c["cell"][:2]) + f" K＝{c['cell'][2]}"]
                + [f"{c['grid'][d]}／{c['document'][d]}" for d in c["grid"]]
                + ["是" if c["same"] else "否"]
                for c in checks
            ],
        )
    return "\n".join(lines) + "\n"


def run(evidence: Path, out: Path, document: Path | None = None) -> bool:
    """Write ``summary.md`` and ``paired.json``; False when the document's
    table differs from ``grid.csv``."""

    if out.resolve().is_relative_to(evidence.resolve()):
        raise PairedError("--out is inside the evidence directory (read only)")
    hashes = verify_inputs(evidence)
    source = json.loads((evidence / "run/tables.json").read_text(encoding="utf-8"))
    cells = grid_cells(read_rows(evidence / "run/grid.csv"))
    pairs = paired(read_rows(evidence / "run/rolling.csv"))
    checks = None
    if document is not None:
        checks = compare_document(document.read_text(encoding="utf-8"), cells)
    out.mkdir(parents=True, exist_ok=True)
    (out / "summary.md").write_text(
        markdown(cells, pairs, source, hashes, checks), encoding="utf-8"
    )
    result = {
        "label": LABEL,
        "decision": DECISION,
        "inputs": hashes,
        "tool_commit_of_inputs": source["tool_commit"],
        "grid": cells,
        "paired": pairs,
        "document_check": checks,
    }
    (out / "paired.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    return checks is None or all(c["same"] for c in checks)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--evidence", type=Path, required=True, help="evidence/1697")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--document", type=Path, help="backtest_data.md, for AC-3")
    args = parser.parse_args(argv)
    try:
        same = run(args.evidence, args.out, args.document)
    except (PairedError, OSError) as error:
        print(f"hold_paired: {error}", file=sys.stderr)
        return 2
    if not same:
        print("hold_paired: grid.csv differs from the document", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
