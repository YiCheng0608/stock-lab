<!-- owns: API 回應的快取分類、快取鍵、回應標頭、前端資料快取與分頁載入的規則 -->
# API 快取與前端載入

[#1666](https://github.com/YiCheng0608/stock-lab/issues/1666)（母單 [#1661](https://github.com/YiCheng0608/stock-lab/issues/1661) 第二批第 5 項）：資料沒變就不重算、不重抓；資料日期、程式版本或任何寫入一變就換新；個人資料不進共用快取。後端在 [`backend/app/response_cache.py`](../../backend/app/response_cache.py)，前端在 [`frontend/src/dataCache.ts`](../../frontend/src/dataCache.ts)、[`frontend/src/App.tsx`](../../frontend/src/App.tsx) 的 `MarketRoute`、`StockRoute`、`DeferredChart` 與 [`frontend/src/components/Deferred.tsx`](../../frontend/src/components/Deferred.tsx)。計時欄位與基準工具見 [PERF_TIMING](../ops/PERF_TIMING.md)。

## 端點分類

以路由模板（`/api/stocks/{exchange}/{symbol}`，不是實際路徑）分三類，清單在 `response_cache.py` 的 `SHARED_ROUTES`、`PERSONAL_ROUTES`：

| 類別 | 端點 | 處理 |
| --- | --- | --- |
| 共用 | `/api/data-date`、`/api/home/summary`、`/api/stocks`、`/api/stocks/{exchange}/{symbol}/bars`、`/api/themes`、`/api/theme-heat`、`/api/candidates`、`/api/mainstream`、`/api/h2`、`/api/strategy-lists/{strategy}`、`/api/glossary` | GET 的 200 JSON 存在 api 程序內（LRU）；回應帶快取標頭 |
| 個人 | `/api/home/holdings`、`/api/dashboard`（含持倉）、`/api/ai-list`（含每筆風險額度換算）、`/api/settings/risk`、`/api/actions`、`/api/actions/{exchange}/{symbol}`、`/api/stocks/{exchange}/{symbol}`（含持倉與追蹤）、`/api/portfolio`、`/api/portfolio/{position_id}`、`/api/tracking` 與 `/api/tracking/...` | 從不存；`Cache-Control: private, no-store`、`Vary: Authorization, Cookie` |
| 其他 | 其餘端點 | 不變 |

共用端點帶 `watchlist_only` 或 `held_only`（值不是 `false`／`0`／空）時當成個人處理。新增端點預設是「其他」；要進共用清單，回應裡不能有持倉、追蹤、設定或自選的選擇。

## 快取鍵與失效

共用回應的鍵是下列全部，任一項變了就不命中：

- 實際的請求路徑（含路徑參數：`/api/strategy-lists/h2` 與 `/x4`、各股的 K 線各是一筆）與排序後的查詢參數（參數順序不影響）。
- **資料日期**：與 `/api/data-date` 同一個 `as_of`（最近一次成功的官方擷取的資料日），每個寫入戳只查一次。
- **程式版本**：`STOCK_GIT_HEAD`，沒有時 `STOCK_IMAGE_TAG`，都沒有是 `dev`。
- **寫入戳**：DB 檔與它的 `-wal` 的大小與修改時間（排程的 daily、新聞與任何其他程序的 commit 都會動到），加上本程序在同一個 engine 上已 commit 的寫入次數（記憶體 DB 只有這個）。只讀的請求不動它；rollback 不算。
- 台北日曆日，與該 DB（engine）本身。

另有存活上限 `STOCK_API_CACHE_TTL_SECONDS`（預設 300 秒），給少數讀時鐘的畫面；筆數上限 `STOCK_API_CACHE_MAX_ENTRIES`（預設 512）。只存 200；錯誤、304 與非 JSON 不存。

## 回應標頭

| 標頭 | 共用 | 個人 |
| --- | --- | --- |
| `Cache-Control` | `no-cache`（瀏覽器每次帶 `If-None-Match` 問） | `private, no-store` |
| `ETag` | 鍵的雜湊；請求的 `If-None-Match` 是目前的值就回 304，不計算 | 無 |
| `X-Data-Date` | 鍵裡的資料日期（沒有時空字串） | 無 |
| `X-Data-Version` | 程式版本、資料日期、寫入戳與台北日的雜湊（16 字元）；前端用它判斷資料換了 | 無 |
| `X-Cache` | `miss`、`hit` 或 `revalidated`（304） | 無 |

這幾個標頭列在 CORS 的 `expose_headers`，前端跨來源也讀得到。開計時（`STOCK_PERF_TIMING`）時，共用請求的 `cache` 欄是 `true`（hit、304）或 `false`（miss）。

## 前端

- **資料快取**（`dataCache.ts`）：`api.ts` 的每個讀取把 `X-Data-Version` 交給 `dataCache`。看過版本之後，共用的頁面 10 分鐘內回訪、按上一頁都不再發請求；個人頁面（持倉、追蹤、AI 名單、我的追蹤、個股頁）與導覽列的資料日期維持 30 秒。任何回應帶來不同的版本時，所有快取標為過期，畫面上的重新取一次（進行中的請求除外）；距上次因版本重新取不到 30 秒時只標過期、不重新取（daily 寫入期間版本隨每次 commit 變，避免重新取一直追著寫入跑），下次掛載或回到視窗時才讀。後端關掉快取（沒有版本標頭）時一律 30 秒，與 #1666 前相同。
- **取消**：每個 `queryFn` 把 react-query 的 `signal` 傳給 `fetch`；換篩選（新的查詢鍵）或離開頁面（沒有人看這個查詢）時，還沒回來的請求被中止，晚到的回應不寫進快取，也不蓋掉新畫面。
- **漸進顯示**：各區塊各自載入（#1663）；個股清單的標題與篩選先畫，只有清單等資料（骨架），失敗時在原處寫「資料暫時無法載入。」與一顆「重試」（[UI_COPY_SPEC](../UI_COPY_SPEC.md)）。
- **分頁載入**：`/market` 與 `/stocks/:exchange/:symbol` 的頁面是各自的腳本（`App.tsx` 的 `MarketRoute`、`StockRoute`），ECharts 是獨立的 `echarts` chunk，React 與路由在 `vendor` chunk（`frontend/vite.config.ts`）。首頁一開只載 `index` 與 `vendor` 兩支，不含個股頁與 ECharts。
- **延後的圖表**：首頁名單的 K 線卡（`today/CandidateChart`、`candidates/MainstreamChart`）與族群頁的熱度走勢（`themes/TrendChart`）寬版右側的 K 線卡在位置進入視窗（前後 200px）才載入程式與 K 線資料（窄版是使用者點開某列才掛上，點開就載入）：之前是同高的空白卡片（不標載入中，所以圖在畫面下方的頁面照樣算載入完成），進入視窗、程式還沒到時是同高的骨架。熱度走勢不等進入視窗，只是程式另外載。腳本載入失敗時寫「頁面程式暫時無法載入」與「重試」，按了只重載該段腳本。

## 回復

- 後端：api 的環境設 `STOCK_API_CACHE=0` 後重啟 api，每個請求重新計算，不送共用標頭（個人端點仍送 `no-store`）。
- 前端：分頁載入可退回單一打包（`App.tsx` 的 `MarketRoute`、`StockRoute` 與 `DeferredChart` 改回靜態 import、拿掉 `vite.config.ts` 的 `manualChunks`）；或 revert #1666 的 PR。
