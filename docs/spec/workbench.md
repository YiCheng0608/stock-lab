<!-- owns: 選股工作台的頁面位置與區塊、族群 5／10／20 日輪動的定義、工作台端點的個人資料隔離、flow 端點的存表與版本規則 -->
# 選股工作台

[#1669](https://github.com/YiCheng0608/stock-lab/issues/1669)（母單 [#1661](https://github.com/YiCheng0608/stock-lab/issues/1661) 第三批第 8 項）：一頁看我的股票、族群資金流與 5／10／20 日輪動，以及熱門股在短線、波段名單裡的狀態。計算沿用[早報資訊區 `briefing_flow_v2`](briefing_flow.md)（#1605），不另訂口徑。整頁是描述，不是選股規則：不進候選池、名單、分數或通知，頁面沒有「買進」之類的指示。定案見 #1669 [決定 7894753734](https://github.com/YiCheng0608/stock-lab/issues/1669#issuecomment-7894753734)。

本文是契約，由下列實作單做出來，四張都已完成（能力狀態見 [CAPABILITIES](../CAPABILITIES.md)）。`flow` 端點與輪動計算已由 #1709 做出（`backend/app/group_flow.py`，早報 `worker.briefing_flow` 讀同一份）。`hot-stocks`、`mine` 已由 #1710 做出（`backend/app/list_status.py`，名單狀態的判定與早報同一份）。#1717 讓 daily 存表、`flow` 端點先讀表（[存表](#存表)）。頁面 `/workbench` 由 #1711 做出（`frontend/src/workbench/`，文案見 [UI_COPY_SPEC §19](../UI_COPY_SPEC.md#19-選股工作台)）。

## 實作單

依序做，後一張等前一張合併（GitHub blocked-by），排在 #1661 本批之後：

| 順序 | 單 | 內容 | 依賴 |
| --- | --- | --- | --- |
| 1 | [#1709](https://github.com/YiCheng0608/stock-lab/issues/1709) | 族群資金流與 5／10／20 日輪動：計算與共用 API（[端點](#端點) `flow`） | #1669 |
| 1a | [#1717](https://github.com/YiCheng0608/stock-lab/issues/1717) | `flow` 的 daily 存表，端點先讀表（[存表](#存表)） | #1709 |
| 2 | [#1710](https://github.com/YiCheng0608/stock-lab/issues/1710) | 熱門股名單狀態與「我的關注」API（`hot-stocks`、`mine`） | #1709 |
| 3 | [#1711](https://github.com/YiCheng0608/stock-lab/issues/1711) | 選股工作台頁面 `/workbench` | #1709、#1710 |

## 頁面位置

新頁 `/workbench`「選股工作台」，**不在主導航**（主導航維持六項，[PRODUCT_SPEC §2](../PRODUCT_SPEC.md#2-主導航與資訊順序)）。入口兩個：今日名單「熱門族群」區塊標題列、族群頁頁首。PRODUCT_SPEC §2 表格的那一列由 #1711 加。

## 區塊

依序四區，各自載入、各自重試。頁面只放名單、數字、來源與日期（[PRODUCT_SPEC §1](../PRODUCT_SPEC.md#1-產品目標與第一版範圍)，#729），不放說明段落。頁首沿用首頁的頁首資料列與大盤一行（`GET /api/home/summary`），連到 `/market`。

| 區 | 內容 | 讀 |
| --- | --- | --- |
| 我的關注 | 持股、進行中的追蹤計畫、自選的股票，每檔一列：來源標籤（持股／追蹤／自選，可多個）、所屬產業與題材（T 有效的 `member`）及其 5／10／20 日升溫退潮、在短線與波段名單的狀態。排序：持股 → 追蹤 → 自選，同類依代號。一檔都沒有時一行空狀態小字 | `mine`＋`flow` |
| 族群資金流 | 分頁「產業｜題材」（`?board=industry|theme`，兩榜不混）：熱門前 5（名次、5 日前名次）、成交額占比、占比變化、1／5 日相對強度、廣度、升溫退潮、代表股 3 檔；流入、流出各前 3。定義同 [briefing_flow 族群資金流](briefing_flow.md#族群資金流) | `flow` |
| 5／10／20 日輪動 | 同一個分頁下每個群組一列：T 的占比、所選窗口（`?window=5|10|20`，預設 5）的占比變化與相對強度、三個窗口的升溫／退潮／分歧並排。預設依名次排，可切依占比變化排（`?sort=`） | `flow` |
| 熱門股名單狀態 | 短線、波段分開：熱門族群代表股在兩份 AI 名單各一個狀態，判定與文字同 [briefing_flow 名單狀態](briefing_flow.md#名單狀態)；各標名單日與今日狀態（#1603 的「今日新單／補跑／今日失敗：原因…」）。入選的列連到 `/ai-picks`；不顯示價位 | `hot-stocks` |

- **資料日期**：每區一個來源行與資料日。資金流、輪動寫資料日 T；熱門股名單狀態另寫名單日 D。與頁面日期同一天不重畫日期 badge（[DESIGN_SYSTEM §7](../DESIGN_SYSTEM.md#7-資料與狀態的視覺語言)）。來源行用中文名，不寫版本代碼。
- **空資料**：讀不到一律「—」加 muted 原因，不補 0，規則同 briefing_flow：T 當天沒有任何成員有可用成交金額時，端點的 `share`、`share_change_pp_*` 是 `null`、`trend_*` 是 `no_data`，也不進流入、流出（`workbench_flow_v2`，[#1734](https://github.com/YiCheng0608/stock-lab/issues/1734)）。頁面以 `share` 為 `null` 為準：當天有總額（`total_turnover` 有值）就把占比與占比變化寫「—」與「成員都沒有成交金額」、不另標 N 檔；沒有總額才寫「當天沒有成交總額」。不用 `turnover_missing` 判斷，因為它只數 T 有收盤價、卻沒有可用成交金額的成員，T 停牌的成員不算（例如 1 檔停牌、1 檔沒有成交金額的族群是 2 檔中的 1 檔）。占比有值、部分成員無成交金額時，該列標「N 檔無成交金額」；我的關注的產業、題材欄在 `flow` 載入中、失敗、`industry_ids` 為 `null`（沒有資料日）與空陣列（T 當天不屬於任何有效族群）時各寫各的原因；前 N 日任一天占比無資料 → 占比變化無資料；有報酬的成員不足 3 檔 → 相對強度無資料；任一項無資料 → 升溫退潮「無資料」；名次來源當天沒有列 → 整榜「無資料（原因）」；名單未產出 → 「今天名單未產出（原因）」。
- **推論**：資金流與輪動是規則計算，不標推論。熱門股名單狀態與我的關注的短線、波段欄（「入選第 N 名」「池內第 N 名，AI 未挑」）是 AI 名單的結果：這兩區的標題列各一個「AI 推論」badge 與名單日，來源行寫 AI 名單，區塊內不逐列重複（#1711 review 裁定）。不顯示 AI 價位，價位與「AI 推論，未經驗證」在 `/ai-picks`。
- **個人化**：含我的股票的群組標「我的 N 檔」（N 是 `mine` 裡 `industry_ids`／`theme_ids` 含該群組的股票數），代表股是我的股票時標「我的」；「我的先」把含我的股票的群組排前面（多的先），其餘照名次。分頁、窗口與排序都在網址（`?board=industry|theme`、`?window=5|10|20`、`?sort=rank|change|mine`，預設值不寫），返回保留同 [#1667](api_cache.md#前端)。前端的查詢鍵是 `workbench-flow`、`workbench-hot-stocks`（共用、隨 `X-Data-Version`）與 `workbench-mine`（個人），三者都不帶分頁、窗口、排序或個人參數；分頁、窗口與排序只在前端切換，不另發請求。

## 5／10／20 日輪動

描述族群資金的變化，不是選股規則。交易日、群組與成員（T 當天有效的 `member`，`stock`／`ipo`，群組 `active`）、榜別、成交金額可用與否（`turnover_status=available`；缺值不當 0，記 `turnover_missing`）、價格基準（`app.candidate_pool.load_bars`，公司行動調整）都同 [briefing_flow](briefing_flow.md)。

- **占比** `share(d)` ＝ 成員在 d 的可用成交金額合計 ÷ d 當天全部 stock／ipo 的可用成交金額；當天沒有總額，或成員全部沒有可用成交金額時無資料（不是 0）。
- **占比變化**（百分點）`Δ_N ＝ share(T) − 平均(share(T−N … T−1))`，N＝5、10、20。N＝5 就是 briefing_flow 的「占比變化」，網站與早報同一個數。前 N 日任一天無資料，`Δ_N` 無資料。需要 T 與前 20 個交易日。
- **相對強度** `RS_N` ＝ 成員 N 日報酬的等權平均 − TAIEX 同期 N 日報酬，N＝1、5、10、20；有 N 日報酬的成員不足 3 檔時無資料。10、20 日也由這個計算產生，不讀 `group_daily_scores.relative_return_*`（只有產業榜）。
- **升溫／退潮／分歧** `trend_N`：`Δ_N > 0` 且 `RS_N > 0` 升溫；兩者都 < 0 退潮；其他分歧；任一無資料就是無資料。N＝5、10、20。
- **廣度**只算 T 當天（同 briefing_flow），沒有 10、20 日廣度。

## 端點

| 端點 | 類別（[API 快取](api_cache.md#端點分類)） | 內容 |
| --- | --- | --- |
| `GET /api/workbench/flow?date=YYYY-MM-DD` | 共用 | 不給 `date` 時取最新資料日。產業、題材兩榜每個 T 有有效成員（stock／ipo，`member`）的 active 群組的名次、5 日前名次、成員數、`share`、`Δ_5/10/20`、`RS_1/5/10/20`、廣度、`trend_5/10/20`、`turnover_missing`、代表股；`inflow[]`／`outflow[]`；整榜無資料時 `empty_reason` |
| `GET /api/workbench/hot-stocks?session_date=YYYY-MM-DD` | 共用 | 不給時取最新一個有 champion 判讀（完成或失敗）的名單日 D；T 是 D 之前最後一個交易日。兩榜熱門前 5 的代表股各帶短線、波段的狀態（`code`、`label`、`detail`），兩份名單的今日狀態與名單日 |
| `GET /api/workbench/mine?session_date=YYYY-MM-DD` | 個人（`no-store`） | 名單日同 `hot-stocks`。我的股票：持股（`shares > 0`）、進行中（`pending`／`triggered`，[追蹤計畫狀態](tracking.md#使用者追蹤計畫)）的追蹤計畫、自選；每檔來源標籤、T 有效的產業與題材 id、兩份名單的狀態 |

### `flow` 的欄位

T 是 `date` 當天或之前最後一個 TAIEX 交易日；不給 `date` 時用導覽列的資料日（`/api/data-date`），沒有時取最新一個 TAIEX 交易日。數值都是比例（`share`、`rs_*`、`return_1d`），只有 `share_change_pp_*` 是百分點；無資料一律 `null`，不補 0。

| 欄位 | 內容 |
| --- | --- |
| `version`、`spec` | `workbench_flow_v2`（v1 把成員全缺的占比算成 0，#1734 改成無資料）、本文路徑 |
| `source` | `stored`（讀 daily 存的表）或 `computed`（表裡沒有那一天，現算）；兩者其餘欄位逐字相同（[存表](#存表)） |
| `requested_date` | 計算用的日期（`date`，或預設的資料日）；`data_date` 是 T |
| `sessions`、`windows` | T 與它之前最多 20 個 TAIEX 交易日（舊到新）；`[5, 10, 20]`。歷史不足 N＋1 天的窗口無資料 |
| `total_turnover` | T 全部 stock／ipo 的可用成交金額 |
| `empty_reason` | 找不到任何 TAIEX 交易日時 `no_taiex_session`，此時 `boards` 是空的 |
| `boards.<industry\|theme>` | `board`、`label`、`rank_source`（`hot_group_v1`／`theme_heat_v1`）、`rank_date`（T，名次來源當天沒有列時 `null`）、`prior_rank_date`（T−5，那天沒有名次時 `null`）、`empty_reason`（名次來源當天沒有列時 `no_hot_group_v1`／`no_theme_heat_v1`，頁面整榜寫無資料；其餘欄照算、名次全為 `null`）、`groups[]`、`inflow[]`、`outflow[]` |
| `groups[]` | 該榜每個 T 有有效成員（stock／ipo，`member`）的 active 群組（沒有有效成員的群組不列），依名次排（沒名次的排後面，同名次依 `group_id`）：`group_id`、`name`、`rank`、`prior_rank`（T−5 的名次）、`members`（T 有效成員數）、`with_return`（有 1 日報酬的成員數）、`share`、`share_change_pp_5／10／20`、`rs_1d／5d／10d／20d`、`breadth`（`up`／`down`／`flat`）、`trend_5／10／20`（`warming`／`cooling`／`mixed`／`no_data`）、`turnover_missing`、`representatives[]` |
| `representatives[]` | T 可用成交金額最大的 3 檔成員：`instrument_id`、`exchange`、`symbol`、`name`、`turnover`、`return_1d`；不含名單狀態（在 `hot-stocks`） |
| `inflow[]`／`outflow[]` | 同 briefing_flow「占比變化最大」：`share_change_pp_5` 有值且至少 3 檔有報酬的群組中，流入（> 0）、流出（< 0）各前 3：`group_id`、`name`、`share_change_pp_5` |

### `hot-stocks`、`mine` 的欄位

名單日 D 是 `session_date`；不給時取最新一個有兩份名單任一份 champion 判讀已結束（`done`／`failed`／`rejected`）的 D，都沒有時 `session_date` 為 `null`、`empty_reason=no_ai_list_reading`。T 是 D 之前最後一個 TAIEX 交易日，沒有時 `data_date` 為 `null`、`empty_reason=no_taiex_session`（`hot-stocks` 的 `boards` 是空的，`mine` 的產業、題材 id 為 `null`）。

| 欄位 | 內容 |
| --- | --- |
| `version`、`spec` | `workbench_hot_stocks_v1`／`workbench_mine_v1`、本文路徑 |
| `requested_session_date`、`session_date`、`data_date` | 請求的名單日、用的名單日 D、資料日 T |
| `inference` | `推論`：狀態是 AI 名單的結果，頁面在區塊標題列標一次 |
| `lists.<short\|hold>` | `kind`、`label`（短線／波段）、`status`（判讀列的狀態：`done`／`failed`／`rejected`／`missing`／`error`）、`reason`、`reason_text`（未完成時 #1603 的原因文字）、`list_date`、`pool_versions`（短線讀 `SHORT_POOL_VERSIONS`、波段讀 `CANDIDATE_POOL_VERSIONS`）、`pool_read`、`pool_note`、`briefing`（`app.ai_list.briefing` 的今日狀態：`state`、`text`「今日新單／補跑／今日失敗：原因…」等；讀不到時 `null`） |
| `status.<short\|hold>` | 每檔在該名單的狀態：`code`、`label`、`detail`，判定同 [briefing_flow 名單狀態](briefing_flow.md#名單狀態)。`code`：`selected` 入選（「第 N 名」）、`ranked` 排序（「池內第 N 名，AI 未挑」）、`cap` 限額、`outside_pool` 候選池外、`risk` 風險、`levels` 價位失效、`no_data` 無資料（`detail` 寫原因；名單未產出是「今天名單未產出（原因）」） |
| `boards.<industry\|theme>`（`hot-stocks`） | `board`、`label`、`rank_source`、`rank_date`、`empty_reason`（同 `flow`）、`groups[]`：熱門前 5（T 的名次，同 briefing_flow 熱門族群）的 `group_id`、`name`、`rank`、`representatives[]`（T 可用成交金額最大的 3 檔：`instrument_id`、`exchange`、`symbol`、`name`、`turnover`、`status`） |
| `stocks[]`（`mine`） | `instrument_id`、`exchange`、`symbol`、`name`、`sources`（`holding`／`plan`／`watchlist`，可多個）、`industry_ids`、`theme_ids`（T 有效的 `member`、active 群組）、`status`；依持股 → 追蹤 → 自選、同類依代號排 |

- 三支都只讀、不寫 DB。名單狀態的判定與早報同一份 `app.list_status` 的 `list_context`／`status_of`，短線讀 `SHORT_POOL_VERSIONS`、波段讀 `CANDIDATE_POOL_VERSIONS`（[共用表的讀取規則](short_pool.md#存放與讀取)）。
- **個人資料隔離**（#1666）：兩支共用端點的回應不含持股、追蹤、自選推導的欄位，也不收個人參數；個人資料只由 `mine` 提供，前端把兩邊合併來標「我的 N 檔」與排序。計時紀錄照 #1661 共通規則 2，不記持股與查詢值。
- 效能目標：正式 DB 唯讀副本、關快取，30 次串行請求 P95 ≤ 1.5 秒（#1661 共通規則 1）。

### 存表

[#1717](https://github.com/YiCheng0608/stock-lab/issues/1717)（定案 [7897053224](https://github.com/YiCheng0608/stock-lab/issues/1717#issuecomment-7897053224)）：現算要讀約 2,000 檔 × 21 天的日線與成交金額，關快取 P95 約 2 秒（#1709），所以 daily 先存好。

- **表**：`workbench_flows`，每個 T 與 `version` 一列，`payload_json` 存 `flow` 的整份回應（`requested_date` 存 T），另有 `computed_at`、`code_head`（寫入時的 `STOCK_GIT_HEAD`）。由 daily 最後一步 workbench_flow 與 `worker.cli workbench-flow` 寫（[排程](../ops/SCHEDULING.md#選股工作台族群資金流)）。同一 T 與版本重寫時先刪後寫，內容相同。
- **讀**：端點先求 T，表裡有 `(T, 目前版本)` 就回存的那份，`requested_date` 換成這次請求的值，加上 `source=stored`。沒有就照上面的定義現算，加上 `source=computed`，不寫表。兩者其餘欄位逐字相同；`computed_at` 不進回應。
- **版本**：讀表只認目前的 `version`（`app.group_flow.WORKBENCH_VERSION`）。改公式、欄位或口徑時要升版（例如 `workbench_flow_v2`），舊列就不再讀，端點改回現算；部署後用 `workbench-flow --since` 補新版。舊版的列留著不刪。
- **快照**：存的是 T 當晚的結果，之後上游改了不會跟著變。重算上游（`theme-heat --since`、補公司行動、改題材成員）後，要跑 `workbench-flow --since <最早受影響日>`。
  - 名次：存表步驟不等 analyze（hot_group）與 theme_heat 成功（`STEP_REQUIRES` 是空的）。當晚它們失敗時，存的是沒有名次的快照（整榜 `empty_reason`）；之後手動重跑時，存的是舊名次。重跑名次後同樣要跑 `workbench-flow --since`。
  - catchup：catchup 補抓的日子只 collect，不存表，端點照現算；要存就用 `workbench-flow --since` 補。

## 不放在工作台的

- **和既有頁面的界線**（不重做）：
  - 彙總成績（勝率、淨期望、回撤）是 [#1609 績效面板](perf_panel.md)；工作台不算任何報酬。
  - 逐筆的理由、價位、浮盈虧與推送狀態在 [`/ai-picks`](ai_list_trace.md)；工作台的入選列只連過去。
  - 並排比較在 [`/compare`](compare.md)；工作台的列可放「加入比較」。
  - 熱度分項、成員與走勢圖在族群頁；工作台的族群名稱連過去。
  - AI 名單、主流族群前 20、H2／X4 在首頁；工作台只列熱門股與我的股票在名單裡的狀態。
  - 完整市場環境在 `/market`；工作台只放一行。
- **候選池全部未入選股**：不放，和「熱門股」「我的關注」兩區重複；短線池不另開通用 API。
- **研究預覽與績效面板**：第一版不含 #1695 三區預覽、前瞻觀察名單、第五十九輪 BZ1 與 #1609 績效面板（#1 [決定 7894744626](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7894744626)）。

## 回復

三張單各自獨立：#1711 拿掉兩個入口與路由即停用頁面；端點沒有頁面讀它時可 revert 單一 PR。
