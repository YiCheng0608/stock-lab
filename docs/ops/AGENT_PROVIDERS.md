<!-- owns: 代理供應者切換、模型映射、Codex 登入與回退 -->
# 切換 Claude 與 Codex

每個程序啟動前選 `STOCK_AGENT_PROVIDER=claude`（未設定時的預設值）或 `codex`。統籌、工程師、主機上的 worker、scheduler 可以分開選。只有選到的 CLI 需要登入。模型或權限不符時先停下來查，禁止換模型、換供應者或改用 API 金鑰重試。

## 模型與工作

| 原角色 | 工作 | Codex 家族 | effort |
| --- | --- | --- | --- |
| opus | 統籌、預設工程師、獨立 review、研究提示提案 | `astra` | `medium` |
| sonnet | 新聞、候選說明、題材、早盤、持有及短線名單 | `astra` | `low` |
| haiku | 指定輕量子任務 | `sol` | `medium` |

以 [agent_provider.py](../../backend/worker/agent_provider.py) 為準。只指定家族、不寫死版本（#1738）：每次呼叫讀 `$CODEX_HOME/models_cache.json`（未設 `CODEX_HOME` 時是 `~/.codex`；容器內是掛進來的 `STOCK_CODEX_HOME`），在 `models[]` 裡取 `slug` 以 `-<家族>` 結尾（不看 `visibility`）、`priority` 最小的那個帶給 `--model`。清單讀不到或沒有該家族時不帶 `--model`，由 Codex 用它的預設模型，stderr 記一行原因，`llm_model` 記 `codex-default`。`codex exec --json` 的事件沒有 model 欄位（codex-cli 0.179.0 實測），所以 `llm_model` 記的是選到的 slug，不是 Codex 回報的值；日後事件帶了 model，有帶 `--model` 時必須相同，沒帶時記事件的值。家族最新版若不支援表內的 effort，Codex 模式的呼叫會失敗（目前清單的 astra、sol 都支援 `low`／`medium`；升級後可核對 `supported_reasoning_levels[].effort`）。Claude 只寫別名 `opus`／`sonnet`／`haiku`，由 CLI 解析成它所知的最新版，effort 依各入口原本的設定。別名對到哪一版由執行的 CLI 版本決定：容器裡的排程看 image 裝的 CLI，部署時 `deploy.sh` 讓它跟主機同一版（Codex 也是；[RELEASE「部署」](../RELEASE.md#部署)的「CLI 版本」，#1740），要換到新版就更新主機的 CLI、以目前的 tag 重跑 `deploy.sh`，要回退就用它的 `--claude-code-version`、`--codex-version`；[backend/Dockerfile](../../backend/Dockerfile) 的兩個 ARG 只是 CI 與本機 build 的預設（同一個 `sonnet`，舊版 CLI 會停在舊版模型，[#1738](https://github.com/YiCheng0608/stock-lab/issues/1738#issuecomment-7931350741)）；主機上的統籌與工程師看主機安裝的 `claude`。不要把 Claude 統籌的 xhigh、400k 或 Claude 專用參數傳給 Codex。

## 主機、統籌與子任務

