"""Provider contract without a subscription, network, or Claude on PATH."""

import json
import os
import sys
from pathlib import Path
import subprocess

import pytest

from worker import agent_provider as agent, news_llm


@pytest.mark.parametrize(
    "role,model,effort",
    [
        ("opus", "gpt-6.3-astra", "medium"),
        ("sonnet", "gpt-6.3-astra", "low"),
        ("haiku", "gpt-6.2-sol", "medium"),
    ],
)
def test_codex_exec(tmp_path, monkeypatch, role, model, effort):
    monkeypatch.setattr(agent, "PROVIDER", "codex")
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
    assert model in args and f'model_reasoning_effort="{effort}"' in args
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
    "provider,flags",
    [
        (
            "claude",
            "--model claude-opus-5-5 --effort xhigh --autocompact 400k --resume abc",
        ),
        ("codex", "--model gpt-6.3-astra -c model_reasoning_effort=medium resume abc"),
    ],
)
@pytest.mark.skipif(os.name == "nt", reason="POSIX executable fixture")
def test_coordinator(provider, flags, tmp_path):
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
