<!-- owns: briefing_flow_v2 -->
# briefing_flow_v2

早報「盤前資金流向」資訊區的計算與樣張（[#1605](https://github.com/YiCheng0608/stock-lab/issues/1605)）。目前只有樣張：由 `worker.cli notify --preview-flow` 印出，08:45 的通知不讀它、內容不變（`test_notify.py` 逐字鎖住兩則訊息，並確認 `--send` 不呼叫本計算）。程式在 `backend/worker/briefing_flow.py`（計算，只讀 DB、不寫入；群組的占比、占比變化、相對強度、廣度、升溫退潮與群組、成交額、名次的讀取在 `backend/app/group_flow.py`，和[選股工作台](workbench.md#51020-日輪動)共用，#1709；名單狀態的判定 `list_context`／`status_of` 在 `backend/app/list_status.py`，和選股工作台的 `hot-stocks`、`mine` 共用，#1710）與 `backend/worker/briefing_flow_text.py`（文字、卡片草稿與預覽）。

## 日期

- D 是早報的台北日（`--date`，預設今天）。給 `--now` 時，名單與今日狀態只讀那個時刻以前完成的列，和 `--dry-run --now` 的重播相同（#1603）。T 是 D 之前最後一個 TAIEX 交易日（`app.theme_heat.index_sessions`），也就是前一晚候選池與 AI 名單基準日的資料日。
- 計算用 T 與 T 之前 5 個交易日，共 6 個交易日（`sessions`）。不足 6 個時整區是無資料（`empty_reason=taiex_history_short`）。
- 每個區塊都寫來源與資料日（T）；美股寫各指數自己的收盤日。

## 市場環境

- 上市、上櫃各一行：指數收盤與漲跌幅、上漲／下跌／平盤家數、成交金額（億，後面接口徑 `turnover.scope_label`：上市是集中市場總計，含 ETF、權證等；上櫃只算股票）。來源是 `app.market_overview.market_overview(T)`，即證交所與櫃買中心的大盤統計；某個交易所沒有資料時，那一行寫「無資料（原因）」。
- 隔夜美股與 08:45 通知相同，讀 `app.market_overview.foreign_indices(D)`，寫法用 `worker.notify.us_lines`。`foreign_indices` 一律取最新一根（#1626），所以收盤日晚於 D 應讀的美股交易日（D 前一個週間日，`expected_us_session`）時，`briefing_flow.us_indexes` 改讀那天以前的最後兩根重算，`capped_at` 記截止日。只按收盤日截止，不看取得時間：`market_bars.collected_at` 是最後一次抓取的時間，重抓會改寫，不是收盤第一次進來的時間。所以 `--now` 重播時，如果那天的收盤是 08:45 以後才第一次抓到，樣張仍可能顯示得比當時新。

## 族群資金流

產業與跨業題材各自成一榜，彼此不混在一起：

| 榜 | 群組 | 名次來源 |
| --- | --- | --- |
| 產業 | `official_industry`（官方產業別） | [`hot_group_v1`](hot_group.md) 的 `group_daily_scores.rank` |
| 跨業題材 | `theme`（[題材表](../INDUSTRY_CLASSIFICATION.md#7-題材表)） | [`theme_heat_v1`](theme_heat.md) 的 `theme_heat_scores.rank` |

成員是 T 當天有效的 `member`（`valid_from ≤ T`，且 `valid_to` 為空或 `≥ T`），只算 `stock`／`ipo`；群組要是 `active`。

- **成交額占比**：成員成交金額合計 ÷ 當天全部 stock／ipo 的成交金額。只計 `market_bars.turnover_status=available` 的值；成員當天沒有可用值時不計入，也不當成 0，只記在 `turnover_missing`（T 有收盤價、卻沒有可用成交金額的成員數）。當天沒有總額時，占比是無資料；成員全部沒有可用值時，占比也是無資料（不是 0），占比變化與升溫退潮跟著無資料，不進占比變化最大（[#1734](https://github.com/YiCheng0608/stock-lab/issues/1734)）。
- **占比變化**：T 的占比減掉前 5 個交易日的平均占比，單位是百分點（pp）。前 5 天只要有一天的占比是無資料，基準就是無資料，變化也是無資料。
- **相對強度**：成員 1 日、5 日報酬的等權平均減掉 TAIEX 同期報酬。價格以 T 為基準（`app.candidate_pool.load_bars`，依公司行動調整，同 theme_heat_v1）。有報酬的成員不足 3 檔時，相對強度是無資料。
- **族群廣度**：T 當天成員上漲、下跌、平盤各幾檔（1 日報酬大於、小於、等於 0）。
- **升溫／退潮**：占比變化 > 0 且 5 日相對強度 > 0 是升溫；兩者都 < 0 是退潮；其他是分歧。任一項無資料時，這一欄也是無資料。
- **熱門族群**：各榜取 T 名次的前 5 名，並附 T−5（`sessions[0]`）當天的名次，寫成「5 日前 MM/DD 第 N 名」；那天沒有名次時寫「5 日前 MM/DD 無名次」。名次來源當天沒有任何列時，這一榜寫「無資料（`no_hot_group_v1`／`no_theme_heat_v1`）」。
- **代表股**：每個熱門族群取 T 成交金額最大的 3 檔成員。
- **占比變化最大**：各榜在占比變化有值、且至少 3 檔有報酬的群組中，取流入（變化 > 0）最大的 3 個與流出（變化 < 0）最大的 3 個。

## 名單狀態

每檔代表股都在短線、波段兩份 AI 名單各有一個狀態，兩份分開列。名單是 D 的 `app.ai_list.day_reading`（D 自己 `done` 的那份；沒有的話取最新一列）。短線池讀 `short_pool_v1`，候選池讀 `candidate_pool_v1`／`v2`。池的來源依序如下：

- 判讀輸入有 `input_json.pool.evening_run_id`／`morning_run_id` 時，讀這兩個 run（失敗的判讀也一樣）。
- 沒有時，讀名單日 evening 與 morning 兩個 phase 存下的 run（`app.candidate_pool.stored_run`），但只用 `computed_at` 不晚於判讀的輸入截止時間（`cutoff_at`）的 run，規則同 `ai_short_input._pool_run`。之後才重算的池 AI 沒看過，不讀；這時寫「無資料（判讀時還沒有池的紀錄（池是之後才算的））」。

依下面的順序判定，取第一個符合的。「候選池外」與「限額」和 AI 有沒有跑完無關，所以名單失敗的日子也照樣讀池判定，其他情況才標「今天名單未產出」：

| 狀態 | `code` | 條件與說明 |
| --- | --- | --- |
| 入選／風險／價位失效 | `selected`／`risk`／`levels` | 只有名單是 `done` 才判：在名單裡、價位核對全部通過（`display_levels_json` 有值）是入選「第 N 名」；核對沒過的項目含 `risk_reward_below_min`（報酬風險比不足）是風險；其他核對沒過（`levels_check_json.problems[].check`）是價位失效。後兩種的價位都不顯示 |
| 無資料 | `no_data` | 讀不到池：名單不是 `done` 時寫「今天名單未產出（原因）」，原因用 #1603 的 `reason_text`；否則寫名單日沒有池的紀錄，或判讀時還沒有池 |
| 候選池外 | `outside_pool` | 池的 run 裡沒有這一檔 |
| 排序 | `ranked` | 有入選的列（`selected`），而且在判讀輸入的 `candidates` 裡，但 AI 沒挑：「池內第 N 名，AI 未挑」。名單不是 `done` 時是無資料「今天名單未產出（原因）」 |
| 無資料 | `no_data` | 有入選的列，但讀不到判讀輸入，或輸入裡沒有它 |
| 限額 | `cap` | 沒入選，而且 `reject_reason` 全是 `cap`／`theme_cap` |
| 無資料 | `no_data` | 沒入選，也沒有記原因（名單不是 `done` 時寫「今天名單未產出（原因）」） |

讀不到的一律標無資料，不用推測補上。同一檔在 evening 被限額、morning 才入選時，以有入選的列為準。

每份名單的標題寫 [#1603 的今日狀態](ai_list.md)（`app.ai_list.briefing` 的 `text`：今日新單、今日無推薦、補跑、今日失敗：原因、今日未產出：原因），`done` 時加上生成時間；讀不到時寫「狀態無資料」。

## 輸出

`compute(db, D)` 回傳的 dict 也是 `--json-out` 寫出的 JSON：

| 欄位 | 內容 |
| --- | --- |
| `version`、`spec` | `briefing_flow_v2`（v1 把成員全缺的占比算成 0，#1734）、本文路徑 |
| `session_date`、`data_date`、`sessions` | D、T，以及 6 個交易日（由舊到新） |
| `market`、`us`、`total_turnover` | 兩個交易所的大盤統計、隔夜美股、T 當天 stock／ipo 成交金額合計 |
| `boards.<industry\|theme>` | `label`、`rank_source`、`rank_date`、`prior_rank_date`、`groups`、`hot[]`、`inflow[]`、`outflow[]`、`empty_reason` |
| 群組（`hot[]`、`inflow[]`、`outflow[]`） | `group_id`、`name`、`members`、`with_return`、`share`、`prior_share`、`share_change_pp`、`return_1d`、`return_5d`、`rs_1d`、`rs_5d`、`breadth{up,down,flat}`、`trend`（`warming`／`cooling`／`mixed`／`no_data`）、`turnover_missing`；`hot[]` 另有 `rank`、`prior_rank`、`representatives[]` |
| 代表股 | `instrument_id`、`exchange`、`symbol`、`name`、`turnover`、`return_1d`、`status.<short\|hold>{code,label,detail}` |
| `lists.<short\|hold>` | `status`、`reason`、`reading_id`、`list_date`、`prompt_version`、`picks`、`pool_versions`、`pool_run_ids`、`pool_read`、`pool_note`（沒讀池的原因）、`briefing`（#1603 的今日狀態） |
| `empty_reason` | 整區無資料的原因，有值時其他區塊是空的 |

## 樣張

文字版是 Telegram HTML，標題「📊 盤前資金流向 MM/DD（星期）・樣張，未上線」，第二行寫資料日、版本與「不是買賣訊號」。依序是市場環境、產業資金流、跨業題材資金流、熱門股在短線名單、熱門股在波段名單；每個數字區塊的最後一行是「來源 …・資料日 MM/DD」。名單狀態依入選、排序、限額、候選池外、風險、價位失效、無資料的順序列出。卡片草稿共 3 頁：第 1 頁是市場環境加產業，第 2 頁是跨業題材，第 3 頁是兩份名單；整區無資料（`empty_reason`）時只有 1 頁，寫「無資料（原因）」，沿用通知卡片的深色版面與同一個 Chromium（`worker.notify_card`）。指令見 [CLI](../ops/CLI.md#現有-worker-cli)。
