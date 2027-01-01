<!-- owns: 統籌事件 monitor -->
# 統籌事件 monitor

`tools/ops/monitor.sh`（bash，不用 LLM）在 macOS 主機由 launchd 常駐（見本節的「主機 runner」，[#1509](https://github.com/YiCheng0608/stock-lab/issues/1509)），scheduler 容器由 serve 每分鐘跑一輪當備援（`STOCK_MONITOR`，見本節的「scheduler 容器裡的 monitor（備援）」），同一時間只有拿到鎖的那一個輪詢（[#316](https://github.com/YiCheng0608/stock-lab/issues/316)；使用者同意新增，算在 #1 [6235419623](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6235419623) 之內，主機 runner 也是），替統籌輪詢 GitHub 與排程，統籌怎麼處理佇列見[統籌手冊「無人值守運作」](../COORDINATOR.md#無人值守運作)。每 60 秒（`--interval`，至少 60）一輪：

- **gh**：每輪最多 2 次，`gh pr list`（open PR 的 CI 與 `mergeStateStatus`）與 repo 層級 `issues/comments?since=`（游標存在 `logs/monitor-state.json`，第一輪往回 1 小時）；要在 #1 留言的那一輪以留言取代查留言。約 120 次／小時，帳號的 5000 次／小時由所有 session 共用。每次 gh 呼叫與喚醒器的每次 orca 呼叫最多 120 秒（`MONITOR_CALL_TIMEOUT`）；`orca worktree list` 與工程師 terminal 清單兩項不影響喚醒，每輪一開始就在背景與 gh 並行，每次呼叫最多 45 秒（worktree 那項成功後還要再跑一次 `orca repo list`，#1948，所以整項最多約 90 秒；`MONITOR_LIST_TIMEOUT`，[#1613](https://github.com/YiCheng0608/stock-lab/issues/1613)；主機上的 `wake_listener.py --terminals` 自己的 orca 呼叫合計最多 35 秒（`TERMINALS_BUDGET`），留 10 秒給記憶體吃緊時的 Python 啟動），寫佇列前才等它們。逾時就當這一項失敗，照常寫心跳，不重試。各呼叫的耗時記在 `monitor.log` 的 `calls` 列（下面的「每輪的呼叫耗時」）。已知限制：monitor 自己的 Python（`event_queue.py`）與時鐘呼叫沒有逾時，卡住時要等心跳超過 10 分鐘，由下一次排程觸發接手。
- **其他來源**：`orca worktree list`（task worktree（目錄名 `task-<n>-*` 或 branch `task/<n>-*`，切到別的 branch 也算，#1799；只算本專案的：Orca 列出全部專案的 worktree，別的 repo 的不算，見下面的「只看本專案」）少於 3 個時記並行名額事件（去重鍵與名額提醒見下面「名額事件與名額提醒」），只當提示：worktree 數含只等合併或只等外部時點的任務，3 個以上時名額仍可能有空。名額只由 `patrol.sh` 判定（[COORDINATOR 並行名額](../COORDINATOR.md#無人值守運作)，#727），monitor 不讀 PR 的 review 與 commit，不改它的判定）、[專案的事件來源](#專案的事件來源)（stock-lab 是排程 daily、news 與看門狗的日誌），以及佇列目錄的 `sessions/*.json`（工程師 session 的 turn hook 寫的狀態檔，#595；hook 怎麼寫、統籌怎麼處理見[工程師 session 的狀態](COORDINATOR_REFERENCE.md#工程師-session-的狀態)；只讀，不呼叫 gh 或 orca）：`stopped` 而 `commented` 不是 true、`ended_at` 超過 30 分鐘記 `engineer_waiting`；`failed` 立即記 `engineer_failed`；`ended` 而該任務的 branch（或它切過去的 branch）仍在這一輪的 task worktree 清單裡記 `engineer_ended`（清單取不到的那一輪不記）。怎麼喚醒見下面的「喚醒分級」；事件文字帶 Issue 號與最後一則訊息的前 120 字，事件另帶 `detail`（完整的最後一則訊息，500 字內），`patrol.sh` 印出來。欄位型別不對的檔不產生事件；讀不了的檔只略過它自己，在 `monitor.log` 記一列 `session_skipped`，同一輪的其他事件與心跳照常。
- **gh 被拒**（#338）：monitor 自己的 gh 呼叫被 GitHub 拒絕（判定與看門狗相同：[`gh_auth.sh`](../../tools/ops/gh_auth.sh)，[容器內的 claude 與 gh 認證（.env）](SETUP.md#容器內的-claude-與-gh-認證env)），就記 `gh_auth` 事件，每台北日一個（`gh_auth:<台北日>`）；專案的事件來源也看到被拒時（stock-lab 是看門狗的 `gh_auth_failed`，見[專案的事件來源](#專案的事件來源)）用同一個 id，同一天只記一次，monitor 自己的那筆先記。這時看門狗與 monitor 都無法在 #1 留言（同一個 `GH_TOKEN`），由被喚醒的統籌用本機 gh 在 #1 留言請使用者換 token。網路錯誤不算。
- **事件**：去重後附加到 `logs/events.jsonl`（格式寫在 [`event_queue.py`](../../tools/ops/event_queue.py) 開頭）。去重鍵：PR 的 CI 結果以 PR、head commit、最新 workflow run 的 run id 與其 `required` 檢查的結論為鍵（同一 run 不重記，re-run 是新事件；被 concurrency 取消的 run 不算：有 job（含 `required` 本身，只剩它在跑時才被取消的情況）是 `cancelled` 的 run，它的 `required` 照 #421 是 success、把判定交給留下的那個 run，而同一秒建立的兩個 run 被取消的可能是 id 較大的那個（PR #842，#843）；沒被取消的 run 裡 id 最大的那個的 `required` 跑完才記（同一 run 裡 `required` 重跑時看最新的一個）；每個 run 都像被取消時（job 超過 `timeout-minutes` 在 rollup 裡也是 `cancelled`），記 `required` 已失敗的 run 裡 id 最大的那個，沒有失敗的才記 id 最大的那個，它 `required` 的 success 記成 `cancelled`、`ci=` 是 failure，不當 success。patrol 的 `ci=` 與名額的「CI 紅」讀同一個 run（`coordinator_json.newest_ci_run`））；本文檢查 `pr`（workflow `PR`，#1758）最新一次跑完而且不是綠時也記 `ci` 事件（急件），以 PR、head commit、它自己的 run id 與結論為鍵，綠不記，名額的「CI 紅」也看它；`mergeStateStatus` 為 `CLEAN`／`DIRTY`／`BEHIND`／`UNSTABLE` 時以 PR、commit 與狀態為鍵；留言以留言 id 為鍵（編輯不重記，monitor 第一輪之前建立的留言不記）；新 PR、PR 離開 open 清單、名額以 task worktree 組合為鍵；gh 被拒以台北日為鍵；`engineer_waiting`、`engineer_failed`、`engineer_ended` 以 session id 與狀態檔的 `ended_at` 為鍵（同一個回合不重記，下一個回合結束是新事件）。重啟後以 `events.jsonl` 去重，已記過與已標記處理（`logs/events-done.jsonl`，統籌以 `patrol.sh --done` 寫入）的事件都不會再出現。
- **不喚醒的事件**（#440）：以下事件照樣寫進 `events.jsonl`，另帶 `quiet` 欄位記原因，`patrol.sh` 在「不喚醒的事件」下列出到被 `--done` 標記為止，但不算未處理（wake listener 回報的 N 也不算）、不喚醒、不讓失敗的喚醒提前重試，也不計入「請開統籌」的 60 分鐘：最後一行是統籌標記的留言（`coordinator_comment`，[`comment.sh`](../../tools/ops/comment.sh) 加上，[統籌留言](../COORDINATOR.md#無人值守運作)）；`pr_gone`；`CLEAN`／`UNSTABLE` 而且同一輪有同 PR 同 head 的新 CI 結果的 merge 狀態（`merge_with_ci`）；#711 起另有 monitor 自己在 #1 的「請開統籌」留言（`monitor_comment`，以 `stale` 列的 URL 或本文的自動留言說明認出）、`回報：開工`／`回報：收到…`（`echo`）、任務 PR 已離開 open 清單的 `engineer_waiting`／`engineer_ended`（`task_pr_gone`）。`DIRTY`、`BEHIND` 與 CI 結果記過之後才變的 merge 狀態照分級喚醒。舊的事件列沒有 `quiet`，照原樣讀，不重算。`deploy.sh` 的 #1 留言經 `comment.sh`，帶統籌標記（#711）。已知限制：PR 沒有合併就關閉、也沒有人留言時，只剩不喚醒的 `pr_gone`，統籌不會被叫醒，要等下次 `patrol.sh` 才看得到。
- **喚醒分級**（#711，[決定 6880209185](https://github.com/YiCheng0608/stock-lab/issues/711#issuecomment-6880209185)）：不是 quiet 的事件帶 `tier` 欄位，決定它多快喚醒；判定在 [`event_queue.py`](../../tools/ops/event_queue.py) 的 `wake_due`，#711 之前的事件列沒有 `tier`，當「立即」。

  | 分級 | 事件 | 喚醒 |
  | --- | --- | --- |
  | 急件 `urgent` | `提問：`；沒有類型的留言（第一行不是 `提問：`／`決定：`／`回報：`／`review：`／`統籌承諾：`）；#1 上的留言（統籌標記與 monitor 自己的除外）；CI 非 success；`DIRTY`；daily 失敗；`gh_auth`；`rate_limit` 以外的 `engineer_failed` | 立即；沒等到閒置時每輪重試 |
  | 立即 `now` | `slots`（#1582 起；之前是搭下一次，12-13 #1578 結案後名額空了一夜沒人叫醒）；`slots_reminder`（#1582）；CI success；`BEHIND`；不與 CI 同輪的 `CLEAN`／`UNSTABLE`；其他有類型的留言（`決定：`、`review：`、`統籌承諾：`）；news 失敗而它前一個 `end` 列沒有失敗或失敗的種類不同（種類＝`exit` 是否非 0 與 `news_llm_exit`；新出現的失敗）；`engineer_prompt_blocked`（#873）；`disk_low`（#1760）；`commitment_due`（#1894）；`topic_due`（#1969） | 立即；失敗的喚醒 10 分鐘後再試 |
  | 搭下一次 `batch` | `回報：`（開工、收到以外）；新 PR（第一個 CI 結果中位數 14 分鐘後到）；`rate_limit` 的 `engineer_failed`（同帳號的統籌也在限額內）；`process_health`（#1762）；news 同一種失敗重複（前一個 `end` 列的種類相同）；daily 成功；任務 PR 還開著、還沒有 PR 或不知道的 `engineer_waiting`／`engineer_ended` | 跟著下一次喚醒；最舊一個沒被喚醒涵蓋的已記錄 15 分鐘（`BATCH_CAP`）時當「立即」喚醒 |

  「任務 PR 已離開 open」：`gh pr list` 多取 `headRefName`，`monitor-state.json` 記 open PR 的 branch（`pr_branches`）與離開 open 的 PR 的 branch 及時間（`gone_branches`，保留 7 天；同一 branch 又有 open PR 就移除）；工程師狀態檔的 `branch` 在 `gone_branches` 裡才算 quiet。state 讀不到或還沒有 `gone_branches`（#711 部署後第一輪）時照搭下一次，不當 quiet。`patrol.sh` 的未處理事件每行前面標分級，表頭加「搭下一次 N 個，最晚 <UTC> 喚醒」（只算還沒被喚醒涵蓋的）。喚醒前後的效果用 [`wake_replay.py`](../../tools/ops/wake_replay.py) 以佇列的**副本**重放（只讀；老式事件以存下的摘要推分級，近似處寫在它開頭）。
- **喚醒**：由 waker 執行（`--waker <命令>`，以 `<命令> <terminal> <文字>` 呼叫，exit 0 已送、3 未閒置、4 停在確認框（#720）、其他為失敗；`none` 表示不喚醒、只記 `wake=deferred`，#338）。預設的 [`orca_wake.sh`](../../tools/ops/orca_wake.sh) 做法如下：有新事件時，對心跳檔（`logs/coordinator-heartbeat.json`）記的 terminal 先 `orca terminal wait --for tui-idle --timeout-ms 15000`，回 `satisfied:true` 才 `orca terminal send` 一句「有 N 個事件，請處理佇列：bash tools/ops/patrol.sh」（與派工同一規則，GUARDRAILS 規則表 #282），結果記成 `events.jsonl` 的 `wake` 列；同一事件只在第一次成功送出時喚醒。沒等到閒置（`not_idle`，terminal 不存在或 wait 逾時也算）或送出失敗（沒有心跳、Orca 拒收）每 10 分鐘再試；還有沒喚醒的急件時每輪都試（上面的「喚醒分級」）。
- **停在確認框**（#720，[決定 6883373444](https://github.com/YiCheng0608/stock-lab/issues/720#issuecomment-6883373444)）：統籌停在權限或信任的確認框時，`orca_wake.sh` exit 4，記成 `prompt_blocked`，不和 `not_idle`、`send_failed` 混在一起；重試節奏和 `not_idle` 相同。有兩種判別方式，2026-11-15 都用工程師自己另開的 terminal 實測過。
  - **wait 逾時**：這時讀 `orca terminal show --json` 的 `result.terminal.agentWait`。框開著時，`tui-idle` 的 wait 會逾時（`{"ok":false,"error":{"code":"timeout"}}`），`agentWait` 是物件，例如 `{"source":"hook","since":<ms>}`；沒停住時它是 `null`。這個欄位不在 Orca 的 CLI 文件裡，取自安裝檔的 `getTerminalInteractiveWait`，Orca 改版後可能失效。所以欄位不存在、不是物件、`show` 失敗或回的不是 JSON 時，照舊記 `not_idle`。
  - **send 被拒**：wait 通過後才跳出框時，send 回 `error.code` `agent_prompt_blocked`；Orca 拒收文字加 Enter，不會落在框上。
  - 11/14 事故（統籌 `4a691b72`）時 Orca 已是這個行為，但舊程式只看 wait，所以記成 `not_idle`。#315 記下的「權限畫面讓 `tui-idle` 回 `satisfied:true`、文字可能落在畫面上」已不成立。
  - monitor 不替統籌選擇確認框，那是使用者的權限決定。
- **統籌停在確認框**：同一個 terminal 連續的 `prompt_blocked` 喚醒，從第一筆到最新一筆滿 10 分鐘、而且至少 2 筆時，下一輪在 #1 留言「待使用者：統籌停在確認框」。留言寫明 terminal handle、停住起點（UTC 與台北）、被擋的次數和待處理事件數，請使用者到那個 terminal 自行選擇，不建議選哪一項。
  - 同一次停住只留一則：`stale` 列的 key 是 `prompt_blocked:<terminal>:<第一筆時間>`。
  - 停住期間不留「請開統籌」。
  - 恢復：下一筆喚醒不是 `prompt_blocked`（`sent`、`not_idle`），或心跳換了 terminal、統籌在最後一筆之後寫了心跳，這次停住就結束。不留恢復通知；之後再停住從新的第一筆起算，所以會再留一則。
  - 只在佇列有待處理事件、monitor 會去喚醒時才偵測得到。沒有事件在等時，停住不會誤事。
  - 判定在 [`event_queue.py`](../../tools/ops/event_queue.py) 的 `prompt_blocked_stop`／`prompt_blocked_comment`。
- **只看本專案**（#1948；事件 11032 把別的專案的 `task/1-*` 也算成一個名額）：每輪以 `orca repo list` 裡 remote 是本專案的那個 repo 的 id，去掉 `orca worktree list` 與 `orca terminal list` 裡別的 repo 的列，名額、`engineer_ended` 與 `engineer_prompt_blocked` 都只看剩下的。沒有 repo 資訊的列照算（少報工程師停住比多算一個嚴重）。查不到本專案的 id 時：worktree 當清單讀不到（`worktrees=failed`），不當成名額空著；terminal 改成全部專案都照算，停在確認框才不會漏報。
- **工程師停在確認框**（#873；11/20 #864、#866 的工程師各停約 7 小時沒人發現）：每輪讀 task worktree 的工程師 terminal（`orca terminal list` 裡目錄名是 `task-<n>-*` 或 branch 是 `task/<n>-*`、有 `agentIdentity` 的那個；同 worktree 的空 shell 沒有，不讀），對每個跑 `orca terminal show`，`agentWait` 是物件就是停在權限或信任確認框（和上面統籌的「wait 逾時」同一條規則），再以 `orca terminal read --screen` 讀確認框裡命令的第一行（「Bash command」這類標題下一行；信任框寫它的問句）。
  - 起點是第一次看到停住的那一輪，記在 `monitor-state.json` 的 `engineer_menus`；`agentWait` 變 `null` 就結束這一段，之後再停從新的一輪起算；沒有 `agentWait`（Orca 判斷不了）或 terminal 列表讀不到的那一輪不結束也不開始；terminal 不在列表就刪掉。
  - 同一段滿 10 分鐘（`PROMPT_BLOCKED_AFTER`）發一個「立即」事件 `engineer_prompt_blocked`，去重鍵是 terminal 與起點，同一段只發一次。事件寫 Issue 號、terminal handle、起點（UTC 與台北）、停了幾分鐘、命令第一行。
  - 心跳記的統籌 terminal 不算，照上面的 `prompt_blocked` 走。monitor 不替工程師選；統籌怎麼處理見[參考「前提與限制」](COORDINATOR_REFERENCE.md#前提與限制)。
  - `patrol.sh` 的名額列與該任務那一行標「工程師停在確認框」（讀 `engineer_menus`，未滿 10 分鐘的也標）。
  - 判定在 [`event_queue.py`](../../tools/ops/event_queue.py) 的 `engineer_menu_events`，讀畫面在 [`wake_listener.py`](../../tools/ops/wake_listener.py) 的 `engineer_terminals`／`menu_command`。
- **名額事件與名額提醒**（[#1582](https://github.com/YiCheng0608/stock-lab/issues/1582)，[決定 7683476286](https://github.com/YiCheng0608/stock-lab/issues/1582#issuecomment-7683476286)）：
  - **查明**：#1582 以前，`slots` 的去重鍵只有 task worktree 集合的 hash。2026-12-13 #1578 結案後剩下的集合，8 小時前（seq 6578）已經記過，這一輪就被當成重複丟掉；它又是搭下一次，之後也沒有東西提醒。名額因此空到隔天 08:07。
  - **`slots`**：去重鍵改成 `slots:<集合 hash>:<第一次看到這個集合的時間>`。這個時間記在 `monitor-state.json` 的 `slot_set`／`slot_set_since`，所以回到看過的集合也會再記。分級改成立即。daily 時段（`workflow.json` 的 `daily_window`）[放行](COORDINATOR_REFERENCE.md#daily-時段的放行)前不記，放行或時段過後第一輪補記。時段內還沒放行時，每輪用 `docker exec` 讀一次當天的 daily 日誌（合計最多 5 秒，讀不到就當沒放行）；放行到幾點記在 `monitor-state.json` 的 `daily_open_until`，那之前不再讀（#1838）。
  - **`slots_reminder`**：每輪讀 `patrol.sh` 寫的 `logs/slots-verdict.json`。下面三個條件都成立時，每個台北小時記一則立即事件，去重鍵是 `slots_reminder:<slots_exit>:<台北 YYYY-MM-DDTHH>`（查過沒有可開的項目時改成每天一則，見下面「已查過」）。
    - `slots_exit` 是 11（有可派的待辦）或 13（研究單少於 2 張、沒有可派的單）；
    - 不是換手的 `exit` 10，也不是有換手標記（`marker`）的那次。daily 時段內只印出的 11／13（`held: "daily"`，patrol 的 `exit` 是 0 或 12）照樣算；
    - 判定比最近一次集合變動新，或變動後 worktree 仍少於 3 個。
  - **已查過，改成每天一則**（[#1892](https://github.com/YiCheng0608/stock-lab/issues/1892)）：`slots_exit` 是 13，而且判定檔的 `no_topic.valid` 是 `true` 時，每個台北日最多一則，09:00 以後才記，去重鍵是 `slots_reminder:13:<台北 YYYY-MM-DD>`。
    - 當天已經有 13 的提醒（含每小時的）就不再記，下一則是隔天 09:00。
    - 有效與否只由 patrol 判定（[已查過沒有可開的項目](COORDINATOR_REFERENCE.md#並行名額的判定)），monitor 只讀判定檔，不讀 git、不打 gh。沒有這個欄位（舊版 patrol 寫的）或不是 `true`，照舊每小時。
    - 失效後的下一輪就恢復每小時。exit 11 的提醒、`slots` 事件與留言的時點、分級都不變。
    - 有紀錄時（`no_topic.url` 有值，不論有效或已失效），判定滿 8 天（`NO_TOPIC_VERDICT_TTL`，比紀錄的 7 天多 1 天）才算過期。每天一則時兩次 patrol 可以隔超過 24 小時，那次又沒讀到 GitHub 的話 `at` 不會更新，照 24 小時算提醒會自己停掉。
  - **提醒的內文**：例如「名額空 2 個、研究單 0 張（patrol 08:30 判定 exit 13）」，11 另列可派的單，已查過的另附那則留言的連結。
  - **不提醒的情況**：
    - daily 時段放行前：放行或時段過後第一輪記那個小時的一則。
    - 判定的 `slots_exit` 變成 0。GitHub、看板或研究單張數沒讀到時，patrol 不蓋掉上一次的判定（只加 `unread_at`），所以「未查完」不會停掉提醒（PR #1590 review 7685559250）。
    - 判定檔讀不懂（寫到一半、不是 JSON），當作沒有判定。
    - 已判定的 `at` 超過 24 小時（`VERDICT_TTL`，之後只有未查完也一樣；13 而且有「已查過」的紀錄時是 8 天，不論紀錄有效或失效）：在 `monitor.log` 的 poll 列記 `slots_verdict=stale`。
  - 判定在 [`event_queue.py`](../../tools/ops/event_queue.py) 的 `slot_events`／`slot_reminders`。
- **承諾到期**（[#1894](https://github.com/YiCheng0608/stock-lab/issues/1894)）：每輪讀 `logs/commitments.jsonl`（和佇列同一個目錄；不打 gh），未兌現、沒被取代、已到期的承諾各記一則立即事件 `commitment_due`，附承諾 id、單號、到期時間、內容開頭與連結。同一輪到期的幾則只喚醒一次。
  - 到期後每過 24 小時仍沒兌現就再記一則。去重鍵是 `commitment_due:<承諾 id>:<到期時間 UTC>:<第幾次>`，所以改期或換成新的 id 會重新提醒；monitor 停過幾天，只記當下那一次。以 `--done` 標記事件不等於兌現，要停止提醒就 `commit.sh done` 或 `--replaces`。
  - daily 時段[放行](COORDINATOR_REFERENCE.md#daily-時段的放行)前不記，放行或時段過後第一輪補記。
  - 沒有到期時間的（只有 `--after`）不記，條件成立由 `patrol.sh` 列。
  - 承諾檔不在、讀不到，或某一列讀不懂時，其他事件照常，`monitor.log` 記一列 `commitments_failed`，同一個原因只記一次。讀不懂的那一列不知道何時到期，不會提醒，`patrol.sh` 每次都會列出它。
  - 讀法與哪些算未兌現用 `commitments.py`（和 `commit.sh list` 相同），判定在 `event_queue.py` 的 `commitment_events`。
- **找題請求到期**（[#1969](https://github.com/YiCheng0608/stock-lab/issues/1969)）：每輪讀 `logs/topic-request.jsonl` 與 `logs/topic-state.json`（`topic_request.py` 最近一次讀到的 #1314 狀態；不打 gh），下面各種各記一則立即事件 `topic_due`。

  | 情況 | 去重鍵 |
  | --- | --- |
  | 隔天可以再請 | `topic_due:day:<台北日>` |
  | 下一批的接手時間到了沒人接；上一輪記的是阻塞時印出原因，先 `taken` 核對事件，沒發生就順延 | `topic_due:next:<記下這一批的 request_id>` |
  | 請求送達滿 2 小時沒回接手 | `topic_due:accept:<request_id>` |
  | `claim` 或立即續領滿 2 小時未結束，核對是否中斷（#1981） | `topic_due:check:<request_id>` |
  | 有研究空額且可請求，當天沒有「候選」，沒有其他到期事件（#1991） | `topic_due:empty:<台北日>:<起點>:<上輪編號>:<在途單號>` |
  | 初篩預補、無人領取或領取逾時，見[找題請求](COORDINATOR_REFERENCE.md#找題請求) | `topic_due:[unclaimed:]screen:<格子>[:retry]:<台北日>:<起點>`，領取鍵不含日期和起點。用盡時每天至多一則 `topic_due:exhausted:<台北日>` |
  | 當天已請過或通知滿額，改由統籌探索（#1989） | `topic_due:explore:<上輪編號>:<台北日>` |
  | 上輪結束滿兩小時仍未領取探索，且非指定批次到期 | `topic_due:unclaimed:explore:<上輪編號>:<台北日>` |

  - `empty` 的起點是「沒有候選、在途單號不變」從哪一次讀取開始，存在 `topic-state.json` 的 `seen`。同一天每多一則 `決定：` 不會再記；候選從有變沒有、研究單變了，或又結束一輪（例如駁回提案後記了結果）而且可以再請，才再記一則。中間沒跑過 `patrol.sh` 或 `topic_request.py`，就看不到候選曾經有過。
  - 新增三種不受名額提醒降頻影響，沿用相同的 `topic_due` 去重與叫醒。探索、補位共用領取鍵。阻塞期間、額度與接手條件見[找題請求](COORDINATOR_REFERENCE.md#找題請求)。
  - 前三種都不記：找題中、當天已實查 6 類、還有「候選」、最近一次沒讀到 GitHub、daily 時段[放行](COORDINATOR_REFERENCE.md#daily-時段的放行)前（之後第一輪補記）。當天已請 2 次只擋前兩種，沒回接手照樣記（[決定 8180890127](https://github.com/YiCheng0608/stock-lab/issues/1969#issuecomment-8180890127)）。
  - 第四種只提醒核對，已有候選、未讀到 GitHub、daily 時段或領取已失效時不記。補位見[找題請求](COORDINATOR_REFERENCE.md#找題請求)。
  - 一輪最多一則。接手時間到了的當天記第二種；那天沒記到，隔天記第一種。
  - 沒跑過新版 `patrol.sh`、還沒有 `topic-state.json` 時不記。紀錄讀不懂時其他事件照常，原因印在 `patrol.sh` 的「找題叫醒：判定不了」。
  - 判定在 `topic_request.py` 的 `wake`，規則見[找題請求](COORDINATOR_REFERENCE.md#找題請求)。
- **磁碟不足**（[#1760](https://github.com/YiCheng0608/stock-lab/issues/1760)）：常駐的 monitor（不含 `--once`、`--record-only`）每 10 分鐘在背景跑 `disk_guard.sh tick`，不擋輪詢；低於門檻或每日時間到了才清，有清才在 `monitor.log` 記一列 `disk_guard`。每輪另讀 `logs/disk-guard.json`，清完仍低於門檻時記一則立即事件 `disk_low`，附 Docker 內前 5 大占用；去重鍵是那次清理的時間，一直不足時 12 小時才有下一則。規則見 [LOCAL「磁碟不足自動清理」](LOCAL.md#磁碟不足自動清理)，判定在 `event_queue.py` 的 `disk_events`。
- **流程健檢**（[#1762](https://github.com/YiCheng0608/stock-lab/issues/1762)）：每天用程式對照固定上限，每週用模型查原因。
  - **每天**：常駐的 monitor 和磁碟檢查用同一套方式，每 10 分鐘在背景跑 `process_health.sh tick`，過了 `daily_at`、當天還沒查才查一次，結果附加到 `logs/process-health.jsonl`。上限在 `workflow.json` 的 `process_health`（[鍵](WORKFLOW_CONFIG.md#鍵)），各項的定義寫在 [`process_health.py`](../../tools/ops/process_health.py) 開頭。不用模型；每天多 1 次 gh（最近 24 小時的 PR CI，最多 100 筆）、1 次 `orca automations list`、1 次 `ps`，其他讀本機既有的檔。
  - **結果有三種**：正常、超過、讀不到。讀不到會寫明原因，不當正常也不當超過。
  - **事件**：有超過或讀不到，而且最近 7 天沒提過，當天記一則搭下一次的 `process_health`，去重鍵是台北日。同一件事 7 天後還在才再提；這 7 天內有別的新問題時，只附上它的名稱。手動看全部結果：`bash tools/ops/process_health.sh run`（不寫檔）。
  - **每週**：離上次跑完滿 7 天，當天的事件會寫「每週檢查到期」，由統籌在管理 checkout 跑 `bash tools/ops/process_health.sh weekly`（launchd 的 PATH 沒有模型的 CLI，所以 monitor 不直接跑）。它看三件事：等最久的單能不能現在做、規則有沒有互相矛盾、修好的有沒有復發與使用者抱怨過什麼。
  - **每週的結論由程式把關**（[`process_health_weekly.py`](../../tools/ops/process_health_weekly.py)）：引文和原文逐字對不上就丟掉。不改規則、不改程式、不合併。`--dry-run` 什麼都不寫。任一個呼叫失敗就全部不開單、exit 2，隔天再提醒。
    - 矛盾：同一次新找到的合成一張單，7 天內最多開 `weekly_issues` 張。同一問題（同兩份文件的同兩句）有 open 單就不開，已關的重開那張。
    - 復發：先留言再重開原單。已經有別張 open 單在處理的，只列「由 #N 處理」；證據早於關單時間的不重開。
    - 現在就能做的單、沒有對應單的使用者抱怨：只印出來，由統籌判斷。
    - 送上 GitHub 前都跑[出站內容檢查](WORKFLOW_CONFIG.md#出站內容檢查)，留言走 `comment.sh`；命中就不送並寫明。
    - 全文與模型的回答存在 `logs/process-health-weekly-<日期>-<時間>.md`，存好才算跑過。
  - **使用者抱怨**：記在 `logs/process-health-tracked.jsonl`，連續 4 週沒再發生才算解決；對應的每天檢查超過上限也算又發生。
  - **拿掉沒用的檢查**：連續 4 週沒抓到東西的列在每週結果最後。每天的檢查把上限改成 `null` 就不跑；每週的部分要開單改程式。
- **退役統籌的分頁**（[#1761](https://github.com/YiCheng0608/stock-lab/issues/1761)）：常駐的 monitor（不含 `--once`、`--record-only`，也不含以腳本代替 orca 的）每輪在背景跑 [`retired_tabs.py`](../../tools/ops/retired_tabs.py)，不擋輪詢；上一次還沒跑完就跳過。
  - **怎麼認 session**：讀 `~/.claude/sessions/<pid>.json` 的 session id，再從同一個程序的環境變數取 `ORCA_TERMINAL_HANDLE`；程序的啟動時間要和檔案記的相同。不看分頁標題。
  - **關哪些**：terminal 裡的 session 都在[退役清單](COORDINATOR_REFERENCE.md#退役清單)，而且不是心跳檔記的現任 session 與 terminal，才關。關整個分頁；同一分頁還有別的 terminal 時只關那一格。關完讀回清單，還在就算失敗，下一輪再試。
  - **還在忙的不關**：claude 底下有 `deploy.sh`、`close_task.sh`、`dispatch.sh` 在跑，或子程序讀不到，只列出，跑完後的下一輪才關（以 `--no-old-terminal` 退役的舊統籌可能還在做事）。
  - **不先 `/exit`**：掛著其他背景工作的分頁關掉後，下次切到那個 workspace 可能又被打開，再由 monitor 關（原因見[先結束再關](COORDINATOR_REFERENCE.md#先結束舊統籌再關分頁)）。
  - **一個都不關**：心跳檔、退役清單、`orca terminal list` 或 `ps` 讀不到。
  - **紀錄**：`monitor.log` 的 `retired_tabs` 列。`closed`、`close_failed` 每次都記；`open` 只列不關（`no_terminal:<session>` 找不到 terminal 的退役 session、`no_session:<handle>` 對不出 session 的代理 terminal、`busy:<session>` 底下有部署、結案或派工、`unread_children:<session>` 子程序讀不到、`unread:<原因>`），和上一輪不同時才記，上一輪的內容在 `logs/retired-tabs.json`。
- **請開統籌**：佇列有事件已 60 分鐘、期間統籌心跳都沒更新時，在 #1 留言「待使用者：請開統籌」，同一心跳只留一則（`stale` 列）；不開 session。
- **自身狀態**：每輪寫 `logs/monitor-heartbeat.json`、把[專案的事件來源](#專案的事件來源)的狀態列記進 `logs/monitor-state.json` 的 `jobs`（`patrol.sh` 印這份，不自己讀日誌，#338；讀不到的來源與原因記在 `source_errors`），並在 `logs/monitor.log` 記一列（UTC 時間、`poll`、`gh_calls`、新事件與未處理數、喚醒結果）；心跳另記 gh 連續失敗的輪數、從何時起與最後的錯誤（失敗那次呼叫自己的 stderr 最後一行；逾時記 `timeout`；沒有輸出記 `exit <碼>`；`patrol.sh` 也印出）。誰跑的（#1509）：`monitor.log` 的 `start` 與 `poll` 列帶 `host=<主機名稱>`，有 `--runner` 時另帶 `runner=<種類>`；主機 runner（`--runner launchd`）的心跳另記 `runner` 與 `host`，`patrol.sh` 的 monitor 那一行印「launchd @ <主機>」；容器的 `--once` 不給 `--runner`，心跳沒有這兩欄，`monitor.log` 的 `host=` 是容器 id。`poll` 列的 `worktrees=failed`／`terminals=failed` 括號裡寫原因：`timeout 45s`，或 `exit <碼>: <stderr 最後一列>`（#1613）。看門狗在心跳超過 10 分鐘或 gh 連續失敗 10 輪時留言（[排程看門狗](WATCHDOG.md)）。同時只跑一個（`logs/monitor.lock/`，內容是持有者的 pid、token 與主機名稱；同一主機時 pid 已不在或心跳超過 10 分鐘就視為殘留接手；鎖是別的主機或容器的（另一個 PID namespace，pid 無從判斷）時，心跳超過 3 分鐘、而且鎖裡的 `alive` 也超過最長的單一步驟（喚醒器的 2 次呼叫＋30 秒，再加 1 分鐘；呼叫上限 120 秒時是 330 秒）才接手，#338、#1509。心跳記的是那一輪開始的時間，一輪慢了它就會過 3 分鐘，所以持有者在拿到鎖、每次檢查鎖、每次 gh／orca／喚醒器呼叫前都把當下的 epoch 寫進 `monitor.lock/alive`；沒有 `alive` 的鎖（#1509 以前的 monitor）只看心跳）。常駐的 monitor（主機 runner）拿不到鎖時不結束，記一次 `already_running`，每 7 秒（`MONITOR_LOCK_RETRY`，避開 `--once` 每分鐘的相位）再試，鎖一空就開始輪詢；`--once` 照舊直接結束。每輪開頭、在 #1 留言前與寫佇列前都檢查鎖：被接手的舊 monitor 一發現鎖已不是自己的，就記 `lock_lost` 結束，不再呼叫 gh、留言或寫佇列，也不刪新持有者的鎖與工作目錄（各 monitor 的工作目錄是 `monitor.lock/work.<pid>`）。

- **每輪的呼叫耗時**（[#1613](https://github.com/YiCheng0608/stock-lab/issues/1613)；12-17 每輪拖到 5～15 分鐘、`poll` 列讀不出卡在哪）：每輪在 `poll`（或 `poll_failed`）列之後記一列 `<UTC> calls mode=<模式> poll_s=<這一輪秒數> <名稱>=<秒數>:<結果> …`，秒數到小數兩位。各步驟在結束時寫入，所以大致依完成順序；Python 步驟（`eq_record`、`terminals`）自己報的細項接在該步驟之後。結果是 `ok`、`timeout`（`timeout` 的 124；逾時後 `-k` 送 KILL 的 137 也算，所以程式在逾時前被外部 SIGKILL（例如記憶體吃緊）也記成 `timeout`，要看秒數是否到了逾時才分得出）、`exit<碼>`；Python 的步驟另有 `missing`（程式跑不起來）、`bad`（orca exit 0 但回答不是 ok）、`failed`（事件來源拋例外）。名稱：

  | 名稱 | 呼叫 |
  | --- | --- |
  | `gh_pr_list`、`gh_api`、`gh_issue_comment` | open PR、留言（`issues/comments?since=`）、#1 留言 |
  | `repo_id` | `orca repo list`：哪些 worktree 是本專案的（#1948；只在主機，`worktrees` 成功後才跑） |
  | `worktrees`、`terminals` | `orca worktree list`、工程師 terminal 清單（主機是 `wake_listener.py --terminals`，容器是 `http_orca.sh`）整步 |
  | `terminal_list`、`repo_list`、`terminal_show`、`terminal_read` | `wake_listener.py --terminals` 裡的每次 orca 呼叫（它在 stderr 每次呼叫結束就寫一列 `call <名稱> <秒數> <結果>` 並 flush，所以整步被 45 秒逾時殺掉時，之前完成的呼叫仍在；stdout 的回答不變；listener 的 `/terminals` 不寫） |
  | `eq_<子命令>` | 每次 `event_queue.py`（`stale`、`since`、`record`、`note-wake`、`note-stale`、`beat`），含 Python 啟動 |
  | `source_<模組>`、`docker_ps`、`docker_exec` | `record` 裡每個[事件來源](#專案的事件來源)整段，與它自己報的呼叫（stock-lab 主機 runner 讀容器日誌的 docker） |
  | `waker` | 喚醒器整段（`orca terminal wait`＋`send` 或 `show`） |

  讀法：`grep ' calls ' monitor.log` 依 `poll_s` 排序找最慢的幾輪，再看那一輪哪一項最大、是不是 `timeout`；同一項在互動 shell 量的秒數可對照。`monitor_runner.sh trial` 也印出試輪的這一列。

`--record-only` 只記事件，不喚醒也不留言（gh 照樣讀）；scheduler 容器以 `STOCK_MONITOR=record-only` 使用它（見下），主機 runner 的試輪也用它。`event_queue.py` 的 `record`、`stale` 遇到不認得或缺值的選項就以 64 結束、stderr 寫出那個選項，什麼都不寫（#1509，[決定 7589354009](https://github.com/YiCheng0608/stock-lab/issues/1432#issuecomment-7589354009)）：`monitor.sh` 與 `event_queue.py` 不同版時，那一輪記 `poll_failed`、不寫心跳，滿 10 分鐘由看門狗報 `monitor_stale`，不會默默少讀一個來源。工作排程器（切換前）的 `\stock-lab\monitor` 與註冊腳本已移除（#683），見 [Windows 工作排程器的看門狗與事件 monitor](platform/windows.md#看門狗與事件-monitor-的工作)。

**主機 runner**（#1509，macOS；Windows 備援主機照舊只用容器）：[`monitor_runner.sh`](../../tools/ops/monitor_runner.sh) 寫一個 launchd agent，讓發佈 checkout 的 `monitor.sh` 常駐（不加 `--once`，`--interval 60`，`--runner launchd`），結束時由 launchd 重起（`KeepAlive`，`ThrottleInterval` 60 秒）。它直接用本機 orca 讀 task worktree、工程師 terminal 並喚醒統籌，不經 wake listener；排程日誌由[專案的事件來源](#專案的事件來源)到 scheduler 容器裡讀。一定要常駐：常駐的 monitor 一直拿著鎖，容器每分鐘的 `--once` 才會讓開；改成每分鐘一次的 `--once` 會跟容器輪流跑，gh 呼叫變兩倍。

| 命令（管理 checkout 執行） | 做什麼 |
| --- | --- |
| `bash tools/ops/monitor_runner.sh trial` | 試輪：照 agent 的環境（plist 的 PATH、只帶 `GH_TOKEN`）跑發佈 checkout 的 `monitor.sh` 一輪 `--once --record-only --waker none --runner launchd`，佇列寫在暫存目錄、跑完刪掉，正式佇列與 `monitor.lock/` 不動；印 gh、orca worktree、orca terminal、各事件來源通不通，全通 exit 0 |
| `bash tools/ops/monitor_runner.sh install` | 寫 `~/Library/LaunchAgents/<label>.plist`，`launchctl bootout` 後 `bootstrap gui/<uid>`；可重複執行（換掉舊的）。發佈 checkout 沒有 runner（還沒部署含 #1509 的 tag）或缺工具時拒絕 |
| `bash tools/ops/monitor_runner.sh status` | plist、launchd 的 `state`／`pid`／`last exit code`、runner 日誌最後 5 列、佇列的 monitor 心跳；exit 0 在跑、1 沒安裝、3 裝了沒在跑 |
| `bash tools/ops/monitor_runner.sh uninstall` | `bootout` 並刪 plist，日誌留著 |

- **名稱**：label 是 `com.<github_repo>.monitor`，日誌 `~/Library/Logs/<github_repo>/monitor-runner.log`，與 [cbm-lock-touch](platform/macos.md#主機需求) 同一個命名，由[流程工具設定](WORKFLOW_CONFIG.md)的 `github_repo` 推得，不另加鍵。佇列目錄是資料目錄的 `logs/`（`STOCK_DATA_DIR`，沒有時 `~/<data_dir_name>`），要和容器 `/coordination` 掛的主機目錄是同一個，兩邊才共用一把鎖與一份佇列。
- **ProcessType**：`Interactive`（#1613；#1509 起到 #1613 是 `Background`）。launchd 對 `Background`（未設時較輕）的工作限制 CPU 與磁碟 I/O；monitor 每次 orca 呼叫都重新啟動 Orca 的 Electron CLI，12-17 主機記憶體吃緊、用到 swap 時，agent 的 orca 與 docker 呼叫常到逾時，同時互動 shell 量同樣的呼叫只要幾秒（agent 的優先權是 4，互動 shell 是 31）。monitor 每分鐘大多在睡，改成不受限不會多占資源。`status` 發現已安裝的 plist 不是這個值時印一列，請重跑 `install`；換發佈 checkout 只會讓 monitor 換新版，plist 要重跑 `install` 才換。
- **環境**：launchd 的 PATH 只有系統目錄。install 把執行它的 bash（4.1 以上，MacPorts）、Python（`STOCK_PYTHON`，沒有時 PATH 上的 `python3.12`）、`timeout`（或 `gtimeout`）、`gh`、orca 所在目錄寫進 plist，再加上事件來源宣告的程式（[`HOST_PROGRAMS`](#專案的事件來源)，#1514；stock-lab 的 `stock_lab_events.py` 宣告 `docker`），缺一個就拒絕並寫出是哪個來源要的；問不到來源要什麼（模組不存在、import 失敗、`HOST_PROGRAMS` 格式不對）時 install 與 trial 也拒絕並寫原因，不裝一個少了程式的 agent。宣告的程式排在 `gh` 之後、`timeout` 之前，所以 stock-lab 的 plist PATH 與 #1509 寫的相同，已安裝的 agent 不必重裝。`run` 不檢查。發佈 checkout 裡不寫任何檔（`deploy.sh` 對有未被忽略的檔的 checkout 拒跑）。
- **gh 認證**：agent 啟動時（`monitor_runner.sh run`）只讀發佈 checkout 認證檔的 `GH_TOKEN` 那一列（同 `wake_listener.py` 只讀 `STOCK_WAKE_TOKEN`），只給 monitor 的程序；token 不寫進 plist、命令列與日誌。沒有這一列就不啟動 monitor：runner 日誌記 `no_token`，5 分鐘後結束、由 launchd 再試；不改用主機的 gh 登入。
- **生命週期**：登入後 launchd 自己啟動（`RunAtLoad`），安裝時 macOS 會跳「已加入背景項目」通知（#1477），屬正常。常駐的 monitor 每輪開頭（第一輪除外）比對自己目錄（`tools/ops`）的 `.sh`、`.py`、`.json` 在磁碟上有沒有變；變了就記 `code_changed files=<檔名>` 並在這一輪之前結束，launchd 重起成新版，所以部署（`deploy.sh` 換 tag）後一兩分鐘內換成新版。`monitor.stop` 對它沒有作用（launchd 會再起），停止用 uninstall。
- **與容器並存**（熱備援）：容器那邊不改（`STOCK_MONITOR`、serve、compose 都照舊，正式認證檔不動）。主機 runner 拿著鎖時，容器每分鐘的 `--once`（另一個主機名稱）照 #338 的跨主機規則記 `already_running` 就結束，不呼叫 gh、不寫佇列。主機 runner 收到 TERM（uninstall、launchd 停它）時刪掉自己的鎖，下一分鐘容器接手。主 shell 裝好 trap 後（EXIT trap 也是）不展開 `$(…)`，要展開的步驟都在子 shell 跑、主 shell 只等它（bash 5.2 會在準備展開 `$(…)` 時執行 trap 而解析失敗，TERM 因此被吃掉或結束碼變成 1，#1829）。等 Orca 清單時收到 TERM，約一秒內結束。例外：TERM 時正在跑 gh 呼叫（最多 120 秒）或喚醒器（最多 2×120＋30 秒）的話，要等它結束才刪鎖並以 143 結束：寫佇列之前收到的，這一輪不再打 gh、不寫佇列；開始寫佇列之後收到的，不再啟動喚醒器，已在跑的喚醒器則連同 `note-wake` 與心跳寫完。超過 20 秒時 launchd 就送 `kill -9`，鎖會留下，剩下的子 shell 在下一次檢查（下一個 gh 呼叫、等清單、寫佇列或喚醒之前）自己結束；被 `kill -9` 留下的鎖要等心跳滿 3 分鐘、`alive` 滿 330 秒，容器才接手。容器的 `--once` 剛好拿著鎖時主機 runner 才起來，它會在程序內每 7 秒再試，不靠 launchd 重起。容器接手時喚醒照舊經 wake listener，所以 listener 照舊由統籌啟動、`patrol.sh` 照舊印它的狀態。兩邊同時起時靠同一把鎖與事件 id 去重，不另加鎖。
- **切換**（統籌做，避開台北 21:30～23:30 與偶數整點前後 10 分鐘）：部署含 #1509 的 tag（容器要有新的讀取入口、發佈 checkout 要有 runner）→ 確認容器 `/coordination` 掛的主機目錄就是 runner 的佇列目錄（`docker inspect` 只取 `.Mounts`）→ `trial` 全通 → `install` → `status` 與讀回：`monitor.log` 的 `poll` 列是主機跑的（`runner=launchd host=<主機>`）、`gh_calls=2`、沒有 `worktrees=failed`／`terminals=failed`，容器記 `already_running`，下一次 `wake=sent` 是主機送的。
- **回退**：`uninstall`，下一分鐘容器接手（wake listener 要在跑）；再不行就 revert #1509 的 merge commit 並部署。

**scheduler 容器裡的 monitor（備援）**（#338）：沒有主機 runner（Windows 備援主機，或 runner 停了）時由它輪詢；主機 runner 拿著鎖時每輪記 `already_running` 就結束。`worker.cli serve` 在 `STOCK_MONITOR` 為 `on`（或 `record-only`）時每分鐘跑一次 `monitor.sh --once`（[scheduler 容器的排程（serve）](SCHEDULING.md#scheduler-容器的排程serve)），每一輪都是新啟動的 monitor，所以「重啟後不重複喚醒」就是每一輪的常態；兩輪間隔由觸發保證（每分鐘一次）。檔案分兩處：

| 位置 | 檔案 | 寫入者 |
| --- | --- | --- |
| 佇列目錄：主機的 `STOCK_COORDINATION_DIR`，容器內 `/coordination`（`--queue-dir`） | `events.jsonl`、`monitor-state.json`、`monitor-heartbeat.json`、`monitor.log`、`monitor.lock/`、`monitor.stop` | 拿到鎖的 monitor：主機 runner 或容器內的 monitor |
| 同上 | `coordinator-heartbeat.json`、`events-done.jsonl`、`compactions/`、`handoff-*.json` | 主機上的 `patrol.sh`、`compact_hook.sh` 與統籌 |
| 同上 | `sessions/<session id>.json`（工程師 session 的狀態，#595） | 主機上工程師 session 的 turn hook（[`turn_hook.cjs`](../../tools/ops/turn_hook.cjs)）；monitor 只讀，`close_task.sh` 結案時刪該任務的 |
| volume `stock-data` 的 `/data/logs` | daily、news、看門狗的日誌 | 各 job |

compose 的預設佇列目錄是 checkout 內的 `.coordination/`，任務 worktree 以 `--profile scheduler` 起的 scheduler 不會寫進正式佇列，也不會跟正式 monitor 搶鎖。正式 scheduler（發佈 checkout）要設兩個值，放在發佈 checkout 根目錄的 `.env`（compose 以它展開變數，[Docker compose](SETUP.md#docker-compose)）；[`deploy.sh`](../RELEASE.md#部署) 不帶呼叫它的 shell 裡的這兩個值，免得殘留的沙盒設定把正式佇列指走：

| 變數 | 正式值 |
| --- | --- |
| `STOCK_MONITOR` | `on`（只記事件、不喚醒也不留言時用 `record-only`） |
| `STOCK_COORDINATION_DIR` | 統籌的資料目錄的 `logs/`（[LOCAL](LOCAL.md#正式位置使用者決定)） |

所以 `patrol.sh`、`compact_hook.sh` 與[統籌手冊](../COORDINATOR.md#無人值守運作)的路徑都不變，每個檔仍只有一個寫入者；job 日誌在 volume 裡，`patrol.sh` 印的是 monitor 寫進 `monitor-state.json` 的最後一列。看門狗以 `--monitor-dir /coordination` 讀 monitor 的心跳。停止：`monitor.stop` 對每分鐘一輪的 monitor 沒有作用，改把 `STOCK_MONITOR` 設成 `off` 後 `STOCK_RELEASE_TAG=<部署的 tag> docker compose -p stock-lab up -d --no-build --force-recreate scheduler`。回補、回測起跑時自己開[維護模式](SCHEDULING.md#維護模式)（`init-db` 照 RELEASE 手動開），不要停 scheduler：維護模式只停 daily 與 news，monitor 照常每分鐘一輪（#468；停 scheduler 會連 monitor 一起停，事件就沒人記、統籌也不會被喚醒）。

**wake listener**（#338，使用者選的做法 B3）：只在 monitor 跑在容器裡時需要。容器裡沒有 Orca，喚醒與 task worktree 數經主機上常駐的 [`wake_listener.py`](../../tools/ops/wake_listener.py)；主機 runner 直接用本機 orca，不經它。主機 runner 隨時可能停下、由容器接手，所以 listener 照舊常駐。serve 的 `--monitor-waker` 預設 [`http_wake.sh`](../../tools/ops/http_wake.sh)、`--monitor-orca` 預設 [`http_orca.sh`](../../tools/ops/http_orca.sh)（只答 `worktree list --json` 與 `terminal list --json`，後者是 listener 的 `/terminals`，#873），兩者都以 `STOCK_WAKE_TOKEN` 呼叫 `STOCK_WAKE_URL`（預設見[流程工具設定](WORKFLOW_CONFIG.md)）。

- **只綁 `127.0.0.1` 的 listener 埠（[流程工具設定](WORKFLOW_CONFIG.md)的 `wake_listener_port`），而且獨占**：Docker Desktop 把容器對 `host.docker.internal` 的連線代理到主機的 localhost（2026-10-29 實測，listener 看到的來源一律是 `127.0.0.1`；macOS 的 OrbStack 也連得到只綁 `127.0.0.1` 的服務，2026-11-21 實測，[macOS 主機](platform/macos.md#跟-windows-不一樣的地方)），所以不用綁 `0.0.0.0`、不用開防火牆，LAN 連不到；代價是本機任何程序與任何容器都連得到，靠下面的 token、固定模板與限流把關。listener 不設 `SO_REUSEADDR`，Windows 另設 `SO_EXCLUSIVEADDRUSE`：port 已被別的程序（或另一個 listener）占用時，listener 自己就綁不到而結束（`127.0.0.1:<埠> 綁不到`），不會跟它共用。
- **請求**：只收 `POST /wake`、`POST /worktrees` 與 `POST /terminals`，都要 `Authorization: Bearer <token>`；不帶或錯的在任何 60 秒內前 10 次回 401 並各記一列 `refused reason=token`，之後回 429、不逐列記，被擋的次數記在下一次 401 那一列（`held_back=N`）。其他方法 405、其他路徑 404；`Content-Length` 不是非負整數（負數、非數字）400，超過 1 KB 413；body 的內容一律不讀。
- **送進 terminal 的只有固定模板**：terminal 取自主機的 `coordinator-heartbeat.json`，handle 只接受英數、`_`、`-` 而且不以 `-` 開頭（`event_queue.HANDLE`；以 `-` 開頭的會被 orca 當成選項，例如 `--enter`），不合就視為沒有心跳、回 `no_heartbeat`；傳給 orca 時寫成 `--terminal=<handle>`。N 由 listener 讀佇列算，文字是「有 N 個事件，請處理佇列：bash tools/ops/patrol.sh（處理完以 --done 標記）」。送出照 `orca_wake.sh`：`tui-idle` 回 `satisfied:true` 才送。orca 對已結束的 terminal 也回 `satisfied:true`，接著 send 失敗，記 `send_failed`，不算已送。
- **信任邊界**（#338 review）：容器寫得到 bind mount 裡的檔，包括統籌的 `coordinator-heartbeat.json`，所以容器（或拿到容器權限的人）能決定 listener 把固定模板送進哪個 terminal。可以接受，因為能送的只有上面那一句固定文字（呼叫端的任何內容都不會送出，N 是整數），而且只送進 orca 判定為閒置的 Orca terminal：最壞是某個閒置的 agent 收到「請處理佇列：bash tools/ops/patrol.sh」，不會被帶去執行別的指令。容器本來就持有 `GH_TOKEN` 等憑證，這不是新增的權限。
- **`/worktrees`**：本機 `orca worktree list --json` 裡本專案（#1948）任務 worktree 的 branch 與目錄名（只給目錄名，不給完整路徑，#1799），包成 Orca 的 envelope；orca 失敗回 502，monitor 那一輪記 `worktrees=failed`、不記名額事件，不當成名額已空。
- **`/terminals`**（#873）：工程師 terminal 與它們停不停在確認框（`wake_listener.engineer_terminals`，見上面的「工程師停在確認框」）；`orca terminal list` 失敗回 502，monitor 那一輪記 `terminals=failed`，停住的起點照舊。monitor 在主機用真的 orca 跑時改跑 `wake_listener.py --terminals`，同一段程式。回答裡的命令第一行是工程師畫面上的字，只進佇列給統籌讀，不會送進任何 terminal。
- **限流**：每種請求同時只處理一個，上次回答後 30 秒內再來回 429 `throttled`；被拒的請求另有上面每分鐘 10 次的限制。
- **回答與 exit code**：`/wake` 回 `sent`、`not_idle`、`prompt_blocked`（#720）、`send_failed`、`no_heartbeat`、`nothing_pending`；`http_wake.sh` 對 `sent` exit 0、`not_idle` exit 3、`prompt_blocked` exit 4，其他（含 listener 沒在跑、401、429）exit 1，monitor 記失敗的喚醒，10 分鐘後再試，事件留在佇列。每個請求在主機 `<資料目錄>/logs/wake-listener.log` 記一列。
- **token**：`STOCK_WAKE_TOKEN` 只寫在發佈 checkout 根目錄那份由使用者自己建立的認證檔（`.env`，[容器內的 claude 與 gh 認證（.env）](SETUP.md#容器內的-claude-與-gh-認證env)），至少 32 字元、不含空白；容器經 `env_file` 拿到它，listener 以 `--token-file` 讀同一個檔、只取這一列。由使用者產生並寫入（例如 `python -c "import secrets; print(secrets.token_urlsafe(32))"`），agent 不產生、不讀；換 token 後重建 scheduler 容器，並結束 listener 後重跑 `wake_listener_start.sh`。

**啟動**（使用者決定，#338）：listener 只負責喚醒統籌，所以由統籌 session 啟動，不在主機另外安裝成開機啟動的服務。統籌接手時（`take_over.sh` 會跑，關掉舊統籌 terminal 後再跑一次，見下面「生命週期」）、每次處理佇列時跑 `bash tools/ops/wake_listener_start.sh`（[`wake_listener_start.sh`](../../tools/ops/wake_listener_start.sh)），可重複執行：

- 先 `GET /health`（不需 token，只回 `{"result": "ok", "service": "<wake_service>"}`）：有回應就 exit 0、不另起；port 沒有人聽才在背景啟動並等到 `/health` 回應，印出停止它的命令：Windows 是 `Stop-Process -Id (Get-NetTCPConnection -LocalPort <埠> -State Listen).OwningProcess`（不印 pid：Git Bash 的 pid 不是 Windows 的，拿去 `Stop-Process` 會停錯程序），macOS 是 `kill $(lsof -t -nP -iTCP:<埠> -sTCP:LISTEN)`；port 被別的程序占用（回應不是 listener 的）就 exit 2 並印出查占用者的命令；起不來（例如認證檔沒有 `STOCK_WAKE_TOKEN`）exit 1 並印出原因。`--status` 只回報、不啟動，`patrol.sh` 每次都印這一列。
- 認證檔的路徑（發佈 checkout 根目錄那份）寫在腳本裡，不出現在統籌的命令裡（命令提到它會被 agent hook 擋下）；listener 的輸出附加到 `<資料目錄>/logs/wake-listener.out`。
- **生命週期**：listener 在啟動它的 Bash 指令結束後繼續執行；跟不跟著啟動它的統籌 terminal 結束，兩個主機不同：
  - **Windows**：跟著 terminal 結束（Orca 關 terminal 時結束它底下所有程序，PowerShell 的 `Start-Process` 也一樣，2026-10-29 實測）。
  - **macOS**：活過 terminal。`nohup … &` 啟動它的 shell 一結束，它就改掛 launchd（PPID 1），Orca 關 terminal 時不會結束它，要到重開機或有人停掉它（#997）。它一直跑啟動當時的 `wake_listener.py`，所以換手時由 `take_over.sh` 重啟，master 改了 listener 之後才會換新。重啟時從 `kill` 到新 listener 綁上埠約 30～40 秒沒有 listener（舊連線的 TIME_WAIT），這段時間的喚醒失敗、10 分鐘後再試，事件留在佇列。
  - 換手時新統籌接手先跑腳本：舊統籌的 listener 還在就沿用，它每次喚醒前都重讀心跳檔，喚醒的是新統籌；收尾關掉舊 terminal 後，`take_over.sh` 等舊 listener 結束（Windows）或認出是本 checkout 的就停掉它（macOS），再跑一次腳本；怎麼認、認不出時怎麼辦見[統籌手冊參考「接手腳本的步驟」](COORDINATOR_REFERENCE.md#接手腳本的步驟)。
  - 統籌 session 結束而沒有接手者時：Windows 的 listener 跟著結束，沒有統籌就沒有喚醒對象，monitor 記 `send_failed`、事件留在佇列，佇列等 60 分鐘後照常在 #1 留「請開統籌」。listener 留著（macOS，或 terminal 還開著）也不會出錯：心跳指向已結束的 terminal 時 send 失敗，記 `send_failed`。

## 專案的事件來源

通用核心（[`event_queue.py`](../../tools/ops/event_queue.py)）只管 GitHub、task worktree、工程師 session 與佇列；專案自己的事件（排程日誌、看門狗之類）由事件來源模組提供（#1460，母單 #1432）。[`tools/ops/workflow.json`](../../tools/ops/workflow.json) 的 `event_sources` 列模組名（[流程工具設定](WORKFLOW_CONFIG.md#鍵)），monitor 每輪依序載入。

**介面**：模組放在 `tools/ops`（與 `event_queue.py` 同一個目錄；容器裡是 image 中的同一個目錄），要有

| 名稱 | 做什麼 |
| --- | --- |
| `events(logs, origin, now)` | 回傳事件清單，事件以 `event_queue.make_event` 建（`id`、`kind`、`ref`、`summary`、`url`、`at`、`tier` 或 `quiet`）。`logs` 是 `record --source-logs`（`monitor.sh` 給 `<資料目錄>/logs`），`origin` 是 monitor 第一輪往回 1 小時的起點（秒），之前的列不記 |
| `status(logs)` | 回傳 `{鍵: 一行}`，存進 `monitor-state.json` 的 `jobs` |
| `STATUS` | `((鍵, 標籤), …)`：`patrol.sh` 照順序印「標籤（monitor 時間）：那一行」 |
| `HOST_PROGRAMS`（可省略，#1514） | 主機 runner 讀這個來源時 PATH 上要有的程式名，例如 `("docker",)`。[`monitor_runner.sh`](../../tools/ops/monitor_runner.sh) 的 install 與 trial 以 `event_queue.py host-programs` 問各來源，找不到就拒絕、把找到的目錄放進 agent 的 PATH（上面的「主機 runner」）。沒有這一項就是不需要別的程式 |
| `calls()`（可省略，#1613） | 回傳這一輪 `events()`／`status()` 做過的外部呼叫，每筆 `(名稱, 秒數, 結果)`；名稱 1～40 個英數或 `_ . -`，結果是 `ok`、`timeout`、`missing` 或 `exit<碼>`。`record` 把它們與這個來源整段的時間（`source_<模組>`）印成 `call` 列，進 `monitor.log` 的 `calls` 列（上面的「每輪的呼叫耗時」）；格式不對的那筆略過，`calls()` 拋例外就只少了它的那幾筆 |
| `replay_tier(event, memo)`（可省略，#1509） | 給 [`wake_replay.py`](../../tools/ops/wake_replay.py) 用：回傳存下的事件現在該有的分級（`urgent`／`now`／`batch`），不是自己的事件回 `None`。`memo` 是同一個來源整次重放共用的 dict（照佇列順序），給要看前面事件的分級用。`wake_replay.py` 對核心以外的 kind 照 `event_sources` 的順序問，沒有來源認得的照存下的 `tier`（沒有就當立即），報告多一行寫有幾個 |

誰在跑 monitor（#1509）：`monitor.sh --runner <種類>` 時，來源的環境有 `MONITOR_RUNNER=<種類>`（主機 runner 是 `launchd`；沒給 `--runner` 時沒有這個變數）。檔案不在 monitor 所在之處的來源據此換讀法（stock-lab 的見下），不靠猜檔案在不在。

**失效安全**：沒有設 `event_sources` 或清單是空的，不載入任何來源，`patrol.sh` 在狀態區印一行「沒有設定事件來源」。`tools/ops` 底下沒有這個模組（不會載到標準函式庫或 site-packages 的同名模組）、import 失敗、少了上面任一項、某一輪拋例外（含 `sys.exit()`）、回傳的事件格式不對（鍵只能是 `make_event` 給的那幾個，`type`、`seq`、`detected_at` 由核心給；`url` 是字串、`at` 是字串或 null、要存得成 JSON）或 `status()` 的鍵與值不全是字串時，只少了這個來源這一輪的事件與狀態列：同一輪其他事件、心跳與喚醒照常；`monitor.log` 記一列 `source_failed <模組> <原因>`（同一原因只記一次，原因變了或恢復後再壞才再記）；`patrol.sh` 在它的狀態列位置印「事件來源 <模組> 讀不到：<原因>」。

**stock-lab 的來源**（[`stock_lab_events.py`](../../tools/ops/stock_lab_events.py)）：

- **daily**：每一個 `end` 列記 `job_end`（成功是搭下一次、失敗是急件）；**news**：news 或 news-llm 失敗（`exit` 不是 0，或 `news_llm_exit` 是 `1`／`wrapper_error`）的 `end` 列，前一個 `end` 列同一種失敗是搭下一次、其他是立即（分級見上面「喚醒分級」表）。兩個 job 各讀最新兩個日誌檔（`daily-YYYYMMDD.log`，7 天前的是 `job.py` 壓成的 `.log.gz`，#1440；事件 id 仍用 `.log` 檔名），去重鍵是檔名與 `end` 列時間。
- **看門狗**：`watchdog.log` 的 `gh_auth_failed` 列記 `gh_auth:<台北日>`（急件），與 monitor 自己的 gh 被拒同一個 id。
- **狀態列**：「排程 daily」「排程 news」是最新日誌檔名與最後一個 `end` 列（沒有就寫「沒有結束列，可能執行中或中斷」），「看門狗」是 `watchdog.log` 最後一列。
- **日誌在哪**（#1509）：volume `stock-data` 的 `/data/logs`。所以它宣告 `HOST_PROGRAMS = ("docker",)`（#1514）。monitor 在 scheduler 容器裡時直接讀（`--source-logs`，即 `<資料目錄>/logs`）。主機 runner（`MONITOR_RUNNER=launchd`）時，模組以 `docker exec` 在正式 compose project（`compose_project`，`STOCK_COMPOSE_PROJECT` 優先）的 `scheduler` 容器裡跑它自己的 `stock_lab_events.py read /data/logs <起點> <現在>`，只帶回事件與狀態列（一個 JSON 物件），不搬整份日誌（daily 日誌一份約 6.5 MB）。同一組日誌兩種讀法的事件（id、kind、ref、summary、tier）與狀態列相同。每個 docker 呼叫最多 30 秒，耗時與結果以 `calls()` 報給 `calls` 列（`docker_ps`、`docker_exec`，#1613）；docker 沒裝、OrbStack 沒開、容器不在、逾時、容器裡是舊版（沒有 `read`、回的格式不對）都只算這個來源這一輪讀不到（`source_failed stock_lab_events RuntimeError: <原因>`），同一輪其他事件、心跳與喚醒照常。
- **重放**（`replay_tier`，從 `wake_replay.py` 搬來，[決定 7587279683](https://github.com/YiCheng0608/stock-lab/issues/1432#issuecomment-7587279683)）：daily 看 `exit`；news 的失敗在前兩小時加 10 分鐘內有同一種失敗（`exit` 是否非 0 與 `news_llm_exit`）時是搭下一次，否則立即。佇列裡沒有成功的 `end` 列，所以以此代替「前一個 `end` 列」。
