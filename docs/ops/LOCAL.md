<!-- owns: 本機路徑、取正式 DB 唯讀副本的標準命令、session 起始 context 的專案設定、磁碟占用 -->
# 本機路徑

CLI、主機登入與容器排程可選 Claude 或 Codex，見[代理切換](AGENT_PROVIDERS.md)。下文的 Claude 指令、模型與 token 僅適用 Claude。

主機上的路徑只寫在本文；其他文件與 skill 以名稱（例如「正式資料目錄」「發佈 checkout」）引用這裡。路徑一律寫成相對於家目錄（`~`，Git Bash 與 macOS 都一樣展開）或相對於 checkout，不綁某一台機器；兩種主機（Windows＋Git Bash、macOS Intel，[macOS 主機](platform/macos.md)）做法不同的才分欄。正式環境在哪一台主機見 [macOS 主機](platform/macos.md#正式環境所在主機)。

## 正式位置（使用者決定）

使用者 2026-10-17 決定（[#1](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6235674933)），用途見[排程](SCHEDULING.md)與 [daily／news 工作的註冊與管理](platform/windows.md#dailynews-工作的註冊與管理)。Docker 切換（#342）後，正式資料在 volume 裡，不在主機路徑：

| 名稱 | 路徑 |
| --- | --- |
| 正式資料目錄 | Docker volume `stock-lab_stock-data`（compose project `stock-lab`；容器內 `/data/`：`stock.db`、`raw/`、`logs/`、`locks/`）。主機沒有對應的檔案路徑，讀寫都經容器 |
| 正式 DB | 上述 volume 的 `/data/stock.db`（寫入中另有 `-wal`、`-shm`）。不在主機開檔；要驗收、比對或備份，照[取正式 DB 的唯讀副本](#取正式-db-的唯讀副本) |
| 主機的 `stock-lab-data/`（Docker 切換前的資料目錄） | `~/stock-lab-data/`：Windows 主機上的舊 `stock.db` 與 `raw/` 已於 2026-11-05 刪除（使用者決定，[#459](https://github.com/YiCheng0608/stock-lab/issues/459#issuecomment-6635662254)），現在只剩統籌的協作目錄 `logs/` 與切換前 job 留下的空鎖檔 `locks/`。這裡沒有任何 DB，不要放備份或副本 |
| 統籌的資料目錄的 `logs/`（正式 scheduler 的 `STOCK_COORDINATION_DIR`，[統籌事件 monitor](MONITOR.md)） | `~/stock-lab-data/logs`（腳本怎麼找見[流程工具設定](WORKFLOW_CONFIG.md)的 `data_dir_name`） |
| 發佈 checkout | `~/stock-lab-release/`（`deploy.sh` 的預設：`STOCK_RELEASE_DIR`，再來是這裡；流程工具的找法見[流程工具設定](WORKFLOW_CONFIG.md)的 `release_dir_name`） |
| 發佈 checkout 的 venv | `~/stock-lab-release/.venv`（Windows 套件在 `.venv/Lib/site-packages`，macOS 在 `.venv/lib/python3.12/site-packages`）；正式排程不用它 |
| 正式 DB 的手動備份（使用者 2026-11-05 決定，[#459](https://github.com/YiCheng0608/stock-lab/issues/459#issuecomment-6635662254)；含 migration 的部署前備份與它只留最新一份的規則見 [RELEASE](../RELEASE.md#含-migration-的版本)，[#1 6635665869](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6635665869)） | `~/stock-lab-backups/<用途>-<YYYYMMDD>/stock.db`，例如 `pre-v1.2.0-20261104`（含 migration 的部署前備份固定用 `pre-<tag>-<YYYYMMDD>`，壓縮存成 `stock.db.zst` 與 `stock.db.sha256`，見 RELEASE 的「部署前備份壓縮存放」）。一律放在這裡，不放進 `stock-lab-data/`；取法同下節，`D` 換成備份目錄 |

## 取正式 DB 的唯讀副本

正式 DB 只在 volume 裡。驗收、驗證與備份都從 volume 取副本，不讀主機路徑：#452 曾照舊路徑取到 Docker 切換前的檔案，`ai` 欄位全是 null，之後才發現。在 bash（Windows 是 Git Bash）、任務 worktree 根目錄執行：

```bash
# 換值：D＝副本目錄。驗收與驗證放「工具」表的 worktree 外暫存目錄底下（例如 ~/t<issue>/db）；備份放「正式位置」表的備份目錄
D="$(cd ~ && { pwd -W 2>/dev/null || pwd; })/t<issue>/db"; mkdir -p "$D"   # Git Bash 的 pwd -W 給 C:/… 寫法，docker -v 才認得；macOS 用 pwd
IMG="$(docker inspect -f '{{.Config.Image}}' stock-lab-api-1)"   # 正在跑的 image，例如 stock-lab-backend:v1.2.0；不寫死版本
bash tools/ops/disk_guard.sh need --copy-of /data/stock.db --to host && \
MSYS_NO_PATHCONV=1 docker run --rm --network none \
  -v stock-lab_stock-data:/data:ro -v "$D":/out \
  -v "$(git rev-parse --show-toplevel)/tools/ops/copy_db.py":/t/copy_db.py:ro \
  "$IMG" python /t/copy_db.py --src /data/stock.db --dest /out
```

- **為什麼這樣寫**：volume 以 `:ro` 掛、容器沒有網路，正式資料寫不到；`copy_db.py` 以 `mode=ro` 連線經 SQLite backup API 複製一份一致的快照，含 WAL（[CLI](CLI.md#測試與驗證)），所以 scheduler 與 api 照常執行，不必停。用跑著的 image（`docker inspect` 取 tag）是因為它的 SQLite 與寫入端同版本；`copy_db.py` 從 worktree 掛進去，不依賴 image 裡的版本。`MSYS_NO_PATHCONV=1` 只加在 `docker run` 這一行，不要 export：Git Bash 否則會把 `/data`、`/t` 改寫成 Windows 路徑，而 export 後容器外的 Windows Python 會把 `/c/Users` 讀成 `C:\c\Users`。
- **沒有連線開著時**（[#486](https://github.com/YiCheng0608/stock-lab/issues/486)）：scheduler 停了、api 也沒有開著的連線時，volume 裡只有 `stock.db`，沒有 `-wal`／`-shm`。這時唯讀掛載建不出 `-shm`，`mode=ro` 開不了，`copy_db.py` 改用 `immutable=1` 開主檔（主檔就是完整的 DB），輸出的 `source_open` 是 `immutable`（平常是 `ro`）。判斷條件與部署前的 [`db_revision.py`](../../tools/ops/db_revision.py)、[讀研究 DB 的入口](RESEARCH_DB.md#讀研究-db-的入口)是同一段程式。有 `-wal` 卻沒有 `-shm`、或有 hot `-journal` 時不讀，exit 1，訊息寫出是哪個檔：先讓 api 開一次 DB（打任一個 API），再重跑。immutable 不加鎖，所以複製完時旁邊多了 `-wal`、`-shm` 或 `-journal`，或主檔的修改時間、大小變了（有程式在途中開過 DB），副本會被刪掉並 exit 1，重跑即可。不要為此把 `:ro` 拿掉。
- **輸出**：一列 JSON，副本是 `$D/stock.db`（輸出裡的 `/out/stock.db` 是容器內路徑）。副本改名前要通過 `PRAGMA quick_check`，輸出的 `quick_check` 一定是 `ok`；不是 `ok`、備份失敗、來源中途不見都 exit 1，`$D` 不留 `stock.db.partial`。`source` 必須是 `/data/stock.db`；`alembic_version` 與 `source_latest_trading_date` 是驗收要貼的。`source_latest_trading_date` 要是最近一個交易日（當天的資料要等台北 18:30 之後的 daily 收完才有），落後就不是這個 volume 的現況，停下來查，不要拿去驗收。`$D/stock.db` 已存在時加 `--force`。
- **大小與時間**：2026-11-05 副本約 3.0 GB；加上 quick_check 共 463 秒（不含 quick_check 約 200～230 秒，來源另有約 4 GB 的 WAL）；磁碟要有來源（含 `-wal`）加 2 GB：命令第一行的 `disk_guard.sh need` 先量，不夠先清，仍不夠就不複製（[動工前先看空間](#磁碟不足自動清理)，#1760）。副本放 Docker volume 時拿掉 `--to host`，而且這一行要在建 volume 之前。
- **取了以後**：副本是獨立的檔案，後續工具照各自文件對它跑（[CLI](CLI.md#測試與驗證)、[verify-stock-lab 真資料模式](../../.claude/skills/verify-stock-lab/SKILL.md#真資料模式)、[DB 深度審查](WORKFLOW_REFERENCE.md#gate-收尾)）；不要把 `-v stock-lab_stock-data` 的 `:ro` 拿掉。

### 讀 raw 的工具

主機的 `raw/` 已刪（上表）。`raw_payloads.payload_path` 存的是 capture 當時的路徑：切換前是舊 Windows 路徑（`C:\Users\YiCheng\stock-lab-data\raw\...`），切換後是容器路徑（`/data/raw/...`）。讀 raw 的工具（`tools/audit/audit.py`、`tools/ops/data_check.py`，凡經 [`app.raw_paths.payload_file`](../../backend/app/raw_paths.py)／`read_raw_bytes` 的）在主機直接跑時，這兩種路徑都不存在，讀不到 raw（audit 把用到 raw 的項目記成無法判定）。raw 檔多半是壓縮的 `<sha256>.json.gz`（`payload_path` 仍記 `.json`，[#1439](https://github.com/YiCheng0608/stock-lab/issues/1439)），要看內容用 `zcat`，或照 `read_raw_bytes` 先找 `.json` 再找 `.json.gz`。擇一：

- **在容器內跑，volume 唯讀掛在 `/data`**：新舊兩種路徑都找得到（舊路徑換成 `STOCK_RAW_DIR` 底下的同一相對路徑，image 預設 `/data/raw`）。副本掛在 `/db`，程式是目前的工作樹（`python -B` 不寫 `__pycache__`）：

  ```bash
  # 換值：D＝上節的副本目錄；OUT＝輸出目錄（不能在 /data 底下）；IMG 同上節；GIT_RO 見工作手冊「本機檢查」（讓 summary 的「工具」欄記到 commit，否則是 None）
  MSYS_NO_PATHCONV=1 docker run --rm --network none \
    -v stock-lab_stock-data:/data:ro -v "$D":/db:ro -v "$OUT":/out \
    -v "$(git rev-parse --show-toplevel)":/app:ro "${GIT_RO[@]}" \
    "$IMG" python -B tools/audit/audit.py --db /db/stock.db --out /out
  ```

  容器內 `audit.py`（與研究工具，共用 `backtest_research.free_memory_gb`）以 `/proc/meminfo` 的 `MemAvailable` 量可用記憶體，可回收的 page cache 算在可用裡；讀不到這一行才退回 `SC_AVPHYS_PAGES`（等於 `MemFree`）。[#752](https://github.com/YiCheng0608/stock-lab/issues/752) 之前用的是 `MemFree`，剛讀過大檔就會報 `free memory 0.08 GB is under 5.0 GB` 而 exit 2（2026-11-05 取完副本後實測，當時 `MemAvailable` 約 6 GB），所以不必再為這個把 `--min-free-gb` 調低。
- **把 `STOCK_RAW_DIR` 指到一份 raw**（`audit.py` 用 `--raw-dir`）：只有舊 Windows 路徑會換成這個目錄底下的同一相對路徑；切換後的 `/data/raw/...` 不換，在容器外仍讀不到。raw 約 2.2 GB（2026-11-05），副本放 worktree 外暫存目錄，不放 `stock-lab-data/`。

**壞掉的 raw 檔**：[`tools/audit/raw_files.py`](../../tools/audit/raw_files.py)（[#772](https://github.com/YiCheng0608/stock-lab/issues/772)）列出 `raw_payloads` 引用、但檔案不存在、0 bytes、讀不到或 SHA-256 不符（`--quick` 只查前兩種）的列（`.json.gz` 解壓後算 SHA-256，解不開的是讀不到）：raw id、路徑、endpoint、`collected_at`，以及每個外鍵指向 `raw_payloads.id` 的欄位各有幾列引用。只讀，路徑規則同上；台北 21:15～23:30 拒絕（exit 2；daily 成功後[提早放行](COORDINATOR_REFERENCE.md#daily-時段的放行)），有壞檔 exit 1。正式 DB 用副本，raw 可直接唯讀掛正式 volume：`docker run --rm --network none -v stock-lab_stock-data:/data:ro -v <副本 volume>:/copy:ro "$IMG" python -B tools/audit/raw_files.py --db /copy/stock.db`。2026-11-15 實測：正式副本 11,961 列 21 秒、沒有壞檔；研究 DB（`stock-lab-research:/data:ro`）30,757 列 107 秒。研究 DB 從正式 DB 帶過來的列，檔案只在正式 volume，不加選項時在研究 volume 上會列成不存在（[#772 回報](https://github.com/YiCheng0608/stock-lab/issues/772#issuecomment-6892968517)）；加 `--fallback-raw-dir <另一份 raw>` 時，不存在的檔改到那裡的同一相對路徑找，完整的只計入 `whole_in_fallback`（[RESEARCH_DB](RESEARCH_DB.md#建研究-db)）。

## 工具

| 名稱 | Windows（Git Bash） | macOS Intel |
| --- | --- | --- |
| 容器外的 Python（3.12 以上；`tools/ops` 的 `find_python` 依序找 `STOCK_PYTHON`、checkout 的 `.venv`、`python3.12`、`python3`、`python`，不到 3.12 的跳過） | `~/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe`（PATH 上的 python 是 Store stub） | MacPorts 的 `python3.12`（`/opt/local/bin`）；系統的 `/usr/bin/python3` 是 3.9，不能用 |
| bash（4.1 以上，`coordinator_lib.sh` 檢查） | Git Bash 內建 | MacPorts 的 `bash`；`/opt/local/bin` 要排在 PATH 的 `/bin` 前面 |
| `timeout` | Git Bash 內建 | MacPorts `coreutils` 的 `gtimeout`（`coordinator_lib.sh` 自動改用它） |
| Orca CLI | `orca`（PATH），沒有時 `%LOCALAPPDATA%/Programs/orca/resources/bin/orca.exe` | `orca`（PATH），沒有時 `/Applications/Orca.app/Contents/Resources/bin/orca` |
| codebase-memory 同引擎 CLI（`close_task.sh`／`dispatch.sh` 預設用它，`STOCK_CBM_CLI` 可覆寫；[程式索引](../WORKFLOW.md#程式索引)） | `~/.local/bin/codebase-memory-mcp.cmd` | `~/.local/bin/codebase-memory-mcp` |
| master 索引的 project（`STOCK_CBM_PROJECT` 可覆寫） | 由管理 checkout 的路徑推得：去掉 `:`、`/` 換成 `-`，例如 `C:/Users/<使用者>/Desktop/taiwan-stock-research` → `C-Users-<使用者>-Desktop-taiwan-stock-research` | 同左，例如 `/Users/<使用者>/stock-lab` → `Users-<使用者>-stock-lab` |
| worktree 外暫存目錄（Issue 關閉且沒有 worktree 後由[主機清理](#主機清理)刪） | `~/t<issue>` | `~/t<issue>` |
| Claude Code 的 scratchpad（`close_task.sh` 結案時清該任務的；[主機清理](#主機清理)清 7 天沒動的） | `$TEMP/claude/<專案>/<session id>` | `/private/tmp/claude-<uid>/<專案>/<session id>` |

## 主機清理

[`tools/ops/sweep.sh`](../../tools/ops/sweep.sh)（#941）清任務與 session 留在主機、沒有別人會刪的東西：`close_task.sh` 結案後（加 `--no-prune`，結案自己已 prune）與 `deploy.sh` 部署成功後自動跑，也能在 master 管理 checkout 單獨跑 `bash tools/ops/sweep.sh`。輸出一行 JSON，每一項是一個 step；失敗只記 step，exit 0。

| 清什麼 | 條件 |
| --- | --- |
| `~/t<n>`（名稱就是 `t` 加數字） | Issue（或 PR）`n` 讀回已關、沒有分支是 `task/<n>-*` 或目錄名是 `task-<n>-*` 的 worktree（#1799），且沒有未兌現的[統籌承諾](../COORDINATOR.md#無人值守運作)保留它（承諾的 Issue 是 `n`，或內文、連結寫到 `t<n>`／`task-<n>`），而且[查得出是本專案的](#別的專案用同一個單號)（任務檔連到本 repo 的 `n`）；經 `guard_dir`／`remove_tree`，裡面有 `.git`、是資料目錄或路徑經過連結就拒絕 |
| 名稱是 `t<n>`／`task-<n>` 的 Docker 資源（agent 以 compose 建的資源只能是這種名稱或 smoke、正式 project，hook 擋其他名稱，[GUARDRAILS](../GUARDRAILS.md)，#976） | 同上；規則同結案的 `docker_cleanup`（已停止的容器、image 以 `repository:tag`、volume、network；有在跑的就全部留著）。前綴 `t`、`task-` 是 `workflow.json` 的 `task_prefixes`，規則只寫在 `coordinator_lib.sh` 的 `task_name_re`（[Docker 清理](WORKFLOW_CONFIG.md#docker-清理)，#1503） |
| Claude Code 的 scratchpad（上表的位置） | 7 天內沒有任何檔案或目錄變動；本 session 的不刪，沒有 `CLAUDE_CODE_SESSION_ID`（不在 Claude Code 裡跑）就整段不刪。掃的是根目錄下所有專案，這台其他專案的 scratchpad 也照同一條件清；開著但 7 天沒動的 session 也會被清 |
| `$TEMP/trivy-*`（Windows 的 docker scout 留下的） | 1 天內沒有變動 |
| `<資料目錄>/evidence/<n>/`：不刪，打包成 `evidence/<n>.tar.zst`（`zstd -3`，[`evidence_pack.py`](../../tools/ops/evidence_pack.py)，#1440） | 同第一列（Issue 已關、沒有 worktree、沒有未兌現承諾；承諾內文寫到 `evidence/<n>` 也算），且目錄裡沒有 `.keep`、30 天沒有變動、Issue 關閉超過 30 天；名稱要是不以 0 開頭的數字。打包後解壓到暫存、逐檔比對 sha256 與連結相同才刪原目錄；zstd 失敗、比對不符、被 SIGTERM／SIGHUP 結束或已有 `<n>.tar.zst` 時原目錄留著，step 寫單號（`evidence_failed:<n>:<原因>`、`evidence_kept:<n>:<原因>`）。失敗時另寫 `evidence/.<n>.pack_failed`，之後目錄裡有比它新的檔才再試（`evidence_kept:<n>:failed_before`）；被 SIGKILL 留下的暫存（`evidence/.<n>.*.tar.zst.partial`、`$TMPDIR/evidence-<n>-*`）一天後由下一次清理刪掉。主機要有 `zstd`（macOS：MacPorts） |
| 懸空 image、build cache | 除了正式 project（`STOCK_COMPOSE_PROJECT`，沒有時 `workflow.json` 的 `compose_project`：`stock-lab`）以外沒有容器在跑，且沒有其他 Docker 任務進行（結案的 prune 同一條件）。build cache 是 `docker builder prune -f --all --filter until=168h`：一週沒用到的都清，包括現有 image 引用的（#1440） |

**讀打包後的 evidence**：解到暫存目錄，原檔不動：

```bash
mkdir -p /tmp/ev && zstd -dc ~/stock-lab-data/evidence/<n>.tar.zst | tar -xf - -C /tmp/ev   # 得到 /tmp/ev/<n>/
```

**長期當輸入用的 evidence**：在 `evidence/<n>/` 放一個 `.keep`（空檔即可）就永遠不打包，記 `evidence_kept:<n>:keep`；不靠承諾。現有的是 `evidence/1100/`（`filings fetch` 的頁）與 `evidence/1175/`（`accept-names.json`），見 [RESEARCH_DB](RESEARCH_DB.md)。

**打包的範圍與時間**：封存只有檔案內容、目錄結構與連結；xattr、ACL 不進封存（macOS 的 tar 設 `COPYFILE_DISABLE=1`），解開後的檔沒有這些。2026-12-10 在這台主機實測約 570 MB 用 21 秒（打包、解開比對、刪除），所以第一次在正式主機跑、把約 1.8 GiB 一次打包時，那次 `close_task.sh` 的 sweep 約多 1～3 分鐘；之後每次只處理新滿 30 天的單。

**build cache 的取捨**：選 `--filter until=168h` 而不是 `--keep-storage`：要的是「一週沒用到就清」，`--keep-storage` 只看總量，留下的是哪些 cache 不看時間。代價是一週沒 build 的 image 下次 build 要重下套件（apt、pip、pnpm），要網路、多幾分鐘；常 build 的層一週內有用到，不受影響。

Issue 狀態、worktree 清單（git 沒有輸出或沒列出本 checkout 也算）或承諾檔讀不到時，該項一律留著。`compose_project` 或 `task_prefixes` 缺了或不對時不刪任何 Docker 資源、不 prune（`docker_skipped:config:<原因>`），沒有可用的前綴時目錄與 evidence 也全部留著（[Docker 清理](WORKFLOW_CONFIG.md#docker-清理)）。發佈 checkout（`release_dir_name`）看不到任務的 worktree，所以從那裡執行會拒絕。不碰的東西與完整規則見 [GUARDRAILS](../GUARDRAILS.md) 的「主機清理」列。

### 別的專案用同一個單號

這台的別的專案也用 `task/<n>-*` worktree、`~/t<n>` 與 `t<n>`／`task-<n>` 的 Docker 資源，而清理只查得到本專案的 Issue。所以只憑單號認的東西，要**有本專案的證據、而且沒有別的專案的跡象**才刪，查不出是誰的就保留（#1948、#1973：2026-12-29 清理刪了別的專案母單的 `~/t5`，它沒有 worktree，也沒有任務檔）。判斷只寫在 `coordinator_lib.sh` 的 `not_ours`，`sweep.sh`、`close_task.sh` 與 `disk_guard.sh` 共用，由上往下第一個成立的算：

| 情況 | 結果（step 裡的原因） |
| --- | --- |
| `orca worktree list` 讀不到、沒列完、15 秒內沒回答或沒有本專案的 worktree | 保留 `other_projects_unreadable` |
| 別的 repo 有目錄名是 `task-<n>`、`task-<n>-*` 或 branch 是 `task/<n>`、`task/<n>-*` 的 worktree（沒有 repo 資訊的列，路徑在 `git worktree list` 裡才算本專案的） | 保留 `other_project:<worktree 路徑>` |
| `~/t<n>/task/*.md`（任務檔）讀不到 | 保留 `task_file_unreadable` |
| 任務檔連到別的 repo 的 Issue 或 PR `n` | 保留 `other_project:<owner/repo>`；同時也連到本 repo 的是 `both_projects:<owner/repo>` |
| 任務檔只連到本 repo 的 Issue 或 PR `n` | 本專案的，可以刪 |
| 只限 Docker 資源：本 repo 有 `n` 的 worktree（結案當下，或 `disk_guard` 清還開著的任務的 image） | 本專案的，可以刪 |
| 有任務檔，但沒有連到 `n` 的完整網址（`github.com/<owner>/<repo>/issues/<n>` 或 `/pull/<n>`） | 保留 `no_task_link` |
| 沒有 `task/` 或裡面沒有 `.md` | 保留 `no_task_file` |

`close_task.sh <n>` 遇到要保留時照常結案，該單的 Docker 資源留著（step `docker_kept:…`）。`--extra-dir` 指定的 `~/t<n>`（自己那張單）不需要證據，只有別的專案用到 `n` 才留；別張單的 `~/t<m>` 照上表判斷，路徑含 `.` 或 `..` 的一律留著（`path_not_plain`，改給實際路徑；step `extra_kept:…`）。留下來的要人看過再手動刪。

- **刪之前記下內容**：`sweep.sh` 刪 `~/t<n>` 前，把第一層的檔名與大小（目錄含底下全部）記成 step `sweep_contents:dir:<路徑>:<JSON>`，列不出來就不刪；`close_task.sh` 的 `--extra-dir` 記成 `extra_contents:<路徑>:<JSON>`。
- **只看不刪**：`bash tools/ops/sweep.sh --dry-run` 只判斷 `~/t<n>` 與任務的 Docker 資源（`sweep_would_remove:…`、`docker_would_remove:…`、`sweep_kept:…`），不刪也不寫任何東西；`disk_guard.sh run --dry-run` 同樣只列。
- **已知限制**：`~/t<n>` 與 worktree 都不在了、只剩 Docker 資源時查不出是誰的，一律保留，每次清理都會列出來（`no_task_file`）；結案前先跑 `docker compose … down`（[本機檢查](../WORKFLOW.md#本機檢查)）就不會留下。獨立 review 用的 `t<pr>-review` 這類 Docker 資源，單號是 PR 的，通常沒有任務檔也沒有 worktree，同樣會一直保留：review 做完就自己 `down --volumes --rmi all`。任務檔只寫短寫（`<owner>/<repo>#<n>`）時不算連結，也不算別的專案的跡象。不是 Orca 開的 worktree 可能不在 Orca 的清單裡。

### 磁碟不足自動清理

[`tools/ops/disk_guard.py`](../../tools/ops/disk_guard.py)（#1760，入口 [`disk_guard.sh`](../../tools/ops/disk_guard.sh)）看兩個可用空間：主機的（資料目錄的 `df`）與 Docker VM 的（在正式的 scheduler 容器裡跑 `df`，它停著時改用 api，不另起容器）。兩者要分開看：OrbStack 在 VM 裡清出的空間不會馬上還給 Mac。單位是 GB（10^9 位元組）；門檻、每日時間與避開的時段在 `workflow.json` 的 `disk_guard`（[流程工具設定](WORKFLOW_CONFIG.md#鍵)）。

**什麼時候清**：常駐的主機 monitor 每 10 分鐘看一次，任一個數字低於門檻就清；另外每天 04:30 後固定清一次。台北 08:15～08:50、20:20～20:50（Orca 的每日暫存檔排查）、21:15～23:30 與各段前 15 分鐘不清（單一步驟最久 15 分鐘，不會跨進去）。清過之後至少隔 3 小時才會再自動清。同時觸發只跑一次（`logs/disk-guard.lock`）。容器裡的備援 monitor（`--once`）不清。

**清什麼**（任務還開著也清，都不強制刪；`builder prune` 的 `-f` 只是不跳詢問）：

| 清什麼 | 條件 |
| --- | --- |
| `research-*` 容器 | 已停止超過 24 小時 |
| 任務的 image（`t<n>`、`task-<n>`，規則同上表） | 沒有任何容器（含已停止的）在用，建立與打 tag 都超過 24 小時，而且[查得出是本專案的](#別的專案用同一個單號)（否則記 `kept:image:<ref>:<原因>`，原因同該節但不含路徑；Orca 清單讀不到時任務 image 全部保留，記 `other_projects_unreadable`，其他三列照清） |
| 匿名 volume（使用者同意自動刪，#1790，[決定](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7973033899)；`disk_guard` 的 `anonymous_volumes` 是 `"delete"`，改成其他值或拿掉這個鍵就只列不刪） | 有 `com.docker.volume.anonymous` 標籤、名稱是 64 位十六進位、沒有任何容器（含已停止的）引用、建立超過 24 小時 |
| build cache | 沒有 build 在跑（`docker buildx history ls`）。平常只清 24 小時沒用到的；低於派工下限、或派工與副本的空間真的不夠時才全清（之後的 build 要從頭來） |

有名字的 volume 一律不刪：研究 volume 沒有容器掛載時，看起來也像沒人用。同一次清理刪掉 `research-*` 容器後，只有它在用的匿名 volume 若也建立超過 24 小時就一起刪，所以研究輸出要放有名字的 volume 或掛主機目錄。清單或時間讀不到的，由它決定的東西都留著。`compose_project`、`task_prefixes` 不能用時什麼都不刪。

**只列不刪**：放超過 12 小時的 DB 副本 volume（`task-<n>_db`），與其他超過 1 GB 的 volume、image、容器、build cache，記在報告的 `listed`；有單號的由 `patrol.sh` 印出來。`anonymous_volumes` 不是 `"delete"` 時，上表的匿名 volume 也列在這裡（`patrol.sh` 合計成一項）。

**結果在哪**：最近一次的報告是 `<資料目錄>/logs/disk-guard.json`（清理前後的可用空間、每一項的結果、`listed`、前 5 大占用 `largest`），`monitor.log` 記一列 `disk_guard`。清完仍低於門檻時，monitor 發 `disk_low` 事件喚醒統籌，附前 5 大占用；一直不足時 12 小時才再發一則。`patrol.sh` 每次印一行「磁碟：…」，低於門檻或讀不到都寫明。

手動跑（主機、任一 checkout）：

```bash
bash tools/ops/disk_guard.sh run --dry-run   # 只列出會刪什麼，不刪、不寫檔
bash tools/ops/disk_guard.sh run             # 現在清；避開的時段或另一次正在跑時 exit 3
```

**動工前先看空間**：不夠就先清，清完仍不夠就以 1 結束，印出還差多少與最大的占用，由統籌排隊。

- **派工**：`dispatch.sh` 在 fetch 與建 worktree 之前跑 `disk_guard.sh need`。低於開始清的門檻（15／12 GB）先清，3 小時內清過就不重複；清完仍低於派工下限（`dispatch_host_min_gb`、`dispatch_docker_min_gb`，各 8 GB）才不派。檢查本身失敗也照派並寫明。量不到的那個數字不擋派工，只在 stderr 寫「讀不到」：量不到不代表不夠，而且派工本身幾乎不占空間。
- **DB 副本**：先跑 `disk_guard.sh need --copy-of /data/stock.db`，要的空間是來源加 `-wal` 再加 2 GB。副本放 Docker volume 用預設，放主機目錄加 `--to host`。大小或空間量不到就不做。要接在 `docker run` 前面（`&&`）：`docker run -v <名稱>:…` 會先建好 volume，之後才輪到 `copy_db.py`。`copy_db.py` 自己在寫任何檔之前也會再量一次目的地，不夠或量不到就 exit 1、什麼都不留；直接在主機跑時它會先清，單獨掛進容器時沒有 docker 可用，清理靠前面那一步。

### Claude Code 的 session 紀錄（`~/.claude/projects`）

`sweep.sh` 不清這裡；要清時手動照下面做（[#1434](https://github.com/YiCheng0608/stock-lab/issues/1434) 決定 [7573806180](https://github.com/YiCheng0608/stock-lab/issues/1434#issuecomment-7573806180)）。每個專案目錄（`<專案>`，由 session 開啟的目錄推得）底下有 session 紀錄 `<session id>.jsonl`，與同名目錄裡的 `subagents/`、`tool-results/`。2026-12-10 全部約 1.0 GB，管理 checkout 那個專案（統籌的 session）占一半（[#1434 AC-4 第 7 項](https://github.com/YiCheng0608/stock-lab/issues/1434#issuecomment-7573691691)）。

**不能清的**：

- 任何 `<專案>/memory/`：專案記憶（[COORDINATOR「記憶」](../COORDINATOR.md#記憶)），刪了救不回來。
- 統籌目前的 session 與它換手前那一個：resume 要用。session id 在心跳檔（[COORDINATOR](../COORDINATOR.md) 的 `<資料目錄>/logs/coordinator-heartbeat.json` 的 `session_id`）。
- 進行中工程師的專案目錄：`orca worktree list` 裡還在的 worktree，路徑換成目錄名（`/` 換成 `-`）就是它的 `<專案>`。

**安全的清法**：只認 `<專案>/<檔>.jsonl`（深度 2）與 `<專案>/<session id>/subagents`、`tool-results`（深度 3）；`memory/` 裡的檔在深度 3、而且名稱不是這兩個，兩條都碰不到。先 dry-run：

```bash
cd ~/.claude/projects || exit 1
find . -mindepth 2 -maxdepth 2 -type f -name '*.jsonl' -mtime +14 -print
find . -mindepth 3 -maxdepth 3 -type d \( -name subagents -o -name tool-results \) -mtime +14 -print
```

核對清單裡沒有上面「不能清的」，才逐一刪列出的檔與目錄。2026-12-10 實跑兩條都是 0 筆（當天早上已清過 7 天以上的）。

**2026-12-10 誤刪記憶的原因**：當時跑的是 `find ~/.claude/projects -type f -mtime +7 -delete`，沒有限深度、也沒有限檔名，掃進了 `<專案>/memory/`，刪了 33 則記憶（#1 [7572480964](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7572480964)）。不要用不限深度、不限名稱的 `find … -delete`。

## 磁碟占用

這台 macOS 主機 113 GB，2026-12-10 可用約 5～8 GiB；部署前備份就地壓縮後（11:34）約 9.6 GiB。各塊大小、量測命令與輸出在 [#1434](https://github.com/YiCheng0608/stock-lab/issues/1434)（AC-1 [7572992622](https://github.com/YiCheng0608/stock-lab/issues/1434#issuecomment-7572992622)、AC-2 [7573009184](https://github.com/YiCheng0608/stock-lab/issues/1434#issuecomment-7573009184)、AC-3 [7573017013](https://github.com/YiCheng0608/stock-lab/issues/1434#issuecomment-7573017013)、AC-4 [7573691691](https://github.com/YiCheng0608/stock-lab/issues/1434#issuecomment-7573691691)），這裡只留摘要與決定（[7573806180](https://github.com/YiCheng0608/stock-lab/issues/1434#issuecomment-7573806180)）。

| 塊 | 2026-12-10 | 月增 |
| --- | --- | --- |
| OrbStack VM（btrfs，上限 64G） | VM 內已用 57G、可用 7.8G；主機上的磁碟檔 agent 量不到（macOS 權限），推算約 68 GB | 約 2.65 GB（正式 DB 約 2 GB、正式 raw 約 0.65 GB） |
| 研究 volume | 45.7 GB：DB 27.4 GB（索引 9.7 GB）、raw 18.4 GB。2026-12-23 是 30.6 GB：DB 17.1 GB（其中可重用的空頁 0.35 GB）、raw 9.9 GB、`us_patents` 3.5 GB | 隨回補 |
| 正式 volume | 9.4 GB：DB 5.45 GB、raw 3.6 GB、日誌 0.33 GB。2026-12-23 是 6.9 GB：DB 6.10 GB（其中可重用的空頁 0.49 GB）、raw 0.77 GB、日誌 0.06 GB | 見上 |
| image＋build cache | 約 2.7 GB＋2.46 GB | |
| 部署前備份 | 一份，已壓縮（0.64 GiB；原 5.0 GiB，2026-12-10 就地壓縮，[#1434 7574073933](https://github.com/YiCheng0608/stock-lab/issues/1434#issuecomment-7574073933)） | |
| `stock-lab-data/evidence` | 1.8 GiB | 結案時累積 |

VM 內刪掉的空間會還給 macOS，所以 VM 內省下的主機也拿得回來：2026-12-20 01:43 在 VM 內刪掉 `task-1662_stock-data`（5.5 GB）與兩單的容器、image，主機可用 1 分鐘內從 9.13 GiB 變成 15.30 GiB，VM 可用從 7.7G 變成 14.7G（#1 [7871767701](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7871767701)）。

**要做的**（順序照決定）：

| 做法 | 省多少 | 單 |
| --- | --- | --- |
| 部署前備份壓縮存放 | 主機約 4.4 GiB | 已寫進 [RELEASE](../RELEASE.md#含-migration-的版本)（第 2a 步、版本回退） |
| `~/.claude/projects` 的安全清法 | 約 0.3 GB／週 | 上一節 |
| raw 改壓縮存放（`.json.gz`；讀取端與寫入同一版，舊檔以 [`raw_compress.py`](../../tools/ops/raw_compress.py) 轉換） | VM 研究約 10.9 GB、正式約 2.9 GB；正式 raw 月增約 0.65 → 0.12 GB | [#1439](https://github.com/YiCheng0608/stock-lab/issues/1439)：程式已合併；研究 volume 實轉見 [RESEARCH_DB](RESEARCH_DB.md#壓縮舊-raw1439)，正式 volume 部署後由統籌轉 |
| 清理小項：build cache 加 `until=168h`、job 日誌 7 天後 gzip | VM 約 2.4 GB（一次）＋約 0.35 GB（穩態） | [#1440](https://github.com/YiCheng0608/stock-lab/issues/1440)（已做，待部署讀回） |
| `evidence/` 已關單打包 `tar.zst` | 主機約 1.5 GB | 使用者同意（#1 [7574022768](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7574022768)），[#1440](https://github.com/YiCheng0608/stock-lab/issues/1440) 已做（[主機清理](#主機清理)），待讀回 |
| 研究 DB 瘦身：刪 53 個重複索引（migration `0071`，正式 DB 也刪）、`data_quality` 的 `instrument` 列只記狀態變化（正式 DB 月增也變小）、研究 DB 刪舊列與衍生表的列，再 `VACUUM INTO` 換檔 | VM 約 9 GB；正式 DB 索引約 0.2 GB | [#1442](https://github.com/YiCheng0608/stock-lab/issues/1442)（使用者同意，#1 7574022768）：步驟見 [RESEARCH_DB](RESEARCH_DB.md#研究-db-瘦身1442)；研究 volume 實刪與換檔等 [#1439](https://github.com/YiCheng0608/stock-lab/issues/1439) 實轉完、VM 可用 >20 GB |
| 研究 DB 的 JSON 欄壓縮 | DB 內約 0.35 GB 空頁給新資料用，檔案不變小（JSON 內容縮短 1.02 GB，大多留在原頁內） | [#1736](https://github.com/YiCheng0608/stock-lab/issues/1736)：2026-12-23 已轉換，見 [RESEARCH_DB](RESEARCH_DB.md#研究-db-的-json-壓縮1736) |
| 正式 DB 的 JSON 欄壓縮第一階段（`ingestion_runs`、`group_daily_scores`、`group_daily_score_archive`） | DB 內約 0.49 GB 空頁（119,803 頁）給新資料用，檔案不變小（JSON 內容從 541 MB 縮成 46 MB） | [#1754](https://github.com/YiCheng0608/stock-lab/issues/1754)：2026-12-23 已轉換；第二階段要做再問使用者（#1 [7949893241](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7949893241)） |

**評估過、決定不做的**：

| 做法 | 理由 |
| --- | --- |
| 平常就刪上一版 backend image（例如 v1.2.108） | 和現行版共用 2.298 GB，獨有只有約 37 MB；留著是回退用。空間不夠時統籌可以直接刪，要回退就從 tag 重新 build（#1 [7624117951](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7624117951)） |
| 刪研究 raw 裡和正式 raw 同雜湊的 sitca 檔（673 檔、約 0.5 GB） | 研究 DB 的 `raw_payloads` 指著研究 volume 的路徑，刪了要靠 `--fallback-raw-dir` 掛正式 raw 才讀得到；raw 壓縮後只剩約 50 MB |
| 正式 DB `VACUUM` | 2026-12-23 JSON 壓縮後有約 0.49 GB 空頁，新資料會先用掉；換檔要另外約 6 GB 空間，還要停排程 |
| 刪研究 DB 的 `ingestion_runs` | 回補續跑、coverage 與研究報告都讀舊列；刪了會重抓、報缺 |
| 刪研究 DB 的原始資料表（`market_bars`、`chip_snapshots`、`events` 等） | 研究工具與登記的輪在用，只能從 raw 重讀、沒有一鍵重來 |
| 重設 OrbStack VM | 會清空所有 volume |
| 部署前備份放到外部位置（外接硬碟、Windows 備援機、雲端） | 使用者決定先不放（#1 [7574022768](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7574022768)）；壓縮後一份只有約 0.7 GB，留在主機。各選項的取捨見 [#1434 AC-3](https://github.com/YiCheng0608/stock-lab/issues/1434#issuecomment-7573017013) |
| 研究 DB 的 `news_items` | 統籌決定照舊保留（約 1.26 GB；一部分是正式副本的 RSS 新聞） |
| 研究 DB 的 `large_trader_positions`、`securities_lending_trades` | 目前沒有工具讀，但是為研究回補的，留給之後的研究 |
| 壓縮 `.meta.json` 與已是 zip 的 raw | meta 每檔約 250 B、壓完還有 74～86%；`mops_tifrs` 的 zip 再壓剩 99% |

## session 起始 context 的專案設定

在 repo 開的每個 Claude Code session（統籌、工程師、review，也包括使用者自己開的 session）都會套用 repo 的 `.claude/settings.json`。裡面用下列鍵關掉這個專案用不到的東西，讓新 session 第一次呼叫的 context 從約 54K 降到約 31K（#712；決定見 [#712 留言 6877115861](https://github.com/YiCheng0608/stock-lab/issues/712#issuecomment-6877115861)）。使用者層的設定檔不動，其他專案不受影響。

| 鍵 | 關掉什麼 | 理由與副作用 | 第一次呼叫省下 |
| --- | --- | --- | --- |
| `enabledPlugins` 四個 `…@claude-for-financial-services: false` | `financial-analysis`、`pitch-agent`、`gl-reconciler`、`market-researcher`：38 個 skill、3 個 agent 類型，以及連不上的 `mtnewswire` MCP | 專案沒有用到；專案層會蓋過使用者層的啟用 | 約 3.6K |
| `disableClaudeAiConnectors: true` | claude.ai 連接器（Gmail、Google Calendar、Google Drive、Claude Docs） | 專案沒有用到；連上後每一回合約 1.7K。官方文件寫明任一層設 true 就關，**local 層與 `--settings` 都開不回來**；要用連接器時，照下面「單一 session 開回來」的命令開，或到 repo 以外的目錄開 session | 約 0.7K |
| `permissions.deny` 的 `"Artifact"` | Artifact 工具，以及系統提示裡對應的段落 | 專案用 GitHub 交付，沒有用到。PreToolUse 守門 matcher 裡的 `Artifact` 留著無害。不要用 `enableArtifact: false`，它會連 session 的 scratchpad 一起關掉（#712） | 約 12.5K（三項合計 16.1K 扣掉另兩項的估計）|
| `permissions.deny` 的 `"SendFeedback"` | SendFeedback 工具 | 沒有用到。`AskUserQuestion` 保留，使用者直接對話的 session 會用它；`ReportFindings` 保留，`/code-review` 要用它 | 約 1.8K（估：與保留的 AskUserQuestion 同大小，AskUserQuestion 實測 1,772）|
| `skillOverrides` 26 個 `"off"` | `dataviz`、`artifact-*`、`claude-in-chrome`、`claude-api`、`anthropic-skills:*` 等專案用不到的 skill | 不用 `disableBundledSkills`，因為它會連 `code-review` 一起關 | 約 4.9K |

hooks 與 PreToolUse 守門不屬於這一節，改上面這些鍵時不要動到它們。

**怎麼驗**（改了這些鍵、或升級 Claude Code 之後）：在 repo 用統籌的啟動參數開一個可見 terminal，命令是 `STOCK_TURN_HOOK=off claude --model <統籌模型> --effort <統籌 effort> --autocompact 400k 'Reply with just ok. Do not call any tools.'`。回覆後 `/exit`，讀這個 session 紀錄檔（`<CLAUDE_CONFIG_DIR>/projects/<專案目錄>/<session id>.jsonl`）第一筆 assistant 的 `usage`，加總 `input_tokens`、`cache_read_input_tokens`、`cache_creation_input_tokens`，門檻是 **55K**。

- `STOCK_TURN_HOOK=off` 一定要帶，否則 turn hook 會把這個 session 記成工程師 session。
- `claude -p` 沒有 Artifact、AskUserQuestion 等互動模式才有的工具，量出來偏低，不能拿來驗門檻。
- 同時核對工具清單（紀錄檔裡的 `api-request-shape`）沒有 Artifact、SendFeedback；skill 清單裡仍有 `code-review`、`orca-cli`、`encode-lesson`。
- 第一則訊息的 Environment 區塊（第一筆 assistant 之前的 `api-request-blob`）要有 `Scratchpad directory:` 那一行；沒有就表示有鍵把 scratchpad 關掉了（#712：`enableArtifact: false` 會這樣）。
- 2026-11-14 用 Claude Code 2.1.325、`claude-opus-5-5`／`xhigh` 量到 30,955／30,951（worktree，有 scratchpad）。

**單一 session 開回來**：`skillOverrides`（以及當時用的 `enableArtifact`）在 local 層（`.claude/settings.local.json`）或 `--settings` 設回去都沒有效果（#712 實測）。`permissions.deny` 的 Artifact 也一樣開不回來：deny 會蓋過其他層的 allow。要用時，在 repo 根目錄這樣開：

```bash
claude --setting-sources user,local --settings "$(node -e 'console.log(JSON.stringify({hooks: require("./.claude/settings.json").hooks}))')"
```

- `--setting-sources user,local` 不載入專案設定；`--settings` 只把專案的 hooks 帶回來，所以 `.env` 守門與 turn hook 照常。目前專案設定裡除了 hooks，只有上表這幾個為了省 context 而關的鍵；之後專案設定多了 hooks 以外、跟安全有關的規則（例如 `permissions.deny` 擋危險命令），這條命令的 `--settings` 要把那些鍵一起帶上。
- 代價是上表各項全部回到使用者層的狀態，第一次呼叫回到約 54K。這種 session 只拿來用 Artifact 或被關的 skill，不要拿來當統籌或工程師。
- claude.ai 連接器也會一起回來（實測 Claude Docs 有出現）。這是因為整份專案設定都沒有載入，不是 local 層開得回來。

MEMORY.md 索引約佔 7K（`autoMemoryEnabled:false` 量到的差），精簡由統籌處理（#705）。
