<!-- owns: 建單的檢查、派工腳本的步驟、實作時的金鑰檔與 Docker 資源、結案腳本的步驟、gate 收尾的驗證與 DB 深度審查、PR 檢查規則的細節、CI 後端測試分流、大 PR 的算法與複核、獨立 review 的做法、deploy.sh 的參數、CLI 版本的來源與釘版、deploy.sh 的拒絕條件、deploy.sh 的步驟、部署記錄、deploy.sh 的 exit 碼 -->
# 流程與部署手冊參考

[工作手冊](../WORKFLOW.md)「任務流程」「Review 與合併」與[發佈與部署](../RELEASE.md)「部署」照步驟做時用不到的細節（#1857）：腳本內部步驟、實測、歷史原因與少見的例外。手冊原處留一行「遇到什麼時讀這裡哪一節」，照那一行讀一節，不必整份讀。各節是逐字搬來的原文，只把相對連結改成從本目錄算；原文裡的「第 N 步」「本節」「見下節」指手冊的步驟與段落，「上面第三行」「第四行」指手冊量大 PR 的命令，「上節」「上表」「下段」指這裡相鄰的部署各節。

## 建單的檢查

AC 有「部署後一週」「部署後第一個交易日」「自然流量」「滿 N 個交易日」這類字樣而沒寫等待理由，`dispatch.sh` 不派（#1759）。

