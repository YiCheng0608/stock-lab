"""hold_paired (#1832): window picking and the paired difference, on small
hand-made copies of #1697's grid.csv and rolling.csv."""

from __future__ import annotations

import csv
import hashlib
import importlib.util
import json
import sys
from datetime import date, timedelta
from pathlib import Path

import pytest

_PATH = Path(__file__).resolve().parents[2] / "tools/research/hold_paired.py"
_spec = importlib.util.spec_from_file_location("hold_paired", _PATH)
tool = importlib.util.module_from_spec(_spec)
sys.modules["hold_paired"] = tool
_spec.loader.exec_module(tool)


def windows(days: int, width: int) -> list[tuple[str, str]]:
    """The grid's windows: an end every 20 sessions, and the last session."""

    ends = list(range(width - 1, days, 20))
    if ends[-1] != days - 1:
        ends.append(days - 1)
    first = date(2015, 1, 1)
    return [
        tuple((first + timedelta(days=i)).isoformat() for i in (end + 1 - width, end))
        for end in ends
    ]


def rolling_rows(days: int = 250) -> list[dict[str, str]]:
    """Against TAIEX each K gains K/1000 a window; against the pool, minus it."""

    return [
        {"segment": segment, "pool": pool, "hold": str(hold), "variant": variant,
         "window": str(width), "start": start, "end": end,
         "excess_vs_pool": str(-hold / 1000), "excess_vs_taiex": str(hold / 1000)}
        for segment in tool.SEGMENTS
        for pool in tool.POOLS
        for hold in (1, *tool.HOLDS)
        for variant in ("top5", "pool")
        for width in tool.STRIDES
        for start, end in windows(days, width)
    ]  # fmt: skip


def grid_rows() -> list[dict[str, str]]:
    return [
        {"segment": segment, "pool": pool, "hold": str(hold), "variant": "top5",
         "independent": "12", "win_rate": "0.4321", "expectancy": "-0.00591",
         "max_drawdown": "-0.8169", "due": "100", "bought": "97",
         "fill_rate": "0.97", "limit_up": "2", "not_tradable": "1",
         "gone_before_buy": "0"}
        for segment in tool.SEGMENTS
        for pool in tool.POOLS
        for hold in tool.HOLDS
    ]  # fmt: skip


def document(win_rate: str = "43.2%") -> str:
    lines = []
    for segment in tool.SEGMENTS.values():
        for pool in tool.POOLS.values():
            lines += [f"**{segment}・{pool}**", ""]
            lines += ["| K | 勝率 | 淨期望 | 成交率 | 前 5 名最大回撤 |", "| --- |"]
            lines += [
                f"| {k} | {win_rate} | -0.59% | 97.0% | -81.69% |" for k in tool.HOLDS
            ]
            lines.append("")
    return "\n".join(lines)


def write_evidence(root: Path, rolling=None) -> Path:
    evidence = root / "1697"
    (evidence / "run").mkdir(parents=True)
    for name, rows in (("grid", grid_rows()), ("rolling", rolling or rolling_rows())):
        path = evidence / "run" / f"{name}.csv"
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    (evidence / "run/tables.json").write_text(
        json.dumps({"tool_commit": "abc", "definitions_sha256": "def"})
    )
    (evidence / "SHA256SUMS").write_text(
        "".join(
            f"{hashlib.sha256((evidence / n).read_bytes()).hexdigest()}  {n}\n"
            for n in tool.INPUTS
        )
    )
    return evidence


def test_the_segments_last_window_is_dropped_only_when_it_overlaps():
    found = windows(130, 60)  # ends 59, 79, 99, 119 and the last day, 129
    assert len(found) == 5
    assert tool.pick_windows(found, 3, 0) == [0, 3]
    assert tool.pick_windows(found, 3, 1) == [1]  # 129 starts at 70, 79 is taken
    assert tool.pick_windows(found, 3, 2) == [2]
    on_step = windows(140, 60)  # the last day is the 20-session step itself
    assert tool.pick_windows(on_step, 3, 1) == [1, 4]


def test_a_stride_that_overlaps_elsewhere_is_refused():
    with pytest.raises(tool.PairedError, match="overlap"):
        tool.pick_windows(windows(300, 60), 2, 0)


@pytest.mark.parametrize("width", tool.STRIDES)
def test_no_start_has_overlapping_windows(width):
    found = windows(1243, width)
    for offset in range(tool.STRIDES[width]):
        picked = [
            found[i] for i in tool.pick_windows(found, tool.STRIDES[width], offset)
        ]
        assert all(b[0] > a[1] for a, b in zip(picked, picked[1:]))


