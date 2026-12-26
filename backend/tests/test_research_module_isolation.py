"""Each test file gets its own tools/research modules (#1713).

PR #1706's CI failed by collection order: test_forward_watch_cc3 loaded hold_grid,
which left same_pool_compare in sys.modules, and test_same_pool_compare, which reloads
portfolio_research, then got that same_pool_compare bound to the older one. Until
conftest's pytest_make_collect_report and pytest_runtest_protocol took them in, every
such file popped its modules by hand. Here an inner pytest runs that order on the real
tools, with this directory's conftest.py as its plugin: that order (a, b, c), and
test files that import from one another (q, s, z; test_quant_review imports
test_same_pool_compare), and a test file that loads a later one under a name of its own
(m, n; test_pool_gap_concentration loads test_rank_ablation, #1926).
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent
RESEARCH = TESTS.parents[1] / "tools" / "research"

LOADER = f"""
import importlib.util
import sys
from pathlib import Path

RESEARCH = Path({str(RESEARCH)!r})


def _tool(name):
    # As test_backtest_baseline._tool: a fresh run every time.
    spec = importlib.util.spec_from_file_location(name, RESEARCH / f"{{name}}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def research_names():
    prefix = RESEARCH.as_posix() + "/"
    return sorted(
        name
        for name, module in sys.modules.items()
        if (getattr(module, "__file__", None) or "").replace("\\\\", "/").startswith(prefix)
    )
"""

# Collected first: hold_grid brings same_pool_compare in, bound to this file's
# portfolio_research.
FILE_A = """
from _loader import _tool, research_names
import sys

pr = _tool("portfolio_research")
grid = _tool("hold_grid")


def test_a_runs_with_its_own_modules():
    assert sys.modules["portfolio_research"] is pr
    assert sys.modules["same_pool_compare"] is grid.sp
    assert grid.sp.pr is pr
"""

# Collected second: reloads portfolio_research, then takes same_pool_compare as
# test_same_pool_compare's _tool does, from sys.modules when it is there.
FILE_B = """
from _loader import _tool, research_names
import sys

AT_IMPORT = research_names()
pr = _tool("portfolio_research")
sp = sys.modules.get("same_pool_compare") or _tool("same_pool_compare")


def test_b_starts_without_another_files_modules():
    assert AT_IMPORT == []


def test_b_same_pool_compare_is_bound_to_its_portfolio_research():
    assert sp.pr is pr
    assert sys.modules["portfolio_research"] is pr
"""

# Collected last: sees no research module, at import or when its test runs.
FILE_C = """
from _loader import research_names

AT_IMPORT = research_names()


def test_c_sees_no_research_module():
    assert AT_IMPORT == []
    assert research_names() == []
"""

# Collected before test_s and imports from it (as test_quant_review from
# test_same_pool_compare): test_s is loaded here, and the two share its modules.
FILE_Q = """
import sys

from test_s import pr, sp


def test_q_runs_with_the_modules_of_the_file_it_imports():
    assert sys.modules["same_pool_compare"] is sp
    assert sys.modules["portfolio_research"] is pr
"""

# Loads its own; inspect.getsource finds a class's file through sys.modules.
FILE_S = """
import inspect
import sys

from _loader import _tool

pr = _tool("portfolio_research")
sp = _tool("same_pool_compare")


def test_s_runs_with_its_own_modules_after_another_file_imported_it():
    assert sys.modules["portfolio_research"] is pr
    assert sp.pr is pr
    assert "class Market" in inspect.getsource(pr.Market)
"""

# Collected after test_s and takes its objects without loading any of its own.
FILE_Z = """
import inspect
import sys

from test_s import sp


def test_z_runs_with_the_modules_of_a_file_collected_before_it():
    assert sys.modules["portfolio_research"] is sp.pr
    assert "class Market" in inspect.getsource(sp.pr.Market)
"""

# Collected before test_n and runs a copy of it under another name: pytest then runs
# test_n again, so there are two copies, each with research modules of its own.
FILE_M = """
import importlib.util
import sys
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "_n_base", Path(__file__).with_name("test_n.py")
)
base = importlib.util.module_from_spec(_spec)
sys.modules["_n_base"] = base
_spec.loader.exec_module(base)


def test_m_runs_with_the_modules_of_its_own_copy():
    assert sys.modules["portfolio_research"] is base.pr
"""

FILE_N = """
import sys

from _loader import _tool

pr = _tool("portfolio_research")


def test_n_runs_with_its_own_modules_after_another_file_ran_a_copy():
    assert sys.modules["portfolio_research"] is pr
    assert sys.modules["_n_base"].pr is not pr
"""

FILES = {
    "a": FILE_A,
    "b": FILE_B,
    "c": FILE_C,
    "m": FILE_M,
    "n": FILE_N,
    "q": FILE_Q,
    "s": FILE_S,
    "z": FILE_Z,
}


def test_research_modules_do_not_cross_test_files(tmp_path):
    inner = tmp_path / "inner"
    inner.mkdir()
    (inner / "_loader.py").write_text(LOADER, encoding="utf-8")
    for name, text in FILES.items():
        (inner / f"test_{name}.py").write_text(text, encoding="utf-8")
    env = {k: v for k, v in os.environ.items() if not k.startswith("STOCK_")}
    env.update(
        PYTHONPATH=os.pathsep.join([str(TESTS), str(TESTS.parent), str(inner)]),
        PYTEST_RUNS_DIR=str(tmp_path / "runs"),
        PYTHONIOENCODING="utf-8",
    )
    # -p conftest: this directory's conftest.py, the hooks under test, as a plugin.
    command = [sys.executable, "-B", "-m", "pytest", "-p", "no:cacheprovider", "-p"]
    command += ["conftest", "-q", "--rootdir", str(inner), "--confcutdir", str(inner)]
    command += ["--basetemp", str(tmp_path / "b")]
    command += [str(inner / f"test_{name}.py") for name in FILES]
    result = subprocess.run(
        command,
        cwd=inner,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=300,
    )
    assert result.returncode == 0, (
        "a test file saw another file's tools/research modules; "
        "backend/tests/conftest.py pytest_make_collect_report and "
        "pytest_runtest_protocol keep each file's own (#1713)\n"
        + result.stdout
        + result.stderr
    )
    assert "9 passed" in result.stdout, result.stdout
