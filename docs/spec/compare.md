<!-- owns: 個股比較的端點、基準日、欄位定義、缺值原因碼與批次讀取 -->
# 個股比較

[#1670](https://github.com/YiCheng0608/stock-lab/issues/1670)（母單 [#1661](https://github.com/YiCheng0608/stock-lab/issues/1661) 第三批第 9 項）：選 2～5 檔，在同一個基準日並排列出相對強弱、量價、籌碼、營收、估值與風險。只陳述數值，不排名、不建議哪一檔較好，沒有 AI 判讀。程式在 [`backend/app/compare.py`](../../backend/app/compare.py)，頁面在 [`frontend/src/compare/`](../../frontend/src/compare/)；畫面與文案見 [PRODUCT_SPEC §2](../PRODUCT_SPEC.md#2-主導航與資訊順序)、[UI_COPY_SPEC §17](../UI_COPY_SPEC.md#17-個股比較)。

## 端點

`GET /api/compare?stocks=TWSE:2330,TPEx:6488&as_of=YYYY-MM-DD`

- `stocks`：`交易所:代號`，逗號分隔，只給一次（重複的 `stocks` 參數回 422：共用快取的鍵會把查詢排序，重複參數會拿到別次請求的順序）；照請求順序、重複的只留一次；1～5 檔（頁面至少 2 檔才發請求）。格式不對、沒有或超過 5 檔回 422。查無的代號照列，所有欄位 `not_found`。
- `as_of`：選填。基準日是加權指數在 `as_of`（沒有時為導覽列的資料日期，同 `/api/data-date`）當天或之前最近一個交易日；晚於最新資料日時用最新資料日。回應的 `requested_as_of` 是請求的值，頁面在兩者不同時寫明用了哪一天。
- 共用端點（[API 快取](api_cache.md#端點分類)）：回應不含持倉、追蹤或自選推導的欄位（`instrument` 只有交易所、代號、名稱、類型與產業，不用 `instrument_dict`）。選擇在網址；瀏覽器的 `localStorage`（鍵 `stock-lab.compare.recent`）另記住最近一次打開的比較，只供「加入比較」接續（[UI_COPY_SPEC §17](../UI_COPY_SPEC.md#17-個股比較) 入口，[#1725](https://github.com/YiCheng0608/stock-lab/issues/1725)），不送到伺服端，伺服端不存。

回應：

| 欄位 | 內容 |
| --- | --- |
| `as_of` | 基準日；沒有加權指數日線時為 null，所有欄位 `no_base_date` |
| `latest_as_of`、`data_as_of` | 導覽列的資料日期與該次 collect 的 `data_as_of` |
| `sessions` | 基準日選單：最新資料日（含）往前 60 個加權指數交易日，新到舊 |
| `sections` | 六組與各組的欄位，依顯示順序 |
| `items[]` | 每檔：`key`（`交易所:代號`）、`instrument`（查無時 null）、`metrics` |

每個欄位是 `{value, as_of, source, reason, detail}`：有值時 `reason` 為 null，`as_of` 是資料日期、`source` 是存的來源代碼；沒有值時 `value` 為 null、`reason` 是下方原因碼，不補 0、不換來源。來源列有、值是空白（`source_blank`）時仍帶該列的 `as_of` 與 `source`，其餘缺值兩者為 null。

## 時間軸與價格基準

「往前 n 個交易日」數加權指數的交易日，所以每檔的區間起訖是同兩天。價格一律換到基準日的價格基準（除權息、減資、分割以 `worker.pipeline._action_factor_by_bar` 同一個因子，與族群分數、題材熱度相同；DB 的 `adj_close` 是原始收盤，不用）。區間內任一交易日沒有日線就沒有值（`window_gap`），不跳過、不內插。

## 欄位

| 組 | 欄位 | 定義 | 單位 |
| --- | --- | --- | --- |
| 相對強弱 | `rs_market_20d` | 20 日報酬 − 加權指數 20 日報酬（指數用原始收盤） | 比率 |
| 相對強弱 | `rs_group_20d` | `rs_market_20d` − 所屬官方產業（`official_industry`，基準日有效的 `member`；有多個時取 id 最小）基準日 `group_daily_scores.relative_return_20d`（成員 20 日超額報酬的平均，[hot_group](hot_group.md)）；`detail` 帶產業名 | 比率 |
| 量價 | `change_1d` | 基準日與前一交易日收盤的漲跌幅 | 比率 |
| 量價 | `return_20d` | 20 個交易日的漲跌幅 | 比率 |
| 量價 | `volume_ratio_20d` | 基準日成交量 ÷ 前 20 個交易日（不含基準日）平均成交量 | 倍 |
| 籌碼 | `institutional_net_1d` | 外資、投信、自營商買賣超合計（三項都有才加總） | 股（頁面換張） |
| 籌碼 | `institutional_net_5d` | 最近 5 個交易日（含基準日）的合計，每一天都要有 | 股 |
| 營收 | `revenue_yoy` | 可得日（`announcement_date`）在基準日當天或之前、月份最新的一筆的來源年增率（`yoy` ÷ 100）；`as_of` 是該月第一天，`detail` 帶月份與可得日 | 比率 |
| 估值 | `pe_ratio`、`pb_ratio`、`dividend_yield` | 基準日當天交易所公布的本益比、股價淨值比、殖利率（`valuation_daily`，殖利率 ÷ 100）；`detail` 帶財報年季 | 倍、倍、比率 |
| 風險 | `volatility_20d` | 20 個日報酬的樣本標準差 × √252 | 比率 |
| 風險 | `max_drawdown_60d` | 60 個交易日內從前高的最大跌幅（≤ 0） | 比率 |

## 缺值原因碼

先判整檔在基準日的狀態，價格類欄位（相對強弱、量價、風險）沿用它；籌碼與估值在停牌、尚未上市時沿用，其餘照各自來源判。

| 原因碼 | 何時 |
| --- | --- |
| `not_found` | 查無此股票 |
| `no_base_date` | 請求日（含）以前沒有加權指數日線可當基準日（`as_of` 早於所有資料，或加權指數日線未收集） |
| `not_listed` | 基準日（含）以前沒有任何日線 |
| `halted` | 基準日的日線 `is_suspended`，或沒有日線而 `trading_halts` 涵蓋基準日 |
| `no_bar` | 基準日沒有日線，也沒有停牌紀錄 |
| `new_listing` | 第一根日線晚於區間起點，且上市日（主檔 `listing_date`）晚於區間起點；主檔沒有上市日時改看第一根日線是否在基準日前 120 天內。`detail` 的 `need`、`have` 是需要與現有的天數。月營收：上市日（沒有時第一根日線）在基準日前 120 天內且還沒有已公布的月份 |
| `short_history` | 第一根日線晚於區間起點，但不是新上市（上市日早於區間起點，日線從較晚才有） |
| `window_gap` | 區間內有交易日沒有日線（`detail.missing`） |
| `taiex_missing` | 加權指數的交易日不足一個區間，或區間內加權指數沒有收盤 |
| `not_applicable` | ETF 的產業相對強弱、月營收與估值 |
| `no_group` | 基準日不屬於任何有效的官方產業 |
| `group_not_scored` | 所屬產業基準日沒有族群分數 |
| `not_published` | 來源在基準日（或區間內某一天）沒有列：還沒公布或還沒收集。籌碼列只有融資、沒有法人檔（`institutional_source` 空）時同沒有列 |
| `source_blank` | 來源的列存在、該值留空（例：虧損時交易所不計算本益比） |

## 批次讀取

一次請求的 SQL 句數不隨檔數增加（[#1664](https://github.com/YiCheng0608/stock-lab/issues/1664) 的規則）：標的、加權指數交易日（選單與區間各一句）、區間日線（所有檔與加權指數一起）、每檔第一根日線（`GROUP BY`）、公司行動、停牌、產業與分數、籌碼、月營收（每檔最新一筆，`ROW_NUMBER`）、估值各一句。`backend/tests/test_compare.py` 在記憶體 DB 上數 2 檔與 5 檔的句數（相同），並核對各原因碼、同一基準日與價格基準。

正式 DB 副本上 5 檔比較的量測見 [#1670](https://github.com/YiCheng0608/stock-lab/issues/1670) 的回報（AC-3，`tools/perf/requests.json` 的 `compare-5`）。

## 回復

頁面與入口是獨立的：拿掉入口元件（`frontend/src/compare/AddToCompare.tsx` 的三處引用）即停用；必要時 revert 單一 PR。
