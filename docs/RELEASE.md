<!-- owns: 發佈流程、發佈 tag、部署、版本回退、V1 發佈隔離 -->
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

3. **部署**：daily、news 沒在執行就部署，不另等時段；執行中就等那一輪跑完；台北 21:30～23:30 不 build 的規則（[統籌手冊](COORDINATOR.md#無人值守運作)「待辦隊列」）不限制部署（#1 [6637402243](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6637402243)；早上 08:10～08:50 由 `deploy.sh` 拒絕，見下節）。在 master 管理 checkout 執行 `bash tools/ops/deploy.sh v1.1.0 --operator "<誰，依據的 #1 留言>"`，見下節。tag 比正式 DB 多了 migration 時，先照[含 migration 的版本](#含-migration-的版本)用新 tag 的程式升級 DB，再跑 `deploy.sh`；沒升級就跑，`deploy.sh` 在 build 之後、換容器之前拒絕（[參考「deploy.sh 的拒絕條件」](ops/WORKFLOW_REFERENCE.md#deploysh-的拒絕條件)的「DB revision」）。

   **版本退化檢查**（[#1668](https://github.com/YiCheng0608/stock-lab/issues/1668) 決定 [7877527075](https://github.com/YiCheng0608/stock-lab/issues/1668#issuecomment-7877527075)，只報告、不擋發版）：這次的 tag 和上一個部署的 tag 之間改到 `backend/app/` 或 `frontend/` 時（`git diff --name-only <上一版> <新 tag> -- backend/app frontend` 有輸出），部署前在該版主 Issue 的任務 project（`task-<n>`）、正式 DB 唯讀副本上跑一次 `bench.py regress`（命令見 [PERF_TIMING「版本退化檢查」](ops/PERF_TIMING.md#版本退化檢查)，約 45～70 分鐘，避開台北 21:30～23:30，[放行](ops/COORDINATOR_REFERENCE.md#daily-時段的放行)後要能在 22:50 前跑完）。主機可用空間不到 12 GiB（副本加兩次 build）就不跑，在該版的部署留言寫「版本退化檢查：沒跑，主機可用空間 <x> GiB」；跑完照該節「跑完清掉」刪副本 volume 與兩個 `regress-*` tag 的 image。只改研究工具、文件或 `tools/` 的版本不跑。結果 `regress-<新 tag>.json` 複製到正式 volume 的 `/data/logs/perf/`（管理端「效能」頁讀），結論與退化表貼該版的主要 Issue。結論是退化（exit 1）時，統籌在該 Issue 留言判斷要不要回退或開修正單；不因此停止部署。exit 4 是工具失敗、沒有結論（不是退化）：留言寫原因，修好環境能重跑就重跑，不能就照沒跑處理。exit 5 是主機有別的容器在跑、等超過 `--load-wait` 沒量（#1699，不是退化）：在部署留言寫「版本退化檢查：沒跑，主機有別的負載」並附 stderr 列的容器名稱；負載結束後時間來得及就重跑。結果是「先後量」（新版有 migration，兩版沒辦法交錯量）時，退化表要對照量測時段的主機狀況判斷。
4. **讀回**：`deploy.sh` 輸出的 JSON 與 #1 留言；`docker compose -p stock-lab ps` 的 image 欄是 `stock-lab-backend:v1.1.0`／`stock-lab-web:v1.1.0`；下一次 daily 的 `schedule_runs.summary_json.runtime` 的 `image`／`head` 是該 tag 的 image 與 commit（[日誌與 run 記錄](ops/SCHEDULING.md#日誌與-run-記錄)）；看門狗的 `invariant_deploy_image` 不留言（[排程看門狗](ops/WATCHDOG.md)）。

## 部署

統籌在 `master` 管理 checkout 執行；內部步驟、參數與欄位在[流程與部署手冊參考](ops/WORKFLOW_REFERENCE.md)。

1. **先看能不能部署**：tag 所在 commit 自己的 CI 綠；daily、news 沒在執行（執行中就等那一輪跑完）；不在台北交易日 08:10:00～08:50:00。tag 多了 migration 時先做[含 migration 的版本](#含-migration-的版本)。
2. **執行**：

   ```text
   bash tools/ops/deploy.sh <tag> --operator "<誰，依據的 #1 留言>"
   ```

   - checkout tag、build、換容器、核對、寫部署記錄、關掉手動開的維護模式、刪舊版 image、主機清理與 #1 留言都由 `deploy.sh` 做。
   - 不在發佈 checkout 裡跑（腳本會拒絕）。容器在 `deploy.sh` 之外重建時，看門狗會在 #1 留言。
   - 演練、改埠、換 project 或 env file 時讀[參考「deploy.sh 的參數」](ops/WORKFLOW_REFERENCE.md#deploysh-的參數)。
3. **CLI 版本**：image 裝的 Claude Code 與 Codex 跟主機同一版（使用者 2026-12-22 決定 [7931439366](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7931439366)）。
   - 主機更新了 CLI、沒有新 tag 時，以目前的 tag 重跑 `deploy.sh`。
   - 換版後讀回下一輪新聞判讀的狀態與 `llm_model`，壞了就加 `--claude-code-version X.Y.Z` 或 `--codex-version X.Y.Z` 回退；部署上一個 tag 回不到舊 CLI。選項不會記住，釘版期間每次重跑都要再帶。
   - `patrol.sh` 標「不一致」、版本讀不到，或主機沒裝其中一個時讀[參考「CLI 版本的來源與釘版」](ops/WORKFLOW_REFERENCE.md#cli-版本的來源與釘版)。
4. **看 exit 碼**：

   | exit | 意義與處置 |
   | --- | --- |
   | 0 | 已部署並留言，做第 5 步 |
   | 1 | 拒絕，正在跑的容器與資料都沒變：依訊息處理後再跑。條件見下 |
   | 3 | checkout 已開始後某一步失敗：修好原因後以同一個 tag 再跑 |
   | 4 | 已部署、記錄已寫，只有 #1 留言失敗：手動補留言 |
   | 2、64 | 環境或參數錯誤，沒有動作：依訊息處理 |

   `deploy.sh` 以 exit 1 擋下的情況：

   - **工作樹**：發佈 checkout 有未 commit 的改動。
   - **CLI 版本**：主機的讀不到，也沒用選項指定。
   - **tag、CI、版本**：GitHub 上沒有這個 tag、它的 CI 不是 success，或 tag 早於 #340。
   - **排程**：daily、news、watchdog、statements 有任一在跑，等它跑完。
   - **早上時段**：沒有旁路選項，等到 08:50:01。
   - **DB revision**：DB 落後就照[含 migration 的版本](#含-migration-的版本)做完，再以同一個 tag 重跑；DB 超前就照[版本回退](#版本回退)。

   訊息看不懂時讀[參考「deploy.sh 的拒絕條件」](ops/WORKFLOW_REFERENCE.md#deploysh-的拒絕條件)；exit 2、3、64 查原因時讀[參考「deploy.sh 的 exit 碼」](ops/WORKFLOW_REFERENCE.md#deploysh-的-exit-碼)。
5. **讀回**：照[流程](#流程)第 4 步。輸出 JSON 的 `maintenance` 是 `failed` 時，手動開的維護模式沒關掉，部署照樣成立，看門狗 12 小時後提醒；`release_images`、`sweep` 有失敗不影響部署成立。欄位與 #1 留言的格式讀[參考「部署記錄」](ops/WORKFLOW_REFERENCE.md#部署記錄)，各步的順序與舊版 image 留哪些讀[參考「deploy.sh 的步驟」](ops/WORKFLOW_REFERENCE.md#deploysh-的步驟)。

## 含 migration 的版本

tag 的 Alembic head（`backend/app/migration_revisions.py` 的最後一個）比正式 DB 的 `alembic_version` 新時，要先用**新 tag 的程式**升級 DB，再跑 `deploy.sh`（例如 0024，[#462](https://github.com/YiCheng0608/stock-lab/issues/462)）；順序是 SETUP 的[安全升級與復原順序](ops/SETUP.md#安全升級與復原順序)（備份、`init-db`、驗證），下面是它在正式 compose project 的寫法。原因有兩個：

- api 的 readiness 只接受 current head，DB 落後時新 api 拒絕啟動。`v1.2.0` 第一次部署就是這樣失敗的：`up` 換掉 scheduler 與 web 之後 api 才起不來。現在 `deploy.sh` 在 build 之後、換任何容器之前比對 DB revision 與 tag 的 head，落後就拒絕（[#456](https://github.com/YiCheng0608/stock-lab/issues/456)，[參考「deploy.sh 的拒絕條件」](ops/WORKFLOW_REFERENCE.md#deploysh-的拒絕條件)的「DB revision」），所有容器仍跑前一版。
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
  - `docker compose -p "$P" exec api python -m worker.cli news-project`：tag 改了投影規則（`NEWS_PROJECTION_VERSION`）或 GET 比對的內容（例如 [#1869](https://github.com/YiCheng0608/stock-lab/issues/1869) 起群組與成員只算啟用的），或第一次部署含 #476 的版本、含 migration 0090（[#1978](https://github.com/YiCheng0608/stock-lab/issues/1978)，新聞頁的清單升級後是空的，由它填）或改了 `NEWS_LIST_RULES` 的版本時跑。跑完確認輸出的 `news_list.status` 是 `updated` 或 `current`：清單更新失敗時它仍是 exit 0，頁面內容正確、只是比較慢，再跑一次即可。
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
