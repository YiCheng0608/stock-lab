<!-- owns: 流程工具設定 -->
# 流程工具設定

派工、結案、巡邏、名額、事件 monitor、喚醒、換手、承諾、留言標記與 hooks 這套流程工具（`tools/ops`）的通用值集中在 [`tools/ops/workflow.json`](../../tools/ops/workflow.json)（#1433，母單 #1432），工具不各自寫死。換一個專案用這套工具時改這個檔；專案專屬的模組（排程日誌、富果報價守門、`agent_guard` 的專案規則、Docker 資源命名、monitor 所在容器、`checks.py` 的專案規則）由母單後面幾張子單拆出。

## 鍵

| 鍵 | 意思 | 預設（本 repo） | 環境變數（優先） |
| --- | --- | --- | --- |
| `github_owner` | GitHub 帳號；gh 的 `--repo`、GraphQL 的 `owner`／`login`、留言網址 | `YiCheng0608` | — |
| `github_repo` | repo 名；同上，Orca repo 的 remote 也由這兩個鍵推得 | `stock-lab` | — |
| `project_number` | 看板（GitHub Project）編號：`board_set`、名額的待辦 | `1` | — |
| `governance_issue` | 治理單編號：決策同步、`take_over.sh` 改本文、monitor 的待使用者留言、急件分級 | `1` | — |
| `coordinator_mark` | 統籌留言最後一行的標記（`comment.sh` 加上，monitor 據此不喚醒） | `<!-- stock-lab:coordinator -->` | — |
| `data_dir_name` | 統籌資料目錄在家目錄下的名稱（佇列、心跳、承諾、session 狀態都在它的 `logs/`）；`guard_dir` 也拒絕刪名稱是它的目錄 | `stock-lab-data` | `STOCK_DATA_DIR`（完整路徑） |
| `release_dir_name` | 發佈 checkout 在家目錄下的名稱（`wake_listener_start.sh` 讀它的認證檔） | `stock-lab-release` | `STOCK_RELEASE_DIR`（完整路徑） |
| `slots` | 並行名額（判定規則見[統籌手冊參考「並行名額的判定」](COORDINATOR_REFERENCE.md#並行名額的判定)） | `3` | — |
| `daily_window` | 台北時間的 daily 時段 `[開始, 結束)`，名額空缺時這段時間不派新工 | `["21:30", "23:30"]` | — |
| `wake_listener_port` | 主機 wake listener 的埠（[MONITOR](MONITOR.md)） | `47338` | `WAKE_LISTENER_PORT`（`wake_listener_start.sh`、`take_over.sh`） |
| `wake_service` | wake listener 在 `/health` 回的服務名，`wake_listener_start.sh` 以它認出自己的 listener | `stock-lab-wake` | — |
| `governance_body_limit` | 治理單本文的 UTF-8 位元組上限，超過時 `patrol.sh` 表頭提示 | `14336`（14 KB） | `STOCK_GOVERNANCE_BODY_LIMIT` |
| `event_sources` | 事件 monitor 要載入的專案事件來源：`tools/ops` 底下的 Python 模組名陣列，不重複（[MONITOR「專案的事件來源」](MONITOR.md#專案的事件來源)，#1460）。**可省略**：省略或空陣列時不載入任何來源。只有 Python（`event_queue.py`）用它；三個載入器都檢查型別，bash 的 `wf_load` 不設變數 | `["stock_lab_events"]` | — |

容器裡的 http 喚醒另有 `STOCK_WAKE_URL`：沒設時是 `http://host.docker.internal:<wake_listener_port>/wake`，埠取檔案的值（不讀 `WAKE_LISTENER_PORT`，那是主機 listener 自己的）。除了標「可省略」的鍵，每個鍵都要有。以 `$` 開頭的鍵是註記（例如 `$doc`），載入器略過；其他不認得的鍵算錯，免得拼錯的鍵讓正確的那個變成缺鍵卻看不出原因。

## 讀取

找檔以載入器所在的 `tools/ops` 為準（跑哪個 checkout 的工具就讀那個 checkout 的檔），不看目前目錄。順序：環境變數（有設且非空）→ 設定檔。三個載入器檢查同一套規則（缺鍵、型別、範圍）：

| 語言 | 載入器 | 用法 |
| --- | --- | --- |
| Python | [`workflow_config.py`](../../tools/ops/workflow_config.py) | `require()` 回檔案的值；`get(key)` 環境變數優先；`data_dir()`、`repo()`、`repo_url()`、`event_sources()`。`coordinator_json.py` 載入後以 `WORKFLOW` 給其他模組用 |
| bash | [`workflow_config.sh`](../../tools/ops/workflow_config.sh) | `wf_load` 經 Python（3.8 以上：`STOCK_PYTHON`、checkout 的 `.venv`、`python3.12`、`python3`、`python`、Windows 主機的 `~/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe`，與 `coordinator_lib.sh` 的 `find_python` 同一組候選）讀檔，設 `wf_<鍵>` 變數，再套環境變數；Python 輸出的 CR 會先去掉（Windows 的 Python 寫 CRLF）；`coordinator_lib.sh` source 時就載入。相容 bash 3.2，hook 可以單獨 source |
| Node | [`workflow_config.cjs`](../../tools/ops/workflow_config.cjs) | `load()`；`dataDir(home)` 先看 `STOCK_DATA_DIR`，有設時不讀檔 |

讀不到（檔案不在、JSON 壞掉、缺鍵、值不對）時：

- **一般工具**（source `coordinator_lib.sh` 的腳本、import `coordinator_json.py` 的 Python 工具）以 2 結束，stderr 印「workflow_config: 流程設定讀不到：<檔案路徑>：<原因>」。
- **hook**（`turn_hook.cjs`、`compact_hook.sh`）不擋工具、不讓 session 停住：有 `STOCK_DATA_DIR` 時照常（不讀檔）；沒有時 stderr 只印一行警告（含檔案路徑與原因）、這次不記錄，exit 0。

## 容器裡

scheduler 容器的事件 monitor 跑 image 裡 `/app/tools/ops` 的工具（[MONITOR](MONITOR.md)），image 由發佈 checkout 建置（`COPY . /app`），所以 `workflow.json` 在同一個目錄。部署後確認：`docker compose -p stock-lab exec scheduler python -X utf8 /app/tools/ops/workflow_config.py shell` 印出各鍵、exit 0。

## 寫死值的檢查

[`backend/tests/test_workflow_hardcoded.py`](../../backend/tests/test_workflow_hardcoded.py) 掃通用核心檔（清單 `SCANNED` 與樣式 `PATTERNS` 寫在測試裡），出現 repo 名、統籌標記、資料目錄名、埠號等就紅（[GUARDRAILS](../GUARDRAILS.md)）。設定檔本身、測試與 fixture、`docs/`、專案專屬檔（含事件來源模組 `stock_lab_events.py`）不掃；母單後面幾張子單拆完各自的檔後加進清單。#1460 起另掃 stock-lab 排程與看門狗日誌的樣式（`daily-`／`news-` 日誌檔名、`watchdog.log`、`end` 列的 `=====`、`news_llm_exit`、`gh_auth_failed`、「排程 daily」「排程 news」「看門狗」標籤）。個別檔還沒拆完的樣式列在測試的豁免表 `ALLOWED`（檔＋樣式，寫原因與由哪張單清掉；樣式已不在檔裡時測試紅，要刪掉那條）。

## 換專案要改哪些設定與模組

這套流程工具用在另一個專案時，改下面這些（母單 #1432 的 AC-3；後面幾張子單拆出的模組往下加）：

| 項目 | 位置 | 改法 | 來自 |
| --- | --- | --- | --- |
| repo、看板、治理單、統籌標記、資料與發佈目錄名、名額、daily 時段、wake listener 埠與服務名、#1 本文上限 | `tools/ops/workflow.json` 的同名鍵（見[鍵](#鍵)） | 改值 | #1433 |
| 事件 monitor 的專案事件來源 | `tools/ops/workflow.json` 的 `event_sources`，與它列的模組（stock-lab 是 [`stock_lab_events.py`](../../tools/ops/stock_lab_events.py)） | 照 [MONITOR「專案的事件來源」](MONITOR.md#專案的事件來源)的介面寫自己的模組並列進 `event_sources`；沒有專案事件就留空陣列 | #1460 |

