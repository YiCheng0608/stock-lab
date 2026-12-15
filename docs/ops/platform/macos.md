<!-- owns: macOS 主機的需求與設定、OrbStack 沒開的判讀、正式環境所在主機、codebase-memory 鎖檔與 tmp_cleaner、Windows 與 macOS 之間的搬遷 -->
# macOS 主機（Intel）

服務、排程與測試都在 Linux 容器裡（[環境、啟停與資料庫](../SETUP.md#工作目錄環境與啟停)），換主機不必改程式。本文只寫 macOS 主機跟 Windows 主機（Git Bash＋Docker Desktop，[SETUP](../SETUP.md#工作目錄環境與啟停)；停用的工作排程器見 [Windows 工作排程器](windows.md)）不一樣的地方。兩種主機都要能照手冊工作（使用者 2026-11-21 決定，[#1 7058347984](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7058347984)）：共用不了的才在這裡另寫，Windows 的做法保留。

## 正式環境所在主機

| 項目 | 現況 |
| --- | --- |
| 正式環境（正式 compose project、scheduler） | macOS Intel 主機（使用者 2026-11-21 決定）。同一時間只有一台跑正式 scheduler：另一台的正式 project 停掉（`docker compose -p stock-lab stop`），volume 留著 |
| 備援 | Windows 主機。做法與文件保留；要切回時照[搬遷](#windows-與-macos-之間的搬遷)反方向做 |
| CPU 架構 | 兩台都是 x86_64（amd64），跟 CI 的 ubuntu runner 一樣，image 不用另外 build 別的架構 |

## 主機需求

| 項目 | macOS 的做法 | 為什麼 |
| --- | --- | --- |
| Docker | [OrbStack](https://orbstack.dev)（`docker context ls` 的 `orbstack`）。記憶體上限 `orbctl config set memory_mib 6144`（6 GB），改完要重開 OrbStack（`orbctl stop` 再 `orbctl start`）。登入時啟動：`orbctl config set app.start_at_login true` | 上限的理由跟 Windows 的 `.wslconfig` `memory=6GB` 一樣（[Docker compose](../SETUP.md#docker-compose)）。2026-11-21 在 8 GB RAM 的主機上實測 `docker info` 的 MemTotal 是 5.86 GiB |
| bash 4.1 以上 | MacPorts：`sudo port install bash`。`/opt/local/bin` 要排在 PATH 的 `/bin` 前面（MacPorts 安裝時會寫進 shell 設定檔） | `/bin/bash` 是 3.2，沒有 `mapfile`、`coproc`、`{fd}` 重導；`coordinator_lib.sh` 碰到 4.1 以下就 exit 2 並說明原因 |
| `timeout` | MacPorts：`sudo port install coreutils`。裝的是 `gtimeout`，`coordinator_lib.sh` 會自動改用它 | docker、Orca、codebase-memory 的呼叫都有時間上限 |
| Python 3.12 以上 | MacPorts：`sudo port install python312`（`python3.12`）。`find_python` 會先找 `python3.12`，再找 `python3` | `/usr/bin/python3` 是 3.9；`coordinator_json.py` 要 3.12（`DirEntry.is_junction`） |
| gh | MacPorts：`sudo port install gh`，再由使用者自己 `gh auth login` | 主機端的腳本與統籌都用它 |
| Orca | `/Applications/Orca.app`。CLI 在 `/Applications/Orca.app/Contents/Resources/bin/orca`，Orca 會把它放進 PATH；PATH 上找不到時，`monitor.sh`、`orca_wake.sh`、`wake_listener.py` 也會去這個位置找 | |
| codebase-memory 鎖檔的 launchd agent | 在管理 checkout 執行 `/bin/sh tools/ops/cbm_lock_touch.sh install`（[codebase-memory 的鎖檔與 tmp_cleaner](#codebase-memory-的鎖檔與-tmp_cleaner)） | 沒裝時，`tmp_cleaner` 會刪掉 daemon 還在用的 cohort 鎖檔，`dispatch.sh`、`close_task.sh` 的索引步驟會被擋 |
| 事件 monitor 的 launchd agent（主機 runner，#1509） | 部署含 #1509 的 tag 後，在管理 checkout 執行 `bash tools/ops/monitor_runner.sh trial`（gh、orca、事件來源都要通）再 `bash tools/ops/monitor_runner.sh install`；移除 `bash tools/ops/monitor_runner.sh uninstall`；怎麼查 `bash tools/ops/monitor_runner.sh status`（launchd 的 `state`、`last exit code`，日誌 `~/Library/Logs/stock-lab/monitor-runner.log`）。label 是 `com.<github_repo>.monitor`（[MONITOR「主機 runner」](../MONITOR.md)） | 常駐的 monitor 直接用本機 orca 喚醒統籌，不經 wake listener；沒裝或停了時 scheduler 容器的 monitor 每分鐘接手（備援），功能相同 |
| 不睡眠 | 插電時不睡：`sudo pmset -c sleep 0 disksleep 0`（螢幕照常關） | 主機睡著時 OrbStack 的容器跟著停，daily、news、看門狗都不會跑 |

其他工具（git、node、[Codex 或 Claude](../AGENT_PROVIDERS.md)）照一般安裝；路徑見 [LOCAL「工具」](../LOCAL.md#工具)。

**筆電要注意**：蓋上螢幕還是會睡（除非接著電源與外接螢幕）。正式環境的 MacBook 要開著螢幕蓋，或接外接螢幕使用。
- **只有內建螢幕時，螢幕要保持開著**：使用者 2026-11-22 決定不改 `pmset`（[#1 7072447929](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7072447929)）。
  - 闔上會進 Clamshell Sleep，排程全停；`sleep 0` 與 `caffeinate` 都擋不住。
  - 2026-11-22 01:45～09:34 就因為闔上，news 漏了 4 輪。
- **查現況**：`ioreg -r -k AppleClamshellState` 讀感應器。快闔上、還沒全闔，也可能判成闔上。
- **排程有空窗時**：先查 `pmset -g log | grep -E 'Clamshell|LidOpen'`。是闔上造成的，就照 [SCHEDULING](../SCHEDULING.md) 補跑。

**記憶體門檻看容器，不看主機**：主機 8 GB，OrbStack 的 VM 占 5.86 GiB，主機端的空閒最多約 4.7 GiB。文件寫「空閒記憶體 ≥ 5 GB」的地方（研究工具、[月報的每月流程](../../spec/evidence.md#前瞻驗證-h1)），在這台都改量容器內的可用記憶體：`docker run --rm --network none alpine grep MemAvailable /proc/meminfo`。2026-11-22 量到約 5.0 GiB（#953 決定 [7073872883](https://github.com/YiCheng0608/stock-lab/issues/953#issuecomment-7073872883)）。門檻在這台是 **MemAvailable ≥ 4.7 GiB（4,928,307 kB）**，不是 5 GiB（#1216 決定 [7387771058](https://github.com/YiCheng0608/stock-lab/issues/1216#issuecomment-7387771058) 從 #1006 統籌承諾 [7108278163](https://github.com/YiCheng0608/stock-lab/issues/1006#issuecomment-7108278163) 的 4.8 GiB 改；之後 #1378、#1397、#1399、#1410 照這個值起跑，都沒有被殺）：

- **量到的基線**：VM 的 MemTotal 6,139,564 kB；#986 量到 5.00～5.01 GiB、#1000 4.86～4.92 GiB、#1008 4.85～4.88 GiB（起跑前只有 api、scheduler、web 在跑），5 GiB 常等不到；#1000 的探索段、#1008 的 `--coverage-only` 都是一次性放寬到 4.8 GiB 起跑。
- **用量**：研究容器上限 `--memory 4g --memory-swap 4g`，這台實測峰值 #1000 探索段 1.97 GB、#1008 `--coverage-only` 1.44 GB、#1394 `--coverage-only` 2.39 GB、#1410 探索段 1.54 GiB，都沒有被殺。4.7 GiB 扣掉 4 GiB 的上限還留約 0.7 GiB 給正式容器；照實測峰值約 2 GB，正式容器實際還有約 2.7 GiB。
- **一次性放寬**：每 5 分鐘量一次、等滿 15 分鐘仍不到 4,928,307 kB，但 ≥ 4,800,000 kB 時，由統籌在那張單留 `決定：` 才可以起跑（#1401 決定 [7527652402](https://github.com/YiCheng0608/stock-lab/issues/1401#issuecomment-7527652402)）；工程師不自行放寬，不到就留 `提問：` 附量的時間與數字。
- **其他條件不變**：容器上限、探索段與 `--coverage-only` 加 `--oom-score-adj 1000`、驗證段不加、同時只跑一個研究工具、時段，照 [RESEARCH_DB「研究工具的耗時與記憶體」](../RESEARCH_DB.md#研究工具的耗時與記憶體)與[第 2 步的工具](../../spec/evidence.md#第-2-步的工具)。

## 跟 Windows 不一樣的地方

| 項目 | Windows（Git Bash） | macOS |
| --- | --- | --- |
| `docker -v` 的路徑 | 要 `MSYS_NO_PATHCONV=1`，否則 Git Bash 會改寫容器路徑；`pwd -W` 取 `C:/…` 寫法 | 不用改寫，`MSYS_NO_PATHCONV` 設了也沒有作用；用 `pwd` |
| 工程師 terminal 的 shell | `dispatch.sh` 帶 `--shell git-bash` | 不帶 `--shell`（Orca 在 macOS 拒絕這個選項），用登入 shell（zsh）；`COMPOSE_PROJECT_NAME=… claude …` 這種前綴在 zsh 也是同樣寫法 |
| 檔名大小寫 | NTFS 不分 | APFS 預設也不分；`agent_guard.cjs` 比對記憶目錄時兩邊都不分大小寫 |
| 容器連主機的 wake listener | Docker Desktop 把 `host.docker.internal` 代理到主機的 `127.0.0.1` | OrbStack 也一樣：2026-11-21 實測，容器連得到主機上只綁 `127.0.0.1` 的服務（[統籌事件 monitor](../MONITOR.md)）|
| 停止 wake listener | `Stop-Process -Id (Get-NetTCPConnection -LocalPort 47338 -State Listen).OwningProcess` | `kill $(lsof -t -nP -iTCP:47338 -sTCP:LISTEN)`；`wake_listener_start.sh` 會依主機印出對的那一條 |
| wake listener 的生命週期 | 跟著啟動它的統籌 terminal 結束；換手時 `take_over.sh` 等它結束再起新的 | 改掛 launchd、活過 terminal；換手時 `take_over.sh` 認出是本 checkout 的才停掉重起，認不出就停下（[統籌事件 monitor「生命週期」](../MONITOR.md)） |
| Claude Code 的 scratchpad | `$TEMP/claude/<專案>/<session id>` | `/private/tmp/claude-<uid>/<專案>/<session id>`；`close_task.sh` 兩種都會清 |
| dev 的 bind mount | 沒有檔案事件，api 與 web 靠輪詢 | OrbStack 有檔案事件；輪詢的設定留著也沒關係 |
| 容器外的 venv | `.venv/Scripts/python.exe`，套件在 `.venv/Lib/site-packages`，`PYTHONPATH` 用 `;` 分隔 | `.venv/bin/python`，套件在 `.venv/lib/python3.12/site-packages`，`PYTHONPATH` 用 `:` 分隔 |

### OrbStack 沒開

- **判讀**：`docker info --format '{{.ServerVersion}}'` 與任何 `docker compose` 命令都失敗，訊息是 `Cannot connect to the Docker daemon at unix:///Users/<使用者>/.orbstack/run/docker.sock`。`orbctl status` 會印 `Stopped`。
- **期間**：跟 [Docker Desktop 沒開](../SETUP.md#docker-desktop-沒開)一樣：沒有排程、沒有看門狗留言，統籌 `patrol.sh` 印的 monitor 心跳不再前進。
- **恢復**：開 OrbStack（`orbctl start` 或開 App）。三個服務都是 `restart: unless-stopped`，OrbStack 起來後會自己回來。

### codebase-memory 的鎖檔與 tmp_cleaner

- **原因**（#1469、#1477）：macOS 每天 0 點由 launchd 的 `com.apple.tmp_cleaner` 跑 `/usr/libexec/tmp_cleaner`，刪掉 `/tmp` 底下 atime、mtime、ctime 都超過 3 天的一般檔（`find … -type f -atime +3 -mtime +3 -ctime +3 -delete`；socket 與非空目錄不刪）。codebase-memory 的 runtime 目錄是 `/private/tmp/cbm-daemon-<uid>/`（`CBM_RUNTIME_DIR` 沒設時），裡面的鎖檔引擎只拿來 flock、不更新時間。cohort 鎖檔（`cbm-version-cohort-*-v1.lock`）在 daemon 還在跑時被刪，之後的 CLI 就把那個 daemon 當成 `pre-cohort/unknown` 而拒絕，`dispatch.sh`、`close_task.sh` 的索引步驟被擋，一直到那個 daemon 結束（判讀見 [WORKFLOW「程式索引」](../../WORKFLOW.md#程式索引)）。
- **做法**：[`cbm_lock_touch.sh`](../../../tools/ops/cbm_lock_touch.sh) 以 launchd agent `com.stock-lab.cbm-lock-touch` 每天 12:00、23:45 與載入時各跑一次，對 runtime 目錄裡已經存在的 `cbm-*` 一般檔 `touch -c`：不建檔、不刪檔、inode 不變；socket 與 symlink 跳過（引擎會比對 socket 的 ctime）。引擎重新驗證鎖檔只看 device、inode、擁有者、權限 0600、連結數 1、沒有 ACL，不看時間（上游 v0.10.8 `src/foundation/private_file_lock.c` 的 `private_file_revalidate`），所以不必重開任何 session。任一天跑過一次，檔案就至少再撐過 3 個 0 點；主機睡著時 launchd 醒來補跑。
- **安裝**（統籌在管理 checkout 執行，一次）：`/bin/sh tools/ops/cbm_lock_touch.sh install`。label、複本與日誌的目錄名由同一個 checkout 的 `tools/ops/workflow.json` `github_repo` 推得（#1514，同事件 monitor 的主機 runner；讀不到設定就不裝），stock-lab 的是下面這些。它把腳本複製到 `~/.local/share/stock-lab/cbm_lock_touch.sh`、寫 `~/Library/LaunchAgents/com.stock-lab.cbm-lock-touch.plist`，再 `launchctl bootout`（沒載入過會失敗，略過）與 `launchctl bootstrap gui/<uid>`；`RunAtLoad` 讓它馬上跑一次。`bootout` 之後 launchd 還沒放掉舊的 agent 時，`bootstrap` 可能回 `5: Input/output error`：腳本印出 `launchctl bootstrap … failed; run install again` 並 exit 1，這時再跑一次 `install`，然後用下面的 `launchctl print` 確認。腳本改了以後重跑 `install` 才會換成新版。
- **移除**：`/bin/sh tools/ops/cbm_lock_touch.sh uninstall`（`bootout`、刪 plist 與複本，log 留著）。
- **怎麼查**：
  - agent 有沒有在跑：`launchctl print gui/$(id -u)/com.stock-lab.cbm-lock-touch | grep -E 'state|runs|last exit code'`，`last exit code` 要是 0。
  - 每次的結果：`tail ~/Library/Logs/stock-lab/cbm-lock-touch.log`，每次最後一行是 `<時間> done dir=… touched=<n> skipped=<n> failed=0`；`failed` 不是 0 時前面會寫哪個檔、為什麼。
  - 鎖檔：`stat -f '%N atime=%Sa mtime=%Sm ctime=%Sc inode=%i' -t '%F %T' /private/tmp/cbm-daemon-$(id -u)/cbm-version-cohort-*.lock`：三個時間都在最近一天內，inode 跟上次一樣。
  - daemon：`~/.local/bin/codebase-memory-mcp daemon status`（只讀，不會啟動 daemon）。
  - 引擎的拒絕紀錄：`tail ~/.cache/codebase-memory-mcp/logs/daemon-conflicts.ndjson`，`"active_version":"pre-cohort/unknown"` 的新紀錄表示又發生了。
- **Windows**：不受影響、不必裝。Windows 版走 named pipe，鎖檔放在 `%LOCALAPPDATA%` 底下（上游 v0.10.8 `src/daemon/bootstrap.c`），沒有 `tmp_cleaner`。

## Windows 與 macOS 之間的搬遷

下面以「舊主機」「新主機」稱呼，兩個方向的步驟相同。資料只在 Docker volume 裡（`stock-lab_stock-data`，研究 DB 在 `stock-lab-research`，[RESEARCH_DB](../RESEARCH_DB.md)），所以搬遷就是把 volume 的內容搬過去，再在新主機部署同一個 tag。刪除正式資料、部署、停舊主機的 project 都要使用者同意。

1. **舊主機停止寫入**：開維護模式，確認 `running_jobs` 是 `[]`（[維護模式](../SCHEDULING.md#維護模式)）。
   - `docker compose -p stock-lab exec scheduler python -m worker.cli maintenance on --reason "<搬遷原因>"`
   - `docker compose -p stock-lab exec scheduler python -m worker.cli maintenance status`
   - 記下正在跑的 tag：`docker inspect -f '{{.Config.Image}}' stock-lab-api-1`。
2. **舊主機取快照**：
   - DB 用 `copy_db.py` 取一致副本（[取正式 DB 的唯讀副本](../LOCAL.md#取正式-db-的唯讀副本)）。`copy_db.py` 的輸出一律叫 `stock.db`，所以正式與研究 DB 的副本放不同目錄（例如 `$B/prod`、`$B/research`）。
   - volume 的其他內容（`raw/`、`logs/`、`locks/` 裡的維護標記）用唯讀掛載打包，例如 `docker run --rm --network none -v stock-lab_stock-data:/data:ro -v "$B":/out <image> tar -C /data --exclude=./stock.db --exclude=./stock.db-wal --exclude=./stock.db-shm -czf /out/stock-data.tgz .`（`$B` 是備份目錄，[LOCAL](../LOCAL.md#正式位置使用者決定)；Windows 要加 `MSYS_NO_PATHCONV=1`）。研究 volume（`stock-lab-research`）同樣做，輸出另取檔名。
   - 統籌的協作目錄 `~/stock-lab-data/logs`（心跳、事件佇列）一起帶走。
3. **搬檔**：由使用者自己搬（雲端硬碟、外接碟）。`.env` 不搬也不經 agent，由使用者在新主機自己建（[容器內的 claude 與 gh 認證](../SETUP.md#容器內的-claude-與-gh-認證env)）。
4. **新主機還原 volume**：先建帶 compose 標籤的 volume，compose 才會把它當成自己的：
   - `docker volume create --label com.docker.compose.project=stock-lab --label com.docker.compose.volume=stock-data stock-lab_stock-data`
   - 解開 `stock-data.tgz` 到 volume，再把 DB 副本放成 `/data/stock.db`。新建的 volume 是 root 擁有，所以以 root 寫入，最後 chown 給容器使用者 1000（同 [建研究 DB](../RESEARCH_DB.md#建研究-db)）：`docker run --rm --network none -u 0 -v stock-lab_stock-data:/data -v "$B":/in:ro <image> sh -c 'tar -C /data -xzf /in/stock-data.tgz && cp /in/prod/stock.db /data/stock.db && chown -R 1000:1000 /data'`。
   - 研究 volume 不屬於 compose project，直接 `docker volume create stock-lab-research`，其餘同上（DB 用 `$B/research/stock.db`）。
   - 還原完對 volume 裡的 DB 跑一次 `copy_db.py`（輸出的 `quick_check` 要是 `ok`），並核對 `alembic_version` 與 `source_latest_trading_date` 跟舊主機的一樣。
5. **新主機部署**：
   - `git clone git@github.com:YiCheng0608/stock-lab.git ~/stock-lab-release`，`.env` 由使用者建，`STOCK_COORDINATION_DIR` 填這台的 `~/stock-lab-data/logs`，要寫成絕對路徑。
   - 從管理 checkout 執行 `bash tools/ops/deploy.sh <第 1 步記下的 tag>`（[部署](../../RELEASE.md#部署)）。
   - 新主機是 macOS 時，在管理 checkout 執行 `/bin/sh tools/ops/cbm_lock_touch.sh install`（[codebase-memory 的鎖檔與 tmp_cleaner](#codebase-memory-的鎖檔與-tmp_cleaner)），以及事件 monitor 的主機 runner（`bash tools/ops/monitor_runner.sh trial` 後 `install`，[MONITOR「主機 runner」](../MONITOR.md)）；切回 Windows 時不必裝，舊的 macOS 主機要先 `bash tools/ops/monitor_runner.sh uninstall`。
   - 快照裡有第 1 步開的維護標記。`deploy.sh` 核對通過後會自己把它關掉（部署記錄的 `maintenance` 是 `turned_off`），新主機的排程從下一個觸發開始。
6. **停舊主機**：使用者同意後，在舊主機執行 `docker compose -p stock-lab stop`。不加 `down -v`，volume 留著，要切回時可以用。舊主機的 Orca、統籌 session 也結束，只留新主機的統籌。
7. **驗證**：在新主機跑 [verify-stock-lab 真資料模式](../../../.claude/skills/verify-stock-lab/SKILL.md#真資料模式)；下一次 daily、news 跑完後看門狗沒有警報。
