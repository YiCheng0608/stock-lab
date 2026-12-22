"""Provider contract without a subscription, network, or Claude on PATH."""

import json
import os
import sys
from pathlib import Path
import subprocess

import pytest

from worker import agent_provider as agent, news_llm


# A fake catalog (#1738): never the real $CODEX_HOME. Three versions of each family whose
# first by priority is neither first nor last in the list nor in slug order (PR #1739
# review 7931720172 必修 1), plus a slug of neither family ranked first overall.
CATALOG = {
    "models": [
        {"slug": "gpt-9-terra", "priority": 0},
        {"slug": "gpt-6-astra", "priority": 4},
        {"slug": "gpt-6-sol", "priority": 7},
        {"slug": "gpt-7-astra", "priority": 1},
        {"slug": "gpt-7-sol", "priority": 3, "visibility": "hide"},
        {"slug": "gpt-8-astra", "priority": 2},
        {"slug": "gpt-8-sol", "priority": 5},
    ]
}


def _catalog(home: Path, catalog: object = CATALOG) -> None:
    text = catalog if isinstance(catalog, str) else json.dumps(catalog)
    (home / "models_cache.json").write_text(text, encoding="utf-8")


@pytest.mark.parametrize(
    "role,model,effort",
    [
        ("opus", "gpt-7-astra", "medium"),
        ("sonnet", "gpt-7-astra", "low"),
        ("haiku", "gpt-7-sol", "medium"),
    ],
)
def test_codex_exec(tmp_path, monkeypatch, role, model, effort):
    monkeypatch.setattr(agent, "PROVIDER", "codex")
    _catalog(tmp_path)
    for key in news_llm.API_KEY_ENV:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "must-not-pass")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "must-not-pass")
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "auth.json").write_bytes(b"fixture")
    fake = tmp_path / "codex.py"
    fake.write_text(
        """
import sys, json, os, pathlib
assert not any(v == "must-not-pass" for v in os.environ.values())
if sys.argv[-2:] == ["login", "status"]:
    print("Logged in using ChatGPT",file=sys.stderr)
    sys.exit(0)
assert not any("forced_login_method" in arg for arg in sys.argv)
assert sys.stdin.read() == "fixture"
assert "exec" in sys.argv and "--ephemeral" in sys.argv
assert sys.argv[sys.argv.index("--sandbox")+1] == "read-only"
path=pathlib.Path(sys.argv[sys.argv.index("--output-schema")+1])
assert json.loads(path.read_text(encoding="utf8"))["type"]=="object"
print(json.dumps({"type":"item.completed","item":{"type":"agent_message","text":'{"items":[]}'}}))
print(json.dumps({"type":"turn.completed","usage":{"input_tokens":10,"cached_input_tokens":2,"output_tokens":3}}))
""",
        encoding="utf8",
    )
    monkeypatch.setenv("STOCK_CODEX_CLI", json.dumps([sys.executable, str(fake)]))
    prefix, reason = news_llm.preflight()
    assert not reason
    args = news_llm.cli_arguments(role)
    assert args[args.index("--model") + 1] == model
    assert f'model_reasoning_effort="{effort}"' in args
    assert agent.model_for(role) == model
    result = news_llm.run_claude_cli("fixture", prefix + args)
    env = news_llm.parse_envelope(result)
    assert env["structured_output"] == {"items": []}
    actual, usage = news_llm._usage(env)
    assert (
        actual == model
        and usage["input_tokens"] == 8
        and usage["cache_read_input_tokens"] == 2
    )


def test_no_fallback(monkeypatch, tmp_path):
    monkeypatch.setattr(agent, "PROVIDER", "codex")
    for key in news_llm.API_KEY_ENV:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("STOCK_CODEX_CLI", raising=False)
    monkeypatch.setenv("PATH", str(tmp_path))
    monkeypatch.setenv("STOCK_CLAUDE_CLI", sys.executable)
    assert news_llm.preflight() == (None, "cli_not_found: codex")
    monkeypatch.setenv("OPENAI_API_KEY", "fake")
    assert news_llm.preflight() == (None, "api_key_env_refused")
    with pytest.raises(KeyError):
        news_llm.cli_arguments("other")
    for raw in (
        "{}",
        '{"type":"turn.failed"}',
        '{"type":"item.completed","item":{"type":"command_execution"}}',
    ):
        with pytest.raises((ValueError, KeyError)):
            agent.codex_output(raw, "test")


def test_codex_context(tmp_path):
    sid = "01234567-89ab-cdef-0123-456789abcdef"
    folder = tmp_path / "sessions/2026/12/15"
    folder.mkdir(parents=True)
    (folder / f"rollout-date-{sid}.jsonl").write_text(
        '{"type":"compacted"}\n{"type":"event_msg","payload":{"type":"token_count","info":{"last_token_usage":{"input_tokens":1234}}}}\n'
    )
    for op, n in [("context", 1234), ("compactions", 1)]:
        result = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).resolve().parents[2] / "tools/ops/session_cost.py"),
                op,
                "--session-id",
                sid,
            ],
            env={**os.environ, "CODEX_HOME": str(tmp_path), "STOCK_TRANSCRIPT": ""},
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0 and str(n) in result.stdout


