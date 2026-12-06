<!-- owns: 工作目錄與環境、服務啟停、Docker Desktop 沒開的判讀、API 跨站請求防護、資料庫 migration 與 readiness、Alembic head、容器內的 claude 與 gh 認證 -->
# 環境、啟停與資料庫

本文件只保留可操作入口、安全邊界與診斷順序；本機檢查命令見[工作手冊](../WORKFLOW.md#本機檢查)，能力狀態見 [CAPABILITIES](../CAPABILITIES.md)。

## 工作目錄、環境與啟停

服務、測試與排程都在容器裡執行（#331）：api、web、scheduler 由 compose 啟動（[Docker compose](#docker-compose)），資料在 named volume `stock-data`，排程是 scheduler 容器的 `worker.cli serve`（[scheduler 容器的排程（serve）](SCHEDULING.md#scheduler-容器的排程serve)），本機檢查也在容器內跑（[工作手冊](../WORKFLOW.md#本機檢查)）。主機有兩種，都要能用（使用者 2026-11-21 決定，[#1 7058347984](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7058347984)）：Windows 只需要 Docker Desktop（WSL 2 backend）與 Git Bash，Docker Desktop 沒開時的判讀見 [Docker Desktop 沒開](#docker-desktop-沒開)；macOS Intel 用 OrbStack 與 MacPorts 的 bash、coreutils、python312、gh，需求、差異與 OrbStack 沒開的判讀見 [macOS 主機](platform/macos.md)。正式環境在哪一台見 [macOS 主機「正式環境所在主機」](platform/macos.md#正式環境所在主機)。正式排程已在 Docker 切換（#342）時切到容器；Windows 工作排程器停用、不再當回退（[Windows 工作排程器](platform/windows.md)）。

容器外（選用）：後端命令也能在主機的 venv 從專案根目錄執行，用在單次的 API 或 worker 命令；`worker.cli job`、`serve` 與 `python -m worker.job lock` 只在 Linux 執行，在 Windows 與 macOS 以 exit 69 拒絕，所以排程與看門狗的鎖不能在主機跑。範例預設使用 workspace 內 `.local` 開發資料；做測試、migration 或可丟棄研究時，先把三個 `STOCK_*` 改成明確的隔離路徑，不指向正式 `data/stock.db`。

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r backend/requirements.txt

$env:STOCK_DATA_DIR = (Join-Path $PWD '.local/data')
$env:STOCK_DB_PATH = (Join-Path $env:STOCK_DATA_DIR 'stock.db')
$env:STOCK_RAW_DIR = (Join-Path $env:STOCK_DATA_DIR 'raw')
$env:PYTHONPATH = (Join-Path $PWD 'backend')

python -m worker.cli init-db   # 明確初始化／升級指定 DB 後再啟動 API
python -m uvicorn app.main:app --reload --port 8000
```

macOS（bash 或 zsh）同樣的步驟：

```bash
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r backend/requirements.txt

export STOCK_DATA_DIR="$PWD/.local/data"
export STOCK_DB_PATH="$STOCK_DATA_DIR/stock.db" STOCK_RAW_DIR="$STOCK_DATA_DIR/raw"
export PYTHONPATH="$PWD/backend"

python -m worker.cli init-db   # 明確初始化／升級指定 DB 後再啟動 API
python -m uvicorn app.main:app --reload --port 8000
```

**後端 image**（#333，母單 #331）：[`backend/Dockerfile`](../../backend/Dockerfile) 是 api 與 scheduler 共用的 image，從 repo 根目錄 `docker build -f backend/Dockerfile -t stock-lab-backend .`。內含 Python 依賴（`backend/requirements.txt`＋lock）、CI repository job 的 ruff 與 PyYAML（同版本，本機檢查用，#339）、`tzdata`（`TZ=Asia/Taipei`）、git、`gh`、Node 22、Claude Code CLI（`~/.claude.json` 已標記 onboarding 完成）與 Chromium＋CJK 字型（`tools/ops/screenshot.cjs` 用，`SCREENSHOT_BROWSER=/usr/bin/chromium`）；以非 root 使用者 `app` 執行，PID 1 是 `tini`（回收被殺 job 留下的孤兒程序，否則 zombie 的 PID 看起來仍在、run 列不會立即記 abandoned），`STOCK_DATA_DIR=/data`，`PYTHONPATH=/app/backend`。image 本身不帶啟動命令，api 與 scheduler 的命令由 compose 給（[Docker compose](#docker-compose)）。build context 排除的檔案見根目錄 `.dockerignore`（含 `.git`）；測試讀 git 歷史，所以容器內跑測試時把 checkout 的 `.git` 唯讀掛進去：`docker run --rm -v "$PWD/.git:/app/.git:ro" stock-lab-backend pytest backend/tests -q`（CI `docker` job 的命令與此相同，但只跑 [`tools/ci/docker_suite.json`](../../tools/ci/docker_suite.json) 列的測試，全套在 `backend` job，見[工作手冊](../WORKFLOW.md#review-與合併)）。執行層（`worker.job` 的 `job` 與 `lock`）只在 Linux 執行，其他系統以 exit 69 拒絕。

`init-db` 會改 schema，執行前先解析三個路徑並為既有 DB 備份（[安全升級與復原順序](#安全升級與復原順序)）。API startup 只跑 `check_database_readiness()`，不會自動建庫、migration、repair 或 stamp；缺檔、空檔、不可讀或不符契約時拒絕啟動。已啟動的 process 不會因 source 更新而改變 lifespan。

`app.config` import 執行設定的 data／raw 目錄建立；API 的資料變更 handlers 及 collect／daily／backfill／analyze／evaluate／backtest／news／news-llm 是寫入入口。要做只讀查驗，應直接使用 SQLite `mode=ro`＋`PRAGMA query_only=ON`，不能用一般 app startup 代替。`GET /api/dashboard`、`GET /api/news`、`GET /api/news/{id}` 會呼叫 `sync_news_from_events`，把本機既有官方 Events 冪等投影成 NewsItem 並 commit；導覽列讀的 `GET /api/data-date` 不投影（[#601](https://github.com/YiCheng0608/stock-lab/issues/601)）。前端開發服務與 `VITE_API_BASE` 見[前端 README](../../frontend/README.md#啟動)。

### 產品 API 的跨站請求防護

`app.main:app` 對每個 POST、PUT、PATCH、DELETE，先經 [`BrowserGate`](../../backend/app/browser_gate.py)（純 ASGI，常開，沒有關閉或繞過的設定）才進 router；GET、HEAD、OPTIONS 不檢查。拒絕的請求不讀 body、不開 DB。CORS 只決定瀏覽器讀不讀得到回應，不阻止表單或 `text/plain` 的 simple request 送達本機埠，所以需要這層。四項依序檢查，第一個不符即回應：

| 順序 | 檢查 | 放行條件 | 拒絕 |
| --- | --- | --- | --- |
| 1 | Host | 恰一個值，為小寫 `127.0.0.1:<port>` 或 `localhost:<port>`，`<port>` 是 API 實際監聽埠；或完全等於 `STOCK_API_PUBLIC_HOSTS` 列的一個值。API 都要在 TCP 埠上監聽 | 403 `host_not_admitted` |
| 2 | Sec-Fetch-Site（有送時） | `same-origin`、`none` 放行；`same-site`、`cross-site` 僅在 Origin 已被接受時放行 | 403 `cross_site_rejected` |
| 3 | Origin（有送時） | 在允許清單內，或等於自身 `http://<Host>`。允許清單是 `config.DEFAULT_CORS_ORIGINS`（`http://localhost:5173`、`http://127.0.0.1:5173`）加上 `STOCK_API_ALLOWED_ORIGINS` 列的值 | 403 `origin_not_admitted` |
| 4 | Content-Type（只查 POST、PUT、PATCH） | `application/json`，可接 `; charset=utf-8` | 415 `content_type_json_required` |

拒絕回應是 JSON `{"reason":"<reason>"}` 加 `Cache-Control: no-store`；防護在 `CORSMiddleware` 內側，允許清單內的 origin 被拒時前端仍讀得到狀態碼與 reason。沒有 Origin 與 Sec-Fetch-Site 的請求（curl、腳本）只受 Host 與 Content-Type 規則約束（POST 須帶 `-H "Content-Type: application/json"`）。

允許清單另可由兩個環境變數加值（[`app.config`](../../backend/app/config.py) 的 `public_hosts`、`allowed_origins`；範例見 [`.env.example`](../../.env.example)）。沒設、或值是空白時，行為與沒有這兩個變數時完全相同：

| 變數 | 加到哪一項 | 每個值的格式 | 用途 |
| --- | --- | --- | --- |
| `STOCK_API_PUBLIC_HOSTS` | Host | `localhost:<port>` 或 `127.0.0.1:<port>` | 瀏覽器看到的 API 埠不是監聽埠：nginx 反代 `/api` 並轉送瀏覽器的 Host（`proxy_set_header Host $http_host`），或容器埠對映到另一個主機埠 |
| `STOCK_API_ALLOWED_ORIGINS` | Origin 允許清單與 CORS（`configure_cors`，同一份清單） | `http://localhost:<port>` 或 `http://127.0.0.1:<port>` | 前端開發服務不在 5173（例如 dev 換 `WEB_PORT`） |

多個值以逗號分隔，前後空白會去掉。`<port>` 是 1～65535、不補前導 0，而且一定要寫：瀏覽器連 80 埠時送出的 Host 不帶 port，列不進清單，寫入會被拒，所以反代或前端對外的埠（`WEB_PORT`）不能用 80。主機名只收小寫的 `localhost` 與 `127.0.0.1`。萬用字元、空項目、`https` 或其他 scheme，以及帶 path、query、fragment、userinfo 的值都不接受。值不符時，`app.main` 匯入就丟 `ValueError`，訊息寫出變數名與那個值，API 不會啟動。worker 不讀這兩個變數。Host 與 Origin 各自比對：列在 `STOCK_API_ALLOWED_ORIGINS` 的埠不會因此成為可接受的 Host，反之亦然。由同一個反代送出的頁面，Origin 等於自身 `http://<Host>`，不必再列進 `STOCK_API_ALLOWED_ORIGINS`。

寫入會被拒的情況：以 LAN IP、機器名稱、IPv6 `[::1]` 或經代理改寫的 Host 連線（例如反代沒轉送 Host，API 看到 `api:8000`）；Host 大小寫變體，或 port 不符、省略且不在 `STOCK_API_PUBLIC_HOSTS`；Unix socket；`VITE_API_BASE` 不符 Host 規則；前端開發服務改用 5173 以外的埠，而該 origin 不在 `STOCK_API_ALLOWED_ORIGINS`。這不是身分驗證，同機其他程式送出符合規則的請求一樣放行。

### Docker compose

（#335，母單 #331）根目錄的 [`docker-compose.yml`](../../docker-compose.yml) 是基底，[`docker-compose.dev.yml`](../../docker-compose.dev.yml) 是開發 override。從 repo 根目錄執行，需要 Docker Compose 2.24 以上（`env_file` 的 `required: false`）。

| 服務 | image（以 project 名稱開頭） | 命令 | 主機埠（只綁 `127.0.0.1`） | `mem_limit` | 健康檢查 |
| --- | --- | --- | --- | --- | --- |
| api | `<project>-backend:<STOCK_RELEASE_TAG>`（[後端 image](#工作目錄環境與啟停)；tag 預設 `latest`） | `uvicorn app.main:app --port 8000`；dev 加 `--reload` | `API_PORT`（預設 8000）→ 8000 | 1 GB | `GET /api/health` |
| web | `<project>-web:<STOCK_RELEASE_TAG>`（nginx，[前端 image](../../frontend/README.md#docker-image)）；dev 是 `<project>-web-dev`（Vite） | nginx，`/api` 反代到 `api:8000`；dev 是 `pnpm run dev`，直接呼叫 `API_PORT` | `WEB_PORT`（預設 8080）→ 8080 | 256 MB；dev 1 GB | `GET /` |
| scheduler | 同 api | `python -m worker.cli serve`（[scheduler 容器的排程（serve）](SCHEDULING.md#scheduler-容器的排程serve)）；另 bind mount `STOCK_COORDINATION_DIR` 到 `/coordination`（[統籌事件 monitor](MONITOR.md)） | 無 | 2 GB | 無（serve 結束時容器跟著結束、自動重啟） |

三個服務都是 `restart: unless-stopped`、`TZ=Asia/Taipei`。api 與 scheduler 以 tini 執行 [`backend/docker/entrypoint.sh`](../../backend/docker/entrypoint.sh) 再接命令。資料目錄是 named volume `stock-data`（容器內 `/data`：`stock.db`、`logs/`、`exports/`），不 bind mount；`STOCK_DATA_DIR`、`STOCK_DB_PATH`、`STOCK_RAW_DIR` 由 compose 固定成 `/data` 下的路徑，env file 裡的值蓋不過去。scheduler 不設固定 `hostname:`：abandoned 改以鎖判定（[日誌與 run 記錄](SCHEDULING.md#日誌與-run-記錄)），固定 hostname 反而會讓沒帶鎖的列以主機＋PID 跨 PID namespace 判定（#336 review 建議 3）。

| 用途 | 命令 |
| --- | --- |
| 開發 | `docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build`：bind mount 整個 checkout，api 以 `uvicorn --reload`、web 以 Vite HMR 即時套用修改（Windows bind mount 不送檔案事件，兩者都以輪詢偵測：`WATCHFILES_FORCE_POLLING`、`CHOKIDAR_USEPOLLING`）。`stock-data` 沒有 `stock.db` 時，api 啟動前寫入 verify 假資料庫（`tools/verify/fixture_db.py`）；已有的 `stock.db` 不動。scheduler 只在加 `--profile scheduler` 時啟動，開發用的 checkout 不會自己跑 daily、news |
| 正式拓撲 | `docker compose up -d --build`：web 經 nginx 服務 build 好的頁面。api 在空的 `stock-data` 上會拒絕啟動（[資料庫、migration 與 readiness](#資料庫migration-與-readiness)），要先 `docker compose run --rm api python -m worker.cli init-db`，或把 `copy_db.py` 做的副本放進 volume |
| 後端測試、lint、前端測試與 build | `docker compose -p task-<issue> run --rm …`（agent 的 `build`／`create`／`run`／`scale`／`up`／`watch` 只在測試 project 或寫明 `-p stock-lab` 時放行，上兩列不帶 `-p` 的寫法在管理 checkout 會被擋，[GUARDRAILS](../GUARDRAILS.md)），命令與容器內 git 的掛法見[工作手冊「本機檢查」](../WORKFLOW.md#本機檢查)（#339） |
| 狀態與停止 | `docker compose ps`（健康狀態）、`docker compose logs <服務>`、`docker compose down`（`--volumes` 會連 `stock-data` 一起刪；agent 的 hook 只放行以 `-p` 寫明測試 project 的 `down -v`，[GUARDRAILS](../GUARDRAILS.md)） |

**變數**（從 shell 或根目錄 `.env` 讀，見 [`.env.example`](../../.env.example)）：

- `WEB_PORT`、`API_PORT`：主機埠。api 的 `STOCK_API_PUBLIC_HOSTS` 由 compose 設成 `localhost`／`127.0.0.1` 加這兩個埠；dev 另把 `STOCK_API_ALLOWED_ORIGINS` 設成 `WEB_PORT` 的兩個 origin（[產品 API 的跨站請求防護](#產品-api-的跨站請求防護)）。entrypoint 以 exit 64 拒絕三種值：`WEB_PORT`、`API_PORT` 是 80（瀏覽器在 80 埠送的 Host 不帶埠，寫入一律被拒）；`WEB_PORT` 是 8000（api 的監聽埠，即使沒有允許清單 Host `localhost:8000` 也會放行，PR #349 review S2）；兩者相同。空值視為沒設：scheduler 只從 env file 拿到這兩個變數，`.env` 裡的 `WEB_PORT=` 不會讓它停下（#335 review S7）。
- `-p <project>`：project 名稱，預設是目錄名。image、容器、網路與 volume（`<project>_stock-data`）都以它開頭，所以兩個 worktree 各用自己的 project 與埠就能同時 `up` 或 `run`，互不影響。
- `STOCK_ENV_FILE`：api 與 scheduler 的 env file，預設根目錄 `.env`。使用者手動建立、不進 Git（#337）；agent 不讀它的內容。檔案不存在時照常啟動，只是沒有 token，`claude -p` 與 `gh` 會在各自的步驟失敗（LLM 步驟記 `pending`、看門狗記 `gh_auth_failed`，[容器內的 claude 與 gh 認證（.env）](#容器內的-claude-與-gh-認證env)）。web 不讀 env file。compose 會把 env file 的值展開進 api 與 scheduler 的 `environment`，所以有真 `.env` 時：`docker compose config` 一定要加 `-q` 或 `--no-interpolate`（不加會原樣印出 token）；`docker inspect`、`docker compose run … env` 等列出容器環境變數的命令同樣會顯示 token，這些輸出都不貼到 GitHub（Issue、PR、留言與 `pr-assets`）。
- `STOCK_GIT_HEAD`：build 時寫進 image 的 commit（[scheduler 容器的排程（serve）](SCHEDULING.md#scheduler-容器的排程serve)），compose 讀不到 git，由 shell 帶入：`STOCK_GIT_HEAD="$(git rev-parse HEAD)" docker compose -p <project> build`。
- `STOCK_MONITOR`、`STOCK_COORDINATION_DIR`：scheduler 的事件 monitor（`off`／`record-only`／`on`，預設 `off`）與它的佇列目錄（主機目錄，bind mount 到 `/coordination`；預設這個 checkout 的 `.coordination/`，不進 Git 與 image），見 [統籌事件 monitor](MONITOR.md)。預設值讓開發用的 `--profile scheduler` 碰不到統籌的佇列；只有正式 scheduler 設成統籌的目錄。
- `STOCK_RELEASE_TAG`：image 的 tag，預設 `latest`（`<project>-backend:latest`、`<project>-web:latest`）。[`deploy.sh`](../RELEASE.md#部署) 設成它部署的 git tag 並帶入 `STOCK_GIT_HEAD`（#340），所以正式 project 的 `docker compose ps` 顯示 `stock-lab-backend:<tag>`。對正式 project 下 `docker compose run`／`exec` 時帶同一個值（`STOCK_RELEASE_TAG=<部署的 tag>`），否則 compose 會另 build 一份 `latest`；不帶它的 `up` 會把容器換成 `latest`，看門狗以 `invariant_deploy_image` 回報（[排程看門狗](WATCHDOG.md)）。

**Windows 側**（repo 留在 Windows，使用者決定 [#1](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6465043664)）：

- `.gitattributes` 把 `*.sh` 固定為 LF：CRLF 的腳本在容器裡跑不動。entrypoint 在 Git 裡是 100755，image 另外 `chmod 0755`。dev 的 bind mount 不保證保留執行權限位元，所以 dev 以 `sh /app/backend/docker/entrypoint.sh` 呼叫。
- 匿名 volume 蓋住 checkout 的 `.venv` 與 `frontend/node_modules`（Windows 版），容器用 image 內的依賴。依賴改了、image 重新 build 之後要 `up --renew-anon-volumes`，否則沿用舊的匿名 volume。
- WSL 2 的記憶體上限在 `%UserProfile%\.wslconfig`（`[wsl2]` 下 `memory=6GB`）。它要高於同時執行的容器上限總和：正式拓撲約 3.3 GB，dev 加 scheduler 約 4 GB。scheduler 的 2 GB 依實測：在容器內對正式 DB 副本（2.4 GB）以 `--force` 重跑一次 daily，rss 峰值約 0.95 GB（cgroup `failcnt` 0）；同一份副本由 0017 migrate 到 0020 時，`docker stats` 讀到 1.8 GiB（含 page cache）（2026-10-29，#335）。改完執行 `wsl --shutdown`，Docker Desktop 重開後生效。

**macOS 側**（[macOS 主機](platform/macos.md)）：腳本照樣固定 LF；OrbStack 的 bind mount 保留執行權限位元，也有檔案事件，上面兩項做法照用沒有影響。記憶體上限是 `orbctl config set memory_mib 6144`，跟 WSL 2 的 6 GB 同樣理由。

### Docker Desktop 沒開

容器都跑在 Docker Desktop 的 WSL 2 VM 裡（`docker context ls` 的 `desktop-linux`，端點 `npipe:////./pipe/dockerDesktopLinuxEngine`）。重開機後還沒登入、Docker Desktop 被結束，或沒設成登入時啟動（Settings → General 的 Start Docker Desktop when you sign in），容器就都沒有在跑。

- **判讀**：`docker info --format '{{.ServerVersion}}'` 與任何 `docker compose` 命令都失敗，訊息是 `failed to connect to the docker API at npipe:////./pipe/dockerDesktopLinuxEngine; check if the path is correct and if the daemon is running: open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified.`（Docker 29.9.2；2026-10-29 以不存在的 pipe 名稱重現同一格式，#341）。Docker Desktop 還在啟動時，等它顯示 Engine running 再查一次。`docker info` 有回應，但 `docker compose -p <project> ps` 沒列出 scheduler 或狀態不是 `Up`，就不是 Docker Desktop 的問題，看 `docker compose -p <project> logs scheduler`。
- **期間沒有排程，也沒有留言**：daily、news、看門狗與事件 monitor 都在 scheduler 容器內，Docker Desktop 停了就全部停；看門狗也在容器裡，所以不會在 #1 留言。主機上看得到的跡象是統籌 `patrol.sh` 印的 monitor 心跳時間不再前進（monitor 開著時，[統籌事件 monitor](MONITOR.md)）。
- **恢復**：開啟 Docker Desktop。三個服務都是 `restart: unless-stopped`，Docker Desktop 起來後容器自動回來，不必再 `up`（以 `docker compose stop`／`down` 停掉的除外）。serve 不補它啟動前錯過的時段（[scheduler 容器的排程（serve）](SCHEDULING.md#scheduler-容器的排程serve)）：錯過當天的 daily（21:30 與 23:00）時，看門狗在 23:10 後以 `daily_no_end` 留言，依 [重跑與回補](SCHEDULING.md#重跑與回補) 手動補跑。

## 資料庫、migration 與 readiness

程式 Alembic head 是 `0059_capital_reduction_terms`，revision chain 為 0001→0042→0051→0053→0043→0044→0045→0046→0047→0048→0049→0050→0052→0054→0055→0056→0057→0058→0059（0043～0050 是研究 DB 那串的 migration，接在 0053 之後，[#1145](https://github.com/YiCheng0608/stock-lab/issues/1145)；0052 是 [#1149](https://github.com/YiCheng0608/stock-lab/issues/1149) 的，接在 0050 之後；0054 是 [#1148](https://github.com/YiCheng0608/stock-lab/issues/1148) 的、0055 是 [#1230](https://github.com/YiCheng0608/stock-lab/issues/1230) 的、0056 是 [#1257](https://github.com/YiCheng0608/stock-lab/issues/1257) 的、0057 是 [#1273](https://github.com/YiCheng0608/stock-lab/issues/1273) 的、0058 是 [#1312](https://github.com/YiCheng0608/stock-lab/issues/1312) 的、0059 是 [#1322](https://github.com/YiCheng0608/stock-lab/issues/1322) 的，依序接在最後；`app/migration_revisions.py`；0010 新增 `technical_indicators`，0011 新增排程 run 記錄表，見 [日誌與 run 記錄](SCHEDULING.md#日誌與-run-記錄)，0012 新增新聞 LLM 判讀表 `news_llm_results`，見 [NEWS_SPEC §5](../NEWS_SPEC.md#5-ai-摘要與推論)，0013 新增每日候選表 `candidate_runs`／`daily_candidates`，見 [candidate_score_v1](../spec/candidate_score.md#candidate_score_v1)，0014 新增新聞題材建議表 `theme_suggestions`／`theme_suggestion_news`（0031 刪除），0015 新增候選 AI 說明表 `candidate_llm_notes`，見 [候選 AI 進出點說明](../spec/candidate_score.md#候選-ai-進出點說明)，0016 新增族群分數封存表 `group_daily_score_archive`，見 [hot_group_v1](../spec/hot_group.md)，0017 新增使用者追蹤計畫表 `tracking_plans`／`tracking_plan_sessions`，見 [使用者追蹤計畫](../spec/tracking.md#使用者追蹤計畫)，0018 新增大盤概況表 `market_summaries`，見 [大盤概況 API 契約](../DATA_SOURCES.md#大盤概況-api-契約)，0019 新增條件價位表 `strategy_levels`，見 [strategy_levels_v1](../spec/strategy_levels.md)，0020 新增官方休市表 `trading_calendar_days`，見 [DATA_SOURCES](../DATA_SOURCES.md#交易日曆)，0021 在 `chip_snapshots` 新增法人與融資各自的來源欄，見 [DATA_SOURCES](../DATA_SOURCES.md#籌碼來源)，0022 新增官方融資標的清單表 `margin_lists` 與 `signals(instrument_id, signal_date)` 的 index，見 [DATA_SOURCES](../DATA_SOURCES.md#融資標的清單)，0023 在 `signal_settlements` 新增追蹤規則版本 `tracking_rules`（既有列為 `tracking_v1`），見 [口徑版本](../spec/tracking.md#口徑版本)，0024 在 `ingestion_runs` 新增 `ix_ingestion_runs_latest`（`run_type, source, status, updated_at`）與 `ix_ingestion_runs_updated_at`，讓最新官方 run 與 run 列表的排序不必走過每筆 run 的 `metadata_json`（[#462](https://github.com/YiCheng0608/stock-lab/issues/462)；正式副本上 `init-db` 從 0023 升級約 4 分鐘，不改任何列），0025 新增官方無成交日表 `no_trade_days`，見 [DATA_SOURCES](../DATA_SOURCES.md#官方無成交日)（[#454](https://github.com/YiCheng0608/stock-lab/issues/454)），0026 新增 action tier 預算表 `action_tier_snapshots`、新聞投影指紋表 `news_projection_state` 與 `events.updated_at`（既有列以 `collected_at` 回補），見[排程](SCHEDULING.md#action-tier-預算與新聞投影)（[#476](https://github.com/YiCheng0608/stock-lab/issues/476)；正式副本上 `init-db` 從 0025 升級的費時見 [RELEASE](../RELEASE.md#含-migration-的版本)），0027 新增 TPEx 興櫃名冊表 `emerging_issuers`，只用來替新聞 AI 候選標名稱，見 [DATA_SOURCES](../DATA_SOURCES.md#興櫃名冊)（[#512](https://github.com/YiCheng0608/stock-lab/issues/512)），0028 新增月營收表 `monthly_revenues`，見 [DATA_SOURCES](../DATA_SOURCES.md#月營收)（[#530](https://github.com/YiCheng0608/stock-lab/issues/530)），0029 讓 `market_bars` 的 `open`／`high`／`low`／`volume` 可為空並新增 `price_reason`、`volume_raw_payload_id`、`contract_month`、`open_interest`、`settlement_price`，SQLite 要重建整張表、每列原樣複製（[#552](https://github.com/YiCheng0608/stock-lab/issues/552)；用途見 [DATA_SOURCES](../DATA_SOURCES.md#指數日-k)），0030 新增官方停止買賣區間表 `trading_halts`，見 [DATA_SOURCES](../DATA_SOURCES.md#減資停止買賣)（[#582](https://github.com/YiCheng0608/stock-lab/issues/582)），0031 刪除新聞題材建議的兩張表（[#629](https://github.com/YiCheng0608/stock-lab/issues/629)；資料由 `news_llm_results` 彙整而來，來源不受影響），0032 新增開盤前檢查表 `preopen_news_checks`，見[排程](SCHEDULING.md#scheduler-容器的排程serve)（[#755](https://github.com/YiCheng0608/stock-lab/issues/755)），0033 新增主流族群前 20 表 `mainstream_runs`／`mainstream_items`，見[排程](SCHEDULING.md#主流族群前-20)（[#768](https://github.com/YiCheng0608/stock-lab/issues/768)），0034 新增 H2 名單表 `h2_runs`／`h2_items`，見[排程](SCHEDULING.md#h2-名單)（[#881](https://github.com/YiCheng0608/stock-lab/issues/881)；可降級：降級刪掉這兩張表與裡面的名單；升回後 daily 只算它的目標日，舊日期要照排程「H2 名單」的重算命令逐日重算），0035 新增通用的策略名單表 `strategy_list_runs`／`strategy_list_items`，把 `h2_runs`／`h2_items` 的列原樣搬進去（`high_gap_240` 放 `values_json`）並刪掉舊表，見[排程](SCHEDULING.md#h2-名單)（[#1014](https://github.com/YiCheng0608/stock-lab/issues/1014)；可降級：降級時 `h2` 的列搬回 0034 的兩張表，其他策略的名單跟新表一起刪掉），0036 新增題材熱度表 `theme_heat_runs`／`theme_heat_scores`，見[排程](SCHEDULING.md#題材熱度)（[#1017](https://github.com/YiCheng0608/stock-lab/issues/1017)；可降級：降級刪掉這兩張表；升回後用 `worker.cli theme-heat --since` 重算舊日期），0037 新增量價共振分群表 `theme_cluster_runs`／`theme_cluster_members`，見[排程](SCHEDULING.md#新題材發現)（[#1018](https://github.com/YiCheng0608/stock-lab/issues/1018)；可降級：降級刪掉這兩張表與裡面的分群；舊日期用 `worker.cli theme-discovery --date <日> --no-ai` 重算），0038 新增台指期夜盤表 `futures_night_bars`，見 [DATA_SOURCES](../DATA_SOURCES.md#台指期)（[#1040](https://github.com/YiCheng0608/stock-lab/issues/1040)；可降級：降級刪掉這張表；升回後用 `worker.cli index-bars futures-night --month` 重抓），0039 新增候選池表 `candidate_pool_runs`／`candidate_pool_items`，見[排程](SCHEDULING.md#候選池)（[#1020](https://github.com/YiCheng0608/stock-lab/issues/1020)；可降級：降級刪掉這兩張表與裡面的池；晚上那輪用 `worker.cli candidate-pool --date <日>` 補，早上那輪補不回），0040 新增早盤 AI 判讀表 `premarket_ai_readings`／`premarket_ai_stocks`／`premarket_ai_scores`，見 [premarket_ai_v1](../spec/premarket_ai.md)（[#1041](https://github.com/YiCheng0608/stock-lab/issues/1041)；可降級：降級刪掉這三張表與裡面的判讀，判讀只在當天早上有效，無法重做），0041 新增股價淨值比表 `valuation_daily` 與發行股數表 `shares_outstanding_daily`，只有研究 DB 寫入，正式 DB 是空表，見 [RESEARCH_DB](RESEARCH_DB.md#股價淨值比與發行股數1075)（[#1075](https://github.com/YiCheng0608/stock-lab/issues/1075)；可降級：降級刪掉這兩張表，研究 DB 用 `valuation backfill --reapply` 從已存的 raw 重建），0042 新增季度資產負債表與現金流量表 `quarterly_statements`，只有研究 DB 寫入，正式 DB 是空表，見 [DATA_SOURCES](../DATA_SOURCES.md#整包的資產負債表與現金流量表)（[#1083](https://github.com/YiCheng0608/stock-lab/issues/1083)；可降級：降級刪掉這張表，研究 DB 用 `fundamentals statements-apply` 從已存的整包重建），0051 新增 AI 名單表 `ai_list_readings`／`ai_list_picks`，見 [ai_list_v1](../spec/ai_list.md)（[#1145](https://github.com/YiCheng0608/stock-lab/issues/1145)；可降級：降級刪掉這兩張表與裡面的名單，名單只在當天早上有效，無法重做），0053 新增 AI 名單對答案表 `ai_list_scores`，見 [ai_list_v1 對答案](../spec/ai_list.md#對答案)（[#1147](https://github.com/YiCheng0608/stock-lab/issues/1147)；可降級：降級刪掉這張表；升回後 `worker.cli ai-list-score` 從存的判讀與日 K 重寫），0043 新增借券賣出表 `securities_lending_daily` 與當沖表 `day_trade_daily`，只有研究 DB 寫入，正式 DB 是空表，見 [RESEARCH_DB](RESEARCH_DB.md#借券賣出與當沖1089)（[#1089](https://github.com/YiCheng0608/stock-lab/issues/1089)；可降級：降級刪掉這兩張表，研究 DB 用 `sbl-daytrade backfill --reapply` 從已存的 raw 重建），0044 新增注意股票表 `trading_attentions` 與處置股票表 `trading_disposals`，只有研究 DB 寫入，正式 DB 是空表，見 [RESEARCH_DB](RESEARCH_DB.md#注意股票與處置股票1090)（[#1090](https://github.com/YiCheng0608/stock-lab/issues/1090)；可降級：降級刪掉這兩張表，研究 DB 用 `trading-notices backfill --reapply` 從已存的 raw 重建），0045 在 `market_bars` 新增官方成交筆數 `trade_count`（`ADD COLUMN`、可空，不重寫表，既有列為 NULL），見 [DATA_SOURCES](../DATA_SOURCES.md#官方成交筆數)（[#1094](https://github.com/YiCheng0608/stock-lab/issues/1094)；可降級：降級以 `DROP COLUMN` 刪掉這欄與裡面的值，研究 DB 用 `worker.cli trade-count reread` 從已存的 raw 重讀，正式 DB 由之後的 collect 寫），0046 新增季報上傳時間表 `financial_report_filings`，只有研究 DB 寫入，正式 DB 是空表，見 [DATA_SOURCES](../DATA_SOURCES.md#季報的實際上傳時間)（[#1100](https://github.com/YiCheng0608/stock-lab/issues/1100)；可降級：降級刪掉這張表；升回後用 `worker.cli filings write` 從已存的頁重寫），0047 新增外資持股表 `foreign_holdings_daily`，只有研究 DB 寫入，正式 DB 是空表，見 [RESEARCH_DB](RESEARCH_DB.md#外資持股1121)（[#1121](https://github.com/YiCheng0608/stock-lab/issues/1121)；可降級：降級刪掉這張表，研究 DB 用 `valuation backfill --reapply` 從已存的 raw 重建），0048 新增內部人持股月報表 `insider_holdings_monthly`、設質月報表 `insider_pledges_monthly` 與轉讓事前申報表 `insider_transfer_declarations`，只有研究 DB 寫入，正式 DB 是空表，見 [RESEARCH_DB](RESEARCH_DB.md#內部人持股設質與轉讓申報1133)（[#1133](https://github.com/YiCheng0608/stock-lab/issues/1133)；可降級：降級刪掉這三張表，研究 DB 用 `insider backfill --reapply` 從已存的 raw 重建），0049 新增指數成分股表 `index_constituents_daily`（富櫃50 每日名單），只有研究 DB 寫入，正式 DB 是空表，見 [RESEARCH_DB](RESEARCH_DB.md#富櫃50-每日成分股1134)（[#1134](https://github.com/YiCheng0608/stock-lab/issues/1134)；可降級：降級刪掉這張表，研究 DB 用 `valuation backfill --reapply` 從已存的 raw 重建），0050 在 `quarterly_statements` 新增短期投資、有息負債、租賃負債與淨利共 17 欄（可為空的 `ADD COLUMN`，不重建表），只有研究 DB 寫入，見 [DATA_SOURCES](../DATA_SOURCES.md#整包的資產負債表與現金流量表)（[#1140](https://github.com/YiCheng0608/stock-lab/issues/1140)；可降級：降級刪掉這 17 欄，研究 DB 用 `fundamentals statements-apply` 從已存的整包重讀），0052 新增指數成分股調整表 `index_constituent_changes`（臺灣50、中型100 的 TIP 技術通知），只有研究 DB 寫入，正式 DB 是空表，見 [RESEARCH_DB](RESEARCH_DB.md#臺灣50中型100-成分股調整1149)（[#1149](https://github.com/YiCheng0608/stock-lab/issues/1149)；可降級：降級刪掉這張表，研究 DB 用 `valuation backfill --feed tip-notices --reapply` 從已存的 raw 重建），0054 讓 `tracking_plans.signal_id` 可為空並新增 `ai_list_pick_id`（從 AI 名單加入的計畫，`source_kind=ai_list`），SQLite 要重建整張表、每列原樣複製，另新增開盤後檢查表 `ai_list_open_checks`，見 [ai_list_v1 開盤後檢查](../spec/ai_list.md#開盤後檢查)（[#1148](https://github.com/YiCheng0608/stock-lab/issues/1148)；改的是使用者的資料表，部署前照 [RELEASE](../RELEASE.md#含-migration-的版本) 備份；有從 AI 名單加入的計畫時降級會拒絕，沒有時降級刪掉 `ai_list_pick_id` 與 `ai_list_open_checks`，`signal_id` 改回不可為空，開盤後檢查用 `worker.cli ai-list-open-check --date` 從日 K 重寫），0055 在 `ai_list_readings`、`ai_list_picks` 新增 `list_kind`（`short`／`hold`，NOT NULL，`ADD COLUMN` 不重建表，既有的 `ai_list_v1` 列都是 `hold`），見 [AI 名單紀錄](../spec/ai_list.md#紀錄)（[#1230](https://github.com/YiCheng0608/stock-lab/issues/1230)；可降級：有 `short` 的列時拒絕，沒有時以 `DROP COLUMN` 刪掉這兩欄），0056 在 `quarterly_statements` 新增研發、推銷、管理費用、營業費用內的預期信用減損、營業費用合計、折舊與攤銷共 7 欄（可為空的 `ADD COLUMN`，不重建表），只有研究 DB 寫入，見 [DATA_SOURCES](../DATA_SOURCES.md#整包的資產負債表與現金流量表)（[#1257](https://github.com/YiCheng0608/stock-lab/issues/1257)；可降級：降級刪掉這 7 欄，研究 DB 用 `fundamentals statements-apply` 從已存的整包重讀），0057 新增股利與減資的董事會決議表 `corporate_decisions`，只有研究 DB 寫入，正式 DB 是空表，見 [RESEARCH_DB](RESEARCH_DB.md#股利與減資的董事會決議1273)（[#1273](https://github.com/YiCheng0608/stock-lab/issues/1273)；可降級：降級刪掉這張表，研究 DB 用 `decisions backfill --reapply` 從已存的 raw 重建），0058 新增投信基金持股表 `fund_holdings`（SITCA 基金投資明細的月前十大與季占淨值 1% 以上），研究 DB 與正式 DB 都寫入，見 [RESEARCH_DB](RESEARCH_DB.md#投信基金持股1312)（[#1312](https://github.com/YiCheng0608/stock-lab/issues/1312)；可降級：降級刪掉這張表，用 `fund-holdings reread` 從已存的 raw 重建），0059 新增減資條件表 `capital_reduction_terms`（每次減資停止買賣一列，與 `trading_halts` 一對一），只有研究 DB 寫入，正式 DB 是空表，見 [RESEARCH_DB](RESEARCH_DB.md#減資條件1322)（[#1322](https://github.com/YiCheng0608/stock-lab/issues/1322)；可降級：降級刪掉這張表，研究 DB 用 `reduction-terms backfill --reapply` 從已存的 raw 重建，上市 0 個請求））；無法載入 Alembic 時，`init-db` 以內建步驟升級並把 revision 寫入 `schema_migrations`（`migrations.upgrade_database`）。程式 head 不代表任何 DB 已升級。策略版本的遷移規則見 [策略版本識別](../spec/README.md#策略版本識別)。連線一律用 WAL 與 30 秒 busy timeout（`app.db`）：排程的 daily 與 news 寫同一個 DB 時，短交易互相等待；daily 的寫入交易長過 30 秒時，news 遇 `database is locked` 會整個寫入單位（開 run、一個 feed、結束 run）rollback 後重做，間隔 60 秒、最多再 3 次（`news_batch.LOCK_RETRIES`），仍失敗才把該 feed 或該來源記 `failed`（[現有 worker CLI](CLI.md#現有-worker-cli)）。

readiness 只在唯讀 transaction 檢查有限 descriptor：`alembic_version` 必須恰為 current head，`schema_migrations` 必須是不重複的已知 revision 前綴（沒有 `alembic_version` 時須為完整清單）；mapped objects、必要欄名、ordered PK／FK／UNIQUE、News JSON defaults，以及 `signal_settlements` 與 `instruments` 的 identity 必須符合契約。它不執行 `quick_check`、`integrity_check`、資料 FK scan 或完整 type／CHECK／trigger／custom-schema audit，也不涵蓋 live WAL／SHM、concurrent writer、non-SQLite 與 attached schema；通過不保證任意寫入成功。

### 安全升級與復原順序

1. **備份**：解析實際 DB 絕對路徑（正式 DB 在 volume `stock-lab_stock-data` 的 `/data/stock.db`），用 SQLite backup API 在專案外建副本；有 WAL 或未確認 writer 時不裸複製主檔。正式 DB 的手動備份統一放 `~/stock-lab-backups/<用途>-<YYYYMMDD>/stock.db`（例如 `pre-v1.2.0-20261104`），不放進主機的 `stock-lab-data/`；命令是[取正式 DB 的唯讀副本](LOCAL.md#取正式-db-的唯讀副本)，`D` 換成備份目錄。
2. **init-db**：對目標 DB 執行 `python -m worker.cli init-db`。遷移步驟只接受已知的 SQLite schema，在破壞性 DDL 前拒絕未知的 schema、constraint、index、trigger、view 或 marker 矛盾。
3. **驗證**：確認 revision 為 current head，並跑 `PRAGMA integrity_check` 與 `PRAGMA foreign_key_check`。
4. **失敗**：migration 只能前進，失敗時保留 DB 與錯誤，從備份還原到新路徑再診斷；不手動刪暫存表、補 marker、關 FK 或反覆重試。

## 容器內的 claude 與 gh 認證（.env）

容器內的 `claude -p`（news-llm、candidate_notes）與 `gh`（看門狗）不用互動登入，改讀 token（#337，使用者決定 [#1 6465043664](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6465043664)）。token 放在跑 compose 的 checkout 根目錄的 `.env`（正式排程是發佈 checkout），由使用者手動建立；`.env` 不進 Git（`.gitignore`），compose 以 `env_file` 讀它（`STOCK_ENV_FILE`，[Docker compose](#docker-compose)）。repo 只有 [`.env.example`](../../.env.example)：key 與註解，沒有值。agent 不讀、不建、不印 `.env` 與 token。

| key | 用途與產生方式 |
| --- | --- |
| `CLAUDE_CODE_OAUTH_TOKEN` | Claude 訂閱的一年期 token。在有瀏覽器的本機跑 `claude setup-token`（走與 `/login` 相同的瀏覽器授權，印出 token，不存檔；不要在 SSH 或容器裡跑），貼進 `.env`，到期日寫在註解。只能發 model request，需 Pro／Max／Team／Enterprise。`--bare` 不讀這個變數（news-llm 不用 `--bare`）。news-llm 的子程序環境移除 `CLAUDE_CODE_*` 時保留這一個（[NEWS_SPEC §5](../NEWS_SPEC.md#5-ai-摘要與推論)）。 |
| `GH_TOKEN` | GitHub fine-grained PAT，只給 YiCheng0608/stock-lab：Issues 讀寫，Pull requests、Actions、Metadata 唯讀；到期日寫在註解。`gh` 有 `GH_TOKEN` 時優先用它、不用已存的登入。 |
| `TZ`、`STOCK_DATA_DIR` | 不用寫：compose 在容器的 `environment:` 固定 `Asia/Taipei`、`/data`（[Docker compose](#docker-compose)），env file 裡的值不生效。`.env.example` 只以註解列出。 |

不要設 `ANTHROPIC_API_KEY`／`ANTHROPIC_AUTH_TOKEN`：Claude Code 的認證優先序是 `ANTHROPIC_AUTH_TOKEN` > `ANTHROPIC_API_KEY` > apiKeyHelper > `CLAUDE_CODE_OAUTH_TOKEN` > `/login`，`-p` 下有 API key 一律使用；news-llm 與 candidate_notes 遇到就拒跑（[現有 worker CLI](CLI.md#現有-worker-cli)）。以上依官方文件 [Authentication](https://code.claude.com/docs/en/authentication)、[Errors](https://code.claude.com/docs/en/errors)、[gh environment](https://cli.github.com/manual/gh_help_environment)、[gh exit codes](https://cli.github.com/manual/gh_help_exit-codes)（2026-10-29 讀）。

- **auth error 的判定**：
  - `claude -p`：呼叫失敗時，`api_error_status` 是 401，或 stderr 與錯誤回應的 `result`（只在 `is_error` 為真時讀，否則是模型文字）有 `not logged in`、`/login`、`please log in`、`failed to authenticate`、`authentication_failed`、`oauth token`、`invalid authentication credentials`、`api error: 401` 之一（不分大小寫），就記 `not_logged_in`（`worker.news_llm.AUTH_ERROR_TEXT`）。只有數字 401 不算（例如當掉時 stack trace 的行號）。涵蓋沒有 token 也沒有登入（`Not logged in · Please run /login`），以及 token 過期或被撤銷（`Failed to authenticate. API Error: 401 OAuth token has expired`、`Failed to authenticate: OAuth token revoked …`）。`not_logged_in` 停止本次 run：送出的那一批記 `pending`，其餘批次跳過（`stopped_after_not_logged_in`），下次執行重試。
  - `gh`：exit code 4（需要認證，即沒有 token 也沒有登入），或 stderr 有 `HTTP 401`、`Bad credentials`、`gh auth login`。其他失敗（網路等）不算。
- **看門狗的留言**（[排程看門狗](WATCHDOG.md)）：
  - `llm_auth`：24 小時內 news_llm 或 candidate_notes 最近一次 run 有 `not_logged_in` 的批次。每台北日一則；之後一次 run 成功就不再留。
  - `gh_auth`：看門狗每次執行先讀一次 repo（`gh api repos/YiCheng0608/stock-lab`，`--dry-run` 不讀）。被拒時看門狗無法用 gh 留言，所以每次記 `gh_auth_failed` 到 `watchdog.log` 與 stdout（`docker logs` 看得到）；當次其他異常記 `anomaly_not_commented`，不算已留言。gh 恢復後的第一次執行在 #1 留一則（每台北日一則），寫明被拒的期間、次數與期間沒能留言的異常；仍存在的異常同一輪照常留言。gh 一直被拒時，只有日誌看得到。
- **沒有 `.env` 或 token 是空的**：compose 照常啟動（`env_file` 是 `required: false`，[Docker compose](#docker-compose)），程式照常執行，不會崩潰。`claude -p` 回 `Not logged in`，news-llm 與 candidate_notes 該批記 `pending`，run 記 `failed`，daily 與 news 的結果與結束碼不受影響（candidate_notes 見 [日誌與 run 記錄](SCHEDULING.md#日誌與-run-記錄)）；`gh` 以 exit 4 結束，看門狗記 `gh_auth_failed`。CI `compose` job 的 smoke 第 5 步（[`tools/compose/no_env_llm.sh`](../../tools/compose/no_env_llm.sh)）在沒有 env file 的 scheduler 容器裡跑真的 `claude` 與看門狗驗證這幾點。
- **換 token**：改 `.env` 後在發佈 checkout 重建 scheduler 容器（`STOCK_RELEASE_TAG=<部署的 tag> docker compose -p stock-lab up -d --no-build --force-recreate scheduler`；tag 用 `git -C <發佈 checkout> describe --tags --exact-match` 讀，不帶它會換成 `latest` image，見 [Docker compose](#docker-compose) 的 `STOCK_RELEASE_TAG`），容器才讀到新值。`pending` 的新聞由下一輪 news-llm 重試；`pending` 的候選說明 daily 不會重跑，以 `python -m worker.cli candidate-notes --date YYYY-MM-DD` 補（[日誌與 run 記錄](SCHEDULING.md#日誌與-run-記錄)）。

## 每日 Telegram 通知

每個交易日台北 08:45，scheduler 用使用者自己的 Telegram bot 送訊息到使用者與 bot 的 1 對 1 對話（#728，使用者決定 [#1 6881270275](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6881270275)）。內容是當天開盤前的 [AI 名單](../spec/ai_list.md#顯示)（標名單日期與「AI 推論，未經驗證」，#1146）與隔夜美股四檔。[#1232](https://github.com/YiCheng0608/stock-lab/issues/1232) 起 AI 名單有短線與持有兩份，同一次送兩則：短線先、持有後，每則有自己的第一行、4096 字元預算、刪減順序與退路，一份讀不到時另一份照送；美股四檔只在第一則，規則名單那一行只在持有那則。每則的第一行「📋 AI 短線名單 {YYYY/MM/DD}（{星期}）開盤前 · AI 推論，未經驗證」（持有是「AI 持有名單」），短線那則第二行「短線：預期 1～5 個交易日，波動大。AI 推論，未經驗證，不是下單指示」，下一行模型與提示（短線接「・短線到期 {MM/DD}」），再來是大盤（立場、把握與第一條理由）、族群（前 5 個與方向），然後每檔一段：「{名次}. {代號} {名稱}｜{型態}｜{把握}」、價位「進場 站上 X（不追 Y）｜停損 S｜目標 T1／T2｜RR R」（拉回是「進場區 X～Y」）與第一條理由。價位核對不過的那檔寫「價位未通過核對，未顯示」、已過有效期寫「價位已過有效期（…）」；名單日後有除權息的那檔價位行尾接「（除權息，價位以 MM/DD 為基準）」。名單之後一行「（規則名單 N 檔見今日名單頁）」（背景的規則名單只寫檔數；沒有算好時「（規則名單：無資料）」）。今天沒有自己的名單（失敗、核對不過或 08:45 還沒寫好）時第一行前多一行「今天的 AI 短線名單沒有產出（{原因}）；以下是 {MM/DD} 的名單」（持有那則寫「AI 持有名單」），送那一份的上一份；一份都沒有時只有那一行或「尚無 AI 短線名單」；讀名單出錯寫「AI 短線名單無法讀取」，那一則（與美股）照送。美股每檔是收盤、漲跌幅（紅漲綠跌），附收盤日、新鮮度與來源名稱，缺資料時寫「無資料（原因）」。早盤 AI 判讀（premarket_v1）與 08:20 的開盤前檢查自 #1146 起不送（判讀照記錄、照對答案）。notify 不等名單、不拿名單的鎖。

- **圖片卡片**（#754，使用者選定）：照 [DESIGN_SYSTEM](../DESIGN_SYSTEM.md) 盤後終端深色版面畫成 PNG（頁首是名單日期、不是今天時的 warning badge「MM/DD 的名單」、檔數與「AI 推論，未經驗證」；AI 名單一個左側紫色豎線的區塊，DESIGN_SYSTEM §7，每條理由最多兩行、超過以省略號收尾；除權息警示用 warning 色；價位等寬）。scheduler 容器用 image 內的 Chromium 與 `fonts-noto-cjk` 畫（`backend/worker/notify_card.py`），暫存檔放系統暫存目錄、畫完即刪，逾時就殺掉。
- **分頁與相簿**（#1178，使用者決定 [#1 7285234794](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7285234794)）：Telegram 會把照片縮到最長邊 2560，一張很長的卡片點開字很小，所以依手機螢幕比例分頁，每頁最高 540×1080 CSS px（PNG 1080×2160 以內，Telegram 不縮）。整張放得下一頁時（名單失敗、0 檔、檔數少）只畫一頁、用 `sendPhoto` 送。放不下時第 1 頁是總覽（頁首、模型與提示、大盤、族群、規則名單那一行、隔夜美股，副標接「第 1／n 頁」），第 2 頁起照排名放各檔，一檔（標題、價位、除權息註記、理由）不拆到兩頁，「另 N 檔見今日名單頁」放最後一頁；第 2 頁起每頁有一行短頁首「AI 短線名單 {MM/DD}（{星期}）· AI 推論，未經驗證 · 第 k／n 頁」（持有是「AI 持有名單」）。兩則各畫各的卡片，短線那則的頁首多兩行內的標示句。總覽放不下時照同一原則把整塊推到下一頁，不縮字。10 檔、每檔都有除權息註記與兩行理由時是 3 頁（1080×1412、1080×1924、1080×1348）。兩頁以上用 `sendMediaGroup` 一次送成一個相簿（只有一則通知，點開左右滑），說明文字「AI 短線名單 11/27（五）・3 檔・AI 推論，未經驗證」（上一份時中間接「11/26 的名單」）只放第一張。
- **超過 4096 字**（文字版，#1142 3/4；兩則各自算）：先從最後一檔往前刪每檔的理由，理由都刪了仍超過再從最後一檔往前刪整檔，寫「另 N 檔見今日名單頁」。
- **退回文字版**（#742 的卡片式文字）：任一頁畫圖失敗（沒有瀏覽器、非 0 結束、逾時、PNG 是空的、有一塊比一頁還高）、`sendMediaGroup`／`sendPhoto` 回不重試的 4xx、或重試後仍失敗，就改送文字版（`sendMessage`，上面那段的格式，代號名稱粗體，美股 🔴／🟢／⚪）。兩種內容出自同一次讀取，名單、價位與美股的文字逐項相同。
- 日誌 `logs/notify-YYYYMMDD.log` 每則一行 `--- sent kind=<short|hold> …` 或 `--- failed kind=<…> …`，最後一行 result：兩則都送出是 `status=sent kinds=short,hold`，有一則沒送出是 `status=failed reason=<份別>:<原因> sent=<送出的份別>`（看門狗報 `notify_failed`），補送時只送日誌裡還沒有 `--- sent kind=` 的那則（`--- skipped kind=… reason=already_sent`）。每則記送了哪一種：`mode=album pages=<n> … photos=<寬>x<高>,…`（每張照片 Telegram 保留的最大尺寸）、只有一頁時 `mode=photo … photo=<寬>x<高>`，或 `mode=text reason=render_failed:<原因>`／`reason=album_failed:<每次的原因>`／`reason=photo_failed:<每次的原因>`；兩種都失敗才是 `failed`（文字版的原因，加 `photo=<圖的原因>`）。每一份一天只送一則，不論是哪一種。兩則共用 5 分鐘上限：每則有自己的截止時間，留給後面那則一次畫圖與一次文字的時間（`MESSAGE_RESERVE_SECONDS`），會超過截止時間的嘗試、重試的等待或畫圖不開始（記 `no_time`）。
- 圖片說明與文字版都用 Telegram 的 `parse_mode=HTML`（粗體），資料裡的文字先跳脫；Telegram 回 400 `can't parse entities` 時記 `parse_error`、不重試。排程、不重送與失敗的處理見 [scheduler 容器的排程（serve）](SCHEDULING.md#scheduler-容器的排程serve)。

設定步驟（使用者做；agent 不讀、不寫認證檔）：

1. 在 Telegram 找 @BotFather，送 `/newbot`，照提示取名，拿到 bot token（`<數字>:<一串英數>`）。
2. 在 Telegram 開啟新 bot 的對話，先送任意一句話（bot 要先收到你的訊息才能傳給你）。
3. 取得 chat id：在瀏覽器開 `https://api.telegram.org/bot<token>/getUpdates`，回應裡 `message.chat.id` 的數字就是（1 對 1 對話是正數）。這個網址含 token，不要貼到任何地方。
4. 在發佈 checkout 根目錄的認證檔（[容器內的 claude 與 gh 認證（.env）](#容器內的-claude-與-gh-認證env)）寫 `TELEGRAM_BOT_TOKEN=<token>` 與 `TELEGRAM_CHAT_ID=<chat id>`，名稱照 [`.env.example`](../../.env.example)。
5. 重建 scheduler：在發佈 checkout 執行 `STOCK_RELEASE_TAG=<部署的 tag> docker compose -p stock-lab up -d --no-build --force-recreate scheduler`。tag 用 `git -C <發佈 checkout> describe --tags --exact-match` 讀；不帶 tag 會把 scheduler 換成 `latest` image，看門狗報 `invariant_deploy_image`（[Docker compose](#docker-compose) 的 `STOCK_RELEASE_TAG`）。兩個值經 scheduler 既有的 `env_file` 進容器；compose 的 `environment:` 不另寫這兩個鍵，否則 shell 沒有值時會以空字串蓋掉認證檔的值（`test_worker_serve.py` 檢查）。
6. 核對：`docker compose -p stock-lab exec scheduler python -m worker.cli notify --dry-run` 印出今天會送的兩則（各以一行 `message kind=short`／`message kind=hold` 開頭）的圖片說明（`caption=`）與文字版全文、不送；第一行 `configured=yes|no` 只說有沒有設定，不印值。加 `--image-out /tmp/card.png` 會把兩則的圖片卡片各畫到該路徑旁邊：一頁寫成 `card-short.png`、`card-hold.png`，多頁寫成 `card-short-1.png`、`card-short-2.png`…；給已存在的目錄時寫成目錄裡的 `card-short-1.png`…、`card-hold-1.png`…。每頁印一行尺寸與大小（畫不出來時印 `image=failed reason=…`、以 1 結束）。

- 沒設或有一個是空的：job 記 `status=not_configured`、不送，不算失敗，看門狗不留言。
- `TELEGRAM_CHAT_ID` 必須是正整數（私人對話）；群組、頻道（負數或 `@名稱`）拒送並記 `failed reason=chat_not_private`。美股指數的數字只送使用者自己的對話：對外公開前要取得 S&P DJI 與 Nasdaq 的書面同意（[#1 6717084453](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6717084453)）。
- token 不會出現在日誌、錯誤訊息與命令輸出：送出的網址只在程式內組，寫出前一律遮成 `<token>`。換 token 後照第 5 步重建 scheduler。