def test_summary_is_the_main_start_with_the_others_as_a_range():
    found = windows(240, 60)  # ten windows; the main start is 0, 3, 6, 9
    values = [0.04, 0.5, -0.9, -0.02, 0.5, -0.9, 0.0, 0.5, -0.9, 0.01]
    entry = tool.summarize(values, found, 3)
    assert entry["median"] == pytest.approx(0.005)
    assert entry["wins"] == 2  # exactly 0 is not a win
    assert entry["worst"] == -0.02
    assert (entry["worst_start"], entry["worst_end"]) == found[3]
    assert entry["median_without_first"] == 0.0
    assert (entry["median_low"], entry["median_high"]) == (-0.9, 0.5)
    assert (entry["win_share_low"], entry["win_share_high"]) == (0.0, 1.0)


def test_every_cell_is_paired_with_its_pools_baseline():
    found = tool.paired(rolling_rows())
    assert len(found) == 24
    assert sum(e["excess_vs_taiex"] is None for e in found) == 8  # the baselines
    for entry in found:
        assert entry["windows"] == (4 if entry["window"] == 60 else 2)
        assert entry["thin"]
        if entry["hold"] == entry["baseline"]:
            continue
        gain = (entry["hold"] - tool.BASELINE[entry["pool"]]) / 1000
        assert entry["excess_vs_taiex"]["median"] == pytest.approx(gain)
        assert entry["excess_vs_pool"]["median"] == pytest.approx(-gain)
        assert entry["excess_vs_taiex"]["wins"] == (entry["windows"] if gain > 0 else 0)
        assert entry["excess_vs_pool"]["wins"] == (entry["windows"] if gain < 0 else 0)


def test_ten_windows_are_enough():
    entries = tool.paired(rolling_rows(days=600))
    assert {(e["window"], e["windows"], e["thin"]) for e in entries} == {
        (60, 10, False),
        (120, 5, True),
    }


def test_different_windows_or_an_empty_value_are_refused():
    rows = rolling_rows()
    moved = [dict(r) for r in rows]
    next(r for r in moved if r["hold"] == "10" and r["variant"] == "top5")["start"] = (
        "2014-12-31"
    )
    with pytest.raises(tool.PairedError, match="same windows"):
        tool.paired(moved)
    empty = [dict(r) for r in rows]
    next(r for r in empty if r["hold"] == "10" and r["variant"] == "top5")[
        "excess_vs_pool"
    ] = ""
    with pytest.raises(tool.PairedError, match="empty"):
        tool.paired(empty)


def test_run_is_reproducible_and_checks_the_document(tmp_path):
    evidence = write_evidence(tmp_path)
    doc = tmp_path / "doc.md"
    doc.write_text(document(), encoding="utf-8")
    argv = ["--evidence", str(evidence), "--document", str(doc), "--out"]
    assert tool.main([*argv, str(tmp_path / "a")]) == 0
    assert tool.main([*argv, str(tmp_path / "b")]) == 0
    for name in ("summary.md", "paired.json"):
        assert (tmp_path / "a" / name).read_bytes() == (
            tmp_path / "b" / name
        ).read_bytes()
    text = (tmp_path / "a/summary.md").read_text(encoding="utf-8")
    assert text.startswith(f"**{tool.LABEL}**")
    assert "12/12 格相同" in text
    doc.write_text(document("43.3%"), encoding="utf-8")
    assert tool.main([*argv, str(tmp_path / "c")]) == 1


def test_changed_input_validation_rows_and_writing_into_evidence_are_refused(
    tmp_path, capsys
):
    evidence = write_evidence(tmp_path)
    assert tool.main(["--evidence", str(evidence), "--out", str(evidence / "x")]) == 2
    assert not (evidence / "x").exists()
    with (evidence / "run/rolling.csv").open("a") as handle:
        handle.write("\n")
    out = tmp_path / "out"
    assert tool.main(["--evidence", str(evidence), "--out", str(out)]) == 2
    assert "SHA256SUMS" in capsys.readouterr().err
    rows = rolling_rows()
    rows[0]["segment"] = "validation"
    other = write_evidence(tmp_path / "v", rows)
    assert tool.main(["--evidence", str(other), "--out", str(out)]) == 2
    assert "validation" in capsys.readouterr().err
    assert not out.exists()
