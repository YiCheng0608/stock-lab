"""Outbound content checks (#1465): what text may go to GitHub.

The core finds the text a way out would send and hands it to the checks
tools/ops/workflow.json outbound_checks names (docs/ops/WORKFLOW_CONFIG.md 出站內容檢查);
what each check looks for is the project's. The ways out: tools/ops/comment.sh (``check``
below), the CI PR gate (tools/ci/checks.py rule g, ``scan(text, "ci")``) and the
PreToolUse hook tools/ops/agent_guard.cjs, which loads the Node side of each check itself.

A check is tools/ops/<name>.py (and <name>.cjs for the hook) and gives
  NAME            what it looks for, in the reasons below
  REFUSAL         {way out: the reason on a hit}: "comment" (comment.sh), "ci" (rule g,
                  {kind} replaced by the pattern)
  hits(text)      [(line, kind)]: the line (1 and up) and the pattern's name, never the value
  mask(text)      optional: the text with the hit values masked (a project's evidence
                  masking may use it)

A guard fails closed: settings that cannot be read, a check that cannot be imported, lacks
a part, raises (sys.exit() too) or answers in another shape is a CheckError, and every way
out refuses the text (comment.sh exits 2 without gh, rule g fails). With no check set the
text goes out, and the reason NONE says so.

Usage:
  outbound.py check FILE   FILE as UTF-8 through every check (comment.sh). Exit 0 clean
                           (NONE on stderr when no check is set), 1 on a hit (FILE:LINE:
                           KIND on stderr, the checks' comment refusals on stdout), 2 when a
                           check cannot run or FILE cannot be read (the reason on stderr)

Only the standard library and Python 3.8: CI's PR gate imports it without the backend.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
NONE = "沒有設定出站內容檢查（tools/ops/workflow.json outbound_checks）"
# The ways out that run a check here; the hook's ("hook") is in the Node module.
WAYS = ("comment", "ci")
# What a check may raise or exit with: any of it refuses the text.
CHECK_ERRORS = (Exception, SystemExit)


class CheckError(Exception):
    """The checks cannot run; str() is the reason."""


def _reason(error: BaseException) -> str:
    return f"{type(error).__name__}: {error}"


def _import(name: str):
    """NAME from this directory, which joins sys.path only for the import."""
    added = str(HERE) not in sys.path
    if added:
        sys.path.insert(0, str(HERE))
    try:
        return importlib.import_module(name)
    finally:
        if added:
            sys.path.remove(str(HERE))


def names() -> list:
    """workflow.json outbound_checks; a CheckError when the settings cannot be read."""
    try:
        config = _import("workflow_config")
        return list(config.load()["outbound_checks"])
    except CHECK_ERRORS as e:
        raise CheckError(f"流程設定讀不到，無法知道要跑哪些出站內容檢查：{e}") from None


def load(name: str, way: str):
    """The check NAME with the parts WAY uses, or a CheckError. Only a module of this
    directory: a name that is not here is never one of the standard library."""
    if not (HERE / f"{name}.py").is_file():
        raise CheckError(f"出站內容檢查 {name} 不能用：{HERE.name}/{name}.py 不存在")
    try:
        module = _import(name)
    except CHECK_ERRORS as e:
        raise CheckError(f"出站內容檢查 {name} 載入失敗：{_reason(e)}") from None
    file = getattr(module, "__file__", None)
    if not file or Path(file).resolve().parent != HERE:
        raise CheckError(f"出站內容檢查 {name} 不是 {HERE.name} 底下的模組（{file}）")
    missing = []
    if not isinstance(getattr(module, "NAME", None), str) or not module.NAME:
        missing.append("NAME")
    refusal = getattr(module, "REFUSAL", None)
    if (
        not isinstance(refusal, dict)
        or not isinstance(refusal.get(way), str)
        or not refusal[way]
    ):
        missing.append(f"REFUSAL['{way}']")
    if not callable(getattr(module, "hits", None)):
        missing.append("hits")
    if missing:
        raise CheckError(f"出站內容檢查 {name} 缺少 {'、'.join(missing)}")
    return module


def checks(way: str) -> list:
    """Every configured check, loaded for WAY; [] when none is set."""
    return [load(name, way) for name in names()]


def run(check, text: str) -> list:
    """CHECK's hits of TEXT, or a CheckError when it raises or answers in another shape."""
    try:
        found = check.hits(text)
    except CHECK_ERRORS as e:
        raise CheckError(
            f"出站內容檢查 {check.__name__} 執行失敗：{_reason(e)}"
        ) from None
    good = isinstance(found, list) and all(
        isinstance(hit, tuple)
        and len(hit) == 2
        and isinstance(hit[0], int)
        and not isinstance(hit[0], bool)
        and hit[0] > 0
        and isinstance(hit[1], str)
        and hit[1]
        for hit in found
    )
    if not good:
        raise CheckError(
            f"出站內容檢查 {check.__name__} 的 hits() 回傳格式不對"
            "（要是 (行號, 樣式) 的 list）"
        )
    return found


def scan(text: str, way: str) -> list:
    """[(check, hits)] of every check that hits TEXT; [] when none does or none is set
    (outbound.NONE then: the caller says so). A CheckError when any cannot run."""
    found = []
    for check in checks(way):
        hits = run(check, text)
        if hits:
            found.append((check, hits))
    return found


def main(argv: list | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 2 or argv[0] != "check":
        print(__doc__.split("Usage:", 1)[1].rstrip(), file=sys.stderr)
        return 64
    name = argv[1]
    try:
        text = Path(name).read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as e:
        print(f"outbound: 讀不了 {name}：{e}", file=sys.stderr)
        return 2
    try:
        if not names():
            print(f"outbound: {NONE}", file=sys.stderr)
            return 0
        found = scan(text, "comment")
    except CheckError as e:
        print(f"outbound: {e}", file=sys.stderr)
        return 2
    if not found:
        return 0
    lines = [f"{name}:{line}: {kind}" for _, hits in found for line, kind in hits]
    print("\n".join(lines), file=sys.stderr)
    print("；".join(check.REFUSAL["comment"] for check, _ in found))
    return 1


if __name__ == "__main__":
    sys.exit(main())
