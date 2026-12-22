"""One provider per process. Roles name a model family; the CLI's newest version runs."""

import argparse
import json
import os
import re
import sys
from pathlib import Path

CODEX_STORE = 'cli_auth_credentials_store="file"'
# Role -> (Codex family, effort). The slug is chosen at run time (codex_model): the
# family's first entry by priority in $CODEX_HOME/models_cache.json (#1738).
CODEX = {
    "opus": ("astra", "medium"),
    "sonnet": ("astra", "low"),
    "haiku": ("sol", "medium"),
}
# llm_model when no --model went to Codex: exec --json names no model, so the version
# that ran is unknown (#1738).
CODEX_DEFAULT = "codex-default"
# A slug goes into argv and into the command dispatch.sh types into a terminal.
SLUG = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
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


def codex_home() -> Path:
    return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")


_reported: set[str] = set()


def codex_model(role: str) -> str | None:
    """The role's family, newest first by the cached catalog's priority; None leaves the
    choice to Codex (one stderr line per reason)."""
    family = CODEX[role][0]
    path = codex_home() / "models_cache.json"
    try:
        models = json.loads(path.read_text(encoding="utf-8"))["models"]
        ranked = [
            (entry["priority"], entry["slug"])
            for entry in models
            if isinstance(entry, dict)
            and isinstance(entry.get("slug"), str)
            and entry["slug"].endswith(f"-{family}")
            and SLUG.fullmatch(entry["slug"])
            and type(entry.get("priority")) is int
        ]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        reason = f"{path} unreadable ({type(exc).__name__})"
    else:
        if ranked:
            return min(ranked)[1]
        reason = f"no {family} model in {path}"
    if reason not in _reported:
        _reported.add(reason)
        print(f"codex: {reason}; running Codex's default model", file=sys.stderr)
    return None


def model_for(role: str) -> str:
    if PROVIDER == "claude":
        return role
    return codex_model(role) or CODEX_DEFAULT


def endpoint(role: str) -> str:
    if PROVIDER == "claude":
        return f"claude -p --model {role}"
    family, effort = CODEX[role]
    return f"codex exec --model <{family} newest> -c model_reasoning_effort={effort}"


def codex_args(role: str, schema: dict) -> list[str]:
    effort = CODEX[role][1]
    model = codex_model(role)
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
        *(["--model", model] if model else []),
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


def codex_output(stdout: str, model: str | None) -> str:
    """Adapt exec JSONL to the shared validator. Reject partial turns and tool calls.

    model is the --model sent, None when Codex chose: an event naming another model is
    rejected; without --model the model an event names is recorded, else CODEX_DEFAULT."""
    answer = None
    usage = None
    reported = None
    for line in stdout.splitlines():
        event = json.loads(line)
        kind = event["type"]
        if "model" in event:
            if not isinstance(event["model"], str) or event["model"] != (
                model or reported or event["model"]
            ):
                raise ValueError("unexpected model")
            reported = event["model"]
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
                model or reported or CODEX_DEFAULT: {
                    "inputTokens": usage["input_tokens"] - cached,
                    "cacheReadInputTokens": cached,
                    "outputTokens": usage["output_tokens"],
                }
            },
        },
        ensure_ascii=False,
    )


if __name__ == "__main__":
    # The shell launchers read "<slug> <effort>"; "-" for the slug means no --model.
    role, effort = sys.argv[1:]
    if role not in CODEX or (effort and CODEX[role][1] != effort):
        sys.exit("unsupported Codex role or effort")
    print(codex_model(role) or "-", CODEX[role][1])
