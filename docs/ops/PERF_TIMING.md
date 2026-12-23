<!-- owns: API 與代理的分段計時欄位、計時開關、效能基準工具與自然流量彙總、效能趨勢（perf_rollups）、版本退化檢查 -->
# 效能計時與基準

[#1662](https://github.com/YiCheng0608/stock-lab/issues/1662)（母單 [#1661](https://github.com/YiCheng0608/stock-lab/issues/1661)）：API、反向代理與 SQL 各段的耗時寫成一行一筆的 JSON，基準工具在正式 DB 的副本上串行重放固定請求，之後每張效能單都用同一個命令量修改前後。量測規則（不在正式站壓測、每情境至少 30 次串行、列中位數與 P95）照母單的共通規則 1。

## 開關

| 設定 | 值 | 效果 |
| --- | --- | --- |
| `STOCK_PERF_TIMING`（api 容器的環境變數，[`config.perf_timing_enabled`](../../backend/app/config.py)） | `on`、`1`、`true`、`yes`（大小寫不拘） | api 掛上計時中介層 [`app.perf_timing.PerfTiming`](../../backend/app/perf_timing.py)（最外層，含 CORS 與跨站防護的時間）與 SQLAlchemy 的計數 listener |
| | 不設、空白、`off`、`0`、`false`、`no` | 不掛中介層也不掛 listener，api 與沒有本功能時相同 |
| | 其他值 | api 在 import 時停下並寫出這個值 |

`docker-compose.yml` 的 api 預設 `${STOCK_PERF_TIMING:-on}`：正式站與任務 project 預設開；要關，在啟動 compose 的 shell 或 project 目錄的 env file 設 `STOCK_PERF_TIMING=off` 再 `up -d api`（只重建 api 容器）。程式本身（測試、`uvicorn` 直接跑）不設就是關。

代理（web 容器的 nginx，[`nginx.conf.template`](../../frontend/docker/nginx.conf.template)）沒有開關：`/api/` 的 access log 一律是下面的 `proxy_timing` 格式，並把 nginx 自己產生的 `$request_id` 以 `X-Request-Id` 送給 api。

## 欄位

兩種紀錄都寫在容器的 stdout，一行一筆 JSON；api 的那一行另外附加到 `<data>/logs/perf/api-YYYYMMDD.jsonl`（[效能趨勢](#效能趨勢)，#1668）。同一個 stdout 還有 uvicorn 的 access log（含完整路徑與查詢字串），所以存檔前先篩出計時的行（[分段彙總與自然流量](#分段彙總與自然流量summarize)），不整份存；行首若有 docker 的前綴，讀的工具會略過。

### api：`"kind": "api_timing"`

| 欄位 | 內容 |
| --- | --- |
| `v` | 格式版本，目前 3（[#1794](https://github.com/YiCheng0608/stock-lab/issues/1794) 加 `proc_cpu_ms`、`proc_majflt`，較舊的行沒有這兩欄；2 是 #1668 加 `ver`；1 的行沒有 `ver`，趨勢記成 `unknown`） |
| `ts` | 回應結束的時間（UTC，毫秒） |
| `rid` | 關聯 id：代理送來的 `X-Request-Id`（32 個小寫十六進位字，nginx 的隨機 `$request_id`），沒有或格式不符就由 api 隨機產生；api 也在回應標頭 `X-Request-Id` 帶回 |
| `method` | HTTP 方法 |
| `route` | 路由**模板**，例如 `/api/stocks/{exchange}/{symbol}`；沒有對到路由是 `(unmatched)`，CORS 的 preflight（`OPTIONS`）與被跨站防護（BrowserGate）擋下的請求也是，因為它們在路由前就回應了。不記實際路徑 |
| `status` | 回應狀態碼；例外穿過中介層時記 500（外層的 Starlette 回 500） |
| `outcome` | `ok`；`error`（5xx 或例外）；`cancelled`（api 在回應送完前看到用戶端斷線，或請求被取消）。同步 handler 算完才送回應，期間不讀斷線通知，用戶端中途放棄的請求在 api 這邊仍記 `ok`；取消率以基準工具（用戶端）與代理的 `status` 499 為準 |
| `ttfb_ms` | 從進中介層到送出回應標頭（首位元組）的毫秒數；沒送出就是 null |
| `total_ms` | 到回應最後一個位元組送出（或中斷）的毫秒數 |
| `sql_count` | 這個請求送出的 SQL 敘述數（`before_cursor_execute`，只算這個請求自己的 context，不含排程或其他請求） |
| `sql_ms` | 上述敘述從送出到 cursor 執行回來（SQLite 只走到第一列）的總毫秒數。SQLite 其餘的列要等取回時才在 SQLite 裡執行，不含在內，所以這是 SQL 時間的**下限**：回傳多列、不必排序的查詢，大部分 SQL 時間會落在 `total_ms − sql_ms` 裡，不能把那段都當成 Python 組資料的時間 |
| `proc_cpu_ms` | 請求開始到結束之間，**整個 api 程序**用掉的 CPU 毫秒數（結束減開始）。同時處理的請求、背景的[首頁預先算好](../spec/api_cache.md#首頁預先算好)與健康檢查都算在內，分不清是誰的；同時送的幾個請求會各自記到重疊的同一段，不能相加 |
| `proc_majflt` | 同一段時間、同一個範圍的重大分頁錯誤次數（要從磁碟或 swap 讀回的記憶體頁）；系統沒有這個計數時是 null，不是 0 |
| `ver` | 程式版本（[`program_version`](../../backend/app/perf_timing.py)）：image tag（`STOCK_IMAGE_TAG` 冒號後，不是 `latest`；正式站是部署的 tag，例如 `v1.2.126`），沒有時 `STOCK_GIT_HEAD` 前 12 碼，都沒有是 `dev`；趨勢依它分版本 |
| `cache` | 快取命中：`true`（hit、304，或[等別的請求算完](../spec/api_cache.md#同一筆同時只算一次)同一筆；等的那種 `total_ms` 含等待時間，所以 `true` 也可能很慢）／`false`（miss）；只有共用快取的端點填（`app.response_cache` 以 `app.perf_timing.mark_cache(hit)` 填，[API 快取](../spec/api_cache.md)），其他端點是 null |

**開頁很慢時怎麼看**（#1794）：取同一次開頁裡 `total_ms` 最大的那一行。`proc_cpu_ms` 接近 `total_ms` 是在算；遠小於 `total_ms` 就是在等，這時 `proc_majflt` 很大表示在等記憶體頁讀回，不大則是等 CPU 分配或磁碟讀取。

### 代理：`"kind": "proxy_timing"`

| 欄位 | 內容 |
| --- | --- |
| `v`、`ts`、`rid`、`method` | 同上；`ts` 是台北時間，秒 |
| `status` | 回給瀏覽器的狀態碼（字串） |
| `request_s` | nginx 的 `$request_time`：從讀到請求第一個位元組到送完回應（秒，字串） |
| `upstream_connect_s`、`upstream_header_s`、`upstream_s` | 連上 api、收到 api 回應標頭、收完 api 回應的秒數；重試時是逗號分隔的多段，沒有上游是 `-` |
| `upstream_status` | api 的狀態碼 |

同一個請求的兩行以 `rid` 對起來：`request_s − upstream_s` 約是代理與網路本身的時間，`upstream_s − total_ms` 是 api 中介層以外（uvicorn、連線）的時間。

### 隱私

兩種紀錄只有上面的欄位，由 `app.perf_timing.record_line` 與 nginx 的 `log_format stock_lab_proxy` 固定：不記路徑的值、查詢字串、標頭、body 與回應大小（`/api/portfolio` 的大小會隨持股筆數變）、帳戶、持股與個人設定，也不記用戶端位址；`rid` 是每個請求重新隨機產生，不能回推是誰。`backend/tests/test_perf_timing.py` 以帶持股、代號與查詢值的請求檢查紀錄裡沒有它們。uvicorn 自己的 access log（`"GET /api/...?... HTTP/1.1" 200`）不屬於本功能，照舊。

## 基準工具 `tools/perf/bench.py`

只用標準函式庫，在主機（macOS 用 `python3.12`）對**任務 project** 的 web 埠跑，不對正式站發請求：`run` 遇到正式 project 的埠（compose 預設的 8080、8000，加上 `docker port` 讀到的 `stock-lab-web-1`、`stock-lab-api-1` 發佈埠）就寫明原因並以 2 結束。請求清單在 [`tools/perf/requests.json`](../../tools/perf/requests.json)（`health`、`data-date`（導覽列資料日期）、`dashboard`、`home-summary` 與 `home-holdings`（首頁的頁首與持倉風險，#1665）、`actions`（行動頁，#1677）、`candidates-latest` 與 `themes-industry-5`（首頁的規則名單與熱門族群，#1666）、`stocks-30`（目錄 30 檔）、`ai-list-hold`、`ai-list-short`、`stock-page`（2330 個股頁）、`stock-bars`（個股 K 線 250 根）、`taiex-bars`（大盤頁的加權指數日 K 250 根，#1723）與 `compare-5`（5 檔比較，#1670））；首頁一開發的請求是 `data-date`、`home-summary`、`home-holdings`、`ai-list-short`、`candidates-latest`、`themes-industry-5`，大盤頁是 `data-date`、`home-summary`、`taiex-bars`（#1723），目錄是 `data-date`、`stocks-30`；要加端點就改這個檔，名稱不重複、路徑以 `/api/` 開頭。同一個檔的 `pages` 列每頁一開會發的請求（`home`、`market`、`stocks`，#1668、#1723），每個名稱都要在請求清單裡；`parallel_page` 是[整頁並行](#整頁並行)要量的頁（現在是 `home`，#1794），要是 `pages` 裡的一頁，沒有這個鍵就不量。舊的純陣列格式（沒有 `pages`）照讀。

### 四種情境

| | 不重疊 | 排程重疊 |
| --- | --- | --- |
| **首次** | 每輪先跑 `--cold-command`（重啟 api 容器），等 `/api/health` 回 200，再依序對每個請求發第一次 | 同左，期間另一個容器在同一個副本上跑讀取負載 |
| **回訪** | 同一輪、緊接著對同一個請求再發一次（第一次有 `ETag` 時帶 `If-None-Match`） | 同左 |

- 每輪請求的順序輪替（第 k 輪從第 k 個開始），平均攤掉「前面的請求已把 SQLite 頁快取暖好」的影響；「首次」是 api 程序剛起來、這一輪第一次碰這個端點，不是主機剛開機。
- 「排程重疊」用 [`tools/perf/read_load.py`](../../tools/perf/read_load.py) 模擬：以 `mode=ro` 開副本，反覆全表掃 `market_bars`、`news_items`、`chip_snapshots`、`signals`。它只讀不寫，所以模擬的是磁碟與 CPU 的競爭，不含 daily／news 寫入時的鎖等待；而且全表掃描會把副本留在頁快取裡，2026-12-19 的基準中「重疊」反而比先跑的「不重疊」快（[#1662 基準](https://github.com/YiCheng0608/stock-lab/issues/1662#issuecomment-7867355816)）。所以修改前後要用同一個命令、同樣的情境順序比，結果要連同這兩點一起寫；排程真正的影響看自然流量的 daily 時段。不碰正式 project 的排程。
- 逾時（`--timeout`，預設 300 秒）算取消；api 的同步 handler 在用戶端斷線後仍會算完，若下一個請求緊接著送出就與它並行、不再是串行量測，所以預設放寬到 300 秒（2026-12-19 冷快取的 dashboard 單次超過 120 秒）；非 2xx／3xx 與連線失敗算錯誤。經過 nginx 時，api 超過 60 秒就由代理回 504（算錯誤），但 api 仍在算，所以 504 之後緊接的那個樣本也和它並行、不是串行量到的（2026-12-19 基準中 dashboard 兩次）。中位數與 P95 只用成功的樣本，P95 是 nearest-rank（30 筆取第 29 小）。

### 整頁並行

[#1794](https://github.com/YiCheng0608/stock-lab/issues/1794)：上面的情境一次只送一個請求，瀏覽器開首頁是 6 個一起送，請求互相等的時間在串行的數字裡看不到。`run` 與 `regress` 每輪在串行的請求之後另外量一次：

1. 再跑一次 `--cold-command`，等 `/api/health` 回 200。
2. 跑 `--idle-command`（`run` 預設沒有；`regress` 固定用 [`tools/perf/idle.py`](../../tools/perf/idle.py)）。
3. `parallel_page` 的請求各用一條連線同時送出，不帶 `If-None-Match`。

結果和其他情境並列，`visit` 是 `parallel`（`summary.md` 的表寫「整頁並行」，系統頁「效能」寫「同時載入」）：每個請求一列、整頁一列，整頁的可讀時間一樣是最慢那個請求的總耗時。`--visits parallel` 只量這一種；`--only` 漏掉該頁任何一個請求就不量。

`idle.py` 在任務 project 的 api 容器裡跑（`docker exec -i task-<n>-api-1 python - < tools/perf/idle.py`），用 `posix_fadvise` 請核心把 DB 檔與 `-wal` 踢出頁快取，讓下一次讀取回到磁碟，模擬閒置時記憶體被別的容器用掉。加 `--touch` 另外把 DB 檔的修改時間改成現在，回應快取與已核實交易日就和排程寫入後一樣失效，不必重啟 api，也不改資料；`--no-evict` 只做這一半。它不換出 api 程序自己的記憶體，也不模擬別的容器在搶 CPU 或磁碟。

- **換出記憶體**：在送請求之前把任務 project 的 api 容器上限暫時縮小再恢復，核心就把它的記憶體寫到 swap：`docker update --memory 24m --memory-swap 1g task-<n>-api-1`，等 1.5 秒，再 `docker update --memory 1g --memory-swap 2g task-<n>-api-1`。只對任務 project 的容器做。
- **CPU 忙**：另起一個容器跑 6 個占滿 CPU 的程序，名稱放進 `--overlap-container`，負載檢查才不會把它當成別人的負載而一直等到它結束。

2026-12-23 在 `v1.2.144` 上（資料日 2026-12-22，各 30 次），首頁同時送的整頁 P95：只讓快取失效 668 ms，加清頁快取 720 ms，再加換出 1,035 ms，再加 CPU 忙 1,544 ms；同一時段一次一個只有 262 ms（[#1794 拆解表](https://github.com/YiCheng0608/stock-lab/issues/1794#issuecomment-7978259086)）。

`regress` 的整頁並行在 api 重啟後馬上送，而且兩個版本都固定 `STOCK_HOME_PREWARM=off`，量到的是沒有[預先算好](../spec/api_cache.md#首頁預先算好)的時間；不關的話，一輪後段的首頁請求可能變成命中，算得變慢就看不出來。

### 用法

先照 [LOCAL「取正式 DB 的唯讀副本」](LOCAL.md#取正式-db-的唯讀副本)把副本放進任務 project 的 volume（`task-<n>_stock-data`，新 volume 先 `chown 1000`，輸出的 `source_latest_trading_date` 是要貼的資料日期），再起任務 project 的 api 與 web：

```bash
# 換值：<n>＝Issue 號；埠自選、不與別的 project 撞
export STOCK_GIT_HEAD="$(git rev-parse HEAD)" WEB_PORT=18662 API_PORT=18663
docker compose -p task-<n> up -d --build api web

python3.12 tools/perf/bench.py run --base-url http://127.0.0.1:18662 --project task-<n> --rounds 30 \
  --cold-command "docker restart task-<n>-api-1 >/dev/null" \
  --overlap-command "docker run --rm --name task-<n>-read-load --network none --memory 512m -v task-<n>_stock-data:/data -v $PWD/tools/perf/read_load.py:/t/read_load.py:ro task-<n>-backend:latest python /t/read_load.py --seconds 3600" \
  --overlap-stop-command "docker rm -f task-<n>-read-load >/dev/null 2>&1" --overlap-warmup 10 \
  --note "副本資料日期 …；STOCK_GIT_HEAD …；版本 …" --out ~/t<n>/bench/before
```

- 輸出 `--out` 下的 `samples.jsonl`（每個樣本一行：情境、輪次、狀態、首位元組、總耗時、位元組數、`rid`）、`summary.json` 與 `summary.md`（貼 Issue 的表：樣本數、總耗時與首位元組的中位數與 P95、錯誤率、取消率），同時印出 `summary.md`。
- **主機負載**（#1730）：`--project` 是 `--base-url` 背後的任務 project（必帶；不是 `t<n>`、`task-<n>` 就以 2 拒絕）。開始前查一次，之後每一輪開始前與結束後各查一次，認法、等待、丟掉重量與 `--load-wait`（預設 30 分鐘）都同[版本退化檢查的「主機負載」](#版本退化檢查)：不算負載的是正式站的服務容器與 `--project` 自己的容器，一輪結束後才發現有負載就丟掉該輪、等負載結束重量同一輪（`samples.jsonl` 只留保住的輪）。超過 `--load-wait` 以 **5** 結束，不寫 `summary.json`、`summary.md`（`samples.jsonl` 留到前一輪為止，不拿來比）。`docker ps` 本身失敗時印出原因、以 1 結束（看不出有沒有負載，也不量）。
  - **讀取負載容器**：`--overlap-command` 起的容器是重疊輪刻意加的負載，以名稱認：`--overlap-container`（預設 `<project>-read-load`，也就是上面命令的 `--name task-<n>-read-load`），名稱要和 `--overlap-command` 的 `--name` 一致。它是從任務 project 的 backend image `docker run` 出來的，會繼承 image 的 `com.docker.compose.project=task-<n>` 標籤、名稱又以 `task-<n>-` 開頭，光看標籤會被當成 `--project` 自己的容器，所以這個名稱另外判：重疊輪不算負載；開始前那次與不重疊的輪次一律算負載（優先於「自己的容器」），上一次沒收掉的會被等。讀取負載要在 `--overlap-stop-command` 收掉。
  - `summary.json` 多一項 `load`，欄位同 `regress-*.json` 的 `load`；`waits` 與 `loadavg` 的 `side` 是 `start`（開始前那次，`round` 是 0）、`no`（不重疊）或 `yes`（重疊）。`meta` 多 `project`。`summary.md` 的表頭多一行「負載：沒等過」或「負載：等過 N 分鐘（容器 …；丟掉重量 N 輪）」。
- **頁面可讀時間**（#1668，定義沿用 [#1666 AC-4](https://github.com/YiCheng0608/stock-lab/issues/1666)）：`pages` 的每一頁，同一輪、同一種造訪裡該頁所有請求總耗時的最大值；這一輪該頁有請求錯誤就算錯誤、有取消就算取消，只有都成功的輪次進中位數與 P95；`--only` 漏掉該頁某個請求的輪次不算。`summary.json` 的 `pages`、`summary.md` 的第二張表。
- 同一個命令可重跑；修改後的量測換 `--out`。`--only dashboard,stocks-30` 只跑部分請求，`--overlap no`、`--visits revisit` 只跑部分情境。
- 2026-12-19 實測：7 個請求一輪約 25 秒（不重疊），四種情境各 30 輪約 30～40 分鐘。台北 21:30～23:30 是 daily 時段，[放行](COORDINATOR_REFERENCE.md#daily-時段的放行)前不跑。

### 分段彙總與自然流量：`summarize`

```bash
# 只存計時的行：uvicorn 的 access log 有完整路徑與查詢字串，不落檔
docker compose -p task-<n> logs --no-log-prefix api | grep -F '"kind":"api_timing"' > ~/t<n>/bench/api.log
docker compose -p task-<n> logs --no-log-prefix web | grep -F '"kind":"proxy_timing"' > ~/t<n>/bench/web.log
python3.12 tools/perf/bench.py summarize --api-log ~/t<n>/bench/api.log --proxy-log ~/t<n>/bench/web.log \
  --samples ~/t<n>/bench/before/samples.jsonl
```

- 帶 `--samples` 時只取該次基準的請求（以 `rid` 對），依「重疊／造訪／請求」分組；不帶時依「方法 路由模板」分組，用在**正式站的自然流量**：統籌在部署後把正式 project（`-p stock-lab`）的 `logs api`、`logs web` 照上面的寫法篩過再存成檔，跑同一個命令（只讀 log，不對正式站發請求）。
- 每組列樣本數、api 總耗時中位數與 P95、首位元組、SQL 數與 SQL 時間的中位數、代理上游與代理總耗時的中位數、錯誤、取消與快取命中；總筆數少於 30 時表下註明只當單次數值看。
- 容器重建（部署）後 `docker logs` 從新容器開始，自然流量彙總的區間是這次部署之後。
- api 的 healthcheck 每 10 秒打一次 `GET /api/health`，會在自然流量的表裡占一列（樣本最多），看頁面請求時略過它。

## 開啟的額外耗時

2026-12-19 在同一份副本上量。額外耗時分成兩部分：每個請求固定一份（中介層與 log 一行），再加上每句 SQL 一份（監聽器）。

- **每句 SQL**：在 api 容器內對副本跑 1 萬次單列查詢，監聽器關、開交替各 7 批。中位數 69.62 µs 對 74.44 µs，每句多 4.82 µs。乘上 `stocks-30` 的 317 句是 1.53 ms，乘上 dashboard 的 200 句是 0.96 ms。
- **每個請求固定**：同一個程序內，逐筆交替打 `GET /api/health`（不開計時的 app 與包了 `PerfTiming` 的 app，ABBA 順序，2000 對）。每對差的中位數 0.4 ms，標準差 0.3 ms。
- **合計估算**：`stocks-30` 約 1.9 ms，dashboard 約 1.4 ms，都低於 5 ms。

直接比端到端的總耗時，起伏比 5 ms 大，分不出差別：

- `stocks-30` 回訪 30 輪，開、關、開、關交替（每次切換重啟 api）：中位數依序 2374.3、2370.2、2374.9、2352.8 ms。兩次「關」之間就差 17 ms。
- 同一程序內逐筆交替 40 對（ABBA）：每對差的中位數 12.4 ms，但平均 −3.5 ms，標準差 156 ms。

數字與命令在 #1674 的回報留言。

## 效能趨勢

[#1668](https://github.com/YiCheng0608/stock-lab/issues/1668)（決定 [7877527075](https://github.com/YiCheng0608/stock-lab/issues/1668#issuecomment-7877527075)）：自然流量依日期、版本與排程時段彙總，管理端 `/system/perf`（系統頁「效能」）只讀結果。

- **計時檔**：`STOCK_PERF_TIMING` 開時，api 把每個請求的 `api_timing` 行（欄位同上，不多也不少）附加到 `<data>/logs/perf/api-YYYYMMDD.jsonl`（台北日；[`PerfLogFile`](../../backend/app/perf_timing.py)，每行一次 `O_APPEND` 寫入）。寫不進去只記一次 warning、不影響回應；stdout 那一行照舊。一天約 1 萬行（healthcheck 每 10 秒一行），約 2 MB。
- **彙總**：scheduler 的 `perf-rollup`（每天台北 05:10，[排程](SCHEDULING.md#scheduler-容器的排程serve)，[`worker/perf_rollup.py`](../../backend/worker/perf_rollup.py)）把每個已結束、還有計時檔的台北日整天重算寫進 `perf_rollups`（重跑結果相同，錯過的日子下一次補），再刪 14 天前的計時檔與 400 天前的列。只讀計時檔與 run 表，只寫這張表；維護模式中跳過。手動：`docker compose -p <project> exec api python -m worker.cli perf-rollup [--today YYYY-MM-DD]`。
- **`perf_rollups`**（migration `0081_perf_rollups`，[`PerfRollup`](../../backend/app/models.py)）：一列＝（台北日 `day`、版本 `version`、`method`、路由模板 `route`、排程時段 `overlap`），唯一鍵是這五欄。`samples`（全部行）、`ok`、`errors`、`cancelled`、`cache_known`（`cache` 有值的行）、`cache_hits`；`ok` 行的 `total_median_ms`、`total_p95_ms`、`ttfb_median_ms`、`ttfb_p95_ms`、`sql_count_median`；`computed_at`。**`ok` 少於 30 行時兩個 P95 是 null（樣本不足），不算 P95**，中位數照算。降級（down）只刪這張表；升回後下一次 job 從還在的 14 天計時檔重建。
- **排程時段**：照實際執行時間判，不照時鐘：該行的時間落在某次 daily（`schedule_runs` 的開始到結束）裡是 `daily`，落在 news 或 news-llm（`ingestion_runs` 的 `news`、`news_llm`）裡是 `news`，兩者都是時記 `daily`，其餘 `normal`；沒有結束時間的 run（還在跑，或被殺後沒收尾的列）算到彙總當下，但最多算到該 job 的上限（daily 150 分、news 90 分，同 `job.TIME_LIMIT_MINUTES`），殘留的 `running` 列不會讓之後每一天都被歸到 daily 或 news。
- **版本比較**：自然流量用[版本退化檢查](#版本退化檢查)同一個判斷（[`perf_compare.judge`](../../backend/app/perf_compare.py)），只比 `normal`：目前版本是最後出現的那個（回退部署的舊版也算），部署當天兩版都出現時以較晚第一次出現的為新；目前版本與前一個逐端點比，每邊取該版本最近一天有 P95 的那列（帶該列的 P95、中位數、樣本與錯誤數）。單一使用者的自然流量多數端點一天不到 30 行，會是「樣本不足」，這時看[版本退化檢查](#版本退化檢查)。
- **API**：`GET /api/system/perf?days=14`（1～400）：`rows`（最近 `days` 天的列，`insufficient` 為 P95 是 null）、`versions`（上一點）、`regress`（`<data>/logs/perf/regress-*.json`，依檔案修改時間只讀最新的 20 份、列新到舊最多 10 份，只列頁面與退化的請求；每份另帶 `order_mode`（`interleaved`／`sequential`）、`order_reason`（`migration`／`head_unknown`，交錯時 null）與 `load_waited_s`，#1699 以前的檔三個都是 null）、`min_samples` 與 `rule`（`ratio`、`min_delta_ms`、`min_extra_errors`、`statistics`）。只讀，不寫 DB、不寫檔。
- **畫面**（`/system/perf`，[`system/PerfPage.tsx`](../../frontend/src/system/PerfPage.tsx)，文案 [UI_COPY_SPEC](../UI_COPY_SPEC.md)）：「版本比較」「頁面可讀時間」（最近幾次退化檢查）、「API 端點」（`normal`）、「排程時段」（`daily`、`news`）四區，不列 `/api/health`。
- **回復**：`STOCK_PERF_TIMING=off` 後重建 api 就不寫計時檔，job 之後只刪舊檔；要整個拿掉就 revert #1668 的 PR（migration 降級刪表）。

## 版本退化檢查

部署前在隔離資料上比新舊兩版，只報告、不擋發版（[RELEASE](../RELEASE.md#流程)第 3 步：只在版本改到 `backend/app/` 或 `frontend/` 時跑）。

- **規則**（[`backend/app/perf_compare.py`](../../backend/app/perf_compare.py)，API 的版本比較與本工具共用）：同一請求或頁面、同一情境，新版 P95 與新版中位數**都大於**前一版的同一個值 × 1.20 **且**多出超過 50 ms，或錯誤比前一版多 1 個以上，就是「退化」；任一邊成功樣本少於 30（或沒有 P95、中位數）是「樣本不足」，不判。50 ms 的下限避免回訪 304（約 3 ms）的雜訊被當成退化。中位數的條件是 #1726 加的：30 個樣本的 P95 是第二大的值，一兩個離群樣本就推過門檻（2026-12-21 兩次共 7 列這樣誤判，中位數差都在 1 ms 或 7% 以內，`home-summary` 1.18 倍）；整體變慢時兩個都會過。代價是只有最慢的幾成變慢、中位數不動的退化判「通過」，表上的 P95 仍看得到。結果檔的 `rule.statistics` 是 `["p95", "median"]`，理由 `reasons` 的 `p95` 指這兩個都過了。
- **跑法**：先照[用法](#用法)把正式 DB 的唯讀副本放進任務 project 的 volume（`task-<n>_stock-data`），再跑：

  ```bash
  # 換值：<n>＝Issue 號；<上一版>、<新版>＝git ref（tag 或 commit）；埠自選、不與別的 project 撞
  python3.12 tools/perf/bench.py regress --project task-<n> --baseline <上一版> --candidate <新版> \
    --web-port 18668 --api-port 18669 --rounds 30 --data-date <副本的 source_latest_trading_date> \
    --out ~/t<n>/regress
  ```

  兩個 ref 都以 `git archive` 解到 `--out` 下的暫存目錄（不建 worktree、不切 branch），以 `STOCK_GIT_HEAD=<該 commit>` 在 `--project` 上 build（image tag 舊版 `regress-baseline`、新版 `regress-candidate`，兩版不互相覆蓋成沒 tag 的懸置 image），兩版共用同一個 volume，也就是同一份副本。每版跑不重疊的首次、回訪與[整頁並行](#整頁並行)各 `--rounds` 輪（串行與並行之前各重啟一次 api），最後比對，並刪掉解出的原始碼。`--project` 不是任務 project（`t<n>`、`task-<n>`）或 web、api 埠是正式埠就以 2 拒絕。
- **量法**（#1699）：兩版先後量時，主機條件在兩段時間不同就會被判成退化（v1.2.134、v1.2.135 連兩版如此），所以能交錯就交錯。
  - **交錯（`interleaved`）**：兩版解出的 `backend/app/migration_revisions.py` 的 `REVISIONS` 最後一個相同時，先 build 兩版、跑 `--init-db` 指定的 `init-db`，再以 `docker compose up -d --no-build api web` 換版，每段 5 輪、順序舊 新 新 舊 舊 新 新 舊 …（ABBA）直到每版都量滿 `--rounds` 輪；30 輪是 12 段、換 6 次版。兩版平均落在同一段時間。
  - **先後量（`sequential`）**：head 不同（新版有 migration）時，舊版的 api 不收較新的 DB，只能先量完舊版、`stop api web`，再跑新版的 `init-db`（`--init-db candidate`，預設）、量新版。讀不到任一版的 `REVISIONS` 時也先後量（`reason` 是 `head_unknown`）。跑過之後副本已是新版的 head，重跑要換一份新副本。結果檔與 md 寫明先後量，結論要對照同時段的主機狀況看。
- **主機負載**（#1699）：解出原始碼後、第一次 build 前查一次（有負載就不 build、不跑 `init-db`），之後每一輪開始前與結束後各查一次，都以 `docker ps` 讀在跑的容器（名稱、`com.docker.compose.project`、`com.docker.compose.oneoff` 標籤）。不算負載的只有兩種：正式站的服務容器（project 是 `stock-lab`、`oneoff` 正好是 `False`、名稱以 `stock-lab-` 開頭，三者都要）與 `--project` 自己的容器（project 相同且名稱以 `<project>-` 開頭）。其餘都是負載：別的任務 project、正式站的 `compose run`（`oneoff=True`），以及從 backend image `docker run` 出來的研究容器（它繼承 image 的 `stock-lab` 標籤，但沒有 `oneoff=False`）。
  - build 前或一輪開始前有負載：每 30 秒再查一次，stderr 寫出是哪些容器，等它們結束才 build 或量。
  - 一輪結束後才發現有負載：這一輪的樣本丟掉，等負載結束後重量同一輪；看到的容器記進下一筆 `waits`（負載在下次查之前就結束了也記）。
  - 算進等待的只有有負載的時間：查到負載後到負載消失的時間，加上丟掉那一輪本身的時間（所以負載反覆在輪中出現也有上限）。沒有負載時每次 `docker ps` 的時間不算。
  - 等待累計超過 `--load-wait` 分鐘（預設 30；`0` 是一看到就放棄）：以 **5** 結束，stderr 寫出還在跑的容器與累計等待時間，不寫 `regress-*.json`、`.md`。沒有略過負載檢查的選項。`docker ps` 本身失敗是 4（看不出有沒有負載，也不量）。`compare` 只讀既有的 `summary.json`，不查負載。
- **輸出**：`--out` 下 `baseline/`、`candidate/` 兩次基準（`samples.jsonl`、`summary.json`、`summary.md`，格式同 `run`；交錯時每版的輪號仍是 1～`--rounds`），以及 `regress-<新版>.json`、`regress-<新版>.md`（版本標成 `<ref>@<commit 前 12 碼>`）；結束碼 1＝有退化、3＝沒有一列能判（全部樣本不足）、0＝其餘、**4＝工具失敗、沒有結論**（ref 解不出、build 或 `docker` 命令失敗、api 沒在時限內起來、`summary.json` 讀不了、`docker ps` 失敗；stderr 寫原因，不寫 `regress-*.json`）、**5＝主機有別的負載、沒有結論**（見上一點）。4、5 都不是退化：4 修好環境重跑，5 等負載結束再跑。
  - `regress-*.json` 的欄位（`format: 2`，#1699；沒有 `format` 的舊檔是 1，沒有下面兩項）：`order`＝`{"mode": "interleaved"|"sequential", "reason": null|"migration"|"head_unknown", "block_rounds": 5|null, "sequence": [{"side", "rounds"}, ...]}`；`load.waits` 的 `side` 是 `start`（build 前那次，`round` 是 0）、`baseline` 或 `candidate`；`load`＝`{"wait_limit_min", "waited_s", "waits": [{"side", "round", "containers", "seconds", "discarded"}], "loadavg": [{"side", "round", "loadavg_1m"}]}`，`waits` 只列等過或丟掉重量的輪，`loadavg` 是每輪開始時主機的 1 分鐘負載，只當參考、不拿來判斷。其餘欄位（`verdict`、`pages`、`requests` 等）與判斷照舊。
  - `regress-*.md` 的表格依序列前一版與新版的中位數、P95、錯誤與結論（#1726 起有中位數兩欄）。
  - `regress-*.md` 的結論行下多兩行：「量法：交錯（ABBA，每段 5 輪）」或「量法：先後量（新版有 migration，…）」或「量法：先後量（讀不到 migration 版本，…）」，以及「負載：沒等過」或「負載：等過 N 分鐘（容器 …；丟掉重量 N 輪）」。只比兩份既有的 `summary.json` 時用 `bench.py compare --baseline <a> --candidate <b> [--out regress-<版本>.json]`，規則與結束碼相同。
- **重判已存的結果**（#1726）：規則改了、要看舊結果在新規則下的結論時，不必重跑 docker：

  ```bash
  python3.12 tools/perf/bench.py rejudge --dir ~/t<n>/regress [--out <另一個目錄>]
  ```

  讀 `--dir` 下 `baseline/`、`candidate/` 的 `samples.jsonl`（分組用各自 `summary.json` 的請求與頁面清單），以目前的規則重算，沿用原 `regress-*.json` 的版本、資料日、`order`、`load` 等欄位，另加 `rejudged_at`，寫 `regress-<新版>.json` 與 `.md`；沒給 `--out` 就原地覆寫，要留原檔就給 `--out`。`--dir` 下要正好一個 `regress-*.json`，否則 4。結束碼同 `compare`。
- **給管理端看**：把 `regress-<新版>.json` 複製到正式 project 的 `/data/logs/perf/`（`docker cp <檔> stock-lab-api-1:/data/logs/perf/`），「效能」頁的「頁面可讀時間」就列出它。
- **時間與資源**：每版 30 輪，每輪約 13 個請求 × 2 種造訪，再加一次整頁並行（含 api 重啟約 6 秒，兩版共約 6 分鐘），加上兩次 build，估 45～70 分鐘（交錯時另加 6 次換版，各約半分鐘；等負載的時間另計）；台北 21:30～23:30 [放行](COORDINATOR_REFERENCE.md#daily-時段的放行)前不跑，放行後也要能在 22:50 前跑完；有別的容器在跑時，工具在 build 前與每一輪前後都會等，超過上限以 5 結束、不 build。
  - **project**：用該版主 Issue 的任務 project `task-<n>`（`<n>`＝主 Issue 號），不和正在做的任務共用。
  - **事前空間**：主機可用空間至少 12 GiB 才跑：副本約 6 GB（2026-12-18 是 5.9 GB）、兩次 build 的新層與 build cache 約 3 GB（backend image 2.9 GB，多數層與正式 image 共用），另留 3 GB 給正式站當天的 daily。不夠就不跑，在該版的部署留言寫「版本退化檢查：沒跑，主機可用空間 <x> GiB」。
  - **跑完清掉**（兩個 tag 的 image 與副本 volume 都只給這次檢查用）：

    ```bash
    docker compose -p task-<n> down --volumes
    docker image rm task-<n>-backend:regress-baseline task-<n>-backend:regress-candidate \
      task-<n>-web:regress-baseline task-<n>-web:regress-candidate
    ```

    `--out` 只剩兩次基準與結果檔（數 MB）。build cache 不由這一步清。

## 已知限制

- 代理的 `proxy_read_timeout` 是 nginx 預設 60 秒：api 超過 60 秒的請求，代理記 504、api 仍記 `ok`（2026-12-19 基準中 dashboard 兩次）。
