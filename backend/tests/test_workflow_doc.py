"""The three sections read on every task, review and deploy keep the steps and stay short (#1857).

任務流程 and Review 與合併 of docs/WORKFLOW.md and 部署 of docs/RELEASE.md hold the commands,
their order, when to stop and who does it; what the scripts do inside, the measurements and the
rare exceptions are in docs/ops/WORKFLOW_REFERENCE.md behind a "遇到 X 時讀 Y" line. A rule below
is one nobody would look up in the reference, so its keyword must stay in its own section: a
later move or rewrite that takes one out turns its test red.
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
REFERENCE = "docs/ops/WORKFLOW_REFERENCE.md"

# section: (file, limit in UTF-8 bytes; #1857 AC-1). A new paragraph belongs in the reference;
# raising a limit is a change to this file, reviewed like any other.
SECTIONS: dict[str, tuple[str, int]] = {
    "任務流程": ("docs/WORKFLOW.md", 8_000),
    "Review 與合併": ("docs/WORKFLOW.md", 6_000),
    "部署": ("docs/RELEASE.md", 8_000),
}

# id: (section, keyword). Each keyword is in its section once.
REQUIRED: dict[str, tuple[str, str]] = {
    # 任務流程: 1 建單
    "ac-same-day": ("任務流程", "AC 要在合併或部署當天做得完"),
    "ac-wait-reason": ("任務流程", "寫「等待理由：<哪一種與說明>」"),
    "ac-wait-kinds": ("任務流程", "可以等的只有三種"),
    "ui-features": ("任務流程", "的 AC 固定加一條「更新對應的 [`features/*.md`]"),
    # 2 開工
    "dispatch-command": (
        "任務流程",
        "bash tools/ops/dispatch.sh <issue> <slug> --task-file <任務全文檔>",
    ),
    "dispatch-only": ("任務流程", "只用它開 worktree，Claude、Codex 都一樣"),
    "dispatch-exit-3": ("任務流程", "先 `orca terminal read`，不要重送"),
    "dispatch-exit-5": ("任務流程", "確認框只有使用者能選"),
    "dispatch-no-rerun": ("任務流程", "不重跑 `dispatch.sh`"),
    "dispatch-reference": (
        "任務流程",
        "遇到 exit 3、5、exit 1 但 worktree 已建、terminal 停在確認框",
    ),
    "start-comment": (
        "任務流程",
        "`回報：開工`（session、branch、HEAD、任務檔路徑、任務檔裡的 Issue 連結與 AC 數）",
    ),
    "start-compare": ("任務流程", "對不上就留言並通知工程師重讀"),
    "notify-engineer": (
        "任務流程",
        "必須對該工程師 terminal 送一句短通知並附留言連結",
    ),
    # 3 實作
    "only-needed-files": ("任務流程", "只改任務需要的檔案"),
    "shared-files": ("任務流程", "改動前先看是否有其他進行中的任務也在改"),
    "env-file": ("任務流程", "不讀、不搜、不複製、不改，要它的值時請使用者執行"),
    "env-in-container": ("任務流程", "也不印容器的環境變數"),
    "docker-names": (
        "任務流程",
        "compose project 用 `t<issue>` 或 `task-<issue>` 開頭",
    ),
    "no-prune": (
        "任務流程",
        "不跑 `docker image prune`、`docker builder prune`、`docker volume prune`、"
        "`docker system prune`",
    ),
    "basetemp": ("任務流程", "pytest 的 `--basetemp` 用它底下另一個子目錄"),
    "temp-dir-in-pr": ("任務流程", "列進 PR 本文"),
    # 4, 5
    "checks-before-pr": ("任務流程", "全部通過才開 PR"),
    "pr-template": ("任務流程", "先複製 [PR 模板](templates/pull-request.md)再填"),
    "pr-closes": ("任務流程", "`Closes #<issue>`，附驗證結果與截圖（前端）"),
    "memory-field": ("任務流程", "自己不改記憶目錄"),
    # 6 結案
    "close-master-green": ("任務流程", "合併後等 master CI 綠"),
    "close-promises": ("任務流程", "留言時依承諾的順序與時點清理"),
    "close-tick-ac": ("任務流程", "照 PR 的證據勾 Issue 的 AC"),
    "close-ac-promise": ("任務流程", "有一則寫出 `AC-<n>` 的[統籌承諾]"),
    "close-keep-first": (
        "任務流程",
        "要保留資源（worktree 外暫存、volume、image）時先讀",
    ),
    "close-compose-down": (
        "任務流程",
        "最後一點清掉 compose project，再於 `master` 管理 checkout 跑",
    ),
    "close-command": ("任務流程", "bash tools/ops/close_task.sh <issue>"),
    "close-memory": ("任務流程", "改記憶並同步 `MEMORY.md`"),
    "close-search": ("任務流程", "用一次 `gh search issues"),
    "close-second-time": ("任務流程", "有重複就是第二次，另建一張 `[任務]`"),
    "gate-verify": (
        "任務流程",
        "每個 gate 收尾、或每合併約 3 個 PR 後，統籌跑一次真資料驗證",
    ),
    "gate-audit": ("任務流程", "每個 gate 收尾時另跑一次 DB 深度審查"),
    "verify-bug-check": ("任務流程", "修的同一個 PR 要加一條會先失敗的檢查"),
    "nightly-red": ("任務流程", "master 每晚全套 CI 紅了，照 [master CI 紅]"),
    # Review 與合併
    "ci-green": ("Review 與合併", "PR 必須 CI 全綠"),
    "retarget-reopen": ("Review 與合併", "改 PR 的目標分支後要關掉再重開 PR"),
    "ac-every-pr": (
        "Review 與合併",
        "所有 PR：本文有「AC 逐條結果」這一區時，每一條 AC 都要有內容",
    ),
    "product-pr-body": (
        "Review 與合併",
        "本文要有 `Closes #<issue>`、「AC 逐條結果」這一區、`- 會過期的記憶：<內容>`",
    ),
    "high-risk-label": ("Review 與合併", "加 `independent-review` label"),
    "ac-evidence": (
        "Review 與合併",
        "AC 證據必須是命令與輸出、查詢結果或截圖連結，只寫「通過」不算",
    ),
    "review-guardrails": ("Review 與合併", "強制手段以「無（統籌 review」開頭的列"),
    "commit-keyword": ("Review 與合併", "commit 訊息不得有 closing keyword"),
    "mask-quotes": ("Review 與合併", "先用 `quote_guard.py mask` 遮好"),
    "screenshots": ("Review 與合併", "本文有圖片或 `pr-assets` 連結"),
    "big-pr": ("Review 與合併", "計數行數 ≥ 1,500，或估計 token ≥ 30,000"),
    "big-pr-command": ("Review 與合併", "git diff --numstat -M --diff-filter=d"),
    "big-pr-recheck": ("Review 與合併", "修完後的複核只看增量"),
    "big-pr-agent": (
        "Review 與合併",
        '`subagent_type: "general-purpose"`、`model: "opus"`、`effort: "xhigh"`',
    ),
    "big-pr-no-fork": ("Review 與合併", "不用 `fork`"),
    "check-findings": ("Review 與合併", "逐項讀程式後才寫 `review：` 留言"),
    "check-each-must-fix": ("Review 與合併", "每個必修只讀它引用的那段"),
    "check-suggestions": ("Review 與合併", "不擋合併的也讀過，挑值得的寫進建議"),
    "check-unread": (
        "Review 與合併",
        "沒看的檔與沒跑的測試自己看或以 `SendMessage` 續問",
    ),
    "review-first-line": ("Review 與合併", "``review：可合併，必修 0 項（head `<sha>`"),
    "review-first-line-fix": (
        "Review 與合併",
        "``review：必修 <N> 項，建議 <M> 項（head `<sha>`",
    ),
    "independent-review": (
        "Review 與合併",
        "改到 [`HIGH_RISK_PATHS`](../tools/ci/stock_lab_checks.py) 的 PR 加一次",
    ),
    "independent-one-comment": ("Review 與合併", "兩份都核對，只寫一則 `review：`"),
    "independent-fact": ("Review 與合併", "「這個變更安全是因為哪一個事實」"),
    "independent-names": ("Review 與合併", "資源名稱用 `t<pr>-review` 開頭"),
    "independent-cleanup": ("Review 與合併", "結束前自己清掉、不跑任何 `prune`"),
    "independent-task-text": ("Review 與合併", "任務文要寫進這三點"),
    "merge-commit": ("Review 與合併", "用 merge commit，不 squash／rebase"),
    "conflicts": ("Review 與合併", "衝突由 PR 作者在自己 branch 解決"),
    "update-branch": ("Review 與合併", "/update-branch -f expected_head_sha=<head>"),
    "master-red": ("Review 與合併", "修好前不合併其他 PR"),
    # 部署
    "deploy-ci": ("部署", "tag 所在 commit 自己的 CI 綠"),
    "deploy-wait-jobs": ("部署", "執行中就等那一輪跑完"),
    "deploy-morning": ("部署", "不在台北交易日 08:10:00～08:50:00"),
    "deploy-migration": ("部署", "tag 多了 migration 時先做[含 migration 的版本]"),
    "deploy-command": ("部署", "bash tools/ops/deploy.sh <tag> --operator"),
    "deploy-where": ("部署", "統籌在 `master` 管理 checkout 執行"),
    "deploy-checkout": ("部署", "不在發佈 checkout 裡跑"),
    "deploy-cli-pin": ("部署", "選項不會記住，釘版期間每次重跑都要再帶"),
    "deploy-cli-updated": (
        "部署",
        "主機更新了 CLI、沒有新 tag 時，以目前的 tag 重跑 `deploy.sh`",
    ),
    "deploy-cli-readback": ("部署", "換版後讀回下一輪新聞判讀的狀態與 `llm_model`"),
    "deploy-exit-1": ("部署", "依訊息處理後再跑"),
    "deploy-exit-3": ("部署", "修好原因後以同一個 tag 再跑"),
    "deploy-exit-4": ("部署", "手動補留言"),
    "deploy-db-behind": (
        "部署",
        "DB 落後就照[含 migration 的版本](#含-migration-的版本)做完，再以同一個 tag 重跑",
    ),
    "deploy-db-ahead": ("部署", "DB 超前就照[版本回退]"),
    "deploy-read-back": ("部署", "**讀回**：照[流程](#流程)第 4 步"),
}


def _section(text: str, heading: str) -> str:
    """The "## <heading>" section of text, up to the next "## "; "" when there is none."""
    start = text.find(f"\n## {heading}\n")
    if start < 0:
        return ""
    end = text.find("\n## ", start + 1)
    return text[start + 1 : end + 1 if end > 0 else None]


def _texts() -> dict[str, str]:
    paths = {path for path, _ in SECTIONS.values()} | {REFERENCE}
    return {path: (ROOT / path).read_text(encoding="utf-8") for path in paths}


def missing(texts: dict[str, str]) -> list[str]:
    """The ids of REQUIRED whose keyword is not in its section."""
    return [
        rule
        for rule, (where, keyword) in REQUIRED.items()
        if keyword not in _section(texts[SECTIONS[where][0]], where)
    ]


def too_long(texts: dict[str, str]) -> list[str]:
    return [
        where
        for where, (path, limit) in SECTIONS.items()
        if len(_section(texts[path], where).encode()) > limit
    ]


@pytest.mark.parametrize("where", list(SECTIONS))
def test_a_section_stays_within_its_byte_limit(where: str) -> None:
    """#1857 AC-1."""
    path, limit = SECTIONS[where]
    size = len(_section(_texts()[path], where).encode())
    assert 0 < size <= limit, (
        f"{path}「{where}」is {size:,} bytes, over {limit:,} (or missing): move what the steps "
        f"do not need to {REFERENCE}"
    )


@pytest.mark.parametrize("where", list(SECTIONS))
def test_a_section_over_its_limit_is_caught(where: str) -> None:
    texts = _texts()
    path, limit = SECTIONS[where]
    texts[path] = texts[path].replace(
        f"\n## {where}\n", f"\n## {where}\n" + "x" * limit
    )
    assert where in too_long(texts)


@pytest.mark.parametrize("rule", list(REQUIRED))
def test_a_required_rule_stays_in_the_steps(rule: str) -> None:
    """#1857 AC-2."""
    assert rule not in missing(_texts()), REQUIRED[rule]


@pytest.mark.parametrize("rule", list(REQUIRED))
def test_a_rule_taken_out_or_moved_to_the_reference_is_caught(rule: str) -> None:
    """The check is not vacuous: without its keyword a rule is missed, and the keyword in the
    reference does not count."""
    texts = _texts()
    where, keyword = REQUIRED[rule]
    path = SECTIONS[where][0]
    section = _section(texts[path], where)
    assert section.count(keyword) == 1
    texts[path] = texts[path].replace(section, section.replace(keyword, ""))
    assert rule in missing(texts)
    texts[REFERENCE] += keyword + "\n"
    assert rule in missing(texts)
