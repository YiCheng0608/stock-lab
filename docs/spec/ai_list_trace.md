<!-- owns: AI 推薦逐筆的端點、推送狀態（實際推送／補跑／未推送／無發送紀錄）、逐筆的目前浮盈虧與結果的讀法 -->
# AI 推薦逐筆

[#1671](https://github.com/YiCheng0608/stock-lab/issues/1671)（母單 [#1661](https://github.com/YiCheng0608/stock-lab/issues/1661) 第三批第 10 項）：AI 名單的每一筆可以追：是實際推送還是補跑、用了哪個模型與提示版本、理由、進場區與停損目標、之後的浮盈虧與結果。只讀既有紀錄，不重算、不補寫歷史，不改 AI 名單產出。程式在 [`backend/app/ai_list_trace.py`](../../backend/app/ai_list_trace.py)，頁面在 [`frontend/src/aiTrace/`](../../frontend/src/aiTrace/)。彙總（勝率、淨期望、回撤）是 [#1609](https://github.com/YiCheng0608/stock-lab/issues/1609) 的，本頁只逐筆。

## 讀哪些紀錄

| 內容 | 來源 |
| --- | --- |
| 名單、模型與提示版本、生成時間 | `ai_list_readings` 的 champion（`role=champion`）`done` 列：`prompt_version`、`prompt_sha256`、`model_alias`、`llm_model`、`trigger`、`finished_at`（[AI 名單紀錄](ai_list.md#紀錄)）。挑戰者（`role=challenger`）不顯示、不送通知，不列 |
| 每檔的判讀、理由、價位 | `ai_list_picks`：判讀方式、`reasons_json`、`exit_conditions_json`、核對過的 `display_levels_json`（過了有效期也照列，這是紀錄、不是今日訊號）；核對不過寫「價位未通過核對，未顯示」 |
| 推送 | `notify_sends`（[每日 Telegram 通知](../ops/SETUP.md#每日-telegram-通知) 的發送紀錄，#1603） |
| 結果 | `ai_list_scores` 的 `scope=stock` 列，依份別讀各自的口徑：持有 `ai_list_score_v1`（`t5`、`t20`，[對答案](ai_list.md#對答案)）、短線 `ai_short_score_v1`（`t1`、`t3`、`t5`，[ai_short 對答案](ai_short.md#對答案)） |
| 加入追蹤 | `tracking_plans` 未取消的那筆（`ai_list_pick_id`）的狀態 |

## 推送狀態

每份名單一個，依序取第一個成立的：

| 狀態 | 文字 | 條件 | 說明句 |
| --- | --- | --- | --- |
| `rerun` | 補跑 | `app.ai_list.is_rerun`：`trigger` 不是 `scheduler`，或 `finished_at` 晚於那天台北 08:45（同今日狀態的「補跑」，[顯示](ai_list.md#顯示)） | 「{手動／模擬／排程}執行，{HH:MM} 完成，不在 08:45 的通知裡」；之後有送出紀錄時接「；{HH:MM} 另行送出」 |
| `pushed` | 實際推送 | `notify_sends` 有一列 `outcome=sent`、`reading_id` 是這份、`session_date` 是這份的 D、`kind` 相同（排程或手動送出都算；先失敗後成功也是） | 「{HH:MM} 送出」（最早一則） |
| `no_record` | 無發送紀錄 | 表裡沒有任何列，或 D 早於表裡最早的 `session_date`（[#1603](https://github.com/YiCheng0608/stock-lab/issues/1603) 部署前的名單可能已送出，不知道；預設色，不是警示） | 「尚無發送紀錄」；「發送紀錄自 {MM/DD} 起才有」 |
| `not_pushed` | 未推送 | 其他（紀錄開始之後，這份沒有 `sent`） | 有 `outcome=failed` 的列「送出失敗」，否則「沒有發送紀錄」 |

- 後來某天早上以「舊單」送出這份名單（`stale_date`）不算它的推送，另一份別的那則也不算。
- 和 #1602 共通規則第 2 點的三種來源（[回測資料盤點](backtest_data.md)）：`pushed`、`no_record` 與 `not_pushed` 都是那天 08:45 的名單（`live_push` 的列；後兩者只是沒有送出紀錄），`rerun` 不是 `live_push`。本頁不列歷史模擬（規則名單）與新模型重跑。

## 目前與結果

- **結果**：每檔照份別的主要 horizon（短線 `t5`、持有 `t20`）讀那一列；`ai_levels` 的 `first_trigger` 是 `target_1_hit`「達標」、`invalidated`「停損」，可比而沒觸發（持有到期、短線 `time_exit`）「到期」；不可比時 `not_filled_by_horizon`「未成交」；主要 horizon 之前的 horizon（持有的 `t5`）還在途中，可比而沒觸發寫「途中 {報酬}」（`midway`）、沒成交寫「尚未成交」（`midway_waiting`），不寫「到期」「未成交」、`gap_above_target`／`gap_below_invalid`「未進場（開盤跳過目標或停損）」、其他「無法比較」；`ai_levels` 是 null「價位未通過核對」；短線的 `t1`、`t3` 沒有 `ai_levels`，寫「開盤買進持有 {報酬}」。報酬照存的值（含滑價與 30 bps 成本），另列同一列的 `open_hold` 報酬。
- **目前**（主要 horizon 還沒寫入、價位核對過）：用核對過的價位以 `tracking_v2`（`app.tracking.track_path`＋`settle`，和對答案同一組）走名單日之後已存的日 K（`worker.pipeline._tracking_inputs`，到台北今天為止，短線最多 5 根、持有最多 20 根），讀最後一根：沒成交「未成交」、開盤跳過「未進場」、已碰目標「已達標」、已碰停損「已停損」、持有中「模擬浮盈虧 {報酬}」（最後一根收盤，含成本），一律接「（{MM/DD} 收盤）」標價格日期；名單日之後還沒有日 K「名單日後還沒有日 K」。只在回應時算，不寫 DB。

## 端點

`GET /api/ai-list/trace?kind=short|hold&before=YYYY-MM-DD&days=N`：`kind` 不給是兩份；`days` 1～30、預設 10，是有 champion `done` 名單的 D 數，`before` 之前（不含）由新到舊。個人端點（含追蹤計畫，[API 快取](api_cache.md#端點分類)）。

| 欄位 | 內容 |
| --- | --- |
| `kind`、`today`、`mark`、`inference`、`note` | 查的份別、台北今天、「AI 推論，未經驗證」、「推論」、模擬口徑句 |
| `records_since` | `notify_sends` 最早的 `session_date`（沒有是 null） |
| `days`、`next_before` | 這頁的 D；還有更早的時是這頁最早的 D（下一頁的 `before`），否則 null |
| `readings[]` | `reading_id`、`kind`、`kind_text`、`title`、`session_date`、`list_date`、`sequence`、`trigger`、`prompt_version`、`prompt_sha256`、`model_alias`、`llm_model`、`finished_at`（UTC）、`finished_text`（台北 HH:MM，不是 D 那天時 MM/DD HH:MM）、`push`（`state`、`text`、`detail`、`sent_at`、`send_ids`、`failed_ids`）、`pick_count`、`empty_reason`、`picks[]` |
| `picks[]` | `pick_id`、`rank`、`symbol`、`exchange`、`name`、判讀方式（`setup`、`setup_text`、`basis_text`、`confidence_text`、`method_text`）、`reasons`、`exit_conditions`、`levels_status`、`levels`、`levels_text`、`entry_condition`、`risk_reward`、`valid_sessions`、`valid_until`、`results[]`（每個已寫入的 horizon：`score_id`、`horizon`、`horizon_text`、`score_version`、`state`、`return`、`text`、`end_date`、`execution_date`、`execution_price`、`first_trigger`、`reason`、`open_hold_return`、`open_hold_excess`）、`result`（主要 horizon 那筆或 null）、`primary_horizon`、`primary_horizon_text`、`current`（`state`、`text`、`return`、`price_date`、`price_source`、`sessions`、`execution_date`、`execution_price`，或 null）、`plan`（`{id, status}` 或 null） |

## 頁面

`/ai-picks`（不在主導航）：入口是今日名單 AI 名單區塊最後一行（當天沒有名單、產出失敗時也有）與我的追蹤 AI 計畫卡的「AI 推薦逐筆追蹤」（計畫卡在 640px 以下收進「更多」；入口的樣式由入口元件自己帶，不靠本頁的延遲載入）（計畫卡的連結帶 `?kind=`、`?before=`（D 的隔天）與 `#ai-pick-<id>`，開在那一檔）。分頁籤「全部／短線／持有」（`?kind=`），每份名單一張卡，「更早的名單」「回到最新」換頁；頁首一行小字是 `note`（報酬是模擬值），結果標「模擬結果」。文案見 [UI_COPY_SPEC §10](../UI_COPY_SPEC.md#10-每日候選)「AI 推薦逐筆」，視覺見 [DESIGN_SYSTEM §7](../DESIGN_SYSTEM.md#7-資料與狀態的視覺語言)。

## 回復

只讀既有表、獨立入口：拿掉兩個入口元件（`AiTraceLink`、`PlanTraceLink`）即停用；必要時 revert 單一 PR。
