<!-- owns: technical backtest 口徑、使用者追蹤計畫 -->
# Tracking 與使用者追蹤計畫

## Tracking 與 technical backtest 口徑

1. T+1 起依觸發條件成交；買賣各採不利 5 bps 滑價，淨報酬扣預設 30 bps round-trip 成本，並寫入 evidence。成本與滑價是固定假設，不區分商品與情境，不是真實通用費率。
2. 每筆訊號最多追蹤 20 個交易日；T+5、T+20 各寫一筆 settlement。公司行動需可追溯調整因子；停牌、缺可判定價格或同日 stop／target 皆觸及且順序未知時標 incomparable。
3. replay 固定 canonical version，保存日期範圍、cutoff、設定快照與執行數；相同成功 request key 可重用既有 run。研究用的策略覆寫（`backtest(registry=...)`，逐一移除條件的 ablation 見 `app.strategies.ablation`）只在正式 DB 的副本或隔離 DB 執行：覆寫的策略以自己的名稱與 kind 寫 `strategy_versions`，request key 加 `:research:<策略名稱>`，不重用 canonical run，也不進 `REGISTRY`。
   - **分段 commit**：canonical 與研究 run 都一樣（研究 [#318](https://github.com/YiCheng0608/stock-lab/issues/318)，canonical [#484](https://github.com/YiCheng0608/stock-lab/issues/484)）。features 算完 commit，每個交易日的訊號寫完 commit，追蹤每批 2,000 個訊號 commit 一次。
   - **摘要**：以 SQL 彙總，不載入訊號；範圍是該 run 的 `backtest-<id>-` namespace。還沒成功的 run（`running`、`failed`）已經有部分列，但不算樣本：摘要的 `groups` 是空的，`assessment` 是它的狀態，技術回測頁顯示「執行中」或「失敗」。`run` 另有 `started_at`／`finished_at`（UTC）；`running` 時頁面在狀態後寫「開始於 YYYY/MM/DD HH:MM」（台北時間，[#581](https://github.com/YiCheng0608/stock-lab/issues/581)），不推測是否已中斷；被殺的 run 由下一次 daily 或 canonical backtest 收成 `failed`（[排程](../ops/SCHEDULING.md)）。
   - **中途失敗**：已 commit 的訊號、evaluation 與 settlement 留在同一個 namespace，run 記 `failed`。以相同起訖重跑會覆寫成與一次跑完相同的結果。
     - **成功的 run 再跑**：`worker.cli backtest` 沒有 `--force`，以相同起訖再跑會直接重用（回傳 `idempotent_reuse`）。只有研究腳本 `backtest_research.py` 有 `--force`，對應 `backtest(force=True)`。
     - **前提**：兩次之間資料沒有更正。重跑只覆寫同 key 的列；資料更正後（例如某檔不再是 active），前一次寫過、這次不再產生的列會留下。
   - **研究腳本**：在 daily 時段前以同一機制停下（`should_stop`，`BacktestPaused`）。
   - **頁面不讀**：回測訊號在執行中與失敗後也存在，所以除了回測摘要，沒有頁面讀 `backtest-*` 訊號（`app.signal_versions.product_signal`）。
   - **殘留 run**：canonical run 開始時，把其他仍是 `running` 的 canonical run 記成 `failed`（`error` 以 `abandoned:` 開頭），id 列在回傳的 `abandoned_runs`。理由是 canonical backtest 只經 `worker.cli backtest` 執行，持有維護模式，一次只跑一個，所以這些 run 已經沒有行程（`close_abandoned_backtests`）。研究 run 不動。
4. audit 保存 observation、data_incomplete 等所有規則列；technical summary 只納入 actionable evidence，按策略／標的類型／T+5、T+20 分組。
5. 三個月或更短一律標 `insufficient_sample`；更長也不等於參數最佳化、walk-forward、獨立 OOS 或策略有效。勝率不能單獨決定採用。
6. 逐日成交與出場規則只寫在 `app.tracking.track_path`（T+N 結果為 `settle`），系統訊號追蹤（`worker.pipeline._evaluate_signal_tracking`）與[使用者追蹤計畫](#使用者追蹤計畫)共用；規則有版本，見[口徑版本](#口徑版本)；`track_path` 的 `rules` 是必填參數，每個呼叫端都寫明版本。現行版本只定義在 `app.tracking.TRACKING_RULES`，backtest key 版本（`worker.pipeline.BACKTEST_TRACKING_RULES`）與計畫版本（`app.domain.PLAN_TRACKING_RULES`）都由它推導。
7. daily 的 `evaluate` 只重算 `analysis-*` 訊號；`backtest-*` 訊號只由它所屬的 backtest run 依該 run 的 cutoff 追蹤，daily 不重算、不改寫。20 根視窗已完整（已有 20 筆 evaluation）、且 settlement 是 `tracking_v1` 的訊號也不重算，不論狀態是 `target_1_hit`、`invalidated`、`incomparable` 或 `active`，歷史列保留 v1（[#444](https://github.com/YiCheng0608/stock-lab/issues/444)）。
   - **增量**（[#841](https://github.com/YiCheng0608/stock-lab/issues/841)）：被選中的訊號裡，視窗已滿、用現在的輸入重算結果會和存的列相同的（[evaluate 的增量規則](../ops/SCHEDULING.md#evaluate-的增量規則與全量重算) R1～R4）保留原列、不重算；`evaluate --force` 全部重算。其他訊號照下一點重算，結果與全部重算逐列相同。
   - **分批 commit**：先依上面的條件取出要重算的訊號 id，再每 2,000 個訊號載入、追蹤、commit 一次（`EVALUATE_TRACKING_BATCH`，[#640](https://github.com/YiCheng0608/stock-lab/issues/640)）。追蹤一個訊號只寫它自己的 evaluation、settlement 與狀態，只讀行情，所以結果與一次跑完相同。中途失敗時已 commit 的批次留下；重跑 evaluate 會重算仍在追蹤中、還沒結算的訊號，寫出相同的列。#640 以前整個 evaluate 是一個 transaction，6 萬多個訊號一次載入，連同寫出的列都留在 session 直到結束。

### 口徑版本

追蹤規則以 `app.tracking` 的規則版本區分；新版本不改寫舊版本算出的列（[#444](https://github.com/YiCheng0608/stock-lab/issues/444)）。

| 規則版本 | 內容 |
| --- | --- |
| `tracking_v1` | T+1 起第一次觸發即成交，成交當根就判定目標一／失效價；T+N 結果用整條路徑的成交（T+N 之後才成交也算）。 |
| `tracking_v2`（現行） | 與 v1 相同，另有兩點：(1) 觸發進場的那一根，若開盤或原始成交價已在目標一（含）以上，或已在失效價（含）以下，就**不進場**（`gap_above_target`／`gap_below_invalid`），之後的日線也不再進場；訊號在判定的那一次就結束為 `expired`（重算前若是 `active`、`target_1_hit`、`invalidated`、`incomparable` 也一樣），不會在視窗剩下的日子仍顯示條件成立。理由：目標一與失效價是「成交後」首次觸及才算，開盤已越過時觸及發生在成交當下或之前；而且成交價已不在失效價～目標一之間，價位與 RR 的前提不成立。比較用換算到當日價格基準的原始價，不含滑價。(2) T+N 結果只用第 N 根以前（含）的成交；第 N 根以前沒成交的列不可比較，原因 `not_filled_by_horizon`（第 N 根以前已判定不進場則用上面兩個原因碼；日線不足 N 根但已判定不進場時也用跳空的原因碼），不帶第 N 根之後的成交價、出場與 `first_trigger`。第 N 根以前已成交的路徑，結果與 v1 逐欄相同。 |

版本記在：

- **settlement**：`signal_settlements.tracking_rules`（0023；0023 以前的列為 `tracking_v1`），每次寫入都帶算它的版本；`GET /signals/{id}` 與 `GET /tracking/{signal_key}` 的 settlement 帶 `tracking_rules`。`analysis-*` 訊號在 daily 重算時改用現行版本；20 根視窗已完整的 `tracking_v1` 訊號不重算，保留 v1 的列（第 7 點）。
- **technical backtest**：request key `technical-backtest:<版本>:<起>:<迄>`，現行 `v2`（`tracking_v2`），`v1` 是 `tracking_v1`。新版本是新的 key 與新的 run，舊 run 的訊號與 settlement 不動；run metadata 記 `tracking_version`、`tracking_rules`，`GET /backtest/summary` 的 `run.tracking_version` 由 request key 讀出，技術回測頁顯示「追蹤口徑 {版本}」。
- **使用者追蹤計畫**：`tracking_version`，`plan_tracking_v1` 用 `tracking_v1`、`plan_tracking_v2` 用 `tracking_v2`（`app.domain.PLAN_TRACKING_RULES`）。新計畫寫現行版本；舊版本的計畫照自己的版本繼續重算。

## 使用者追蹤計畫

現行 `plan_tracking_v2`（規則 `tracking_v2`；`plan_tracking_v1` 的計畫照 `tracking_v1` 更新，見[口徑版本](#口徑版本)）：使用者把一筆成立的研究條件，或 AI 名單一檔核對過的價位（[#1142](https://github.com/YiCheng0608/stock-lab/issues/1142)、[#1148](https://github.com/YiCheng0608/stock-lab/issues/1148)，`source_kind=ai_list`），存成計畫，系統每日以日線規則模擬成交與出場。計畫不是實際成交，也不寫入或讀取持倉（`portfolio_positions`）；不統計勝率或達標率。

**建立**（`app.tracking_plans.create_plan`）：來源是今日候選（`source_kind=candidate`，另記 `daily_candidate_id` 與 `score_version`）或個股頁研究條件（`stock`）的訊號，須同時符合：

1. 訊號 `status=conditional`，且價位通過 `validate_signal_levels`（pullback 另須有回踩區上下緣），否則 `signal_not_conditional`／`invalid_levels`。
2. 訊號日等於該股 `market_bars` 的最新日，否則 `stale_signal`：追蹤從訊號日的下一個交易日起算，用較早的訊號建計畫等於回看已知的走勢。某日 collect 已寫入日線、analyze 還沒寫入該日訊號時（同一次 daily 的兩步之間，或 analyze 失敗待重跑；例如 18:30 collect 成功、21:30 重跑 analyze 之前），該股只有前一日的訊號，一律 `stale_signal`；analyze 成功後才能以新一日的訊號建立。休市日最新日線與最新訊號同一天，可以建立。
3. 指定候選時，候選列的 `signal_id` 必須是這筆訊號（`candidate_signal_mismatch`）。

同一訊號同時最多一個未取消的計畫（部分唯一索引 `uq_tracking_plan_open_signal`），重複加入回傳原計畫；取消後可再建一個新計畫。建立時快照策略名稱、`strategy_version_id`、`formula_version`、`score_version`、`tracking_version`、計畫資料日（`plan_date`＝訊號日）、最早執行日與全部價位，之後訊號被 analyze 改寫也不影響計畫。

**從 AI 名單建立**（`app.tracking_plans.create_plan_from_pick`，0054）：來源是 `ai_list_picks` 的一檔（`ai_list_pick_id`，沒有訊號，`signal_id` 是 null），短線、持有兩份都可以（[#1234](https://github.com/YiCheng0608/stock-lab/issues/1234)），份別由這檔的判讀列 `list_kind` 看出，計畫不另存；短線的計畫一樣照 `plan_tracking_v2` 模擬 20 個交易日，不另設短線到期。計畫存它核對過的價位（`display_levels_json`，名單日 T 的基準）：突破的 `breakout_price` 是進場區下緣（不追價上限不進模擬），拉回的回踩區是進場區，`reference_entry` 是突破價或進場區中點；`strategy` 是型態、`formula_version` 是提示版本。計畫資料日是建立時該股最新日 K 的日期（T 或之後），最早執行日是它的下一個交易日（存的日曆沒標休市的平日），從那根起照下面的每日更新模擬，不回看已知的走勢。拒絕：價位核對不過 `levels_not_checked`（422）、最早執行日已過 `valid_until` 的 `list_expired`（409）、T 之後到計畫資料日已入庫的公司行動 `corporate_action_since_list`（409，價位基準已不同）、找不到 `pick_not_found`（404）。同一檔名單（`ai_list_pick_id`）同時最多一個未取消的計畫（`uq_tracking_plan_open_ai_pick`）。之後名單重跑或改寫不影響已建立的計畫。

**每日更新**（daily 的 `plan_tracking` 步驟，`worker.plan_tracking`）：每個未結束的計畫從 `plan_date` 起以[Tracking 口徑](#tracking-與-technical-backtest-口徑)重算。視窗與訊號追蹤相同，是該股在 `plan_date` 之後的前 20 根日線（`window_sessions`），不是全市場的前 20 個交易日；該股缺日線時視窗往後延。最多等到全市場在 `plan_date` 之後的第 40 個交易日（`MARKET_SESSION_LIMIT`）：到那時該股仍不足 20 根日線就結束為 `incomparable`。重算讀的日線截止於 min(目標日, 全市場第 40 個交易日)，所以同一份資料不論哪天執行、漏跑幾天，結果都相同。每根日線寫一列 `tracking_plan_sessions`（狀態、觸發、原始與還原 OHLC、是否停牌、模擬成交價、來源）。

| 狀態 | 進入條件 | 模擬結果 |
| --- | --- | --- |
| `pending` 待觸發 | 建立時；還沒成交且視窗未滿 | 無 |
| `triggered` 已觸發 | 突破價或回踩區首次觸及，模擬成交 | 無（未出場） |
| `target_hit` 達標 | 成交後首次觸及目標一 | 以目標一扣賣出滑價出場 |
| `invalidated` 失效 | 成交後首次觸及失效價（策略失效價，不是使用者停損） | 以失效價扣賣出滑價出場 |
| `expired` 到期 | 視窗的 20 根日線內沒有成交 | 無 |
| `closed` 期滿結算 | 已成交，視窗的 20 根日線內未達標也未失效 | 以第 20 根日線的收盤結算 |
| `not_entered` 未進場 | `plan_tracking_v2`：觸發進場的那一根開盤已在目標一以上或失效價以下（`status_reason` 為 `gap_above_target`／`gap_below_invalid`），不進場並結束，`outcome_date` 為那一根的日期 | 無 |
| `incomparable` 無法比較 | 同一交易日失效價與目標一都觸及（順序不明）；或全市場在 `plan_date` 之後已有 40 個交易日、該股仍不足 20 根日線（長期停牌、下市、缺日線；`status_reason=insufficient_sessions`） | 無 |
| `cancelled` 已取消 | 使用者取消未結束的計畫 | 保留取消前的成交與明細 |

允許的轉換只有 `pending` → `triggered`／`target_hit`／`invalidated`／`incomparable`／`expired`／`closed`／`not_entered`／`cancelled`，與 `triggered` → `target_hit`／`invalidated`／`incomparable`／`closed`／`cancelled`（`app.domain.PLAN_STATUS_TRANSITIONS`）；同一根日線成交又出場、或成交與期滿出現在同一次執行（第 20 根日線才成交，或漏跑幾天）時直接跳到結果。其餘狀態都是終態，之後不再重算。

- **模擬報酬**（`result_return`）：達標、失效、期滿結算才有，＝出場價÷成交價（兩者都換回計畫資料日的價格基準）− 1 − 30 bps；從第 1 根日線到出場（期滿結算為第 20 根）之間有停牌或其他不可比較的日線時（含成交前的停牌日），`result_comparable=false`、報酬為 null 並寫原因，狀態不變。
- **停牌**：停牌日（`is_suspended`、零量一字線、或官方停牌區間內缺日線）記一列 `suspended`，不推論觸發，狀態不變。
- **冪等**：同一目標日重跑寫出相同的列，值沒變就不改寫、`updated_at` 不動。重算出不允許的轉換（例如行情更正後原本的成交不成立）時保留原狀態與明細，`data_quality` 記 `transition_conflict`、`status_reason` 記 `transition_conflict:<原>-><新>`，不倒退。這種計畫仍是 `pending`／`triggered`，之後每次執行都照常重算：行情恢復到允許的轉換時就照新結果更新，`data_quality` 也改回；在那之前一直標 `transition_conflict`。`GET /tracking` 照常回傳這筆計畫與原狀態，並帶 `data_quality` 與 `status_reason`；行動頁在該張卡標示「行情有更正，狀態待核對」，不顯示重算出的新狀態。
- **取消**（`app.tracking_plans.cancel_plan`）：只能取消 `pending`／`triggered` 的計畫，記 `cancelled_at` 與 `status_reason=cancelled_while_<原狀態>`；已結束的計畫回 `plan_already_closed`。計畫與明細都不刪。
- **取消與每日更新同時寫入**：API 與 `plan_tracking` 從不同連線寫同一個計畫，兩邊的寫入都只在計畫仍是讀到時的狀態且未取消時才生效（`app.tracking_plans.claim_plan`，UPDATE 以 `status`、`cancelled_at IS NULL` 為條件）。每日更新讀完計畫後使用者才取消時，取消保留，這次更新不寫該計畫的狀態與明細；取消讀到的狀態已被每日更新改掉時，依新的狀態重新判斷（已結束就回 `plan_already_closed`，`triggered` 就記 `cancelled_while_triggered`）。SQLite 上條件 UPDATE 同時取得寫入鎖，另一方等到這筆交易結束（`busy_timeout`）才寫。

**API**（`/api` 之下，[`app.tracking_plan_view`](../../backend/app/tracking_plan_view.py)）：

| route | 說明 |
| --- | --- |
| `GET /tracking?status=open\|closed\|all&page&page_size` | 計畫清單（預設 `all`，`page_size` 1～100、預設 50）：進行中在前（依 `plan_date` 新到舊），已結束與已取消的依 `outcome_date`、否則 `last_session_date`、否則 `plan_date` 新到舊；同日依 `id` 新到舊。每筆含標的、來源、版本、價位（與候選相同的 `levels` 形狀，含 RR）、狀態、`open`、模擬成交與結果、`data_quality`、`created_at`（UTC，帶時區）；`summary` 為進行中與已結束的筆數，`meta` 為 `tracking_version`、視窗、滑價與成本假設、`simulated: true` |
| `POST /tracking` body `{signal_id, daily_candidate_id?}` 或 `{ai_list_pick_id}`（兩者擇一，否則 422） | 建立，回 `{created, plan}`；同一訊號（AI 名單是同一檔）已有未取消的計畫時回原計畫與 `created: false`。拒絕時 `detail` 為規則碼：404 `signal_not_found`／`candidate_not_found`／`pick_not_found`，422 `signal_not_conditional`／`invalid_levels`／`candidate_signal_mismatch`／`levels_not_checked`，409 `stale_signal`／`list_expired`／`corporate_action_since_list`。每筆計畫另帶 `ai_list_pick_id` 與 `ai_list`（AI 名單的計畫才有：`pick_id`、`kind`（`short`／`hold`，那一檔的判讀列 `list_kind`，#1234）、`rank`、名單的 `session_date`、`list_date`、`valid_until`、`mark`） |
| `GET /tracking/plans/{plan_id}` | 單一計畫與逐日 `sessions`（日期、第幾日、狀態、原始與還原 OHLC、觸發、停牌、可比較、模擬成交價、來源）；404 `plan_not_found` |
| `POST /tracking/plans/{plan_id}/cancel` | 取消（冪等），回 `{plan}`；404 `plan_not_found`、409 `plan_already_closed`。409 `plan_changed`：條件寫入連續失敗、依重讀的狀態重判（每個進行中狀態最多一次）後仍沒寫進去，例如這次取消期間 daily 又改了計畫兩次，或舊資料留下 `cancelled_at` 有值、狀態卻仍是 `pending`／`triggered` 的列；計畫不改，重新整理後再取消 |

系統訊號的單筆追蹤留在 `GET /tracking/{signal_key}`。`/api/candidates` 的每筆候選另帶 `candidate_id`（`daily_candidates.id`）與 `open_plan_id`（該訊號未取消的計畫，沒有為 null），個股 API 的 `decision_summary.strategies[]` 也帶 `open_plan_id`。畫面文案見 [UI_COPY_SPEC §12](../UI_COPY_SPEC.md#12-追蹤計畫)。
