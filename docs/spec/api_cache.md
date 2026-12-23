<!-- owns: API 回應的快取分類、快取鍵、回應標頭、同一筆同時只算一次、首頁預先算好、已核實交易日的程序內快取、前端資料快取與分頁載入的規則 -->
# API 快取與前端載入

[#1666](https://github.com/YiCheng0608/stock-lab/issues/1666)（母單 [#1661](https://github.com/YiCheng0608/stock-lab/issues/1661) 第二批第 5 項）：資料沒變就不重算、不重抓；資料日期、程式版本或任何寫入一變就換新；個人資料不進共用快取。後端在 [`backend/app/response_cache.py`](../../backend/app/response_cache.py)，前端在 [`frontend/src/dataCache.ts`](../../frontend/src/dataCache.ts)、[`frontend/src/App.tsx`](../../frontend/src/App.tsx) 的 `MarketRoute`、`StockRoute`、`DeferredChart` 與 [`frontend/src/components/Deferred.tsx`](../../frontend/src/components/Deferred.tsx)。計時欄位與基準工具見 [PERF_TIMING](../ops/PERF_TIMING.md)。

## 端點分類

以路由模板（`/api/stocks/{exchange}/{symbol}`，不是實際路徑）分三類，清單在 `response_cache.py` 的 `SHARED_ROUTES`、`PERSONAL_ROUTES`：

| 類別 | 端點 | 處理 |
| --- | --- | --- |
| 共用 | `/api/data-date`、`/api/home/summary`、`/api/stocks`（含個人推導欄位）、`/api/stocks/{exchange}/{symbol}/bars`、`/api/themes`、`/api/theme-heat`、`/api/candidates`（含個人推導欄位）、`/api/mainstream`、`/api/h2`、`/api/strategy-lists/{strategy}`、`/api/glossary`、`/api/compare`（[個股比較](compare.md)，不含個人推導欄位）、`/api/workbench/flow`、`/api/workbench/hot-stocks`（[選股工作台](workbench.md#端點)，不含個人推導欄位） | GET 的 200 JSON 存在 api 程序內（LRU）；回應帶快取標頭 |
| 個人 | `/api/home/holdings`、`/api/dashboard`（含持倉）、`/api/ai-list`（含每筆風險額度換算）、`/api/ai-list/trace`（[AI 推薦逐筆](ai_list_trace.md)，含追蹤計畫）、`/api/settings/risk`、`/api/actions`、`/api/actions/{exchange}/{symbol}`、`/api/stocks/{exchange}/{symbol}`（含持倉與追蹤）、`/api/portfolio`、`/api/portfolio/{position_id}`、`/api/tracking` 與 `/api/tracking/...`、`/api/workbench/mine`（[選股工作台我的關注](workbench.md#端點)） | 從不存；`Cache-Control: private, no-store`、`Vary: Authorization, Cookie` |
| 其他 | 其餘端點 | 不變 |

共用端點帶 `watchlist_only` 或 `held_only`（值不是 `false`／`0`／空）時當成個人處理。新增端點預設是「其他」。

### 欄位

共用端點的回應若含由持倉、追蹤或自選推導的欄位，要列在本節，並在上表標「含個人推導欄位」；清單在 `response_cache.py` 的 `PERSONAL_FIELD_ROUTES`，`backend/tests/test_response_cache.py` 核對兩邊一致。這類回應伺服端靠寫入戳失效（存持倉、加追蹤都是 commit），前端在個人資料寫入成功後把它們的查詢標為過期（見「前端」）。本產品是單一使用者，共用回應送 `private`，不經代理保存。

| 端點 | 個人推導欄位 |
| --- | --- |
| `/api/stocks` | 每檔的 `is_watchlisted`（自選）與研究動作 `hold_observe`／`reduce_exit`（由持倉推出，`decision.py`） |
| `/api/candidates` | 每檔的 `open_plan_id`（追蹤計畫，`candidate_view.py`） |

## 快取鍵與失效

共用回應的鍵是下列全部，任一項變了就不命中：

- 實際的請求路徑（含路徑參數：`/api/strategy-lists/h2` 與 `/x4`、各股的 K 線各是一筆）與排序後的查詢參數（參數順序不影響）。
- **資料日期**：與 `/api/data-date` 同一個 `as_of`（最近一次成功的官方擷取的資料日），每個寫入戳只查一次。
- **程式版本**：`STOCK_GIT_HEAD`，沒有時 `STOCK_IMAGE_TAG`，都沒有是 `dev`。
- **寫入戳**：DB 檔與它的 `-wal` 的大小與修改時間（排程的 daily、新聞與任何其他程序的 commit 都會動到），加上本程序在同一個 engine 上已 commit 的寫入次數（記憶體 DB 只有這個）。只讀的請求不動它；rollback 不算。
- 台北日曆日，與該 DB（engine）本身。

另有存活上限 `STOCK_API_CACHE_TTL_SECONDS`（預設 300 秒），給少數讀時鐘的畫面；筆數上限 `STOCK_API_CACHE_MAX_ENTRIES`（預設 512）與回應本文總量上限 `STOCK_API_CACHE_MAX_BYTES`（預設 64 MiB，超過時先丟最久沒用的；單筆超過上限就不存）。只存 200；錯誤、304 與非 JSON 不存。

### 同一筆同時只算一次

[#1794](https://github.com/YiCheng0608/stock-lab/issues/1794)：同一把鍵已經有請求在算時，後來的請求等它算完，直接用那份回應（`X-Cache: hit`）。那一次失敗、被取消或不是可存的回應時，等待的請求各自計算；等了 20 秒（`FLIGHT_WAIT_SECONDS`）還沒算完也自己算，不會卡住。

### 首頁預先算好

[#1794](https://github.com/YiCheng0608/stock-lab/issues/1794)：DB 有寫入後，api 程序內的一個背景工作（`HomePrewarm`，由 [`main.py`](../../backend/app/main.py) 啟動）先把首頁的共用回應算好放進快取，開首頁時就命中。個人端點（`/api/home/holdings`、`/api/ai-list`）不存，仍在開頁時計算。

- **算什麼**：`HOME_SHARED_REQUESTS`，也就是瀏覽器開首頁送的共用請求（`/api/data-date`、`/api/home/summary`、`/api/candidates`、`/api/themes?board=industry&limit=5`）；和 `tools/perf/requests.json` 的 `home` 不一致時測試會失敗。做法是依序對 app 自己送 GET，路由、計算、快取鍵與 DB session 都和一般請求相同，所以內容逐位元組相同。
- **什麼時候算**：每 2 秒看一次寫入戳。寫入戳（或台北日）變了，而且停住 6 秒，才算一輪；兩輪開始的時間至少隔 30 秒，所以 daily 連續 commit 時不會追著重算。都沒有寫入時，在存活上限的 70%（預設 210 秒）再算一輪，趕在過期之前。剛由使用者的請求算過的（不到存活上限的 20%）不重算。
- **壞了等於沒有**：一輪裡有失敗就記一列 warning（`stock_lab.cache`），下一次再試；連續失敗時間隔從 30 秒起加倍、最長 10 分鐘，只有第一列附 traceback，成功一輪就恢復。背景工作停掉時，每個請求照舊自己算。
- **只讀**：每個 GET 用自己的 session，算完就關，不占著讀取，不擋 WAL 清理。
- **不進計時檔**：預先算的請求不寫 `api_timing`，只有它在同一時間用掉的 CPU 會算進別人的 `proc_cpu_ms`（[PERF_TIMING](../ops/PERF_TIMING.md#欄位)）。
- **開關**：`STOCK_HOME_PREWARM`（`on`／`off`）。`docker-compose.yml` 的 api 預設 `on`；程式本身不設就是關，測試固定關。`STOCK_API_CACHE=0` 時也不啟動。要關，在啟動 compose 的 shell 或 project 目錄的 env file 設 `STOCK_HOME_PREWARM=off` 再 `up -d api`（只重建 api 容器）；只寫進 `STOCK_ENV_FILE` 指到別處的檔沒有用，`environment:` 的預設 `on` 會蓋過它。

### 已核實交易日（程序內）

[#1724](https://github.com/YiCheng0608/stock-lab/issues/1724)：已核實的 TAIEX 交易日（`backend/app/coverage.py` 的 `verified_taiex_sessions`，目錄、規則名單、行動頁、個股頁、流動性與漲跌都用）在 api 程序內留一份，不再每個請求重讀全部 TAIEX 日線與 twse raw_payloads。

- **放哪**：`coverage.py` 模組內的一張表（加鎖），每個 `(engine, require_provenance)` 一格，格內存一份不分範圍的完整清單與算它時的寫入戳；最多 `SESSION_CACHE_MAX_ENGINES`（8）格，滿了丟最久沒用的。呼叫時依起訖日與筆數切出新的 list 給呼叫端。每一天算不算交易日只看那天的日線與 raw，所以切出來和照範圍直接查相同。
- **何時重讀**：格內的寫入戳和現在的**寫入戳**（DB 檔與 `-wal` 的大小、修改時間，加本程序已 commit 的寫入次數）不同就重讀並換掉；寫入戳在讀取前先取，任何程序 commit 後下一次呼叫就重讀。這要靠 pysqlite 對 SELECT 不發 `BEGIN`（每句讀自己的快照，讀到的不會比寫入戳舊）；以後 `db.py` 改成讀取也開交易，要改成讀完再比一次寫入戳，不同就不存。
- **同時只讀一次**（[#1794](https://github.com/YiCheng0608/stock-lab/issues/1794)）：格內沒有可用的清單時，同一格同時只有一個請求在讀，其他請求等它讀完，再以自己當下的寫入戳看一次；那次讀取失敗或沒有存，下一個請求就自己讀；等了 20 秒（`SESSION_READER_WAIT_SECONDS`）也自己讀。
- **誰用**：只有 api 的 `get_db` 開的 session（`info` 帶 `SESSION_CACHE_OPT_IN`）。worker（daily、backfill、`pipeline.py`）與其他自己開 session 的程式不帶，每次照舊重讀，同一程序寫入後讀到的一定是新的。
- **何時略過**：session 自己有還沒 commit 的寫入（新增、修改、刪除，或已 flush 的寫入）時照舊重讀。只靠 raw 補回的那幾天有檔案讀不到或解析失敗時，這次照常回答（少那一天，與 #1724 前相同）但不存，下一次再讀。
- **怎麼關**：api 的環境設 `STOCK_SESSION_CACHE=0`（每次呼叫時讀，不必重啟），每次都重讀；與 `STOCK_API_CACHE` 各自獨立。

## 回應標頭

| 標頭 | 共用 | 個人 |
| --- | --- | --- |
| `Cache-Control` | `private, no-cache`（瀏覽器每次帶 `If-None-Match` 問；代理不存） | `private, no-store` |
| `ETag` | 鍵的雜湊；請求的 `If-None-Match` 是目前的值就回 304，不計算。比對用弱比對：web 的 nginx 壓縮時把 tag 改成 `W/"…"`，瀏覽器送回的 `W/` 前綴先去掉再比 | 無 |
| `X-Data-Date` | 鍵裡的資料日期（沒有時空字串） | 無 |
| `X-Data-Version` | 程式版本、資料日期、寫入戳與台北日的雜湊（16 字元）；前端用它判斷資料換了 | 無 |
| `X-Cache` | `miss`、`hit` 或 `revalidated`（304） | 無 |

這幾個標頭列在 CORS 的 `expose_headers`，前端跨來源也讀得到。開計時（`STOCK_PERF_TIMING`）時，共用請求的 `cache` 欄是 `true`（hit、304）或 `false`（miss）。

## 前端

- **資料快取**（`dataCache.ts`）：`api.ts` 的每個讀取把 `X-Data-Version` 交給 `dataCache`。看過版本之後，會帶版本的共用端點（`VERSIONED_QUERY_ROOTS`：頁首摘要、個股目錄、K 線、族群榜與熱度、各份名單、用語、個股比較）10 分鐘內回訪、按上一頁都不再發請求；其餘查詢（個人頁面、新聞、族群詳情與成員、系統頁）與導覽列的資料日期維持 30 秒。每次換頁（網址路徑變了）導覽列重新取資料日期當探測，所以沒有其他共用請求時也會察覺版本換了。任何回應帶來不同的版本時，所有快取標為過期，畫面上的重新取一次（進行中的請求除外：它們若在寫入前算好，帶回的仍是舊資料，要等下一次換頁探測或回到視窗）；距上次因版本重新取不到 30 秒時只標過期、不重新取（daily 寫入期間版本隨每次 commit 變，避免重新取一直追著寫入跑），下次掛載或回到視窗時才讀。後端關掉快取（沒有版本標頭）時一律 30 秒，與 #1666 前相同。個人資料寫入（`api.ts` 的 POST／DELETE 成功：持倉存檔與刪除、追蹤計畫加入與取消、風險額度）後，含個人推導欄位的查詢（`PERSONAL_FIELD_QUERY_ROOTS`：`stocks`、`candidates`）標為過期，畫面上的重新取。前端目前沒有切換自選的寫入；之後加上時走同一個 `post`／`del` 就涵蓋。
- **取消**：每個 `queryFn` 把 react-query 的 `signal` 傳給 `fetch`；換篩選（新的查詢鍵）或離開頁面（沒有人看這個查詢）時，還沒回來的請求被中止，晚到的回應不寫進快取，也不蓋掉新畫面。
- **漸進顯示**：各區塊各自載入（#1663）；個股清單的標題與篩選先畫，只有清單等資料（骨架），失敗時在原處寫「資料暫時無法載入。」與一顆「重試」（[UI_COPY_SPEC](../UI_COPY_SPEC.md)）。
- **分頁載入**：`/market` 與 `/stocks/:exchange/:symbol` 的頁面是各自的腳本（`App.tsx` 的 `MarketRoute`、`StockRoute`），ECharts 是獨立的 `echarts` chunk，React 與路由在 `vendor` chunk（`frontend/vite.config.ts`）。首頁一開只載 `index` 與 `vendor` 兩支，不含個股頁與 ECharts。
- **延後的圖表**：首頁名單的 K 線卡（`today/CandidateChart`、`candidates/MainstreamChart`）在寬版是名單右側的卡，位置進入視窗（前後 200px）才載入程式與 K 線資料：之前是同高的空白卡片（不標載入中，所以圖在畫面下方的頁面照樣算載入完成），進入視窗、程式還沒到時是同高的骨架。窄版的 K 線卡是使用者點開某列才掛上，點開就載入。
- **族群熱度走勢**（`themes/TrendChart`）：不等進入視窗，只是程式另外載（不進首頁的 `index`）。
- **返回保留**（[#1667](https://github.com/YiCheng0608/stock-lab/issues/1667)，使用者看到的行為見 [DESIGN_SYSTEM §4](../DESIGN_SYSTEM.md#4-版面與導航)）：列表的狀態放在網址查詢字串，預設值不寫、認不得的值當預設：個股清單 `?q=&type=stock|etf|ipo&watchlist=1&sort=<STOCK_SORTS>&page=<n>`（`App.tsx` 的 `stockDirectoryFromSearch`／`stockDirectorySearch`；為比較挑選時的 `compare`、`compare_as_of`（[#1670](https://github.com/YiCheng0608/stock-lab/issues/1670)）改篩選時照帶）、我的追蹤 `?q=&view=with_observation|all&etf=1`（`actions/actionTiers.ts` 的 `actionFiltersFromSearch`）、今日名單的熱門族群 `?groups=theme`（名單分頁籤原本就是 `?list=`）。改篩選用 `replace`，不新增瀏覽紀錄。我的追蹤各級「顯示更多」已載入的頁（cursor）放在該筆瀏覽紀錄的 `history.state`，改篩選時清空。返回時網址相同 → 查詢鍵相同 → 讀上面的資料快取，共用端點 10 分鐘內、個人頁面 30 秒內不重發請求。捲動與焦點由 `components/useReturnMemory.ts`（邏輯在 `returnMemory.ts`）依路由的 `location.key` 記：捲動時記下目前那筆的位置，點連結（滑鼠、觸控或 Enter）記下連結的 `href`；上一頁／下一頁（`POP`）回到記過的那筆時捲回原位（列表還在載入就每格重試，最多 3 秒，使用者先捲動或按鍵就停），再把焦點放回同一個 `href` 的可見連結（焦點已在別處時不動）；點連結（`PUSH`）捲到頂端、有 `#` 錨點時交給錨點；同路徑的導覽（改篩選、個股頁換分頁或研究截止日期，都用 `replace`）不動位置。程式執行時把 `history.scrollRestoration` 設為 `manual`（瀏覽器把它記在每一筆瀏覽紀錄上）；記憶只在這個分頁的記憶體內（最多 200 筆），所以重新整理，或從別的網站按上一頁回到本站時，頁面停在頂端，不還原捲動與焦點。導覽列搜尋送出（沒選建議按 Enter）是新的一次搜尋：以 `PUSH` 開 `/stocks?q=`，個股清單原本的類型、自選、排序與頁碼不帶過去（按上一頁可回到原本篩選的清單）。個股頁的「← 回到{列表}」讀同一份記憶：上一筆是列表時按下等於上一頁。
- **腳本載入失敗**：寫「頁面程式暫時無法載入」與「重試」，按了重載該段腳本；同一段第二次仍失敗（多半是部署後舊檔名已不存在）就整頁重新載入。程式已載入、只是畫面出錯時寫「這一區暫時無法顯示」，重試只重畫該段。

## 回復

- 後端：api 的環境設 `STOCK_API_CACHE=0` 後重啟 api，每個請求重新計算，不送共用標頭（個人端點仍送 `no-store`）。
- 首頁預先算好：`STOCK_HOME_PREWARM=off` 後重建 api，回到開頁時才算（在哪裡設見[首頁預先算好](#首頁預先算好)）。
- 已核實交易日：`STOCK_SESSION_CACHE=0`，每次呼叫重讀（[已核實交易日](#已核實交易日程序內)）。
- 前端：分頁載入可退回單一打包（`App.tsx` 的 `MarketRoute`、`StockRoute` 與 `DeferredChart` 改回靜態 import、拿掉 `vite.config.ts` 的 `manualChunks`）；或 revert #1666 的 PR。
