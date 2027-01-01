<!-- owns: 開啟命令、接手文、接手腳本的步驟、退役清單、resume 統籌、換手偵測、執行換手、事件 monitor、patrol 的輸出、並行名額的判定、monitor 與看門狗的留言、決策落地的比對、承諾的欄位與檢查、前提與限制、工程師 session 的狀態、工程師 terminal 與 resume、記憶的維護細節、記憶的檢查 -->
# 統籌手冊參考

[統籌手冊](../COORDINATOR.md)裡接手與每次巡邏用不到的段落（#828、#850、#857、#1836）：手冊原處留一行「遇到什麼時讀這裡哪一節」。各節是從手冊逐字搬來的原文，只把相對連結改成從本目錄算；原文裡的「下面「…」」指的是手冊的段落。接手文也在這裡（「開啟命令」）：新統籌的第一則提示就是它，接手時不再從手冊讀第二次。各節彼此獨立：照手冊那一行指的節讀，不必整份讀。

## 開啟命令

開啟一律由 agent 執行（[統籌 session](../COORDINATOR.md#統籌-session)）。開啟者先讀心跳檔 `<資料目錄>/logs/coordinator-heartbeat.json`（`<資料目錄>` 換成 [LOCAL](LOCAL.md#正式位置使用者決定)「正式位置」表的「正式資料目錄」，`<資料目錄>/logs` 就是該表的「統籌的資料目錄的 `logs/`」；本文其他處的 `<資料目錄>` 同）：心跳在 60 分鐘內就不開，改對心跳記的 handle 送一句「請跑 bash tools/ops/patrol.sh 處理事件佇列」；否則在 `master` 管理 checkout 開可見 terminal。[`coordinator_agent.sh`](../../tools/ops/coordinator_agent.sh) 啟動代理前自己再查一次（#1676）：心跳不到 60 分鐘、心跳的 session 不是要 resume 的那個、也沒有它的換手標記 `handoff-<session id>.json` 時不啟動（exit 3，訊息寫出現任 terminal）；要 resume 的 session 在[退役清單](#退役清單)裡也不啟動。現任統籌寫了換手標記後開下一任、resume 心跳記的那個 session、心跳超過 60 分鐘或沒有心跳檔時照常啟動；心跳檔讀不懂時印一行後照常啟動：

```text
orca terminal create --worktree id:<repoId>::<master 路徑> --title "統籌" --command "STOCK_AGENT_PROVIDER=<claude 或 codex> bash tools/ops/coordinator_agent.sh" --json
orca terminal wait --terminal <handle> --for tui-idle --timeout-ms 60000 --json
orca terminal send --terminal <handle> --text "<接手文>" --enter --json
orca terminal rename --terminal <handle> --title "統籌" --json
```

Codex 的模型、resume、壓縮與回報依[代理切換](AGENT_PROVIDERS.md)。以下 Claude 專屬參數僅用於 Claude。

`--autocompact 400k` 把自動壓縮視窗設在 400K，不等到模型上限才壓縮。新統籌第一次呼叫的 context 門檻是 55K；repo 的 `.claude/settings.json` 關掉了用不到的 plugin、連接器、工具與 skill，每一項的理由、怎麼量、怎麼對單一 session 開回來見 [LOCAL](LOCAL.md#session-起始-context-的專案設定)。標題只是給人看的，存活判定一律用心跳檔。

接手文裡只印 #1 兩段的那個命令故意不加引號：接手文整段經 `--text` 送出，多一層引號就會斷掉。sed 從「## 待使用者」印到「## 已落地的決策」那一行，兩段之間多了別的段落、或後面那個標題改名時會多印，不會少印；「## 待使用者」改名時什麼都不印，照接手文讀全文（#1836）。

接手文固定如下，開啟者原文送出，`<舊 handle>` 換成心跳記的舊統籌 terminal，它已不存在時換成 `--no-old-terminal`；開啟者若不是統籌本人，開完只回報 handle，不再對 repo 寫入：

```text
你是 stock-lab 的統籌。AGENTS.md 已自動載入，不必再讀。先讀 docs/COORDINATOR.md，再讀治理 Issue #1 本文的「待使用者」與「尚未完整落地的決策」兩段，只印這兩段的命令是 gh issue view 1 --json body --jq .body | sed -n -e /^##.待使用者/,/^##.已落地/p （少了任一段就讀全文）；「已落地的決策」接手時不讀，要改既有規則、下新決定，或手上的事碰到它列的主題而文件沒寫清楚時才查。現況頁印出來之前只跑這裡列的步驟：不另外跑 commit.sh list，不讀 take_over.sh 開頭的說明。接著跑 bash tools/ops/take_over.sh <舊 handle>：它寫心跳、啟動 wake listener、在 #1 留「統籌 session 更換」並改 #1 本文的現任統籌、等舊統籌 terminal 閒置後關掉它、列出已到期的承諾、核對最近 48 小時內關閉的 Issue 與合併的 PR、檢查記憶目錄；中途失敗會停下並印出已做的步驟與續跑命令，修好原因後照它續跑，不手動補做。關閉單只讀「關閉單核對」列為異常或未查完的那幾張的最後一則留言並處理，其餘不讀。再跑 bash tools/ops/patrol.sh --overview：它除了事件佇列、未回覆的提問、名額與承諾，還印出現況頁的索引（每張 open Issue 與 PR 一到兩行：標題、未勾 AC 數、名額、在等哪張單、最後一則留言；未回覆的提問、不在承諾檔的統籌承諾印全文；24 小時內、不在承諾檔的統籌要做的事逐條，更早的只列留言 id；以及 #1 最近 10 則留言），不另外整串讀 open Issue 與 PR。現況頁是索引，不是依據：對某張單留言、決定、review、合併、派工、勾 AC 或兌現承諾之前，先跑 bash tools/ops/patrol.sh --overview <單號> 看那張單的完整段落（每則留言一行、未勾 AC 的文字、內文更正標記），再讀那張單的本文、那張單上每一則 `決定：`、`統籌承諾：`、`review：` 的全文（限定條件常只寫在內文、不在第一行），以及與這次動作有關的 `提問：` 和工程師最近一則同階段的 `回報：`（按留言 id 讀單則：gh api repos/YiCheng0608/stock-lab/issues/comments/<id> --jq .body）；`決定：` 第一行是「照 A／照建議／Qn」這類要對照才看得懂的，連它回覆的提問一起讀；第一行寫「更正 <id>」或現況頁標「內文更正或取代」的，連被更正的那則一起讀，以更正後的為準。動作會改變某張單的範圍或 AC 歸屬（含把接續單的事提前、把本單的事移走）時，照該單 `統籌承諾：`／`決定：` 原本的安排做；要改，先另留 `決定：` 寫明改什麼與理由。標「未查完」的單照印出的範圍補讀；留言超過 30 則的單不整串展開。處理未處理的事件，處理完以 --done 標記（docs/COORDINATOR.md「無人值守運作」）；以 `決定：` 回覆現況頁列為未回覆的每一則提問，以及沒有類型的舊格式提問；兌現 take_over.sh 與 patrol.sh 列出的承諾，以及現況頁列為「不在承諾檔的統籌承諾」的事（補寫進承諾檔）；核對前任標「已完成」的事（現況頁「兌現的承諾」附兌現留言的 id），不只接續；然後依手冊推進。回覆使用者一律繁體中文。
```

## 接手腳本的步驟

[`take_over.sh`](../../tools/ops/take_over.sh) 開始前先核對給的舊 handle 就是心跳記的 terminal（空字串、或心跳記的是別的 terminal，就以 64 停下、什麼都不做），所以不會關到工程師的 terminal；心跳會被第一步覆寫，舊 handle 與接手前有沒有 listener 記在 `<資料目錄>/logs/take-over-<session id>.json`，續跑時讀它核對，全部完成後刪掉。步驟依序是：`patrol.sh --heartbeat-only --take-over` 寫心跳並讀回；`wake_listener_start.sh`，之後 `--status` 要說在跑；以 `comment.sh` 在 #1 留「回報：統籌 session 更換：<handle>／<session id>」，附未兌現的承諾；讀 #1 本文、只換掉「## 現任統籌」底下那一列（其他內容逐位元組不變；標題或那一列不是剛好一個就不改並停下），送出後讀回比對；`close` 先 `orca terminal read` 舊 terminal，印出最後畫面與 `draft`（有字時多印一行提示，見[自動換手機制](../COORDINATOR.md#統籌-session)第 4 點）；接著在背景先起 `orca terminal wait --for tui-idle`，2 秒後（`TAKE_OVER_CLOSE_SETTLE`）才送一句固定短訊「新統籌 <handle> 已接手，要關閉這個 terminal。只回覆收到，不要呼叫工具。」製造一次回合結束。接手前就停在輸入框的 terminal 不會再「變成閒置」，只 wait 會逾時，2026-11-14、11-16 各發生一次（#806）。wait 只認「變成閒置」那一刻，所以要先開始等才送；舊 session 可能先自動壓縮，wait 最多等 600 秒（`TAKE_OVER_CLOSE_WAIT`）。`satisfied:true` 才照[先結束再關](#先結束舊統籌再關分頁)結束舊統籌的 claude、關掉整個分頁並讀回；讀不到（不存在，訊息附 `--no-old-terminal` 的續跑命令）、送不出去（沒有 `accepted:true`，背景的 wait 一併停掉）、等不到閒置，都以 `close` 失敗停下、不關，`--from close` 續跑會再送一次短訊；接手前就在跑的 listener 要在關掉舊 terminal 後 10 秒內停止回應，再跑一次 `wake_listener_start.sh` 並以 `--status` 確認；仍在回應時，`lsof` 找到埠上唯一 LISTEN 的程序、`ps` 讀到的命令列是本 checkout 的 `wake_listener.py` 且 `--data-dir`、`--port` 與這次相同，就印出它的 PID 與啟動時間、`kill` 它、等它停止回應並放開埠（最多 10 秒）後同樣重起；舊 listener 回過的 `/health` 連線讓埠留在 TIME_WAIT（macOS 約 30 秒），listener 獨占埠、這段時間綁不到，所以啟動說綁不到時每秒重試，最多 60 秒（`TAKE_OVER_REBIND_WAIT`），其他原因的失敗（沒有 token、別的程式占埠）不重試、直接停下（macOS 的 listener 活過 terminal，[統籌事件 monitor「生命週期」](MONITOR.md)）；認不出（沒有 `lsof`／`ps`、沒有或不只一個程序、命令列不同、`kill` 後仍在回應或占著埠）就停下、訊息附 PID 與命令列（它可能不是舊 terminal 的，或晚點才結束而沒有 listener；查清後以 `--from relisten` 續跑，不再等待也不重啟），本次接手才啟動的 listener 在新 terminal 裡，保留；`close` 關掉舊 terminal（`orca terminal close` ok）後，或 `--no-old-terminal` 時，把前任的 session 寫進[退役清單](#退役清單)並印一行「退役清單：…」（前任的 session id 在接手開始時從心跳讀、記在 `take-over-<session id>.json`，`--from close` 續跑照樣寫；清單已有它就不再寫；不知道前任 session（接手開始時心跳沒有記別的 session）就印「退役清單：未寫」；讀不到、送不出、等不到閒置、關不掉都不寫；寫不進清單時 `close` 失敗，訊息附 `--no-old-terminal --from close` 的續跑命令；舊 terminal 已關時續跑的 relisten 記 `skipped`，續跑後再跑 `bash tools/ops/wake_listener_start.sh`）；印出已到期的承諾（全部的在日誌）；`closed` 以 GraphQL（search）讀最近 48 小時關閉的 Issue 與 PR，依建立時間排序（`sort:created-asc`，頁與頁之間順序固定；讀的過程中有新關閉的單、張數對不上時印「未查完」），一頁 100 張、照游標往下讀，最多 3 頁（gh 呼叫 1～3 次），各頁合起來核對一次、印一次，核對連到 Issue 的 PR 已合併（還有 open 的算異常；全部關閉未合併也算，`NOT_PLANNED`／`DUPLICATE` 的單除外，單號另列在「其餘正常」那一行）、merge commit 上最新一次 push 的 `CI` run 是 success（沒跑完、沒有結果、紅各自寫明；目標分支不是 master 時註明；check suite 超過一頁而沒讀到 CI 時印未查完）、連到的 PR 的 head branch 與 `task/<n>-*` 已沒有本地 branch 與 git worktree（目錄名是 `task-<n>-*` 的 worktree 也算，detached、prunable 的照樣列出）；關閉原因不是 `NOT_PLANNED`／`DUPLICATE` 的 Issue 另核對本文的 AC：每條未勾的 `- [ ] AC-<n>` 要有屬於該 Issue、文字提到 `AC-<n>`（逐條，或含它的範圍「AC-1～3」）的未兌現承諾，沒有就列為異常（例如「AC-1、AC-3 未勾，也沒有提到它們的未兌現承諾」），讀不到本文或承諾檔時那張列為「AC 未查完」、不算正常（#1275，與 `close_task.sh` 同一條規則）；沒有 PR 的 Issue（研究單、手動關的、`NOT_PLANNED`）只核對 worktree 與 branch（`NOT_PLANNED` 以外的也核對 AC），單號列在「其餘正常」那一行；沒連到 Issue 的 PR（例如 `docs/*`）單獨核對。異常與未查完的逐張一行寫原因，其餘合成一行；gh 或 git 讀不到（第 2 頁起任一頁讀不到時寫明第幾頁，已讀的頁也不當成完整）、超過 300 張（第 3 頁之後還有）、判定程式失敗時印「未查完（原因）」，不當成正常；「未查完」的行都寫實際的 gh 呼叫次數。這一步只印、不擋接手，也可以 `--from closed` 續跑；平時要再核對時跑 `bash tools/ops/take_over.sh --closed-only`（只跑這一步、不要舊 handle、不寫任何檔）；最後以 `memory_check.py` 唯讀檢查記憶目錄（[記憶的檢查](#記憶的檢查)），失敗時改好記憶再 `--from memory` 續跑。任一步失敗就停下，後面的步驟都不做，stderr 印出已完成的步驟與 `--from <步驟>` 的續跑命令（從改本文起要帶 `--comment-url` 前一次的 #1 留言），最後一行是 JSON。

畫面只印要看的（#1836）：舊 terminal 的畫面與 `draft`、它底下的程序、退役清單、已到期的承諾、關閉單核對、`memory_check`，以及失敗步驟的全部輸出。順利的步驟說的話（心跳、listener、#1 留言、現任統籌那一列、沒到期的承諾）連同上面這些寫進 `<資料目錄>/logs/take-over-<session id>.log`，路徑印在 JSON 的前一行；這個檔寫不進去時全部印在畫面。

統籌手冊自動換手機制第 4 點（收尾）：舊統籌記入[退役清單](#退役清單)。舊 terminal 的畫面與 `draft` 是 `close` 步驟在送短訊之前印的，短訊送出後 `draft` 就沒了；要補到 #1 的是有使用者交代、而舊統籌沒照[換手空窗](#執行換手)留到 #1 的事。

第 4 點的失敗情況：讀舊 terminal 那一步就失敗時沒有印出畫面：舊 terminal 多半已不存在，查 `orca terminal list --json` 確認後以 `--no-old-terminal --from close --comment-url <#1 留言>` 續跑。

### 先結束舊統籌再關分頁

`close` 等到閒置後，由 [`end_session.py`](../../tools/ops/end_session.py) 結束舊統籌的 claude，再關分頁（#1761）。原因：claude 還掛著背景工作時就關分頁，下次在 Orca 切到那個 workspace，分頁會連同 session 一起被重開（2026-12-23 實測，Orca 1.4.315）。加不加 `--tab`、先對 claude 送 TERM 都一樣；先 `/exit` 結束的不會。

1. **看背景工作**：讀舊 claude 底下的程序。有 `deploy.sh`、`close_task.sh`、`dispatch.sh` 就停在 `close`，印出那個命令，不送 `/exit`；等它跑完再照印出的命令續跑。其他的印出來，跟著 claude 結束。讀不到也停下。
2. **送 `/exit`**：有背景工作時 Claude Code 會先問。畫面同時有「Background work is running」與「Exit and stop tasks」才選，送的是那一項自己的編號。其他畫面一律不選。
3. **確認結束**：程序表（`ps`）裡沒有那個 pid 了才往下，不看 session 檔；`ps` 沒有輸出不算結束。60 秒（`TAKE_OVER_EXIT_WAIT`）內沒結束就停在 `close`。這時畫面可能停在選單，先選一項或按 Esc 再續跑：續跑讀到選單還開著就停下，不送短訊（後面的 Enter 會選到游標所在的項目）。
4. **關分頁**：`orca terminal close --tab`，再讀 `orca terminal list` 確認它不在。`--tab` 只是關整個分頁，不是不再被重開的原因。

- 舊 terminal 裡的 claude 已經結束（前一次停在關分頁之前）時，不送短訊，直接關。剛結束的約 10 秒內 Orca 還會說裡面有 claude，這時會停下，再續跑一次即可。
- 舊 terminal 裡的 claude 不是舊統籌的 session 時停下，不送字、不關。
- Codex 統籌沒有這一步，照原來的方式直接關，被重開時也認不出 session（monitor 只列出）。
- Windows 的 Git Bash 沒有合用的 `ps`，會停在 `close`：手動 `/exit`、關掉分頁，再以 `--no-old-terminal --from close` 續跑。
- `close_task.sh` 關工程師的分頁也用 `--tab` 並讀回，但不先送 `/exit`：接著就刪掉 worktree，推論沒有 workspace 可以切回去（沒有實測）。

## 退役清單

`<資料目錄>/logs/retired-coordinators.jsonl`（#1676）：已換手的舊統籌 session，一列一個 JSON 物件，只增不改（例外只有下面的誤列）。`take_over.sh` 在 `close` 關掉它的 terminal 後寫，或 `--no-old-terminal` 時寫（terminal 已不在；這時輸出的 `done` 仍記 `close:skipped`，寫了沒有看「退役清單：」那一行）：

| 欄位 | 內容 |
| --- | --- |
| `session_id` | 退役的舊統籌 session id（英數、`_`、`-`） |
| `terminal_handle` | 它的 terminal handle（不知道時空字串） |
| `successor_session_id`、`successor_terminal_handle` | 接手的新統籌 |
| `retired_at` | 寫入的時間（UTC，`2026-12-20T01:54:24Z`；`take_over.sh` 取寫入當下，不是這次接手開始的時間） |

Orca 會以 `automatic-restore` 還原已關掉的舊統籌 terminal、各自 `claude --resume`（2026-12-19 18:36 九個、2026-12-20 01:54 兩個、2026-12-23 00:14 五個；最後一次是切到 `stock-lab` workspace 時，原因見[先結束再關](#先結束舊統籌再關分頁)）。清單讓它們停在原地。使用者自己 `--resume` 退役的舊統籌來看紀錄也一樣，分頁約 1 分鐘內會被 monitor 關掉；要看舊紀錄請加 `--fork-session`（新的 session id，不在清單裡）：

- [`agent_guard.cjs`](../../tools/ops/agent_guard.cjs)（PreToolUse）：hook 輸入的 `session_id` 與清單某列的 `session_id` 完全相同，就擋下這個 session 的每個工具呼叫，訊息寫出接手的 terminal 與「請關掉這個分頁」。只比 session id、不看心跳：新統籌跑 `take_over.sh` 之前心跳還記著舊統籌，不受影響；工程師與現任統籌不在清單裡。沒有 `session_id`、資料目錄定不出來、清單不存在或讀不到時不擋，stderr 留一行；讀不懂的列略過（stderr 一行寫列數），其他列照常比對。
- SessionStart hook（matcher `resume`，同一支 `agent_guard.cjs`）：退役 session 被 resume 時，畫面上立刻印出同一段訊息（`systemMessage`），也放進模型的 context。它結束不了 session：Claude Code 2.1.353 實測 SessionStart 回 `continue: false` 時 session 照常進行回合，所以真正擋下的是上一點。
- [`coordinator_agent.sh`](../../tools/ops/coordinator_agent.sh)：不 resume 清單裡的 session（exit 3）。
- 常駐的 monitor（[`retired_tabs.py`](../../tools/ops/retired_tabs.py)，#1761）：清單裡的 session 又在某個 terminal 跑起來時，下一輪關掉那個分頁，記在 `monitor.log`；判定見 [MONITOR](MONITOR.md)「退役統籌的分頁」。

統籌手動補一列（例如清單建立前就被還原過的舊統籌）時，在管理 checkout 跑（`<…>` 換成實際值，時間是 UTC）：

```bash
printf '{"session_id":"%s","terminal_handle":"%s","successor_session_id":"%s","successor_terminal_handle":"%s","retired_at":"%s"}\n' \
  <舊 session id> <舊 handle 或空字串 ""> <接手 session id> <接手 handle> "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  >> <資料目錄>/logs/retired-coordinators.jsonl
```

只用 `>>` 追加，不編輯、不刪除既有的列；檔尾不是換行時先補一個（`take_over.sh` 會自己補），補完以 `tail -n 1` 讀回。不要補現任統籌或還沒被關的 session：清單裡的 session 每個工具呼叫都會被擋，連它的子代理也一樣（同一個 `session_id`）。補列前先比對心跳檔的 `session_id` 與自己的 `$CLAUDE_CODE_SESSION_ID`（Codex 是 `$CODEX_THREAD_ID`），要補的 id 和其中任一個相同就不寫。

誤列時（例如把現任統籌寫進去），被列的 session 自己什麼都做不了：由使用者，或任一沒有退役的 session（工程師、另開的 session）刪掉那一列，這是「只增不改」唯一的例外；刪完在 #1 留一則說明刪了哪一列與原因。

## resume 統籌

**resume 統籌**（#710）：接回原統籌 session（重開機、terminal 被關）時帶回開啟時的旗標：`claude --resume <session id> --model opus --effort xhigh --autocompact 400k`。resume 不保證沿用開啟時的旗標（effort 會重置為預設）；前任 `59660bf2` 11/13 重啟後沒有再壓縮，context 到 793,547、該 session 67% 的成本花在 400K 以上（#708，推測是沒帶 `--autocompact`）。沒帶時還有統籌手冊[「統籌換手」](../COORDINATOR.md#無人值守運作)的 context 門檻（320K）兜底。只接回心跳記的那個 session：[退役清單](#退役清單)裡的 session 已由別人接手，接回後每個工具呼叫都被擋（#1676），也可以用 `bash tools/ops/coordinator_agent.sh <session id>` 接回，它會先查清單與心跳。

## 換手偵測

壓縮次數只算統籌主對話的壓縮（#811），不靠模型記得。`patrol.sh` 第一步寫心跳檔（`session_id`、`terminal_handle`、`written_at`），第二步以 [`session_cost.py`](../../tools/ops/session_cost.py) `compactions` 數自己主 transcript 裡 `isSidechain` 不是 true 的 `compact_boundary` 列（紀錄檔的找法與下面的 context 相同）；子代理的 transcript（`<session id>/subagents/`）不讀。repo 的 PreCompact hook（`.claude/settings.json` → `tools/ops/compact_hook.sh`）照舊把每次壓縮計入 `<資料目錄>/logs/compactions/<session id>.count`、在同目錄的 `<session id>.log` 記一列時間、`trigger` 與 `agent_id`（主對話記 `agent_id=none`，子代理記 `agent_id=<id> agent_type=<類型>`）；子代理壓縮時 hook 收到的是父 session 的 `session_id`，所以這個計數含子代理，工程師 session 也寫。兩邊不同時表頭另印 hook 的數字，例如「壓縮 1 次（hook 記 2 次，含子代理）」；紀錄檔讀不到或讀不懂時改用 hook 計數並註明「（hook 計數，可能含子代理；紀錄檔未讀到：原因）」，不當成 0 次。`compact_boundary` 在壓縮真正套用時才寫入，比 hook 晚（前任 `0e58cba6` 那次晚約 11 分鐘），這段時間表頭的次數還沒加上。達 2 次時表頭印「已達換手條件」，最後一行再印一次，並以 exit 10 結束（`| tail -1` 或只看結束碼也看得到）。同一步也讀自己最後一次呼叫的 context（#710）：[`session_cost.py`](../../tools/ops/session_cost.py) `context` 從紀錄檔尾往回找最後一筆非 sidechain、非 `<synthetic>`、有 `usage` 的 assistant 列，context＝input＋cache 讀＋cache 寫；紀錄檔依序找 `$CLAUDE_CONFIG_DIR/projects/*/<session id>.jsonl`、`$HOME/.claude/projects/*/<session id>.jsonl`，同一個 id 有多個檔取最後修改的，`--transcript`／`STOCK_TRANSCRIPT` 可直接指定。表頭在「壓縮 N 次」下一行印 `context：<數字>（門檻 <門檻>，<百分比>）（<紀錄檔路徑>）`；超過門檻（預設 320,000，環境變數 `STOCK_CONTEXT_LIMIT` 可改）與壓縮 2 次並列為換手條件，同樣最後一行印出、exit 10。門檻要低於自動壓縮點（#958）：統籌以 `--autocompact 400k` 開啟，扣掉自動壓縮的緩衝約 33K，約 367K 就壓縮；320,000 是 400K 的 80%，留約 47K 給一輪巡邏與交接，讓 patrol 在壓縮前先報換手（原本是 450K，高於上限，從未觸發）。`--autocompact` 改了，門檻照同一算法重算。紀錄檔讀不到或讀不懂時只印 `context：未讀到（原因；連續 N 次）`，不擋巡邏、exit code 不變；連續次數記在同目錄的 `<session id>.context-misses`，讀到就刪，連續 3 次以上在最後一行前加印「context 已連續 N 次讀不到」（#710 決定 6877357244）。任一條件成立、或自覺對不上 Issue 與文件，就換手。量接手本身加了多少 context 用 `"$STOCK_PYTHON" -X utf8 tools/ops/session_cost.py takeover <session id（前 8 碼以上）或紀錄檔路徑>…`（#803）。它印三個點的 context：第 1 次呼叫；印出 `"ok":true` 那次 `take_over.sh` 工具結果之後的呼叫（失敗後以 `--from` 續跑時是第 2 次以後；`--closed-only` 與只讀檔的 `sed`、`grep` 不算執行）；其後第一個 `patrol.sh` 工具結果之後的呼叫（`--heartbeat-only` 不算；與那次 `take_over.sh` 同一個命令或同一批結果時，第三點等於第二點）。另印第 1 次呼叫到第三個點之間，工具結果依讀取對象分組（repo 檔逐檔、#1、其他 Issue／PR、兩支腳本的輸出、統籌自己的輸出）的位元組、context 增量與位元組／token。任一點找不到時只印缺哪一個、exit 5。

## 工程師 session 的狀態

- **工程師 session 的狀態**（#595；hook 行為只寫在這裡）：工程師 session（worktree 目錄名是 `task-<issue>-*`，切到別的 branch 時也算，或 branch 是 `task/<issue>-*`，#1799）由 repo 的 turn hook（`.claude/settings.json` 的 Stop、StopFailure、UserPromptSubmit、SessionEnd → [`turn_hook.cjs`](../../tools/ops/turn_hook.cjs)）把狀態寫進 `<資料目錄>/logs/sessions/<session id>.json`：`working`（新回合開始，task-notification 也算）、`stopped`（回合結束；這一回合有沒有留言、最後一則訊息前 500 字）、`failed`（回合因 API 錯誤中斷，帶錯誤類型與細節）、`ended`（session 結束與原因）。
  - **擋一次**：回合結束時，hook 讀 transcript 裡這一回合（最後一則輸入之後；`isMeta` 的列如 Stop hook feedback 不算新回合）的工具呼叫。成功的 `gh issue comment`、`gh pr comment`、`gh pr create`、`gh pr review`、`comment.sh`，或 POST 到 `…/comments` 的 `gh api` 才算留言，而且最後一則留言要在回合結束前 10 分鐘內：開工留言之後做了兩小時、最後在 terminal 問統籌，不算有留言。沒有留言就擋一次，提醒工程師在等統籌就先以 `提問：` 留在 Issue。擋下後 session 繼續工作，狀態記 `working`；下一次停止（`stop_hook_active`）放行並記 `stopped`。hook 自己出錯（讀不到 transcript、資料目錄不在）時不擋，錯誤記到 `<資料目錄>/logs/turn-hook.log`。管理 checkout（統籌）、發佈 checkout 與 `docs/*` 等其他 worktree 的 session 不受影響；在 task worktree 另開的 review session 以 `STOCK_TURN_HOOK=off claude …` 啟動就不動作。
  - **事件**：monitor 讀這些檔（判定與去重見[統籌事件 monitor](MONITOR.md)），統籌這樣處理：
    - `engineer_waiting`：回合結束超過 30 分鐘、沒有留言（或 hook 判定不了）、之後沒有新回合。讀 patrol 印的最後一則訊息與該 Issue：在問統籌就照[留言類型](../WORKFLOW.md#留言類型)以 `決定：` 回覆並通知工程師 terminal，同時請工程師以後把提問留在 Issue；只是做完或在等外部時點，看過即可，以 `--done` 標記。
    - `engineer_failed`：回合因 API 錯誤中斷（限流、額度、認證等），立即記。額度用盡就等重置後對工程師 terminal 送一句「請繼續」；其他錯誤讀 terminal 判斷。
    - `engineer_ended`：session 結束而該任務的 worktree 還在。任務還沒完成就照下一點 resume；已完成只等合併或結案就不用動作。
  - **已知限制**：
    - 留言判定是比對命令字串：`echo` 或 heredoc 裡出現 `gh issue comment` 也會被當成有留言；`gh -R … issue comment`、`gh.exe`、GraphQL mutation 沒算到，只會多擋一次。
    - claude 程序被強制結束時 SessionEnd hook 不會跑，只剩最後一個回合的狀態；使用者中斷回合（Esc）時 Stop 不跑，狀態停在 `working`：兩種都偵測不到。
    - transcript 超過約 512 MB 時 hook 讀不進來，當成判定不了（不擋，monitor 照沒留言處理）。
    - 有背景工作在跑時結束回合而沒留言，30 分鐘後一樣記 `engineer_waiting`，事件文字寫背景工作數。

## 工程師 terminal 與 resume

- **工程師 terminal 與 resume**（#595）：工程師的 terminal 是 `dispatch.sh` 回報的 handle，也就是 `orca terminal list --json` 裡該 worktree 有 `agentIdentity` 的那個（`paneTitle` 不一定有；monitor 讀確認框也認 `agentIdentity`，#873）。同一個 worktree 另有 Orca 自動建的裸 shell terminal，它停在 `$` 不代表 session 退出；`lastOutputAt` 會被畫面重繪推進，`preview` 尾端是輸入框的建議草稿，都不能當成工作中或閒置的證據。resume 前先確認沒有該任務的 claude 程序（Windows 是 `Get-CimInstance Win32_Process -Filter "Name='claude.exe'"`，macOS 是 `ps -axo pid,lstart,command | grep '[c]laude'`；看命令列帶 `additionalDirectories` 的 `…/t<issue>/task`（#835 起；之前是 `--add-dir …/t<issue>/task`）或 `--resume <id>`）；有就是 session 還在，回到它的 terminal，不另開，否則同一個 session id 會有兩個程序。確定沒有才在 dispatch 回報的 terminal（不在了就新開一個）照[本機檢查](../WORKFLOW.md#本機檢查)的 resume 命令接回。

## 執行換手

統籌手冊[自動換手機制](../COORDINATOR.md#統籌-session)的第 2、3、5 點：

2. 執行：先寫換手標記 `<資料目錄>/logs/handoff-<session id>.json`（舊 handle、時間；沒有它，`coordinator_agent.sh` 會因心跳還新而拒絕開新統籌，#1676），之後不再合併、派工、留言（例外只有下面的換手空窗）；手上的定時承諾都要已在承諾檔（`commit.sh list` 核對，缺的先補）；再照[參考「開啟命令」](#開啟命令)開新 session 並送接手文（`<舊 handle>` 換成自己的 handle）。
   - **換手空窗**（#1 [6911025182](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6911025182)）：寫了標記到舊 terminal 被關之前，使用者在舊 terminal 講話時，舊統籌先回覆新統籌的 handle，請使用者改到新 terminal 講。講的是決定或交代（不只是問進度）時，仍以 `comment.sh` 在 #1 留一則第一行是「決定：換手空窗：…」的留言（#1 本文由新統籌同步，舊統籌不改），再對新統籌 terminal 送一句附留言連結的短訊：統籌標記的留言不會喚醒新統籌，它也可能已經讀過 #1 最近 10 則。
3. 接回：新 session 15 分鐘內未在 #1 留言，舊統籌刪標記檔、照常處理事件佇列，在 #1 記「換手失敗：<新 handle>」，下次處理佇列時再試。

第 4 點（收尾）留在手冊。

5. 換手不通知工程師：工程師的回報與提問一律在 Issue／PR 留言，不送到統籌 terminal；新統籌啟動時讀 `patrol.sh --overview` 的現況頁（動作前再讀該單原文，見接手文）並處理事件佇列（換手前後的留言都在佇列裡），之後 monitor 喚醒的是新心跳記的 terminal。新統籌之後給工程師的留言仍照[開工](../WORKFLOW.md#任務流程)的反方向規則通知 terminal。

## 事件 monitor

統籌手冊[無人值守運作](../COORDINATOR.md#無人值守運作)「事件佇列」與「統籌留言」的細節：

GitHub 與排程狀態由 [`monitor.sh`](../../tools/ops/monitor.sh) 輪詢，不用 LLM；統籌 session 只處理它送來的事件。統籌留言用的 [`comment.sh`](../../tools/ops/comment.sh) 在本文最後加一行不顯示的標記 `<!-- stock-lab:coordinator -->`，印出留言 URL；gh 失敗時非 0 結束、不印 URL。monitor 靠這個標記認出統籌自己的留言、不為它喚醒統籌；沒有標記的留言（工程師、使用者、獨立 review）照分級喚醒。

monitor 每輪最多 2 次 gh（open PR 的 CI 與 `mergeStateStatus`、repo 層級新留言）、兩輪至少隔 60 秒（5000 次／小時的限流全帳號共用），另讀 task worktree 數（名額事件只是提示，名額只由 patrol 判定）與排程日誌（含看門狗記的 gh 被拒）；新事件去重後寫入 `<資料目錄>/logs/events.jsonl`，並依事件的分級對心跳檔記的統籌 terminal 送一句「有 N 個事件，請處理佇列」，同一事件只喚醒一次：急件（`提問：`、CI 紅、`DIRTY` 等）立即喚醒，terminal 不閒置時每輪重試；CI 綠、`BEHIND` 等立即喚醒；`回報：`、新 PR、名額等搭下一次喚醒，最晚等 15 分鐘（#711，分級表見[統籌事件 monitor](MONITOR.md)）。macOS 主機平時由主機 runner（launchd 常駐，`bash tools/ops/monitor_runner.sh status` 查，#1509）跑 monitor，直接用本機 orca 喚醒、讀 task worktree，排程日誌到 scheduler 容器裡讀；patrol 的 monitor 那一行印「launchd @ <主機>」。runner 停了或沒裝時由 scheduler 容器每分鐘接手（#338）：佇列與心跳仍是這兩個主機路徑（bind mount），喚醒與 task worktree 數經主機的 wake listener 用本機 orca 執行；listener 沒在跑時喚醒失敗、事件留在佇列，10 分鐘後再試。

## patrol 的輸出

統籌手冊[無人值守運作](../COORDINATOR.md#無人值守運作)「處理佇列」裡 `patrol.sh` 的讀法與輸出細節：

[`patrol.sh`](../../tools/ops/patrol.sh) 印出 monitor 的心跳與它最後一輪看到的 open PR 與排程日誌最後一列、[未回覆的提問](../WORKFLOW.md#留言類型)、並行名額、[找題請求](#找題請求)、未處理的事件、未兌現的承諾與還沒送的[結案通知](#結案通知)；達換手條件時最後一行另印、exit 10。它只在統籌被喚醒或開始一輪工作時跑一次，不是輪詢。先跑的 `wake_listener_start.sh` 在 wake listener 已在跑時什麼都不做。`--done <seq>` 標記到該 seq 為止的未處理事件，含下述不喚醒的事件。exit 12 時把列出的決定補進 #1 本文，一次性的決定在它的留言加 `本文：不同步`。

patrol 寫心跳檔、讀自己的計數檔與換手標記，不讀排程日誌（日誌在 scheduler 容器的 volume 裡，印的是 monitor 記下的狀態列）。PR、CI 與新留言讀佇列，不呼叫 gh；只有未回覆的提問與並行名額要讀每個 open Issue 與 PR 的最新留言（Issue 是否已關、`決定：` 連到哪則，佇列的留言事件看不出來）與 PR 的 commit、看板待辦，用同一次 GraphQL 讀完、不逐一呼叫，gh 呼叫最多 `--max-gh` 次（預設 1，`--overview` 時是 2；0 或到上限時印「未查完」，其他輸出照常）。`--overview`（[`overview.py`](../../tools/ops/overview.py)，#804）在最後幾行之前另印現況頁，用同一次查詢的回應（每張單多讀標題、本文與 milestone），內容見檔頭。分三層（#1836；前兩層的分法見決定 [6914347432](https://github.com/YiCheng0608/stock-lab/issues/804#issuecomment-6914347432)）：只寫 `--overview` 印每張單一到兩行的索引，接手時讀這一層；`--overview --full` 印每張單較完整的索引；`--overview <單號>…` 印那幾張單的完整段落，對某張單動作前讀；有單的留言超過 100 則時才多一次呼叫，以別名一次補齊這些單最舊的 totalCount−100 則（最多 100 則，以留言網址去重），補到的只給現況頁用，提問與名額照主查詢判定；補不到（超過 200 則、到上限或 gh 失敗）時那張單印「未查完」與缺的範圍（決定 [6913246451](https://github.com/YiCheng0608/stock-lab/issues/804#issuecomment-6913246451)）。同一次查詢另外只對 #1 多讀本文，對照下面「決策落地」：表頭印「#1 漏同步：N 則」（GitHub 沒讀到時印「未查完」，不當成 0 則），#1 本文超過上限（[流程工具設定](WORKFLOW_CONFIG.md)的 `governance_body_limit`，預設 14 KB）時另印「#1 本文 N 位元組（K KB），超過上限 M」，這行只是提示；有漏同步的留言時，在最後一行前逐則列出時間、id、第一行，最後一行寫「#1 漏同步 N 則」並以 exit 12 結束（#807）。exit 碼的優先序是換手 10 → 名額空缺 11 → 漏同步 12，同時成立時用前面的碼，但各段照印；有本 session 的換手標記時只印出、exit 0。open Issue 或 PR 超過 100 個、單一 Issue 留言超過 100 則時也印「未查完」並寫出沒讀到的範圍。

印多少（#1836，決定 [8000866003](https://github.com/YiCheng0608/stock-lab/issues/1836#issuecomment-8000866003)）：session 的第一次平常巡邏與每次壓縮後的第一次印完整版，之後縮短；`--overview` 從第一次就縮；`--full` 一律印完整版（平常巡邏與 `--overview` 都可以加）。

- 表頭只有整行符合「正常」樣子的才併進「正常：…」那一行（看門狗最後一列比 monitor 讀到時舊超過 60 分鐘就不算）；不正常、讀不到、認不得的照印。
- 名額明細、待辦、還沒到期且條件也還沒成立的承諾，這個 session 印過而內容沒變的才縮，仍留單號、承諾 id 與時間。`--overview` 的名額明細改在各單那一行，不喚醒的事件一則一行；`--overview <單號>` 時印過的事件只留 seq、種類與單號。
- 未回覆的提問、已到期或條件成立的承諾、名額總行與換手、名額空缺、漏同步的最後一行一律照印；結束碼 0 時的最後一行「其餘依手冊…」縮短；平常巡邏與 `--overview` 的未處理事件也是。
- 印過哪些行記在 `logs/compactions/<session id>.patrol-seen.json`（只存雜湊與當時的壓縮次數，以暫存檔加 rename 寫）；讀不到、格式不對、寫不進去都當成沒印過。
- 現況頁索引：兌現的承諾列到前任接手的時間（退役清單倒數第二筆的 `retired_at`，至少 6 小時；讀不到或不到兩筆就列 24 小時），沒有兌現留言的一律列出；#1 的「待使用者」後面有 `決定：` 連到它時印一行並附那則的 id。

「磁碟：…」那一行（#1760）是主機與 Docker VM 的可用空間、門檻與上次自動清理的時間；低於門檻標「低於門檻」，量不到寫「讀不到」與原因，不影響 exit。下一行「只列不刪」是上次清理時要人決定的：有單號的 DB 副本與大項目，以及沒人用的匿名 volume（`anonymous_volumes` 不是 `"delete"` 時）。規則見 [LOCAL「磁碟不足自動清理」](LOCAL.md#磁碟不足自動清理)。

未處理事件每行前面標分級（`急件`、`立即`、`搭下一次`），表頭寫搭下一次的有幾個、還沒被喚醒涵蓋的最晚何時喚醒（UTC）。不喚醒的事件另列在「不喚醒的事件」下：統籌用 `comment.sh` 發的留言（含 `deploy.sh` 的 #1 留言）、PR 離開 open 清單（`pr_gone`）、與同 PR 同 head 的新 CI 結果同一輪出現的 `CLEAN`／`UNSTABLE` merge 狀態、monitor 自己在 #1 的「請開統籌」、`回報：開工`／`回報：收到…`、任務 PR 已離開 open 的工程師 session（#711）；它們照樣記進佇列，但不算未處理、不喚醒，也不計入 60 分鐘「請開統籌」，看過即可，不用處理（#440）。`gh_auth` 事件（GitHub 拒絕容器的 `GH_TOKEN`，看門狗與 monitor 都無法留言）由統籌用本機 gh 在 #1 留言「待使用者」請換 token（[容器內的 claude 與 gh 認證（.env）](SETUP.md#容器內的-claude-與-gh-認證env)），同一台北日只有一個這種事件。心跳檔若屬於另一個 session 且不到 60 分鐘，又沒有它的換手標記，就不覆寫並非 0 結束；確定要接手才加 `--take-over`。

## 並行名額的判定

統籌手冊[無人值守運作](../COORDINATOR.md#無人值守運作)「並行名額」的判定（統籌寫 review 的第一行與「等外部」宣告的寫法留在手冊）：

名額由 patrol 經 [`slots.py`](../../tools/ops/slots.py) 計算（#727，決定 [6882324819](https://github.com/YiCheng0608/stock-lab/issues/727#issuecomment-6882324819)）。review 第一行沒有手冊寫的那兩段，程式就讀不到。待辦照看板位置列；依賴只寫在本文而沒設 blocked-by，patrol 不一定讀得到。

表頭印「名額：已用 N／3（算：…；不算：…）」，下面每張一行寫判定與依據的留言連結。

- **任務**：本機 `git worktree list` 裡目錄名是 `task-<n>-*`（`dispatch.sh` 建的），或 branch 是 `task/<n>-*` 的 worktree；兩者的單號不同時以目錄名為準（#1799，規則只寫在 [`coordinator_json.py`](../../tools/ops/coordinator_json.py) 的 `task_issue`，現況頁與 monitor 的事件也用它）。同一 Issue 有多個 worktree 算一張。
- **在別的分支（算）**：任務的 worktree 現在不在 `task/<n>-*` 上（切到別的 branch，或 detached HEAD），表示正在上面改東西，不論 PR 是不是只等合併、有沒有宣告等外部都算進名額，印「開發中，在別的分支 `<分支>`」；切回去後照下面各條判（#1799）。
- **只等合併（不算）**：PR open，PR 上最新一則帶統籌標記的 `review：` 第一行有「可合併，必修 0 項」與 `` head `<sha>` ``，之後 PR 只有 update-branch 的 merge commit（2 個 parent、committer 是 GitHub），PR head 最新一個 `required` check 不是紅（不用 rollup 的總狀態：同 head 被新 run 取消的舊 run 會讓它變 FAILURE），最新一個本文檢查 `pr`（workflow `PR`）也不是紅（還在跑不算紅，#1758），本機 worktree 沒有未 commit 的改動、HEAD 在 PR 的 commit 裡。PR 已合併、還沒結案的也不算（已合併，等結案）。
- **等外部（不算）**：宣告的寫法留在手冊。本機 HEAD 不是宣告的 sha、工作樹有改動、之後有 `提問：` 或沒有統籌標記的其他 `回報：`、或已過預計時點，就失效、算進名額。
- **其餘都算**：開發中（沒有 PR）、review 中、有必修、CI 紅；讀不到的（git status 失敗、留言或 commit 超過一頁）算進名額並印「判定不了（原因）」。GitHub 沒讀到（gh 失敗、`--max-gh 0`）時每張都是判定不了，名額行標「未查完」，不判定空額。
- **待辦與依賴**：有空額時列看板「待辦」（project 1 的看板位置順序，milestone 只印出；只列 open 的 `[任務]`、還沒有 task worktree 的）前幾張。GitHub blocked-by 有 open 的單，或本文「依賴的任務／資料：」那一行在等 open 的 Issue 或 PR（同一句裡（以「。」「；」「;」切）出現在「後」之前、和「後」之間有「合併」「完成」「結案」「驗收」其一的 `#n`，例如「#725（登記）合併後派」；只是參考的「#721（規格改版）」與「#729 拿掉…標示後的版本」不算），就印「有依賴，等 #…」、不算可派。依賴行裡有一句（同樣以「。」「；」「;」切）標「（外部）」或「(外部)」，是 GitHub 外的事件，例如 #927 的「櫃買中心公告實施日（外部）」，也印「有依賴，等 外部（本文）：<那一句>」（超過 60 字截斷）、不算可派；待辦只剩這類單時不印「請派工」、不 exit 11（#987）。外部事件發生後由統籌改掉那一句的標記，例如改成「（已公告：<連結>）」，單就回到可派；沒有另外的解除語法。
- **會失敗**：有空額而待辦有可派的單時，最後一行印「名額空缺 M 個，請派工：#n」、exit 11。換手條件同時成立時它印在換手那行之前、exit 10；有本 session 的換手標記時只印出、exit 0；台北 21:30～23:30 daily 時段[放行](#daily-時段的放行)前也只印出，exit 0，但同時有 #1 漏同步時是 exit 12（#807）。
- **研究單不足**（#1582）：有空額、待辦沒有可派的單、open 的 `research-loop` 單少於 2 張、又不在 daily 時段（或已[放行](#daily-時段的放行)）時，最後一行印「研究單 n／2 張，名額空 m 個，待辦沒有可派的單：照 research-loop 開研究單（patrol exit 13）」、exit 13。處理：照 [research-loop skill](../../.claude/skills/research-loop/SKILL.md) 開研究單。
  - **已查過沒有可開的項目**（#1892）：在 #1314 留完「沒有可開的項目」後跑 `bash tools/ops/patrol.sh --no-topic <那則留言的連結>`。它打 1 次 gh 驗留言，寫 `logs/no-topic.json` 就結束，不寫心跳；下一次 patrol 起生效。
    - 只收 #1314 上、帶統籌標記、第一行含「沒有可開的項目」、留言未滿 7 天的。網址不是 Issue 留言連結 exit 64，留言不合格 exit 65，GitHub 讀不到 exit 1，git 讀不到或寫不進去 exit 2；都什麼也不寫。
    - 有效時仍 exit 13，最後一行後面加「；已查過，下次每日提醒：<留言連結>」，monitor 改成每天提醒一次。
    - 每次 patrol 重新判定：五個研究輸入（`slots.py` 的 `NO_TOPIC_INPUTS`）在本機 `origin/master` 的內容都沒變、#1314 本文在留言之後沒改過（同一次 GraphQL 的 `lastEditedAt`，不多打 gh），而且留言未滿 7 天，才算有效。7 天從留言建立時起算，拿舊留言再記一次不會延長。讀不到或算不出就當無效，照舊每小時提醒；只有 #1314 的編輯時間，GitHub 沒讀到時沿用上一次讀到的。
  - 張數用同一次 GraphQL 的 `research` 別名（`totalCount`）數，不多打 gh。讀不到時印「研究單：未查完」、不當 0 張、不 exit 13。
  - 先後：換手 10、名額 11、#1 漏同步 12 都在它之前。同時有漏同步時，研究單那行照印、最後一行是 12 的。換手條件成立時印在換手那行之前（不開單）；有換手標記時只印出、exit 0。
  - 名額判定之後的每條結束路徑（含 `--overview`、`--done`、exit 10）都以暫存檔加 rename 寫 `logs/slots-verdict.json`。名額判定之前就結束的不寫：exit 3（心跳屬於別的 session）、`--heartbeat-only`、exit 2／64。
    - 欄位：`at`、`exit`、`marker`（本 session 的換手標記）、`slots_exit`、`held`（daily 時段內只印出的 11／13 是 `daily`）、`free`、`research_open`、`dispatchable`；`no_topic`（#1892）是 `valid`、`url`、失效的原因 `reason`，以及最近一次讀到的 #1314 本文編輯時間 `list_edited_at`。
    - 判定不了（GitHub、看板或研究單張數沒讀到）時，保留上一次已判定的欄位，另記 `unread_at`、`unread_exit`；`no_topic` 照樣重新判定，`list_edited_at` 沿用上一次的。
    - monitor 依它每小時提醒一次（已查過而有效時每天一次），見 [MONITOR 名額提醒](MONITOR.md)。
- **blocked-by 的設法**（手冊「待辦隊列」）：`gh api -X POST repos/YiCheng0608/stock-lab/issues/<n>/dependencies/blocked_by -F issue_id=<被依賴的 Issue 的 id>`。
- **待辦沒有可派的單**：照 [research-loop skill](../../.claude/skills/research-loop/SKILL.md) 從研究候選清單 [#1314](https://github.com/YiCheng0608/stock-lab/issues/1314) 開研究單，同時最多 2 張，留 1 個名額給產品單與急件（#1 [7451678848](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7451678848)）。研究單加 `research-loop` label；patrol 用這個 label 數張數，少於 2 張時 exit 13（上面「研究單不足」）。

## 研究單結案接續

結掉帶 `research-loop` label 的單時，在同一輪做完下面幾步，不等其他研究單，也不等每天的名額提醒（#1 [決定 8092256133](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8092256133)）：

1. 照[結案](../WORKFLOW.md#任務流程)做完，把 [#1314](https://github.com/YiCheng0608/stock-lab/issues/1314) 對應的列改成完成。
2. 看這張單的「下一步」與缺口，跑 `python3.12 tools/research/topic_index.py next`。有題目就先 `check` 查重；合格、有名額、不在 daily 時段，就當下開單並派工。
3. 沒有題目就照 [research-loop](../../.claude/skills/research-loop/SKILL.md) 留「沒有可開的項目」與重開條件，並跑 `patrol.sh --no-topic`。不為了接續而重開沒過的題目，也不放寬條件。
   - 沒有題目時，由 GPT-assistant（`close_notify_to` 的對象）主動獨立查重、提案（#1 [決定 8113355168](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8113355168)）；它也找不到合格的，才列試過的題目、不開的原因與重開條件。統籌照 research-loop 找題照舊。
   - **不等結案才找下一批**（#1 [決定 8117907800](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8117907800)）：#1314 沒有「候選」時，`patrol.sh` 會列「要請 GPT-assistant 找題」與命令，照著跑就好，不自己另外送。派出最後一張或駁回最後一個候選之後，在同一輪再跑一次 `patrol.sh`。對方回了接手、自己先說要找，或回了結果，也要用同一個工具記下，見[找題請求](#找題請求)。
   - 提回來的合格題目先寫進 #1314，有空額就派；初篩照[歷史初篩](../spec/evidence.md#歷史初篩)整批凍結，不套診斷四項。其他題照原准入規則。
   - 任一方開始查之前，先用 Orca 告訴對方題目，對方回有沒有人在查。
   - 提案由統籌以 `決定：` 核准後才開單。派工只由統籌做，同一題就不會派兩次。
4. 通知 Home Chat：把下面四欄寫成一個 UTF-8 檔，跑 `python3.12 tools/ops/close_notify.py send <單號> --file <檔>`。細節見[結案通知](#結案通知)。

   ```text
   結案單：#<單號> <題目>
   結果：<一兩句>
   下一步：<接著開哪一題；沒有題目就寫原因，並寫「由 GPT-assistant 主動獨立查重、提案」>
   卡住的事：無
   ```

   - 送失敗不擋第 2 步：`patrol.sh` 會一直列著，附補送的命令。
   - 對方只是回覆收到就不用處理，也不再回；另外提問才處理。

沒有新增排程。

### 結案通知

[`close_notify.py`](../../tools/ops/close_notify.py)（#1918）讓每次結案只通知一次。對象是 [`workflow.json`](WORKFLOW_CONFIG.md#鍵) 的 `close_notify_to`，沒設就整個不動作。

- **記下要送**：`close_task.sh` 最後一步對帶 `research-loop` label、已關閉的單，在 `<資料目錄>/logs/close-notify.jsonl` 記一筆待送。exit 0 與 exit 4（只有看板沒設成）都記，結案沒做完就不記。去重鍵是單號加關單時間，重開再關算新的一筆，但要再跑 `close_task.sh` 或 `close_notify.py add <單號>` 才會記下。`steps` 有 `close_notify_failed` 時結案照樣完成，照 stderr 印的 `add` 命令補記。
- **送出**：四欄缺一、空白、重複，或「結案單：」沒寫到那張單號，都不送。已送過的再跑只印 `messageId`。
- **巡邏**：`patrol.sh` 在承諾後面列還沒送的，附命令；都送了就不印。紀錄在資料目錄，換手後新統籌看到同一批。

| `patrol.sh` 寫的 | 意思 | 怎麼做 |
| --- | --- | --- |
| 待送 | 還沒送過 | 寫四欄，照命令送 |
| 沒有送到 | 確定沒送到 | 照命令補送，不用再給檔，內容沿用紀錄檔的 |
| 結果不明 | 送了但沒有得到答案 | 2 分鐘後照命令再跑，腳本先查有沒有送到。一直不明就先問對方有沒有收到，再跑 `drop <單號> --reason <理由>` |
| 查不出有沒有送到 | 第一次送已超過 30 天，Orca 不留收據了 | 先問對方，再 `drop` |
| 第 N 列讀不懂 | 紀錄檔壞了一列，全部先不送：那一列可能記著用過的 ID | 修好那一列 |

不會重複送的原因：腳本自己先產生一個 UUID 寫進紀錄檔，同一筆不管送幾次都帶 `--retry-request <同一個 UUID>` 與同樣的內容，Orca 只收一則。自己先產生 UUID 不在 Orca 的說明範圍內，是 Orca 1.4.322 實測的結果（[8092545172](https://github.com/YiCheng0608/stock-lab/issues/1918#issuecomment-8092545172)）；Orca 改版後要重驗時，照[那則提問的步驟](https://github.com/YiCheng0608/stock-lab/issues/1918#issuecomment-8092430675)再跑一次。

### 找題請求

**先補初篩候選，再處理外搜**（[#2003](https://github.com/YiCheng0608/stock-lab/issues/2003)）。每次退題、領走或結案就巡查。研究有空額、非 daily 且可領候選不足兩張時，先看本機盤點。不增研究名額，研究 DB 仍一次一人。沒有合理機制就列缺口，不湊數。

1. 巡查從 #1314 已完成的凍結名單列出未做的角色。用印出的 `claim --event screen:…` 與完整對話 ID 領取，先查重，再依 [research-loop](../../.claude/skills/research-loop/SKILL.md) 提報。無人時只自動比對清單結構、列出來源、對照、可行性檢查與待領命令。不得自動查文獻、讀報酬、派工或升級。
2. 只盤點 #1985 探索段可用 `python3.12 tools/research/topic_index.py coverage <evidence/1985/out/source>`。只取三榜 picks.csv 的 signal_date、rank、exchange、symbol，列訊號日交集、雙方滿 20 檔的日數、輪取相對 H2 換掉的總席次和輸入摘要。這是名單層檢查，未檢查成交。留盤點輸出與時間。另記上一張結案至下一實驗第一筆實際執行紀錄的秒數與憑證。只有派工、查重、盤點或有人領取時仍寫「等待中」。
3. 統籌裁決後用 `result --request-id <編號> --none --text <原因> --data <資料> --gap <缺口> --searched-none --no-next <缺什麼>`，已加候選改用 `--proposal`。再巡查下一格。這條路沿用同一把鎖與日誌，兩小時後拒絕舊結果，同格補位一次，之後換格。拒絕過的格子不因換日或換手重試。原本等待月檢的時間保留，阻塞僅限原題。其他外搜用 `claim --event item:…`、`claim --event issue:…` 或 `taken` 加 `--data <資料> --gap <缺口>`，另領時照原值回報並用 `--no-next`，不取代舊批次。新來源仍先問使用者。
4. 下列請求、額度及跨日規則用於外部找題。候選耗盡、有研究空額且外搜有餘額時，統籌處理下列交接。


1. 能送請求時照下表送。若巡查印「統籌接手找題探索」，現任統籌立即用列出的 `claim --event explore:…` 和自己的完整對話 ID 領取，不發第三則通知。事件含上輪編號與台北日，換手後重跑巡查，舊鍵失效就停止。距上一輪結束滿兩小時仍無人領，收到補位提醒的統籌沿用同一鍵。領取成功時若有還沒到期的下一批，會印出那四欄，記結果時照抄（有新依據就連同 `--next-basis`），漏抄就不會再提醒。已有指定批次在兩小時內到期時等到期事件。有人在查就核對原編號，不能搶領。
2. **探索**先列 [已量測缺口](../spec/backtest_data.md) 的出處，對照 #1314 歷次裁決、查重索引和已篩文獻。逐一找沒有覆蓋的缺口或有可核對新依據的方向（來源版本、缺口新量測、未篩的原始研究），寫出不同的因果機制、可用時點、對照與推翻條件。只調參、換名稱或沒有新依據的舊題停在查重，不讀報酬。不把待公布的月檢當作已取得的資料。
3. **文獻直登**按 [research-loop](../../.claude/skills/research-loop/SKILL.md) 各處適用條件與 [#1314 三關](https://github.com/YiCheng0608/stock-lab/issues/1314#issuecomment-8156576147)。先提報、經裁決再查文獻，第六處再搜條件、預算、停搜與登記標準照舊。實查照實扣額，不能為填空額開單。
4. **收尾**有不同方向依下方立即續領。探索無可行題時在 #1314 記查過哪些缺口、排除依據及缺什麼。用 `result --none --blocked "<具體阻塞>"` 搭配下方實查與本輪資料、缺口、編號，另填 `--next-data "<可驗的重啟事件或資料版本>" --next-gap "<待驗缺口>" --next-owner "<負責人>" --next-at <最早核對時間>`。保留仍有效的月檢承諾。有題目、裁決同意並寫成 #1314「候選」之後，用 `result --proposal --no-next "<理由>"`；領取時印了原定的下一批，就把 `--no-next` 換成照抄那四欄。重啟時間到，提醒會印出阻塞原因：先跑 `taken --owner <對話 ID> --note <核對什麼>` 接下這一批，核對事件是否發生，不是直接 `send`。沒發生就用 `result --none --blocked … --searched-none` 更新阻塞與下次可驗時間，不重搜；下一批照抄 `taken` 印出的四欄，只改 `--next-at`（提醒裡的資料與缺口會截短，不要照提醒抄）；發生了才查重提案。提前有新證據先在 #1314 留 `決定：` 再巡查。狀態不變且未到期，跨日也不為此題重發。

**跨對話領取與續查（#1981）。** 部署完成、管理 checkout 更新且統籌通知切換後，一律在管理 checkout 用共用的正式紀錄。收到請求時照訊息跑下列命令。研究單結案沿用通知的 `issue:<單號>@<UTC 關單時間>`，例如 `issue:1916@2026-10-25T11:50:00Z`。自主找題用原始 Item 編號與觸發的台北時間（精確到分鐘），例如 `item:68@2026-12-30T13:00`。同一事件各對話沿用同一鍵，重送也不改成收件時間。另一個排程時點或重開再關才換鍵。已有請求就用請求 UUID，不另造鍵。

將下列尖括號連同內容換成實際值，從 Orca 對話資訊取得完整對話 ID。

```text
python3.12 tools/ops/topic_request.py claim --event "request:<通知所附的 UUID>" --owner "<本對話的 Orca session ID>" --note "<要核對的方向>"
```

- `--owner` 填自己的 Orca 對話 ID。只有 exit 0 且印「領取成功」的對話回報接手、編號與題目，其餘停止。daily 時段等放行。統籌不另記 `accept`。先查重、送統籌裁決，同意後才能查文獻。開單派工由統籌做。
- 統籌留完 #1314 `決定：` 才跑下方 `result`，加 `--request-id <本輪編號>`。結案、否決時核對在途、實查日帳、歷次資料與缺口。有餘額、無候選且有不同方向或新依據，當回合填下一批四欄，`--next-at now`、`--next-owner` 填原對話 ID。工具在同一把鎖內記結果與續領，統籌把印出的新編號與指示回給該對話，立即查重提案，不再 claim，不消耗通知。08、13、19 時只補漏。
- daily 時段改填放行後時間。額滿排隔天以後，一般輪無題用 `--no-next` 寫原因、重開條件、最早日期，不反覆重試。已有候選改開單。
- `taken` 會印出本輪編號。補位填 `--owner <補位對話 ID>`，記結果時必須帶該編號，可立即續領並有逾時提醒。舊版可省略負責人。
- 確認中斷後由統籌立即核實已查類數、記結果並用 `taken` 補位。領取滿 2 小時未結束時 monitor 提醒統籌核對，不直接搶走進行中的工作。滿 24 小時失效後同一事件仍不能重領，由統籌核對後用 `taken` 補位。遲到的舊編號不能結束新一輪。

[`topic_request.py`](../../tools/ops/topic_request.py)（#1963、#1969）在 #1314 本文的表沒有「候選」的列時，提醒統籌請 `close_notify_to` 的對象找下一批題目，不看研究單在做幾張。`patrol.sh` 只列出命令，不送，也不影響 exit；命令前面都是 `python3.12 tools/ops/topic_request.py`。

| 什麼時候 | 跑什麼 |
| --- | --- |
| `patrol.sh` 列「要請…找題」 | `send` |
| 舊版未用 `claim` 的對話回了「接手」 | `accept`（可加 `--note <對方說的>`） |
| 「沒有人接」（送達滿 2 小時沒回接手） | 由統籌補位：`taken --note <在找什麼> --owner <補位對話 ID>` |
| 舊版未用 `claim` 的對話自己先說要找題 | `taken --note <在找什麼>` |
| 找完了 | 先裁決、留完這一輪的 `決定：`，再記 `result`（下面的寫法） |
| 「上次結果不明」 | 2 分鐘後再跑 `send`，腳本先查有沒有送到。一直不明就問對方：有附領取編號不用另記，只有舊版已接手才記 `accept`；沒收到就 `drop --reason <理由>`。這時不能記 `taken` |
| 「查不出有沒有送到」（第一次送已超過 30 天） | 先問對方，再 `drop --reason <理由>` |
| 「判定不了」 | 照印的原因修：GitHub 沒讀到就再跑一次；表或紀錄檔讀不懂就修好那一列 |

記結果的寫法（#1969），缺一項就不寫入：

```text
python3.12 tools/ops/topic_request.py result --none（沒找到）或 --proposal（有提案） --text <一句結果>
  --searched <類別>（每類寫一次，最多 3 次）或 --searched-none
  --next-data <資料> --next-gap <缺口> --next-owner <誰> --next-at 2026-12-30T13:00+08:00
    或 --no-next <理由，含重開條件與最早日期>
  --data <這一輪查的資料> --gap <這一輪查的缺口>
```

- **實查類別**：實際搜過、篩讀過的才算。查重就停的舊題、統籌裁定不查的、只數既有資料的不算，寫 `--searched-none`。跨夜的一輪加 `--searched-on YYYY-MM-DD`，算在實際查的那天；不寫就算在記結果的那天。
- **`--data`、`--gap`**：這一輪接的是請求裡指定的下一批時可以省略。
- **以前查過的同一組資料與缺口**不能再列為下一批，除非用 `--next-basis` 寫新依據（資料版本、缺口的新量測或文獻連結）；用過的依據不算新的。兩個例外可省略 `--next-basis`：一是順延，領取的那一批已到接手時間，本輪標記 `--blocked` 且實查零類，本輪與下一批均沿用領取時的資料和缺口（原批次有新依據就照帶），只把核對時間往後延；二是原樣保留，下一批和目前待接的那一批資料、缺口、時間完全相同，而且本輪查的不是那一批，或只是提早核對（`--blocked` 且實查零類）。
- **當天已滿 6 類**時照樣要寫下一批，接手時間要在明天以後。接手時間最晚寫到 60 天以後。

規則：

- **同一個狀態每個台北日只請一次**，除明列阻塞外，隔天狀態沒變也可以再請。狀態是「候選」列、open 的 `research-loop` 單號、#1314 最新一則統籌的 `決定：`。`回報：`、`--no-topic`、送請求與記結果都不改變它。
- **下一批的接手時間到了**，沒有新的 `send` 或 `taken`，同一天、同一個狀態也會列。請求會寫明那四欄與今天還能實查幾類。
- **裁決完、`決定：` 都留好了，才記 `result`**。在那之前是「找題中」，不會列請求。先記再留 `決定：`，下一次 `patrol.sh` 就會提早列請求，照跑會真的多送一則。
  - **沒找到**：送出時與記結果時的狀態當天都算找過，所以途中與收尾的 `決定：` 不會多請一次。
  - **有提案**：只有送出時的狀態算找過，所以駁回提案後記結果，會再列一次。
- `result` 記到 24 小時內最新的那一次，沒有才記到更早的，並印出記到哪一次。
- **送達不等於有人在找**：記了 `claim`、續領、`taken` 或舊版 `accept` 才算，印「找題中」，從那時起滿 24 小時沒有結果就失效。送達後還沒回接手時不再送第二則，滿 24 小時才失效。統籌補位之後對方才回接手，`accept` 不寫入，並印出現在是誰在找。
- **外搜每個台北日最多請 2 次、實查 6 類**，任一個到了就不送，也不列請求。只滿 2 次、實查還有餘額時，照上面第 1 點改列統籌探索；滿 6 類時外搜探索也不列，`claim`、`taken` 都不收。自己先說要找的（`taken`）不占那 2 次。實際查超過 6 類時照實記下並印警告。#1969 之前的紀錄沒有類別，印「沒有記」，不當成 0 類。daily 時段（[放行](#daily-時段的放行)前）不列也不送。
- **結果不明時不產生新的請求**，換日或狀態改變也一樣；重送的 UUID 與內容相同，Orca 只收一則，原理同[結案通知](#結案通知)。
- **會叫醒統籌**：除上述探索外，#1314 沒有「候選」（同一個台北日、同一輪之內、研究單沒變只記一次，新的 `決定：` 不重複記；候選從有變沒有，或又結束一輪而且可以再請，再記一次）、隔天可以再請、接手時間到了沒人接、送達滿 2 小時沒回接手、領取滿 2 小時未結束，各記一則事件，見 [MONITOR](MONITOR.md)「找題請求到期」。
- 紀錄在 `<資料目錄>/logs/topic-request.jsonl`，換手後看到同一份；最近一次讀到的狀態在同一個目錄的 `topic-state.json`，給 monitor 用。`send`、`claim`、`taken`、`result --none` 和立即續領的 `result --proposal --next-at now` 各打 1 次 gh，`accept`、其餘 `result --proposal` 不打，`patrol.sh` 沿用自己那一次。

## daily 時段的放行

判斷只寫在 [`daily_gate.py`](../../tools/ops/daily_gate.py)（#1838），依據是當天的 daily 日誌：

| 台北時間 | 能不能起跑 |
| --- | --- |
| 21:15～21:30 | 不起跑；已在跑而會自己停的，21:30 才停。派工到 21:30 才停 |
| 21:30 起，那輪還沒成功 | 不行 |
| 那輪成功後～22:50 | 可以。中途停不下來的，要估計能在 22:50 前結束 |
| 22:50 起，23:00 那輪還沒跑完 | 不行；會自己停的在 22:50 停 |
| 23:00 那輪 `exit=0` 結束後 | 可以，不看估計時間 |
| 23:30 起 | 可以，不看日誌 |

- **成功**：排程的那一輪（`trigger=scheduler`、21:30 以後起跑）`exit=0`，而且印出的結果是 `"status": "success"`。只看 `exit=0` 不夠：因記憶體不足或維護模式跳過、休市日也是 0。部分成功不放行，那晚 23:00 才是真的在補。
- **照舊禁到 23:30**：失敗、還在跑、有一輪因 `already_running` 跳過（另一輪可能還沒跑完）、日誌讀不到或看不懂、日期不是今天、23:00 那輪不是 `exit=0`。
- **起跑前問**：`python3.12 tools/ops/daily_gate.py check --minutes <估計分鐘>`，可以是 exit 0，不行是 exit 1 並印原因。研究容器的參數見 [RESEARCH_DB「回補怎麼跑」](RESEARCH_DB.md#回補怎麼跑)。可用記憶體的檢查照舊。接近 22:50 不要起跑：會自己停的工具到 22:49 都還能起跑，但離 23:00 那輪只剩約 10 分鐘。
- **不放行的**：承諾的 `--due`（登記時還不知道那晚會不會成功）、磁碟清理、`chips short-balance --apply`（它 21:25～23:30 自己會停），以及對外抓資料的時段。

## monitor 與看門狗的留言

- **monitor 的留言**：佇列有事件等了 60 分鐘、這段期間統籌心跳都沒更新時，monitor 在 #1 留言「待使用者：請開統籌」（同一心跳只留一則），不自己開 session（#1 [6245309556](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6245309556)、[6320448594](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6320448594)）。monitor 停擺超過 10 分鐘由看門狗在 #1 留言（[排程看門狗](WATCHDOG.md)）。

**承諾到期**（[#1894](https://github.com/YiCheng0608/stock-lab/issues/1894)）：承諾檔裡的承諾到期時，monitor 記 `commitment_due` 事件叫醒統籌，之後每 24 小時沒兌現再叫一次，換手或重開都不受影響，不必再排一次性的定時工作。收到時照承諾做，做完 `commit.sh done`；要延後就用 `--replaces` 改期。只標記事件 `--done` 不算兌現。沒寫進承諾檔的不會提醒，寫法見下面[承諾的欄位與檢查](#承諾的欄位與檢查)。規則見 [MONITOR「承諾到期」](MONITOR.md#統籌事件-monitor)。

**流程健檢**（#1762）：佇列有 `process_health` 事件時照它列的處理，超過上限的找原因，讀不到的先修到讀得到。事件寫「每週檢查到期」就跑 `bash tools/ops/process_health.sh weekly`，約幾分鐘；沒跑完的話，隔天的事件會再提。印出的「現在就能做」的單當天排進去。它開的單是模型的結論，動工前先核對引的那兩處。上限與規則見 [MONITOR「流程健檢」](MONITOR.md#統籌事件-monitor)。

## 決策落地的比對

統籌手冊[無人值守運作](../COORDINATOR.md#無人值守運作)「決策落地」的細節與漏同步檢查：

#1 本文的決策索引只列仍有效的決策、待使用者事項與現任統籌，每條附留言連結。新統籌接手時只讀「待使用者」與「尚未完整落地的決策」（#1836），所以 repo 文件還沒寫全的決定要放在「尚未完整落地」，寫進文件後才縮成一行移到「已落地」；三個段落的標題與先後不要改，接手文的命令靠它們。一次性的決定是同意某個 PR 合併、確認某天的通知有收到這類用完就沒有後續的，統籌在那則 `決定：`／`統籌承諾：` 裡另起一行寫 `本文：不同步（<原因>）`。

漏同步由 `patrol.sh` 檢查（#807）：#1 最近 100 則留言裡，第一行是 `決定：`（含 `決定（補充…）`）、`統籌承諾：`，或沒有統籌標記的留言，id 不在本文、也不早於本文的歸檔留言，又沒有被涵蓋，就列出來、exit 12。本文寫留言連結（`issuecomment-<id>`）或只寫 id（6 位數以上，例如 `[6911025182]`）都算有寫。歸檔留言寫在本文唯一一行以 `歸檔：` 開頭的行，那一行只放一個 #1 留言連結，例如 `歸檔：[<id>](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-<id>)（2026-11-16 整理前的本文全文）`；id 小於等於它的留言都算已歸檔。`歸檔：` 開頭的行超過一行，或那一行沒有連結、有多個 #1 連結時，印「未查完」，不列任何一則。id 在本文、早於歸檔留言，或帶這個標記的統籌留言，內文提到的留言 id（例如「回覆 [id]」回覆的使用者「同意」）也算涵蓋；只往下算一層。不列的有：monitor、看門狗、`deploy.sh` 的自動留言（內文有「`tools/ops/<腳本>` 自動留言」），以及沒有統籌標記的 `部署：`、`回報：統籌 session 更換`、`回報：開工`、`回報：收到`。已被取代的決定：取代它的留言已同步進本文、內文又寫了舊決定的 id 時，就算涵蓋；也可以在本文寫上它的 id 並註明「已取代」。本文超過上限（`governance_body_limit`）時表頭會提示，請整理成只列仍有效的決策。

## 承諾的欄位與檢查

統籌手冊[無人值守運作](../COORDINATOR.md#無人值守運作)「統籌承諾」裡 `commit.sh add` 的寫法（#1759，決定 [7958303384](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7958303384) 第 5 點）。時間寫成 `2026-11-07T09:23+08:00`，沒有固定時點寫 `none`。多個值用逗號分隔，值不加 `#`。

要寫承諾的例子：偏離手冊的，如合併後先不清 worktree；日後某個時點的，如隔天的實測、21:30 daily 後的核對。留言照[留言類型](../WORKFLOW.md#留言類型)。衝突或說不出為什麼不能現在做就被擋。週間休市日自己查（#253）。`patrol.sh` 沒列的用 `commit.sh list` 看，接手日誌也有；換手後由新統籌兌現。

| 參數 | 寫什麼 | 承諾檔欄位 |
| --- | --- | --- |
| `--after 1736,c712` | 等哪張 Issue 或 PR（關閉或合併）、哪則承諾（兌現）；全部成立才算成立。派工後的收尾（決定回覆、review、合併、`close_task`）寫本單自己的號碼：`--due none --after <本單>`，單關閉後 `patrol.sh` 就列出來 | `after`：`["#1736", "c712"]` |
| `--needs research-db` | 執行時要獨占什麼：`research-db`（研究 DB 寫入）、`prod-copy`（正式 DB 副本）、`quiet-docker`（沒有正式環境以外的容器）；`disk:<GB>` 只提醒、不擋 | `needs` |
| `--wait-reason hardware` | 為什麼不能現在做，只收三種：`hardware`（硬體）、`source`（來源還沒公布）、`forward`（前瞻紀錄） | `wait_reason` |
| `--replaces c707,c708` | 這則取代哪幾則未兌現的；寫在同一列，寫入失敗時兩邊都不變。等舊那則的改成等這則。寫入後印出被取代的全文，是別張單的另外標出 | `replaces` |

`add` 在下列情況以 exit 64 拒絕、不寫入，一次印出全部原因與一行改好的完整命令。命令照抄，但 `< >` 要自己填，沒填就再被擋：`<hardware|source|forward>` 選一種，`<c1 還沒做的事>` 寫舊那則剩下的事：

- 這張單已有未兌現的承諾，而沒有用 `--replaces` 取代。取代後舊的不再列出，所以印出的命令在 `--text` 前面留 `<c1 還沒做的事>`，上方印舊那則的全文；把還沒做的抄進去，都做完了就寫已做完。直接自己寫 `--replaces` 時沒有這個空格，要自己抄。
- `--after` 繞成一圈（和現有的先後順序相反；等本單自己關閉不算），或等的那則到期比自己晚。等一張 Issue 也就是等它那則未兌現的承諾。改 `--due` 會排到等它的承諾之後時，先印改那幾則的命令。
- 前後 4 小時內有別的承諾要獨占同一樣東西，而兩則沒有先後關係；`quiet-docker` 和 `research-db`、`prod-copy` 也衝突。過期沒兌現的當作現在到期；沒有到期時間的不比。同時段都要 `disk:<GB>` 只在寫入後提醒，因為到時的可用空間現在不知道。
- `--due` 落在台北 08:15～08:50 或 21:15～23:30（每天都算），或週末到期又提到交易日 job（#1568）。
- 到期在 24 小時以後，或沒有到期也沒有 `--after`，而沒有 `--wait-reason`。三種都不是就現在做。

只看欄位，不讀文字：順序與獨占只寫在 `--text` 裡就檢查不到。舊格式的列照讀、沒有這些欄位，用 `--replaces` 換成新的才會被檢查與提醒。

`patrol.sh` 只把該處理的列全文：已到期、24 小時內到期、`--after` 全部成立（標「條件成立」）。其他印成一行則數，並寫出幾則的 `--after` 沒查到（GitHub 沒讀到或沒讀完）、幾則沒寫到期也沒有 `--after`（只有等待理由也算，巡檢不會再提醒）。Issue 與 PR 開或關讀 patrol 原本那次 GraphQL，不多呼叫 gh。

## 前提與限制

統籌手冊[無人值守運作](../COORDINATOR.md#無人值守運作)「前提與限制」（「確認框只有使用者能選」那一句留在手冊）：

統籌停在權限或信任的確認框時，monitor 不替統籌選；工程師停在確認框由 monitor 的 `engineer_prompt_blocked` 事件喚醒統籌（#873）。

本機與 Orca 保持開機登入（主機 runner 是登入後由 launchd 啟動的 agent；它停了、由容器接手時，喚醒靠統籌 session 啟動的 wake listener，[統籌事件 monitor](MONITOR.md)）；訂閱額度由統籌、工程師與 LLM 批次共用，額度用盡時全部暫停到重置，不視為失敗；合併把關為 CI＋統籌 review＋高風險項獨立 review。

monitor 的喚醒會記 `prompt_blocked`，持續 10 分鐘、至少 2 次後在 #1 留言「待使用者：統籌停在確認框」，同一次停住只留一則，這段期間不留「請開統籌」（#720，[統籌事件 monitor](MONITOR.md)）。這只在佇列有事件要喚醒時才偵測得到；沒有事件等著時停住不會被發現，也不會誤事。

工程師 terminal 停在權限或信任確認框滿 10 分鐘，monitor 發一個「立即」事件 `engineer_prompt_blocked`（Issue、terminal handle、從幾點起、確認框裡命令的第一行；#873，[GUARDRAILS](../GUARDRAILS.md) 對照表、[統籌事件 monitor](MONITOR.md)），patrol 的名額列也標「工程師停在確認框」。monitor 不替工程師選。統籌讀那個 terminal 的畫面判斷：要擋的命令，統籌可以選 No，再在 Issue 留 `決定：` 說怎麼繼續；需要核准的，統籌不代選 Yes，在 #1 留「待使用者」，請使用者到那個 terminal 自己選（[WORKFLOW 任務流程](../WORKFLOW.md#任務流程)：確認框只有使用者能選）。寫記憶目錄的命令已由 `agent_guard.cjs` 直接拒絕，不會再跳框。

## 記憶的維護

統籌手冊[記憶](../COORDINATOR.md#記憶)的細節：

Claude Code 的 project memory（`MEMORY.md` 與它列的記憶檔，每個統籌與工程師 session 開場都載入）在 repo 外，worktree 與管理 checkout 共用同一份。實際位置是 `~/.claude/projects/<slug>/memory/`，`<slug>` 例如 `/Users/me/stock-lab` 是 `-Users-me-stock-lab`。Orca 開的 session 看到的是 `$CLAUDE_CONFIG_DIR/projects/<slug>/memory/`，那是指向實際位置的 symlink。CI 讀不到它，所以由本機檢查維持（#705）。

- **用實際位置改**：經 symlink 寫入會跳確認框（「outside working directory via a symlink」），加 `--add-dir` 也一樣；確認框有時停 100 秒以上，統籌就卡在那裡，佇列和喚醒都停住。寫實際位置不跳框，啟動與 resume 命令不必改（實測 [6880462190](https://github.com/YiCheng0608/stock-lab/issues/705#issuecomment-6880462190)）。
- **誰改**：只有統籌與使用者改記憶（含新增）。工程師 session 不寫記憶目錄：多個 session 同時寫同一份 `MEMORY.md` 會互相覆蓋。checkout 在 `task/*` branch 的 session 以 Edit／Write／NotebookEdit 寫記憶目錄時，實際位置或 symlink 路徑都會被 [`agent_guard.cjs`](../../tools/ops/agent_guard.cjs) 擋下（Bash／PowerShell／Monitor 命令提到記憶目錄也擋，#873，見 [GUARDRAILS](../GUARDRAILS.md)）。工程師把任務讓哪幾則記憶過期（檔案刪除、流程改變、角色改名、坑已編成檢查）寫在 PR 本文「欄位」區的「會過期的記憶」（[PR 模板](../templates/pull-request.md)；沒有就寫「無」，空著時 CI `pr` 規則 f 會紅）。
- **何時改**：結案時，`close_task.sh` 之後（[任務流程](../WORKFLOW.md#任務流程)第 6 步）。照 PR 本文「會過期的記憶」改寫或刪掉那幾則：坑已編成檢查的，改成一句「已由 <檢查> 擋」併入相關主題，或直接刪掉（[encode-lesson](../../.claude/skills/encode-lesson/SKILL.md) 第 6 步）。同步 `MEMORY.md`，改名或刪除時一併改掉別則的 `[[舊名稱]]`，再跑一次 `memory_check.py` 確認通過。平時讀到與現況不符的記憶，也當下改或刪。

## 記憶的檢查

統籌手冊[記憶](../COORDINATOR.md#記憶)的「檢查」：

[`memory_check.py`](../../tools/ops/memory_check.py) 唯讀，會失敗、不是報告。它檢查五項：`MEMORY.md` 不超過 7,000 位元組、每列不超過 240 位元組（每個 session 開場都載入整份索引，#851；細節寫進記憶檔，索引只留提示）；`MEMORY.md` 每列連到一個存在的檔；目錄裡沒有不在索引的檔；`[[連結]]` 都指得到存在的記憶；反引號裡看起來是 repo 路徑的字串在管理 checkout 的 `origin/master` 上存在。判定規則見檔頭；已刪或改名的路徑要留作歷史時寫成 `<路徑>@<commit>`。失敗時每項印一列「<檔>: <檢查>: <原因>」；找不到記憶目錄時以 2 結束，不會靜默通過。兩支腳本會跑它：
- `take_over.sh` 的最後一步 `memory`：失敗時改好記憶，再以 `--from memory` 續跑。
- `close_task.sh` 在清理與索引之後、設看板之前：失敗時以 3 結束，看板不動；改好記憶後以 `close_task.sh <issue> --pr <n>` 續跑。
- 手動跑：在管理 checkout 執行 `python -X utf8 tools/ops/memory_check.py`。目錄可用 `--memory-dir` 或 `STOCK_MEMORY_DIR` 指定，預設依 `CLAUDE_CONFIG_DIR`（沒有時 `~/.claude`）推出。