UI 任務（改 verify 五個頁面組的頁面：今日名單（含大盤）、我的追蹤、族群、個股、新聞；主導航是六項（[PRODUCT_SPEC §2](../PRODUCT_SPEC.md#2-主導航與資訊順序)），策略說明不在 verify，新聞不在主導航但在 verify）的 AC 固定加一條「更新對應的 [`features/*.md`](../../.claude/skills/verify-stock-lab/features) 或寫明不需更新」。

## 派工

統籌照[任務檔模板](../templates/task-file.md)把任務全文（Issue 連結、AC、白名單、驗證方式，以及「提問與回報照[留言類型](../WORKFLOW.md#留言類型)寫在 Issue／PR 留言」一點）寫成 UTF-8 檔（不經 PowerShell 管線），放 worktree 外、統籌換手後仍在的目錄（例如 `$HOME/t<issue>/task/task.md`；工程師把 `$HOME/t<issue>/` 列進 PR 本文的 worktree 外暫存目錄，結案時以 `--extra-dir` 刪）。pytest 的 `--basetemp` 要用同一目錄下的另一個子目錄（例如 `$HOME/t<issue>/b1`），因為 pytest 開跑時會清空 basetemp，全綠時也會刪掉它，任務檔不能放在裡面。目錄名不能含 `"`、`$`、反引號、`%`、`!`，dispatch.sh 會拒絕（exit 64）。

Codex 的派工參數、任務檔權限、resume 及獨立 review 依[代理切換](AGENT_PROVIDERS.md)。以下 Claude 啟動命令與 Read 工具只適用 Claude。

[`dispatch.sh`](../../tools/ops/dispatch.sh) 先 fetch 再從最新 `origin/master` 建 worktree；子單的 PR 目標是[長期整合分支](../WORKFLOW.md#長期整合分支)時加 `--base origin/<該分支>`，fetch 與「新 worktree 的 HEAD 等於最新 base」的核對都改用它。開 worktree 一律用它，Claude、Codex 都一樣（[AGENTS「任務生命週期」](../../AGENTS.md#任務生命週期)第 2 步；沒帶 `--no-parent` 的 `orca worktree create` 由 hook 擋，[GUARDRAILS](../GUARDRAILS.md#規則與強制手段)）。下列命令說明它依序做什麼，前兩行不手動下（模型預設 `opus`／`medium`；`--base-branch` 只在 `--base` 不等於 `origin/master` 時加）：

```text
orca worktree create --repo id:<repoId> --name task-<issue>-<slug> --no-parent --setup skip [--base-branch origin/<branch>] --json
git -C <path> branch -m <orca-branch> task/<issue>-<slug>
orca terminal create --worktree id:<repoId>::<path> --title "#<issue> <slug>" [--shell git-bash] --command "COMPOSE_PROJECT_NAME=task-<issue> CLAUDE_CODE_DISABLE_BG_SHELL_PRESSURE_REAP=1 claude --model <model> --effort <effort> --settings '{\"permissions\":{\"additionalDirectories\":[\"<任務檔目錄>\"]}}'" --json
orca terminal wait --terminal <handle> --for tui-idle --timeout-ms 60000 --json
orca terminal read --terminal <handle> --screen --json
orca terminal send --terminal <handle> --text "請用 Read 工具讀取任務檔 <path>（UTF-8），依其內容開工；開工留言回貼任務檔裡的 Issue 連結與 AC 數。" --enter --wait-submit 30 --json
```

terminal 只收到這一句，`<path>` 是任務檔的絕對路徑（Windows 寫成 `C:/…`）；任務全文不經 terminal，沒有長度上限，引號、`$`、反引號與換行都不必跳脫（#315）。`--settings` 把任務檔目錄列進 `permissions.additionalDirectories`（只對這個 session、只有這個目錄；目錄寫成 JSON 字串，非 ASCII 字寫成 `\u` 跳脫），session 不管在哪種權限模式下，讀任務檔都不會跳詢問。不用 `--add-dir`：Claude Code 2.1.326 起，`--add-dir` 給的目錄不在已信任的目錄底下時，啟動就停在「Adding a new directory … Is this a directory you created or one you trust?」信任框，預設選項是「No, exit」，每個新 session 都再問（#835 實測 [6933733868](https://github.com/YiCheng0608/stock-lab/issues/835#issuecomment-6933733868)）。所以派工**不需要使用者做一次性的信任設定**。wait 回 `satisfied:true` 之後先讀畫面（`orca terminal read --screen`），因為信任框開著時 `tui-idle` 照樣回 `satisfied:true`：畫面有信任或權限確認框的字樣（判定字串只在 dispatch.sh 開頭的 `trust_marks`、`menu_marks`）就不送那一句、也不送 Enter。畫面讀不到也不送（exit 1），包括 Orca 回的不是算出來的畫面（`source` 不是 `screen`，例如 `screen-unavailable` 時改給的累積輸出，TUI 用游標畫的空白不見了，字樣比不到），以及畫面上沒有字。比對前把終端機折行的列接回去，空白與換行一律當成一個空格。沒有框才送，送出後看 `turn_started` 並讀回 terminal，最後看板設開發中；輸出一行 JSON（worktree、branch、HEAD、terminal、任務檔路徑、claude 拿到的 `--settings`（`settings`，resume 時照抄）、是否已送出）。exit 1 是未送出；exit 3 是已送出但未見開始，先 `orca terminal read`，不要重送；exit 5 是 terminal 停在確認框、未送出（送出時 Orca 回 `agent_prompt_blocked` 也算），訊息寫明 terminal handle 與要選什麼。確認框只有使用者能選（[COORDINATOR「前提與限制」](../COORDINATOR.md)；例外是開工後要擋的命令，統籌可以選 No，[參考「前提與限制」](COORDINATOR_REFERENCE.md#前提與限制)），統籌請使用者到那個 terminal 自己選；選完回到輸入框後，統籌手動送那一句（上面的 `orca terminal send`），不重跑 dispatch.sh（branch 已建，會 exit 1）。工程師接手後在 Issue 留一則 `回報：開工` 留言（session、branch、HEAD、任務檔路徑、任務檔裡的 Issue 連結與 AC 數）；統籌拿 Issue 連結與 AC 數對照任務檔，對不上就是沒讀到完整檔案，在 Issue 留言後通知工程師重讀。verify 五個頁面組的端到端驗證由 CI `verify` job 負責（[verify-stock-lab CI 模式](../../.claude/skills/verify-stock-lab/SKILL.md#ci-模式)，依改動範圍只驗受影響的頁），工程師不必在自己的 branch 另跑；UI 任務的截圖仍依規則 c 附在 PR。

派工後的新 PR 與新留言由常駐的事件 monitor 發現並喚醒統籌（[無人值守運作](../COORDINATOR.md#無人值守運作)），統籌 session 不必自己輪詢。工程師的提問與回報照[留言類型](../WORKFLOW.md#留言類型)寫在 Issue／PR 留言，不依賴口頭通知。反方向：工程師 session 不會自己查 GitHub，統籌在 Issue／PR 留言給工程師（`review：`、`決定：`）後，必須對該工程師 terminal 送一句短通知並附留言連結，再讀回確認已開始處理；內容以留言為準，terminal 只用來喚醒。

## 金鑰檔與 Docker 資源

放 token 的 `.env` 由使用者自己建，agent 只看 `.env.example`（key 與說明寫在那裡）；`.env` 不讀、不搜、不複製、不改，要它的值時請使用者執行。這個 hook 防的是 agent 不小心讀到，防不了刻意繞過（例如先寫一支會讀 `.env` 的腳本再執行），真 token 放進 `.env` 前要知道這點。hook 對 Bash／PowerShell 從寬擋：命令字串提到 `.env` 路徑就擋，連 commit 訊息與 heredoc 裡的字也算，要搜這段文字改用 Grep 工具（pattern 不檢查）、commit 訊息改用 `-F <檔案>`。compose 會把 env file 的值展開進容器的環境變數，所以 hook 也擋會印出它們的 docker 命令（`docker compose config`、`docker inspect`、`docker run`／`exec` 等；放行與擋下的旗標只寫在 [GUARDRAILS](../GUARDRAILS.md) 不讀 `.env` 那一列，#360）。以變數名印出（`sh -c 'echo $TOKEN'`）的寫法擋不到。

任務自己 build 的 image 用 `t<issue>` tag，compose project 名稱用 `t<issue>` 或 `task-<issue>` 開頭，結案時才會被清掉（第 6 步）。工程師與 review session 不跑 `docker image prune`、`docker builder prune`、`docker volume prune`、`docker system prune`：dangling image 與 build cache 是所有任務共用的，由結案、[主機清理與磁碟不足自動清理](LOCAL.md#磁碟不足自動清理)清；空間不夠時統籌也可以直接清 build cache（#1 [7623820611](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7623820611)）。

## 結案

合併後 master CI 綠 → Issue 自動關閉、看板完成（PR 進[長期整合分支](../WORKFLOW.md#長期整合分支)時 GitHub 不自動關，由 `close_task.sh` 關）；遠端 branch 由 GitHub 自動刪（repo 設定 `delete_branch_on_merge`）；統籌在 `master` 管理 checkout 跑 `bash tools/ops/close_task.sh <issue> [--extra-dir <PR 本文寫的 worktree 外暫存目錄>]...`（同一 Issue 有多個 `task/<issue>-*` 或 `task-<issue>-*` worktree 時加 `--slug <slug>`）；清理後它把管理 checkout 快轉到新 master 並重建、驗證[程式索引](../WORKFLOW.md#程式索引)，不另外手動刷新。

[`close_task.sh`](../../tools/ops/close_task.sh) 先確認 PR 已合併、PR 目標分支（`baseRefName`：master 或[長期整合分支](../WORKFLOW.md#長期整合分支)）上它的 merge commit CI 綠（該分支最新一次也不是紅）、本地 branch 已在 `origin/<目標分支>` 裡、worktree 沒有未 commit 的改動、terminal 都閒置，才關 terminal、`orca worktree rm --force`＋`git worktree prune`（殘留目錄一併刪）、刪本地 branch、刪暫存目錄（裡面的 junction／symlink 先拆，不跟隨）、並刪該任務各工程師 session 的 Claude Code scratchpad（#472，規則見 `close_task.sh` 開頭與 GUARDRAILS）、清該任務的 Docker 資源、看板設完成並讀回；任一前提不符就不刪任何東西並非 0 結束。

結案前照 PR 的證據勾 Issue 的 AC；留到合併後的 AC 要有一則留在該 Issue（不是 PR 頁）、文字寫出 `AC-<n>`（逐條，或範圍「AC-1～3」）的未兌現[統籌承諾](../COORDINATOR.md#無人值守運作)（`commit.sh add`）：本文還有 `- [ ] AC-<n>` 而沒有這種承諾時，`close_task.sh` 在刪任何東西前以 exit 5 停下並列出那幾條，承諾檔讀不到也不放行（#1275，規則在 [`commitments.py`](../../tools/ops/commitments.py) 的 `uncovered_ac`；劃掉的 AC 不算）。

任務的 worktree 是 branch 為 `task/<issue>-*` 的那個，或 dispatch.sh 建的、目錄名 `task-<issue>-*` 的那個（工程師切到別的 branch 開第二個 PR 時也認得，#1219）：它上面的別的 branch（或 detached 的 HEAD）也要已在 `origin/<目標分支>` 裡，該 branch 隨 worktree 一起刪（step `worktree_branch_deleted:<branch>`）；有 `task-<issue>-*` worktree 沒被選為要刪的（例如 `--slug` 選了另一個，而它不在自己的 `task/<issue>-*` branch 上），就拒絕、不設看板。刪完後，同一 Issue 其他本地 `task/<issue>-*` branch 沒有 worktree 在用、已在 `origin/<目標分支>` 裡的也刪（`other_branch_deleted:<branch>`），其餘留著並列出原因（`other_branch_kept:<branch>:<原因>`），不擋結案。

repo 與各 worktree、`$HOME`、磁碟根、`stock-lab-data` 與 `STOCK_DATA_DIR` 不能當 `--extra-dir`；路徑中間經過 junction／symlink 或用了 8.3 短檔名也拒絕，請給實際路徑。Issue 有 `統籌承諾：` 留言時依承諾的順序與時點清理。要保留已關任務的 `~/t<n>` 或 `t<n>`／`task-<n>` Docker 資源時，承諾開在該 Issue，或在內文寫出那個名稱（例如 `task-776_research`），[主機清理](LOCAL.md#主機清理)才會留著，兌現前不刪。

`--extra-dir` 裡有 `.git` 時，`close_task.sh` 逐一核對，全部通過才和暫存目錄一起刪；有一個不符或讀不到就整個停下、什麼都不刪，並印出是哪個 `.git`、哪一項（#2008，`coordinator_json.py` 的 `extra_repos`）：

- **clone**：沒有未 commit、未追蹤、被忽略的檔，沒有 stash，HEAD 與 `refs/remotes` 以外的每個 ref（本地 branch、tag、notes 等）都在 `origin/master` 或這個 PR 的 merge commit 裡；管理 checkout 有同名、指到同一個物件的 tag 直接通過（例如不在 master 的 `v1.0`）。worktree 或 submodule 的 `.git` 檔、`.git` 是連結、還有別的 worktree 靠它、有 `assume-unchanged`／`skip-worktree` 的檔也停下。step 是 `extra_clone_removed:<目錄>:<HEAD>`。
- **被殺掉的 pytest 留下的假 repo**：在 basetemp（直接放著 `backend/tests/conftest.py` 的空標記檔 `.pytest-run-<32 個十六進位字元>` 的目錄）底下的 `test…<數字>` 目錄裡、沒有指向網路位址的 remote；不符就照 clone 核對。標記檔鎖著（那輪還在跑）、`.git` 是連結、或 `.git` 檔指到 basetemp 以外就停下。step 是 `extra_pytest_repo_removed:<目錄>`。
- **限制（看不到的）**：只在 reflog 裡的 commit、放在 `.git/` 裡的檔、旁邊的 bare repo，都不核對，會跟著刪。
- **限制（還在跑的 pytest）**：在容器裡還在跑的 pytest，主機看不到它的鎖，會照刪；結案時 PR 已合併，後果只是那輪測試失敗，所以不另外查容器。

刪第一個暫存目錄前會再全部核對一次，和第一次不同就以 exit 3 停下，暫存目錄都留著（這時 worktree 已經刪了）；每個目錄刪之前再核對它自己，不同也以 exit 3 停下，留著那個與後面的目錄。處理好後加 `--pr <n>` 重跑。主機清理（`sweep.sh`）不做這些核對，遇到 `.git` 照舊留著。

Docker 資源只刪名稱屬於這個任務（`t<issue>`／`task-<issue>`；前綴讀 `workflow.json` 的 `task_prefixes`，[Docker 清理](WORKFLOW_CONFIG.md#docker-清理)）、而且[查得出是本專案](LOCAL.md#別的專案用同一個單號)的（worktree 或任務檔，#1973），刪除範圍、有容器在跑時、`prune` 與 docker 無回應時的處理見 [GUARDRAILS](../GUARDRAILS.md) 的「結案腳本刪任務的 Docker 資源」列與 [`coordinator_lib.sh`](../../tools/ops/coordinator_lib.sh) 的 `docker_cleanup`（#360）。之後它跑[主機清理](LOCAL.md#主機清理)（`sweep.sh`，#941），把其他已關任務留下、查得出是本專案的 `~/t<n>` 與 Docker 資源、7 天沒動的 scratchpad 一併清掉，關閉超過 30 天的 `evidence/<n>/` 打包成 `<n>.tar.zst`（#1440），steps 記成 `sweep:<step>`，失敗不影響結案。

`--extra-dir` 與 `~/t<issue>` 底下的檔被 `origin/<目標分支>` 的檔或 Issue／PR 的本文與留言寫到、而 `evidence/<issue>/SHA256SUMS` 不存在、驗不過，或被引用的第一層名稱不在 `evidence/<issue>/` 底下時，`close_task.sh` 不刪任何東西並列出引用處與要搬去的目錄；搬時照原名保留第一層（`~/t<n>/out/…` → `evidence/<n>/out/…`，不要攤平，#1557），確定不需要時加 `--no-evidence-needed <理由>` 並在結案留言寫同一個理由（[GUARDRAILS](../GUARDRAILS.md#規則與強制手段)「結案腳本不刪被引用的存證」列，#1545）。

結案時對照本次 review 留言、CI 失敗與使用者糾正，用一次 `gh search issues "<關鍵字>" --repo YiCheng0608/stock-lab --match comments` 查同關鍵字的「第一次」留言（留言格式見 [encode-lesson skill](../../.claude/skills/encode-lesson/SKILL.md) 第 1 步），不用 `--paginate` 翻全部留言；有重複就是第二次，另建一張 `[任務]` 把它編成會失敗的檢查（[#228](https://github.com/YiCheng0608/stock-lab/issues/228)），並更新 [GUARDRAILS](../GUARDRAILS.md) 對照表。

記憶（#705）：任務讓 Claude Code 記憶過期時（檔案刪除、流程改變、角色改名、坑已編成檢查），工程師在 PR 本文「欄位」區的「會過期的記憶」列出檔名與改法（沒有就寫「無」），自己不改記憶目錄。統籌在 `close_task.sh` 之後照這一欄改記憶，並同步 `MEMORY.md`。`close_task.sh` 最後以 `memory_check.py` 唯讀檢查記憶目錄，失敗時以 3 結束、看板不動；改好記憶後以 `--pr <n>` 續跑。細節見 [COORDINATOR「記憶」](../COORDINATOR.md#記憶)。

## gate 收尾

每個 gate 收尾、或每合併約 3 個 PR 後，統籌在以最新 `origin/master` 為底的 worktree 跑一次 [verify-stock-lab 真資料模式](../../.claude/skills/verify-stock-lab/SKILL.md#真資料模式)（五頁全套，正式 DB 唯讀副本），結果貼在該 gate 的 Issue。verify（CI 或真資料）抓到的 bug，修的同一個 PR 要加一條會先失敗的檢查（測試或 verify 檢查項），不能只修不加。worktree 的 branch 命名 `task/<貼結果的 Issue>-...`（否則 Evidence 不推 `pr-assets`），並在該 worktree 另開 session 執行（skill 拒絕在 `master` 分支跑）。發佈與部署（tag、`deploy.sh`）見 [RELEASE](../RELEASE.md)；V1 G7 窗口用過的發佈隔離已結束，見 [RELEASE 的 V1 發佈隔離（歷史）](../RELEASE.md#v1-發佈隔離歷史)。

每個 gate 收尾時，統籌另跑一次 DB 深度審查（[#391](https://github.com/YiCheng0608/stock-lab/issues/391)）：先照 [LOCAL](LOCAL.md#取正式-db-的唯讀副本) 的標準命令（`tools/ops/copy_db.py`）取正式 DB 的唯讀副本，在以最新 `origin/master` 為底的 worktree 跑 `python tools/audit/audit.py --db <副本> --out <目錄>`，把 `<目錄>/summary.md` 貼在該 gate 的 Issue。

- **審什麼**：工具不 import 產品的計算函式，依 [Canonical v1 規格](../spec/README.md) 獨立重算全歷史，比對日線、raw、除權息欄位與缺漏、來源與日期欄位、技術指標、訊號的法人與融資比率、候選分數與族群分數。項目清單與各項範圍寫在 [`audit.py`](../../tools/audit/audit.py) 開頭。
- **只讀**：DB 用唯讀連線，raw 依副本的 `payload_path` 經 `app.raw_paths.payload_file` 找檔（舊 Windows 路徑在容器內讀 `STOCK_RAW_DIR` 底下），只以 `rb` 開啟；兩處都沒有時，`--raw-dir` 可改指 raw 副本。主機的 `raw/` 已刪，在主機直接跑讀不到 raw，要在容器內跑或給 `--raw-dir`（[LOCAL](LOCAL.md#讀-raw-的工具)）。拒絕正式 DB（含 hard link）、`--out` 指到正式資料目錄底下（字面與解析連結後都比）、台北 21:15～23:30（當晚 daily 成功後[提早放行](COORDINATOR_REFERENCE.md#daily-時段的放行)）與可用記憶體不足（`--min-free-gb`，預設 5）。跑到 21:30（放行的晚上是 22:50）就停在下一項之前，其餘記無法判定，exit 3；之後用 `--only` 補跑剩下的項目。
- **三態**：失敗是 DB 和重算或 raw 不一致；無法判定是 raw 讀不到、母體重建不出，或列寫入之後它讀到的輸入才被更正而沒有重算（`inputs_changed_after_write`：籌碼比率只看窗口內的籌碼列與日線，價格類只看窗口內的除權息；筆數與例子列在 summary）。失敗的項目由統籌建 Issue 處理，工具不修資料。

master 另有 CI 每晚全套（`schedule`，台北 22:40；也可手動 `workflow_dispatch`）：後端、前端全部跑，`verify` 驗五頁。紅了照 master CI 紅處理（見 [Review 與合併](../WORKFLOW.md#review-與合併)）。

## PR 檢查規則的細節

PR 必須 CI 全綠。必要檢查有兩個，各只由一個 workflow 產生，互不覆蓋（#1758）：`required`（`.github/workflows/ci.yml`，完整測試；開 PR、推 commit、重開 PR 時跑）與 `pr`（`.github/workflows/pr.yml`，同樣時機，加上改本文與 label）。改本文或 label 只重跑 `pr`，不重跑也不取消完整測試。改 PR 的目標分支後 `pr` 會紅，要關掉再重開 PR（或推 commit）讓完整測試對新的目標分支跑一次。`pr` 檢查（[`tools/ci/checks.py`](../../tools/ci/checks.py) `pr` 模式）讀 PR 當下的本文、label 與 commit 訊息：
- a. 改到[分流](../WORKFLOW.md#分流)第 1、2 類路徑，本文要有 `Closes #<issue>`。
- b. 本文「AC 逐條結果」的每一條 AC 後面要有內容；第 1、2 類 PR 必須有這一區。
- c. 改到 `frontend/src/` 的非測試檔，本文要有圖片或 `pr-assets` 連結。
- d. 改到 `HIGH_RISK_PATHS`，PR 要有 `independent-review` label。
- e. commit 訊息不得有 closing keyword（`Fix #N`、`Closes #N`、`Resolves #N` 等）：commit 一進 master 就會關 Issue，早於結案步驟。
- f. 改到第 1、2 類路徑，本文「欄位」區要有一行 `- 會過期的記憶：<內容>`，內容不得為空（沒有就寫「無」）；只查有沒有內容，寫得對不對由統籌結案時判斷（#705，[COORDINATOR「記憶」](../COORDINATOR.md#記憶)）。
- g. 本文（含 HTML 註解）不得有沒遮的富果報價（#834）：樣式與 `tools/ops/quote_guard.py` 同一份，錯誤只寫行號與樣式；先用 `quote_guard.py mask` 遮好再貼（[DATA_SOURCES 盤中報價](../DATA_SOURCES.md#盤中報價)）。

## CI 後端測試分流

後端測試在 CI 分兩個 job，不重跑全套（#378）：`backend` 在 runner 上以 pytest-xdist 平行跑 `backend/tests` 全套（#442；本機只跑相關測試檔，#595），分成八片同時跑（#746、#1165、#1758）：各片跑什麼寫在 `suite_split.py` 的 `BACKEND_SHARDS` 註解，`rest` 跑清單以外的全部，新增的測試檔自動落在 `rest`。清單只寫在 `SHARD_FILES`，清單裡的檔案不存在或同一檔在兩份清單時 `suite` job 與 `tools/ci` 的測試都紅；`docker` 在 image 內建置、import `app`／`worker` 全部模組、截圖，並只跑 [`docker_suite.json`](../../tools/ci/docker_suite.json) 的 `docker` 列出的測試——結果會隨 image 的執行環境（tini 當 PID 1、非 root、image 內的 node 與 chromium）改變的那些。`suite` job 以 [`suite_split.py`](../../tools/ci/suite_split.py) 比對兩個 job 的報告（`backend` 每片一份）：全套每個測試都要在其中一個 job **實際執行**（不是 skipped），否則 CI 紅並列出 test id；比的是執行而不是收集，因為 `backend` 各片合起來收集全套，只比收集永遠成立。各片收集的聯集不等於全套（有測試哪片都沒跑）、有測試在兩片都收集到、或少了某片的報告，也紅。`docker` 列出的測試在 image 內被 skip 也紅（它們在 runner 上也會通過，不另外檢查就會漏掉 image 退化）。新增只在 runner 上跳過的測試（缺 image 才有的工具、`skipif`）時，把它或它的檔案加進 `docker`；Windows 專屬、CI 哪裡都不會跑的測試寫進同一檔的 `skipped_everywhere` 並附原因，已能執行的項目留在裡面也會紅。本機檢查在容器內只跑相關測試檔（[本機檢查](../WORKFLOW.md#本機檢查)）。

## 大 PR 的算法與複核

過去約 1/3 的 PR 落在門檻以上（量測見 [#714 提問](https://github.com/YiCheng0608/stock-lab/issues/714#issuecomment-6882847893)），比例或統籌 context 不如預期再調。

- **誰取代誰**：子代理取代統籌的行內 review。過門檻又改到 `HIGH_RISK_PATHS` 的 PR 只派一個子代理，獨立 review（本節後面「改到 `HIGH_RISK_PATHS` 的 PR 加一次獨立 review」那一點）由它一併做，照任務文模板的「高風險」一節，不另開第二個。
  - **理由**：#757、#758 各派兩個子代理，各讀一次整份 diff，兩個合計分別約 2.2M、3.6M 成本單位（#708 AC-8 [6889519625](https://github.com/YiCheng0608/stock-lab/issues/708#issuecomment-6889519625)）。
  - **獨立性**：子代理不帶統籌的 context，所以和統籌是兩個獨立的判斷（使用者 2026-11-15 決定 [#1 6889774268](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6889774268)）。
  - **沒過門檻的高風險 PR**：照舊，統籌行內 review 加獨立 review（`/code-review` 或另開 session）。兩者都要跑時，統籌兩份都核對，只寫一則 `review：`。
- **怎麼算**：第一次 review 時在管理 checkout 對 PR head 與 `origin/master` 的 merge-base 量。行數是新增＋刪除，不算 lock 檔（`frontend/pnpm-lock.yaml`、`*.lock.txt`）、擷取的官方原始資料與凍結金樣（`backend/tests/fixtures/`、`tools/verify/fixture_candidates.json`）、純搬移、整檔刪除與二進位檔；手寫的 fixture 程式、測試碼與文件都算。token 是同一範圍的 diff 位元組數 ÷ 3.5（粗估：中文 3 位元組約 1 token、程式約 4 字元 1 token），加 PR 本文的截圖張數 × 1,600。

- **複核**：修完後只看上次 review 之後的增量，也就是 `<上次 head>..<新 head>` 的 first-parent 非 merge commit（update-branch 帶進來的 master 不算）。增量的行數把上面第三行換成 `git log --numstat --format= --no-merges --first-parent "<上次 head>..$H" "${P[@]}" | awk '$1 != "-" {n += $1 + $2} END {print n+0, "行"}'`，token 把第四行的 `git diff …` 換成 `git log -p --format= --no-merges --first-parent "<上次 head>..$H" "${P[@]}"`。增量沒過門檻就統籌行內複核；過門檻就再派一次，任務文的範圍只給增量。

- **怎麼派**：照 [review 任務文模板](../templates/review-task.md)填好當 prompt，Codex 依[代理切換](AGENT_PROVIDERS.md)開獨立 review，Claude 用 Agent 工具開，參數照抄：`subagent_type: "general-purpose"`、`model: "opus"`、`effort: "xhigh"`（使用者 2026-11-14 決定 [6875651278](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6875651278)）、`description: "PR #<pr> review"`；背景執行（Agent 工具預設，結果以通知回來）。不用 `fork`：fork 帶著統籌的整個 context，就失去分出去的意義。模板寫明子代理只讀、何時才跑測試、回報格式（必修／不擋合併／AC 逐條／GUARDRAILS 清單／看了哪些檔／哪些沒看）。

- **核對**：統籌收到結果後逐項讀程式核對，才寫 `review：` 留言。
  1. 每個必修：只讀它引用的那段（`git show <head>:<path>`），確認問題存在、失敗情境成立；不成立的刪掉或降成建議，留言寫一句為什麼。
  2. 不擋合併：讀過，挑值得的寫進「建議」。
  3. 沒看的檔與沒跑的測試：統籌判斷要自己看，或以 `SendMessage` 對同一子代理續問（不重開）；都不看的寫進 review 留言。

## 獨立 review

改到 [`HIGH_RISK_PATHS`](../../tools/ci/stock_lab_checks.py) 的 PR 加一次獨立 review（`/code-review` 或另開 session；過大 PR 門檻的由 review 子代理一併做，見上面「誰取代誰」）並加 `independent-review` label。獨立 review 要寫出「這個變更安全是因為哪一個事實」，以及證明它的方式（命令與輸出、查詢或測試名稱）。另開的 review session 在本機 build 或起 compose 時，image tag 與 compose project 用 `t<pr>-review` 開頭（結案腳本只清 `t<issue>`，PR 的資源不會被它刪；其他名稱的 compose `run`／`up`／`build` 由 hook 擋下，[GUARDRAILS](../GUARDRAILS.md)），結束前自己 `docker compose -p t<pr>-review down --volumes --rmi all`；與工程師一樣不跑任何 `prune`（[任務流程](../WORKFLOW.md#任務流程)第 3 步；PR #349 第一次 review 曾刪掉別人的 image）。派 review session 的任務文要寫進這兩點。

## deploy.sh 的參數

`deploy.sh <tag> [--checkout DIR] [--project NAME] [--operator NAME] [--wait-timeout SEC] [--web-port N] [--api-port N] [--env-file PATH] [--claude-code-version X.Y.Z] [--codex-version X.Y.Z] [--no-comment] [--python EXE]`。

- **發佈 checkout**（`--checkout`，預設 `STOCK_RELEASE_DIR`、再來是 `~/stock-lab-release`）是 compose 的 project 目錄：tag 在這裡 checkout，build context 與 `docker-compose.yml` 都是該 tag 的；`.env`（[容器內的 claude 與 gh 認證（.env）](SETUP.md#容器內的-claude-與-gh-認證env)，不進 Git、git 忽略它，不算未 commit 的改動）也放在這裡。要從另一個 checkout 執行：checkout tag 會改寫發佈 checkout 的檔案，腳本在發佈 checkout 裡就拒絕。
- **compose project**（`--project`，預設 `STOCK_COMPOSE_PROJECT`、再來是 `stock-lab`）：image 是 `<project>-backend:<tag>`（api、scheduler）與 `<project>-web:<tag>`，資料在 volume `<project>_stock-data`。`COMPOSE_PROJECT_NAME` 不採用：任務 session 的它是 `task-<issue>`（[本機檢查](../WORKFLOW.md#本機檢查)）。
- `--wait-timeout`：`compose up --wait` 等服務 healthy 的秒數，預設 300。`--no-comment` 不在 #1 留言，只用於臨時 checkout 與 project 的演練（[`tools/compose/deploy_smoke.sh`](../../tools/compose/deploy_smoke.sh)，CI `compose` job）。演練成功後也會跑真的[主機清理](LOCAL.md#主機清理)，在主機上演練時先設 `STOCK_SWEEP=off`。
- `WEB_PORT`、`API_PORT`、`STOCK_ENV_FILE`（[Docker compose](SETUP.md#docker-compose)）：呼叫端 shell 裡的這三個變數一律丟掉，避免剛跑過 smoke 的 shell 把正式 project 換到別的埠或 env file。compose 改從發佈 checkout 的 `.env`、再來是 compose 檔的預設取得；要指定時用 `--web-port`、`--api-port`、`--env-file`（演練用）。

## CLI 版本的來源與釘版

**CLI 版本**（#1740，使用者 2026-12-22 決定 [7931439366](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7931439366)）：backend image（api、scheduler）裝的 Claude Code 與 Codex 跟主機同一版，因為 `sonnet` 這類別名對到哪個模型由 CLI 版本決定。

- `deploy.sh` 在 build 之前以 [`cli_versions.py`](../../tools/ops/cli_versions.py) 讀主機的 `claude --version`、`codex --version`，用 `docker compose build --build-arg` 傳給 `backend/Dockerfile` 的 `CLAUDE_CODE_VERSION`、`CODEX_VERSION`。Dockerfile 裡的值只是 CI 與開發 build 的預設，部署不會退回它。不走 compose 檔的 `args`：compose 檔是該 tag 的，#1740 以前的 tag 沒寫就會不知不覺用預設。
- 主機更新了 CLI、沒有新 tag 時，以目前的 tag 重跑 `deploy.sh` 就換上新版：版本是 build arg，變了 Docker 就不沿用用到它的快取。Dockerfile 的這兩個 ARG 宣告在 apt、gh、pip 各層之後，所以換版只重跑 npm 安裝與它後面的小層。build 期間 `deploy.sh` 拿著四把鎖，不要把這兩個 ARG 移回前面。
- **回退或釘版**：`--claude-code-version X.Y.Z`、`--codex-version X.Y.Z`，給了哪個就用哪個、不讀主機的那個 CLI（只收完整版本號，`latest` 會 exit 64）。新版 CLI 出問題時用它；部署上一個 tag 回不到舊 CLI，那次 build 一樣讀主機。選項不會記住，下次部署沒帶就又跟主機。釘版期間 `patrol.sh` 會標出來，重跑 `deploy.sh`（含[含 migration 的版本](../RELEASE.md#含-migration-的版本)第 6 步）要保留指定版本就再帶同一個選項。呼叫端 shell 的 `CLAUDE_CODE_VERSION`、`CODEX_VERSION` 不採用。主機沒裝 codex（例如 Windows 備援機）時也用 `--codex-version` 指定。
- 用到的版本與來源（`host` 或 `option`）記在部署記錄與輸出 JSON 的 `cli_versions`，以及 #1 留言。image 實際裝的版本用 `docker compose -p stock-lab exec scheduler claude --version`（`codex --version`）讀回。
- `patrol.sh` 每次印一行 `CLI 版本：claude 容器 …／主機 …；codex 容器 …／主機 …`，不同時加「不一致」與重新部署的提示；`deploy.json` 記的來源是 `option` 的那個改標「指定版本（部署時用選項）」，不提示重新部署，免得照提示做把回退蓋掉。容器端讀的是兩個套件的 `package.json`，不啟動 CLI。scheduler 不在、讀不到或 docker 5 秒沒有回答時印「讀不到」與原因；只印，不影響名額與 exit 碼，要不要重新部署由統籌決定。換版後讀回下一輪新聞判讀的狀態與 `llm_model`，壞了就用上面的選項回退。

## deploy.sh 的拒絕條件

下列任一情況拒絕並 exit 1，發佈 checkout 的 HEAD、工作樹與 tag，以及 image、容器、volume 都不變（在 fetch 之後才發現的拒絕，會刪掉 fetch 新建的 tag ref；部署前就有的同名 tag 保留；DB revision 一項與 build 後再查的早上時段在 build 之後，只多出新 build 的 image）：

| 檢查 | 拒絕條件 |
| --- | --- |
| 工作樹 | 有未 commit 的改動（含未追蹤的檔；git 忽略的檔不算），或有 `index.lock`／`MERGE_HEAD` |
| CLI 版本（#1740） | 主機的 `claude` 或 `codex` 不在 PATH、`--version` 失敗或 30 秒沒有回答、印出的不是 `2.1.354 (Claude Code)`／`codex-cli 0.179.0` 這種格式，而且沒有用選項指定該 CLI 的版本。訊息寫出原因與要加的選項 |
| tag | `git ls-remote origin` 沒有這個 tag |
| CI | tag 所在 commit **自己的** CI（`gh run list --commit <sha> --workflow CI`）最新一次（run id 最大的，同時建立的 run 列出順序不定）不是 success：紅、執行中或沒有都拒絕。不要求是 master 的祖先（`release/v1` 的 commit 有自己的 CI） |
| 排程 | volume 的 `locks/` 的 daily、news、watchdog、statements 鎖（[daily／news 工作的註冊與管理](platform/windows.md#dailynews-工作的註冊與管理)，與 job 同一套檔案鎖）有任一被持有（statements 是每天 09:10 的季報 job，#1643）。四把鎖由 `docker exec` 在該 project 一個執行中、掛著 volume 的容器內以 `worker.job lock --keep-stdin` 取得：scheduler 優先，沒有時用 api 或 `compose run` 的臨時容器（手動跑的 job 也在這裡被擋下）。鎖持有到新容器起來、讀回完成（`deploy.sh` 關閉 stdin 或中途結束就釋放）；job 在這段時間起跑會記 `already_running`。舊容器被 `up` 換掉時鎖隨它釋放，新 scheduler 只在下一個觸發時間才跑 job。api、scheduler 都沒在執行時沒有 job 能持有鎖，不取鎖（輸出 `"locks": "none"`） |
| 早上時段（#1618） | 台北交易日 08:10:00～08:50:00（兩端都拒絕；08:09:59、08:50:01 照常）：早上的名單與通知在這段跑（adr 08:11、night 08:15、preopen 08:20、premarket-ai／ai-list／ai-short 08:21、notify 08:45，[排程](SCHEDULING.md)），這些 job 各拿自己的鎖（adr、night、preopen、premarket_ai、ai_list、ai_short、notify），都不是上一列的 daily、news、watchdog，鎖的檢查看不到它們，部署重建 scheduler 會把跑到一半的殺掉（12/16 08:45 的通知第一輪，#1603）。訊息寫出時段與下一個可部署時間（當天 08:50:01）。時間是主機時鐘換成台北時間；週一到週五落在時段內時，才在上一列拿鎖的同一個容器以 [`morning_window.py`](../../tools/ops/morning_window.py) 讀 volume 裡 DB 的休市表（`trading_calendar_days`，判讀與 notify 相同：`worker.notify.is_trading_day`，沒標休市的平日是交易日），讀不到或 `DEPLOY_LOCK_WAIT`（預設 120）秒內沒有回答都當交易日；api、scheduler 都沒在執行時沒有 job 會被殺，不查。build 要幾分鐘，所以寫部署記錄、換任何容器之前再查一次（像 DB revision 一樣退回發佈 checkout、留下新 image；這一次讀不到時間或讀不懂檢查結果也一樣走這條，不 exit 2）。時段寫死在 `morning_window.py`，不跟排程連動；早上的 job 改時刻、移出時段時 `test_deploy_window.py` 會紅，要同步改這裡與該檔。沒有旁路選項：要部署就等 08:50:01。`DEPLOY_NOW`（含時區的 ISO 時間）只是測試時鐘（測試與 `deploy_smoke.sh` 用），有設時 stderr 印出它，正式部署不設 |
| 版本 | tag 早於 #340（tag 的 `docker-compose.yml` 沒有 `STOCK_RELEASE_TAG`）：那一版的 image 不帶 tag，部署後無法核對跑的版本。早於 #314 的 tag 也屬於這種 |
| DB revision（#456） | build 之後、換任何容器之前，新 backend image 的臨時容器（`docker run --rm --network none`，volume 以 `:ro` 唯讀掛載，[`db_revision.py`](../../tools/ops/db_revision.py) 經 stdin 傳入）以 `mode=ro` 讀 volume 裡 DB 的 `alembic_version`，與該 image 的 alembic head（`app/migration_revisions.py` 最後一個）比對，不相同就拒絕。**落後**（DB 的 revision 在 tag 的 chain 裡但較舊）：訊息寫出兩個 revision，stderr 印出開維護模式（scheduler 是 #468 以前的 image 時改為停 scheduler）、備份、換 tag 與 `init-db` 的命令，照[含 migration 的版本](../RELEASE.md#含-migration-的版本)做完再以同一個 tag 重跑。**超前**（DB 的 revision 不在 tag 的 chain 裡，例如部署回舊 tag）：照[版本回退](../RELEASE.md#版本回退)。沒有 `<project>_stock-data` volume（先查，`docker run -v` 會建出空的）、volume 裡沒有 `stock.db`、`alembic_version` 不是恰好一列也拒絕。輸出的 JSON 多 `db_revision`、`head` 兩欄。腳本不跑 `init-db`、不寫 DB。這一項拒絕時剛 build 的 image 留著（之後的 build 走快取），發佈 checkout 退回部署前的 HEAD（原本在 branch 上就回到該 branch），fetch 新建的 tag ref 刪掉 |

## deploy.sh 的步驟

全部通過後依序：fetch 該 tag（本機已有同名但指向別處的 tag 時 fetch 失敗，拒絕）→ `git checkout <tag>`（detached HEAD）並讀回 HEAD → `docker compose build`（上面的兩個 CLI 版本、`STOCK_RELEASE_TAG=<tag>`、`STOCK_GIT_HEAD=<該 commit>`，image 內的 `STOCK_IMAGE_TAG`／`STOCK_GIT_HEAD` 就是這兩個）→ 以新 image 唯讀比對 DB revision（上表最後一列）→ 再查一次早上時段 → 在新 image 的臨時容器把部署記錄寫進 volume → `docker compose up -d --no-build --force-recreate --wait`（三個容器都重建：同一個 tag 重 build 後 tag 會指到新的 image，內容沒變的 web 不強制重建就會留在舊的，下一步核對不過，#1740）→ 讀回三個服務跑的都是該 tag 的 image、新 scheduler 自己的版本核對（`watchdog_helper.py deploy-image`）是 ok → 在新 scheduler 跑 `maintenance off --only-manual`，關掉手動開的維護模式，結果補寫進部署記錄的 `maintenance`（#468）→ 釋放鎖 → 刪舊版 image（下段）→ 主機清理（[`sweep.sh`](../../tools/ops/sweep.sh)，[本機路徑「主機清理」](LOCAL.md#主機清理)）→ 在 #1 留言。macOS 主機裝了事件 monitor 的主機 runner 時（[MONITOR「主機 runner」](MONITOR.md)，#1509），它跑的是發佈 checkout 的 `tools/ops`：checkout 換 tag 後，常駐的 monitor 在下一輪之前記 `code_changed` 結束，launchd 一兩分鐘內重起成新版，部署不必另外操作；`bash tools/ops/monitor_runner.sh status` 可確認。

**舊版 image**（#941）：部署核對通過後，`<project>-backend`／`<project>-web` 只留這次部署的 tag 與上一版（回退用：部署前 scheduler 跑的 tag，沒有 scheduler 時看 api；不知道或跟這次同一個 tag 時，留其餘 tag 裡最新 build 的那個），其餘 tag 以 `repository:tag` 刪除、不加 `-f`；任何容器（含已停止的）在用的、名稱是任務的 tag（`t<issue>`、`task-<issue>`，由結案與主機清理處理）、其他 repository 與 base image 都不動。結果在輸出 JSON 的 `release_images`（`release_image_removed`／`release_image_kept`／`release_image_failed`），主機清理的 JSON 在 `sweep`；刪不掉或清理失敗只記在這兩欄，部署照樣成立（exit 0）。拒絕或失敗（exit 1、3）的部署不刪 image、不跑主機清理。

## 部署記錄

**部署記錄**在 volume 的 `/data/logs/deploy.json`（`<project>_stock-data`），每次部署覆寫，歷史在 #1 留言；寫的時候舊 scheduler 的看門狗鎖仍被持有，看門狗不會讀到一半：

```json
{"tag": "v1.1.0", "HEAD": "<完整 SHA>", "image": "stock-lab-backend:v1.1.0", "web_image": "stock-lab-web:v1.1.0", "previous_image": "<部署前 scheduler 的 image，沒有為 null>", "deployed_at": "2026-11-03T02:00:00Z", "operator": "<--operator>", "project": "stock-lab", "checkout": "<發佈 checkout>", "cli_versions": {"claude_code": {"version": "2.1.354", "source": "host"}, "codex": {"version": "0.179.0", "source": "host"}}, "maintenance": "none"}
```

`maintenance`（#468）是新容器核對通過後，`deploy.sh` 對手動維護模式做了什麼：`turned_off`（[含 migration 的版本](../RELEASE.md#含-migration-的版本)第 1 步手動開的，已關掉）、`none`（沒開）、`kept_command_held`（回補或回測持有，不動）、`failed`（關不掉；部署照樣成立，看門狗 12 小時後提醒）。這一欄在 `compose up` 之後才補寫，所以 `up` 或讀回失敗的部署記錄沒有它。

看門狗在 scheduler 容器裡以它核對自己的 `STOCK_IMAGE_TAG`／`STOCK_GIT_HEAD`；不同（容器在 `deploy.sh` 之外重建，例如 `docker compose up -d --build` 會變成 `<project>-backend:latest`；或部署在寫記錄之後失敗）就在 #1 留言。

**#1 留言**的格式（測試 `test_the_comment_on_1_names_the_tag_head_images_and_record`）：

```text
部署：tag `v1.1.0` 的 image 已以 `docker compose up -d` 啟動

- HEAD：`<完整 SHA>`
- image：`stock-lab-backend:v1.1.0`（api、scheduler）、`stock-lab-web:v1.1.0`（web）；前一版 `stock-lab-backend:v1.0.1`
- Claude Code：`2.1.354`（host）；Codex：`0.179.0`（host）（host＝跟主機；option＝部署時指定）
- compose project：`stock-lab`；發佈 checkout：`<發佈 checkout>`
- 操作者：<--operator>；時間：<deployed_at>（UTC）
- 維護模式：`<maintenance>`（turned_off＝手動開的已在部署後關掉；none＝沒開；kept_command_held＝回補或回測持有，不動；failed＝關不掉，看門狗 12 小時後提醒）

（`tools/ops/deploy.sh` 自動留言；部署記錄在 volume 的 `/data/logs/deploy.json`，看門狗以它核對 scheduler 跑的 image。）
```

沒有執行中的 scheduler 時「前一版」寫「無（scheduler 沒有在執行）」。

## deploy.sh 的 exit 碼

| exit | 意義與處置 |
| --- | --- |
| 0 | 已部署並留言 |
| 1 | 拒絕，容器、volume 與發佈 checkout 都沒變（DB revision 或 build 後的早上時段拒絕時多了新 build 的 image）；依訊息處理後再跑 |
| 3 | checkout 已開始後某一步失敗。寫記錄之前（checkout、build）：容器仍跑前一版，記錄也是前一版的；寫記錄之後（`up`、讀回）：看門狗會回報 scheduler 的 image 與記錄不符。修好原因後以同一個 tag 再跑 |
| 4 | 已部署、記錄已寫，只有 #1 留言失敗：手動補留言 |
| 2、64 | 環境或參數錯誤，沒有動作：找不到 docker、Docker Desktop（macOS 是 OrbStack）沒開；拿鎖的容器 120 秒內沒有回應；拿鎖的容器是 #340 之前的 image，它的 `worker.job` 不認得 `--keep-stdin`：先 `docker compose -p <project> stop` 停掉舊容器再部署（#342 切換時若已有舊的 scheduler 或 api 在跑也一樣）；`DEPLOY_NOW` 不是含時區的 ISO 時間（64）；`--claude-code-version`、`--codex-version` 不是完整版本號（64） |
