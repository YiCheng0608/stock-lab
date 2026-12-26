<!-- owns: 統籌 session、統籌換手、無人值守運作、記憶維護 -->
# 統籌手冊

統籌接手時固定讀 [AGENTS](../AGENTS.md)（已自動載入，不必再讀）與本文；其他文件依手上的事再讀：

- 建單、派工、本機檢查、review、合併、結案、留言類型、長期整合分支：[WORKFLOW](WORKFLOW.md)。大 PR（計數 1,500 行以上或估計 3 萬 token 以上）[交子代理 review](WORKFLOW.md#review-與合併)，統籌不讀整份 diff。
- 排下一張任務、判斷範圍與 gate、更新產品方向：[ROADMAP](ROADMAP.md)；已完成能力：[CAPABILITIES](CAPABILITIES.md)。
- review 改到檢查、hook 或 CI 的 PR，或查某條規則由什麼擋：[GUARDRAILS](GUARDRAILS.md)。
- 發佈與部署：[RELEASE](RELEASE.md)。
- 本文寫「讀參考「…」」的：只讀[統籌手冊參考](ops/COORDINATOR_REFERENCE.md)的那一節。

## 統籌 session

同時只有一個統籌，開啟一律由 agent 執行，使用者不手動開。`<資料目錄>` 是 [LOCAL「正式位置」](ops/LOCAL.md#正式位置使用者決定)表的「正式資料目錄」；心跳檔是 `<資料目錄>/logs/coordinator-heartbeat.json`。

- 要開統籌時（換手，或使用者對任一代理 session 說「開統籌」）讀[參考「開啟命令」](ops/COORDINATOR_REFERENCE.md#開啟命令)。
- `take_over.sh` 中途停下、照它印的命令續跑不過，或要知道某一步做什麼時讀[參考「接手腳本的步驟」](ops/COORDINATOR_REFERENCE.md#接手腳本的步驟)。
- 重開機、terminal 被關，要接回原統籌 session 時讀[參考「resume 統籌」](ops/COORDINATOR_REFERENCE.md#resume-統籌)。

**自動換手機制**（統籌自己執行，不需要人在場）：

1. 偵測：達下面「統籌換手」的條件時 `patrol.sh` 印「已達換手條件」、exit 10。壓縮次數與 context 怎麼數、讀不到時，或要量接手加了多少 context 時讀[參考「換手偵測」](ops/COORDINATOR_REFERENCE.md#換手偵測)。
2. 執行：要換手時（含換手空窗）讀[參考「執行換手」](ops/COORDINATOR_REFERENCE.md#執行換手)。
3. 接回：新 session 沒接上時，同上。
4. 收尾：由新統籌的 `take_over.sh` 做。它關舊 terminal 前印出舊 terminal 的畫面與 `draft`（輸入框裡沒送出的字，之後就沒了）。新統籌看最後一個回合與 `draft`：有使用者交代而舊統籌沒留到 #1 的事，在 #1 補一則 `決定：` 並照常處理；只是問進度就在回覆使用者時一併回答。
5. 換手不通知工程師。新統籌之後給工程師的留言仍照[開工](WORKFLOW.md#任務流程)的反方向規則通知 terminal。

## 無人值守運作

使用者不在時統籌照本節持續推進；使用者回來只看 [#1](https://github.com/YiCheng0608/stock-lab/issues/1) 本文與看板。

- **事件佇列**：GitHub 與排程狀態由常駐的[事件 monitor](ops/MONITOR.md) 輪詢並喚醒統籌。統籌不自己輪詢 GitHub、不排定時輪詢的工作，也不自己用 gh 查 PR、CI 或新留言；接手時的 `patrol.sh --overview`，以及對某張單動作前讀那張單的本文與留言不在此限。要判斷某個事件為什麼（沒）喚醒時讀[參考「事件 monitor」](ops/COORDINATOR_REFERENCE.md#事件-monitor)。
- **處理佇列**：被喚醒或自己開始一輪工作時，先跑 `bash tools/ops/wake_listener_start.sh`，再跑一次 `bash tools/ops/patrol.sh`，照這個順序處理：open PR 的 CI 與合併 → [未回覆的提問](WORKFLOW.md#留言類型) → #1 漏同步（exit 12，見「決策落地」）→ 名額空缺就派工 → 背景工作是否卡住。處理完以 `patrol.sh --done <seq>`（到該 seq 為止都標記）或 `--done <事件 id>` 標記。輸出有看不懂的（「未查完」、分級、「不喚醒的事件」、`gh_auth`、exit 碼），或 patrol 因心跳屬於別的 session 而非 0 結束時，讀[參考「patrol 的輸出」](ops/COORDINATOR_REFERENCE.md#patrol-的輸出)。
- **並行名額**：照 patrol 的名額行派工，不自己數、不沿用前任的數。某張單為什麼算或不算、待辦為什麼列成有依賴、何時 exit 11／13，讀[參考「並行名額的判定」](ops/COORDINATOR_REFERENCE.md#並行名額的判定)。程式靠下面兩種第一行判定：
  - 統籌寫 review（含複核通過）一律以「review：可合併，必修 0 項（head `<sha>`…）」或含這兩段的第一行開頭。
  - **等外部（不算）**：只剩等外部時點時，工程師（或統籌）在 Issue 留第一行是 `回報：等外部（head `<sha>`）：<事件>，預計 <YYYY-MM-DD HH:MM>（台北）` 的留言。
- **工程師 session**：佇列有 `engineer_*` 事件時讀[參考「工程師 session 的狀態」](ops/COORDINATOR_REFERENCE.md#工程師-session-的狀態)；要找工程師的 terminal 或 resume 時讀[參考「工程師 terminal 與 resume」](ops/COORDINATOR_REFERENCE.md#工程師-terminal-與-resume)。
- **統籌留言**：統籌在 Issue／PR（含 #1）留言一律用 `bash tools/ops/comment.sh <編號> --body-file <本文檔>`，不直接用 `gh issue comment`／`gh pr comment`：所有 session 共用一個 GitHub 帳號，monitor 只靠它加的標記認出統籌的留言。第一行照[留言類型](WORKFLOW.md#留言類型)，本文檔寫在 scratchpad。
- **monitor 的留言**：#1 有「待使用者：請開統籌」或看門狗的留言，或佇列有 `process_health`、`commitment_due` 事件時，讀[參考「monitor 與看門狗的留言」](ops/COORDINATOR_REFERENCE.md#monitor-與看門狗的留言)。
- **待辦隊列**：下一輪任務先建成 Issue（看板待辦），依 ROADMAP 與 milestone 排看板位置；依賴另一張 Issue 的，除了本文「依賴的任務／資料：」一行，也用 GitHub 的 blocked-by 設上（命令在參考「並行名額的判定」）。[並行名額](../AGENTS.md#任務生命週期)（3 個）有空額就從最新 `origin/master` 派下一張；patrol 印「待辦沒有可派的單」時照 [research-loop](../.claude/skills/research-loop/SKILL.md) 開研究單。結掉研究單時照[參考「研究單結案接續」](ops/COORDINATOR_REFERENCE.md#研究單結案接續)，用 `close_notify.py` 通知。
- **daily 時段**：台北 21:30～23:30 是排程 `daily` 時段（21:30 正式一輪、23:00 保險一輪，#466）：不派新工、不跑全套 pytest、不跑全市場 analyze，也不做吃記憶體的 `docker build`（部署除外）；daily 成功就[放行](ops/COORDINATOR_REFERENCE.md#daily-時段的放行)。
- **需要使用者的事**（來源與付費、刪正式資料、外部帳戶、對外操作、正式資料位置、策略進產品與下架）：在 #1 留言寫清楚問題與統籌建議，標「待使用者」，轉做不受影響的工作，不猜答案。範圍取捨照統籌建議先做，每項先在 #1 留 `決定：`。[部署](RELEASE.md#部署)：合併、master CI 綠就部署，`--operator` 寫[授權留言](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6637402243)；雲端仍先問。
- **決策落地**：會影響後續判斷的使用者決定，當下寫進 #1 留言並同步 #1 本文（`[<id>]` 是 #1 的留言 id）；用完就沒有後續的決定不進本文，在那則留言另起一行寫 `本文：不同步（<原因>）`。#1 本文的「已落地的決策」只是索引，內容以它指的文件為準；要改既有規則、下新決定，或手上的事碰到它列的主題而文件沒寫清楚時才查。patrol 列 #1 漏同步，或要知道哪些留言算已同步時讀[參考「決策落地的比對」](ops/COORDINATOR_REFERENCE.md#決策落地的比對)。
- **統籌承諾**：對工程師做出偏離手冊的承諾，或答應日後做某件事時，同時寫兩處：在該 Issue 留一則 `統籌承諾：` 留言，再以 `bash tools/ops/commit.sh add --due <時間或 none> --url <那則留言的連結> --text <內容>` 寫進承諾檔 `<資料目錄>/logs/commitments.jsonl`。一張單最多一則；等什麼寫 `--after`、獨占什麼寫 `--needs`，被擋就照印出的命令改，寫法讀[參考「承諾的欄位與檢查」](ops/COORDINATOR_REFERENCE.md#承諾的欄位與檢查)。兌現後在 Issue 留言並 `commit.sh done <id> --url <留言連結>`。到期由 monitor 叫醒（`commitment_due`），不必自己排提醒。`patrol.sh` 只列現在該處理的，要看全部才用 `commit.sh list`。
- **統籌換手**：觸發條件任一成立就換：同一 session 已自動壓縮兩次以上；最後一次呼叫的 context 超過門檻（預設 320K，#710）；統籌自覺回答對不上 Issue 與文件；使用者要求。
- **前提與限制**：停在權限或信任確認框時只有使用者能選。佇列有 `engineer_prompt_blocked` 事件，或 #1 有「待使用者：統籌停在確認框」時，讀[參考「前提與限制」](ops/COORDINATOR_REFERENCE.md#前提與限制)。

## 記憶

Claude Code 的 project memory 在 repo 外，每個 session 開場都載入索引 `MEMORY.md`。

- **用實際位置改**：統籌改記憶的 Edit／Write 一律寫實際位置 `~/.claude/projects/<slug>/memory/`（`<slug>` 是管理 checkout 的路徑、英數以外的字元換成 `-`），不寫 session 開場提示給的 `$CLAUDE_CONFIG_DIR` 底下的路徑：那是 symlink，會跳確認框、把統籌卡住。
- **誰改**：只有統籌與使用者。工程師把會過期的記憶寫在 PR 本文。
- **何時改**：結案時在 `close_task.sh` 之後照 PR 本文「會過期的記憶」改；平時讀到與現況不符的，當下改或刪。動手前讀[參考「記憶的維護」](ops/COORDINATOR_REFERENCE.md#記憶的維護)；`memory_check.py` 失敗時讀[參考「記憶的檢查」](ops/COORDINATOR_REFERENCE.md#記憶的檢查)。
