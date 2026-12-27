<!-- owns: ai_hold_v1、ai_list_v1、挑戰者 ai_hold_v2／ai_short_v2、ai_hold_v3／ai_short_v3、ai_hold_v4／ai_short_v4 與其輸入、list_kind、AI 名單的輸入價位事實、AI 名單的核對、AI 名單紀錄表、AI 名單的顯示、AI 名單的開盤後檢查、ai_list_score_v1 -->
# AI 名單（持有版 ai_hold_v1）

AI 名單：每個交易日 D 08:21（台北），從候選池挑出今日名單（最多 10 檔、排名次），每檔給判讀方式、理由、進場區、停損、目標與有效期，程式核對後存檔，存了不改。

**版本**：現行是持有版 `ai_hold_v1`（[#1230](https://github.com/YiCheng0608/stock-lab/issues/1230)，母單 [#1223](https://github.com/YiCheng0608/stock-lab/issues/1223) 決定 [7386772231](https://github.com/YiCheng0608/stock-lab/issues/1223#issuecomment-7386772231) Q1、Q7、Q9 A；#1 [決定 7384729572](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7384729572) 第 2 點）：看約 20 個交易日，綜合趨勢、營收與獲利、族群題材、名單名次與籌碼。部署那天的 08:21 起只跑 `ai_hold_v1`，`ai_list_v1`（[#1145](https://github.com/YiCheng0608/stock-lab/issues/1145)）同一天停止產出；已存的 `ai_list_v1` 列與對答案照留，兩版都是 `list_kind=hold`（[紀錄](#紀錄)）。下面寫 `ai_hold_v1`，`ai_list_v1` 不同的地方逐項標出。短線名單（`list_kind=short`）見 [AI 短線名單 ai_short_v1](ai_short.md)（[#1231](https://github.com/YiCheng0608/stock-lab/issues/1231)）。兩份名單各有三個挑戰者（`role=challenger`；`ai_hold_v2`、`ai_short_v2`，[#1619](https://github.com/YiCheng0608/stock-lab/issues/1619)；`ai_hold_v3`、`ai_short_v3`，[#1741](https://github.com/YiCheng0608/stock-lab/issues/1741)；`ai_hold_v4`、`ai_short_v4`，[#1792](https://github.com/YiCheng0608/stock-lab/issues/1792)）：每天接在現行版本之後跑、各自存檔與對答案，不顯示、不送通知；換不換由使用者看成績決定（#1 [7817393242](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7817393242) 第 2 點），見[挑戰者](#挑戰者ai_hold_v2ai_short_v2)。名單與價位是 **AI 推論，未經驗證**，不是下單指示；價位由 AI 給、程式核對。本規格寫產出與存檔（[#1145](https://github.com/YiCheng0608/stock-lab/issues/1145)）、頁面與 Telegram 的[顯示](#顯示)（[#1146](https://github.com/YiCheng0608/stock-lab/issues/1146)）、[開盤後檢查](#開盤後檢查)與盤中通知、加入追蹤（[#1148](https://github.com/YiCheng0608/stock-lab/issues/1148)）與[對答案](#對答案)（[#1147](https://github.com/YiCheng0608/stock-lab/issues/1147)）；母單 [#1144](https://github.com/YiCheng0608/stock-lab/issues/1144)。依據：[#1142](https://github.com/YiCheng0608/stock-lab/issues/1142) 的評估（[1/4](https://github.com/YiCheng0608/stock-lab/issues/1142#issuecomment-7235660250) 名單怎麼產生、[2/4](https://github.com/YiCheng0608/stock-lab/issues/1142#issuecomment-7235671507) 價位與核對、[3/4](https://github.com/YiCheng0608/stock-lab/issues/1142#issuecomment-7235688997) 存法、[4/4](https://github.com/YiCheng0608/stock-lab/issues/1142#issuecomment-7235713717) 架構），#1 決定 [7235996430](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7235996430)（全部選建議的 A）。

程式：job `backend/worker/ai_list.py`、輸入 `backend/worker/ai_list_input.py`、呼叫與核對 `backend/worker/ai_list_reading.py`（各版本的代碼表、倍數與漲跌停規則在 `PROFILES`）、提示詞 `backend/worker/prompts/ai_hold_v1.md`（`ai_list_v1.md` 留著，對照舊列）；排程與日誌見 [SCHEDULING](../ops/SCHEDULING.md#scheduler-容器的排程serve)，看門狗見 [WATCHDOG](../ops/WATCHDOG.md)。和 [早盤 AI 判讀 premarket_v1](premarket_ai.md) 並存：兩者 08:21 同時起跑、各自的呼叫、鎖、上限與表，`premarket_v1` 照跑、照存、照對答案。

## 輸入

- **快照**：與 `premarket_v1` 同一份（`premarket_input.build`，[輸入快照](premarket_ai.md#輸入快照)）：截止 D 08:15 的隔夜新聞與截止前的 AI 判讀、美股四檔、台指期一般時段與夜盤、加權指數，以及候選池每檔的進池來源、價量（報酬與 240 根高點是名單日基準的還原價，`price.basis=list_date_raw`，[#1347](https://github.com/YiCheng0608/stock-lab/issues/1347) 起，見 [premarket_v1 的每檔](premarket_ai.md#輸入快照)）、籌碼、產業題材與個股新聞；背景規則名單（名單日的今日名單）上的股票另附規則價位 `strategy_levels`。只從候選池挑（#1 [7187528140](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7187528140)：不從池外補股）。
- **上一份 AI 名單**：不給（2/4 Q2-1 A）：每天獨立判讀。
- **價位事實** `level_facts`（`ai_list_facts_v2`，每檔一份，`level_facts_version` 記在快照最上層）：只用名單日 T 以前的日 K，D 當天的資料都不用。`ai_list_facts_v2` 是 `ai_list_facts_v1`（`ai_list_v1` 用的，不改）加上 240 日高低點，取 T 與之前 240 根。

| 欄位 | 算法 |
| --- | --- |
| `basis`、`as_of`、`instrument_type`、`close` | `list_date_raw`：T 的未還原價；窗口內有除權息、減資或面額變更（`capital_reduction`、`par_value_change`，[#1347](https://github.com/YiCheng0608/stock-lab/issues/1347)、[#1357](https://github.com/YiCheng0608/stock-lab/issues/1357)）時，較早的日 K 乘上 `pipeline._corporate_action_factor` 的因子換到 T 的基準（該根之後、T 以前的公司行動；沒有官方參考價時用除權息前一根的收盤，同追蹤的算法） |
| `ma5`、`ma10`、`ma20`、`ma60` | 收盤的簡單平均，兩位小數 |
| `high_20`、`low_20`、`high_60`、`low_60`、`high_240`、`low_240` | `{price, date}`：窗口內最高價（沒有時用收盤）、最低價，同值取最近的一根；`high_240`、`low_240` 只有 v2 |
| `atr14` | 14 根真實波幅 max(H−L, \|H−前收\|, \|L−前收\|) 的簡單平均，三位小數 |
| `volume_node_60` | `{low, high, share, window}`：60 根的最低到最高切 20 格，每根的量放在 (H+L+C)/3 那一格，取量最多的那格 |
| `limit_up`、`limit_down` | `app.strategies.levels.price_limits`：T 收盤 ±10%，依 D 的升降單位取整；ETF 是 null |
| `tick` | T 收盤在 D 的升降單位表上的單位（`levels._ladder`，2027-07-05 起上市換表） |
| `corporate_action_in_window`、`corporate_action_on_session` | 窗口內有公司行動；T 之後到 D 有公司行動（D 的漲跌停會和這裡不同） |

根數不夠的欄位是 null；T 沒有日線的股票是 `{"status": "missing"}`，不能挑。

### 持有判讀的輸入

`ai_hold_v1` 才有（`ai_list_input.add_hold_inputs`，#1223 評估 [2/3](https://github.com/YiCheng0608/stock-lab/issues/1223#issuecomment-7386527777) 第 3 節）；都只用 T 以前已知的資料，缺的留空並標出，不補。

| 欄位 | 內容 |
| --- | --- |
| `revenue` | `{months}`：`monthly_revenues` 公布日 ≤ T 的最近 3 個月，新的在前，每月 `{month, yoy_pct, announced, source}`（年增，單位 %，兩位小數；來源每月各自標）；沒有是 `{"status": "missing"}` |
| `fundamental` | `fundamental_snapshots` 公布日 ≤ T、`fiscal_period` 是 `Q1`～`Q4` 的最近一季（`M01`～`M12` 的月份列不算）：`period_end`、`fiscal_period`、`eps`、`eps_prior_year`、`eps_ytd`、`roe`、`announced`、`source`；沒有季別的列是 `missing`。表裡的 EPS 是年初至季底的累計，原值給 `eps_ytd`；`eps` 是該季單季（本季累計減前一季，Q1 用自己的值）、`eps_prior_year` 是去年同季的單季，都照 `app.x4_list.latest_quarter` 算、四捨五入到兩位；前一季沒有、或最近一季離 T 超過 200 天時是 null。ROE 沒有值時是 null（2026-12-03 正式 DB 的 29,008 列都沒有 ROE） |
| `ranks` | `{mainstream, h2, x4}`：T 的主流族群名單（`mainstream_items`，`mainstream_v1`）、H2、X4（`strategy_list_items`，同一天現行版本 `explore_research_v2_X2`／`explore_research_v2_X4` 最新的 run，別版的 run 不讀）的名次；不在名單上或那份名單 T 沒有是 null |
| `chips_20d` | 最近 20 個籌碼日的外資、投信、自營商淨買（張）與三者合計 `institutional_net_lots_20d`，`as_of`、`days`（不到 20 天時是實際天數）、`source`；沒有籌碼列是 `missing` |
| `theme_heat` | 該檔所屬題材在 T 的 `theme_heat_scores`（`theme_heat_v1`）有名次的，每個 `{group_id, rank, heat}`，依名次排；沒有是空陣列 |

快照最上層另加：

- `hold_lists`：主流族群、H2、X4、題材熱度那份名單 T 有沒有（`status` 是 `available`，或 `no_list`／`no_heat_run`），有時記版本、日期與檔數。
- `input_gaps`：輸入沒給的資料，每條 `{item, text}`：本益比淨值比殖利率與季報的資產負債現金流（正式 DB 無資料）、個股 ADR 與借券（未收集；#1223 Q5 A、Q6 A）一定有；候選池沒有一檔有 ROE 時加 `roe`；`hold_lists` 不是 `available` 的那份也加一條。`ai_hold_v1` 的這幾條照舊（輸入與 `input_hash` 不因 [#1616](https://github.com/YiCheng0608/stock-lab/issues/1616) 收了估值與借券而變）；估值、借券由挑戰者讀。

## 挑戰者（ai_hold_v2、ai_short_v2）

[#1619](https://github.com/YiCheng0608/stock-lab/issues/1619)：現行版本（champion）的輸入加上 [#1616](https://github.com/YiCheng0608/stock-lab/issues/1616) 起 daily 每天寫進正式 DB 的估值、借券賣出與當沖，提示詞多寫這三項怎麼讀（`prompts/ai_hold_v2.md`、`ai_short_v2.md`），其餘和各自的 v1 相同：同一份候選池或短線池、同一個輸出 schema、代碼表、ATR 倍數、價位事實版本與核對（`PROFILES` 只多 `activity_inputs`）。存成 `role=challenger`（`ai_list_reading.CHALLENGER`），`list_kind` 照版本（`hold`／`short`）。`CHALLENGER_VERSIONS`（`ai_list_reading`、`ai_short_reading` 各一個）依序列出要跑的版本，空的就不跑。第二個挑戰者見[下面](#第二個挑戰者ai_hold_v3ai_short_v3)。

- **何時跑**：同一次 ai-list／ai-short run 裡，現行版本的列與 `ingestion_runs` commit 之後才開始（現行版本當天稍早已 `done` 時，現行版本記 `already_done`，挑戰者照樣看要不要跑）。共用同一把鎖與 12 分鐘上限，剩下不到 CLI 的 300 秒就不呼叫，記 `failed reason=no_time`。一天一次的規則同現行版本，但各自算：同版本、同 `role` 已有 `done` 就不呼叫，`failed`／`rejected` 之後再跑另加下一個 `sequence`。短線池沒有晚上那輪時也記 `failed reason=no_short_pool`、不呼叫。
- **不影響現行版本**：挑戰者的結果、失敗、逾時或例外只寫日誌的 `--- challenger …` 列與它自己的 `ingestion_runs`（同 `run_type`，`metadata_json.reading.role=challenger`）、raw 與判讀列；`--- result` 列與 exit code 只代表現行版本，所以看門狗、serve 的補跑與 08:45 通知都照舊。頁面、`GET /api/ai-list`、通知、盤中通知與加入追蹤都經 `app.ai_list.shown_reading`／`day_reading`，只讀 `role=champion`（[顯示](#顯示)）。
- **輸入**（`ai_list_input.with_activity`）：先組現行版本那份（同一次 run 用同一份；現行版本稍早已 `done` 時以這次的時點重組，`input_hash` 和現行版本那列不同（例如稍晚重跑時選到候選池或短線池的另一輪）就記 `skipped reason=input_changed`、不呼叫、不寫列，兩個版本一定讀同一份池），深拷貝後加：
  - 每檔 `valuation`（`pe_ratio`、`pb_ratio`、`dividend_yield_pct`（%）、`report_period`）、`securities_lending`（`sbl_sell_shares`、`sbl_return_shares`、`sbl_balance_shares`（股）、`sbl_sell_pct_of_volume`、`note`）、`day_trade`（`day_trade_shares`、`day_trade_pct_of_volume`、`day_trade_buy_value`、`day_trade_sell_value`（元）、`sell_first_suspended`），各帶 `date` 與 `source`。占量比是股數 ÷ 同一天 `market_bars.volume` × 100（一位小數），日 K 沒有量時是 null（同 [DATA_SOURCES 當沖比](../DATA_SOURCES.md#借券賣出與當沖)的算法）。
  - **取哪一天**：每張表、每個市場（依該檔的 `instruments.exchange`：上市讀 `twse_*`、上櫃讀 `tpex_*` 的 `source`）各自取「`trading_date` ≤ 名單日 T、`collected_at` ≤ 截止點 D 08:15」的最新一天，三張表各自算。正式排程下這一天是 T：daily 在 T 晚上 21:30 寫估值的 T、借券的 T（20:30 的第一次更新）與當沖的 T（官方 T+2 才定版，T 晚上看到的是輔助值）；借券的 T−1 與當沖的 T−1、T−2 在 D 晚上才重抓，08:15 前不會有。不用 T 之後的日子，也不用截止點之後寫入的列。
  - **沒有值不補 0**：那天官方表上沒有這檔是 `{"status": "not_listed", "date": …}`（借券只列信用交易標的，當沖只列當天的當沖標的）；那個市場在 T 以前完全沒有列是 `{"status": "missing"}`；那天的列被截止點之後的重抓改寫過（[重抓逐列比](../DATA_SOURCES.md#借券賣出與當沖)：值不同的列原地更新、`collected_at` 換成新的）是 `{"status": "not_by_cutoff", "date": …}`，因為截止點當時的值已經不在 DB 了。
  - 最上層加 `activity_lists`：每張表、每個市場的 `status`（`available`／`missing`）、`date`、`source`。
  - `input_gaps`：拿掉現行版本裡這三張表回答了的「未提供」條目（持有：`valuation`、`securities_lending`；短線：`securities_lending`、`day_trading`），其他照舊；每張表、每個市場最新一天不是 T 時加一條 `{item, exchange, text}`：`item` 是 `valuation`／`securities_lending`／`day_trade`，文字寫「名單日 T 以前無資料」或「名單日 T 無資料，最新是 <日期>」。所以三張表都有 T 的列時不加任何一條。
- **核對、紀錄、對答案**：同各自的 v1；每次呼叫記模型與提示版本。對答案與月報本來就依 `prompt_version`＋`role` 各算一套（[對哪些判讀](#對答案)、[月報](#月報)），挑戰者自動算到、在月報與現行版本並列；短線「同題材超過 2 檔」那段只列現行版本（挑戰者的看它自己 `checks_json.theme_over_limit`）。
- **日誌**：見 [SCHEDULING ai-list](../ops/SCHEDULING.md#scheduler-容器的排程serve)：`--- challenger input …`、`--- challenger status=…`、寫入後 `--- challenger stored …` 與 `done` 時的每檔列。

### 第二個挑戰者（ai_hold_v3、ai_short_v3）

[#1741](https://github.com/YiCheng0608/stock-lab/issues/1741)：v2 的輸入再加正式 DB `quarterly_statements` 的季報事實（[正式 DB 的季報大項與現金流量](../DATA_SOURCES.md#正式-db-的季報大項與現金流量)），提示詞多寫季報怎麼讀（`prompts/ai_hold_v3.md`、`ai_short_v3.md`），其餘（schema、代碼表、ATR 倍數、價位事實與核對）同 v2（`PROFILES` 只多 `statement_inputs`）。不直接改 v2：v3 對 v2 看季報的效果，v2 對現行版本看估值、借券、當沖的效果。

- **順序與隔離**：現行版本 → v2 → v3 → [量化加 AI 複核](#量化加-ai-複核quant_review)。`role` 同樣是 `challenger`，以 `prompt_version` 區分；上面「何時跑」「不影響現行版本」的規則每個挑戰者各自算：v2 失敗、逾時或例外，v3 照樣看剩餘時間跑。
- **輸入**（`ai_list_input.with_statements`，接在 `with_activity` 之後，另做一份拷貝，v2 與現行版本的 `input_hash` 不變）：每檔加 `quarterly_statement`，讀可得日（`announcement_date`，首見出表日）≤ 名單日 T 的最近一季：
  - `quarter`（例如 `2026Q3`）、`period_end`、`available_date`、`source`。
  - `roe_quarter_pct`：單季 ROE（%，兩位小數，不年化），算法照 DATA_SOURCES「季度 ROE」。算不出時是 null，`roe_status` 寫原因：`no_prior_quarter`（缺前一季）、`missing_value`（缺淨利或權益）、`equity_not_positive`（任一季底權益 ≤ 0）、`not_by_cutoff`；算得出是 `available`。
  - `cash_flow`：`cfo_ytd_thousand_ntd`、`capex_ytd_thousand_ntd` 是年初至今、千元、DB 原值（流出為負），`ytd_months` 是累計幾個月；還沒有現金流量是 `{"status": "missing"}`。
  - **截止點之後寫的不讀**：列是原地更新的，`collected_at` 晚於截止點 D 08:15 就是 `{"status": "not_by_cutoff", "quarter": …}`，不退回更早的一季。現金流量由 statements job 另外補進同一列、不改 `collected_at`，所以看它自己那份 raw 的收集時間。完全沒有季報是 `{"status": "missing"}`。
- 最上層加 `statement_quarters`（各季有幾檔）。`input_gaps` 拿掉現行版本的 `quarterly_statements`、`roe` 兩條，改列真的缺的：`{item, reason, symbols, text}`，`item` 是 `quarterly_statements`／`roe`／`cash_flow`，每個原因一條、`symbols` 是哪幾檔；整季沒資料的公司三項都列，都有就一條也不加。現行版本的 `fundamental` 照舊，它的 `roe` 沒有來源、是 null。

### 第三個挑戰者（ai_hold_v4、ai_short_v4）

[#1792](https://github.com/YiCheng0608/stock-lab/issues/1792)（決定 [7974102230](https://github.com/YiCheng0608/stock-lab/issues/1792#issuecomment-7974102230)）：v3 的輸入再加台股在美國掛牌的 ADR 漲跌（[台股 ADR 日線](../DATA_SOURCES.md#台股-adr-日線)：TSM→2330、UMC→2303、ASX→3711、CHT→2412、IMOS→8150），提示詞多寫 ADR 怎麼讀（`prompts/ai_hold_v4.md`、`ai_short_v4.md`），其餘同 v3（`PROFILES` 只多 `adr_inputs`）。v4 對 v3 看 ADR 的效果。

- **順序**：現行版本 → v2 → v3 → 複核 → v4（`LATE_CHALLENGER_VERSIONS`），排最後，不占前面幾個比較的時間。其他規則同上面的「何時跑」「不影響現行版本」。
- **不呼叫的情況**：候選裡沒有這 5 檔，記 `skipped reason=no_adr_candidate`；有、但沒有一檔有可用的 ADR 資料，記 `skipped reason=no_adr_data`。都不寫判讀列。至少一檔有就呼叫。所以比較 v4 與 v3 時只比 v4 有判讀的日子。
- **輸入**（`ai_list_input.with_adr`，另做一份拷貝，其他版本與複核的 `input_hash` 不變）：這 5 檔各加 `adr`，沒有 ADR 的股票沒有這個欄位。
  - **算哪一段**：基準是台股名單日 T 之前最後一個美股交易日的收盤（`base_us_date`），算到最新一天（`us_date`），`us_sessions` 是經過幾個交易日。基準在台北 T 日清晨、台股開盤之前，所以這段包含台股 T 日整個交易時段，和 `tw_change_pct` 有重疊，不是只有台股收盤之後的漲跌；提示詞也寫明，並要求不把兩個數字相減。平常是 1；台股長假後會是好幾個。
  - `change_pct`：這段的漲跌幅（%，兩位小數），用**未還原**收盤。
  - `adjusted_change_pct`：用還原收盤算的同一段，和 `change_pct` 差 0.5 個百分點以上才給，代表這段有除息或分割。
  - `tw_date`、`tw_change_pct`：台股在 T 當天的漲跌幅（%），就是該檔 `price.change_pct_1d`。它**已還原**除權息與減資（`tw_change_basis=list_date_raw`），和 `change_pct` 的口徑（`change_basis=raw_close`）不同，提示詞也寫明。
  - 另有 `symbol`、`close_usd`（美元）、`expected_us_date`（D 的前一個平日）、`source`。成交量是暫時值，不給。
  - **沒有資料是 `status`，不是 0**：`missing`（T 以後沒有任何一天，還沒到或美股休市，不分）、`no_base`（沒有 T 以前的收盤）、`not_by_cutoff`（用到的列在截止點 D 08:15 之後被改寫）。`first_seen_at` 晚於截止點的列當作沒有。
  - **來源那天的列有誤被退**（[#1888](https://github.com/YiCheng0608/stock-lab/issues/1888)，[只退一列](../DATA_SOURCES.md#台股-adr-日線)；`us_adr_bars.rejected_days` 只讀截止點以前擷取的回應）：不拿更早的一天代替，日期寫在 `rejected_us_dates`。基準那天被退是 `status=base_rejected`；T 以後只有被退的日子是 `status=latest_rejected`；T 以後另有收盤時照給 `change_pct`，被退那天（在 `us_date` 之前的）算進 `us_sessions`。用到的收盤是保留的舊值時，還原收盤可能和另一天不是同一次回應的口徑，不給 `adjusted_change_pct`，寫 `adjusted_change_status=not_comparable`。提示詞與版本不變，由 `input_gaps` 的文字說明。
- `input_gaps`：拿掉「個股 ADR 未收集」那條，改列真的缺的 `{item: "adr", reason, symbols, text}`：上面各種 `status`，以及 `expected_missing`（有資料，但最新一天早於 `expected_us_date`）、`expected_rejected`（同樣只到較早的一天，因為 `expected_us_date` 那列被退）。都有就一條也不加。

## 量化加 AI 複核（quant_review）

[#1686](https://github.com/YiCheng0608/stock-lab/issues/1686)：[#1608 同池比較](evidence.md#同池比較原-ai純量化量化加-ai-複核1608)第三組的向前真實紀錄。把純量化的前 10 名交給 AI，AI 照現行版本的規則挑、排名次、給價位，存成 `role=quant_review`（`worker.quant_review.ROLE`）；只存檔，不顯示、不推送、不替換現行名單（換不換由使用者決定，#1 [7817393242](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7817393242)）。持有與短線各一次，程式在 `worker.quant_review`，`ENABLED` 設 False 就不跑。

- **候選**：照 #1608 凍結的定義（`same_pool_compare.stored_pools`、`quant_names`）：名單日 T 存下的晚上那輪池（`candidate_pool_runs` 的 `phase=evening`，持有讀 `candidate_pool_%`、短線讀 `short_pool_%`，同一天存了兩版時取 id 最大的那輪），其中入選（`selected`）、層級 5（市場訊號）的股票，照池的名次（沒有名次的排最後，同名次照標的 id）取前 10 名。`test_quant_review.py` 用同一份 fixture 跑本程式與 #1608 工具，兩邊要一樣；常數（10、層級 5、版本樣式、09:00 開盤）也逐一比對。
- **輸入**：現行版本這次 run 組的那份輸入（現行版本稍早已 `done` 時以這次的時點重組），深拷貝後只把 `candidates` 換成這 10 檔、照上面的順序，每檔的內容（價量、籌碼、新聞、`level_facts` 等）就是現行版本那份裡的同一項，不另算；其餘欄位不動。
- **提示詞、schema、核對**：都是現行版本的（持有 `ai_hold_v1`、短線 `ai_short_v1`），`prompt_version` 也記它，不另開版本。持有版的提示詞與 schema 允許最多 10 檔，照舊不改；#1608 比較時照 `reading_picks` 只取名次 1～5（`TOP`），同原 AI 持有版的取法，短線版本來最多 5 檔（[登記後的釐清](evidence.md#同池比較原-ai純量化量化加-ai-複核1608)，[#1686 決定 7885566179](https://github.com/YiCheng0608/stock-lab/issues/1686#issuecomment-7885566179)）。複核跟著現行版本換版：用的是 `PROMPT_VERSION`，現行版本換版那天起複核也換，和原 AI 組同步；`same_pool_compare` 不依提示版本分段，換版時照 #1608 登記處理。核對、價位、重試與 `checks_json` 同現行版本，`checks_json.quant_review` 另記 `pool_run_id`、`pool_version`、`pool_status`、`market_tier` 與交出去的 `candidates`（`instrument_id`、`symbol`）。複核列的 `pool_phase` 沿用現行版本那份輸入的值（可能是 `morning` 或 `interim`），候選實際來自晚上那輪；候選的來源看 `checks_json.quant_review.pool_run_id`，不看 `pool_phase`。
- **不呼叫的情況**（都寫一列 `failed`、`attempts=0`，那天這一組沒有決策）：T 沒有晚上那輪 `no_evening_pool`（空手）；那輪沒有層級 5 的入選股 `no_candidates`；前 10 名有現行版本輸入裡沒有的股票（例如晚上那輪另存了現行版本不讀的版本）`candidate_not_in_input`；時間不夠 `no_time`。
- **開盤前才算**：`done` 而且 `finished_at` 早於 D 的 01:00 UTC（台北 09:00 開盤）才是當天的決策；之後才完成的存成 `status=done_after_open`，保留 `output_json`，不寫 `ai_list_picks`。#1608 的讀法另要求 `trigger=scheduler`（[三種來源](backtest_data.md#三種來源)）。
- **何時跑**：同一次 ai-list／ai-short run 裡，兩個挑戰者之後（現行版本 → v2 → v3 → 複核），共用同一把鎖與 12 分鐘上限，剩不到 CLI 的 300 秒就記 `failed reason=no_time`、不呼叫：現行版本的時程優先，其次是挑戰者。一天一次：同一天同版本已有 `done` 或 `done_after_open` 的複核就記 `skipped reason=already_done`、不呼叫；`failed`／`rejected` 之後再跑另加下一個 `sequence`。
- **不影響現行版本**：同挑戰者：結果、失敗、逾時或例外只寫 `--- quant_review …` 日誌列與它自己的 `ingestion_runs`（`metadata_json.reading.role=quant_review`）、raw 與判讀列；`--- result` 列與 exit code 只代表現行版本；頁面、API、08:45 通知、盤中通知與加入追蹤只讀 `role=champion`。讀 `ai_list_readings`／`ai_list_picks` 的程式要以 `role` 分開，`quant_review` 的列不是實際推送的名單。對答案與月報依 `prompt_version`＋`role` 各算一套，複核的 `done` 列也會算到、和現行版本分開列。

## 輸出

提示詞 `ai_hold_v1`，schema `ai_list_reading.HOLD_OUTPUT_SCHEMA`（`ai_list_v1` 是 `OUTPUT_SCHEMA`；以 `--json-schema` 傳給 CLI，程式再驗一次）。兩版只差 `picks[].method` 的代碼表：

- `market`：`stance`（`bullish`／`bearish`／`neutral`）、`confidence`（`high`／`medium`／`low`）、`method.basis`（1～5 個，依重要性排、不重複：`us`、`tx_night`、`tx_day`、`news`、`taiex`）、`reasons`（2～4 條）。
- `sectors`：同 `premarket_v1`。
- `picks`：最多 10 檔，每檔：
  - `symbol`、`rank`（1 起連號，1 是 AI 最看好的）；
  - `method`：`setup`（`breakout` 突破、`pullback_support` 回檔到支撐、`oversold_rebound` 跌深反彈、`theme_momentum` 題材發酵、`news_catalyst` 消息催化、`chip_accumulation` 籌碼集中、`trend_follow` 趨勢延續、`fundamental_growth` 營收獲利成長）、`basis`（1～3 個，陣列順序就是主次：`news`、`chips`、`technical`、`sector`、`market`、`fundamental` 基本面）、`confidence`；`trend_follow`、`fundamental_growth` 與 `fundamental` 是 `ai_hold_v1` 才有；
  - `reasons`：1～3 條 `{text, refs}`（條數由 schema 擋），「根據……，推論……」，價位寫成名詞（進場區、停損、目標）；
  - `levels`：`entry`（`type`：`breakout` 站上 `low` 才算、`high` 是不追價上限；`pullback` 回到 `low`～`high` 之間才算；`low`、`high`、`condition`）、`stop`、`target_1`、`target_2`（可為 null），每個價位是 `{price, refs, atr_multiple}`；`exit_conditions` 0～2 條；`valid_sessions` 1～5 個交易日（進場區的有效期，持有版也一樣，不是持有天數）。
- `empty_reason`：空名單時必填，否則 null。大盤偏空可以空名單（1/4 Q1-4 A），提示詞寫「偏空且信心不是 low 時傾向空名單」，程式不強制。
- `data_gaps`：`{text, refs}`。

提示詞的 SHA-256 釘在 `ai_list_reading.PROMPTS`、兩版 schema 的釘在測試：改了任一個要換版本。每列記它那版的 `schema_sha256`。

## 核對

依序；第一個不過的是 `reason`。

| 層 | 檢查 | 不過時 |
| --- | --- | --- |
| 整份 | schema：結構、代碼表外的值、`basis` 重複、`valid_sessions` 超出 1～5、理由條數（每檔 1～3、大盤 2～4）、超過 10 檔（`schema`；超過上限由 schema 擋、重試 1 次，決定 [7237841394](https://github.com/YiCheng0608/stock-lab/issues/1145#issuecomment-7237841394)） | 重試 1 次，仍不過 `rejected` |
| 整份 | 代號不在候選池（`not_in_pool`）、重複（`duplicate_pick`）、`rank` 不是 1～n 連號（`rank_not_contiguous`）、空名單沒寫原因（`empty_without_reason`） | `rejected`，不重試 |
| 整份 | `news:<id>` 不在輸入（`unknown_news_ref`） | 重試 1 次（同一份提示與輸入；剩下不到 300 秒不重試），仍不過 `rejected`（[#1195](https://github.com/YiCheng0608/stock-lab/issues/1195)） |
| 整份 | 下單指示用語（`directive_words`，同 [premarket_v1](premarket_ai.md#核對)；查所有理由、進場條件、出場條件、資料缺口與 `empty_reason`） | `rejected`，不重試 |
| 單檔 | 見下面「每檔的價位」 | 單檔不過，整份照 `done` |
| 只記錄 | 理由、進場條件與出場條件裡不是該檔任何輸入數字、答案價位或修整到 tick 後的顯示價位的價位寫法（`price_mentions`，判準同 `worker.price_mentions`）、超過 120 字的理由數（`long_reasons`）、輸入沒有的族群 id（`unknown_group_ids`） | 記在 `checks_json`，不判不過 |

呼叫層的失敗（逾時、回應不是 CLI 的 JSON、CLI 錯誤）重試 1 次；`rate_limited`、`not_logged_in`、`cli_not_started` 不重試，記 `failed`；剩下不到 300 秒不再呼叫（第一次就不夠記 `no_time`，重試不夠記 `checks_json.retry_skipped=no_time`，保留第一次的結果）；提示詞與版本的雜湊不符就不呼叫（`prompt_hash_mismatch`）。

### 每檔的價位

先取整，再做其他檢查（2/4 Q2-3 A）：依 D 的升降單位，進場區下緣、目標一、目標二往下取，停損、進場區上緣往上取（`levels.tick_floor`／`tick_ceil`），有變動的記在 `rounded`。

| 檢查 | 代碼 |
| --- | --- |
| 有 `level_facts` | `no_level_facts` |
| `refs[0]` 是 `stock:<本檔代號>:<欄位>`，欄位是 `price` 的 `open`／`high`／`low`／`close` 或 `level_facts` 的 `close`、`ma5`、`ma10`、`ma20`、`ma60`、`high_20`、`low_20`、`high_60`、`low_60`、`high_240`、`low_240`（後兩個 `ai_list_v1` 沒有）、`volume_node_60.low`、`volume_node_60.high`、`limit_up`、`limit_down`，而且有值 | `ref_not_price_field` |
| `atr_multiple` 是 0、±0.5、±1、±1.5、±2、±3、±4、±5 之一（`ai_list_v1` 到 ±3；持有的目標看約 20 個交易日，#1223 Q7 A） | `atr_multiple_not_allowed` |
| 倍數不是 0 時有 `atr14` | `no_atr` |
| AI 給的價位和「基準＋倍數×`atr14`」相差不超過 max(2 個 tick, 0.5%)（tick 取基準算出的價位那一級） | `ref_mismatch` |
| 取整後的進場區與停損在 D 的漲跌停之內；目標一、目標二不判（約 20 個交易日的目標超過 D 的漲停是常態；`ai_list_v1` 每個價位都判）（ETF 不判） | `outside_limits` |
| 取整後 停損＜進場下緣≤進場上緣＜目標一＜目標二 | `order` |
| RR ≥ 1.0（2/4 Q2-4 A） | `risk_reward_below_min` |

- **RR**：(目標一 − 參考進場) ÷ (參考進場 − 停損)，用取整後的價位；參考進場在突破是進場下緣、拉回是進場區中點（同規則價位的 `risk_reward_basis`）。程式算，四捨五入到兩位小數，存的和判「≥ 1.0」用的是同一個兩位小數（0.995 存 1.0、算過；PR #1151 review 必修 2）；參考進場不高於停損時是 null。
- **單檔不過**（2/4 Q2-5 A）：名次、判讀方式、理由照留，`display_levels_json` 是 null（不顯示價位、不進盤中通知、不能加入追蹤，由後續任務照此讀）。

## 紀錄

只新增，不改、不刪。表與 `premarket_ai_*` 分開（3/4 Q3-1 A：`premarket_score_v1` 對 `premarket_ai_readings` 所有 `done` 的列算分）。

- **`list_kind`**（0055，[#1230](https://github.com/YiCheng0608/stock-lab/issues/1230)，#1223 Q9 A）：兩張表都有，`short` 或 `hold`、NOT NULL，寫入時由版本定（`ai_list_reading.PROFILES`：`ai_list_v1`、`ai_hold_v1` 是 `hold`，[`ai_short_v1`](ai_short.md) 是 `short`）；`ai_list_picks` 的和它所屬判讀那列相同。0055 之前存的列都是 `ai_list_v1`，升級時補 `hold`（欄位在 SQLite 留著 `DEFAULT 'hold'`，程式不靠它）。降級在有 `short` 的列時拒絕。

- **`ai_list_readings`**：每次執行一列，欄位同 `premarket_ai_readings`（`session_date`、`list_date`、`role`（`champion`；挑戰者是 `challenger`，[#1619](https://github.com/YiCheng0608/stock-lab/issues/1619)；量化加 AI 複核是 `quant_review`，[#1686](https://github.com/YiCheng0608/stock-lab/issues/1686)）、`sequence`、`trigger`、`prompt_version`、`prompt_sha256`、`schema_sha256`、`model_alias`、`llm_model`、`pool_phase`、`cutoff_at`、`input_hash`、`input_json`、`status`、`reason`、`error`、`output_json`、`checks_json`、`attempts`、`attempts_json`、`duration_ms`、`usage_json`、`ingestion_run_id`、`started_at`、`finished_at`），另加 `market_method_json`（`done` 時大盤的 `basis`，依序）。`checks_json.picks` 是每檔的價位核對，`picks_passed` 是全過的檔數。
- **`ai_list_picks`**：`done` 的每檔一列：`reading_id`、`rank`、`instrument_id`、`symbol`、`pool_item_id`、`pool_sources_json`、`on_rule_list`（背景規則名單有沒有它）、`setup`、`basis_json`（依序）、`basis_primary`、`confidence`、`levels_json`（AI 原樣）、`levels_check_json`（逐項的基準、預期值、容許值、取整與不過的項目）、`display_levels_json`（全過才有：取整後的進場區、停損、目標、RR、`valid_sessions`、`valid_until`）、`risk_reward`、`valid_sessions`、`valid_until`（D 算第 1 個交易日，依存的交易日曆往後數，沒標休市的平日算交易日）、`exit_conditions_json`、`reasons_json`、`rule_levels_json`（輸入裡該檔的規則價位，沒有是 null）。
- **重跑**：同一天、同版本、同 `role` 已有 `done` 就不呼叫，記 `skipped reason=already_done`；`failed`／`rejected` 之後再跑才另加下一個 `sequence`。呼叫期間不寫 DB：每次呼叫的提示與回應先寫 raw 檔，呼叫結束、再查一次維護模式後，才在同一個交易裡寫 `ingestion_runs`（`run_type=ai_list`）、`raw_payloads`（`source=ai_list`）、判讀與每檔列。
- **模型與提示版本**：每次呼叫記 `prompt_version`、`prompt_sha256`、`schema_sha256`、`model_alias`（`sonnet`）與 CLI 回報的 `llm_model`。

## 顯示

今日名單頁（「今日名單」分頁的第一塊）、08:45 的 Telegram（`worker.notify`、`worker.notify_card`）與 `GET /api/ai-list` 讀同一個函式 `app.ai_list.view`（[#1146](https://github.com/YiCheng0608/stock-lab/issues/1146)）。[#1232](https://github.com/YiCheng0608/stock-lab/issues/1232) 起有兩份（#1223 決定 [7386772231](https://github.com/YiCheng0608/stock-lab/issues/1223#issuecomment-7386772231) Q11、Q12、Q13 A）：`view(kind=)`／`GET /api/ai-list?kind=short|hold`（不給是 `hold`），短線讀 `list_kind=short`（[ai_short_v1](ai_short.md)），持有讀 `list_kind=hold`，版本不限：`ai_list_v1` 與 `ai_hold_v1` 都算（#1230）；都只讀 champion（`role=champion`）。下面的規則兩份各自算，一份沒有不影響另一份。頁面一直顯示最新一份、一定標名單日期（#1 [7235380964](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7235380964)）；文案在 [UI_COPY_SPEC §10 AI 名單](../UI_COPY_SPEC.md#10-每日候選)，Telegram 的格式在 [SETUP 每日 Telegram 通知](../ops/SETUP.md#每日-telegram-通知)。

- **哪一天**：給 `date`（交易日 D；Telegram 給當天）就是那天，不給時是有紀錄的最新一天。那天有 `done` 就是它（[重跑](#紀錄)：同一天第一個 `done`）。
- **沒有自己的名單**（那天 `failed`／`rejected`，或那天沒有任何列；1/4 Q1-5 A）：改顯示那天以前最新的 `done` 名單，`failure` 寫那天的狀態、原因與失敗句；一份 `done` 都沒有時 `status=missing`（仍帶 `failure`）。單檔的價位核對不過不走這裡（見下面每檔的 `levels`）。
- **換版那天不空窗**（#1223 決定 [7386772231](https://github.com/YiCheng0608/stock-lab/issues/1223#issuecomment-7386772231) Q1 A 的條件）：部署當天 `ai_hold_v1` 還沒有 `done` 時，照上一條沿用之前最新的 `done`，也就是 `ai_list_v1` 那份，並標它的名單日期。同一天兩版都有 `done` 時顯示現行版本（`PROMPT_VERSION`）的；之前最新的一份也是同一天先看現行版本。盤中通知與開盤後檢查讀的 `shown_reading` 照同一套規則。
- **兩份互標**：一檔（同一個 `instrument_id`，不只比代號）也在另一份（照另一份用同一個 `date` 會顯示的那份，含沿用上一份）時，`also_in` 是 `{kind, rank, session_date, text}`，`text` 是「也在持有 #n」或「也在短線 #n」；另一份的名單日和這份不同時 `session_date` 是那一天、`text` 接「（MM/DD）」（同主流名單的「今日名單 #n」），相同時 `session_date` 是 null；不在是 null。讀另一份出錯時這份照常顯示、不標 badge，記一行 log（`ai_list other list unreadable kind=… error=…`）。
- **同族群**（[#1504](https://github.com/YiCheng0608/stock-lab/issues/1504)，ROADMAP [部位與風險](../ROADMAP.md#部位與風險階段三)，PRODUCT_SPEC [§3](../PRODUCT_SPEC.md#3-事件與族群研究)「題材重疊時…不得重複相加」）：`group_overlap` 讀顯示那份判讀的輸入快照 `input_json.candidates[].groups`（`worker.premarket_input.groups_of` 寫的名單日 T 有效成員，官方產業 `official_industry` 與題材 `theme`，持有與[短線](ai_short.md#輸入)同一個函式），不另查 DB。名單上每一檔都算（價位核對不過、已過有效期的也算）；同一族群有 2 檔以上是一項，一檔屬幾個族群就各算一次；幾個族群在這份名單上的成員完全相同時合成一項（名稱以「、」連接，官方產業在前），不把各族群的檔數相加；檔數多的在前，同數時依名次組由小到大。短線、持有各自算、不跨份；沿用上一份時照顯示的那份算，`list_date` 是那份的名單日。快照裡某檔沒有 `groups` 這個鍵（或不在快照裡）時記「族群無資料」、不計入；`groups` 是空陣列（ETF、不屬於任何族群）就是沒有族群。和短線的 `checks_json.theme_over_limit`（[ai_short 輸出與核對](ai_short.md#輸出與核對)：只算題材、超過 2 檔才記、只記錄）不同，這裡不讀它。
- **每筆風險額度**（[#1508](https://github.com/YiCheng0608/stock-lab/issues/1508)，ROADMAP [部位與風險](../ROADMAP.md#部位與風險階段三)，PRODUCT_SPEC [§5](../PRODUCT_SPEC.md#5-一檔一張行動摘要與完整交易計畫)「風險預算未知時不給張數」）：使用者願意每筆承擔的最大虧損（元），存在 `user_settings`（`key='per_trade_risk'`，`value_json` 是 1～100,000,000 的整數；和我的庫存每檔持倉的 `portfolio_positions.risk_budget` 分開，不互讀）。`POST /api/settings/risk`（body `{"per_trade_risk": n}`）存或覆寫，`DELETE /api/settings/risk` 清除（沒有也回 200），兩者都經 `browser_gate`；0、負數、小數（含 `20000.0`）、字串、布林、null、NaN／Infinity、超過上限、其他鍵都是 422、DB 不變。不另開 GET：`GET /api/ai-list` 讀它並傳給 `view(per_trade_risk=)`，存的值不在範圍內時當未設定、記一行 log；08:45 的 Telegram 不傳（`view` 預設 None），訊息不變。換算（`app.ai_list.pick_sizing`）只對有 `levels` 的檔（核對過、未過有效期）：每張風險＝（`levels.entry.high` − `levels.stop`）× 1,000 股，以 Decimal 算、取整數元（往上取；價位到分，實際是整數），張數＝floor(額度 ÷ 每張風險)。用進場上緣（突破的不追價上限、拉回的進場區上緣）而不是 RR 與 K 線用的參考進場（`reference_entry`）：每股風險最大、張數最少，進場區內成交、跌到停損時虧損不超過額度。不含手續費、證交稅、滑價與跳空，不換算零股。算出 0 張寫「不足 1 張」；每張風險 ≤ 0（核對保證不會發生）不換算、記 log。今日不適用、除權息警示的檔照換算；同族群那一行照舊，不和張數合算、不分攤額度。短線、持有共用同一個額度。張數是 AI 推論價位的換算，不是下單指示。
- **短線的到期**：短線那份的 `horizon_end` 讀判讀列的 `checks_json.horizon_end`（[ai_short 紀錄](ai_short.md#紀錄)，不另算），`horizon_text` 是「短線到期 {MM/DD}」；持有兩者都是 null。
- **兩份都有的**（[#1234](https://github.com/YiCheng0608/stock-lab/issues/1234)）：今日不適用（`open_check`）、盤中通知與加入追蹤，見[開盤後檢查](#開盤後檢查)與[盤中通知與加入追蹤](#盤中通知與加入追蹤)。
- **`pool_phase`**：照那一列的值；短線那天沒有短線池時存 `none`，但那種列一定是 `failed`（`no_short_pool`），不會被顯示，`failure.reason_text` 是「當天沒有短線池」。
- **今天**：`today` 是台北的今天；`is_today` 是名單的 `session_date` 等於今天。
- **今日狀態**（`briefing`，[#1603](https://github.com/YiCheng0608/stock-lab/issues/1603)）：給 `date` 時是那天、不給時是今天（所以今天的名單還沒做好時，顯示的昨天那份是舊單）的狀態，只看那天自己的列（`day_reading`）。`state` 與 `state_text`：`new`「今日新單」（`done`、有股票）、`empty`「今日無推薦」（`done`、0 檔）、`rerun`「補跑」（`done`，但 `trigger` 不是 `scheduler`，或 `finished_at` 晚於那天台北 08:45，也就是不在 08:45 的通知裡；優先於前兩種）、`failed`「今日失敗」（最新一列 `failed` 或 `rejected`）、`missing`「今日未產出」（沒有列）。`text` 在後兩種接「：{原因}」（同 `failure.reason_text`）。`generated_at`／`generated_text` 是那天 `done` 列的完成時間（UTC 與台北「HH:MM」；台北日期不是那天時「MM/DD HH:MM」），`list_date` 是它的名單日 T（基準日），`trigger`、`reading_id`、`status`、`pick_count` 照那一列。顯示的名單不是那天的時，`stale` 是 `{session_date, text}`，`text` 是「舊單，非今日訊號（MM/DD）」；頁面在今日狀態 badge 之後以 warning badge 標這句，Telegram 把它寫進今日狀態那一行，舊單不當今日訊號（[每日 Telegram 通知](../ops/SETUP.md#每日-telegram-通知)）。
- **重播**（#1603）：`view` 的 `as_of`（naive UTC）只讀那時已完成（`finished_at <= as_of`）的列，`notify --dry-run --now` 用它重播某天早上送出的那則；API 不帶。

| 欄位 | 內容 |
| --- | --- |
| `status` | `done`（有名單可顯示，可能是上一份）或 `missing` |
| `kind`、`title`、`note`、`mark` | `short`／`hold`；「AI 短線名單」／「AI 持有名單」；短線的標示句「短線：預期 1～5 個交易日，波動大。AI 推論，未經驗證，不是下單指示」（持有是 null）；「AI 推論，未經驗證」 |
| `horizon_end`、`horizon_text` | 短線的到期日與「短線到期 {MM/DD}」，見上 |
| `today`、`session_date`、`list_date`、`is_today` | 台北的今天、顯示那份名單的 D 與 T、是否今天的 |
| `briefing` | 今日狀態，見上 |
| `reading_id`、`input_hash` | 顯示那份名單的 `ai_list_readings.id` 與輸入快照的雜湊（08:45 發送紀錄用；`missing` 時沒有這兩欄） |
| `prompt_version`、`llm_model`、`model_alias`、`pool_phase`、`cutoff_at`、`finished_at` | 那一列的值（時間是 UTC、帶時區） |
| `failure` | null，或 `{session_date, status, reason, reason_text, text}`：沒有自己名單的那天、它的 `status`（沒有列是 `missing`）、`reason`、給人看的原因（`app.ai_list.REASON_TEXT`，對照在 UI_COPY_SPEC §10）與失敗句「今天的 AI 短線名單沒有產出：{原因}」（持有是「AI 持有名單」；那天不是今天時「{MM/DD} 的…」）；短線的 `not_in_pool` 寫「名單含短線池以外的股票」，`no_short_pool` 寫「當天沒有短線池」 |
| `market` | `stance`、`stance_text`、`confidence`、`confidence_text`、`basis`（依序）、`basis_text`（「台指期夜盤＞加權指數＞…」）、`reasons` |
| `sectors` | 同 [premarket_v1](premarket_ai.md#顯示)：`group_id`、`name`、`direction`、`direction_text`、`reasons` |
| `group_overlap` | 同族群（見上）：`list_date`（族群的日期，名單日 T）、`source`（「官方產業分類（證交所、櫃買中心公司基本資料）、題材表」）、`items`（每項 `{group_ids, names, types, ranks, symbols, count, text}`，`text` 是「半導體業（產業）、封測（題材）#1、#3」）、`no_data_ranks`、`no_data_symbols`、`text`（整行：「同族群：{各項以「；」連接}。同族群的股票常一起漲跌，曝險重疊，不是各自獨立的機會」，有族群無資料的檔時接「。族群無資料：#n、…」；都沒有是 null）、`summary`（收合的一行「同族群 {項數} 組，曝險重疊」，只有無資料時「族群無資料 {N} 檔」；`text` 是 null 時也是 null）。沒有名單（`missing`）時同一組鍵，值是空的 |
| `sizing` | 每筆風險額度（見上）：`{per_trade_risk, text, basis_text}`；`per_trade_risk` 是額度（未設定是 null），`text` 是設定列的摘要「每筆風險額度 20,000 元，依 AI 價位換算張數」（未設定「每筆風險額度：未設定（設定後依 AI 價位換算張數）」），`basis_text` 是口徑句「張數＝每筆風險額度 ÷（進場上緣 − 停損）÷ 1,000 股，無條件捨去到整張；以進場上緣計，進場區內成交、跌到停損時的虧損不超過額度。不含手續費、證交稅、滑價與跳空。張數只是 AI 價位的換算，不是交易指示」（Issue 建議句的「價位是 AI 推論，未經驗證」已由區塊 badge 標過，UI_COPY_SPEC §1 推論每項一次，不再寫；「買賣建議」含「建議」，改「交易指示」）。沒有名單（`missing`）時同一組鍵 |
| `picks` | 每檔依 `rank`，見下表 |
| `empty_reason`、`empty_text` | 空名單時 AI 寫的原因與「今天 AI 沒有列股票：{原因}」 |
| `data_gaps`、`input_gaps` | AI 寫的資料缺口（文字）；輸入快照標缺漏的事實（`premarket_ai.input_gaps`） |

每檔（`picks[]`）：

| 欄位 | 內容 |
| --- | --- |
| `rank`、`symbol`、`exchange`、`name`、`instrument_type`、`on_rule_list` | 名次與股票（名稱讀 `instruments`） |
| `setup`、`setup_text`、`basis`、`basis_text`、`confidence`、`confidence_text`、`method_text` | 判讀方式與中文名；`method_text` 是「突破 · 技術面＞籌碼 · 把握中」 |
| `levels_status`、`levels`、`levels_text` | `pass`／`fail`；`levels` 是 `display_levels_json`（全過才有：取整後的 `entry{type,low,high}`、`stop`、`target_1`、`target_2`、`risk_reward`、`valid_sessions`、`valid_until`），核對不過或已過有效期是 null；核對不過時 `levels_text`「價位未通過核對，未顯示」 |
| `risk_reward`、`valid_sessions`、`valid_until` | 程式算的 RR（核對過才有）、AI 給的有效交易日數與程式換算的最後一天 |
| `expired`、`expired_text` | 核對過、`valid_until` 早於今天：true 與「價位已過有效期（{N} 個交易日，至 {MM/DD}）」 |
| `corporate_action_on_session`、`corporate_action_text` | 輸入快照該檔 `level_facts.corporate_action_on_session`，或名單日 T 之後到今天（`today`）已入庫或[已預告](#除權息預告)的公司行動（`app.announced_actions.basis_changed`；D 之後才除權息的檔也標，#1148 Q3 A、#1942）；價位照顯示（決定 [7238366814](https://github.com/YiCheng0608/stock-lab/issues/1146#issuecomment-7238366814)），有價位時帶警示句「名單日後有除權息，價位以 {T 的 MM/DD} 收盤為基準，今天的漲跌停與參考價可能不同」 |
| `entry_condition`、`exit_conditions`、`reasons` | AI 的進場條件（有價位才有）、出場條件與理由（`{text, refs}`，`refs` 的寫法同 premarket_v1） |
| `level_refs` | 有價位時每個價位的基準：「進場下緣 233.00＝20 日高點（11/26） ＋0.5 倍 ATR」 |
| `pick_id`、`open_plan_id` | `ai_list_picks.id`（「加入追蹤」送它，#1148）；這檔未取消的追蹤計畫（`tracking_plans.ai_list_pick_id`），沒有是 null |
| `groups` | 輸入快照裡這檔的 `groups`（`{group_id, name, type}`）；沒有這個鍵時是 null（族群無資料） |
| `also_in` | 也在另一份時 `{kind, rank, session_date, text}`（「也在持有 #2」、別天的「也在持有 #2（11/26）」），見上 |
| `sizing` | 有額度且有 `levels` 時 `{status, entry_price, stop, risk_per_lot, lots, text}`：`status` 是 `lots`（「依每筆風險額度換算 3 張（每張風險 6,000 元）」）或 `below_one_lot`（`lots` 是 0，「每筆風險額度不足 1 張（每張風險 12,000 元）」）；`entry_price` 是進場上緣、`stop` 是停損、`risk_per_lot` 是每張風險（整數元），金額與張數加千分位。未設定額度或沒有 `levels` 是 null |
| `open_check` | 有價位時今天（`today`）的[開盤後檢查](#開盤後檢查)那一列：`check_date`、`status`、`applicable`、`reason`、`conditions`、`source`（日 K 的來源）與 `text`（不適用時「今日不適用（開盤在停損以下）」，原因對照 `app.ai_list.OPEN_CHECK_TEXT`）；當天還沒判是 null |

- **頁面**：AI 名單卡的標題列右側是「短線／持有」分頁籤（熱門族群卡的同一個 `Tabs`），網址 `?list=hold` 是持有、其他（含 `?list=short`）是短線，預設短線。`?list=` 也是頁面的名單分頁（`mainstream`／`h2`／`x4`），`short`／`hold` 不是其中之一，所以頁面停在「今日名單」分頁、由 AI 名單卡讀它；切到別的名單分頁再切回來是預設的短線。文案見 UI_COPY_SPEC §10。
- **Telegram**：同一次 notify 送兩則，短線先、持有後（#1223 Q12 A），各自有第一行、4096 字元預算、刪減順序與退路。第一行「📋 AI 短線名單 {YYYY/MM/DD}（{星期}）開盤前 · AI 推論，未經驗證」（持有是「AI 持有名單」），短線那則第二行是上面的標示句、模型那行接「・短線到期 {MM/DD}」。每則有一行今日狀態（`briefing`，#1603，`worker.notify.headline`）：今天自己的名單在標題（與短線的標示句）之後寫「AI 短線名單 {state_text}・生成 {HH:MM}・基準日 {MM/DD}」；沿用上一份（舊單）時這一行在第一行之前，寫「AI 短線名單 {text}；以下是舊單，非今日訊號（{MM/DD}）」（例如「今日失敗：呼叫出錯」「今日未產出：沒有產出紀錄」），說明文字接「・{state_text}・舊單，非今日訊號（{MM/DD}）」。其下一行是缺漏（[每日 Telegram 通知](../ops/SETUP.md#每日-telegram-通知)）。`briefing` 讀不到的退路（舊的 `view` 回應）仍是 #1146 的那一行「今天的 AI 短線名單沒有產出（{原因}）；以下是 {MM/DD} 的名單」（`_failure`）。一份都沒有時只有那一行（或「尚無 AI 短線名單」），讀名單時出錯寫「AI 短線名單無法讀取」、日誌記 `--- ai_list unreadable kind=<份別> error=<例外型別>`，那一則與另一則照送。美股四檔只在第一則，規則名單那一行在持有那則。圖片卡片放不下一頁時分頁、以相簿送出，第 2 頁起每頁都有名單日期、「AI 推論，未經驗證」與「第 k／n 頁」（#1178）。notify 不等名單、不拿名單的鎖。
- **每筆風險額度的畫面**：AI 名單區塊最後（名單之後、規則名單收合區之前）一行預設收合的 `<details>`，摘要是 `sizing.text`，展開是「每筆風險額度（元）」輸入框與「儲存」「清除」及 `basis_text`；每檔 `sizing` 非 null 時 `sizing.text` 接在「加入追蹤／已在追蹤」旁。追蹤計畫不記張數。文案見 UI_COPY_SPEC §10，版面見 DESIGN_SYSTEM §4。
- **K 線卡**：今日名單頁選中有價位的檔時畫 AI 價位線（標「AI」）；個股頁照舊畫規則價位線。
- **逐筆追蹤**：AI 名單區塊最後一行「AI 推薦逐筆追蹤」連到 `/ai-picks`，見 [AI 推薦逐筆](ai_list_trace.md)（[#1671](https://github.com/YiCheng0608/stock-lab/issues/1671)）。
- **verify**：today T30（[features/today.md](../../.claude/skills/verify-stock-lab/features/today.md)）。

### 除權息預告

除權息那筆要到當晚 daily 才進 `corporate_actions`，當天早上只有交易所的預告知道（[#1942](https://github.com/YiCheng0608/stock-lab/issues/1942)）。`app.announced_actions.basis_changed` 回答「這檔在名單日之後、到今天（含）有沒有已入庫或已預告的公司行動」，頁面、08:45 Telegram 與盤中通知都用它；有的話三處照已入庫的一樣處理，不換算價位。

- **讀哪一份**：該交易所預告表最近一份 raw（`raw_payloads.id` 最大的；來源與欄位見 [DATA_SOURCES 除權息預告](../DATA_SOURCES.md#除權息預告)）。只看最近一份，所以取消或改期的以它為準；最近一次 daily 沒抓到時，之前那份仍是最近一份。
- **讀不到**：沒有原檔、檔案不見或壞掉、欄位不認得時只看已入庫的，不擋頁面與通知。有原檔卻讀不到才記一行 warning 日誌，沒有原檔不記 warning。
- **範圍**：預告不寫進 `corporate_actions`，還原因子、追蹤、對答案與輸入快照都不受影響。只看已入庫的地方見[限制](#限制)。

## 開盤後檢查

今日不適用（[#1148](https://github.com/YiCheng0608/stock-lab/issues/1148)，#1142 [2/4](https://github.com/YiCheng0608/stock-lab/issues/1142#issuecomment-7235671507) Q2-7 A）：程式判，不用 AI。規則是 `app.ai_list_score.open_check`（[對答案](#對答案)的 `open_check` 同一個函式）：開盤 ≤ 停損、≥ 目標一，或突破型 > 進場區上緣（不追價上限），任一成立是今日不適用；拉回型開在進場區之上不算（有效期內仍可能回來）。判兩次，各有用途：

- **09:00 Telegram**（`worker.intraday`）：盤中用富果的開盤價判，只送 Telegram 給使用者本人，不寫 DB；訊息只寫代號、名稱與原因，不寫富果的開盤價（[SCHEDULING intraday](../ops/SCHEDULING.md#scheduler-容器的排程serve)）。不適用的那檔當天不再發價位通知。
- **當晚存檔**（daily 的 `ai_list_open_check` 步驟，`backend/worker/ai_list_open_check.py`，`worker.cli ai-list-open-check`）：用當天（X）證交所／櫃買的官方日 K 開盤價判頁面那天顯示的兩份名單（短線與持有各自的 `app.ai_list.shown_reading`：X 自己的 `done` 名單，沒有就用之前最新的一份；短線過了 `horizon_end` 不判，#1234），每檔價位核對過、`valid_until` 不早於 X 的各判一次（同一檔在兩份裡是兩檔，各判一次；一份讀不到時那份記在 `skipped`、stderr 一行 `warning:`，另一份照寫）；開盤價與「價位 × 因子」比（名單日的基準換到 X 的原始基準，同對答案），所以 T 到 X 之間的除權息已換算，另記 `corporate_action`。頁面讀當天那列標「今日不適用」。

**`ai_list_open_checks`**（0054，只新增、不改不刪）：每檔每天一列（`pick_id`＋`check_date`＋`check_version` 唯一，版本 `ai_list_open_check_v1`）：`reading_id`、`pick_id`、`check_date`、`list_date`、`symbol`、`status`（`checked`／`no_data`）、`applicable`、`reason`（第一個成立的條件）、`conditions_json`（全部成立的條件）、`open`（換回名單日基準的開盤價）、`bar_source`（日 K 的 `source`）、`corporate_action`、`computed_at`。X 的日 K 還沒進 DB 的檔不寫（記 `waiting`，下一次再寫）；有日 K 但停牌或沒有因子記 `no_data`（`no_open`）。日 K 事後更正不重寫。

## 盤中通知與加入追蹤

- **盤中通知**（`worker.intraday`，#1142 3/4 Q3-6 A；兩份，[#1234](https://github.com/YiCheng0608/stock-lab/issues/1234)，#1223 決定 [7386772231](https://github.com/YiCheng0608/stock-lab/issues/1223#issuecomment-7386772231) Q14 A）：今日名單是頁面顯示的兩份 AI 名單（短線、持有各自的 `shown_reading`），價位核對過、沒有今日不適用、還在有效期內的檔觸及 AI 進場、停損或目標價時通知，寫「AI 推論，未經驗證」；背景的規則名單不通知。訊息第一行以份別開頭（「【短線】」或「【持有】」；從 AI 名單加入的計畫標那一檔的份別）。短線過了 `horizon_end`（第 5 個交易日）就不再通知。同一檔在兩份裡時兩份各自通知（各自的價位、各自一次），富果每分鐘只問一次。一份讀不到（任何錯誤）時跳過那一份、日誌記 `--- list kind=… unreadable error=…`，另一份與我的追蹤照常（PR #1252 review）。名單日之後到今天有公司行動（已入庫或[已預告](#除權息預告)），那檔當天不通知、只發一則說明（#1148 Q2 A、#1942）。
- **加入追蹤**（#1142 3/4 Q3-7 A；兩份，#1234）：兩份核對過、還在有效期內的檔都可以加入；計畫存 AI 價位（`source_kind=ai_list`、`ai_list_pick_id`，份別由那一檔看出），照 `plan_tracking_v2` 模擬（短線的計畫不另設到期），見 [tracking 使用者追蹤計畫](tracking.md#使用者追蹤計畫)；追蹤頁的計畫卡標份別（[UI_COPY_SPEC §12](../UI_COPY_SPEC.md#12-追蹤計畫)）。

## 對答案

口徑 `ai_list_score_v1`：#1142 [3/4](https://github.com/YiCheng0608/stock-lab/issues/1142#issuecomment-7235688997)（Q3-2～Q3-4 都選 A，#1 決定 [7235996430](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7235996430)）與 #1147 決定 [7238340331](https://github.com/YiCheng0608/stock-lab/issues/1147#issuecomment-7238340331)，在看任何結果之前寫死；之後要改就是新的 `score_version`，舊列不動。常數在 `app.ai_list_score.RULES`，它與本節全文由 `test_ai_list_score` 的快照釘住。計算是 daily 的步驟 `ai_list_score`（排在 `premarket_score` 之後，`backend/worker/ai_list_score.py`，[SCHEDULING](../ops/SCHEDULING.md#日誌與-run-記錄)）與 `worker.cli ai-list-score`；純計算在 `backend/app/ai_list_score.py`。報酬、母體、大盤判對與交易日都呼叫 [premarket_score_v1](premarket_ai.md#對答案) 的同一組函式，不另寫、也不改它。AI 名單不能回測（模型已知道過去的走勢），只能從上線那天起逐日記錄、用之後才發生的走勢對答案。

- **對哪些判讀**：每個交易日 D、每個 `prompt_version`＋`role` 的 `done` 判讀（`ai_list_readings`）各算一套；`failed`／`rejected` 不算分，月報列天數。
- **交易日與休市**：同 `premarket_score_v1`：D 是第 1 個交易日，T+N 是 D 起第 N 個台股交易日；名單日之後第一個有日 K 的日子不是 D 時，確認休市才記 `no_data`（`no_session`），否則等日 K 補上。
- **報酬**：買進價加 5 bps、賣出價減 5 bps，再扣 30 bps 來回成本；價格用 `pipeline._tracking_inputs` 的除權息因子換回名單日 T 的基準。
- **除權息**：AI 價位與規則價位都是 T 的基準，`ai_levels`、`rule_levels`、`open_hold` 與今日不適用都在 T 的基準上判；T 之後到 D 有公司行動的檔（輸入 `level_facts.corporate_action_on_session`）照常算、不另排除，旗標記在每檔的 `outcome_json.corporate_action_on_session`，月報列筆數。

### 大盤

`scope=market`、`subject=market`，`horizon` 是 `d0`、`t5`：照 `premarket_score_v1` 的大盤（D 開盤起的加權指數漲跌，±0.5%／±1.5% 是平盤），另記 `basis`（`market_method_json`，依序）與 `basis_primary`（第一個）。

### 每檔

`scope=stock`、`subject` 是代號、`pick_id` 是 `ai_list_picks.id`，`horizon` 是 `t5`、`t20`。每檔記名次、`setup`、`basis`、`basis_primary`、`confidence`、`on_rule_list`、`levels_passed`（`display_levels_json` 有值）與 `corporate_action_on_session`，以及：

| 結果 | 誰有 | 口徑 |
| --- | --- | --- |
| `open_hold` | 名單每檔（含價位核對不過的） | D 開盤買、T+N 收盤賣，同 `premarket_score_v1`（`missing_bar`、`suspended_in_window`、`no_price` 不算報酬）；`excess` 是報酬減同一份判讀同一 horizon 的母體平均 |
| `ai_levels` | 價位核對過的每檔 | `tracking_v2`（`track_path`＋`settle`）：名單日是 level date，D 是第 1 根，最多 20 根（Q3-3 A：`valid_sessions` 只用在顯示）。突破用 `entry.low` 當突破價，拉回用 `entry.low`～`entry.high`，停損 `stop`、目標 `target_1`（取整後的 `display_levels_json`）。記有沒有成交、成交日、`first_trigger`（`target_1_hit`／`invalidated`／都沒有）與報酬；不能成交照 `tracking_v2` 的原因碼。核對不過的是 null，`ai_levels_reason=levels_check_failed` |
| `rule_levels` | 規則價位有進場區的檔（`rule_levels_json` 照 `premarket_score_v1` 的 `has_levels`） | 同上，換成規則價位（`entry_zone`、`invalid_price`、`target_1`）。沒有的是 null，`rule_levels_reason=no_rule_levels`，不進「AI 價位對規則價位」（Q3-2 A） |
| `open_check` | 價位核對過的每檔 | 今日不適用：D 的官方日 K 原始開盤價依序和「價位 × 因子」（T 的基準換到 D 的原始基準，和 `tracking_v2` 同方向）比：≤ 停損（`open_at_or_below_stop`）、≥ 目標一（`open_at_or_above_target`）、突破型 > 進場上緣（`gap_above_entry_high`），任一成立是 `applicable=false`（全部列在 `conditions`，`reason` 是第一個）；拉回型開在進場區之上不算。`open` 記換回 T 基準的開盤價。D 沒有日 K、停牌或沒有因子記 `no_data`（`no_open`），`applicable` 是 null。唯一的算法是 `app.ai_list_score.open_check`，頁面當晚的標記（#1148）也呼叫它；不讀 `ai_list_open_checks` |

- 今日不適用的檔 `ai_levels` 照算（`tracking_v2` 本來就會記 `gap_*`），月報另列一組。

### 整體

`scope=overall`、`subject=overall`，`horizon` 是 `t5`、`t20`。每組列筆數、可比數、平均、中位數與不能比的原因碼，`tracking_v2` 的組另列成交數。

- **母體**：同 `premarket_score_v1`（D 有日 K、沒停牌的 `stock`／`ipo` 的 `open_hold` 等權平均）。
- **規則名單**（基準）：名單日的今日名單（輸入記的 `pool.today_list_run_id` 那份 `daily_candidates`）全部的 `open_hold`，與用輸入裡該檔 `strategy_levels` 的 `tracking_v2`；沒有名單記 `no_list`，不算 0。
- **AI 名單 `open_hold` 對母體的超額**＝AI 名單的平均－母體平均。
- **AI 價位對規則價位**＝同一批 AI 名單股票裡 `ai_levels` 與 `rule_levels` 都可比的檔，`ai_levels` 平均－`rule_levels` 平均；記配對檔數。
- **AI 選股對規則選股**＝AI 名單的 `open_hold` 平均－規則名單的 `open_hold` 平均。
- 任一邊沒有可比的就記 `null`（`empty_side`）。
- `counts`：每檔數、價位核對不過、今日不適用、沒有規則價位、名單日到 D 有公司行動。
- `outcome_json` 另記 `reading_id`、`pool_phase` 與 `end_date`（這個 horizon 的最後一個交易日）。

### 寫入與重跑

同 `premarket_score_v1`：一個 horizon 的最後一個交易日已有日 K 才寫，之後的日子都不讀；同一個 `reading_id`＋`scope`＋`subject`＋`horizon`＋`score_version` 已有就跳過（`ai_list_scores` 的 unique），日 K 事後更正不重算；市場已到 T+N 卻少了那根記 `missing_bar` 照寫。

### 月報

`worker.cli ai-list-score-report --month YYYY-MM` 產 markdown（讀 DB、不寫）；每月檢討（`tools/research/monthly_review.py`，[evidence 每月檢討](evidence.md#每月檢討)）把它併成一段。每個 `prompt_version`＋`role` 一節：

- **歸月**：判讀天數照 `session_date`；對答案的結果歸到**結果出來的月份**，也就是那個 horizon 的最後一個交易日（每檔 `open_hold.exit_date`、大盤 `close_date`、整體 `end_date`；確認休市沒有這個日期的列用 `session_date`），同[早盤 AI 判錯清單](premarket_ai.md#判錯清單與改版提案)。T+20 約在判讀日一個月後才出來，照判讀日歸月的話，月初跑時上個月大多還沒到期；照結果月歸，每筆剛好在一個月出現一次。累積只算月底以前已到期的結果。
- 判讀天數（`done`／`failed`／`rejected`，累積與當月）。累積與當月各一份：整體的四個比較（T+5、T+20 的每日值平均）、T+20 已對答案的每檔裡價位核對不過、今日不適用、沒有規則價位與有公司行動的筆數，以及下面的分組。
- **依判讀方式分組**：每檔依 `setup`、`basis_primary`、`basis` 含某個代碼（可重複計）、`confidence`、`setup`×`confidence`，以及狀態分組：`levels_check_failed`（價位核對不過）、`no_open`（核對過但 D 沒有可用的開盤價，今日檢查做不了）、`not_applicable`（今日不適用）、`applicable`，依序取第一個符合的。每組列筆數；`ai_levels`（看 T+20）的有價位數、成交數與成交率、可比數、勝率（可比裡報酬 > 0 的比例）、平均與中位數報酬、`first_trigger` 分布；`open_hold` T+5、T+20 對母體超額的平均；不能比的原因碼筆數。
- **大盤**：依 `basis_primary` 分組，列 `d0`、`t5` 的判對率。
- **樣本不足**（Q3-4 A，`MIN_GROUP_COMPARABLE = 20`）：`ai_levels` 可比數 < 20 的組標「樣本不足」，只列筆數（筆數、有價位數、成交數、可比數、不能比的原因碼），不列成交率、勝率、平均、中位數與 `first_trigger` 分布；`open_hold` 超額的可比數 < 20 也不列平均；大盤一組已對答案的天數 < 20 不列判對率。
- 規則名單是對答案的基準：只記錄，不提案。AI 名單的判錯清單與改版提案另開單（3/4 每月檢討第 4 點），本節不做。

## 限制

- 價位事實換到 T 的基準；T 之後有除權息時，當天的漲跌停與價位基準不同，只標 `corporate_action_on_session`，核對照 T 的漲跌停；頁面與 Telegram 價位照顯示並加警示（[顯示](#顯示)）。盤中通知遇到時那檔不通知，加入追蹤遇到時拒絕（#1148）。
- 除權息的那筆要到除權息日當晚 daily 才入庫（預告不寫入 `corporate_actions`）：08:21 組輸入時 D 當天的除權息還不在 DB，`level_facts.corporate_action_on_session` 在正式排程下幾乎都是 false；晚上存檔的 `ai_list_open_checks` 與加入追蹤也只看已入庫的。頁面、08:45 Telegram 與盤中通知另讀[除權息預告](#除權息預告)，當天早上就標。
- 減資停止買賣不一樣（[#1347](https://github.com/YiCheng0608/stock-lab/issues/1347)）：官方恢復買賣參考價在恢復日前就公布，collect 讀到就寫一列 `capital_reduction`（日期是恢復日），所以恢復日早上的輸入、頁面、Telegram 與盤中通知都已經看得到：名單日之後碰上減資的 AI 名單與 AI 計畫不盯、加入追蹤拒絕，和除權息一樣。恢復日到了官方仍沒給參考價的（例如 2026-12-07 時的 6108、6141）沒有這一列，照樣盯，collect 記非核心 warning（[DATA_SOURCES 減資停止買賣](../DATA_SOURCES.md#減資停止買賣)）。
- 重放過去的日子（`--date`）時，今日名單、自選、H2 與台指期日盤讀的是現在存的值，同 [premarket_v1 的限制](premarket_ai.md#限制)。
