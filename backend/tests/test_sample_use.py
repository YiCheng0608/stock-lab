"""tools/research/sample_use.py: the account of which history was read (#1897)."""

import copy
import importlib.util
import json
import sys
from datetime import date
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RESEARCH = ROOT / "tools" / "research"


def load():
    spec = importlib.util.spec_from_file_location(
        "sample_use", RESEARCH / "sample_use.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["sample_use"] = module
    spec.loader.exec_module(module)
    return module


su = load()
MANUAL = json.loads((RESEARCH / "sample_use.json").read_text(encoding="utf-8"))
EVIDENCE = (ROOT / "docs/spec/evidence.md").read_text(encoding="utf-8")
LEDGER = json.loads((RESEARCH / "explore_ledger.json").read_text(encoding="utf-8"))


def test_start_day_reads_a_date_a_month_a_quarter_and_the_nth_session():
    assert su.start_day("2014-12-26（說明）") == date(2014, 12, 26)
    assert su.start_day("2005-03 以後") == date(2005, 3, 1)
    assert su.start_day("2015Q1 起") == date(2015, 1, 1)
    assert su.start_day("2007-04-23 起第 246 個交易日") == date(2008, 4, 22)
    assert su.start_day("沒有寫") is None


def test_a_run_touches_the_segments_it_overlaps():
    end = date(2019, 12, 31)
    assert su.overlapping(date(2008, 1, 1), end) == ["pre", "explore"]
    assert su.overlapping(date(2014, 12, 5), end) == ["explore"]
    # an unknown start claims only the segment the run ends in
    assert su.overlapping(None, end) == ["explore"]


def test_every_ledger_entry_has_a_start_and_a_segment():
    rows = su.hypothesis_reads(LEDGER, EVIDENCE, MANUAL)
    assert len(rows) == len(LEDGER["entries"])
    assert [r["hypothesis"] for r in rows if r["start"] == su.UNKNOWN] == []
    assert all(r["segments"] for r in rows)


def test_a_round_with_its_own_cut_is_put_where_it_really_read():
    rows = su.hypothesis_reads(LEDGER, EVIDENCE, MANUAL)
    ba1 = [r for r in rows if r["hypothesis"] == "BA1"]
    assert [(r["stage"], r["segments"]) for r in ba1] == [
        ("exploration", ["validation"])
    ]


def test_the_ledger_and_the_status_table_must_agree():
    short = {"entries": LEDGER["entries"][1:]}
    with pytest.raises(su.AccountError):
        su.hypothesis_reads(short, EVIDENCE, MANUAL)


def test_a_quote_no_longer_in_its_source_is_refused():
    su.check_quotes(MANUAL, ROOT)
    changed = copy.deepcopy(MANUAL)
    changed["reads"][0]["quote"] = "文件裡沒有這句話"
    with pytest.raises(su.AccountError, match=changed["reads"][0]["name"]):
        su.check_quotes(changed, ROOT)


def test_a_change_to_a_quoted_document_runs_the_backend_tests(monkeypatch):
    """Else a pull request that only edits the document stays green (#1903)."""
    monkeypatch.syspath_prepend(str(ROOT / "tools" / "ci"))
    checks = importlib.import_module("stock_lab_checks")
    rows = [r for g in ("starts", "own_segments", "reads") for r in MANUAL[g]]
    documents = {r["source"] for r in rows if r["source"].startswith("docs/")}
    assert documents
    assert sorted(documents - checks.BACKEND_READ_FILES) == []


def test_a_zone_cannot_be_read_in_a_segment_the_tool_did_not_read():
    changed = copy.deepcopy(MANUAL)
    row = next(r for r in changed["reads"] if "zones" in r)
    row["zones"] = {"short": ["reserve"]}
    row["use"] = {"explore": "listed"}
    with pytest.raises(su.AccountError):
        su.check_quotes(changed, ROOT)


def test_a_tool_nobody_wrote_down_is_listed_as_unknown():
    tools = ["hold_grid", "read_db", "round58_research", "round580_research", "x"]
    found = su.unlisted_tools(MANUAL, tools, [58])
    # a round that is not in the ledger is not counted anywhere else
    assert found == dict.fromkeys(["round580_research", "x"], "沒有列進使用帳")


def test_judged_listed_and_input_are_counted_apart():
    result = su.account()
    for name, segment in result["segments"].items():
        rows = [r for r in MANUAL["reads"] if name in r["use"]]
        assert sum(segment["others"].values()) == len(rows)
        assert segment["unknown_runs"] == sum(r["runs"] is None for r in rows)


def test_the_zones_use_of_the_validation_segment():
    zones = su.account()["zones"]
    assert zones["short"]["use"]["validation"] == []
    assert {r["way"] for r in zones["trend"]["use"]["validation"]} == {"judged"}
    assert {r["way"] for r in zones["swing"]["use"]["validation"]} == {"listed"}


def test_folds_do_not_share_a_trade_with_their_training():
    result = su.account()
    previous = None
    for fold, (before, first, last) in zip(result["folds"], su.FOLDS, strict=True):
        cuts = [
            date.fromisoformat(fold["last_training_signal"][str(k)]) for k in su.HOLDS
        ]
        assert cuts == sorted(cuts, reverse=True) and cuts[0] < before < first <= last
        for k, cut in zip(su.HOLDS, cuts, strict=True):
            days = range(cut.toordinal() + 1, before.toordinal() + 1)
            assert sum(date.fromordinal(d).weekday() < 5 for d in days) == k
        assert previous is None or before == previous
        previous = last
        assert fold["hypotheses"] > 0  # none of the years is untouched


def test_the_report_is_the_same_twice(tmp_path):
    for name in ("a", "b"):
        assert su.main(["--out", str(tmp_path / name)]) == 0
    for name in ("sample_use.md", "sample_use.json"):
        assert (tmp_path / "a" / name).read_bytes() == (
            tmp_path / "b" / name
        ).read_bytes()