1. 在 Orca terminal 可見的 PATH 安裝所選 CLI。Codex 用 `npm install -g @openai/codex@0.179.0`，由使用者執行 `codex login` 選 ChatGPT，用 `codex login status` 確認。Claude 依原流程登入。登入和變更帳戶由使用者操作。Git、gh、Node、Bash、Python、Orca 及索引 CLI 仍依 [LOCAL](LOCAL.md)。
2. 統籌遵守[開啟命令](COORDINATOR_REFERENCE.md#開啟命令)的唯一心跳與換手程序。Orca 新開的 shell 未必繼承目前 terminal 的變數，`--command` 要明寫 `STOCK_AGENT_PROVIDER=codex bash tools/ops/coordinator_agent.sh`。恢復同一供應者的對話就在後面加 session id。Windows 使用 Git Bash。不得跨供應者 resume。
3. `dispatch.sh 123 slug --task-file /path/task.md --provider codex --model opus`。開 worktree 只走 dispatch.sh，Codex 統籌也一樣（[AGENTS「任務生命週期」](../../AGENTS.md#任務生命週期)第 2 步）。省略 provider 繼承統籌設定，省略模型選 opus。Codex 接受表內角色，顯式 effort 必須符合表格。任務檔維持唯讀，無須授予整個任務目錄寫入權。遇到信任、登入、權限選單由使用者判斷。Codex resume 用 `codex --model <解析到的 slug> -c model_reasoning_effort=<強度> resume <id>`（slug 用容器外的 Python 3.12（[LOCAL](LOCAL.md#工具)，macOS 是 `python3.12`）跑 `backend/worker/agent_provider.py opus medium` 印出的第一欄，`-` 表示不帶 `--model`） 並保留原本的 provider 和 COMPOSE_PROJECT_NAME。
4. 子任務與獨立 review 照同一張表選模型與強度。使用 Codex 時以獨立 Orca terminal 開啟同一 worktree，review 用 `STOCK_AGENT_PROVIDER=codex codex --sandbox read-only --model <解析到的 slug> -c model_reasoning_effort=medium`（slug 同第 3 點，`-` 就不帶 `--model`），送[審查模板](../templates/review-task.md)，用 Orca 回傳結果。沒有 Claude 的 Agent、Read、SendMessage、Monitor 或斜線命令時，以讀檔、Orca 訊息及既有巡邏和事件佇列完成對應工作。專案技能直接讀 `.claude/skills/<名稱>/SKILL.md`，不需 Claude 程式。
5. 在每個信任的 checkout 檢視並啟用 [Codex hooks](../../.codex/hooks.json)，用 `/hooks` 確認，勿略過信任流程。未載入守衛前不得無人值守。PreToolUse 處理 Bash、apply_patch（含移動目的地）及索引 MCP，PreCompact 記次，UserPromptSubmit、Stop、SessionEnd 寫工程師狀態。Codex 沒有 Claude StopFailure 的等價回報，異常離線仍須核對 Orca 狀態。Stop 以成功的 gh 留言為準。派工框架另要求 worker_done 時照派工指令回報。
6. 主機腳本支援 `CODEX_THREAD_ID`，缺少時用 `--session-id`。巡邏讀 `$CODEX_HOME/sessions/YYYY/MM/DD/rollout-*-<id>.jsonl` 的 token_count、compacted，也可指定 `STOCK_TRANSCRIPT`。Codex 的 input_tokens 已含快取。成本表沿用相對權重，不能當帳單。Codex 不清 Claude scratchpad，不清 Codex 登入及歷史。共用記憶可指定 `STOCK_MEMORY_DIR`，Codex 需自行讀取。只有未設定且沒有 Claude 預設記憶目錄時才略過該目錄檢查。

## 排程與手動執行

主機先 export provider，原本的 `python -m worker.cli`、`serve`、`job` 和 `tools/research/prompt_proposal.py` 指令不變。CLI 路徑或 JSON argv 前綴分別用 `STOCK_CODEX_CLI` 或 `STOCK_CLAUDE_CLI`。`serve`、`job`、`premarket-ai`、`ai-list`、`ai-short` 可用 `--llm-cli PATH` 覆寫所選 CLI 的路徑，亦可用對應的 `--codex-cli` 或 `--claude-cli`。若旗標與供應者不符，啟動前即拒絕，避免誤用 PATH 上的真實登入。批次拒收 OPENAI_API_KEY、CODEX_API_KEY、ANTHROPIC_API_KEY、ANTHROPIC_AUTH_TOKEN。Codex 批次必須明確設定 `CODEX_HOME` 為獨立的絕對路徑，不接受個人預設目錄、config.toml 或連結的 auth.json，不放 MCP、技能或自訂指令。預檢和每次 exec 前以檔案模式檢查登入狀態與可寫權限，只有明確的 ChatGPT 登入才放行，拒絕時回報 `not_logged_in`，不記錄登入輸出。新聞與候選說明會將遭拒的第一個可執行批次留在 `pending`，停止後續批次，未執行的批次不計入呼叫也不保存推論原文。暫存工作目錄、唯讀沙箱、停用 shell、外掛、hooks 與網搜，stdin 送提示，JSONL 結果套用原有 schema 與業務驗證。登入失敗、額度、逾時沿用各工作既有失敗策略。切換不改提示版本、歷史結果或去重規則，不觸發補跑。

容器保留兩個 CLI。使用者在 repo 外建專用、限本人存取、容器 app 可寫的目錄，設 `STOCK_CODEX_HOME` 為其絕對路徑。在主機用 `CODEX_HOME="$STOCK_CODEX_HOME" codex -c 'cli_auth_credentials_store="file"' login` 登入並確認採檔案憑證，勿將整份個人設定掛進容器。容器需要寫入權以更新登入。不要讀、列印或提交憑證。使用 Codex 的 compose 指令保留原專案名稱、env file 和其他參數，加上 `-f docker-compose.yml -f docker-compose.codex.yml`。覆寫檔只將該目錄掛給 scheduler，並指定 provider、清空 Claude token。用 `config --quiet` 檢查組態，經授權重建 scheduler 後在該容器用 `codex login status` 驗證。API 不需要該掛載。經授權使用 deploy.sh 時另帶 `--codex-home <絕對路徑>`，每次都要帶，腳本不沿用 shell 的登入路徑。切換前用新映像的 scheduler 身分確認掛載並執行同一預檢。此檢查只驗證本機登入狀態，無法驗證遠端效期或額度。gh、Telegram 等憑證仍依 [SETUP](SETUP.md)。

## 回退

主機改回 `STOCK_AGENT_PROVIDER=claude`，新開 Claude 工作階段。容器移除 Codex 覆寫檔、還原 Claude token 與 provider，經部署授權後只重建 scheduler。不要刪登入目錄或資料庫。跨供應者換統籌一律走交接，不能同時啟動兩位統籌。
