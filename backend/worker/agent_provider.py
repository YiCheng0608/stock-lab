"""One provider per process. Pin the confirmed catalog, never guess a fallback."""

import argparse
import json
import os
import sys

CODEX_STORE = 'cli_auth_credentials_store="file"'
CODEX = {
    "opus": ("gpt-6.3-astra", "medium"),
    "sonnet": ("gpt-6.3-astra", "low"),
    "haiku": ("gpt-6.2-sol", "medium"),
}
PROVIDER = os.environ.get("STOCK_AGENT_PROVIDER", "claude")
if PROVIDER not in ("claude", "codex"):
    raise ValueError("STOCK_AGENT_PROVIDER must be claude or codex")


def cli_env() -> str:
    return f"STOCK_{PROVIDER.upper()}_CLI"


def cli_option() -> str:
    return f"--{PROVIDER}-cli"


def add_cli_argument(parser: argparse.ArgumentParser) -> None:
    """Only accept overrides for the selected provider, never silently ignore one."""
    parser.add_argument(
        cli_option(),
        "--llm-cli",
        dest="llm_cli",
        metavar="PATH",
        help=f"{PROVIDER} CLI，覆寫 {cli_env()}",
    )


def model_for(role: str) -> str:
    return CODEX[role][0] if PROVIDER == "codex" else role


def endpoint(role: str) -> str:
    if PROVIDER == "claude":
        return f"claude -p --model {role}"
    model, effort = CODEX[role]
    return f"codex exec --model {model} -c model_reasoning_effort={effort}"


def codex_args(role: str, schema: dict) -> list[str]:
    model, effort = CODEX[role]
    return [
        "exec",
        "--ephemeral",
        "--skip-git-repo-check",
        "--ignore-user-config",
        "--ignore-rules",
        "--sandbox",
        "read-only",
        "--json",
        "--disable",
        "shell_tool",
        "--disable",
        "apps",
        "--disable",
        "hooks",
        "--disable",
        "image_generation",
        "--disable",
        "multi_agent",
        "--disable",
        "plugins",
        "--disable",
        "view_image",
        "-c",
        "project_doc_max_bytes=0",
        "-c",
        'web_search="disabled"',
        "-c",
        CODEX_STORE,
        "--model",
        model,
        "-c",
        f'model_reasoning_effort="{effort}"',
        "--output-schema",
        json.dumps(schema, ensure_ascii=False),
        "-",
    ]


def codex_error(stdout: str, stderr: str) -> str:
    """Put terminal JSONL errors ahead of startup warnings in the 300-char run detail."""
    messages = []
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if not isinstance(event, dict) or event.get("type") not in (
            "error",
            "turn.failed",
        ):
            continue
        error = event.get("error", event)
        message = error.get("message") if isinstance(error, dict) else error
        if isinstance(message, str) and message.strip():
            messages.append(message)
    if not messages:
        return stderr or stdout
    return "\n".join(dict.fromkeys([*reversed(messages), stderr]))


def codex_output(stdout: str, model: str) -> str:
    """Adapt exec JSONL to the shared validator. Reject partial turns and tool calls."""
    answer = None
    usage = None
    for line in stdout.splitlines():
        event = json.loads(line)
        kind = event["type"]
        if event.get("model", model) != model:
            raise ValueError("unexpected model")
        if kind == "item.completed":
            item = event["item"]
            if item["type"] == "agent_message":
                answer = item["text"]
            elif item["type"] != "reasoning":
                raise ValueError("unexpected tool use")
        elif kind == "turn.completed":
            usage = event["usage"]
        elif kind == "turn.failed":
            raise ValueError("failed turn")
    if not answer or not usage:
        raise ValueError("incomplete turn")
    cached = usage.get("cached_input_tokens", 0)
    return json.dumps(
        {
            "structured_output": json.loads(answer),
            "modelUsage": {
                model: {
                    "inputTokens": usage["input_tokens"] - cached,
                    "cacheReadInputTokens": cached,
                    "outputTokens": usage["output_tokens"],
                }
            },
        },
        ensure_ascii=False,
    )


if __name__ == "__main__":
    role, effort = sys.argv[1:]
    if role not in CODEX or (effort and CODEX[role][1] != effort):
        sys.exit("unsupported Codex role or effort")
    print(*CODEX[role])
