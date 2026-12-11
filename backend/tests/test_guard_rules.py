"""workflow.json guard_rules in the loaders (Issue #1499, docs/ops/WORKFLOW_CONFIG.md).

The hook (tools/ops/agent_guard.cjs) reads the project's compose rules from the module
guard_rules names; workflow_config.py and .cjs check the key by the same rule: one module
name, or null (or the key left out) for none. The hook's own failures (a module that is
missing, fails to load, lacks a part or throws) are in tools/ops/agent_guard.test.cjs
(project rules).
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from test_event_sources import NODE, OPS, _node_load, _ops_copy, _py_load, _write


def test_the_loaders_read_guard_rules(tmp_path: Path) -> None:
    ops = _ops_copy(tmp_path)
    wc = _py_load(ops)
    name = wc.load()["guard_rules"]
    assert name == "stock_lab_guard"
    assert (OPS / f"{name}.cjs").is_file()
    # The shell output leaves it out: bash has no use for it.
    assert "guard_rules" not in wc.shell(wc.load())
    if NODE:
        assert json.loads(_node_load(ops).stdout)["guard_rules"] == name


@pytest.mark.parametrize("change", ["left-out", "null"])
def test_the_loaders_go_on_without_guard_rules(tmp_path: Path, change: str) -> None:
    ops = _ops_copy(tmp_path)
    if change == "left-out":
        _write(ops, lambda d: d.pop("guard_rules"))
    else:
        _write(ops, lambda d: d.update(guard_rules=None))
    assert _py_load(ops).load()["guard_rules"] is None
    if NODE:
        assert json.loads(_node_load(ops).stdout)["guard_rules"] is None


@pytest.mark.parametrize(
    "value",
    [["stock_lab_guard"], "stock-lab", "../x", "sub/x", "x.cjs", "", 1, False],
    ids=["list", "dash", "parent", "path", "suffix", "empty", "number", "false"],
)
def test_the_loaders_refuse_a_bad_guard_rules(tmp_path: Path, value) -> None:
    ops = _ops_copy(tmp_path)
    _write(ops, lambda d: d.update(guard_rules=value))
    wc = _py_load(ops)
    with pytest.raises(wc.ConfigError, match="guard_rules 要是模組名"):
        wc.load()
    if NODE:
        run = _node_load(ops)
        assert run.stdout.startswith("ERR ") and "guard_rules 要是模組名" in run.stdout
