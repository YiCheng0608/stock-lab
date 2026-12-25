"""tools/research/forward_gate.py: the 60-session gate's error rates (#1897)."""

import csv
import importlib.util
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]


def load():
    path = ROOT / "tools" / "research" / "forward_gate.py"
    spec = importlib.util.spec_from_file_location("forward_gate", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules["forward_gate"] = module
    spec.loader.exec_module(module)
    return module


fg = load()


def test_weights_count_only_the_batches_already_sold():
    trade, account = fg.weights(4, 2)
    # batches 1-2, 2-3 and 3-4 are sold; the first day is half invested
    assert trade == pytest.approx([1 / 3, 2 / 3, 2 / 3, 1 / 3])
    assert account == pytest.approx([1 / 8, 1 / 4, 1 / 4, 1 / 4])
    for days in fg.GATES:
        for hold in (5, 10, 20):
            assert sum(fg.weights(days, hold)[0]) == pytest.approx(hold)


def test_both_positive_against_the_closed_forms():
    for r in (-0.5, 0.0, 0.7):
        quarter = 0.25 + math.asin(r) / (2 * math.pi)
        assert fg.both_positive(0, 0, r) == pytest.approx(quarter, abs=1e-6)
    apart = fg.ND.cdf(0.4) * fg.ND.cdf(-0.3)
    assert fg.both_positive(0.4, -0.3, 0.0) == pytest.approx(apart, abs=1e-6)


def test_more_edge_and_more_days_pass_more_often():
    spec = fg.ZONES["trend"]["main"]
    rates = [fg.exact(60, 10, spec, ir, 0.0) for ir in fg.IRS]
    assert rates == sorted(rates)
    by_days = [fg.exact(days, 10, spec, 1.0, 0.0) for days in fg.GATES]
    assert by_days == sorted(by_days)


def test_the_simulation_agrees_with_the_formula_and_not_with_the_jobs():
    one = fg.simulate(4_000, 1)
    assert one == fg.simulate(4_000, 2)
    for (zone, name, days, ir, pool), rate in zip(fg.cells(), one, strict=True):
        spec = fg.ZONES[zone]
        formula = fg.exact(days, spec["hold"], spec[name], ir, pool)
        assert rate == pytest.approx(formula, abs=0.045)


def test_independent_batches_keep_the_invested_accounts_volatility():
    spec = {"pool": 0.2, "excess": 0.1, "corr": 0.0}
    shared = fg.moments(5_000, 5, spec)
    apart = fg.moments(5_000, 5, spec, shared=False)
    assert apart["var_x"] == pytest.approx(shared["var_x"], rel=0.01)
    assert apart["var_e"] == pytest.approx(shared["var_e"], rel=0.01)


def test_seen_history_needs_more_days_than_the_gate():
    found = fg.history(fg.ZONES["swing"], "main")
    chance = 1 - fg.ND.cdf(found["z"])
    assert 1 - (1 - chance) ** fg.HYPOTHESES == pytest.approx(found["wrong"])
    assert found["bonferroni"] == pytest.approx(3.52, abs=0.005)
    assert fg.GATES[-1] < found["seen_days"] < found["bonferroni_days"]
    assert found["unseen"][60]["folds_for_missed"] == 1


def test_measured_returns_no_mean_and_a_wrong_constant_is_named(tmp_path):
    for segment in ("explore", "used"):
        for zone in fg.ZONES.values():
            path = tmp_path / f"{segment}-{zone['file']}.csv"
            with path.open("w", encoding="utf-8", newline="") as handle:
                out = csv.writer(handle)
                out.writerow(["date", "list_candidates", "list_filled"])
                out.writerows([[1, 0.01, 0.03], [2, -0.01, -0.03], [3, 0.0, 0.0]])
    found = fg.measured(tmp_path)
    values = found["short"]["main"]
    assert set(values) == {"pool", "excess", "corr"}
    assert values["pool"] == pytest.approx(0.01 * math.sqrt(252))
    assert values["corr"] == pytest.approx(1.0)
    assert any(e.startswith("short main pool") for e in fg.parameter_errors(found))
    assert fg.main(["--daily", str(tmp_path)]) == 1


def test_the_report_marks_the_short_zone_as_hypothetical():
    text = fg.markdown(fg.compute(200, 1))
    assert "| 短線（假設性） |" in text and "| 短線 |" not in text
    assert text.count("## 誤放") == 2 and text.count("## 誤擋") == 2
