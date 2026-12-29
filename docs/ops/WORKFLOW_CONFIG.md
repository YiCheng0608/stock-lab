<!-- owns: 流程工具設定 -->
# 流程工具設定

派工、結案、巡邏、名額、事件 monitor、喚醒、換手、承諾、留言標記與 hooks 這套流程工具（`tools/ops`）的通用值集中在 [`tools/ops/workflow.json`](../../tools/ops/workflow.json)（#1433，母單 #1432），工具不各自寫死。換一個專案用這套工具時改這個檔，並換掉它指定的專案模組。母單的七張子單都已完成：設定檔 #1433、排程日誌 #1460、富果報價守門 #1465、`agent_guard` 的專案規則 #1499、Docker 清理的命名 #1503、事件 monitor 可以不在容器裡跑 #1509、CI 檢查的專案規則 #1514；哪些檔是 stock-lab 專屬見[寫死值的檢查](#寫死值的檢查)，換專案要改什麼見[最後一節](#換專案要改哪些設定與模組)。

## 鍵

| 鍵 | 意思 | 預設（本 repo） | 環境變數（優先） |
| --- | --- | --- | --- |
| `github_owner` | GitHub 帳號；gh 的 `--repo`、GraphQL 的 `owner`／`login`、留言網址 | `YiCheng0608` | — |
| `github_repo` | repo 名；同上，Orca repo 的 remote 也由這兩個鍵推得；事件 monitor 主機 runner 的 launchd label（`com.<github_repo>.monitor`）與日誌目錄（`~/Library/Logs/<github_repo>/`）也是（[MONITOR「主機 runner」](MONITOR.md)，#1509） | `stock-lab` | — |
| `project_number` | 看板（GitHub Project）編號：`board_set`、名額的待辦 | `1` | — |
| `governance_issue` | 治理單編號：決策同步、`take_over.sh` 改本文、monitor 的待使用者留言、急件分級 | `1` | — |
| `coordinator_mark` | 統籌留言最後一行的標記（`comment.sh` 加上，monitor 據此不喚醒） | `<!-- stock-lab:coordinator -->` | — |
| `data_dir_name` | 統籌資料目錄在家目錄下的名稱（佇列、心跳、承諾、session 狀態都在它的 `logs/`）；`guard_dir` 也拒絕刪名稱是它的目錄，hook 擋提到它（或 `STOCK_DATA_DIR`）的遞迴刪除（[hook 的專案規則](#hook-的專案規則)） | `stock-lab-data` | `STOCK_DATA_DIR`（完整路徑） |
| `release_dir_name` | 發佈 checkout 在家目錄下的名稱（`wake_listener_start.sh` 與 `monitor_runner.sh` 讀它的認證檔，主機 runner 跑它的 `monitor.sh`；`sweep.sh` 在它裡面拒跑） | `stock-lab-release` | `STOCK_RELEASE_DIR`（完整路徑） |
| `compose_project` | 正式 compose project 名：`docker_prune` 不把它的容器算成「還有容器在跑」，hook 的專案規則（`stock_lab_guard.cjs`）把它當正式 project（[Docker 清理](#docker-清理)，#1503）。小寫英數開頭，只含小寫英數、`_`、`-`。**缺了或不對不擋工具**，見 [Docker 清理](#docker-清理) | `stock-lab` | `STOCK_COMPOSE_PROJECT`（`docker_prune`；hook 兩個都算正式）。有設環境變數時檔裡的鍵仍要正確：鍵缺了或不對、或環境變數的值合乎任務資源的名字（例如 `t36`），Docker 清理照樣整段關掉 |
| `task_prefixes` | 任務資源名稱的前綴：名字是「前綴＋Issue 號，後面接 `-`、`_`、`.` 或結尾」的 Docker 資源屬於那張單（[Docker 清理](#docker-清理)，#1503）。非空陣列，每個英文字母開頭、只含英文字母與 `_`、`.`、`-`（不含數字，不是樣式），不重複。**缺了或不對不擋工具**，見 [Docker 清理](#docker-清理) | `["t", "task-"]` | — |
| `slots` | 並行名額（判定規則見[統籌手冊參考「並行名額的判定」](COORDINATOR_REFERENCE.md#並行名額的判定)） | `3` | — |
| `daily_window` | 台北時間的 daily 時段 `[開始, 結束)`，名額空缺時這段時間不派新工 | `["21:30", "23:30"]` | — |
| `wake_listener_port` | 主機 wake listener 的埠（[MONITOR](MONITOR.md)） | `47338` | `WAKE_LISTENER_PORT`（`wake_listener_start.sh`、`take_over.sh`） |
| `wake_service` | wake listener 在 `/health` 回的服務名，`wake_listener_start.sh` 以它認出自己的 listener | `stock-lab-wake` | — |
| `governance_body_limit` | 治理單本文的 UTF-8 位元組上限，超過時 `patrol.sh` 表頭提示 | `14336`（14 KB） | `STOCK_GOVERNANCE_BODY_LIMIT` |
| `disk_guard` | 磁碟的門檻與自動清理的時間（[LOCAL「磁碟不足自動清理」](LOCAL.md#磁碟不足自動清理)，#1760）：`host_min_gb`、`docker_min_gb` 是主機與 Docker VM 可用空間的門檻（GB，正整數），低於它就開始清；`dispatch_host_min_gb`、`dispatch_docker_min_gb` 是派工的下限，清完仍低於它才不派工；`daily_at` 是每天固定清一次的台北時間；`quiet` 是不清的時段（台北，兩端都含）。這六個都要。`anonymous_volumes` 是 `"delete"` 才刪沒人用的匿名 volume，`"list"`、看不懂的值或沒有這個鍵都只列不刪（載入器不擋）。沒有別的鍵。只有 Python（`disk_guard.py`）用它；兩個載入器都檢查，bash 的 `wf_load` 不設變數 | `15`、`12`、`8`、`8`、`"04:30"`、08:15～08:50＋20:20～20:50＋21:15～23:30、`"delete"` | — |
| `process_health` | 流程健檢（[MONITOR](MONITOR.md#統籌事件-monitor)「流程健檢」，#1762）：`daily_at` 是每天檢查的台北時間；`weekly_issues` 是每週檢查 7 天內最多開幾張單；`limits` 是每天各項的上限，值大於它才算超過：`waiting`（等幾小時）、`coordinators`（同時幾個統籌）、`restored_tabs`（Orca 一分鐘內自己重開幾個分頁）、`disk`（幾個磁碟數字低於 `disk_guard` 的門檻）、`ci_minutes`（PR CI 中位數，分）、`ci_cancelled`（24 小時取消幾次）、`handoffs`（24 小時換手幾次）、`schedule_overlap`（幾個 Orca 排程落在正式排程的時段）。每個都要寫，0 以上的整數，`null` 是不檢查；沒有別的鍵。兩個載入器都檢查，只有 Python 用它，bash 的 `wf_load` 不設變數 | `"09:00"`、`2`、24／1／1／0／12／20／15／0 | — |
| `event_sources` | 事件 monitor 要載入的專案事件來源：`tools/ops` 底下的 Python 模組名陣列，不重複（[MONITOR「專案的事件來源」](MONITOR.md#專案的事件來源)，#1460）。**可省略**：省略或空陣列時不載入任何來源。只有 Python（`event_queue.py`）用它；三個載入器都檢查型別，bash 的 `wf_load` 不設變數 | `["stock_lab_events"]` | — |
| `outbound_checks` | 內容送上 GitHub 前要跑的出站內容檢查：`tools/ops` 底下的模組名陣列，不重複，每個名字要有 `.py`（`comment.sh`、CI 規則 g）與 `.cjs`（hook）兩份（[出站內容檢查](#出站內容檢查)，#1465）。**可省略**：省略或空陣列時不檢查，三個出口各印一行「沒有設定出站內容檢查」。Python（`outbound.py`）與 Node（`agent_guard.cjs`）用它；bash 的 `wf_load` 不設變數 | `["quote_guard"]` | — |
| `close_notify_to` | 研究單結案通知與找題請求的對象：`bot:<名稱>`（名稱是英數、`_`、`.`、`-`）或 `null`（[結案通知](COORDINATOR_REFERENCE.md#結案通知)，#1918；[找題請求](COORDINATOR_REFERENCE.md#找題請求)，#1963）。**可省略**：省略或 `null` 時不記、不送、`patrol.sh` 也不列。只有 Python（`close_notify.py`、`topic_request.py`）用它；兩個載入器都檢查，bash 的 `wf_load` 不設變數 | `"bot:GPT-assistant"` | — |
| `ci_rules` | CI 檢查（`tools/ci/checks.py`）的專案規則：`tools/ci` 底下一個 Python 模組名，或 `null`（[CI 檢查的專案規則](#ci-檢查的專案規則)，#1514）。**必要**：缺鍵就是設定讀不到，四個模式都擋下；明寫 `null` 才只跑通用規則。只有 Python（`checks.py`）用它；兩個載入器都檢查型別，bash 的 `wf_load` 不設變數 | `"stock_lab_checks"` | — |
| `guard_rules` | PreToolUse hook 的專案規則：`tools/ops` 底下一個 `.cjs` 模組名，或 `null`（[hook 的專案規則](#hook-的專案規則)，#1499）。**必要**：缺鍵就是設定讀不到，hook 擋下要讀設定的呼叫；明寫 `null` 才只跑通用規則。只有 Node（`agent_guard.cjs`）用它；兩個載入器都檢查型別，bash 的 `wf_load` 不設變數 | `"stock_lab_guard"` | — |

容器裡的 http 喚醒另有 `STOCK_WAKE_URL`：沒設時是 `http://host.docker.internal:<wake_listener_port>/wake`，埠取檔案的值（不讀 `WAKE_LISTENER_PORT`，那是主機 listener 自己的）。除了標「可省略」的鍵與 Docker 清理的兩個鍵，每個鍵都要有。以 `$` 開頭的鍵是註記（例如 `$doc`），載入器略過；其他不認得的鍵算錯，免得拼錯的鍵讓正確的那個變成缺鍵卻看不出原因。

## 讀取

找檔以載入器所在的 `tools/ops` 為準（跑哪個 checkout 的工具就讀那個 checkout 的檔），不看目前目錄。順序：環境變數（有設且非空）→ 設定檔。三個載入器檢查同一套規則（缺鍵、型別、範圍）：

| 語言 | 載入器 | 用法 |
| --- | --- | --- |
| Python | [`workflow_config.py`](../../tools/ops/workflow_config.py) | `require()` 回檔案的值（另有 `docker_error`，見 [Docker 清理](#docker-清理)）；`get(key)` 環境變數優先；`data_dir()`、`repo()`、`repo_url()`、`event_sources()`、`outbound_checks()`。`coordinator_json.py` 載入後以 `WORKFLOW` 給其他模組用 |
| bash | [`workflow_config.sh`](../../tools/ops/workflow_config.sh) | `wf_load` 經 Python（3.8 以上：`STOCK_PYTHON`、checkout 的 `.venv`、`python3.12`、`python3`、`python`、Windows 主機的 `~/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe`，與 `coordinator_lib.sh` 的 `find_python` 同一組候選）讀檔，設 `wf_<鍵>` 變數（`task_prefixes` 以空白分隔，另有 `wf_docker_error`），再套環境變數；Python 輸出的 CR 會先去掉（Windows 的 Python 寫 CRLF）；`coordinator_lib.sh` source 時就載入。相容 bash 3.2，hook 可以單獨 source |
| Node | [`workflow_config.cjs`](../../tools/ops/workflow_config.cjs) | `load()`（含 `docker_error`）；`dataDir(home)` 先看 `STOCK_DATA_DIR`，有設時不讀檔；`PATH_ENV` 是路徑鍵對應的環境變數名（hook 的資料目錄規則用） |

讀不到（檔案不在、JSON 壞掉、缺鍵、值不對）時：

- **一般工具**（source `coordinator_lib.sh` 的腳本、import `coordinator_json.py` 的 Python 工具）以 2 結束，stderr 印「workflow_config: 流程設定讀不到：<檔案路徑>：<原因>」。
- **hook**（`turn_hook.cjs`、`compact_hook.sh`）不擋工具、不讓 session 停住：有 `STOCK_DATA_DIR` 時照常（不讀檔）；沒有時 stderr 只印一行警告（含檔案路徑與原因）、這次不記錄，exit 0。

## 出站內容檢查

內容送上 GitHub 之前要過的檢查（#1465，母單 #1432 第 3 張）。通用核心只找出「這個命令要送出哪些文字」，交給 `outbound_checks` 列的每個檢查；檢查什麼、命中時怎麼說、怎麼遮，是專案模組的事。stock-lab 掛的是富果報價守門 `quote_guard`（[DATA_SOURCES「盤中報價」](../DATA_SOURCES.md#盤中報價)）。

| 出口 | 核心 | 送出的文字 | 用檢查的哪些部分 |
| --- | --- | --- | --- |
| `comment.sh` | [`outbound.py`](../../tools/ops/outbound.py) `check <檔>` | 留言本文 | `NAME`、`REFUSAL["comment"]`、`hits` |
| CI PR 閘門規則 g | `tools/ci/checks.py` `outbound_errors` → `outbound.scan(本文, "ci")` | PR 本文（含 HTML 註解） | `NAME`、`REFUSAL["ci"]`（`{kind}` 換成樣式名）、`hits` |
| PreToolUse hook | [`agent_guard.cjs`](../../tools/ops/agent_guard.cjs) 的 Outbound content 段 | `gh issue`／`gh pr` 的本文與標題、`gh api` 的欄位與 `--input`、`push_pr_assets.sh --dir` 與推到 `pr-assets/*` 的檔 | `NAME`、`REFUSAL.hook`、`hits`（`.cjs`） |

一個檢查是 `tools/ops/<名>.py` 加 `tools/ops/<名>.cjs`，提供：

- `NAME`：要找的東西（例如「富果報價」），用在「無法檢查有沒有 <NAME>」。
- `REFUSAL`：各出口命中時的拒絕訊息，寫明怎麼處理（例如先跑哪個遮罩命令）。Python 給 `comment`、`ci`，Node 給 `hook`。
- `hits(text)`：命中清單，每筆是行號（1 起）加樣式名，不含命中的值。Python 回 `[(行號, 樣式)]`，Node 回 `[[行號, 樣式]]`。
- `mask(text)`（Python，可省略）：遮掉命中值的全文。stock-lab 的 `tools/verify/page_checks.py --mask-evidence` 用 `quote_guard.mask`。

守門壞了就擋（和[事件來源](MONITOR.md#專案的事件來源)相反）：設定讀不到、設了的檢查模組不存在、import／`require` 失敗、缺上面任一部分、`hits` 拋例外（含 `sys.exit()`）或回傳格式不對時，`comment.sh` 以 2 結束、不呼叫 gh，hook 以 2 擋下（stderr「agent_guard: hook error, call blocked: <原因>」），規則 g 紅（「g: the outbound checks cannot run …」）。hook 只在命令真的要送出文字時才載入檢查，`git status` 這類命令照常。

沒有設定任何檢查（`outbound_checks` 省略或空陣列）時照常放行，並印一行「沒有設定出站內容檢查（tools/ops/workflow.json outbound_checks）」：`comment.sh` 印在 stderr；hook 在要送出文字的命令印在 stderr（exit 0，Claude Code 只在 transcript 模式顯示）；規則 g 印在 CI log 的 stderr。

hook 讀出的文字另過一條核心規則，不經 `outbound_checks`、不分專案：改 Issue／PR 本文的值（`gh issue edit`、`gh pr edit` 的本文，`gh api` 到單一 Issue／PR 的 `body`）尾端有換行就擋（#1552）。它要知道文字是哪個命令的哪個欄位，`hits(text)` 只拿到文字，所以寫在核心的 `trailingNewlineDenial`；範圍與擋不到的寫法見 [GUARDRAILS](../GUARDRAILS.md)。

## hook 的專案規則

PreToolUse hook [`agent_guard.cjs`](../../tools/ops/agent_guard.cjs) 是通用核心（#1499，母單 #1432 第 4 張）：git 安全、不在 master 管理 checkout 改檔、Orca worktree 不帶 parent（#1600）、記憶目錄、不加引號的 heredoc、`.env`、命令大小上限、出站內容檢查的接點與放行清單 `ALLOW`，任何用這套流程的專案都一樣。專案的值與規則從設定來：

| 規則 | 專案的部分 | 從哪裡來 |
| --- | --- | --- |
| 不刪資料目錄 | 資料目錄名 | `data_dir_name`，與 `workflow_config.cjs` 的 `PATH_ENV`（`STOCK_DATA_DIR`，`dataDir()` 讀的那個） |
| `docker compose down -v`、`docker volume rm`／`prune`、`docker system prune --volumes`、compose 建資源只在測試 project | 正式 project 名、測試 project 的規則、擋下訊息 | `guard_rules` 指定的模組；stock-lab 是 [`stock_lab_guard.cjs`](../../tools/ops/stock_lab_guard.cjs)（`stock-lab` 與 `STOCK_COMPOSE_PROJECT`、`tools/compose/test_project.sh` 的規則） |

資料目錄名是一個值，已在 `workflow.json`，不另寫一份。compose 的部分是一條規則（照 `test_project.sh` 的 regex）加上指向專案腳本的訊息，寫不成一個值，所以和出站內容檢查一樣掛模組。哪些命令算 compose down -v、project 名怎麼讀（`-p`、`COMPOSE_PROJECT_NAME`、同一個命令裡較早的賦值）仍在核心。

模組 `tools/ops/<guard_rules>.cjs` 提供：

- `productionProjects(env)`：正式 project 名的字串陣列（`env` 是 hook 的環境變數；空字串略過）。
- `isTestProject(name)`：不是正式 project 的名字是不是測試 project，回 `true`／`false`。
- `REASONS.composeDown`、`REASONS.volumeRemoval`：擋下的原因（字串）；`REASONS.composeCreate(verb)`：hook 寫出讀到的 project 之後，接著說該怎麼改（字串）。

壞了就擋（同[出站內容檢查](#出站內容檢查)）：設定讀不到、設了的模組不存在、`require` 失敗、缺上面任一部分、執行時拋例外或回傳格式不對時，hook 以 2 擋下，stderr「agent_guard: hook error, call blocked: <原因>」。只在需要時才讀：資料目錄名只在遞迴刪除（`rm -r`、`Remove-Item -Recurse` 等）時讀設定；模組只在上面四種 docker 命令時載入，`git status`、Read 這類呼叫不受影響。

`guard_rules` 是必要的鍵：漏了（例如解衝突時掉了那一行）就是設定讀不到，上面四種 docker 命令與遞迴刪除一律擋下，不會默默關掉保護正式資料的規則。明寫 `null` 才算沒有專案規則，這時只跑通用規則：上面四種 docker 命令放行，並在 stderr 印一行「沒有設定專案規則（tools/ops/workflow.json guard_rules 是 null），docker compose 與 volume 的規則不檢查」（只在那四種命令印，每次呼叫最多一行；exit 0，Claude Code 只在 transcript 模式顯示）。資料目錄的規則照跑（`data_dir_name` 是必要的鍵）。

## CI 檢查的專案規則

CI 檢查 [`tools/ci/checks.py`](../../tools/ci/checks.py) 是通用核心（#1514，母單 #1432 第 7 張）：PR 閘門規則 a～g 的判定（`Closes`、AC 逐條結果、截圖、`independent-review` label、commit 的關閉關鍵字、會過期的記憶、出站內容檢查）、Markdown 連結與 owns 行、repository 的基本檢查（`git diff --check`，`.md`／`.py`／`.json`／`.yaml` 的解析與 U+FFFD）、變更路徑與命令列，任何用這套流程的專案都一樣。命令照舊是 `python tools/ci/checks.py <changes|repository|lint|pr> --base <完整 SHA>`，只用標準函式庫（`changes`、`pr` 兩個 job 沒有 setup-python），`yaml` 只在 repository 模式才 import。流程慣例的值留在核心：`independent-review` label、`pr-assets` 截圖分支、repo 內連結的 `master`、規則 f 指向的 `docs/templates/pull-request.md`，WORKFLOW 與模板都照這些寫，不另設鍵。

哪些路徑算什麼、哪些檔要跑哪個 job 是專案的事，從 `ci_rules` 指定的模組 `tools/ci/<ci_rules>.py` 來；stock-lab 是 [`stock_lab_checks.py`](../../tools/ci/stock_lab_checks.py)。模組提供：

| 名稱 | 用在哪 | stock-lab 的內容 |
| --- | --- | --- |
| `change_flags(paths)` | `changes` 模式：回傳 `{旗標: true／false}`，寫進 `GITHUB_OUTPUT`，名字是 `.github/workflows/ci.yml` 的 `changes` job 輸出 | `python`、`frontend`；`BACKEND_READ_FILES` 等後端測試讀的檔、compose 檔、prompts |
| `lint_commands()` | `lint` 模式：回傳命令陣列，每個以 `python -m` 跑，全部跑完才回報 | `LINT_COMMANDS`：`ruff check`、`ruff format --check`，對 `backend`、`tools` |
| `HIGH_RISK_PATHS` | 規則 d（與規則 a）：要獨立 review 的路徑樣式（`/` 結尾是目錄、含 `*` 只比同一層），清單只在這裡維護 | `backend/alembic/`、`backend/worker/`、`tools/ops/` 等 |
| `product_paths(paths)` | 規則 a、b、f：要 Issue、AC 與會過期的記憶的產品路徑 | `PRODUCT_PATHS`；`frontend/src/` 只算不是測試的檔 |
| `screenshot_paths(paths)`、`SCREENSHOT_SCOPE` | 規則 c：要截圖的路徑，與訊息怎麼稱呼它們 | `frontend/src/` 不是測試的檔；`frontend/src` |
| `repository_errors()` | `repository` 模式：專案自己的檢查，回傳錯誤字串陣列 | Windows 執行層不回來（`RUNTIME_PATHS`，含 `event_sources` 列的模組，[GUARDRAILS](../GUARDRAILS.md)） |

壞了就擋（同[出站內容檢查](#出站內容檢查)與 [hook 的專案規則](#hook-的專案規則)）：設定讀不到（含缺 `ci_rules` 鍵）、設了的模組不存在、import 失敗（含 `sys.exit()`）、缺上面任一部分、`HIGH_RISK_PATHS`／`SCREENSHOT_SCOPE` 格式不對、函式拋例外或回傳格式不對時，四個模式都在讀寫任何東西前（函式的失敗在呼叫時）以非 0 結束，stderr「checks.py <模式>: CI 專案規則不能用（tools/ops/workflow.json ci_rules），擋下：<原因>」。`changes` 不寫任何旗標，job 失敗由 `required` 擋下，不會因為旗標是 false 而跳過產品 job。

沒有專案規則（`ci_rules` 明寫 `null`）時只跑通用規則，stderr 印一行「沒有設定 CI 專案規則（tools/ops/workflow.json ci_rules 是 null），只跑通用規則」：

- `changes`：往多跑那邊倒，`.github/workflows/` 底下各 workflow 讀的 `needs.changes.outputs.<名>` 全部給 true。
- `lint`：沒有命令，印「沒有 lint 命令」、exit 0。
- `repository`：只有通用的檢查。
- `pr`：沒有產品、高風險與要截圖的路徑，規則 a、c、d、f 不觸發；規則 b 的逐條結果（有那一節時）、e、g 照跑。

## Docker 清理

`close_task.sh` 刪結案任務的 Docker 資源、`sweep.sh` 刪其他已結案任務的，兩邊共用 [`coordinator_lib.sh`](../../tools/ops/coordinator_lib.sh) 的 `docker_cleanup`、`docker_prune`（#360、#941；刪什麼留什麼見 [GUARDRAILS](../GUARDRAILS.md)）。它們是通用核心（#1503，母單 #1432 第 5 張），專案的部分從設定來：

| 用在哪 | 專案的部分 | 從哪裡來 |
| --- | --- | --- |
| 哪些資源屬於任務 `<n>`：`owned_name`（`docker_cleanup`、`docker_task_issues`）、`sweep.sh` 從 Docker 清單取任務編號（awk）、未兌現承諾的內文提到的任務（Python） | 前綴 | `task_prefixes`；規則本身（前綴＋`<n>`，後面接 `-`、`_`、`.` 或結尾）只寫一份：`coordinator_lib.sh` 的 `task_name_re`（bash 與 awk）與 `task_prefix_alt`（承諾內文） |
| `docker_prune` 只在除了正式 project 沒有容器在跑時才清 | 正式 compose project 名 | `STOCK_COMPOSE_PROJECT`，沒有時 `compose_project`；hook 的 `stock_lab_guard.cjs` 讀同一個鍵 |
| `sweep.sh` 不在發佈 checkout 裡跑 | 發佈 checkout | `release_dir_name`（`STOCK_RELEASE_DIR`） |

壞了就不刪（這組工具會刪東西，出錯往少刪那邊倒）：

- `workflow.json` 讀不到、不是 JSON、缺其他必要鍵：照[讀取](#讀取)，`close_task.sh` 與 `sweep.sh` 一開始就以 2 結束（stderr 有原因），什麼都沒刪。
- `compose_project` 或 `task_prefixes` 缺了、空的或格式不對（例如寫成會比中所有名字的樣式、含數字），或正式 project 名本身合乎任務資源的名字：設定照讀，三個載入器把那個鍵給成空值並在 `docker_error` 寫原因，其他工具照常。`docker_cleanup` 不呼叫任何 docker、只記 `docker_skipped:config:<原因>`；`sweep.sh` 同樣只記一個 `docker_skipped:config:<原因>`，不刪 Docker 資源也不 prune；`docker_prune` 自己也先檢查（`docker_prune_skipped:config:<原因>`）。`close_task.sh` 的其他步驟照常。
- 沒有可用的前綴時，`sweep.sh` 讀不出承諾內文提到哪些任務，所以每張單的 `~/t<n>` 與 `evidence/<n>` 都留著（`sweep_skipped:commitments_unreadable:task_prefixes`，各目錄 `sweep_kept:…:commitments_unreadable`）。
- hook 讀不到 `compose_project` 時，四種 docker 命令擋下（[hook 的專案規則](#hook-的專案規則)）。

`~/t<n>`（`sweep.sh` 刪的暫存目錄）與 codebase-memory daemon 命令列的 `/t<n>/task` 是 `dispatch.sh` 給任務檔目錄取的名字，不是 Docker 資源的命名：哪些目錄算任務的不讀 `task_prefixes`。承諾的比對兩者都認：內文寫到「`task_prefixes` 的前綴＋`<n>`」或 `t<n>`（目錄的名字，不管前綴怎麼設）或 `evidence/<n>` 都保留 `n`，所以改前綴不會讓承諾少保護一個 `~/t<n>`（PR #1506 review）。前綴整個不能用時照上面全部留著。

## 容器裡

scheduler 容器的事件 monitor（備援；macOS 主機平時由主機 runner 跑，[MONITOR](MONITOR.md)）跑 image 裡 `/app/tools/ops` 的工具，image 由發佈 checkout 建置（`COPY . /app`），所以 `workflow.json` 在同一個目錄。主機 runner 跑發佈 checkout 自己的 `tools/ops`，讀同一份檔；它讀排程日誌時在容器裡跑的 `stock_lab_events.py read` 也用 image 裡這份（#1509）。部署後確認：`docker compose -p stock-lab exec scheduler python -X utf8 /app/tools/ops/workflow_config.py shell` 印出各鍵、exit 0。

## 寫死值的檢查

[`backend/tests/test_workflow_hardcoded.py`](../../backend/tests/test_workflow_hardcoded.py) 掃通用核心檔（清單 `SCANNED` 與樣式 `PATTERNS` 寫在測試裡），出現 repo 名、統籌標記、資料目錄名、埠號等就紅（[GUARDRAILS](../GUARDRAILS.md)）。設定檔本身、測試與 fixture、`docs/`、專案專屬檔不掃。`tools/ops`、`tools/ci` 底下每個檔都要有歸屬（#1514，`test_every_tool_file_is_scanned_or_the_projects`）：在 `SCANNED`（通用，全部樣式都掃），或在同一個測試的 `PROJECT_FILES`（stock-lab 專屬，每個檔寫一句原因；這份就是換專案時不帶走的檔的清單），或是測試（`test_*.py`、`*.test.cjs`）與 `workflow.json`；多一個沒歸屬的檔就紅，列在 `PROJECT_FILES` 的檔不在或也在 `SCANNED` 也紅。#1465 起另掃富果報價守門的樣式（`quote_guard`、`quote_patterns`、「富果」「Fugle」，`OUTBOUND`），核心檔 `outbound.py` 也在清單。#1499 起 `agent_guard.cjs` 也在清單、掃全部樣式，另加 hook 專案規則的樣式（`GUARD`）：正式 compose project 名當值寫的形式（引號裡的 `stock-lab`、`-p stock-lab`、`stock-lab_` 前綴；散文與路徑裡的字不算）、`stock-data`、`test_project.sh`；專案規則模組 `stock_lab_guard.cjs` 不掃，`ALLOWED` 沒有 `agent_guard.cjs` 的條目。#1503 起 `sweep.sh` 也在清單、掃全部樣式，另加 Docker 清理的樣式（`DOCKER`）：正式 project 名寫成預設值（`:-stock-lab}`）、任務資源命名規則寫成樣式（`(t|task-)`、`(?:t|task-`、`t\d+|task-`、`t[0-9]*|task-` 這類，散文的 `t<n>/task-<n>` 不算）；`ALLOWED` 沒有 `sweep.sh`、`coordinator_lib.sh` 的條目。#1460 起另掃 stock-lab 排程與看門狗日誌的樣式（`daily-`／`news-` 日誌檔名、`watchdog.log`、`end` 列的 `=====`、`news_llm_exit`、`gh_auth_failed`、「排程 daily」「排程 news」「看門狗」標籤）。#1509 起主機 runner `monitor_runner.sh` 也在清單、掃全部樣式，另加 monitor 所在容器的樣式（`MONITOR`）：佇列的掛載點 `/coordination`、image 裡的 `/app/tools/ops`、寫死的 launchd label `com.stock-lab`、serve 的 `STOCK_MONITOR`／`STOCK_COORDINATION_DIR`；「scheduler 容器」這類字不列成樣式（wake listener 一組工具的註解寫的是 stock-lab 的備援部署；`checks.py` 的那些註解已隨 `RUNTIME_PATHS` 搬進 `stock_lab_checks.py`，#1514）。豁免表 `ALLOWED`（檔＋樣式，寫原因與由哪張單清掉；樣式已不在檔裡時測試紅，要刪掉那條）在 #1509 清空（`wake_replay.py` 改問事件來源模組），機制留著；要新增條目先在該單留 `提問：`。#1514 起 `tools/ci/checks.py` 只剩通用核心、掃全部樣式，另加 CI 專案規則的樣式（`CI`）：引號裡的產品路徑（`"backend/`、`'frontend/` 這類；散文與 `agent_guard.cjs` 註解的 `docker-compose)` 不算）、compose 檔名（`docker-compose.yml`、`docker-compose.dev.yml`）、當命令寫的 `"ruff"`；專案規則模組 `stock_lab_checks.py` 不掃。同單 `evidence_pack.py`（`sweep.sh` 呼叫，#1440）與 `cbm_lock_touch.sh`（launchd label 與目錄改由 `github_repo` 推得，stock-lab 的值不變）也進 `SCANNED`，`raw_compress.py` 列在 `PROJECT_FILES`。到此母單第一段的範圍完整：流程工具不帶 stock-lab 的值，stock-lab 的部分都在 `PROJECT_FILES` 列的檔與 `workflow.json` 指定的模組裡。

## 換專案要改哪些設定與模組

這套流程工具用在另一個專案時，改下面這些（母單 #1432 的 AC-3；七張子單拆出的設定與模組都在這張表，新拆出的往下加）：

| 項目 | 位置 | 改法 | 來自 |
| --- | --- | --- | --- |
| repo、看板、治理單、統籌標記、資料與發佈目錄名、名額、daily 時段、wake listener 埠與服務名、#1 本文上限 | `tools/ops/workflow.json` 的同名鍵（見[鍵](#鍵)） | 改值 | #1433 |
| 磁碟門檻、每日清理時間與避開的時段 | `tools/ops/workflow.json` 的 `disk_guard`（[LOCAL「磁碟不足自動清理」](LOCAL.md#磁碟不足自動清理)） | 改值；正式 project 要有名為 `scheduler` 或 `api` 的 compose 服務，否則 Docker 的可用空間是「讀不到」 | #1760 |
| 流程健檢的時間與上限 | `tools/ops/workflow.json` 的 `process_health`；每週讀哪些規則文件是 [`process_health_weekly.py`](../../tools/ops/process_health_weekly.py) 的 `RULE_DOCS`，提示詞在 `tools/ops/prompts/` | 改值；CI 的 workflow 檔名是 `process_health.py` 的 `CI_WORKFLOW` | #1762 |
| 內容送上 GitHub 前的檢查 | `tools/ops/workflow.json` 的 `outbound_checks`，與它列的模組（stock-lab 是 [`quote_guard.py`](../../tools/ops/quote_guard.py) 與 [`quote_guard.cjs`](../../tools/ops/quote_guard.cjs)） | 照[出站內容檢查](#出站內容檢查)的介面寫自己的 `.py` 與 `.cjs` 並列進 `outbound_checks`；不需要檢查就留空陣列（三個出口會印「沒有設定出站內容檢查」） | #1465 |
| 結案與主機清理刪的 Docker 資源（任務資源的前綴、正式 compose project） | `tools/ops/workflow.json` 的 `task_prefixes`、`compose_project`（見 [Docker 清理](#docker-清理)） | 改值（兩個鍵都要；缺了或寫錯時兩支工具不刪任何 Docker 資源，缺 `task_prefixes` 時 `sweep.sh` 也不刪任務暫存目錄與 evidence） | #1503 |
| PreToolUse hook 的專案規則（compose 正式與測試 project、擋下訊息） | `tools/ops/workflow.json` 的 `guard_rules`，與它指定的模組（stock-lab 是 [`stock_lab_guard.cjs`](../../tools/ops/stock_lab_guard.cjs)）；資料目錄名用 `data_dir_name` | 照 [hook 的專案規則](#hook-的專案規則)的介面寫自己的 `.cjs` 並填進 `guard_rules`；不用 compose 就設 `null`（四條 docker 規則不檢查，hook 印一行提示；不能省略這個鍵） | #1499 |
| 事件 monitor 的專案事件來源 | `tools/ops/workflow.json` 的 `event_sources`，與它列的模組（stock-lab 是 [`stock_lab_events.py`](../../tools/ops/stock_lab_events.py)） | 照 [MONITOR「專案的事件來源」](MONITOR.md#專案的事件來源)的介面寫自己的模組並列進 `event_sources`；沒有專案事件就留空陣列。檔案不在 monitor 所在之處時看 `MONITOR_RUNNER` 換讀法；要給 `wake_replay.py` 重放就加 `replay_tier` | #1460、#1509 |
| CI 檢查的專案規則（產品與高風險路徑、job 旗標、lint 的目標、repository 模式自己的檢查） | `tools/ops/workflow.json` 的 `ci_rules`，與它指定的模組（stock-lab 是 [`stock_lab_checks.py`](../../tools/ci/stock_lab_checks.py)） | 照 [CI 檢查的專案規則](#ci-檢查的專案規則)的介面寫自己的模組並填進 `ci_rules`；不要專案規則就設 `null`（`changes` 全部給 true、`lint` 不跑；不能省略這個鍵） | #1514 |
| CI 其他屬於專案自己的檔 | `.github/workflows/ci.yml`（job 與 `changes` 的輸出名）、[`suite_split.py`](../../tools/ci/suite_split.py)（後端分片）、[`docker_suite.json`](../../tools/ci/docker_suite.json)、[`import_modules.py`](../../tools/ci/import_modules.py) | 換成自己專案的 CI；`checks.py` 的命令列照用 | #1514 |
| 主機 runner 要的程式 | 事件來源模組的 `HOST_PROGRAMS`（[MONITOR「專案的事件來源」](MONITOR.md#專案的事件來源)；stock-lab 的 `stock_lab_events.py` 宣告 `docker`） | 核心只要 bash、Python、`timeout`、`gh`、orca；來源要別的程式就在模組裡宣告，不改 `monitor_runner.sh` | #1514 |
| 專案專屬檔（不帶到新專案） | `backend/tests/test_workflow_hardcoded.py` 的 `PROJECT_FILES`（見[寫死值的檢查](#寫死值的檢查)） | 這些檔不搬；新專案要同樣的功能就寫自己的，並列進自己的清單 | #1514 |
| 事件 monitor 跑在哪裡 | 主機 runner：[`monitor_runner.sh`](../../tools/ops/monitor_runner.sh)（macOS launchd；label 與日誌由 `github_repo` 推得，佇列是 `data_dir_name` 的 `logs/`，跑 `release_dir_name` 的 `monitor.sh`）。容器備援是 stock-lab 自己的：`backend/worker/serve.py` 的 monitor job 與 `docker-compose.yml` 的 `/coordination` 掛載、`STOCK_MONITOR` | 主機 runner 照用，改上面幾個鍵；沒有容器的專案不必有備援（主機 runner 停了就沒有 monitor，看門狗另外要有人跑）。用自己排程器的專案以 `monitor.sh --once --queue-dir <佇列>` 每分鐘跑，或常駐跑並給 `--runner <種類>` | #1509 |
