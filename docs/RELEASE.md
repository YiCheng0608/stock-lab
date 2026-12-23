<!-- owns: 發佈流程、發佈 tag、部署、部署記錄、版本回退、V1 發佈隔離 -->
# 發佈與部署

排程在 compose 的 scheduler 容器裡跑 image 內的程式（[scheduler 容器的排程（serve）](ops/SCHEDULING.md#scheduler-容器的排程serve)），新版本只經 [`tools/ops/deploy.sh`](../tools/ops/deploy.sh) 進排程：build 該 tag 的 image、以 tag 名稱標記、`docker compose up -d`，每次部署都有 volume 裡的部署記錄與 #1 留言（#340，接手 #314 的固定 tag 流程）。部署由統籌執行，不逐次問使用者：合併、master CI 綠就部署（[AGENTS「角色」](../AGENTS.md#角色)）；daily 或 news 正在跑就等那一輪跑完。雲端部署不在授權內，仍要先問使用者。

## 流程

V1 之後的發佈（使用者 2026-10-28 決定，取代 [V1 發佈隔離（歷史）](#v1-發佈隔離歷史)的 `release/*` 雙 PR）：

1. **合併**：改動照[任務流程](WORKFLOW.md#任務流程)以 PR 合併進 master，master 上該 merge commit 的 CI 綠。
2. **打 tag**：統籌決定要發佈的版本範圍後，在該 merge commit 打 annotated tag 並推上 GitHub。名稱 `v<主>.<次>.<修>`（tag 也是 image 的 tag，只能有英數字、`_`、`.`、`-`）；推上後不移動、不刪，要修正就打下一個。

   ```text
   git tag -a v1.1.0 <merge commit> -m "<版本摘要與 Issue>"
   git push origin v1.1.0
   ```

3. **部署**：daily、news 沒在執行就部署，不另等時段；執行中就等那一輪跑完；台北 21:30～23:30 不 build 的規則（[統籌手冊](COORDINATOR.md#無人值守運作)「待辦隊列」）不限制部署（#1 [6637402243](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6637402243)；早上 08:10～08:50 由 `deploy.sh` 拒絕，見下節）。在 master 管理 checkout 執行 `bash tools/ops/deploy.sh v1.1.0 --operator "<誰，依據的 #1 留言>"`，見下節。tag 比正式 DB 多了 migration 時，先照[含 migration 的版本](#含-migration-的版本)用新 tag 的程式升級 DB，再跑 `deploy.sh`；沒升級就跑，`deploy.sh` 在 build 之後、換容器之前拒絕（下節的「DB revision」）。

   **版本退化檢查**（[#1668](https://github.com/YiCheng0608/stock-lab/issues/1668) 決定 [7877527075](https://github.com/YiCheng0608/stock-lab/issues/1668#issuecomment-7877527075)，只報告、不擋發版）：這次的 tag 和上一個部署的 tag 之間改到 `backend/app/` 或 `frontend/` 時（`git diff --name-only <上一版> <新 tag> -- backend/app frontend` 有輸出），部署前在該版主 Issue 的任務 project（`task-<n>`）、正式 DB 唯讀副本上跑一次 `bench.py regress`（命令見 [PERF_TIMING「版本退化檢查」](ops/PERF_TIMING.md#版本退化檢查)，約 45～70 分鐘，避開台北 21:30～23:30，[放行](ops/COORDINATOR_REFERENCE.md#daily-時段的放行)後要能在 22:50 前跑完）。主機可用空間不到 12 GiB（副本加兩次 build）就不跑，在該版的部署留言寫「版本退化檢查：沒跑，主機可用空間 <x> GiB」；跑完照該節「跑完清掉」刪副本 volume 與兩個 `regress-*` tag 的 image。只改研究工具、文件或 `tools/` 的版本不跑。結果 `regress-<新 tag>.json` 複製到正式 volume 的 `/data/logs/perf/`（管理端「效能」頁讀），結論與退化表貼該版的主要 Issue。結論是退化（exit 1）時，統籌在該 Issue 留言判斷要不要回退或開修正單；不因此停止部署。exit 4 是工具失敗、沒有結論（不是退化）：留言寫原因，修好環境能重跑就重跑，不能就照沒跑處理。exit 5 是主機有別的容器在跑、等超過 `--load-wait` 沒量（#1699，不是退化）：在部署留言寫「版本退化檢查：沒跑，主機有別的負載」並附 stderr 列的容器名稱；負載結束後時間來得及就重跑。結果是「先後量」（新版有 migration，兩版沒辦法交錯量）時，退化表要對照量測時段的主機狀況判斷。
4. **讀回**：`deploy.sh` 輸出的 JSON 與 #1 留言；`docker compose -p stock-lab ps` 的 image 欄是 `stock-lab-backend:v1.1.0`／`stock-lab-web:v1.1.0`；下一次 daily 的 `schedule_runs.summary_json.runtime` 的 `image`／`head` 是該 tag 的 image 與 commit（[日誌與 run 記錄](ops/SCHEDULING.md#日誌與-run-記錄)）；看門狗的 `invariant_deploy_image` 不留言（[排程看門狗](ops/WATCHDOG.md)）。

## 部署

`deploy.sh <tag> [--checkout DIR] [--project NAME] [--operator NAME] [--wait-timeout SEC] [--web-port N] [--api-port N] [--env-file PATH] [--claude-code-version X.Y.Z] [--codex-version X.Y.Z] [--no-comment] [--python EXE]`。

- **發佈 checkout**（`--checkout`，預設 `STOCK_RELEASE_DIR`、再來是 `~/stock-lab-release`）是 compose 的 project 目錄：tag 在這裡 checkout，build context 與 `docker-compose.yml` 都是該 tag 的；`.env`（[容器內的 claude 與 gh 認證（.env）](ops/SETUP.md#容器內的-claude-與-gh-認證env)，不進 Git、git 忽略它，不算未 commit 的改動）也放在這裡。要從另一個 checkout 執行：checkout tag 會改寫發佈 checkout 的檔案，腳本在發佈 checkout 裡就拒絕。
- **compose project**（`--project`，預設 `STOCK_COMPOSE_PROJECT`、再來是 `stock-lab`）：image 是 `<project>-backend:<tag>`（api、scheduler）與 `<project>-web:<tag>`，資料在 volume `<project>_stock-data`。`COMPOSE_PROJECT_NAME` 不採用：任務 session 的它是 `task-<issue>`（[本機檢查](WORKFLOW.md#本機檢查)）。
- `--wait-timeout`：`compose up --wait` 等服務 healthy 的秒數，預設 300。`--no-comment` 不在 #1 留言，只用於臨時 checkout 與 project 的演練（[`tools/compose/deploy_smoke.sh`](../tools/compose/deploy_smoke.sh)，CI `compose` job）。演練成功後也會跑真的[主機清理](ops/LOCAL.md#主機清理)，在主機上演練時先設 `STOCK_SWEEP=off`。
- `WEB_PORT`、`API_PORT`、`STOCK_ENV_FILE`（[Docker compose](ops/SETUP.md#docker-compose)）：呼叫端 shell 裡的這三個變數一律丟掉，避免剛跑過 smoke 的 shell 把正式 project 換到別的埠或 env file。compose 改從發佈 checkout 的 `.env`、再來是 compose 檔的預設取得；要指定時用 `--web-port`、`--api-port`、`--env-file`（演練用）。

**CLI 版本**（#1740，使用者 2026-12-22 決定 [7931439366](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7931439366)）：backend image（api、scheduler）裝的 Claude Code 與 Codex 跟主機同一版，因為 `sonnet` 這類別名對到哪個模型由 CLI 版本決定。

- `deploy.sh` 在 build 之前以 [`cli_versions.py`](../tools/ops/cli_versions.py) 讀主機的 `claude --version`、`codex --version`，用 `docker compose build --build-arg` 傳給 `backend/Dockerfile` 的 `CLAUDE_CODE_VERSION`、`CODEX_VERSION`。Dockerfile 裡的值只是 CI 與開發 build 的預設，部署不會退回它。不走 compose 檔的 `args`：compose 檔是該 tag 的，#1740 以前的 tag 沒寫就會不知不覺用預設。
- 主機更新了 CLI、沒有新 tag 時，以目前的 tag 重跑 `deploy.sh` 就換上新版：版本是 build arg，變了 Docker 就不沿用用到它的快取。Dockerfile 的這兩個 ARG 宣告在 apt、gh、pip 各層之後，所以換版只重跑 npm 安裝與它後面的小層。build 期間 `deploy.sh` 拿著四把鎖，不要把這兩個 ARG 移回前面。
- **回退或釘版**：`--claude-code-version X.Y.Z`、`--codex-version X.Y.Z`，給了哪個就用哪個、不讀主機的那個 CLI（只收完整版本號，`latest` 會 exit 64）。新版 CLI 出問題時用它；部署上一個 tag 回不到舊 CLI，那次 build 一樣讀主機。選項不會記住，下次部署沒帶就又跟主機。釘版期間 `patrol.sh` 會標出來，重跑 `deploy.sh`（含[含 migration 的版本](#含-migration-的版本)第 6 步）要保留指定版本就再帶同一個選項。呼叫端 shell 的 `CLAUDE_CODE_VERSION`、`CODEX_VERSION` 不採用。主機沒裝 codex（例如 Windows 備援機）時也用 `--codex-version` 指定。
- 用到的版本與來源（`host` 或 `option`）記在部署記錄與輸出 JSON 的 `cli_versions`，以及 #1 留言。image 實際裝的版本用 `docker compose -p stock-lab exec scheduler claude --version`（`codex --version`）讀回。
- `patrol.sh` 每次印一行 `CLI 版本：claude 容器 …／主機 …；codex 容器 …／主機 …`，不同時加「不一致」與重新部署的提示；`deploy.json` 記的來源是 `option` 的那個改標「指定版本（部署時用選項）」，不提示重新部署，免得照提示做把回退蓋掉。容器端讀的是兩個套件的 `package.json`，不啟動 CLI。scheduler 不在、讀不到或 docker 5 秒沒有回答時印「讀不到」與原因；只印，不影響名額與 exit 碼，要不要重新部署由統籌決定。換版後讀回下一輪新聞判讀的狀態與 `llm_model`，壞了就用上面的選項回退。

下列任一情況拒絕並 exit 1，發佈 checkout 的 HEAD、工作樹與 tag，以及 image、容器、volume 都不變（在 fetch 之後才發現的拒絕，會刪掉 fetch 新建的 tag ref；部署前就有的同名 tag 保留；DB revision 一項與 build 後再查的早上時段在 build 之後，只多出新 build 的 image）：

| 檢查 | 拒絕條件 |
| --- | --- |
| 工作樹 | 有未 commit 的改動（含未追蹤的檔；git 忽略的檔不算），或有 `index.lock`／`MERGE_HEAD` |
| CLI 版本（#1740） | 主機的 `claude` 或 `codex` 不在 PATH、`--version` 失敗或 30 秒沒有回答、印出的不是 `2.1.354 (Claude Code)`／`codex-cli 0.179.0` 這種格式，而且沒有用選項指定該 CLI 的版本。訊息寫出原因與要加的選項 |
| tag | `git ls-remote origin` 沒有這個 tag |
| CI | tag 所在 commit **自己的** CI（`gh run list --commit <sha> --workflow CI`）最新一次（run id 最大的，同時建立的 run 列出順序不定）不是 success：紅、執行中或沒有都拒絕。不要求是 master 的祖先（`release/v1` 的 commit 有自己的 CI） |
| 排程 | volume 的 `locks/` 的 daily、news、watchdog、statements 鎖（[daily／news 工作的註冊與管理](ops/platform/windows.md#dailynews-工作的註冊與管理)，與 job 同一套檔案鎖）有任一被持有（statements 是每天 09:10 的季報 job，#1643）。四把鎖由 `docker exec` 在該 project 一個執行中、掛著 volume 的容器內以 `worker.job lock --keep-stdin` 取得：scheduler 優先，沒有時用 api 或 `compose run` 的臨時容器（手動跑的 job 也在這裡被擋下）。鎖持有到新容器起來、讀回完成（`deploy.sh` 關閉 stdin 或中途結束就釋放）；job 在這段時間起跑會記 `already_running`。舊容器被 `up` 換掉時鎖隨它釋放，新 scheduler 只在下一個觸發時間才跑 job。api、scheduler 都沒在執行時沒有 job 能持有鎖，不取鎖（輸出 `"locks": "none"`） |
| 早上時段（#1618） | 台北交易日 08:10:00～08:50:00（兩端都拒絕；08:09:59、08:50:01 照常）：早上的名單與通知在這段跑（adr 08:11、night 08:15、preopen 08:20、premarket-ai／ai-list／ai-short 08:21、notify 08:45，[排程](ops/SCHEDULING.md)），這些 job 各拿自己的鎖（adr、night、preopen、premarket_ai、ai_list、ai_short、notify），都不是上一列的 daily、news、watchdog，鎖的檢查看不到它們，部署重建 scheduler 會把跑到一半的殺掉（12/16 08:45 的通知第一輪，#1603）。訊息寫出時段與下一個可部署時間（當天 08:50:01）。時間是主機時鐘換成台北時間；週一到週五落在時段內時，才在上一列拿鎖的同一個容器以 [`morning_window.py`](../tools/ops/morning_window.py) 讀 volume 裡 DB 的休市表（`trading_calendar_days`，判讀與 notify 相同：`worker.notify.is_trading_day`，沒標休市的平日是交易日），讀不到或 `DEPLOY_LOCK_WAIT`（預設 120）秒內沒有回答都當交易日；api、scheduler 都沒在執行時沒有 job 會被殺，不查。build 要幾分鐘，所以寫部署記錄、換任何容器之前再查一次（像 DB revision 一樣退回發佈 checkout、留下新 image；這一次讀不到時間或讀不懂檢查結果也一樣走這條，不 exit 2）。時段寫死在 `morning_window.py`，不跟排程連動；早上的 job 改時刻、移出時段時 `test_deploy_window.py` 會紅，要同步改這裡與該檔。沒有旁路選項：要部署就等 08:50:01。`DEPLOY_NOW`（含時區的 ISO 時間）只是測試時鐘（測試與 `deploy_smoke.sh` 用），有設時 stderr 印出它，正式部署不設 |
| 版本 | tag 早於 #340（tag 的 `docker-compose.yml` 沒有 `STOCK_RELEASE_TAG`）：那一版的 image 不帶 tag，部署後無法核對跑的版本。早於 #314 的 tag 也屬於這種 |
| DB revision（#456） | build 之後、換任何容器之前，新 backend image 的臨時容器（`docker run --rm --network none`，volume 以 `:ro` 唯讀掛載，[`db_revision.py`](../tools/ops/db_revision.py) 經 stdin 傳入）以 `mode=ro` 讀 volume 裡 DB 的 `alembic_version`，與該 image 的 alembic head（`app/migration_revisions.py` 最後一個）比對，不相同就拒絕。**落後**（DB 的 revision 在 tag 的 chain 裡但較舊）：訊息寫出兩個 revision，stderr 印出開維護模式（scheduler 是 #468 以前的 image 時改為停 scheduler）、備份、換 tag 與 `init-db` 的命令，照[含 migration 的版本](#含-migration-的版本)做完再以同一個 tag 重跑。**超前**（DB 的 revision 不在 tag 的 chain 裡，例如部署回舊 tag）：照[版本回退](#版本回退)。沒有 `<project>_stock-data` volume（先查，`docker run -v` 會建出空的）、volume 裡沒有 `stock.db`、`alembic_version` 不是恰好一列也拒絕。輸出的 JSON 多 `db_revision`、`head` 兩欄。腳本不跑 `init-db`、不寫 DB。這一項拒絕時剛 build 的 image 留著（之後的 build 走快取），發佈 checkout 退回部署前的 HEAD（原本在 branch 上就回到該 branch），fetch 新建的 tag ref 刪掉 |

全部通過後依序：fetch 該 tag（本機已有同名但指向別處的 tag 時 fetch 失敗，拒絕）→ `git checkout <tag>`（detached HEAD）並讀回 HEAD → `docker compose build`（上面的兩個 CLI 版本、`STOCK_RELEASE_TAG=<tag>`、`STOCK_GIT_HEAD=<該 commit>`，image 內的 `STOCK_IMAGE_TAG`／`STOCK_GIT_HEAD` 就是這兩個）→ 以新 image 唯讀比對 DB revision（上表最後一列）→ 再查一次早上時段 → 在新 image 的臨時容器把部署記錄寫進 volume → `docker compose up -d --no-build --force-recreate --wait`（三個容器都重建：同一個 tag 重 build 後 tag 會指到新的 image，內容沒變的 web 不強制重建就會留在舊的，下一步核對不過，#1740）→ 讀回三個服務跑的都是該 tag 的 image、新 scheduler 自己的版本核對（`watchdog_helper.py deploy-image`）是 ok → 在新 scheduler 跑 `maintenance off --only-manual`，關掉手動開的維護模式，結果補寫進部署記錄的 `maintenance`（#468）→ 釋放鎖 → 刪舊版 image（下段）→ 主機清理（[`sweep.sh`](../tools/ops/sweep.sh)，[本機路徑「主機清理」](ops/LOCAL.md#主機清理)）→ 在 #1 留言。macOS 主機裝了事件 monitor 的主機 runner 時（[MONITOR「主機 runner」](ops/MONITOR.md)，#1509），它跑的是發佈 checkout 的 `tools/ops`：checkout 換 tag 後，常駐的 monitor 在下一輪之前記 `code_changed` 結束，launchd 一兩分鐘內重起成新版，部署不必另外操作；`bash tools/ops/monitor_runner.sh status` 可確認。

**舊版 image**（#941）：部署核對通過後，`<project>-backend`／`<project>-web` 只留這次部署的 tag 與上一版（回退用：部署前 scheduler 跑的 tag，沒有 scheduler 時看 api；不知道或跟這次同一個 tag 時，留其餘 tag 裡最新 build 的那個），其餘 tag 以 `repository:tag` 刪除、不加 `-f`；任何容器（含已停止的）在用的、名稱是任務的 tag（`t<issue>`、`task-<issue>`，由結案與主機清理處理）、其他 repository 與 base image 都不動。結果在輸出 JSON 的 `release_images`（`release_image_removed`／`release_image_kept`／`release_image_failed`），主機清理的 JSON 在 `sweep`；刪不掉或清理失敗只記在這兩欄，部署照樣成立（exit 0）。拒絕或失敗（exit 1、3）的部署不刪 image、不跑主機清理。

**部署記錄**在 volume 的 `/data/logs/deploy.json`（`<project>_stock-data`），每次部署覆寫，歷史在 #1 留言；寫的時候舊 scheduler 的看門狗鎖仍被持有，看門狗不會讀到一半：

```json
{"tag": "v1.1.0", "HEAD": "<完整 SHA>", "image": "stock-lab-backend:v1.1.0", "web_image": "stock-lab-web:v1.1.0", "previous_image": "<部署前 scheduler 的 image，沒有為 null>", "deployed_at": "2026-11-03T02:00:00Z", "operator": "<--operator>", "project": "stock-lab", "checkout": "<發佈 checkout>", "cli_versions": {"claude_code": {"version": "2.1.354", "source": "host"}, "codex": {"version": "0.179.0", "source": "host"}}, "maintenance": "none"}
```

`maintenance`（#468）是新容器核對通過後，`deploy.sh` 對手動維護模式做了什麼：`turned_off`（[含 migration 的版本](#含-migration-的版本)第 1 步手動開的，已關掉）、`none`（沒開）、`kept_command_held`（回補或回測持有，不動）、`failed`（關不掉；部署照樣成立，看門狗 12 小時後提醒）。這一欄在 `compose up` 之後才補寫，所以 `up` 或讀回失敗的部署記錄沒有它。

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

| exit | 意義與處置 |
| --- | --- |
| 0 | 已部署並留言 |
| 1 | 拒絕，容器、volume 與發佈 checkout 都沒變（DB revision 或 build 後的早上時段拒絕時多了新 build 的 image）；依訊息處理後再跑 |
| 3 | checkout 已開始後某一步失敗。寫記錄之前（checkout、build）：容器仍跑前一版，記錄也是前一版的；寫記錄之後（`up`、讀回）：看門狗會回報 scheduler 的 image 與記錄不符。修好原因後以同一個 tag 再跑 |
| 4 | 已部署、記錄已寫，只有 #1 留言失敗：手動補留言 |
| 2、64 | 環境或參數錯誤，沒有動作：找不到 docker、Docker Desktop（macOS 是 OrbStack）沒開；拿鎖的容器 120 秒內沒有回應；拿鎖的容器是 #340 之前的 image，它的 `worker.job` 不認得 `--keep-stdin`：先 `docker compose -p <project> stop` 停掉舊容器再部署（#342 切換時若已有舊的 scheduler 或 api 在跑也一樣）；`DEPLOY_NOW` 不是含時區的 ISO 時間（64）；`--claude-code-version`、`--codex-version` 不是完整版本號（64） |

## 含 migration 的版本

tag 的 Alembic head（`backend/app/migration_revisions.py` 的最後一個）比正式 DB 的 `alembic_version` 新時，要先用**新 tag 的程式**升級 DB，再跑 `deploy.sh`（例如 0024，[#462](https://github.com/YiCheng0608/stock-lab/issues/462)）；順序是 SETUP 的[安全升級與復原順序](ops/SETUP.md#安全升級與復原順序)（備份、`init-db`、驗證），下面是它在正式 compose project 的寫法。原因有兩個：

- api 的 readiness 只接受 current head，DB 落後時新 api 拒絕啟動。`v1.2.0` 第一次部署就是這樣失敗的：`up` 換掉 scheduler 與 web 之後 api 才起不來。現在 `deploy.sh` 在 build 之後、換任何容器之前比對 DB revision 與 tag 的 head，落後就拒絕（[#456](https://github.com/YiCheng0608/stock-lab/issues/456)，上節表格的「DB revision」），所有容器仍跑前一版。
- 正式環境跑著的舊 image 不認得新 revision，用它跑 `init-db` 只會停在舊 head。

`deploy.sh` 只擋下、不升級：備份與 `init-db` 仍是人工步驟，在 master 管理 checkout 的 bash（Windows 是 Git Bash）依序執行（`deploy.sh` 拒絕時在 stderr 印出第 1～4 步填好 tag、project 與發佈 checkout 的命令）。daily、news 沒在執行就可以開始，不另等時段；但維護模式期間到點的 daily、news 會被跳過，所以估計會跨過 21:30 的 daily 時，等它跑完再開始。

```bash
# 換值：TAG＝要部署的 tag；P＝正式 compose project；R＝發佈 checkout；B＝備份目錄（docs/ops/LOCAL.md）
TAG=v1.3.0 P=stock-lab
PWD_CMD=pwd; case "$(uname -s)" in MINGW*|MSYS*) PWD_CMD="pwd -W" ;; esac   # Git Bash 要 C:/… 寫法給 docker -v
R="$(cd ~/stock-lab-release && $PWD_CMD)"
B="$(cd ~ && $PWD_CMD)/stock-lab-backups/pre-$TAG-$(date +%Y%m%d)"
TOOLS="$($PWD_CMD)/tools/ops"; mkdir -p "$B"
OLD="$(docker inspect -f '{{.Config.Image}}' "$P-api-1")"   # 目前跑的 image，例如 stock-lab-backend:v1.2.0
unset WEB_PORT API_PORT STOCK_ENV_FILE   # 同 deploy.sh：不沿用 smoke 留下的設定
export MSYS_NO_PATHCONV=1   # Windows：否則 Git Bash 會改寫 -v 的容器路徑；macOS 沒有作用

# 1. 維護模式：daily 與 news 停下，看門狗與 monitor 照常；api 照常服務舊版頁面。
#    status 的 running_jobs 要是 []，不是就等那個 job 跑完再查。scheduler 是 #468 以前的
#    image（v1.2.3 以前）時沒有這個命令（invalid choice），改用 docker compose -p "$P" stop scheduler
docker compose -p "$P" exec scheduler python -m worker.cli maintenance on --reason "$TAG"
docker compose -p "$P" exec scheduler python -m worker.cli maintenance status

# 2. 備份（唯讀連線，含 WAL）。舊的部署前備份先留著，第 2b 步才刪（下面「部署前備份只留一份，先做新的再刪舊的」）。
#    輸出的 alembic_version 是 DB 目前的 revision，quick_check 是 ok。
#    api 開著 DB 時 source_open 應是 ro；沒有連線開著、volume 裡沒有 -wal／-shm 時，copy_db.py
#    以 immutable 開主檔，source_open 是 immutable（#486，docs/ops/LOCAL.md「取正式 DB 的唯讀
#    副本」）；exit 1 說有 -wal 或 -journal 時，先讓 api 開一次 DB（打任一個 API）再重跑
#    第一行先看主機空間，不夠先清，仍不夠就停在這裡（#1760，docs/ops/LOCAL.md「磁碟不足自動清理」）
bash "$TOOLS/disk_guard.sh" need --copy-of /data/stock.db --to host && \
docker run --rm --network none -v "${P}_stock-data":/data:ro -v "$B":/out \
  -v "$TOOLS/copy_db.py":/t/copy_db.py:ro "$OLD" python /t/copy_db.py --src /data/stock.db --dest /out
# 2a. 壓縮存放（下面「部署前備份壓縮存放」）：先記未壓縮檔的 sha256 與大小，再壓縮（zstd 寫完才刪原檔），
#     驗壓縮檔、解壓後比對 sha256；最後一行印 sha-ok 才算備份完成，沒印就停在這裡、不跑第 4 步
printf '%s  stock.db\nsize %s\n' "$(shasum -a 256 < "$B/stock.db" | cut -c1-64)" "$(wc -c < "$B/stock.db" | tr -d ' ')" > "$B/stock.db.sha256"
zstd -3 -T0 -q --rm "$B/stock.db" -o "$B/stock.db.zst" && zstd -t -q "$B/stock.db.zst" && \
  test "$(zstd -d -c -q "$B/stock.db.zst" | shasum -a 256 | cut -c1-64)" = "$(head -1 "$B/stock.db.sha256" | cut -c1-64)" && echo sha-ok
chflags uchg "$B/stock.db.zst" "$B/stock.db.sha256"   # macOS；防誤刪
# 2b. 第 2a 步印出 sha-ok 之後才刪舊的那一份：列出備份目錄的部署前備份，$B 以外的就是舊的；
#     目錄名照列出的抄成字面路徑再刪（不用變數拼 rm 的路徑）
ls -d "$(dirname "$B")"/pre-*
chflags -R nouchg ~/stock-lab-backups/<舊的目錄名> && rm -r ~/stock-lab-backups/<舊的目錄名>

# 3. 發佈 checkout 換成新 tag，以新 tag 的程式 build backend image。`$TAG` 後面緊接冒號時寫成 `${TAG}`：
#    zsh（macOS 預設）會把 `$TAG:r`、`$TAG:t` 這類寫法當成修飾字展開，fetch 會找不到 tag
git -C "$R" fetch --quiet --no-tags origin "refs/tags/${TAG}:refs/tags/${TAG}"
git -C "$R" -c advice.detachedHead=false checkout --quiet "refs/tags/$TAG"
git -C "$R" show "${TAG}:backend/app/migration_revisions.py" | grep -o '"0[0-9]*_[a-z_]*"' | tail -1   # tag 的 head
#    兩個 CLI 版本要和第 6 步的 deploy.sh 相同，那次 build 才走快取（上節「CLI 版本」；Windows 的
#    python3.12 寫 python）。釘版時 CV、XV 直接寫指定的版本，第 6 步帶同樣的選項。讀不到版本就停在這裡
CV="$(python3.12 "$TOOLS/cli_versions.py" host claude)" && XV="$(python3.12 "$TOOLS/cli_versions.py" host codex)" && \
  (cd "$R" && STOCK_RELEASE_TAG="$TAG" STOCK_GIT_HEAD="$(git rev-parse HEAD)" docker compose -p "$P" build \
    --build-arg "CLAUDE_CODE_VERSION=$CV" --build-arg "CODEX_VERSION=$XV" api)

# 4. 以新 image 升級正式 DB（臨時容器；正在跑的舊 api 不受影響）
(cd "$R" && STOCK_RELEASE_TAG="$TAG" docker compose -p "$P" run --rm --no-deps api python -m worker.cli init-db)

# 5. 驗證：revision 是 tag 的 head，integrity 是 ok，foreign key 沒有違反
(cd "$R" && STOCK_RELEASE_TAG="$TAG" docker compose -p "$P" run --rm --no-deps api python -c "import sqlite3; c = sqlite3.connect('/data/stock.db'); print(c.execute('select version_num from alembic_version').fetchall(), c.execute('pragma integrity_check').fetchall(), c.execute('pragma foreign_key_check').fetchall())")

# 6. 部署（見上節；backend 的 build 走第 3 步的快取，主機 CLI 在這之間更新過就只重跑 npm 那幾層；up 會連同 scheduler 一起換成新 tag 並啟動）。換完容器、核對都通過後，
#    deploy.sh 自己關掉第 1 步手動開的維護模式（部署記錄的 maintenance 是 turned_off；21:30 後部署的，
#    serve 解除時立即補跑當日 daily）。部署失敗時維護模式留著，看門狗 12 小時後提醒
bash tools/ops/deploy.sh "$TAG" --operator "<誰，依據的 #1 留言>"
```

- **第 1 步用維護模式就夠**（#468）：維護模式中 serve 啟動的程序都不寫 `stock.db`。daily、news 只記日誌、不啟動 worker（連 skipped run 列也不寫）；看門狗以 `mode=ro`、`query_only` 讀 DB，DB 是 WAL，讀取不擋 `init-db` 的寫入；monitor 不開 DB（[維護模式](ops/SCHEDULING.md#維護模式)的「serve 不寫 DB 的範圍」）。開啟前就在跑的 job 由 `status` 的 `running_jobs` 看出來，所以要等它是 `[]`。手動開的維護模式沒有心跳、不會逾時解除，由第 6 步的 `deploy.sh` 關掉；作業持有的（例如同時在跑的回補）`deploy.sh` 不動，記 `kept_command_held`。好處是看門狗與 monitor 不停，部署期間的留言與 CI 事件照常喚醒統籌。`v1.2.1` 部署前是在 scheduler 停止的狀態下跑 `init-db`；正式 scheduler 還是 #468 以前的 image 時照那樣做。
- **時間**：`init-db` 會先做遷移前的 schema 檢查。0023 → 0024 在正式副本上約 4 分鐘（238.5 s，建 index 本身不到 1 秒）；0025 → 0026 約 1 分 40 秒（98.9 s，含回補 15,614 筆 `events.updated_at`，[#476](https://github.com/YiCheng0608/stock-lab/issues/476)）；0026 → 0027 約 2 分 16 秒（136 s，2026-11-05 副本 3.0 GB，只建空表 `emerging_issuers`，[#512](https://github.com/YiCheng0608/stock-lab/issues/512)；名冊要等升級後第一次 collect 才有資料，在那之前興櫃候選照「查無」隱藏）。這段時間 api 照常服務。
  - 2026-12-21 在 5.94 GB 的正式副本上，`init-db` 0081 → 0082（只建空表 `workbench_flows`，[#1717](https://github.com/YiCheng0608/stock-lab/issues/1717)）花 1,487 秒（約 25 分鐘），幾乎都花在 `alembic/env.py` 遷移前後兩次整庫 `integrity_check`；這段時間會隨 DB 變大而變長，排部署時段時要算進去。
- **部署後的補算**（#476 起）：第 6 步完成後，在新的 api 容器跑以下命令，`action-tiers` 放最後。`news-project` 與 `action-tiers` 不跑也不會錯，只是第一個開新聞頁（`news-project`）或行動頁（`action-tiers`）的人要等即時計算；首頁與 dashboard 的 GET 不補投影（#1665），投影落後時要等下一個寫入路徑或新聞 GET：
  - `docker compose -p "$P" exec api python -m worker.cli news-project`：tag 改了投影規則（`NEWS_PROJECTION_VERSION`），或第一次部署含 #476 的版本時跑。
  - **tag 改了 `STRATEGY_LEVELS_VERSION` 時**（例如 #925 的 `strategy_levels_v2`），要對每個有舊版本列的訊號日跑 `strategy-levels`：
    - 為什麼要補：個股頁策略總表、候選的 `entry_plan` 與 action tier 的接近成立只讀現行版本的列。不補的話，任何舊日期的策略總表都寫「這個資料日的條件明細尚未產生」，`/api/candidates?date=<舊日>` 的 `entry_plan` 是 null。
    - 命令：先以唯讀連線列出日期，再逐日跑。
      ```bash
      for d in $(docker compose -p "$P" exec -T api python -c "import sqlite3; from app.domain import STRATEGY_LEVELS_VERSION as v; c = sqlite3.connect('file:/data/stock.db?mode=ro', uri=True); print(*[d for (d,) in c.execute('select distinct s.signal_date from strategy_levels l join signals s on s.id = l.signal_id where l.levels_version <> ? order by 1', (v,))])"); do
        docker compose -p "$P" exec -T api python -m worker.cli strategy-levels --date "$d" || break
      done
      ```
    - 費時：每天約 9 秒，含程序啟動（[CLI](ops/CLI.md#現有-worker-cli) 的實測），總共約天數 × 9 秒。
    - 為什麼可以重算：同日重跑冪等，只讀已存的資料，不改 `signals`，舊版本的列不動（[strategy_levels](spec/strategy_levels.md)）。`strategy_levels_v2` 只換升降單位表，而 2027-07-05 以前的隔日取整和 v1 相同。新列與舊列不同，只會出在事後才存入的資料上，例如 T 之後才存的公司行動。
  - `docker compose -p "$P" exec api python -m worker.cli workbench-flow --since <起日>`：第一次部署含 [#1717](https://github.com/YiCheng0608/stock-lab/issues/1717) 的版本時跑，或 tag 升了 `WORKBENCH_VERSION` 時跑，把選股工作台族群資金流存進 `workbench_flows`。不跑也不會錯，沒存的日子端點照現算（`source=computed`），只是比較慢（[選股工作台族群資金流](ops/SCHEDULING.md#選股工作台族群資金流)）。每天約 1.6 秒。
  - `docker compose -p "$P" exec api python -m worker.cli rank-snapshot --backfill`：第一次部署含 [#1848](https://github.com/YiCheng0608/stock-lab/issues/1848) 的版本時跑一次。先核對列出的依據與前 5 名，和該 PR 在正式 DB 副本上的輸出一致，才加 `--apply` 寫入；列為 `still_open` 的日子還沒截止，另跑 `rank-snapshot --date <日>`。寫入後不能改也不能刪（[當晚名次的存檔](ops/SCHEDULING.md#當晚名次的存檔)）。
  - `docker compose -p "$P" exec api python -m worker.cli action-tiers`：預算最新官方日的 action tier。之後由 daily 的 action_tiers 步驟寫入（[action tier 預算與新聞投影](ops/SCHEDULING.md#action-tier-預算與新聞投影)）。
- **`deploy.sh` 不會因為前面幾步拒絕**：發佈 checkout 停在同一個 tag，工作樹乾淨；本機已有的同名 tag 指向同一個 commit，fetch 照常通過；維護模式下 scheduler 照常在跑，`deploy.sh` 在它裡面取鎖（第 1 步停了 scheduler 時改在 api 容器）；第 4 步之後 DB 已在 tag 的 head，revision 比對通過。新 scheduler 起來時標記檔還在，所以它不在啟動時補跑 daily；`deploy.sh` 關掉維護模式後，serve 在一分鐘內偵測到解除，需要時補跑。
- **第 6 步完成前不要關維護模式，也不要再啟動舊的 scheduler**：舊 scheduler 的 daily 起跑時會用自己的程式跑 `init_db`。舊 image 不認得新 revision，會失敗。第 6 步被拒絕或失敗時，修好原因後以同一個 tag 重跑 `deploy.sh`；要放棄這個版本，就照[版本回退](#版本回退)從第 2 步的備份還原。
- `docker compose ... run` 用的是發佈 checkout 的 `.env`，跟 `deploy.sh` 相同；指令裡不要印出環境變數（[本機檢查](WORKFLOW.md#本機檢查)的 env file 規則）。
- **部署前備份只留一份，先做新的再刪舊的**：第 2 步做新的壓縮備份，第 2a 步印出 `sha-ok` 之後，第 2b 步才由統籌刪掉備份目錄裡前一份部署前備份（`pre-<tag>-<YYYYMMDD>`），不另問使用者。
  - 依據：使用者 2026-12-05 決定只留最新一份（[#1 7436659140](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7436659140)）；2026-12-10 改回先做新的再刪舊的（[#1 7574022768](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7574022768)），取代 2026-12-09 的「先刪舊的再做新的」（[#1 7547569257](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7547569257)）。
  - 為什麼可以改回來：12-09 先刪是因為主機放不下兩份未壓縮的備份；壓縮後一份約 0.7 GB（下一條），新舊兩份同時在也放得下，而且沒有「刪了舊的、新的還沒好」的空窗。
  - 峰值空間：第 2a 步壓縮完成前，同時有未壓縮的 `stock.db`（正式 DB 的大小，2026-12-09 是 5.4 GB）、新的 `stock.db.zst` 與舊的一份 `.zst`（各約 0.7 GB），合計約 6.8 GB。開始前先看主機可用空間（`df -h ~`）。
  - 第 2 步沒有成功（`quick_check` 不是 `ok`、複製失敗，或第 2a 步沒有印出 `sha-ok`）就不刪舊的、不跑第 4 步，維護模式留著，在 #1 留言。
  - 只限 `pre-<tag>-` 開頭的部署前備份；其他手動備份（[安全升級與復原順序](ops/SETUP.md#安全升級與復原順序)那種）照舊先問使用者再刪。
  - 備份帶 macOS `uchg` 旗標時，先 `chflags -R nouchg <目錄>` 再刪。
  - 部署完成後，在部署那張單讀回備份目錄剩下哪幾份與主機可用空間。
  - 所以[版本回退](#版本回退)從備份還原，只能退到最近一次含 migration 的版本之前。
- **部署前備份壓縮存放**（[#1434](https://github.com/YiCheng0608/stock-lab/issues/1434) 決定 [7573806180](https://github.com/YiCheng0608/stock-lab/issues/1434#issuecomment-7573806180)）：第 2a 步把 `copy_db.py` 的 `stock.db` 換成 `stock.db.zst`，旁邊的 `stock.db.sha256` 第一行是未壓縮檔的 sha256、第二行是原大小（`size <位元組>`）。2026-12-10 統籌就地壓縮的 `pre-v1.2.109-20261209` 第二行格式不同（`# size 5375291392 bytes; …`，[#1434 7574073933](https://github.com/YiCheng0608/stock-lab/issues/1434#issuecomment-7574073933)）；比對與還原只讀第一行，不受影響，下一次部署照本文的格式做。
  - 為什麼：2026-12-09 的備份 5,375,291,392 B，`zstd -3 -T0` 後 681,895,386 B（12.7%），壓縮 10 秒；壓縮再解壓 12 秒，sha256 與原檔相同（[#1434 AC-3](https://github.com/YiCheng0608/stock-lab/issues/1434#issuecomment-7573017013)）。主機只留一份時省約 4.4 GiB。
  - 驗證：第 2a 步的解壓比對就是還原驗證，結果（`sha-ok`、壓縮檔大小）寫進部署那張單的讀回。不必真的還原到 volume。
  - 工具：macOS 的 `zstd` 是 MacPorts 的（`/opt/local/bin`）、`shasum` 是系統內建；Windows 主機要另裝 `zstd`。
  - 刪舊備份（上一條）刪的是整個 `pre-<tag>-<YYYYMMDD>` 目錄，`.zst` 與 `.sha256` 一起；`deploy.sh` 落後時在 stderr 印的命令只到 `copy_db.py`，第 2a 步照本文做。

## 版本回退

若啟用過 [SQLite JSON 分階段壓縮](ops/CLI.md#sqlite-json-分階段壓縮)，回退至不支援讀取壓縮列的版本前，先依[停用與回退](ops/CLI.md#停用與回退)還原所有壓縮欄位。即使 Alembic 版本相同也要檢查。

以 `deploy.sh <前一個 tag>` 部署回去，檢查與記錄相同；上一版的 image 部署後會留著（[部署](#部署)的「舊版 image」），但 `deploy.sh` 照樣讀主機的 CLI 版本：主機在兩次部署之間更新過 CLI，就會用新的 CLI 重 build，不是那個留著的 image。要沿用它（連同當時的 CLI），加上那次部署記的兩個版本：`--claude-code-version <X.Y.Z> --codex-version <X.Y.Z>`，值在該次部署的 #1 留言（`deploy.json` 只有最近一次部署的）；#1740 以前的部署沒有記，版本是那個 tag 的 `backend/Dockerfile` 的預設值。更早的版本 image 已刪，要重新 build。資料庫 migration 不會跟著退：升級含 migration 的版本前照 [安全升級與復原順序](ops/SETUP.md#安全升級與復原順序) 先備份，回退時一併處理。DB 升到新 revision 之後，前一個 tag 的 api 會被 readiness 拒絕（它只接受自己的 head），daily 也無法執行（例如 0024 之後退回 `v1.2.0`）。所以要回退到 migration 之前的版本，只能先停 scheduler 與 api，用[含 migration 的版本](#含-migration-的版本)第 2 步的備份換回 volume 裡的 `stock.db`，再部署舊 tag；備份之後寫入的資料會遺失，要回補。

備份是壓縮存放的（`stock.db.zst`），串流解壓進 volume，主機不必先解出一份 DB 大小的檔；volume 裡要有一份 DB 大小的可用空間：

```bash
# 換值：P、B 同「含 migration 的版本」；IMG＝要部署回去的舊 tag 的 backend image（例如 stock-lab-backend:v1.2.108）
docker compose -p "$P" stop scheduler api
# 1. 解壓成 volume 裡的新檔名，容器內算 sha256；印出的值要等於下一行（備份時記的未壓縮檔 sha256）
zstd -d -c -q "$B/stock.db.zst" | docker run -i --rm --network none -v "${P}_stock-data":/data "$IMG" sh -c 'cat > /data/stock.db.restore && sha256sum /data/stock.db.restore' | cut -c1-64
head -1 "$B/stock.db.sha256" | cut -c1-64
# 2. quick_check 要是 ok（immutable 開，不建 -wal／-shm）
docker run --rm --network none -v "${P}_stock-data":/data "$IMG" python -c "import sqlite3; print(sqlite3.connect('file:/data/stock.db.restore?immutable=1', uri=True).execute('pragma quick_check').fetchone()[0])"
# 3. 前兩步都通過才換檔。舊 DB 的 -wal／-shm／-journal 任一個還在就印 leftover、exit 1、不換：換了會被套到還原的 DB 上，先查為什麼沒關乾淨
docker run --rm --network none -v "${P}_stock-data":/data "$IMG" sh -c 'for f in /data/stock.db-wal /data/stock.db-shm /data/stock.db-journal; do if [ -e "$f" ]; then echo "leftover: $f"; exit 1; fi; done; mv /data/stock.db.restore /data/stock.db'
```

- 為什麼連 api 也停：api 開著 DB 就有 `-wal`、`-shm`，換檔後新 DB 會讀到舊 DB 的 WAL。api 與 scheduler 正常停止時 SQLite 會把 WAL 寫回並刪掉這兩個檔。
- 這三步在 2026-12-10 用 1 MB 的 WAL DB 在暫存 volume 實跑過：解壓後 sha256 相同、`quick_check` 是 `ok`、換檔後 `integrity_check` 是 `ok`（[#1434](https://github.com/YiCheng0608/stock-lab/issues/1434)）。第 3 步另實跑兩種情況：只留 `stock.db-wal` 時印 `leftover: /data/stock.db-wal`、exit 1、沒換檔；沒有殘留時換檔（[PR #1441](https://github.com/YiCheng0608/stock-lab/pull/1441) review）。不能用 `ls 三個檔 && … || mv`：三個檔有一個不存在 `ls` 就非 0，殘留的 `-wal` 會被略過。還沒在正式 DB 上做過。
- 改成壓縮以前做的備份（目錄裡是未壓縮的 `stock.db`、沒有 `.zst`）：第 1 步把 `zstd -d -c -q "$B/stock.db.zst"` 換成 `cat "$B/stock.db"`，印出的 sha256 改和主機上 `shasum -a 256 "$B/stock.db"` 比。

### 回退到 raw 壓縮存放以前的版本（#1439）

含 [#1439](https://github.com/YiCheng0608/stock-lab/issues/1439) 的版本把新抓的 raw 存成 `<sha256>.json.gz`，舊檔之後也由 [`raw_compress.py`](../tools/ops/raw_compress.py) 轉成 `.json.gz`；`raw_payloads.payload_path` 仍記 `<sha256>.json`。之前的版本只讀未壓縮的 `<sha256>.json`，部署回去後所有 `.json.gz` 都當成檔案不存在：

- **daily**：標的狀態同步判斷久未交易時讀最近 60 個交易日的行情表 raw，讀不到的計入 `unreadable_quote_tables`，那個交易所的停牌判定變成 `unverifiable`、不改狀態。同一個 run 重抓同內容時，引用的舊檔被當成不存在而以未壓縮檔寫回，不影響當天結果。回退後新抓的 raw 照舊版存成未壓縮檔，讀得到。
- **api**：`/api/coverage` 以 raw 核對 TAIEX 交易日時，讀不到的 raw 被略過，那些日子算未核實。
- **工具**：`tools/audit/raw_files.py` 把它們列成 `missing`（exit 1），`audit.py` 用到 raw 的項目記無法判定；`tools/ops/data_check.py`（經 `instruments repair` 的讀法）讀不到存檔。
- **重讀、回補與修復**（讀已存 raw、0 請求的命令，例如 `instruments repair`、`industry repair`、`chips revise`、`margin-lists`、`no-trade-days`、`trade-count reread`、`events reread`、`decisions backfill`、`valuation backfill --reapply`、`fund-holdings reread`，以及 `tools/research/industry_members.py`、`news_full_name_aliases.py`；讀 raw 的完整清單見 [#1434 AC-2 回報](https://github.com/YiCheng0608/stock-lab/issues/1434#issuecomment-7573009184)）：讀到 `.json.gz` 的那一份以檔案不存在失敗，或計入讀不到。

**處理**：能不退就不退到這個版本以前；非退不可時，先在該 volume 把 `.json.gz` 解回未壓縮檔，再部署舊 tag。`gunzip` 解出的是同名去掉 `.gz` 的 `<sha256>.json`，內容就是 SHA-256 對得上的原檔，解完刪 `.gz`；volume 要有解壓後大小的可用空間（正式 raw 約 3.6 GB、研究約 18 GB，2026-12-10）。在維護模式或停 scheduler 時做：

```bash
# 換值：P 同「含 migration 的版本」；IMG＝任一個 backend image（裡面有 gzip）
docker run --rm --network none -v "${P}_stock-data":/data "$IMG" \
  sh -c 'find /data/raw -name "*.json.gz" -exec gunzip {} +'
```

2026-12-10 在任務 volume 上，以正式 volume 的 7 個 raw 轉成 `.json.gz` 後實跑這一行：沒有留下 `.gz`，7 個 `<sha256>.json` 的 SHA-256 都等於檔名（#1439）。還沒在正式 volume 上做過。

## V1 發佈隔離（歷史）

**已結束，只留作紀錄**：G7 窗口於 2026-11-02 結束（使用者確認 G7 通過，[ROADMAP 的 V1 已完成](ROADMAP.md#v1-已完成)），窗口結束三項記在 [#260](https://github.com/YiCheng0608/stock-lab/issues/260)；現行發佈一律照上面的[流程](#流程)，不再開進 `release/v1` 的 PR。`release/v1` branch、它的 ruleset 與 CI 對 `release/**` 的觸發仍在（[GUARDRAILS](GUARDRAILS.md)），`page_checks.py --g7` 也還在，只供重跑當時的 G7 證據。

以下是當時的做法（使用者 2026-10-26 決定，#288）：窗口期間工作排程器從發佈 checkout 執行，發佈 checkout 跟著 `release/v1`，排程起跑前 `git pull --ff-only`（#314 前的 job）。

- **兩條 branch**：排程窗口期間發佈 checkout 跟發佈 branch `release/v1`（[排程](ops/SCHEDULING.md)），master 照常合併 V1.1。`release/v1` 受 ruleset 保護（禁止刪除與強推、只經 PR 以 merge commit 合併、CI `required` 綠）。
- **V1 改動兩個 PR**：要進 V1 的改動（V1 milestone 的 Issue，含窗口中的修正）從同一條工作 branch 開兩個 PR，一個進 master、一個進 `release/v1`，兩個都要 CI 綠；工作 branch 只合併 `origin/release/v1`（不合併含 V1.1 的 master），進 master 的衝突在 master 那個 PR 解。`release/v1` 不合回 master，也不拿它當 PR 的 head（合併後會被自動刪 branch 設定刪掉）。每次進 `release/v1` 記在 G7 Issue。
- **真資料 verify** 在窗口的開頭與結尾各跑一次，兩次都用當時 `origin/release/v1` 的程式：worktree 從它建、不加 commit、不留未 commit 的改動（`page_checks.py --g7` 要求 HEAD 等於 `origin/release/v1`，不符合就拒跑）；人工檢查由另一個 session 依寫死的樣本判讀，整份證據再由另一個 session 獨立 review。
- **每日核對**記發佈 checkout 當時的 branch 與 HEAD（`git -C <發佈 checkout> rev-parse --abbrev-ref HEAD` 與 `--short HEAD`），證明窗口每天跑的是 `release/v1`。
- **窗口結束**（使用者確認 G7 後）：`git log origin/master..origin/release/v1 --no-merges` 必須為空（V1 改動都已在 master）；在排程閒置時把發佈 checkout 切回 master、依 master 的 lock 檔重裝 venv（下一次 daily 會升 V1.1 的 migration）；`release/v1` 最後一個 commit 打 `v1.0` tag。三項結果記在 G7 Issue。

窗口結束後到 Docker 切換（#342，2026-11-03 完成）之前，工作排程器仍從發佈 checkout 執行；之後排程改由 scheduler 容器執行，`deploy.sh` 部署 image。工作排程器已停用、不再當回退（[Windows 工作排程器](ops/platform/windows.md)，#677）。`v1.0` 早於 #340，`deploy.sh` 的版本檢查會拒絕它。
