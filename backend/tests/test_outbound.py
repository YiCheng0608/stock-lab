"""tools/ops/outbound.py: the outbound content checks (#1465).

AC-3 for the CI PR gate (tools/ci/checks.py rule g) and the core comment.sh runs: a check
that is set but missing, fails to import, lacks a part, raises or answers in another shape
fails the rule (and ``outbound.py check`` exits 2); settings that cannot be read do too.
With no check set the rule passes and says 沒有設定出站內容檢查. comment.sh's own cases:
test_event_monitor.py (test_the_comment_tool_*outbound*); the hook's: agent_guard.test.cjs
(outbound checks).
"""

from __future__ import annotations

import itertools
import json
import sys
from pathlib import Path

import pytest

from test_event_sources import NODE, _node_load, _ops_copy, _py_load, _write

ROOT = Path(__file__).resolve().parents[2]
OPS = ROOT / "tools" / "ops"
sys.path.insert(0, str(OPS))
sys.path.insert(0, str(ROOT / "tools" / "ci"))
try:
    import checks
    import outbound
    import workflow_config
finally:
    sys.path.remove(str(OPS))
    sys.path.remove(str(ROOT / "tools" / "ci"))

RAW = "2618 觸及規則進場價 47.75（10:03 前後；10:02:41 成交 47.80）\n"
MASKED = RAW.replace("10:02:41 成交 47.80", "<時間> 成交 <價>")
GOOD = 'NAME = "x"\nREFUSAL = {"comment": "x", "ci": "x ({kind})"}\n'
# A fresh module name each time: a name imported once stays in sys.modules.
_names = (f"outbound_case_{n}" for n in itertools.count())


def rule_g(body: str) -> list[str]:
    errors = checks.pr_errors(body, ["docs/ROADMAP.md"], [], {"a" * 40: "x"})
    return [e for e in errors if e.startswith("g:")]


def test_the_configured_check_is_stock_labs_and_hits_as_before() -> None:
    assert outbound.names() == ["quote_guard"]
    errors = rule_g(RAW)
    assert errors == [
        "g: line 1 of the body has an unmasked Fugle quote (template:trade); "
        "mask it with tools/ops/quote_guard.py mask (docs/DATA_SOURCES.md 盤中報價)"
    ]
    assert rule_g(MASKED) == []


@pytest.fixture
def bad(tmp_path, monkeypatch):
    """Point the core at TMP_PATH and set one check there: (write(source), name)."""
    here = tmp_path.resolve()
    name = next(_names)
    monkeypatch.setattr(outbound, "HERE", here)
    monkeypatch.setattr(outbound, "names", lambda: [name])

    def write(source: str | None) -> str:
        if source is not None:
            (here / f"{name}.py").write_text(source, encoding="utf-8")
        return name

    yield write
    sys.modules.pop(name, None)


@pytest.mark.parametrize(
    ("source", "reason"),
    [
        (None, "不存在"),
        (
            "raise RuntimeError('boom at import')\n",
            "載入失敗：RuntimeError: boom at import",
        ),
        ("import sys\nsys.exit(3)\n", "載入失敗：SystemExit: 3"),
        ('NAME = "x"\ndef hits(text):\n    return []\n', "缺少 REFUSAL["),
        (
            'NAME = "x"\nREFUSAL = {"comment": "", "ci": ""}\n'
            "def hits(text):\n    return []\n",
            "缺少 REFUSAL[",
        ),
        (GOOD + "def hits(text):\n    raise ValueError('boom in hits')\n", "執行失敗"),
        (GOOD + "def hits(text):\n    return ['1: kind']\n", "回傳格式不對"),
        (GOOD + "def hits(text):\n    return [(0, 'kind')]\n", "回傳格式不對"),
        (GOOD + "def hits(text):\n    return None\n", "回傳格式不對"),
    ],
    ids=[
        "missing",
        "import-error",
        "exit",
        "lacks-part",
        "empty-refusal",
        "raises",
        "strings",
        "line-0",
        "none",
    ],
)
def test_a_check_that_cannot_run_fails_rule_g_and_the_cli(
    bad, tmp_path, source, reason, capsys
):
    name = bad(source)
    errors = rule_g(MASKED)
    assert len(errors) == 1 and "cannot run" in errors[0], errors
    assert name in errors[0] and reason in errors[0]
    body = tmp_path / "body.md"
    body.write_text(MASKED, encoding="utf-8")
    assert outbound.main(["check", str(body)]) == 2
    assert reason in capsys.readouterr().err


