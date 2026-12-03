<!-- owns: short_pool_v1、短線池與候選池共用表時的讀取規則 -->
# short_pool_v1

短線池：每個交易日 T，在 20 日均量 ≥ 5,000 張的母體裡取 5 個來源的聯集，給短線名單（[#1231](https://github.com/YiCheng0608/stock-lab/issues/1231)）當候選來源。**不是買賣訊號**。依據是 #1 [決定 7384729572](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7384729572) 第 2 點與 #1223 [決定 7386772231](https://github.com/YiCheng0608/stock-lab/issues/1223#issuecomment-7386772231) 的 Q4（[#1229](https://github.com/YiCheng0608/stock-lab/issues/1229)）。程式在 `backend/app/short_pool.py`；它是[候選池](candidate_pool.md)的另一個版本，兩輪、寫了不改、層級與順序、欄位、早上那輪的新聞窗口都照候選池，本文只寫不同的地方。

## 母體

active 的 `stock`／`ipo`（不含 ETF），T 往前 20 個 TAIEX 交易日每天都有成交量，平均 ≥ 5,000 張（5,000,000 股）。缺一天量（沒有日線，或量是 null）就沒有平均、不算進母體，不當 0。程式是候選池的「流動」（`candidate_pool.liquid_ids`），門檻換成 `min_average_lots=5000`。5 個來源與早上那輪都只收母體內的股票。`summary_json.universe` 記母體檔數。

## 來源

| `source` | 層級 | 條件（預設值） | `value` | `data_date` | `source_ids` |
| --- | --- | --- | --- | --- | --- |
| `hot_theme` | 3 | 候選池的 `hot_theme`，同一個函式（熱度前 5 名與新聞爆量的題材），每題材最多 4 檔，但只從母體內的成員挑 | 同候選池 | 同候選池 | 同候選池 |
| `theme_rising` | 3 | 候選池的 `theme_rising`，同一個函式（5 個交易日前進 ≥ 5 名、T 在前 12 名、不在 `hot_theme` 前 5 名），每題材最多 3 檔，只從母體內的成員挑 | 同候選池 | 同候選池 | 同候選池 |
| `volume_up` | 5 | T 的量 ÷ 前 20 日均量 ≥ 1.5（`volume_ratio`），而且收紅（收盤 > 開盤） | `volume_ratio` | T | `market_bar:<id>` |
| `breakout20` | 5 | T 的收盤 > 前 20 根（`breakout_sessions`，不含 T）的最高價；某根沒有最高價時用它的收盤，連收盤都沒有就不算 | `close`、`prior_high` | T | `market_bar:<id>` |
| `chips_top20` | 5 | 三大法人近 5 個交易日淨買超股數 ÷ 近 20 日成交量，母體內前 20 名（`chips_top`），而且 > 0；5 天都要有外資值（候選池 `chips` 的同一個函式） | `institutional_ratio_5d`、`rank` | T | `chip_snapshot:<id>` |
| `morning_news` | 5 | 早上那輪，見下 | 同候選池 | 同候選池 | 同候選池 |

價格在 T 的公司行動基準上（同候選池）。`features_json` 與候選池同一組欄位。當天沒有熱度 run 時 `hot_theme`、`theme_rising` 0 檔，`summary_json.inputs` 記原因（同候選池）；T 沒有 TAIEX 日線時整輪失敗、不寫。

## 層級與上限

- 層級、順序與取捨照 `candidate_pool_v1`（[層級與上限](candidate_pool.md#層級與上限)，不保留名額：`market_reserve`、`tier4_reserve` 都是 0）：層級 3 先、依題材名次與龍頭先；層級 5 依來源數、再依 5 日報酬絕對值。
- 晚上那輪上限 60（`evening_cap`），同一題材 4（`theme_cap`）；沒選入的也存，記 `cap`／`theme_cap`。
- 門檻都是 `ShortPoolConfig` 的設定值，每個 run 存進 `config_json`（只存這個池讀的鍵，加 `version`、`spec`、`tiers`）。

## 兩輪

| 輪 | 誰跑、何時 | 內容 |
| --- | --- | --- |
| 晚上 | daily 的 `short_pool` 步驟，排在 `candidate_pool` 之後（[SCHEDULING](../ops/SCHEDULING.md#短線池)） | 5 個來源的聯集，上限 60 |
| 早上 | 08:20 的 `preopen`，排在候選池的早上那輪之後 | 候選池早上那輪的規則（`candidate_pool.morning_entries`，同一個新聞窗口），只收母體內、晚上沒選入的股票；上限 10（`morning_cap`），同題材上限把晚上那輪已選入的算進去 |

- 早上那輪找的是短線池自己的晚上那輪（`base_run_id`），沒有就 `skipped reason=no_evening_run`。
- 寫了不改：每個 `trading_date`、`phase` 一份；重跑回傳已存的 run（`already_stored`）。

## 存放與讀取

- 存在 `candidate_pool_runs`／`candidate_pool_items`，`version=short_pool_v1`，欄位同[候選池](candidate_pool.md#存放與讀取)；`summary_json` 沒有 `liquid_universe` 與 `reserve`，改記 `universe`。不用 migration。
- **共用表的讀取規則**（#1223 決定 7386772231 的條件）：讀這兩張表的程式都依版本篩。候選池的讀取端（`stored_run`、`/api/candidate-pool`、早盤 AI 與 AI 名單的輸入、`candidate_pool_score` 與經它的每月檢討）只讀 `CANDIDATE_POOL_VERSIONS`，看不到短線池；短線池只讀 `SHORT_POOL_VERSIONS`。新增讀取端時照這條，並加一支「同一天另有另一個池的 run 時輸出不變」的測試。
- 目前只有短線名單（#1231）讀這個池；沒有 API。
- 手動：`python -m worker.cli short-pool --date <日> [--phase morning --now <時點>] [--dry-run]`（[CLI](../ops/CLI.md#現有-worker-cli)）。

## 限制

同[候選池的限制](candidate_pool.md#限制)：晚上那輪寫了不改、23:00 的法人重抓改寫 T 的籌碼、早上那輪的新聞窗口過了就補不回。