@pytest.mark.parametrize(
    "provider,catalog,flags",
    [
        (
            "claude",
            CATALOG,
            "--model opus --effort xhigh --autocompact 400k --resume abc",
        ),
        (
            "codex",
            CATALOG,
            "--model gpt-7-astra -c model_reasoning_effort=medium resume abc",
        ),
        ("codex", None, "-c model_reasoning_effort=medium resume abc"),
        ("codex", {"models": []}, "-c model_reasoning_effort=medium resume abc"),
    ],
)
@pytest.mark.skipif(os.name == "nt", reason="POSIX executable fixture")
def test_coordinator(provider, catalog, flags, tmp_path):
    """#1738: Claude by alias; Codex the family's newest slug, none without a catalog."""
    codex = tmp_path / "codex-home"
    codex.mkdir()
    if catalog is not None:
        _catalog(codex, catalog)
    fake = tmp_path / provider
    fake.write_text('#!/bin/sh\necho "$*"\n')
    fake.chmod(0o755)
    script = Path(__file__).resolve().parents[2] / "tools/ops/coordinator_agent.sh"
    # coordinator_agent.sh reads the heartbeat and the retired list (#1676): a sandbox data
    # directory, never the real one.
    (tmp_path / "data" / "logs").mkdir(parents=True)
    result = subprocess.run(
        ["bash", str(script), "abc"],
        env={
            **os.environ,
            "STOCK_DATA_DIR": str(tmp_path / "data"),
            "STOCK_AGENT_PROVIDER": provider,
            "STOCK_PYTHON": sys.executable,
            "CODEX_HOME": str(codex),
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
        },
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == flags


def test_codex_quota_detail_precedes_noninteractive_warning():
    warning = "Noninteractive approval warning " * 20
    error = "You’ve hit your usage limit."
    events = [
        {"type": "thread.started", "thread_id": "abc"},
        {"type": "error", "message": "Retrying"},
        {"type": "turn.failed", "error": {"message": error}},
    ]
    detail = agent.codex_error("\n".join(map(json.dumps, events)), warning)
    result = news_llm.CliResult(1, "", detail)
    with pytest.raises(news_llm.LlmBatchError) as caught:
        news_llm.parse_envelope(result)
    assert caught.value.reason == "rate_limited"
    assert str(caught.value).startswith("rate_limited: " + error)
    assert agent.codex_error("", "Not logged in") == "Not logged in"


@pytest.mark.parametrize(
    "status",
    [
        "API key configured - ***",
        "Not logged in",
        "Unknown",
        "Logged in using ChatGPT\nAPI key configured",
    ],
)
def test_codex_refuses_uncertain_login(tmp_path, monkeypatch, status):
    monkeypatch.setattr(agent, "PROVIDER", "codex")
    for key in news_llm.API_KEY_ENV:
        monkeypatch.delenv(key, raising=False)
    auth = tmp_path / "auth.json"
    original = b'{"OPENAI_API_KEY":"synthetic"}'
    auth.write_bytes(original)
    fake = tmp_path / "check.py"
    fake.write_text(
        "import sys,pathlib\n"
        "if 'exec' in sys.argv: pathlib.Path(__file__).with_name('called').touch()\n"
        f"print({status!r}, file=sys.stderr)\n"
    )
    prefix = [sys.executable, str(fake)]
    monkeypatch.setenv("STOCK_CODEX_CLI", json.dumps(prefix))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    assert news_llm.preflight() == (None, "not_logged_in")
    result = news_llm.run_claude_cli("fixture", prefix + news_llm.cli_arguments())
    with pytest.raises(news_llm.LlmBatchError) as exc:
        news_llm.parse_envelope(result)
    assert exc.value.reason == "not_logged_in"
    assert not (tmp_path / "called").exists()
    assert auth.read_bytes() == original


def test_codex_no_default_or_unwritable_login(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    home = tmp_path / ".codex"
    home.mkdir()
    (home / "auth.json").write_bytes(b"fixture")
    monkeypatch.setattr(
        subprocess, "run", lambda *a, **kw: pytest.fail("unexpected CLI")
    )
    for env in ({}, {"CODEX_HOME": str(home)}, {"CODEX_HOME": "relative"}):
        assert not news_llm._codex_logged_in(["codex"], env)
    (tmp_path / "auth.json").write_bytes(b"fixture")
    monkeypatch.setattr(os, "access", lambda *a: False)
    assert not news_llm._codex_logged_in(["codex"], {"CODEX_HOME": str(tmp_path)})


@pytest.mark.parametrize(
    "catalog",
    [
        None,  # no file
        "not json",
        {"etag": "x"},  # no models
        {"models": "gpt-7-astra"},
        {"models": [{"slug": "gpt-7-sol", "priority": 1}]},  # no astra
        {"models": [{"slug": "gpt-7-astra"}]},  # no priority
        {"models": [{"slug": "gpt-7-astra", "priority": "1"}]},
        {"models": [{"slug": "gpt-7-astra; rm -rf ~", "priority": 1}]},
        # The family suffix with shell text or a space before it: only SLUG refuses
        # these, the slug that dispatch.sh types into a terminal (review 必修 2).
        {"models": [{"slug": "x;touch /tmp/p;-astra", "priority": 1}]},
        {"models": [{"slug": "gpt 7-astra", "priority": 1}]},
        {"models": [{"slug": "$(id)-astra", "priority": 1}]},
        {"models": [{"slug": "-astra", "priority": 1}]},
        {"models": [{"slug": "astra-gpt-7", "priority": 1}]},  # family not the suffix
    ],
)
def test_codex_without_catalog_family_runs_default(
    tmp_path, monkeypatch, capsys, catalog
):
    """#1738: no usable catalog entry, no --model; one stderr line names the reason and
    llm_model falls back to codex-default (exec --json names no model)."""
    monkeypatch.setattr(agent, "PROVIDER", "codex")
    monkeypatch.setattr(agent, "_reported", set())
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    if catalog is not None:
        _catalog(tmp_path, catalog)
    args = agent.codex_args("sonnet", {"type": "object"})
    assert "--model" not in args and 'model_reasoning_effort="low"' in args
    assert agent.model_for("sonnet") == agent.CODEX_DEFAULT
    err = capsys.readouterr().err.splitlines()
    assert len(err) == 1 and "running Codex's default model" in err[0]
    assert str(tmp_path / "models_cache.json") in err[0]


def test_codex_home_defaults_to_dot_codex(tmp_path, monkeypatch):
    monkeypatch.delenv("CODEX_HOME", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    (tmp_path / ".codex").mkdir()
    _catalog(tmp_path / ".codex")
    assert agent.codex_model("haiku") == "gpt-7-sol"


def _turn(*events: dict) -> str:
    done = [
        {"type": "item.completed", "item": {"type": "agent_message", "text": "{}"}},
        {"type": "turn.completed", "usage": {"input_tokens": 3, "output_tokens": 1}},
    ]
    return "\n".join(json.dumps(e) for e in [*events, *done])


def test_codex_output_model():
    """#1738: with --model an event naming another model is refused; without, the model
    an event names is recorded, else codex-default."""

    def recorded(stdout: str, model: str | None) -> str:
        return next(iter(json.loads(agent.codex_output(stdout, model))["modelUsage"]))

    assert recorded(_turn(), "gpt-7-astra") == "gpt-7-astra"
    assert recorded(_turn({"type": "x", "model": "gpt-7-astra"}), "gpt-7-astra")
    with pytest.raises(ValueError):
        agent.codex_output(_turn({"type": "x", "model": "gpt-6-astra"}), "gpt-7-astra")
    assert recorded(_turn(), None) == agent.CODEX_DEFAULT
    assert recorded(_turn({"type": "x", "model": "gpt-8-astra"}), None) == "gpt-8-astra"
    with pytest.raises(ValueError):
        agent.codex_output(
            _turn({"type": "x", "model": "gpt-8-astra"}, {"type": "y", "model": "z"}),
            None,
        )


@pytest.mark.skipif(os.name == "nt", reason="POSIX executable fixture")
def test_codex_exec_without_model_records_default(tmp_path, monkeypatch):
    """#1738: news_llm runs Codex without --model when the catalog is missing and keeps
    the turn, recording codex-default instead of refusing it."""
    monkeypatch.setattr(agent, "PROVIDER", "codex")
    for key in news_llm.API_KEY_ENV:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    (tmp_path / "auth.json").write_bytes(b"fixture")
    fake = tmp_path / "codex.py"
    fake.write_text(
        "import sys, json\n"
        "if sys.argv[-2:] == ['login', 'status']:\n"
        "    print('Logged in using ChatGPT', file=sys.stderr); sys.exit(0)\n"
        "assert '--model' not in sys.argv\n"
        "sys.stdin.read()\n"
        "message = {'type': 'agent_message', 'text': json.dumps({'items': []})}\n"
        "print(json.dumps({'type': 'item.completed', 'item': message}))\n"
        "usage = {'input_tokens': 4, 'output_tokens': 1}\n"
        "print(json.dumps({'type': 'turn.completed', 'usage': usage}))\n",
        encoding="utf8",
    )
    prefix = [sys.executable, str(fake)]
    monkeypatch.setenv("STOCK_CODEX_CLI", json.dumps(prefix))
    args = news_llm.cli_arguments("sonnet")
    env = news_llm.parse_envelope(news_llm.run_claude_cli("fixture", prefix + args))
    assert env["structured_output"] == {"items": []}
    assert news_llm._usage(env)[0] == agent.CODEX_DEFAULT


def test_endpoint_names_the_family(monkeypatch):
    monkeypatch.setattr(agent, "PROVIDER", "codex")
    assert agent.endpoint("haiku") == (
        "codex exec --model <sol newest> -c model_reasoning_effort=medium"
    )
