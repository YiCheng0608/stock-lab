"""#1478: a test does not derive its scratch file from a repo path constant.

``Path(str(research.EXCLUSIONS_PATH) + ".test")`` names one file in the repo for
every test that writes it; under CI's ``pytest -n $(nproc) --dist loadgroup``
(.github/workflows/ci.yml, #442) one test's ``finally`` deleted it while another
was still reading it.  A scratch copy goes under ``tmp_path``; a test that must
write beside the repo file is marked with ``xdist_group(SHARED_GROUP)``, so the
tests writing it run on one worker, one after another.
"""

from __future__ import annotations

import ast
from pathlib import Path

TESTS = Path(__file__).resolve().parent
SHARED_GROUP = "repo_scratch_files"
# Methods returning a sibling of the path they are called on.
SIBLING_METHODS = {"with_suffix", "with_name", "with_stem"}


def _is_path_constant(node: ast.AST) -> bool:
    """``X_PATH`` or ``module.X_PATH``: a module's fixed path (tools/research/…)."""
    name = (
        node.attr
        if isinstance(node, ast.Attribute)
        else node.id
        if isinstance(node, ast.Name)
        else ""
    )
    return name.endswith("_PATH")


def _derived_beside_constant(node: ast.AST) -> bool:
    # str(X_PATH) + "…" / f"{X_PATH}…"
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        for side in (node.left, node.right):
            if (
                isinstance(side, ast.Call)
                and isinstance(side.func, ast.Name)
                and side.func.id == "str"
                and len(side.args) == 1
                and _is_path_constant(side.args[0])
            ):
                return True
    if isinstance(node, ast.JoinedStr):
        return any(
            isinstance(v, ast.FormattedValue) and _is_path_constant(v.value)
            for v in node.values
        )
    # X_PATH.with_suffix(…) / .with_name(…) / .with_stem(…)
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr in SIBLING_METHODS
        and _is_path_constant(node.func.value)
    )


def _marks_shared_group(node: ast.AST | None) -> bool:
    """``pytest.mark.xdist_group(SHARED_GROUP)`` (or ``name=SHARED_GROUP``) inside ``node``."""
    if node is None:
        return False
    for call in ast.walk(node):
        if (
            isinstance(call, ast.Call)
            and isinstance(call.func, ast.Attribute)
            and call.func.attr == "xdist_group"
        ):
            values = [*call.args, *(k.value for k in call.keywords if k.arg == "name")]
            if any(
                isinstance(v, ast.Constant) and v.value == SHARED_GROUP for v in values
            ):
                return True
    return False


def scratch_beside_repo_constants(source: str) -> list[int]:
    """Lines deriving a path beside an ``*_PATH`` constant outside the shared group."""
    tree = ast.parse(source)
    pytestmark = next(
        (
            stmt.value
            for stmt in tree.body
            if isinstance(stmt, ast.Assign)
            and any(
                isinstance(t, ast.Name) and t.id == "pytestmark" for t in stmt.targets
            )
        ),
        None,
    )
    if _marks_shared_group(pytestmark):
        return []
    marked: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
        ) and any(_marks_shared_group(d) for d in node.decorator_list):
            marked.update(id(n) for n in ast.walk(node))
    return sorted(
        node.lineno
        for node in ast.walk(tree)
        if id(node) not in marked and _derived_beside_constant(node)
    )


def test_no_test_writes_a_scratch_file_beside_a_repo_path_constant():
    found = {
        path.name: lines
        for path in sorted(TESTS.glob("test_*.py"))
        if (lines := scratch_beside_repo_constants(path.read_text(encoding="utf-8")))
    }
    assert found == {}, (
        f"use tmp_path, or mark the test xdist_group({SHARED_GROUP!r}) (#1478): {found}"
    )


def test_the_check_finds_the_old_pattern_and_spares_the_marked_and_tmp_path():
    old = (
        "def test_a(tmp_path):\n"
        '    p = Path(str(research.EXCLUSIONS_PATH) + ".test")\n'
        '    q = research.EXCLUSIONS_PATH.with_suffix(".tmp")\n'
        '    r = Path(f"{EXCLUSIONS_PATH}.bak")\n'
        "    s = tmp_path / research.EXCLUSIONS_PATH.name\n"
    )
    assert scratch_beside_repo_constants(old) == [2, 3, 4]
    marked = (
        f"@pytest.mark.xdist_group({SHARED_GROUP!r})\n"
        "def test_a():\n"
        '    p = Path(str(research.EXCLUSIONS_PATH) + ".test")\n'
    )
    assert scratch_beside_repo_constants(marked) == []
    module = f"pytestmark = pytest.mark.xdist_group(name={SHARED_GROUP!r})\n" + old
    assert scratch_beside_repo_constants(module) == []
    other_group = old.replace("def test_a", '@pytest.mark.xdist_group("x")\ndef test_a')
    assert scratch_beside_repo_constants(other_group) == [3, 4, 5]