def test_a_good_check_from_elsewhere_hits_with_its_own_message(bad) -> None:
    bad(GOOD + "def hits(text):\n    return [(2, 'kind')] if 'x' in text else []\n")
    assert rule_g("a\nx\n") == ["g: line 2 of the body has x (kind)"]
    assert rule_g("a\n") == []


def test_settings_that_cannot_be_read_fail_rule_g(tmp_path, monkeypatch) -> None:
    broken = tmp_path / "workflow.json"
    broken.write_text("{ not json", encoding="utf-8")
    # Load the project rules from the real settings first: checks.project_rules() is
    # cached and fails closed on settings it cannot read (#1514), so without this the
    # test passed only when another test in the worker had filled the cache (#1546).
    # The broken settings then reach only the outbound checks, which this test is about.
    checks.project_rules()
    monkeypatch.setattr(workflow_config, "CONFIG", broken)
    errors = rule_g(MASKED)
    assert len(errors) == 1 and "流程設定讀不到" in errors[0], errors


def test_no_check_set_passes_and_says_so(monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.setattr(outbound, "names", lambda: [])
    assert rule_g(RAW) == []
    assert outbound.NONE in capsys.readouterr().err
    body = tmp_path / "body.md"
    body.write_text(RAW, encoding="utf-8")
    assert outbound.main(["check", str(body)]) == 0
    assert outbound.NONE in capsys.readouterr().err


def test_the_project_check_gives_every_part_each_way_out_uses() -> None:
    for way in outbound.WAYS:
        (check,) = outbound.checks(way)
        assert check.__name__ == "quote_guard"
        assert check.NAME and check.REFUSAL[way]
    assert "{kind}" in check.REFUSAL["ci"]
    assert callable(check.mask)


# The loaders' rules for outbound_checks (#1465 review suggestion 1), as test_event_sources.py
# pins them for event_sources: the same _modules check in workflow_config.py and .cjs.


def test_the_loaders_go_on_without_outbound_checks(tmp_path: Path) -> None:
    ops = _ops_copy(tmp_path)
    wc = _py_load(ops)
    assert wc.load()["outbound_checks"] == ["quote_guard"]
    assert "outbound_checks" not in wc.shell(wc.load())
    _write(ops, lambda d: d.pop("outbound_checks"))
    assert wc.load()["outbound_checks"] == []
    if NODE:
        assert json.loads(_node_load(ops).stdout)["outbound_checks"] == []


@pytest.mark.parametrize(
    "value",
    [
        "quote_guard",
        ["../x"],
        ["sub/quote_guard"],
        ["quote_guard.cjs"],
        ["quote_guard", "quote_guard"],
        None,
        [1],
    ],
    ids=["not-a-list", "parent", "path", "suffix", "twice", "null", "number"],
)
def test_the_loaders_refuse_a_bad_outbound_checks(tmp_path: Path, value) -> None:
    ops = _ops_copy(tmp_path)
    _write(ops, lambda d: d.update(outbound_checks=value))
    wc = _py_load(ops)
    with pytest.raises(wc.ConfigError, match="outbound_checks 要是模組名的陣列"):
        wc.load()
    if NODE:
        run = _node_load(ops)
        assert run.stdout.startswith("ERR ")
        assert "outbound_checks 要是模組名的陣列" in run.stdout
