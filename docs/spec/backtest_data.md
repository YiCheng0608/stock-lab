<!-- owns: 回測資料盤點、三種來源（真實推送、歷史模擬、新模型重跑）、純量化基線 backtest_baseline、持有期網格 hold_grid、持有期配對比較 hold_paired、只換進場 entry_compare、失敗與漏選歸因 loss_attribution、動能差距與流動門檻鄰近帶 momentum_gap、名次拆解 rank_ablation、買賣時點 trade_timing、簡單規則基準 simple_baselines、貢獻集中度 pool_gap_concentration、早年段 early_history、截尾一致性稽核 truncation_audit -->
# 回測資料盤點與純量化基線

先弄清楚現有歷史能重建哪一段的盤前名單，再用現有歷史跑滾動 60、120 交易日的純量化基線（短線、波段分開），之後的策略比較（[#1602](https://github.com/YiCheng0608/stock-lab/issues/1602) 第二批 D～G）都從這裡起算（[#1604](https://github.com/YiCheng0608/stock-lab/issues/1604)）。程式是 `tools/research/backtest_baseline.py`，只讀、不改產品。

## 三種來源

回測與比較的每一列輸出都帶 `source_kind`，三種分開標，不混在同一個平均裡：

| `source_kind` | 名稱 | 是什麼 | 從哪裡讀 | 能不能代表「當時的 AI 決策」 |
| --- | --- | --- | --- | --- |
| `live_push` | 真實推送 | 當天 08:45 實際推送的 AI 名單 | `ai_list_readings` 裡 champion（`role = 'champion'`）排程那次（`trigger = 'scheduler'`）、`done`、有輸入快照（`input_json`），而且在推送日 08:45 前完成（`finished_at` 早於 `session_date` 的 00:45 UTC）的那一列與它的 `ai_list_picks`；成績是 `ai_list_scores`；送出的檔案紀錄是 `notify-YYYYMMDD.log`（[通知](../ops/SCHEDULING.md)） | 能，只有它能 |
| `historical_sim` | 歷史模擬 | 用當時可得的資料、照現行池的規則重算的純量化名單，不呼叫 LLM | 日線、籌碼、重大訊息、月營收（[純量化基線](#純量化基線)） | 不能，是規則名單 |
| `model_rerun` | 新模型重跑 | 拿現在的模型對過去的日子重跑 | — | 不能；模型可能已經知道之後的走勢，只供探索 |

- **沒有快照就沒有 AI 決策**：某個名單日沒有上面那一列（`failed`、`rejected`、沒跑、`done` 卻沒存快照，或 08:45 之後才完成），那天就沒有 `live_push` 的列；不拿別天的名單、歷史模擬或重跑頂替（`backtest_baseline.ai_decision` 回 None，`test_backtest_baseline` 鎖住）。
- **推送後的補跑不算**：排程那次失敗、之後手動補跑完成的，或排程那次在 08:45 之後才完成的，標 `done_after_push`，不是當天早上的 AI 決策。例：2026-12-15、12-16 排程那次 `failed`（`cli_error`），08:50～08:52 的 `manual` 才 `done`，08:45 送出的是前一天的單（#1603 [7812574155](https://github.com/YiCheng0608/stock-lab/issues/1603#issuecomment-7812574155)）。`shadow` 版本沒有顯示、也沒有推送，不讀（`backtest_baseline.reading_status`）。
- 判讀那一列可以重試（`sequence`）：同一名單日取第一個符合的那列。
- `sources.csv` 逐日、逐名單（`short`、`hold`）列三種來源各有什麼：`historical_sim` 是有沒有重建的池，`live_push` 是判讀 id（沒有就空白，`live_push_status` 依序寫各次的 `failed`、`rejected`、`done_without_snapshot`、`done_after_push`，沒有任何一列是 `no_reading`），`model_rerun` 本工具一律空白。
- 三種來源分欄的績效面板（成熟日、樣本、勝率、淨期望、超額、尾損、回撤、族群覆蓋、漏選原因）見 [perf_panel](perf_panel.md)（[#1609](https://github.com/YiCheng0608/stock-lab/issues/1609)）。
- 第二批的「原 AI 組」只讀 `live_push`；「純量化」讀 `historical_sim`；新模型的重跑要另標 `model_rerun`，不進判定。「量化加 AI 複核」組（`role = quant_review`，[#1686](https://github.com/YiCheng0608/stock-lab/issues/1686)）也是 `live_push`，期限是 D 的 09:00 開盤，不是 08:45 推送，見 [evidence 同池比較](evidence.md#同池比較原-ai純量化量化加-ai-複核1608)。
- **`quant_review` 怎麼算 `live_push`**（[ai_list 量化加 AI 複核](ai_list.md#量化加-ai-複核quant_review)）：它沒有推送，「當天的決策」的意思是開盤前已經做好、事後沒改過。條件同 champion，只把角色與期限換掉：`ai_list_readings` 裡 `role = 'quant_review'`、排程那次（`trigger = 'scheduler'`）、`done`、有輸入快照，而且在 D 的 09:00 開盤前完成（`finished_at` 早於 `session_date` 的 01:00 UTC）的那一列與它的 `ai_list_picks`（`same_pool_compare.review_status`、`review_days`）。
  - **不是當天的決策**：程式在開盤後才完成的直接存成 `done_after_open`、不寫 `ai_list_picks`；手動補跑的 `done` 由比較工具標 `done_after_open`；`failed`（含 `no_evening_pool`、`no_candidates`、`candidate_not_in_input`、`no_time`）與 `rejected` 那天這組沒有決策，不拿別天、別組或重跑頂替。
  - 它的 `prompt_version` 是現行版本的（`ai_hold_v1`、`ai_short_v1`），和 champion 只能用 `role` 分開；讀 champion 的程式（`backtest_baseline.live_push_days` 等）本來就只讀 `role = 'champion'`，不會把複核當成推送。
  - #1686 上線前沒有這一組的列：不用 `model_rerun` 補過去的日子。

## 資料盤點

短線池（[short_pool](short_pool.md)）、候選池（[candidate_pool](candidate_pool.md)）與兩份 AI 名單（[ai_list](ai_list.md)、[ai_short](ai_short.md)）讀到的每一項資料，在正式 DB 副本與研究 DB 各量一次（`backtest_baseline.INVENTORY`）：

```bash
# 正式 DB 副本（docs/ops/LOCAL.md 的 copy_db.py，放進 task-<issue>_db volume）；發送紀錄讀正式 volume 的 logs，唯讀
docker run --rm --network none --memory 2g -v task-<issue>_db:/copy:ro -v stock-lab_stock-data:/data:ro \
  -v "$PWD":/app:ro -v "$OUT":/out "$IMG" python -B tools/research/backtest_baseline.py \
  --db /copy/stock.db --out /out --inventory production --notify-logs /data/logs
# 研究 DB，唯讀掛載
docker run --rm --network none --memory 2g -v stock-lab-research:/research:ro \
  -v "$PWD":/app:ro -v "$OUT":/out "$IMG" python -B tools/research/backtest_baseline.py \
  --db /research/stock.db --out /out --inventory research --notify-logs /research/logs
```

輸出 `inventory.md`／`inventory.json`：每項的第一天、最後一天、列數、天數、每年列數；每個交易日都該有的項目另數區間內沒有列的 TAIEX 交易日；有標的的項目另數有列的下市（`delisted`）與轉板（`transferred`）檔數。2026-12-18 實測：正式 DB 副本最新交易日 2026-12-17、alembic `0079_commodity_prices`、23 秒，發送紀錄 `notify-*.log` 28 個檔（20261104～20261217）；研究 DB 的 TAIEX 2004-02-02～2026-11-13、alembic `0079_commodity_prices`、154 秒（研究 volume 沒有發送紀錄）。標的（`stock`／`ipo`）：正式 DB 下市 39、轉板 4；研究 DB 下市 292、轉板 106。`theme_members` 這一列改成只算題材群組後，2026-12-18 另量了一次（同一份副本與研究 DB）。命令的 `--min-free-gb` 預設是研究工具的起跑門檻（見[純量化基線](#純量化基線)）；盤點只跑查詢，記憶體不夠時可以帶 `--min-free-gb 0`。

| 項目 | 誰讀 | 正式 DB 副本 | 研究 DB | 公告 | 盤前截止前可得 |
| --- | --- | --- | --- | --- | --- |
| `taiex` 加權指數日 K（交易日曆、對指數的超額、行情分段） | 短線池、候選池、AI 兩份 | 2023-09-01～2026-12-17，800 列／800 天，缺 0 個交易日，下市 0、轉板 0 | 2004-02-02～2026-11-13，5,609 列／5,609 天，缺 0 個交易日，下市 0、轉板 0 | T 收盤後（daily 21:30 起收） | T 晚上可用；盤前截止前可得 |
| `bars_twse` 上市個股日 K（開高低收、量） | 短線池（母體、volume_up、breakout20）、候選池（流動、volume、near_high_240、limit、gap）、AI 兩份（price、level_facts） | 2024-09-30～2026-12-17，572,069 列／538 天，缺 0 個交易日，下市 7、轉板 1 | 2004-02-11～2026-11-13，4,773,787 列／5,602 天，缺 0 個交易日，下市 163、轉板 13 | T 收盤後 | T 晚上可用 |
| `bars_tpex` 上櫃個股日 K（開高低收、量） | 同上市個股日 K | 2024-09-30～2026-12-17，455,843 列／538 天，缺 0 個交易日，下市 12、轉板 3 | 2007-04-23～2026-11-13，3,302,676 列／4,808 天，缺 0 個交易日，下市 129、轉板 93 | T 收盤後 | T 晚上可用 |
| `turnover` 個股成交金額（turnover_status = available） | 候選池 features 的 20 日均額（只給 AI 看，不選股） | 2024-09-30～2026-12-17，1,027,912 列／538 天，缺 0 個交易日，下市 19、轉板 4 | 2004-02-11～2026-11-13，8,076,463 列／5,602 天，缺 0 個交易日，下市 292、轉板 106 | T 收盤後 | T 晚上可用 |
| `corporate_actions` 除權息（價格基準） | 兩池的報酬與 240 日高點、AI 的還原價 | 2024-09-02～2026-12-28，3,506 列／429 天，下市 12、轉板 3 | 2004-01-13～2026-11-12，26,501 列／3,233 天，下市 210、轉板 71 | 除權息交易日前公告 | 除權息日前已知；研究工具以 action_date 回看 |
| `trading_halts` 減資、面額變更停止買賣（還原因子） | 回測的還原（portfolio_research capital_reduction）、AI 的 level_facts | 2024-08-23～2026-12-17，105 列／65 天，下市 0、轉板 0 | 2011-01-07～2026-11-14，726 列／477 天，下市 30、轉板 0 | 停止買賣前公告；參考價表恢復前才列 | 保守以 halt_start 起才算知道 |
| `chips_twse` 上市三大法人買賣超（外資有值） | 短線池 chips_top20、候選池 chips、AI 的 chips | 2024-09-30～2026-12-17，562,583 列／538 天，缺 0 個交易日，下市 7、轉板 1 | 2012-05-02～2026-11-13，3,121,060 列／3,556 天，缺 0 個交易日，下市 80、轉板 1 | T 約 16:00 後；23:00 法人重抓會改寫 T | T 晚上可用（晚上那輪讀 21:30 的值） |
| `chips_tpex` 上櫃三大法人買賣超（外資有值） | 同上市三大法人 | 2024-09-30～2026-12-17，407,393 列／538 天，缺 0 個交易日，下市 11、轉板 3 | 2014-12-01～2026-11-13，1,687,902 列／2,914 天，缺 0 個交易日，下市 84、轉板 30 | T 約 16:00 後；23:00 法人重抓會改寫 T | T 晚上可用 |
| `margin` 融資、融券餘額 | AI 短線的 chips（margin_balance、short_balance） | 2024-09-30～2026-12-17，959,952 列／538 天，缺 0 個交易日，下市 17、轉板 4 | 2004-02-11～2026-11-13，7,448,683 列／5,602 天，缺 0 個交易日，下市 251、轉板 103 | T 收盤後 | T 晚上可用 |
| `theme_members` 題材成員（theme_groups 的 group_type = theme／group_memberships，valid_from） | 兩池 hot_theme、theme_rising 與同題材上限、AI 的 groups | 2026-01-01～2026-11-24，141 列／2 天，下市 0、轉板 0 | 2026-01-01～2026-01-01，77 列／1 天，下市 0、轉板 0 | 題材表版本日（初版 2026-10-17） | 表版本日起：初版的 valid_from 2026-01-01 是回溯（[INDUSTRY_CLASSIFICATION 初版與回溯限制](../INDUSTRY_CLASSIFICATION.md)），2026-10-17 前不可知；2026-11-24 加的不回溯 |
| `theme_heat` 題材熱度 theme_heat_v1（run） | 兩池 hot_theme、theme_rising，AI 的 theme_heat | 2026-11-24～2026-12-17，18 列／18 天，缺 0 個交易日 | 0 列 | daily 當晚 | T 晚上可用；需要當時的新聞，不能重算 |
| `theme_cluster` 量價共振分群（run） | 候選池 cluster | 2026-11-24～2026-12-17，18 列／18 天，缺 0 個交易日 | 0 列 | daily 當晚 | T 晚上可用 |
| `rule_list` 背景規則名單（candidate_runs） | 候選池 rule_signal、AI 的 on_today_list／strategy_levels | 2026-10-19～2026-12-17，43 列／42 天，缺 0 個交易日 | 2026-10-19～2026-11-13，19 列／18 天，缺 0 個交易日 | daily 當晚 | T 晚上可用；歷史要跑研究回測才有 |
| `strategy_lists` H2、X4 名單（strategy_list_runs） | 候選池 h2、x4，AI 持有版的 ranks | 2026-08-25～2026-12-17，156 列／78 天，缺 0 個交易日 | 0 列 | daily 當晚 | T 晚上可用 |
| `mainstream` 主流族群名單（mainstream_runs） | AI 持有版的 ranks | 2026-11-13～2026-12-17，25 列／25 天，缺 0 個交易日 | 0 列 | daily 當晚 | T 晚上可用 |
| `news_media` 媒體新聞（news_items，source_kind = media，台北發布日） | 候選池 news、兩池 morning_news、AI 的 news | 2026-07-15～2026-12-17，25,604 列／68 天 | 2026-07-15～2026-11-14，11,146 列／35 天 | 發布時 | collected_at 起；只有上線後收的，不能回補 |
| `news_ai` 新聞 AI 判讀（news_llm_results，done） | 候選池 news（要有判讀）、AI 的 news 方向 | 2026-10-18～2026-12-18，34,306 列／60 天 | 2026-10-18～2026-11-14，14,736 列／27 天 | 判讀完成時 | llm_run_at 起 |
| `mops_events` 重大訊息（events，material_information） | 候選池 mops_event | 2026-08-02～2026-12-17，24,727 列／138 天，下市 1、轉板 0 | 2004-01-31～2026-12-07，1,243,872 列／7,997 天，下市 291、轉板 106 | 事件日（盤中或盤後） | T 晚上可用（晚上那輪讀 T 的事件） |
| `revenues` 月營收（monthly_revenues，公布日） | 候選池 revenue、AI 持有版的 revenue | 2023-10-11～2026-12-10，76,227 列／48 天，下市 1、轉板 0 | 2013-02-11～2026-11-10，292,297 列／172 天，下市 12、轉板 31 | 次月 10 日前；回補列的公布日是法定期限 | announcement_date 當晚起 |
| `fundamentals` 季報 EPS（fundamental_snapshots，Q1～Q4） | AI 持有版的 fundamental | 2023-05-15～2026-11-30，29,008 列／40 天，下市 2、轉板 1 | 2013-05-15～2026-11-16，99,333 列／103 天，下市 163、轉板 36 | 法定期限前 | announcement_date 起 |
| `watchlist` 自選（instruments.is_watchlisted，只有現況） | 候選池 watchlist | 2026-09-08～2026-09-08，3 列／1 天 | 2026-09-08～2026-09-08，3 列／1 天 | — | 只有現在的值，沒有歷史 |
| `holdings` 持股（portfolio_positions，只有現況） | 候選池 holding | 0 列 | 0 列 | — | 只有現在的值，沒有歷史 |
| `us_indices` 美股四檔指數日 K | AI 兩份的市場輸入 | 2023-09-01～2026-12-16，3,304 列／826 天，下市 0、轉板 0 | 2023-09-01～2026-11-13，3,216 列／804 天，下市 0、轉板 0 | 美東收盤後（台北清晨） | D 08:15 截止前可得 |
| `tx_day` 台指期一般時段日 K | AI 兩份的市場輸入 | 2023-09-01～2026-12-16，799 列／799 天，缺 0 個交易日，下市 0、轉板 0 | 2023-09-01～2026-11-12，775 列／775 天，缺 0 個交易日，下市 0、轉板 0 | T 13:45 後 | T 晚上可用 |
| `tx_night` 台指期夜盤（futures_night_bars） | AI 兩份的市場輸入 | 2026-11-27～2026-12-17，15 列／15 天 | 0 列 | D 05:00 收盤 | D 08:15 截止前可得 |
| `candidate_pool` 候選池 run（candidate_pool_v1／v2） | AI 持有版的股票來源 | 2026-11-27～2026-12-17，15 列／15 天，缺 0 個交易日 | 0 列 | daily 當晚（早上那輪 08:20） | T 晚上可用；寫了不改 |
| `short_pool` 短線池 run（short_pool_v1） | AI 短線的股票來源 | 2026-12-04～2026-12-17，10 列／10 天，缺 0 個交易日 | 0 列 | daily 當晚（早上那輪 08:20） | T 晚上可用；寫了不改 |
| `premarket_ai` 早盤 AI 判讀（premarket_ai_readings，done） | 早報、候選池對答案 | 2026-11-30～2026-12-17，13 列／13 天 | 0 列 | D 08:0x | 寫了不改；input_json 是當時的快照 |
| `ai_hold` AI 持有名單（ai_list_readings，list_kind = hold，done） | 真實推送（持有） | 2026-11-30～2026-12-17，14 列／14 天 | 0 列 | D 08:21 | 寫了不改；input_json 是當時的快照 |
| `ai_short` AI 短線名單（ai_list_readings，list_kind = short，done） | 真實推送（短線） | 2026-12-07～2026-12-17，9 列／9 天 | 0 列 | D 08:21 | 寫了不改；input_json 是當時的快照 |
| `ai_failed` AI 名單沒產出（ai_list_readings，failed／rejected） | 真實推送的缺口 | 2026-12-02～2026-12-16，5 列／3 天 | 0 列 | D 08:21 | 這些日子沒有 AI 決策 |
| `ai_scores` AI 名單對答案（ai_list_scores） | 真實推送的成績 | 2026-11-30～2026-12-17，141 列／14 天 | 0 列 | T+N 收盤後的 daily | horizon 到期才寫 |

「公告」與「盤前截止前可得」是規格與 [DATA_SOURCES](../DATA_SOURCES.md#各來源最早可得) 的時點，寫在 `INVENTORY` 裡，不是查詢量出來的。每項的查詢（第一句是每天的列數，第二句是下市、轉板檔數；`turnover`、`chips_*`、`margin` 以 `not indexed` 從頭讀，走索引要隨機讀整張表）：

- `taiex`：`select t.trading_date, count(*) from market_bars t where 1 = 1 and t.instrument_id in (select i.id from instruments i where i.instrument_type = 'index' and i.exchange = 'TWSE' and i.symbol = 'TAIEX') group by 1`；`select i.status, count(*) from instruments i where i.instrument_type = 'index' and i.exchange = 'TWSE' and i.symbol = 'TAIEX' and i.status in ('delisted', 'transferred') and exists (select 1 from market_bars t where t.instrument_id = i.id and 1 = 1) group by i.status`
- `bars_twse`：`select t.trading_date, count(*) from market_bars t where 1 = 1 and t.instrument_id in (select i.id from instruments i where i.instrument_type in ('stock', 'ipo') and i.exchange = 'TWSE') group by 1`；`select i.status, count(*) from instruments i where i.instrument_type in ('stock', 'ipo') and i.exchange = 'TWSE' and i.status in ('delisted', 'transferred') and exists (select 1 from market_bars t where t.instrument_id = i.id and 1 = 1) group by i.status`
- `bars_tpex`：`select t.trading_date, count(*) from market_bars t where 1 = 1 and t.instrument_id in (select i.id from instruments i where i.instrument_type in ('stock', 'ipo') and i.exchange = 'TPEx') group by 1`；`select i.status, count(*) from instruments i where i.instrument_type in ('stock', 'ipo') and i.exchange = 'TPEx' and i.status in ('delisted', 'transferred') and exists (select 1 from market_bars t where t.instrument_id = i.id and 1 = 1) group by i.status`
- `turnover`：`select t.trading_date, count(*) from market_bars t not indexed where t.turnover_status = 'available' and t.instrument_id in (select i.id from instruments i where i.instrument_type in ('stock', 'ipo')) group by 1`；`select i.status, count(*) from instruments i where i.instrument_type in ('stock', 'ipo') and i.status in ('delisted', 'transferred') and exists (select 1 from market_bars t where t.instrument_id = i.id and t.turnover_status = 'available') group by i.status`
- `corporate_actions`：`select t.action_date, count(*) from corporate_actions t where 1 = 1 and t.instrument_id in (select i.id from instruments i where i.instrument_type in ('stock', 'ipo')) group by 1`；`select i.status, count(*) from instruments i where i.instrument_type in ('stock', 'ipo') and i.status in ('delisted', 'transferred') and exists (select 1 from corporate_actions t where t.instrument_id = i.id and 1 = 1) group by i.status`
- `trading_halts`：`select t.halt_start, count(*) from trading_halts t where t.reason in ('capital_reduction', 'par_value_change') and t.instrument_id in (select i.id from instruments i where i.instrument_type in ('stock', 'ipo')) group by 1`；`select i.status, count(*) from instruments i where i.instrument_type in ('stock', 'ipo') and i.status in ('delisted', 'transferred') and exists (select 1 from trading_halts t where t.instrument_id = i.id and t.reason in ('capital_reduction', 'par_value_change')) group by i.status`
- `chips_twse`：`select t.trading_date, count(*) from chip_snapshots t not indexed where t.foreign_buy is not null and t.instrument_id in (select i.id from instruments i where i.exchange = 'TWSE' and i.instrument_type in ('stock', 'ipo')) group by 1`；`select i.status, count(*) from instruments i where i.exchange = 'TWSE' and i.instrument_type in ('stock', 'ipo') and i.status in ('delisted', 'transferred') and exists (select 1 from chip_snapshots t where t.instrument_id = i.id and t.foreign_buy is not null) group by i.status`
- `chips_tpex`：`select t.trading_date, count(*) from chip_snapshots t not indexed where t.foreign_buy is not null and t.instrument_id in (select i.id from instruments i where i.exchange = 'TPEx' and i.instrument_type in ('stock', 'ipo')) group by 1`；`select i.status, count(*) from instruments i where i.exchange = 'TPEx' and i.instrument_type in ('stock', 'ipo') and i.status in ('delisted', 'transferred') and exists (select 1 from chip_snapshots t where t.instrument_id = i.id and t.foreign_buy is not null) group by i.status`
- `margin`：`select t.trading_date, count(*) from chip_snapshots t not indexed where t.margin_balance is not null and t.instrument_id in (select i.id from instruments i where i.instrument_type in ('stock', 'ipo')) group by 1`；`select i.status, count(*) from instruments i where i.instrument_type in ('stock', 'ipo') and i.status in ('delisted', 'transferred') and exists (select 1 from chip_snapshots t where t.instrument_id = i.id and t.margin_balance is not null) group by i.status`
- `theme_members`：`select t.valid_from, count(*) from group_memberships t where t.role = 'member' and t.group_id in (select g.id from theme_groups g where g.group_type = 'theme') and t.instrument_id in (select i.id from instruments i where i.instrument_type in ('stock', 'ipo')) group by 1`；`select i.status, count(*) from instruments i where i.instrument_type in ('stock', 'ipo') and i.status in ('delisted', 'transferred') and exists (select 1 from group_memberships t where t.instrument_id = i.id and t.role = 'member' and t.group_id in (select g.id from theme_groups g where g.group_type = 'theme')) group by i.status`
- `theme_heat`：`select t.trading_date, count(*) from theme_heat_runs t where t.status = 'computed' group by 1`
- `theme_cluster`：`select t.trading_date, count(*) from theme_cluster_runs t where 1 = 1 group by 1`
- `rule_list`：`select t.trading_date, count(*) from candidate_runs t where 1 = 1 group by 1`
- `strategy_lists`：`select t.trading_date, count(*) from strategy_list_runs t where 1 = 1 group by 1`
- `mainstream`：`select t.trading_date, count(*) from mainstream_runs t where 1 = 1 group by 1`
- `news_media`：`select substr(datetime(t.published_at, '+8 hours'), 1, 10), count(*) from news_items t where t.source_kind = 'media' and t.published_at is not null group by 1`
- `news_ai`：`select substr(datetime(t.llm_run_at, '+8 hours'), 1, 10), count(*) from news_llm_results t where t.llm_status = 'done' group by 1`
- `mops_events`：`select t.event_date, count(*) from events t where t.event_type = 'material_information' and t.instrument_id in (select i.id from instruments i where i.instrument_type in ('stock', 'ipo')) group by 1`；`select i.status, count(*) from instruments i where i.instrument_type in ('stock', 'ipo') and i.status in ('delisted', 'transferred') and exists (select 1 from events t where t.instrument_id = i.id and t.event_type = 'material_information') group by i.status`
- `revenues`：`select t.announcement_date, count(*) from monthly_revenues t where t.yoy is not null and t.instrument_id in (select i.id from instruments i where i.instrument_type in ('stock', 'ipo')) group by 1`；`select i.status, count(*) from instruments i where i.instrument_type in ('stock', 'ipo') and i.status in ('delisted', 'transferred') and exists (select 1 from monthly_revenues t where t.instrument_id = i.id and t.yoy is not null) group by i.status`
- `fundamentals`：`select t.announcement_date, count(*) from fundamental_snapshots t where t.fiscal_period in ('Q1', 'Q2', 'Q3', 'Q4') and t.instrument_id in (select i.id from instruments i where i.instrument_type in ('stock', 'ipo')) group by 1`；`select i.status, count(*) from instruments i where i.instrument_type in ('stock', 'ipo') and i.status in ('delisted', 'transferred') and exists (select 1 from fundamental_snapshots t where t.instrument_id = i.id and t.fiscal_period in ('Q1', 'Q2', 'Q3', 'Q4')) group by i.status`
- `watchlist`：`select substr(t.created_at, 1, 10), count(*) from instruments t where t.is_watchlisted = 1 group by 1`
- `holdings`：`select substr(t.updated_at, 1, 10), count(*) from portfolio_positions t where t.shares > 0 group by 1`
- `us_indices`：`select t.trading_date, count(*) from market_bars t where 1 = 1 and t.instrument_id in (select i.id from instruments i where i.instrument_type = 'index' and i.exchange = 'US') group by 1`；`select i.status, count(*) from instruments i where i.instrument_type = 'index' and i.exchange = 'US' and i.status in ('delisted', 'transferred') and exists (select 1 from market_bars t where t.instrument_id = i.id and 1 = 1) group by i.status`
- `tx_day`：`select t.trading_date, count(*) from market_bars t where 1 = 1 and t.instrument_id in (select i.id from instruments i where i.instrument_type = 'futures') group by 1`；`select i.status, count(*) from instruments i where i.instrument_type = 'futures' and i.status in ('delisted', 'transferred') and exists (select 1 from market_bars t where t.instrument_id = i.id and 1 = 1) group by i.status`
- `tx_night`：`select t.trading_date, count(*) from futures_night_bars t where 1 = 1 group by 1`
- `candidate_pool`：`select t.trading_date, count(*) from candidate_pool_runs t where t.version like 'candidate_pool_%' and t.phase = 'evening' group by 1`
- `short_pool`：`select t.trading_date, count(*) from candidate_pool_runs t where t.version like 'short_pool_%' and t.phase = 'evening' group by 1`
- `premarket_ai`：`select t.session_date, count(*) from premarket_ai_readings t where t.status = 'done' group by 1`
- `ai_hold`：`select t.session_date, count(*) from ai_list_readings t where t.role = 'champion' and t.list_kind = 'hold' and t.status = 'done' group by 1`
- `ai_short`：`select t.session_date, count(*) from ai_list_readings t where t.role = 'champion' and t.list_kind = 'short' and t.status = 'done' group by 1`
- `ai_failed`：`select t.session_date, count(*) from ai_list_readings t where t.role = 'champion' and t.status in ('failed', 'rejected') group by 1`
- `ai_scores`：`select t.session_date, count(*) from ai_list_scores t where t.role = 'champion' group by 1`

### 可重建的範圍

| 名單 | 來源 | 可重建的名單日 T | 依據 |
| --- | --- | --- | --- |
| 短線池（`historical_sim`） | `volume_up`、`breakout20`、`chips_top20` | 研究 DB 2014-12-05～2026-11-12（另用 FinMind 的上櫃法人可到 2012-05-08，候選池 2013-02-18，只有[早年段](#早年段)這樣讀）；正式 DB 副本 2025-09-24～2026-12-16 | 上櫃三大法人 2014-12-01 起，5 天都要有外資值；正式 DB 個股日線 2024-09-30 起，要 241 個交易日的回看（2025-09-24 是第 241 個） |
| 候選池（`historical_sim`） | `mops_event`、`revenue`、`chips`、`volume`、`near_high_240`、`limit`、`gap` | 同上 | 同上；月營收 2013-02 起；重大訊息 2004 起（正式 DB 只有 2026-08-02 起，副本上 `mops_event` 在這天以前是 0 檔） |
| 兩個池的其餘來源 | 題材熱度、題材上升、規則名單、H2、X4、分群、新聞、早上那輪、自選、持股 | 不重建 | 只有上線後的 run（正式 DB：熱度與分群 2026-11-24 起、規則名單 2026-10-19 起、H2／X4 2026-08-25 起、新聞 2026-07-15 起） |
| 實際存下的池 | `candidate_pool_v1`／`v2`、`short_pool_v1` | 候選池 2026-11-27～、短線池 2026-12-04～ | `candidate_pool_runs`；寫了不改 |
| AI 名單（`live_push`） | 照[三種來源](#三種來源)的規則 | 正式 DB 副本（到 2026-12-17）：持有版名單日 2026-11-27～12-16 的 14 天裡 11 天、短線 2026-12-04～12-16 的 9 天裡 7 天；其餘 5 個名單日（持有 12-01、12-14、12-15，短線 12-14、12-15）排程那次 `failed`／`rejected`，`done` 是推送後的補跑 | 只有 08:45 前完成、存了快照的日子；成績 `ai_list_scores` 2026-11-30 起 |

- 基線只輸出[分段](#分段)的探索段、已用段與保留段，驗證段（2020-01-02～2024-09-27）不跑。
- 研究 DB 的最後一天是 2026-11-13，之後的日子只在正式 DB；正式 DB 的個股日線只有 2024-09-30 起，所以 2014-12～2025-09 只能在研究 DB 跑。兩份都有的 2025-09-24～2026-11-12 可以互相核對（研究 DB 由正式 DB 的副本開始；重大訊息只有研究 DB 補齊，這段 `mops_event` 兩邊會不同）。
- **下市、轉板**：研究 DB 的日線含之後下市的 292 檔、轉板 106 檔（[下市與轉板的標的](../ops/RESEARCH_DB.md#下市與轉板的標的)）；重大訊息已補下市、轉板股（#1277）；月營收補不到不再公開發行的下市股（[補完後的缺口](../ops/RESEARCH_DB.md#補完後的缺口786)），`revenue` 來源因此略偏向存活的公司。
- **缺口**：兩份 DB 的 TAIEX、個股日線、三大法人、融資融券在各自的區間內每個交易日都有列（上表「缺 0 個交易日」）。研究工具不讀的日線見[日線排除清單](../ops/RESEARCH_DB.md#研究工具的日線排除清單)。

## 純量化基線

`python tools/research/backtest_baseline.py --db <研究 DB 或副本> --out <目錄> [--first YYYY-MM-DD] [--last YYYY-MM-DD] [--include-validation] [--min-free-gb <GiB>]`。只讀（`mode=ro`＋`query_only`），拒絕的情況同[出場規則研究](evidence.md#出場規則研究)（正式 DB、台北 21:30～23:30、可用記憶體不足）。`--min-free-gb` 預設是 4,928,307 kB（約 4.7 GiB），即 [macOS 的起跑門檻](../ops/platform/macos.md)，不要調低。來源標示一律 `historical_sim`。只列出、不判定：它是之後比較的起點，不是新策略假設，不計入[多重比較](evidence.md#多重比較)的累計數，也不得用來挑驗證段要測的假設。

### 分段

照 [evidence.md 的分段](evidence.md#分段)切開（`backtest_baseline.SEGMENTS`），每段各自重建、各自算淨值、滾動窗與分行情，不跨段（[#1604 決定 7817584670](https://github.com/YiCheng0608/stock-lab/issues/1604#issuecomment-7817584670)）：

| 段 | 名單日 | 預設 |
| --- | --- | --- |
| 探索段 `explore` | 2014-12-05～2019-12-31 | 跑 |
| 驗證段 `validation` | 2020-01-02～2024-09-27 | **不跑、不輸出**：留給第二批探索通過的假設只跑一次 |
| 已用段 `used` | 2024-09-30～2026-11-13 | 跑 |
| 保留段 `reserve` | 2026-11-14 以後（只有正式 DB 副本有） | 跑 |

- 每個 K 只收第 K 根落在段內的名單日：最後一筆在段的最後一天前賣完，淨值不讀到下一段。帶 `--last` 時，淨值到最後一個名單日的第 K 根為止。
- `--include-validation` 才跑驗證段，只在第二批的驗證步驟用；`summary.md` 與 `tables.json`（`include_validation`）會寫明。
- 特徵的回看（240 個交易日）與行情的 MA60 會讀到前一段的日線，只當輸入，不算報酬。

### AC-4 的跑法（研究 DB）

統籌在 #1604 留 `決定：` 放行後才跑。起跑前先在容器量可用記憶體（`docker run --rm --network none alpine grep MemAvailable /proc/meminfo`），不到 4,928,307 kB 不跑（[macOS](../ops/platform/macos.md)）；不和其他 `research-*` 容器同時跑，避開台北 21:30～23:30。在 worktree 根目錄執行：

```bash
mkdir -p /Users/yichengchen/t1604/ac4
docker run --rm --network none --memory 4g --memory-swap 4g --oom-score-adj 1000 \
  --name research-1604-baseline \
  -v stock-lab-research:/research:ro -v "$PWD":/app:ro -v /Users/yichengchen/t1604/ac4:/out \
  stock-lab-backend:v1.2.119 python -B tools/research/backtest_baseline.py \
  --db /research/stock.db --out /out
```

- 跑探索段（2014-12-05～2019-12-31，約 1,240 個名單日）與已用段（2024-09-30～2026-11-12，約 530 個），驗證段不跑。
- **預估**：
  - `load_market` 從 2013-10-31 讀到 2026-11-13，約 780 萬根日線。照其他研究工具在這台主機的實測（[第十一輪](evidence.md#第十一輪l1l4)的 `--coverage-only`：panel 499 萬根 386 秒、峰值 1.57 GB）依日線數換算，載入約 10 分鐘、約 2.5 GB。
  - 重建每天約 0.4～1.5 秒（正式 DB 副本 297 天 126 秒；研究 DB 的重大訊息、月營收表較大），1,770 天約 12～45 分鐘。
  - 模擬約 3～5 分鐘。
  - 合計約 25～60 分鐘，峰值約 2.5～3.3 GB。
  - 實際的耗時、峰值與資料版本寫在 `summary.md` 末行與 `tables.json` 的 `timings`、`peak_memory_gb`、`copy`。

### 每天重建的名單

每個名單日 T（TAIEX 交易日，預設從 2014-12-05 起，到副本最後一個交易日的前一天），用 T 晚上已知的資料重建兩個池的晚上那輪：

- **規則是產品的**：特徵（`candidate_pool.stock_features`）、來源函式（短線池的 `volume_up_hits`、`breakout_hits`，候選池的 `chips_hits`、`price_hits`、`mops_hits`、`revenue_hits`）、層級、順序、上限與同題材上限（`select_entries`，候選池帶 v2 的保留名額）、設定值（`ShortPoolConfig`、`PoolConfig` 的預設）都直接呼叫，不另寫一套。
- **輸入換成歷史**：日線與籌碼讀 `portfolio_research.load_market(capital_reduction=True)` 的 panel（研究工具的還原與[日線排除清單](../ops/RESEARCH_DB.md#研究工具的日線排除清單)）；重大訊息、月營收與題材成員以唯讀連線照 T 查。
- **不看現在的狀態**：產品的流動母體只收現在 `status = 'active'` 的股票，重建改收 T 那天有交易的 `stock`／`ipo`（`backtest_baseline.liquid_of`），之後才下市、轉板的股票在它還交易的日子照樣能進池。
- **保留的來源**：短線池 `volume_up`、`breakout20`、`chips_top20`；候選池 `mops_event`、`revenue`、`chips`、`volume`、`near_high_240`、`limit`、`gap`。其餘來源沒有歷史，重建時是 0 檔：

| 來源 | 為什麼不重建 |
| --- | --- |
| `watchlist`、`holding` | 只有現在的自選與持股，沒有歷史 |
| `rule_signal` | 背景規則名單只有上線後的 run；歷史要另跑研究回測 |
| `hot_theme`、`theme_rising` | 題材熱度要當時的新聞，上線前沒有 |
| `h2`、`x4` | 名單只有上線後的 run |
| `cluster` | 量價共振分群只有上線後的 run |
| `news` | 媒體新聞與 AI 判讀只有上線後收的 |
| `morning_news` | 早上那輪的新聞窗口過了就補不回 |

所以重建的兩個池都只有層級 5（市場訊號），名次照產品的層級 5 規則：來源多的先，再比 5 日報酬絕對值。

### 進出場、成本與下市

沿用 [#682 組合層級回測](evidence.md#組合層級回測)的引擎（`portfolio_research.simulate`），不另寫：

- 每天買池的前 5 名（AI 名單一天最多 5 檔）與同池全部入選股（同池，等權），T+1 開盤買、第 K 根收盤賣；短線池 K ∈ {1, 3, 5}（主看 5），候選池 K ∈ {5, 10, 20}（主看 20）。
- **重疊持有**：資金分 K 份子帳戶輪流進場；超額與 t 用組合的每日報酬算，不把重疊的部位當成獨立樣本。
- **成本**：買進開盤價 +5 bps、手續費 0.1425%；賣出 −5 bps、手續費 0.1425% 與證交稅 0.3%。手續費與稅來回 58.5 bps，加上兩邊的滑價共 68.5 bps。
- **漲跌停**：買進那根一字鎖漲停不買；賣出那根一字鎖跌停、停牌或沒有日線就順延到下一根的開盤（漲跌幅依日期，2015-06-01 起 ±10%）。
- **下市、轉板**：日線結束在副本最後一天之前的 `delisted`／`transferred` 股票，持有中的部位之後每天以最後收盤計價，到原本的第 K 根以最後收盤賣出（照扣賣出成本）；名單日已經是最後一根之後的不買（`gone_before_buy`）。
- **公司行動**：還原價（除權息、減資與面額變更停止買賣，`capital_reduction=True`），除權息算進報酬。

### 輸出與指標

`summary.md`、`tables.json`、`rolling.csv`、`equity.csv`、`picks.csv`、`sources.csv`；每一列帶 `source_kind`，`rolling.csv`、`equity.csv`、`picks.csv` 另帶段（`segment`）。

本節是 #1604 自己的輸出；之後的比較與 [#1695](https://github.com/YiCheng0608/stock-lab/issues/1695) 的[持有期網格](#持有期網格)照 [perf_panel 指標](perf_panel.md#指標)（例如重疊持有只算第一筆，本節的每筆統計沒有去掉）。

- **比較對象**：前 5 名對同池全部（排序本身的貢獻）與對加權指數（價格指數、不含股利、不扣成本）；同池全部對加權指數。
- **滾動窗**：60、120 個交易日，每 20 個交易日一個窗終點（最後一天也是）；每個窗列報酬、對同池與對加權指數的超額（窗內複利報酬相減）與每日超額的 t、筆數、勝率、淨期望、尾損與最大回撤。`summary.md` 列各窗超額 > 0 的比例、中位數與最小值。窗互相重疊（60 日窗每天最多落在 3 個窗、120 日窗最多 6 個），這個比例不是獨立樣本，不能當成勝率的檢定。
- **每筆**：勝率是扣全部成本後報酬 > 0 的比例；淨期望是扣全部成本的每筆報酬平均；尾損是每筆報酬的 5% 分位（另列最差 5% 的平均與最差一筆）。依買進那天歸窗與行情；期末還沒賣的不算。
- **行情分段**：每個交易日的加權指數，多頭＝收盤 > MA60 且 MA20 > MA60，空頭＝收盤 < MA60 且 MA20 < MA60，其餘盤整（不到 60 根是資料不足）。每日報酬歸前一個交易日（買進前已知）的行情，每筆歸它名單日的行情。
- **限制**：
  - 法人買賣超是 23:00 重抓之後的值（產品的晚上那輪讀 21:30 的值）。
  - 月營收的公布日是法定期限（比實際晚，保守）。
  - 重大訊息讀 T 的全部事件（T 晚上 daily 之後才公告的也算，但都在 T+1 開盤前）。
  - 同題材上限只在題材表版本日（初版 2026-10-17，`THEME_TABLE_DATE`）起作用；之前的名單日不套，因為初版成員的 `valid_from` 2026-01-01 是回溯的（[INDUSTRY_CLASSIFICATION](../INDUSTRY_CLASSIFICATION.md)）。
  - 2014-12-05～2015-05-29 漲跌幅是 ±7%，候選池的 `limit`（1 日漲幅 ≥ 9.5%）這段不可能命中。
  - `dormant`（休眠）的股票不算下市：日線提早結束的話，部位一直持有到期末，不以最後收盤賣出。
  - 價格在副本最後一天的基準上，比率類的特徵與產品在 T 的基準上相同。

## 持有期網格

**只列不判，不計入多重比較累計，不得用來挑參數。** 短線池與候選池都持有 1、2、3、5、7、10、15、20 個交易日，同成本、同引擎，選股與進出場分開列（[#1697](https://github.com/YiCheng0608/stock-lab/issues/1697)，[#1695](https://github.com/YiCheng0608/stock-lab/issues/1695) 期 1；做法照 [決定 7889606875](https://github.com/YiCheng0608/stock-lab/issues/1697#issuecomment-7889606875)）。它只用來讓期 2 選要登記的持有期；不登記假設、不算 Bonferroni、不跑驗證段（#1695 修正 1、2）。

### 跑法

```bash
python tools/research/hold_grid.py --db <研究 DB> --out <目錄> [--first YYYY-MM-DD] [--last YYYY-MM-DD] [--min-free-gb <GiB>]
```

- 只讀，拒絕的情況同[純量化基線](#純量化基線)（正式 DB、台北 21:30～23:30、可用記憶體不足，`--min-free-gb` 預設同 `backtest_baseline`）。一次一個 `research-*` 容器、`--memory 4g --memory-swap 4g --oom-score-adj 1000`，起跑前量 MemAvailable（同 [AC-4 的跑法](#ac-4-的跑法研究-db)）。
- K 寫死在 `hold_grid.GRID`，命令列不能改；沒有 `--include-validation`：驗證段的名單日不重建、不輸出。
- 重建、分段、進出場、成本與下市都 import [純量化基線](#純量化基線)（`backtest_baseline.rebuild_range`、`baseline(holds=…)`），不另寫：每個 K 只收第 K 根落在段內的名單日，探索段與已用段各自算，滾動窗不跨段。
- 輸出：
  - `summary.md`：第一行是上面那句標示；命令、`tool_commit`、`definitions_sha256`、研究 DB 的最新交易日與 alembic、成本、耗時與峰值記憶體；每段每池一張選股表、一張進出場與每筆表、一張滾動與分行情表（前 5 名）。
  - `tables.json`：全部數字，`segments → pools → K → {top5, pool}`。
  - `grid.csv`：一列一個段 × 池 × K × 前 5 名／同池全部。
  - `rolling.csv`：欄同基線的 `rolling.csv`，`hold` 是 8 個 K。
  - 不寫逐筆交易與名單：名單就是基線的重建規則，逐筆太大。
- `definitions_sha256` 涵蓋 `GRID`、`TOP`、分段、成本常數、新指標的寫法，以及 import 的函式與本工具函式的原始碼 sha256（同 `same_pool_compare.definitions` 的做法），由 `backend/tests/test_hold_grid.py` 釘住；改了就換 `VERSION`。

### 口徑

- **選股**（每個池 × 每個 K）：前 5 名對同池全部（排序本身的貢獻）、同池全部對加權指數（池本身的貢獻），另列前 5 名對加權指數；都是組合每日報酬差的日均、t 與窗內複利超額（`backtest_baseline.excess_block`）。
- **進出場**：T+1 開盤買、第 K 根收盤賣；列應買、買進、成交率、沒買到的原因（一字鎖漲停 `limit_up`、停牌或沒有日線 `not_tradable`、名單日已過最後一根 `gone_before_buy`）、順延賣出與重複持有。持有期本身就是網格的軸。不加停損、目標、移動停利等變形：在網格裡擺參數又不判，違反 #1695 修正 1；要做就是期 2 登記的假設。
- **已定義、直接 import 的指標**照 [perf_panel 指標](perf_panel.md#指標)：樣本（名單日、成熟名單日、成熟檔數、獨立樣本＝成熟名單日 ÷ K，`perf_panel.maturity`）、勝率、淨期望、尾損、超額、組合報酬與最大回撤、絕對報酬日均；60／120 日滾動與分行情照[輸出與指標](#輸出與指標)。
- **重疊持有**：前 5 名的每筆統計（勝率、淨期望、盈虧比、尾損，含滾動窗與分行情裡的）只算同一檔的第一筆（`perf_panel.duplicate_flags`，依標的分組呼叫，結果相同）；組合每日報酬、超額與回撤照實際。同池全部不剔除，同 `perf_panel` 的 `pool` 欄。
- **新的指標**（只在本節定義）：
  - **成交率**＝買進筆數 ÷ 應買筆數；應買＝買進＋鎖漲停＋不能買＋`gone_before_buy`。前 5 名的 `gone_before_buy` 只算引擎會看到的：已下市的名字先被拿掉、後面的遞補，所以排在第 5 個可買名字之前的才算應買（`hold_grid.due_names`）；同池全部全算，等於基線的計數。
  - **盈虧比**（平均賺賠比）＝獲利筆（扣成本報酬 > 0）的平均 ÷ 虧損筆（< 0）平均的絕對值；報酬剛好 0 的兩邊都不算；一邊沒有就寫「無」，不給無限大。
  - **每日成本門檻**＝引擎的來回成本（`same_pool_compare.round_trip_bps`，68.5 bps）÷ K：持有 1 日 68.5 bps、2 日 34.3、3 日 22.8、5 日 13.7、7 日 9.8、10 日 6.9、15 日 4.6、20 日 3.4（#1695 修正 3）。只當對照，不當判定線。

### 結果

**只列不判，不計入多重比較累計，不得用來挑參數。** 研究 DB 實跑一次（[#1697 決定 7890226607](https://github.com/YiCheng0608/stock-lab/issues/1697#issuecomment-7890226607) 放行，2026-12-21 00:24～00:51）：

- 命令：`python tools/research/hold_grid.py --db /research/stock.db --out /out`（容器 `research-1697-grid`、image `stock-lab-backend:v1.2.135`、研究 volume 唯讀、`--memory 4g`）。
- `tool_commit` `88355a6d54c612c79a6111f7bdbcb312299707d6`；`definitions_sha256` `3e41f7f809034a51787efd92d4841608fef89d78df718b3695ffc795a166fc30`。
- 研究 DB 最新交易日 2026-11-13，alembic `0079_commodity_prices`；探索段名單日 2014-12-05～2019-12-30（1,242 天），已用段 2024-09-30～2026-11-12（513 天），驗證段沒有跑。
- 耗時 1,633.5 秒（`load_market` 211.1、`rebuild` 970.9、`simulate` 451.0），峰值記憶體 1.36 GB。
- 全部輸出：[summary.md](https://github.com/YiCheng0608/stock-lab/blob/pr-assets/1697/run-2026-12-21/summary.md)、[tables.json](https://github.com/YiCheng0608/stock-lab/blob/pr-assets/1697/run-2026-12-21/tables.json)、[grid.csv](https://github.com/YiCheng0608/stock-lab/blob/pr-assets/1697/run-2026-12-21/grid.csv)、[rolling.csv](https://github.com/YiCheng0608/stock-lab/blob/pr-assets/1697/run-2026-12-21/rolling.csv)、[run.log](https://github.com/YiCheng0608/stock-lab/blob/pr-assets/1697/run-2026-12-21/run.log)。
- 核對：短線池 K＝5、候選池 K＝20 的前 5 名報酬、超額與 t 和 [#1604 的實跑](https://github.com/YiCheng0608/stock-lab/issues/1604#issuecomment-7830277278)相同（同一套重建與引擎）；勝率、淨期望不同，因為本節只算同一檔的第一筆。

下表是前 5 名（每筆統計只算第一筆）；t 是組合每日報酬差的 t。同池全部的每筆統計、窗內複利超額、滾動窗與分行情見 `summary.md`。

**探索段・短線池**

| K | 獨立樣本 | 前 5 名對同池 t | 同池對加權指數 t | 前 5 名對加權指數 t | 前 5 名絕對報酬日均 | 勝率 | 淨期望 | 盈虧比 | 尾損 p05 | 成交率 | 前 5 名最大回撤 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 1242 | -2.37 | -34.03 | -20.46 | -0.948% | 29.0% | -0.95% | 1.03 | -5.41% | 99.7% | -100.00% |
| 2 | 620 | -0.71 | -20.94 | -11.03 | -0.429% | 33.6% | -0.89% | 1.09 | -6.83% | 99.7% | -99.60% |
| 3 | 413 | 1.07 | -14.33 | -6.59 | -0.223% | 37.2% | -0.68% | 1.16 | -7.97% | 99.7% | -94.82% |
| 5 | 247 | 0.19 | -8.56 | -4.31 | -0.124% | 38.9% | -0.59% | 1.22 | -10.17% | 99.7% | -81.69% |
| 7 | 176 | 0.08 | -5.85 | -3.07 | -0.073% | 40.5% | -0.60% | 1.16 | -11.46% | 99.7% | -66.24% |
| 10 | 123 | 0.34 | -3.62 | -1.80 | -0.029% | 43.1% | -0.37% | 1.17 | -13.47% | 99.7% | -42.90% |
| 15 | 81 | 0.81 | -2.09 | -0.77 | 0.004% | 45.0% | 0.02% | 1.23 | -15.24% | 99.7% | -34.24% |
| 20 | 61 | 0.49 | -1.71 | -0.74 | 0.005% | 44.9% | -0.01% | 1.23 | -17.28% | 99.7% | -32.89% |

**探索段・候選池**

| K | 獨立樣本 | 前 5 名對同池 t | 同池對加權指數 t | 前 5 名對加權指數 t | 前 5 名絕對報酬日均 | 勝率 | 淨期望 | 盈虧比 | 尾損 p05 | 成交率 | 前 5 名最大回撤 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 1242 | 0.36 | -29.45 | -16.39 | -0.941% | 34.1% | -0.93% | 0.98 | -6.71% | 98.5% | -100.00% |
| 2 | 620 | 1.50 | -17.07 | -8.40 | -0.385% | 38.7% | -0.76% | 1.07 | -8.53% | 98.5% | -99.38% |
| 3 | 413 | 1.02 | -11.22 | -5.78 | -0.229% | 40.8% | -0.63% | 1.10 | -10.28% | 98.5% | -95.84% |
| 5 | 247 | 1.23 | -6.56 | -3.13 | -0.100% | 41.3% | -0.51% | 1.20 | -12.36% | 98.5% | -79.93% |
| 7 | 176 | 1.92 | -4.12 | -1.42 | -0.028% | 42.3% | -0.37% | 1.22 | -13.47% | 98.5% | -57.15% |
| 10 | 123 | 3.07 | -2.07 | 0.32 | 0.036% | 43.7% | 0.01% | 1.29 | -15.56% | 98.5% | -38.07% |
| 15 | 81 | 3.21 | -0.75 | 1.09 | 0.060% | 46.2% | 0.50% | 1.30 | -17.92% | 98.5% | -35.39% |
| 20 | 61 | 2.05 | -0.77 | 0.46 | 0.039% | 45.2% | 0.32% | 1.29 | -19.92% | 98.5% | -34.38% |

**已用段・短線池**

| K | 獨立樣本 | 前 5 名對同池 t | 同池對加權指數 t | 前 5 名對加權指數 t | 前 5 名絕對報酬日均 | 勝率 | 淨期望 | 盈虧比 | 尾損 p05 | 成交率 | 前 5 名最大回撤 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 513 | -2.32 | -14.09 | -11.33 | -1.167% | 35.1% | -1.17% | 0.87 | -8.01% | 99.4% | -99.79% |
| 2 | 256 | -0.67 | -9.44 | -6.95 | -0.480% | 37.7% | -0.95% | 1.08 | -10.18% | 99.4% | -92.89% |
| 3 | 170 | 0.38 | -7.16 | -4.76 | -0.242% | 39.3% | -0.82% | 1.14 | -11.82% | 99.4% | -76.46% |
| 5 | 101 | 1.86 | -4.76 | -2.31 | -0.024% | 40.8% | -0.44% | 1.28 | -14.06% | 99.4% | -43.72% |
| 7 | 72 | 2.17 | -3.39 | -1.33 | 0.055% | 42.9% | 0.11% | 1.37 | -15.53% | 99.4% | -30.68% |
| 10 | 50 | 2.01 | -2.59 | -0.96 | 0.083% | 43.2% | 0.72% | 1.53 | -17.74% | 99.4% | -27.72% |
| 15 | 33 | 0.75 | -1.69 | -1.01 | 0.084% | 46.4% | 1.35% | 1.46 | -20.20% | 99.4% | -28.39% |
| 20 | 24 | 0.75 | -1.44 | -0.86 | 0.096% | 45.8% | 1.60% | 1.51 | -23.81% | 99.4% | -30.06% |

**已用段・候選池**

| K | 獨立樣本 | 前 5 名對同池 t | 同池對加權指數 t | 前 5 名對加權指數 t | 前 5 名絕對報酬日均 | 勝率 | 淨期望 | 盈虧比 | 尾損 p05 | 成交率 | 前 5 名最大回撤 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 513 | -0.77 | -13.38 | -9.19 | -1.116% | 39.1% | -1.14% | 0.86 | -9.49% | 97.4% | -99.75% |
| 2 | 256 | 0.38 | -8.94 | -5.39 | -0.436% | 42.2% | -0.78% | 1.04 | -12.25% | 97.4% | -92.01% |
| 3 | 170 | 0.76 | -6.78 | -3.90 | -0.231% | 41.9% | -0.69% | 1.13 | -14.01% | 97.4% | -78.74% |
| 5 | 101 | 1.53 | -4.55 | -2.18 | -0.041% | 42.4% | -0.31% | 1.27 | -15.69% | 97.4% | -52.75% |
| 7 | 72 | 1.91 | -3.31 | -1.26 | 0.044% | 43.0% | -0.06% | 1.31 | -18.73% | 97.4% | -42.92% |
| 10 | 50 | 3.02 | -2.29 | -0.13 | 0.135% | 44.4% | 1.14% | 1.51 | -20.45% | 97.4% | -40.31% |
| 15 | 33 | 2.01 | -1.70 | -0.42 | 0.116% | 45.0% | 1.61% | 1.53 | -23.81% | 97.4% | -42.93% |
| 20 | 24 | 1.36 | -1.37 | -0.49 | 0.111% | 43.5% | 1.72% | 1.61 | -26.02% | 97.3% | -42.96% |

### 限制

- 重建池的限制全部沿用[輸出與指標](#輸出與指標)的「限制」（沒有歷史的來源是 0 檔、法人是重抓後的值、月營收用法定期限、同題材上限只在題材表版本日起作用）。
- **存活偏誤**：研究 DB 含之後下市、轉板的股票，但月營收補不到下市股，`revenue` 來源略偏存活公司。
- **短持有期的成本門檻**：持有 1～3 日每天要先贏 22.8～68.5 bps 才打平，報酬幾乎都被成本吃掉；短 K 的負數多半是成本，不是選股。
- **樣本**：K 越長獨立樣本越少（探索段約 1,240 個名單日，K＝20 只剩約 60 個不重疊的持有期）；滾動窗互相重疊、分行情是同一段裡的描述，都不是另一次樣本外。
- 組合淨值掉到接近 −100% 時（短 K），窗內複利超額只剩兩條都接近歸零的差，看不出大小；這時看每日報酬差的 t 與絕對報酬日均。
- 同一份名單乘 8 個 K、2 個池、2 段，表上一定有好看的格子；照 #1695 修正 1，這些格子不能直接拿來判定或挑參數，要判定的組合在期 2 事先登記。

## 持有期配對比較

**只列不判，探索段與已用段都看過，不能當成樣本外證據。** 同一個池的前 5 名持有 5、10、20 個交易日，在同一段期間、同成本下和現行基準（短線池 5 日、候選池 20 日）逐窗相比（[#1832](https://github.com/YiCheng0608/stock-lab/issues/1832)；定義在算之前核准：[決定 7999550774](https://github.com/YiCheng0608/stock-lab/issues/1832#issuecomment-7999550774)）。只讀[持有期網格](#持有期網格)存下的輸出，沒有重跑回測。不登記假設、不計入累計、不改正式名單與 [#1695](https://github.com/YiCheng0608/stock-lab/issues/1695) 的決策條件。

### 跑法

```bash
python tools/research/hold_paired.py --evidence <evidence/1697> --out <目錄> [--document docs/spec/backtest_data.md]
```

- 只用標準函式庫，不讀 DB。先核對 `SHA256SUMS`，不符就停；輸入裡有驗證段也停。`--document` 拿 `grid.csv` 對照上面「結果」的表，不一致以 1 結束。
- 輸出 `summary.md`、`paired.json`，不含時間，重跑逐位元相同。
- 這次的輸入：`tool_commit` `88355a6d54c612c79a6111f7bdbcb312299707d6`，資料到 2026-11-13；`grid.csv` sha256 `7e72ba85a81cced9a1efb2fb7532d2ee2481f15d5e0abf85201ddaf4f7594cf0`、`rolling.csv` sha256 `01149e56a8b55ac554304942bfafbf84ccc2559ec26831f559b282a20cf56018`。

### 口徑

- **配對差**＝同池、同段、起訖日相同的窗，該 K 的窗內複利超額 − 基準 K 的窗內複利超額，單位百分點。「贏」是配對差 > 0。
- **對加權指數**：兩邊減的是同一個指數報酬，所以差值就是兩個持有期的淨報酬差，回答「哪個持有期比現行基準好」。
- **對同池**：減的是同池全部「也持有 K 日」的報酬，基準跟著 K 變，所以只回答排序的貢獻差多少，不回答哪個持有期賺得多。
- **不重疊的窗**：60 日窗每 3 個終點取 1 個，120 日窗每 6 個取 1 個，主起點是段內第一個窗；其他起點（含主起點）只列範圍。段尾那個窗不在 20 日步距上，和前一個取到的窗重疊就排除。
- 主起點不到 10 個窗標「樣本不足」，數字照列。

### 重點

- **短線池（基準 5 日）**：探索段對加權指數，10 日與 20 日都比 5 日好（60 日窗中位數 +6.16、+8.15 個百分點，贏 18/20、19/20；120 日窗都贏 10/10）。已用段方向相同，樣本不足。
- **候選池（基準 20 日）**：探索段對加權指數，5 日比 20 日差（60 日窗中位數 −6.95，贏 5/20；120 日窗 −16.17，贏 0/10）；10 日對 20 日沒有一致的方向（+0.80，贏 12/20；+0.20，贏 5/10），換起點連中位數的正負都會變。已用段 5 日同樣較差，10 日同樣隨起點變號，樣本不足。
- **差距和成本差同一個量級**：來回成本 68.5 bps 攤到 60 個交易日（假設一直滿倉、不計複利），持有 5、10、20 日約 8.2、4.1、2.1 個百分點；光是少換手，10 日就比 5 日少付約 4.1、20 日比 5 日少付約 6.2。這是粗估，不是拆解。
- **排序的貢獻（對同池）差得小**：探索段短線池中位數 +0.48～+0.76；候選池 10−20 是 +2.90、+3.17，5−20 是 −1.03、−0.79，換起點會變號。已用段短線池 20−5 轉為負（−4.98、−1.39），和對加權指數的方向相反，樣本不足。
- **比基準好不等於賺錢**：探索段短線池三個持有期的淨期望都是負的（下表）。

### 每個持有期（整段，前 5 名）

取自 `grid.csv`；勝率、淨期望、最大回撤、成交率和[持有期網格的結果](#結果)是同一份數字。沒買到的原因是最後三欄。

| 段 | 池 | K | 獨立樣本 | 勝率 | 淨期望 | 最大回撤 | 應買 | 買進 | 成交率 | 鎖漲停 | 停牌或無日線 | 買進前已過最後一根 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5（基準） | 247 | 38.9% | -0.59% | -81.69% | 6190 | 6173 | 99.7% | 14 | 3 | 0 |
| 探索段 | 短線池 | 10 | 123 | 43.1% | -0.37% | -42.90% | 6165 | 6148 | 99.7% | 14 | 3 | 0 |
| 探索段 | 短線池 | 20 | 61 | 44.9% | -0.01% | -32.89% | 6115 | 6098 | 99.7% | 14 | 3 | 0 |
| 探索段 | 候選池 | 5 | 247 | 41.3% | -0.51% | -79.93% | 6194 | 6103 | 98.5% | 83 | 4 | 4 |
| 探索段 | 候選池 | 10 | 123 | 43.7% | 0.01% | -38.07% | 6169 | 6078 | 98.5% | 83 | 4 | 4 |
| 探索段 | 候選池 | 20（基準） | 61 | 45.2% | 0.32% | -34.38% | 6119 | 6029 | 98.5% | 82 | 4 | 4 |
| 已用段 | 短線池 | 5（基準） | 101 | 40.8% | -0.44% | -43.72% | 2545 | 2530 | 99.4% | 15 | 0 | 0 |
| 已用段 | 短線池 | 10 | 50 | 43.2% | 0.72% | -27.72% | 2520 | 2505 | 99.4% | 15 | 0 | 0 |
| 已用段 | 短線池 | 20 | 24 | 45.8% | 1.60% | -30.06% | 2470 | 2455 | 99.4% | 15 | 0 | 0 |
| 已用段 | 候選池 | 5 | 101 | 42.4% | -0.31% | -52.75% | 2545 | 2479 | 97.4% | 64 | 2 | 0 |
| 已用段 | 候選池 | 10 | 50 | 44.4% | 1.14% | -40.31% | 2520 | 2454 | 97.4% | 64 | 2 | 0 |
| 已用段 | 候選池 | 20（基準） | 24 | 43.5% | 1.72% | -42.96% | 2470 | 2404 | 97.3% | 64 | 2 | 0 |

### 對加權指數的配對差（兩個持有期的淨報酬差，百分點）

| 段 | 池 | 窗 | K | 不重疊窗 | 中位數 | 最差窗（終點） | 贏的窗 | 拿掉第一個窗的中位數 | 各起點中位數 | 各起點贏的比例 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 60 | 10−5 | 20 | +6.16 | -2.04（2017-08-18） | 18/20 | +5.89 | +5.53～+6.16 | 90%～100% |
| 探索段 | 短線池 | 60 | 20−5 | 20 | +8.15 | -5.44（2017-08-18） | 19/20 | +8.09 | +7.04～+8.15 | 95%～95% |
| 探索段 | 短線池 | 120 | 10−5 | 10 | +10.36 | +6.59（2015-11-30） | 10/10 | +9.10 | +10.06～+12.28 | 100%～100% |
| 探索段 | 短線池 | 120 | 20−5 | 10 | +14.40 | +5.05（2017-11-14） | 10/10 | +14.86 | +12.60～+16.57 | 100%～100% |
| 探索段 | 候選池 | 60 | 5−20 | 20 | -6.95 | -25.37（2018-08-09） | 5/20 | -7.17 | -8.74～-6.37 | 10%～25% |
| 探索段 | 候選池 | 60 | 10−20 | 20 | +0.80 | -14.34（2019-01-29） | 12/20 | +0.64 | -0.15～+0.80 | 45%～60% |
| 探索段 | 候選池 | 120 | 5−20 | 10 | -16.17 | -29.41（2016-11-23） | 0/10 | -18.95 | -20.50～-12.03 | 0%～0% |
| 探索段 | 候選池 | 120 | 10−20 | 10 | +0.20 | -10.39（2019-05-09） | 5/10 | -0.04 | -1.15～+0.75 | 40%～67% |
| 已用段 | 短線池 | 60 | 10−5 | 8（樣本不足） | +7.49 | -1.72（2026-09-22） | 7/8 | +7.51 | +6.99～+9.22 | 86%～88% |
| 已用段 | 短線池 | 60 | 20−5 | 8（樣本不足） | +7.88 | -5.48（2026-09-22） | 7/8 | +8.19 | +7.11～+12.73 | 86%～88% |
| 已用段 | 短線池 | 120 | 10−5 | 4（樣本不足） | +13.34 | +5.00（2026-09-22） | 4/4 | +18.75 | +13.08～+25.50 | 100%～100% |
| 已用段 | 短線池 | 120 | 20−5 | 4（樣本不足） | +18.84 | +8.90（2025-04-07） | 4/4 | +24.43 | +18.72～+31.42 | 75%～100% |
| 已用段 | 候選池 | 60 | 5−20 | 8（樣本不足） | -13.35 | -30.97（2026-06-29） | 1/8 | -15.74 | -13.35～-8.50 | 0%～12% |
| 已用段 | 候選池 | 60 | 10−20 | 8（樣本不足） | +1.50 | -11.38（2025-12-23） | 5/8 | +0.94 | -1.43～+1.50 | 43%～62% |
| 已用段 | 候選池 | 120 | 5−20 | 4（樣本不足） | -29.76 | -50.90（2026-03-31） | 0/4 | -31.18 | -40.59～-16.83 | 0%～0% |
| 已用段 | 候選池 | 120 | 10−20 | 4（樣本不足） | +2.37 | -10.80（2026-03-31） | 3/4 | +2.09 | -6.41～+3.04 | 33%～75% |

### 對同池的配對差（排序的貢獻，百分點）

| 段 | 池 | 窗 | K | 不重疊窗 | 中位數 | 最差窗（終點） | 贏的窗 | 拿掉第一個窗的中位數 | 各起點中位數 | 各起點贏的比例 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 60 | 10−5 | 20 | +0.63 | -8.43（2018-05-16） | 14/20 | +0.66 | -0.24～+0.63 | 50%～70% |
| 探索段 | 短線池 | 60 | 20−5 | 20 | +0.76 | -10.52（2017-08-18） | 14/20 | +0.39 | +0.15～+0.76 | 50%～70% |
| 探索段 | 短線池 | 120 | 10−5 | 10 | +0.48 | -5.17（2018-05-16） | 7/10 | +0.42 | +0.05～+1.29 | 56%～78% |
| 探索段 | 短線池 | 120 | 20−5 | 10 | +0.67 | -8.48（2017-11-14） | 5/10 | +1.75 | +0.67～+2.62 | 50%～78% |
| 探索段 | 候選池 | 60 | 5−20 | 20 | -1.03 | -11.22（2018-08-09） | 9/20 | -1.26 | -1.03～+1.82 | 45%～65% |
| 探索段 | 候選池 | 60 | 10−20 | 20 | +2.90 | -8.39（2019-01-29） | 14/20 | +2.55 | +1.27～+2.90 | 65%～70% |
| 探索段 | 候選池 | 120 | 5−20 | 10 | -0.79 | -13.11（2016-11-23） | 5/10 | -2.96 | -4.07～+0.59 | 33%～50% |
| 探索段 | 候選池 | 120 | 10−20 | 10 | +3.17 | -2.49（2019-05-09） | 7/10 | +2.96 | +2.25～+3.56 | 67%～90% |
| 已用段 | 短線池 | 60 | 10−5 | 8（樣本不足） | -0.48 | -7.46（2026-09-22） | 4/8 | +1.38 | -0.48～+0.72 | 50%～75% |
| 已用段 | 短線池 | 60 | 20−5 | 8（樣本不足） | -4.98 | -12.75（2026-09-22） | 3/8 | -4.67 | -4.98～-0.14 | 25%～43% |
| 已用段 | 短線池 | 120 | 10−5 | 4（樣本不足） | +0.44 | -15.07（2026-09-22） | 3/4 | +0.09 | -1.30～+4.42 | 33%～100% |
| 已用段 | 短線池 | 120 | 20−5 | 4（樣本不足） | -1.39 | -22.20（2026-09-22） | 1/4 | -1.87 | -1.94～+4.01 | 25%～100% |
| 已用段 | 候選池 | 60 | 5−20 | 8（樣本不足） | -0.83 | -9.46（2025-12-23） | 2/8 | -1.34 | -0.83～+1.17 | 25%～62% |
| 已用段 | 候選池 | 60 | 10−20 | 8（樣本不足） | +3.74 | -3.67（2025-12-23） | 7/8 | +4.52 | +2.15～+3.74 | 86%～88% |
| 已用段 | 候選池 | 120 | 5−20 | 4（樣本不足） | +0.01 | -17.09（2026-03-31） | 2/4 | -4.03 | -11.66～+0.01 | 0%～50% |
| 已用段 | 候選池 | 120 | 10−20 | 4（樣本不足） | +5.36 | +1.75（2026-03-31） | 4/4 | +7.24 | +1.81～+10.15 | 67%～100% |

### 資料缺口

| 缺什麼 | 影響哪一格 |
| --- | --- |
| 驗證段（2020-01-02～2024-09-27）沒有跑網格，保留給登記過的假設 | 兩個池、所有 K 與窗都沒有這段的列；2020、2022 年的下跌不在表裡 |
| 月營收補不到下市股（`revenue` 來源略偏存活公司） | 候選池的所有格；短線池不用這個來源 |
| AI 名單不能在歷史上回放（模型知道事後結果） | 整張表都是規則重建的池，不代表 AI 名單的 5 日或 20 日表現 |
| 題材熱度、新聞只有上線後的紀錄，重建時是 0 檔 | 兩個池的所有格：名單只有市場訊號，和正式名單不同 |

### 配對比較的限制

- **樣本少**：獨立樣本以不重疊窗數計，探索段 60 日窗 20 個、120 日窗 10 個，已用段 8 個與 4 個。這是上限：跨窗邊界的持股會同時影響前後兩窗。120 日窗和 60 日窗是同一段資料，不是另一份證據。
- **段首的建倉期**：段內第一個窗從空手開始，持有 20 日約 20 天才買滿，5 日只要 5 天，持股水位不同；「拿掉第一個窗的中位數」就是為此另列，不取代主要數字。
- 兩段的結果都已經看過，定義核准前也看過[持有期網格](#持有期網格)公開的表。樣本外的證據只有登記後的驗證段一次，以及[向前紀錄](#向前紀錄)。

## 只換進場

**只列不判，探索段與已用段都看過，不能當成樣本外證據。** 同一份名單、同一天賣，只換進場：隔天開盤直接買，或掛限價等三天（[#1842](https://github.com/YiCheng0608/stock-lab/issues/1842)，[#1834](https://github.com/YiCheng0608/stock-lab/issues/1834) 階段 1）。定義在算之前核准：[草案 8005846123](https://github.com/YiCheng0608/stock-lab/issues/1842#issuecomment-8005846123)、[決定 8005998476](https://github.com/YiCheng0608/stock-lab/issues/1842#issuecomment-8005998476)。不登記假設、不計入累計、不改正式名單與 AI 價位。

### 只換進場的跑法

```bash
python tools/research/entry_compare.py --db <研究 DB> --out <目錄> --evidence <evidence/1697> [--segment explore|used] [--pool short_pool|candidate_pool] [--force]
```

- 只讀，拒絕的情況與容器參數同[純量化基線](#純量化基線)。沒有跑驗證段的選項。
- 分兩步存檔：`lists/<段>.json` 是重建的名單，`cells/<段>-<池>.json` 是每池每段的結果。已有的檔照留，`--force` 只重算指定的格；四格都有才寫 `summary.md` 與 `entries.csv`。
- 名單、程式定義、commit 或研究 DB 的日期和已存的檔不同，就拒絕混用，要換 `--out`。
- **先核對基準**：`open` 那一格要和 `evidence/1697` 的同一格完全相同，不同就以 exit 3 停下，不算其他進場。
- 輸出不含時間（耗時在 `timings.json`），重跑逐位元相同。

### 只換進場的定義

| 進場 | 限價 | 期限 |
| --- | --- | --- |
| `open` 隔天開盤（基準） | 無 | T＋1 |
| `zone` | T 收盤（[S1 進場區](evidence.md#第二輪s1s3r1r2)的上緣） | T＋1～T＋3 |
| `pullback` | T 收盤 − 1×ATR14（同一個進場區的下緣） | T＋1～T＋3 |

- **名單與賣出**：[持有期網格](#持有期網格)的重建池前 5 名；短線池 K＝5、候選池 K＝20。三種進場都在 T＋K 收盤賣，賣出價相同，每筆的差只來自買價和有沒有買到。
- **限價只用 T 日以前的資料**，成交用 `trade_research.enter_zone`：開盤已在限價以下用開盤價，盤中碰到用限價，跳空開更低也成交；鎖漲停、停牌、沒有日線不成交，照算期限。
- **組合**：直接呼叫 `portfolio_research.simulate`，只換它讀的報價。等待中的錢維持現金價值，沒買到的留現金、報酬 0，照算進組合。成本同基準（來回 68.5 bps，限價單也扣滑價）。
- **逐筆拆帳（主要核對）**：每一筆應買減基準，除以全部應買筆數。一筆不是買到就是沒買到，兩欄相加剛好等於總差。這一組不去重複持有，和「淨期望」不能直接相減。
- **窗的拆帳**：加一條對照曲線，沒買到的改照基準買。它要先知道三天內買不買得到，**只用來拆帳，不是可操作的做法**。中位數不能相加，所以拆帳看平均。
- **窗**：不重疊的 60／120 日窗，規則同[配對比較的口徑](#口徑-1)。三種進場的比較對象相同，對同池與對加權指數的配對差是同一個數，只列一欄。
- 勝率、淨期望只算同一檔的第一筆（同持有期網格）；平均投入比例不含等待中的錢。

### 只換進場的結果

研究 DB 實跑兩次，輸出（`timings.json` 的耗時除外）逐位元相同；四格的基準都和 `evidence/1697` 的同一格完全相同。

- 命令：`python -B tools/research/entry_compare.py --db /research/stock.db --evidence /evidence/1697 --out /out`（image `stock-lab-backend:v1.2.146`、研究 volume 唯讀、`--network none --memory 4g`）。
- `tool_commit` `59bd42165ae1a7a3eb5dfcd2d285e44d22237e88`；`definitions_sha256` `fdd6db257c96239cb7f7635e7cd81b04006b89a5346207d4ee870c42884d39fc`。
- 研究 DB 最新交易日 2026-11-13，alembic `0086_finmind_institutional`；驗證段沒有讀。輸出與 `SHA256SUMS` 在 `stock-lab-data/evidence/1842/`（`run1/`、`run2/`），不進 Git；耗時見[研究工具的耗時](../ops/RESEARCH_DB.md#研究工具的耗時與記憶體)。

看到的（描述，不是判定）：

- **沒買到的，平均是會漲的那些**：四格、兩種限價都一樣，沒買到的照基準買，平均報酬都是正的（+1.75%～+10.75%），高於同一格基準的淨期望。這和條件本身有關：三天內都沒碰到限價的，多半是已經漲上去、或沒怎麼跌的。所以逐筆拆帳裡，「買到的那些」都是正的，「沒買到的那些」都是負的。
- **短線池**：每筆差接近 0 或略正（`zone` +0.05、−0.04；`pullback` +0.38、+0.17 個百分點）。探索段 60 日窗的配對差中位數 +0.57（贏 13/20）、+5.17（贏 16/20）；已用段樣本不足。三種進場的淨期望在兩段都是負的，而且 `pullback` 平均只投入 29.2%、35.1%，基準是 79.5%、78.9%。
- **候選池**：每筆差都是負的（`zone` −0.46、−0.24；`pullback` −1.03、−1.06 個百分點）。探索段 60 日窗的配對差中位數 −1.31、−3.94（都贏 6/20）；已用段樣本不足，`zone` 60 日窗的中位數是正的（+0.66）、120 日窗是負的。
- **淨期望不能單獨看**：已用段候選池的限價淨期望高於基準（2.13%、2.17% 對 1.72%），每筆差卻是負的，因為淨期望不計沒買到的。
- **最大回撤都比基準小**，平均投入比例也都比較低；這裡沒有拆開兩者。
- **剛好碰到限價**占成交超過 5% 的有兩格，都是探索段的 `zone`：全當沒成交時，淨期望短線池從 −0.62% 變 −0.72%，候選池從 0.10% 變 −0.18%。

整段：

| 段 | 池 | 進場 | 應買 | 買進 | 成交率 | 第 1／2／3 根成交 | 沒買到：沒碰到／鎖漲停／不能買／沒掛單／已下市 | 筆數（第一筆） | 勝率 | 淨期望 | 最大回撤 | 平均投入比例 | 平均持有天數 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 隔天開盤（基準） | 6190 | 6173 | 99.7% | 6173／0／0 | 0／14／3／0／0 | 3398 | 38.9% | -0.59% | -81.69% | 79.5% | 5.0 |
| 探索段 | 短線池 | 限價 T 收盤 | 6190 | 5464 | 88.3% | 5057／303／104 | 724／2／0／0／0 | 3429 | 39.4% | -0.62% | -77.23% | 69.0% | 4.9 |
| 探索段 | 短線池 | 限價 T 收盤 − 1×ATR14 | 6190 | 2760 | 44.6% | 1333／889／538 | 3428／2／0／0／0 | 2440 | 41.9% | -0.56% | -45.01% | 29.2% | 4.3 |
| 探索段 | 候選池 | 隔天開盤（基準） | 6119 | 6029 | 98.5% | 6029／0／0 | 0／82／4／0／4 | 3424 | 45.2% | 0.32% | -34.38% | 92.1% | 20.0 |
| 探索段 | 候選池 | 限價 T 收盤 | 6119 | 5138 | 84.0% | 4703／322／113 | 962／13／2／0／4 | 3347 | 43.9% | 0.10% | -32.42% | 78.1% | 19.9 |
| 探索段 | 候選池 | 限價 T 收盤 − 1×ATR14 | 6119 | 2852 | 46.6% | 1606／741／505 | 3248／13／2／0／4 | 2294 | 43.4% | -0.20% | -23.44% | 42.3% | 19.4 |
| 已用段 | 短線池 | 隔天開盤（基準） | 2545 | 2530 | 99.4% | 2530／0／0 | 0／15／0／0／0 | 1599 | 40.8% | -0.44% | -43.72% | 78.9% | 5.0 |
| 已用段 | 短線池 | 限價 T 收盤 | 2545 | 2237 | 87.9% | 2087／107／43 | 307／1／0／0／0 | 1581 | 41.9% | -0.39% | -38.59% | 68.6% | 4.9 |
| 已用段 | 短線池 | 限價 T 收盤 − 1×ATR14 | 2545 | 1326 | 52.1% | 741／360／225 | 1218／1／0／0／0 | 1179 | 44.2% | -0.01% | -21.42% | 35.1% | 4.4 |
| 已用段 | 候選池 | 隔天開盤（基準） | 2470 | 2404 | 97.3% | 2404／0／0 | 0／64／2／0／0 | 1474 | 43.5% | 1.72% | -42.96% | 89.0% | 20.0 |
| 已用段 | 候選池 | 限價 T 收盤 | 2470 | 2048 | 82.9% | 1828／163／57 | 416／5／1／0／0 | 1451 | 44.5% | 2.13% | -36.08% | 75.5% | 19.9 |
| 已用段 | 候選池 | 限價 T 收盤 − 1×ATR14 | 2470 | 1246 | 50.4% | 747／303／196 | 1218／5／1／0／0 | 1051 | 42.8% | 2.17% | -21.18% | 45.1% | 19.4 |

逐筆拆帳（主要核對）：每一筆應買減基準，「買到」加「沒買到」等於每筆差。

| 段 | 池 | 進場 | 計入筆數 | 每筆差（百分點） | 買到的那些 | 沒買到的那些 | 沒買到筆數 | 沒買到的照基準買：平均 | 同左：勝率 | 基準沒買到、限價買到：筆數（平均） | 剛好碰到：筆數（占成交，平均） | 剛好碰到全當沒成交的淨期望 | 成交價低於進場區下緣 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 限價 T 收盤 | 6190 | +0.05 | +0.55 | -0.50 | 726 | 4.32% | 74.9% | 7（-2.48%） | 328（6.0%，1.07%） | -0.72% | 113 |
| 探索段 | 短線池 | 限價 T 收盤 − 1×ATR14 | 6190 | +0.38 | +1.35 | -0.97 | 3430 | 1.75% | 55.6% | 4（-9.87%） | 17（0.6%，0.20%） | 不到 5% | 275 |
| 探索段 | 候選池 | 限價 T 收盤 | 6115 | -0.46 | +0.76 | -1.23 | 977 | 8.23% | 65.8% | 21（3.57%） | 281（5.5%，4.15%） | -0.18% | 185 |
| 探索段 | 候選池 | 限價 T 收盤 − 1×ATR14 | 6115 | -1.03 | +1.64 | -2.67 | 3263 | 5.12% | 57.7% | 10（1.12%） | 22（0.8%，1.29%） | 不到 5% | 349 |
| 已用段 | 短線池 | 限價 T 收盤 | 2545 | -0.04 | +0.88 | -0.92 | 308 | 7.89% | 77.4% | 3（-7.00%） | 70（3.1%，1.38%） | 不到 5% | 79 |
| 已用段 | 短線池 | 限價 T 收盤 − 1×ATR14 | 2545 | +0.17 | +2.11 | -1.94 | 1219 | 4.10% | 61.5% | 1（-9.22%） | 10（0.8%，-0.67%） | 不到 5% | 157 |
| 已用段 | 候選池 | 限價 T 收盤 | 2470 | -0.24 | +1.35 | -1.59 | 422 | 10.75% | 57.4% | 10（-1.30%） | 80（3.9%，9.49%） | 不到 5% | 88 |
| 已用段 | 候選池 | 限價 T 收盤 − 1×ATR14 | 2470 | -1.06 | +2.51 | -3.57 | 1224 | 7.58% | 54.6% | 6（-7.49%） | 4（0.3%，-5.05%） | 不到 5% | 150 |

不重疊的窗：限價減基準（百分點），平均的兩欄相加等於配對差平均。

| 段 | 池 | 進場 | 窗 | 窗數 | 配對差中位數 | 最差窗 | 贏的窗 | 拿掉第一個窗的中位數 | 其他起點的中位數 | 其他起點贏的比例 | 配對差平均 | 其中買到的那些（只用來拆帳，不是可操作的做法） | 其中沒買到的那些（只用來拆帳，不是可操作的做法） | 標示 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 限價 T 收盤 | 60 | 20 | +0.57 | -4.99（2017-05-26～2017-08-18） | 13/20 | +0.28 | +0.57～+1.16 | 60%～65% | +0.74 | +6.39 | -5.66 |  |
| 探索段 | 短線池 | 限價 T 收盤 | 120 | 10 | +2.03 | -4.79（2017-05-26～2017-11-14） | 7/10 | +2.15 | -0.11～+2.03 | 44%～78% | +1.33 | +12.16 | -10.83 |  |
| 探索段 | 短線池 | 限價 T 收盤 − 1×ATR14 | 60 | 20 | +5.17 | -13.31（2018-02-08～2018-05-16） | 16/20 | +4.92 | +4.60～+6.87 | 80%～80% | +4.60 | +16.29 | -11.69 |  |
| 探索段 | 短線池 | 限價 T 收盤 − 1×ATR14 | 120 | 10 | +8.85 | -6.85（2017-05-26～2017-11-14） | 8/10 | +5.67 | +7.19～+11.61 | 78%～89% | +8.77 | +32.84 | -24.07 |  |
| 探索段 | 候選池 | 限價 T 收盤 | 60 | 20 | -1.31 | -6.10（2016-11-24～2017-02-23） | 6/20 | -1.24 | -1.31～-1.09 | 30%～35% | -1.19 | +2.42 | -3.61 |  |
| 探索段 | 候選池 | 限價 T 收盤 | 120 | 10 | -2.19 | -8.71（2016-11-24～2017-05-25） | 3/10 | -2.14 | -2.60～-0.41 | 11%～33% | -2.37 | +4.91 | -7.28 |  |
| 探索段 | 候選池 | 限價 T 收盤 − 1×ATR14 | 60 | 20 | -3.94 | -11.12（2016-11-24～2017-02-23） | 6/20 | -3.91 | -3.97～-2.25 | 30%～40% | -2.99 | +5.11 | -8.11 |  |
| 探索段 | 候選池 | 限價 T 收盤 − 1×ATR14 | 120 | 10 | -8.01 | -12.93（2016-06-01～2016-11-23） | 3/10 | -6.89 | -8.01～-3.06 | 11%～30% | -5.68 | +10.65 | -16.33 |  |
| 已用段 | 短線池 | 限價 T 收盤 | 60 | 8 | +0.34 | -10.73（2026-04-01～2026-06-29） | 4/8 | +1.46 | -0.60～+0.73 | 43%～75% | -0.50 | +11.26 | -11.77 | 樣本不足 |
| 已用段 | 短線池 | 限價 T 收盤 | 120 | 4 | +0.22 | -7.71（2026-04-01～2026-09-22） | 2/4 | -1.88 | +0.22～+2.80 | 50%～75% | -0.68 | +22.89 | -23.56 | 樣本不足 |
| 已用段 | 短線池 | 限價 T 收盤 − 1×ATR14 | 60 | 8 | +2.35 | -16.35（2026-04-01～2026-06-29） | 4/8 | +4.77 | +1.91～+3.54 | 50%～62% | +1.55 | +28.27 | -26.71 | 樣本不足 |
| 已用段 | 短線池 | 限價 T 收盤 − 1×ATR14 | 120 | 4 | +9.21 | -24.27（2026-04-01～2026-09-22） | 3/4 | +5.54 | +4.57～+13.11 | 67%～100% | +3.01 | +63.54 | -60.53 | 樣本不足 |
| 已用段 | 候選池 | 限價 T 收盤 | 60 | 8 | +0.66 | -8.71（2026-04-01～2026-06-29） | 4/8 | -0.35 | +0.66～+1.71 | 50%～62% | -0.89 | +4.53 | -5.42 | 樣本不足 |
| 已用段 | 候選池 | 限價 T 收盤 | 120 | 4 | -1.32 | -8.73（2025-09-25～2026-03-31） | 1/4 | -1.98 | -6.83～+1.37 | 25%～50% | -1.51 | +10.13 | -11.64 | 樣本不足 |
| 已用段 | 候選池 | 限價 T 收盤 − 1×ATR14 | 60 | 8 | -1.74 | -23.18（2026-04-01～2026-06-29） | 4/8 | -5.05 | -1.74～-0.02 | 43%～50% | -3.42 | +8.56 | -11.98 | 樣本不足 |
| 已用段 | 候選池 | 限價 T 收盤 − 1×ATR14 | 120 | 4 | -11.57 | -22.84（2025-09-25～2026-03-31） | 1/4 | -14.58 | -16.86～-6.99 | 25%～33% | -7.21 | +19.47 | -26.68 | 樣本不足 |

### 只換進場的限制

- **賣出日固定**：晚成交的抱得比較短，上漲時對限價進場不利，所以差距不全是買價造成的。
- **剛好碰到限價也算成交**，實際下單可能排不到；影響看「剛好碰到」那一欄。
- **窗的拆帳有先後順序**：先換買到的、再拿掉沒買到的，反過來拆，兩欄的大小會不同（複利）。逐筆拆帳沒有這個問題。
- 限價用還原價、不取升降單位；等待期間遇到除權息，限價跟著還原。
- 日線看不到盤中先後與委託量，成交是假設。
- 每個窗的獨立性、段首建倉期與資料缺口同[配對比較的限制](#配對比較的限制)；重建池的限制同[輸出與指標](#輸出與指標)。

## 失敗與漏選歸因

**只列不判，探索段與已用段都看過，不能當成樣本外證據。** 同一份重建名單，買進後賠錢的錢賠在哪裡，同期最強的股票又為什麼沒買到（[#1874](https://github.com/YiCheng0608/stock-lab/issues/1874)）。定義與續做門檻在算任何報酬之前核准：[草案 8038157284](https://github.com/YiCheng0608/stock-lab/issues/1874#issuecomment-8038157284)、[決定 8038192768](https://github.com/YiCheng0608/stock-lab/issues/1874#issuecomment-8038192768)。不登記假設、不計入累計、不算 t 或 p，不改正式名單與 08:45 通知。

### 失敗與漏選歸因的跑法

```bash
python tools/research/loss_attribution.py --db <研究 DB> --out <目錄> --lists <evidence/1842> --evidence <evidence/1697> [--members <主檔>] [--members-later <2024-10 之後的成員表>] [--segment explore|used] [--pool short_pool|candidate_pool] [--hold 5|10|20] [--force]
```

- 只讀，拒絕的情況與容器參數同[純量化基線](#純量化基線)。沒有跑驗證段的選項。
- 名單讀 `evidence/1842` 的 `run1/lists/`，先核對 `SHA256SUMS`，不重建。研究 DB 的最新交易日要和做名單時相同。
- 兩份成員表的 sha256 都寫死在工具裡，不同就拒絕。
- 每段 × 池 × K 一個檔（`cells/`），另有逐筆的 `trades/` 與 `misses/`。已有的照留，`--force` 只重算指定的格；12 格都有才寫 `summary.md`、`verdicts.json`、`losses.csv`、`misses.csv`、`windows.csv`。
- **先核對基準**：每格要和 `evidence/1697` 的同一格完全相同，不同就以 exit 3 停下。停下後不加 `--force` 重跑，會繼續算其他格，但仍是 exit 3、不出報告。
- 輸出不含時間（耗時在 `timings.json`），重跑逐位元相同。

### 失敗與漏選歸因的定義

兩個池各看 K＝5、10、20，探索段、已用段各自算。主看短線池 5、候選池 20。

**賠錢的拆帳。** 大盤到個股都以 T 收盤為起點，賣出價 `P`、買進價 `O`、T 收盤 `C` 都是還原價：

| 塊 | 公式 |
| --- | --- |
| 大盤 | 加權指數從 T 收盤到賣出日收盤的報酬 |
| 權重差 | 全市場等權 − 加權指數。全市場是 T 日有交易、有官方產業的上市與上櫃股票 |
| 產業 | 同產業其他成員的等權平均（不含自己，至少 3 檔）− 全市場等權 |
| 個股 | 這一檔的報酬 − 產業平均 |
| 進場跳空 | `P/O − P/C`，開高買貴是負的 |
| 成本 | 淨報酬 − (`P/O − 1`) |
| 產業未知 | 沒有產業或同業不足 3 檔時，這一檔的報酬 − 全市場等權，不硬拆 |
| 殘差 | 淨報酬減以上各塊。正常是 0；只有順延到開盤賣出的，最後那一段放這裡 |

- 賠錢是扣成本後報酬 < 0。同一檔重疊持有只算第一筆，期末沒賣掉的不算。
- 「占淨損」的分母是賠錢那群的平均淨報酬，分子是同一群該塊的平均。
- 只挑賠錢的來看，波動最大的「個股」一定占最多。所以另列全部筆數的平均，以及同池沒進前 5 名的那些當對照。

**漏選。** 直接呼叫 `perf_panel.coverage_and_misses`，原因與順序照[績效面板第 8 點](perf_panel.md#指標)。分母是成熟名單日 × 10，等於已買到、各原因與未知（排不滿 10 名的缺額）相加。同窗最弱 10 名與全部可排名的股票用同一套原因再分一次當對照：最強的本來就偏向波動大的股票，要和最弱的相減才看得出方向。事後最強只用來歸因，不進任何選股。

**產業。** T 日用 `snapshot_date ≤ T` 的最新一份[逐月成員表](../ops/RESEARCH_DB.md#官方產業的逐月成員表)，取法同 [M1](evidence.md#第三輪m1m2)（`mainstream_research.group_members`）。

**窗。** 不重疊的 60、120 日窗同[配對比較的口徑](#口徑-1)。一筆的買與賣都在窗內才算，跨窗的排除並計數。獨立樣本或窗數不到 10 標「樣本不足」。

### 失敗與漏選歸因的續做標準

看數字之前寫死。符合只代表值得登記一個假設，不代表有效；任一條不符就不開，不改門檻、不換主看的 K、不再切子群。

| 哪一邊 | 全部要符合 |
| --- | --- |
| 賠錢 | 主看 K 兩段的全部筆數平均都 ≤ −0.34 個百分點；主看 K 兩段占淨損都 ≥ 20%；另外兩個 K 兩段平均都是負的；探索段主看 K 的 60 日窗至少 60% 是負的；產業與個股另要產業未知 ≤ 20% 的筆數 |
| 漏選 | 主看 K 兩段占分母都 ≥ 20%；主看 K 兩段都比最弱 10 名高 ≥ 5 個百分點；另外兩個 K 兩段的差都是正的；探索段主看 K 的 60 日窗至少 60% 的差是正的 |

- 大盤、權重差不開單；成本、產業的數字交給已排的項目。進場跳空可以開，但不能再是限價等待。
- 個股符合時看對照組：前 5 名的個股塊兩段都比同池其餘差，開排序的單；兩段都沒有比較差，開池來源的單；兩段不一致就不開。
- 漏選只有 `cut_by_rank` 與 `not_in_pool` 可能開單。賠錢與漏選各最多一張。

### 失敗與漏選歸因的結論

**賠錢與漏選都不開單**：兩個池沒有任何一個原因符合全部條件。

- **進場跳空與成本最接近，但都少一條**。主看 K 兩段的平均都 ≤ −0.34 個百分點、另外兩個 K 同方向、探索段 60 日窗 20/20 是負的；沒過的是「占淨損 ≥ 20%」：跳空是短線池 11.2%、13.2%，候選池 9.2%、11.5%；成本是短線池 15.5%、10.4%，候選池 6.7%、4.6%。照事先寫死的規則不開，不改門檻。
- **賠錢那群虧的主要是個股**（主看 K 占淨損 66.7%～79.3%），但同池其餘也是 66.5%～78.0%。這是只挑賠錢來看的必然結果，不是前 5 名選得比較差：全部筆數平均起來，前 5 名的個股塊兩段都是正的，也都比同池其餘高。
- **個股塊要和進場跳空一起看**。個股從 T 收盤算起，包含隔夜那段買不到的漲幅，跳空再把它扣掉。兩塊相加，短線池主看 K 是 −0.18、−0.19，候選池是 +0.15、+0.91 個百分點；再扣約 0.69 的成本，只有候選池已用段還是正的。
- **大盤、權重差、產業都不是穩定的虧損來源**。已用段的權重差很大（候選池 K＝20 是 −2.23），是加權指數由大型股帶動、等權跟不上，不是選股的錯。產業塊每一格平均都是正的。
- **漏選的多半是池刻意不收的**：最強 10 名裡 `not_liquid` 在短線池占 93.5%、82.1%，候選池占 74.7%、54.1%，照規則占再多也不開。
- **候選池的 `not_in_pool` 占比夠（20.5%、39.6%），但沒有方向**：探索段最弱 10 名裡反而更多（差 −6.42 個百分點），已用段是 +2.83，不到 5。`cut_by_rank` 主看 K 兩段都是最弱 10 名裡比較多。照這份資料，不能說放寬池或名次會多收到強股。

### 失敗與漏選歸因的結果

研究 DB 實跑兩次，輸出（`timings.json`、`run.log` 除外）逐位元相同；12 格都和 `evidence/1697` 的同一格完全相同。

- 命令：`python -B tools/research/loss_attribution.py --db /research/stock.db --out /out --lists /evidence/1842 --evidence /evidence/1697 --members-later /research/research/industry_members/industry_members_later_v1.json`（image `stock-lab-backend:v1.2.149`、研究 volume 唯讀、`--network none --memory 4g`）。
- `tool_commit` `549abb4faf9a7b4443c5f39b7035a5f2ac225dc4`；`definitions_sha256` `ab299b64edd6c30dba05ab65fedbc8af9f2a2a1b793b81fb381155f14224af57`（和看數字之前的 `76ba9fd7…` 只差釘上 2024-10 之後成員表的 sha256）。
- 研究 DB 最新交易日 2026-11-13，alembic `0086_finmind_institutional`；驗證段沒有輸出。
- **回補**：2024-10～2026-10 的[官方產業成員表](../ops/RESEARCH_DB.md#2024-10-以後的成員表1874)補齊，已用段每個名單日都有 T 以前最近一個月底的成員表；上市的分類仍是回填，上櫃是當時的。產業未知最多占 0.39% 的筆數。
- 輸出與 `SHA256SUMS` 在 `stock-lab-data/evidence/1874/`（`run1/`、`run2/`），不進 Git；耗時見[研究工具的耗時](../ops/RESEARCH_DB.md#研究工具的耗時與記憶體)。

全部筆數的平均（前 5 名，百分點；各塊加上產業未知與殘差等於淨報酬，這兩塊每格都約在 ±0.03 以內）：

| 段 | 池 | K | 成熟名單日 | 獨立樣本 | 成交率 | 最大回撤 | 筆數 | 賠錢筆數（占比） | 淨報酬 | 大盤 | 權重差 | 產業 | 個股 | 進場跳空 | 成本 | 產業未知筆數 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5（主看） | 1238 | 247 | 99.7% | -81.7% | 3398 | 2077（61.1%） | -0.59 | +0.11 | +0.07 | +0.09 | +0.37 | -0.55 | -0.68 | 4 |
| 探索段 | 短線池 | 10 | 1233 | 123 | 99.7% | -42.9% | 2925 | 1664（56.9%） | -0.37 | +0.23 | +0.11 | +0.13 | +0.40 | -0.56 | -0.69 | 4 |
| 探索段 | 短線池 | 20 | 1223 | 61 | 99.7% | -32.9% | 2350 | 1296（55.1%） | -0.01 | +0.48 | +0.18 | +0.17 | +0.44 | -0.59 | -0.69 | 3 |
| 探索段 | 候選池 | 5 | 1238 | 247 | 98.5% | -79.9% | 4016 | 2359（58.7%） | -0.51 | +0.12 | +0.05 | +0.08 | +0.88 | -0.96 | -0.68 | 5 |
| 探索段 | 候選池 | 10 | 1233 | 123 | 98.5% | -38.1% | 3765 | 2121（56.3%） | +0.01 | +0.23 | +0.10 | +0.15 | +1.17 | -0.98 | -0.69 | 5 |
| 探索段 | 候選池 | 20（主看） | 1223 | 61 | 98.5% | -34.4% | 3424 | 1877（54.8%） | +0.32 | +0.44 | +0.20 | +0.24 | +1.12 | -0.97 | -0.69 | 4 |
| 已用段 | 短線池 | 5（主看） | 509 | 101 | 99.4% | -43.7% | 1599 | 947（59.2%） | -0.44 | +0.74 | -0.60 | +0.29 | +0.79 | -0.98 | -0.69 | 6 |
| 已用段 | 短線池 | 10 | 504 | 50 | 99.4% | -27.7% | 1459 | 829（56.8%） | +0.72 | +1.45 | -1.16 | +0.52 | +1.61 | -1.02 | -0.69 | 5 |
| 已用段 | 短線池 | 20 | 494 | 24 | 99.4% | -30.1% | 1297 | 703（54.2%） | +1.60 | +3.21 | -2.39 | +0.76 | +1.79 | -1.07 | -0.70 | 5 |
| 已用段 | 候選池 | 5 | 509 | 101 | 97.4% | -52.7% | 1741 | 1003（57.6%） | -0.31 | +0.68 | -0.54 | +0.27 | +1.69 | -1.69 | -0.69 | 3 |
| 已用段 | 候選池 | 10 | 504 | 50 | 97.4% | -40.3% | 1618 | 900（55.6%） | +1.14 | +1.37 | -1.05 | +0.52 | +2.75 | -1.69 | -0.70 | 3 |
| 已用段 | 候選池 | 20（主看） | 494 | 24 | 97.3% | -43.0% | 1474 | 833（56.5%） | +1.72 | +2.93 | -2.23 | +0.86 | +2.57 | -1.66 | -0.70 | 3 |

主看 K 和同池其餘比（百分點）：

| 段 | 池 | K | 淨報酬：前 5 名／其餘 | 個股 | 進場跳空 | 個股＋進場跳空 |
| --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5（主看） | -0.59／-0.87 | +0.37／-0.08 | -0.55／-0.41 | -0.18／-0.49 |
| 探索段 | 候選池 | 20（主看） | +0.32／-0.30 | +1.12／+0.02 | -0.97／-0.44 | +0.15／-0.42 |
| 已用段 | 短線池 | 5（主看） | -0.44／-0.62 | +0.79／+0.37 | -0.98／-0.70 | -0.19／-0.33 |
| 已用段 | 候選池 | 20（主看） | +1.72／+0.46 | +2.57／+0.93 | -1.66／-0.96 | +0.91／-0.03 |

賠錢那些筆，各塊占淨損的比例（主看 K；淨損是百分點，負的比例代表那塊是賺的）：

| 段 | 池 | K | 組 | 淨損 | 大盤 | 權重差 | 產業 | 個股 | 進場跳空 | 成本 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5（主看） | 前 5 名 | -4.25 | 6.2% | -2.3% | 2.5% | 66.7% | 11.2% | 15.5% |
| 探索段 | 短線池 | 5（主看） | 同池其餘 | -3.91 | 7.6% | -4.7% | 4.0% | 66.5% | 9.6% | 16.9% |
| 探索段 | 候選池 | 20（主看） | 前 5 名 | -9.29 | 3.9% | 0.2% | 2.8% | 76.8% | 9.2% | 6.7% |
| 探索段 | 候選池 | 20（主看） | 同池其餘 | -7.97 | 5.0% | -0.3% | 3.6% | 78.0% | 5.5% | 7.9% |
| 已用段 | 短線池 | 5（主看） | 前 5 名 | -6.23 | -2.9% | 9.0% | 2.7% | 67.2% | 13.2% | 10.4% |
| 已用段 | 短線池 | 5（主看） | 同池其餘 | -5.97 | -1.8% | 8.1% | 3.8% | 68.1% | 10.6% | 10.8% |
| 已用段 | 候選池 | 20（主看） | 前 5 名 | -12.95 | -11.4% | 15.9% | -0.6% | 79.3% | 11.5% | 4.6% |
| 已用段 | 候選池 | 20（主看） | 同池其餘 | -11.02 | -11.0% | 18.1% | 3.4% | 75.4% | 8.0% | 5.6% |

同期最強 10 名的結果（差＝最強 10 名占比 − 最弱 10 名占比，百分點）。未知、`not_tradable`、`no_decision` 每格都是 0：

| 段 | 池 | K | 分母 | 已買到 | 一字漲停買不到 | `not_liquid` | `not_in_pool` | `cut_by_rank` | `not_in_pool` 差 | `cut_by_rank` 差 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5（主看） | 12380 | 81（0.7%） | 1（0.0%） | 11575（93.5%） | 599（4.8%） | 124（1.0%） | -1.76 | -0.48 |
| 探索段 | 短線池 | 10 | 12330 | 55（0.4%） | 1（0.0%） | 11498（93.3%） | 654（5.3%） | 122（1.0%） | -1.34 | -0.49 |
| 探索段 | 短線池 | 20 | 12230 | 53（0.4%） | 3（0.0%） | 11441（93.5%） | 626（5.1%） | 107（0.9%） | -1.08 | -0.38 |
| 探索段 | 候選池 | 5 | 12380 | 151（1.2%） | 14（0.1%） | 9351（75.5%） | 2373（19.2%） | 491（4.0%） | -5.63 | -1.66 |
| 探索段 | 候選池 | 10 | 12330 | 158（1.3%） | 14（0.1%） | 9124（74.0%） | 2588（21.0%） | 446（3.6%） | -5.84 | -1.07 |
| 探索段 | 候選池 | 20（主看） | 12230 | 164（1.3%） | 10（0.1%） | 9134（74.7%） | 2508（20.5%） | 414（3.4%） | -6.42 | -1.05 |
| 已用段 | 短線池 | 5（主看） | 5090 | 42（0.8%） | 0（0.0%） | 4179（82.1%） | 676（13.3%） | 193（3.8%） | -0.31 | -0.83 |
| 已用段 | 短線池 | 10 | 5040 | 55（1.1%） | 1（0.0%） | 4115（81.6%） | 706（14.0%） | 163（3.2%） | -0.32 | -1.27 |
| 已用段 | 短線池 | 20 | 4940 | 36（0.7%） | 0（0.0%） | 3951（80.0%） | 762（15.4%） | 191（3.9%） | +2.85 | +0.28 |
| 已用段 | 候選池 | 5 | 5090 | 71（1.4%） | 3（0.1%） | 2817（55.3%） | 1890（37.1%） | 309（6.1%） | +2.50 | -4.60 |
| 已用段 | 候選池 | 10 | 5040 | 85（1.7%） | 5（0.1%） | 2780（55.2%） | 1880（37.3%） | 290（5.8%） | +0.91 | -3.57 |
| 已用段 | 候選池 | 20（主看） | 4940 | 63（1.3%） | 5（0.1%） | 2672（54.1%） | 1956（39.6%） | 244（4.9%） | +2.83 | -2.23 |

不重疊的窗（主看 K）。前六欄是那塊平均為負的窗數，後兩欄是最強 10 名占比高於最弱 10 名的窗數：

| 段 | 池 | K | 窗 | 窗數 | 大盤 | 權重差 | 產業 | 個股 | 進場跳空 | 成本 | `not_in_pool` | `cut_by_rank` | 標示 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5（主看） | 60 | 20 | 6/20 | 9/20 | 3/20 | 9/20 | 20/20 | 20/20 | 6/20 | 5/20 |  |
| 探索段 | 短線池 | 5（主看） | 120 | 10 | 3/10 | 2/10 | 2/10 | 2/10 | 10/10 | 10/10 | 0/10 | 1/10 |  |
| 探索段 | 候選池 | 20（主看） | 60 | 20 | 8/20 | 11/20 | 6/20 | 6/20 | 20/20 | 20/20 | 4/20 | 7/20 |  |
| 探索段 | 候選池 | 20（主看） | 120 | 10 | 3/10 | 3/10 | 3/10 | 3/10 | 10/10 | 10/10 | 1/10 | 2/10 |  |
| 已用段 | 短線池 | 5（主看） | 60 | 8 | 1/8 | 7/8 | 3/8 | 3/8 | 8/8 | 8/8 | 2/8 | 2/8 | 樣本不足 |
| 已用段 | 短線池 | 5（主看） | 120 | 4 | 1/4 | 4/4 | 0/4 | 0/4 | 4/4 | 4/4 | 2/4 | 1/4 | 樣本不足 |
| 已用段 | 候選池 | 20（主看） | 60 | 8 | 1/8 | 7/8 | 2/8 | 2/8 | 8/8 | 8/8 | 3/8 | 4/8 | 樣本不足 |
| 已用段 | 候選池 | 20（主看） | 120 | 4 | 1/4 | 3/4 | 1/4 | 1/4 | 4/4 | 4/4 | 2/4 | 1/4 | 樣本不足 |

其他 K 的占比、最負的一塊筆數、全部可排名股票的占比在 `summary.md`，每個窗的數字在 `windows.csv`，逐筆在 `trades/` 與 `misses/`。

### 失敗與漏選歸因的限制

- **不是盲的**：成本與「買到的那些多半開高」在定義之前就公開過（[草案](https://github.com/YiCheng0608/stock-lab/issues/1874#issuecomment-8038157284)的揭露）。
- **只說虧在哪裡，不說怎麼改會賺**。各塊依固定順序相減，換順序數字會變；產業與全市場是等權平均，不能直接成交。
- 加權指數不含股利，個股是還原價，所以除息旺季的權重差會略偏正；產業與個股兩邊都是還原價，不受影響。
- 上市的產業是現在（或下市前最後）的分類回填，上櫃是當時的分類。
- 已用段只有 8 個與 4 個窗，樣本不足。60／120 日窗只是描述，不是樣本外。
- 沒有窗內報酬、不能排名的股票另計（`summary.md`「不能排名的檔次」），不在漏選的分母裡。
- 每個窗的獨立性、段首建倉期與資料缺口同[配對比較的限制](#配對比較的限制)；重建池的限制同[輸出與指標](#輸出與指標)。

## 沒有現金的買進

輪到的子帳戶前一批全部賣不掉時，手上沒有現金，`portfolio_research.simulate` 與 `explore_research.simulate_events` 仍會記一筆買進，金額是 0 或約 1e-17 的浮點誤差，可能是負的（[#1411](https://github.com/YiCheng0608/stock-lab/issues/1411)、[#1934](https://github.com/YiCheng0608/stock-lab/issues/1934)）。

- **規則**：買進金額 < 1e-12（淨值從 1 起算，`portfolio_research.NO_CASH_COST`）就不算買進，也不進每筆統計，另列 `no_cash`（拿掉的買進筆數）與 `no_cash_days`，大於 0 才寫。只有一部分現金的照買。淨值就是引擎那一份，不變。
- **怎麼用**：引擎的結果包在 `portfolio_research.with_cash(…)` 裡，或對部位用 `no_cash`、`paid_return`。新工具沒有經過它，CI 會紅（[GUARDRAILS](../GUARDRAILS.md#規則與強制手段)）。
- **已經用的**：`explore_research.win_rate`（各輪的勝率）、`portfolio_research` 的分段成交計數、`perf_panel`、`forward_watch`。
- **沒有改的**：`simulate`、`trade_return` 與用到它們的凍結工具（清單與理由在 `tools/ci/stock_lab_checks.py` 的 `CASH_KNOWN`）。查到凍結工具已發表的表有這種買進進了統計，或那支工具要出新版時，一起改。
- **查過的範圍**（只數筆數，2026-12-27，研究 DB 日線到 2026-11-13）：[四方比較](#簡單動能四方比較)的原設定，探索段與已用段、兩個池、K＝5／10／20、現行名單／簡單動能／同池，共 36 格。只有已用段短線池 K＝20 的簡單動能有 5 筆，金額都剛好是 0，0 筆進了統計；成本前也是 0 筆。其他買進的金額最小是 0.00059。輸出在 `stock-lab-data/evidence/1934/`。
- **已登記的假設**：存了每筆買進金額的 35 份 `trades.csv`（375,677 筆）沒有一筆小於 1e-12（#1934 統籌查）。
- **沒有查**：其他的歷史比較（持有期網格、進場比較、簡單規則基準的另外兩條規則與同一批、三區預覽等）沒有存每筆金額，這次沒有重跑。

## 簡單動能四方比較

**只列不判，探索段與已用段都看過，不能當成樣本外證據。** 現行名單、一個事先寫死的簡單動能、同池等權與加權指數，用同一段、同樣的名單日、資金、成交條件與成本並列（[#1875](https://github.com/YiCheng0608/stock-lab/issues/1875)，#1314 第 131 項）。定義在算之前核准：[草案 8041119407](https://github.com/YiCheng0608/stock-lab/issues/1875#issuecomment-8041119407)、[決定 8041171317](https://github.com/YiCheng0608/stock-lab/issues/1875#issuecomment-8041171317)。不登記假設、不計入累計、不改正式名單。

### 四方比較的跑法

```bash
python tools/research/momentum_baseline.py --db <研究 DB> --out <目錄> --lists <evidence/1842> --evidence <evidence/1697> [--segment explore|used] [--pool short_pool|candidate_pool] [--hold 5|10|20] [--force]
```

- 只讀，拒絕的情況與容器參數同[純量化基線](#純量化基線)。研究 volume 唯讀掛載，連線走[讀研究 DB 的入口](../ops/RESEARCH_DB.md#讀研究-db-的入口)；以 `immutable=1` 讀的途中 DB 被動過就報錯，那次輸出不能用（旁邊有 `-shm`、走 `mode=ro` 時不會報錯）。沒有跑驗證段的選項，也沒有改動能定義的選項。
- **報錯後要換 `--out`**：用同一個目錄重跑會沿用已存的格，而且正常結束，看不出那些格不能用。
- 名單不重建：讀 #1842 存下的 `lists/`，先核對 `SHA256SUMS`。
- **先核對基準**：現行名單與同池要和 `evidence/1697` 的同一格完全相同，不同就以 exit 3 停下。停下後不加 `--force` 重跑，會繼續算其他格，但仍是 exit 3、不出報告。
- 輸出：`momentum/<段>.json`（動能名單）、`cells/<段>-<池>-K<K>.json`、`summary.md`、`paired.csv`、`verdict.json`。不含時間（耗時在 `timings.json`），重跑逐位元相同。

### 四方比較的定義

- **簡單動能**：`round10_research.mom_240_20`，第 T−20 根收盤 ÷ 第 T−240 根收盤 − 1，還原價，大者先，取前 5 名（Jegadeesh & Titman 1993 的 12-1 月動能）。只有這一個定義，沒有掃參數。
- **從哪裡選**：每個池自己的流動母體（短線池 20 日均量 ≥ 5,000 張，候選池 ≥ 1,000 張，`backtest_baseline.liquid_of`），不是從池裡重排。它回答：同一個起點，池加排序這整套有沒有比一條公式好。
- **時點與再平衡**：T 收盤後排名，T＋1 開盤買，第 K 根收盤賣；每天一份名單，K 份子帳戶輪流換。
- **同分、停牌與缺值**：同分用 `portfolio_research.tie_break`（日期加代號的雜湊）。T 停牌或沒有收盤、日線不足 241 根、T−20 或 T−240 停牌或缺值的不排，依原因計數，不補值。
- **同條件**：前三方都用 `portfolio_research.simulate`，來回成本 68.5 bps。加權指數是**參考值，不能直接成交**。
- **成本前**：同一份名單、同一個引擎，把滑價、手續費、稅設成 0 再跑一次；每筆成交相同，成本前後只差固定倍數。
- **淨期望列兩種**：「第一筆」是既有口徑（同一檔重疊持有只算第一筆）；動能名單常常連續很多天是同一批，所以另列「全部」買進筆數。
- **配對差與窗**：成本後的窗內複利報酬相減，百分點；不重疊的 60／120 日窗，規則同[配對比較的口徑](#口徑-1)。
- **不重疊窗內的每筆**（在 `summary.md`）：只收買與賣都在同一個窗內的，跨窗的排除並計數，不在任何窗的另計。
- **續抱比例**：到期要賣的部位，在 T＋K−1 晚上的名單還在前 5 名的比例（T＋K 的名單要收盤後才有）。「最多省下」是它乘 68.5 bps，只是上限。

### 四方比較的結論

門檻在看數字之前寫死，只決定 #1314 第 132 項（換手成本與續抱）怎麼做，不代表哪個策略有效：

| 池（主看 K） | 探索段 60 日窗中位數 > 0 且贏 ≥ 60% | 換起點都 > 0 | 探索段 120 日窗 > 0 | 已用段 60 日窗 > 0 | 另外兩個 K 都 > 0 | 結果 | 續抱比例：探索／已用 | 第 132 項（門檻 20%） |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 短線池（5） | 不符 | 不符 | 符合 | 符合 | 不符 | 沒有比簡單動能好（分不出） | 10.4%／6.8% | 不做 |
| 候選池（20） | 符合 | 符合 | 符合 | 符合 | 符合 | 現行名單比簡單動能好 | 1.4%／0.7% | 不做 |

- **兩個池的續抱比例都不到 20%**，照規則第 132 項不開單。主看 K 每筆最多省 0.01～0.07 個百分點，短線池的淨期望（第一筆）是 −0.59%、−0.44%，補不起來。
- **候選池符合全部條件，但不是每一格都一致**：已用段 60 日窗只贏 4/8，換起點的中位數從 −6.45 到 +2.54；已用段 K＝5 反而是動能較好（−3.03）。
- **候選池探索段的淨期望，兩種口徑方向相反**：「第一筆」三個 K 都是動能較高（K＝20 是 1.05% 對 0.32%，但動能只有 199 筆、現行名單 3,424 筆）；「全部」三個 K 都是現行名單較高（K＝20 是 0.90% 對 −0.83%）。門檻看的是組合的窗報酬，不看這兩欄。
- **比動能好不等於賺贏大盤**：主看 K 的現行名單，整段組合報酬是探索段短線池 −81.19%、候選池 44.34%（指數 30.31%），已用段 −19.57%、57.33%（指數 96.52%）。指數不含股利。
- **簡單動能本身不好**：四個主看的格，對加權指數的 60 日窗中位數都是負的，最大回撤都比現行名單大，每日波動約 1.5～1.6 倍。這和 X1、BZ3 沒有通過的方向一致，不登記、也不換回看期再試。
- 兩份名單幾乎不重疊（平均每天 1.0%～4.6%），所以比的是兩種不同的股票，不只是排序不同。

### 四方比較的結果

研究 DB 實跑兩次，輸出（`timings.json`、`run.log` 除外）逐位元相同；12 格的現行名單與同池都和 `evidence/1697` 的同一格完全相同。

- 命令：`python -B tools/research/momentum_baseline.py --db /research/stock.db --lists /evidence/1842 --evidence /evidence/1697 --out /out`（image `stock-lab-backend:v1.2.148`、研究 volume 唯讀、`--network none --memory 4g`）。
- `tool_commit` `e65f65c33021f2a54d99d89c0d13d30d221422d0`；`definitions_sha256` `8597485c37199d1be478da7c28ad9ff4ae446e51eef567d29ac951efc98d284e`。
- 研究 DB 最新交易日 2026-11-13，alembic `0086_finmind_institutional`；驗證段沒有輸出。沒有需要回補的資料。輸出與 `SHA256SUMS` 在 `stock-lab-data/evidence/1875/`（`run1/`、`run2/`），不進 Git；耗時見[研究工具的耗時](../ops/RESEARCH_DB.md#研究工具的耗時與記憶體)。

現行名單 − 簡單動能（百分點，成本後；另列成本前的中位數）：

| 段 | 池 | K | 窗 | 窗數 | 中位數 | 成本前中位數 | 最差窗（終點） | 贏的窗 | 各起點中位數 | 各起點贏的比例 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5（主看） | 60 | 20 | -0.42 | -0.53 | -13.82（2015-06-08） | 9/20 | -0.42～+3.40 | 45%～60% |
| 探索段 | 短線池 | 5（主看） | 120 | 10 | +5.58 | +6.56 | -22.60（2015-06-08） | 6/10 | +0.00～+11.89 | 50%～67% |
| 探索段 | 短線池 | 10 | 60 | 20 | +0.69 | +0.70 | -20.59（2018-05-16） | 11/20 | +0.54～+1.49 | 55%～60% |
| 探索段 | 短線池 | 10 | 120 | 10 | +0.30 | +0.32 | -30.20（2015-06-08） | 5/10 | -3.62～+7.68 | 30%～78% |
| 探索段 | 短線池 | 20 | 60 | 20 | -0.59 | -0.60 | -28.34（2018-05-16） | 9/20 | -1.54～-0.59 | 45%～50% |
| 探索段 | 短線池 | 20 | 120 | 10 | +2.10 | +2.17 | -35.55（2015-06-08） | 6/10 | -6.53～+2.11 | 30%～67% |
| 探索段 | 候選池 | 5 | 60 | 20 | +1.69 | +1.80 | -10.38（2019-05-09） | 12/20 | +1.69～+3.73 | 55%～60% |
| 探索段 | 候選池 | 5 | 120 | 10 | +3.57 | +3.99 | -11.81（2016-05-31） | 6/10 | -0.85～+11.06 | 44%～67% |
| 探索段 | 候選池 | 10 | 60 | 20 | +6.94 | +7.15 | -17.04（2019-11-01） | 16/20 | +6.75～+10.34 | 70%～80% |
| 探索段 | 候選池 | 10 | 120 | 10 | +8.20 | +8.74 | -14.73（2019-11-01） | 8/10 | +0.53～+18.35 | 56%～100% |
| 探索段 | 候選池 | 20（主看） | 60 | 20 | +3.92 | +3.94 | -18.36（2019-11-01） | 13/20 | +3.68～+8.85 | 65%～70% |
| 探索段 | 候選池 | 20（主看） | 120 | 10 | +8.53 | +8.76 | -21.38（2019-11-01） | 8/10 | +1.89～+14.51 | 56%～80% |
| 已用段 | 短線池 | 5（主看） | 60 | 8（樣本不足） | +2.18 | +2.42 | -15.08（2025-12-23） | 5/8 | +2.18～+6.81 | 57%～75% |
| 已用段 | 短線池 | 5（主看） | 120 | 4（樣本不足） | +9.30 | +10.97 | -21.33（2026-03-31） | 3/4 | -9.43～+21.33 | 33%～75% |
| 已用段 | 短線池 | 10 | 60 | 8（樣本不足） | +2.19 | +2.28 | -6.50（2025-12-23） | 5/8 | +2.00～+6.70 | 62%～71% |
| 已用段 | 短線池 | 10 | 120 | 4（樣本不足） | +8.97 | +9.72 | -9.45（2026-03-31） | 3/4 | -2.50～+25.86 | 33%～75% |
| 已用段 | 短線池 | 20 | 60 | 8（樣本不足） | +2.83 | +2.90 | -10.54（2026-03-31） | 7/8 | -0.30～+6.13 | 50%～88% |
| 已用段 | 短線池 | 20 | 120 | 4（樣本不足） | +7.83 | +8.15 | -8.46（2026-03-31） | 3/4 | +6.38～+21.55 | 67%～75% |
| 已用段 | 候選池 | 5 | 60 | 8（樣本不足） | -3.03 | -3.41 | -14.48（2026-03-31） | 3/8 | -3.03～+1.04 | 38%～57% |
| 已用段 | 候選池 | 5 | 120 | 4（樣本不足） | -4.44 | -5.36 | -15.48（2026-03-31） | 2/4 | -5.12～+9.27 | 33%～75% |
| 已用段 | 候選池 | 10 | 60 | 8（樣本不足） | +5.68 | +5.88 | -11.71（2024-12-27） | 6/8 | +1.89～+5.80 | 57%～75% |
| 已用段 | 候選池 | 10 | 120 | 4（樣本不足） | +9.31 | +9.95 | +0.50（2025-04-07） | 4/4 | +6.31～+15.25 | 67%～100% |
| 已用段 | 候選池 | 20（主看） | 60 | 8（樣本不足） | +2.54 | +2.58 | -15.26（2024-12-27） | 4/8 | -6.45～+2.54 | 38%～57% |
| 已用段 | 候選池 | 20（主看） | 120 | 4（樣本不足） | +9.36 | +9.71 | -5.52（2025-04-07） | 2/4 | -3.42～+18.55 | 33%～100% |

其他配對，只列主看的 K（全部在 `summary.md`）：

| 段 | 池 | 配對 | 窗 | 窗數 | 中位數 | 成本前中位數 | 最差窗（終點） | 贏的窗 | 各起點中位數 | 各起點贏的比例 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 現行名單 − 同池等權 | 60 | 20 | -0.69 | -0.72 | -7.11（2018-08-09） | 9/20 | -0.69～-0.37 | 40%～45% |
| 探索段 | 短線池 | 現行名單 − 同池等權 | 120 | 10 | +0.36 | +0.39 | -9.63（2018-11-05） | 5/10 | -1.41～+1.37 | 33%～60% |
| 探索段 | 短線池 | 現行名單 − 加權指數 | 60 | 20 | -8.16 | -0.13 | -19.11（2018-02-07） | 2/20 | -10.31～-8.16 | 5%～10% |
| 探索段 | 短線池 | 現行名單 − 加權指數 | 120 | 10 | -15.89 | +0.66 | -33.85（2019-05-09） | 1/10 | -20.73～-15.89 | 0%～11% |
| 探索段 | 短線池 | 簡單動能 − 同池等權 | 60 | 20 | -2.03 | -2.19 | -24.41（2018-11-05） | 8/20 | -2.56～-0.24 | 35%～50% |
| 探索段 | 短線池 | 簡單動能 − 同池等權 | 120 | 10 | -3.92 | -4.58 | -33.25（2018-11-05） | 4/10 | -6.28～+0.76 | 22%～60% |
| 探索段 | 短線池 | 簡單動能 − 加權指數 | 60 | 20 | -10.06 | -2.12 | -33.45（2018-11-05） | 3/20 | -10.25～-9.52 | 15%～25% |
| 探索段 | 短線池 | 簡單動能 − 加權指數 | 120 | 10 | -20.86 | -5.80 | -49.39（2018-11-05） | 2/10 | -22.48～-18.88 | 0%～20% |
| 探索段 | 候選池 | 現行名單 − 同池等權 | 60 | 20 | +3.02 | +3.07 | -7.14（2016-05-31） | 15/20 | +1.86～+3.02 | 65%～75% |
| 探索段 | 候選池 | 現行名單 − 同池等權 | 120 | 10 | +5.57 | +5.74 | -7.26（2016-05-31） | 8/10 | +3.27～+5.59 | 78%～89% |
| 探索段 | 候選池 | 現行名單 − 加權指數 | 60 | 20 | +2.61 | +4.75 | -13.08（2016-05-31） | 12/20 | +0.35～+2.61 | 50%～60% |
| 探索段 | 候選池 | 現行名單 − 加權指數 | 120 | 10 | +3.79 | +8.37 | -16.93（2016-05-31） | 8/10 | -0.31～+3.79 | 50%～80% |
| 探索段 | 候選池 | 簡單動能 − 同池等權 | 60 | 20 | -2.80 | -2.85 | -23.28（2017-08-18） | 7/20 | -7.26～-2.80 | 25%～35% |
| 探索段 | 候選池 | 簡單動能 − 同池等權 | 120 | 10 | -1.89 | -1.95 | -32.19（2018-11-05） | 4/10 | -12.30～-1.89 | 22%～50% |
| 探索段 | 候選池 | 簡單動能 − 加權指數 | 60 | 20 | -3.23 | -1.15 | -24.05（2017-08-18） | 6/20 | -6.59～-3.23 | 20%～30% |
| 探索段 | 候選池 | 簡單動能 − 加權指數 | 120 | 10 | -2.62 | +1.86 | -37.82（2018-11-05） | 5/10 | -13.20～-2.62 | 22%～50% |
| 已用段 | 短線池 | 現行名單 − 同池等權 | 60 | 8（樣本不足） | +3.46 | +3.72 | -10.92（2025-12-23） | 5/8 | +0.60～+3.46 | 57%～62% |
| 已用段 | 短線池 | 現行名單 − 同池等權 | 120 | 4（樣本不足） | +2.89 | +3.40 | -9.03（2026-03-31） | 2/4 | -2.48～+3.12 | 33%～75% |
| 已用段 | 短線池 | 現行名單 − 加權指數 | 60 | 8（樣本不足） | -9.19 | -2.22 | -28.79（2025-07-02） | 1/8 | -14.85～-9.19 | 12%～25% |
| 已用段 | 短線池 | 現行名單 − 加權指數 | 120 | 4（樣本不足） | -25.08 | -9.26 | -42.11（2026-03-31） | 0/4 | -31.06～-20.91 | 0%～25% |
| 已用段 | 短線池 | 簡單動能 − 同池等權 | 60 | 8（樣本不足） | -0.83 | -0.94 | -12.66（2026-09-22） | 4/8 | -2.60～-0.83 | 25%～50% |
| 已用段 | 短線池 | 簡單動能 − 同池等權 | 120 | 4（樣本不足） | +1.21 | +1.42 | -10.60（2025-04-07） | 2/4 | -11.70～+6.95 | 25%～67% |
| 已用段 | 短線池 | 簡單動能 − 加權指數 | 60 | 8（樣本不足） | -12.18 | -5.11 | -30.08（2026-09-22） | 0/8 | -19.57～-12.18 | 0%～14% |
| 已用段 | 短線池 | 簡單動能 − 加權指數 | 120 | 4（樣本不足） | -33.87 | -20.23 | -47.49（2026-09-22） | 0/4 | -38.18～-21.63 | 0%～0% |
| 已用段 | 候選池 | 現行名單 − 同池等權 | 60 | 8（樣本不足） | +2.06 | +2.08 | -5.05（2025-07-02） | 4/8 | +2.06～+2.85 | 50%～71% |
| 已用段 | 候選池 | 現行名單 − 同池等權 | 120 | 4（樣本不足） | +2.61 | +2.65 | -5.12（2025-04-07） | 3/4 | +0.41～+18.26 | 50%～75% |
| 已用段 | 候選池 | 現行名單 − 加權指數 | 60 | 8（樣本不足） | -1.42 | +0.59 | -15.12（2025-07-02） | 4/8 | -9.13～-1.42 | 38%～50% |
| 已用段 | 候選池 | 現行名單 − 加權指數 | 120 | 4（樣本不足） | -12.97 | -7.67 | -17.77（2025-04-07） | 1/4 | -12.97～+9.55 | 25%～67% |
| 已用段 | 候選池 | 簡單動能 − 同池等權 | 60 | 8（樣本不足） | -7.04 | -7.13 | -13.01（2025-12-23） | 3/8 | -7.04～+8.74 | 38%～62% |
| 已用段 | 候選池 | 簡單動能 − 同池等權 | 120 | 4（樣本不足） | +1.04 | +1.09 | -24.24（2026-09-22） | 3/4 | -8.96～+1.04 | 25%～75% |
| 已用段 | 候選池 | 簡單動能 − 加權指數 | 60 | 8（樣本不足） | -12.15 | -10.08 | -22.32（2026-09-22） | 3/8 | -12.15～-0.52 | 29%～50% |
| 已用段 | 候選池 | 簡單動能 − 加權指數 | 120 | 4（樣本不足） | -12.15 | -8.19 | -41.67（2026-09-22） | 1/4 | -20.21～-7.65 | 0%～33% |

四方並列（整段；勝率與期望沒有標「第一筆」的是全部買進筆數）：

| 段 | 池 | K | 對象 | 獨立樣本 | 應買 | 買進 | 成交率 | 勝率 | 期望（成本前） | 淨期望 | 淨期望（第一筆） | 組合報酬（成本前） | 組合報酬 | 最大回撤 | 每日報酬標準差 | 年換手（倍） |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5（主看） | 現行名單 | 247 | 6190 | 6173 | 99.7% | 39.3% | 0.07% | -0.62% | -0.59% | 2.08% | -81.19% | -81.69% | 1.47% | 50.0 |
| 探索段 | 短線池 | 5（主看） | 簡單動能 | 247 | 6190 | 6179 | 99.8% | 42.6% | -0.12% | -0.80% | -0.92% | -46.27% | -90.11% | -92.09% | 2.32% | 50.1 |
| 探索段 | 短線池 | 5（主看） | 同池等權 | 247 | 34414 | 34366 | 99.9% | 38.4% | 0.00% | -0.68% | — | 4.90% | -80.72% | -80.93% | 0.97% | 50.1 |
| 探索段 | 短線池 | 5（主看） | 加權指數（參考值） | — | — | — | — | — | — | — | — | 30.31% | 30.31% | -25.70% | 0.82% | — |
| 探索段 | 短線池 | 10 | 現行名單 | 123 | 6165 | 6148 | 99.7% | 44.0% | 0.41% | -0.28% | -0.37% | 44.90% | -37.52% | -42.90% | 1.36% | 24.9 |
| 探索段 | 短線池 | 10 | 簡單動能 | 123 | 6165 | 6154 | 99.8% | 43.6% | 0.19% | -0.50% | -0.21% | -9.60% | -61.08% | -77.45% | 2.31% | 24.9 |
| 探索段 | 短線池 | 10 | 同池等權 | 123 | 34268 | 34220 | 99.9% | 43.4% | 0.29% | -0.40% | — | 43.06% | -38.42% | -42.40% | 0.98% | 24.9 |
| 探索段 | 短線池 | 10 | 加權指數（參考值） | — | — | — | — | — | — | — | — | 30.31% | 30.31% | -25.70% | 0.82% | — |
| 探索段 | 短線池 | 20 | 現行名單 | 61 | 6115 | 6098 | 99.7% | 44.9% | 0.76% | 0.07% | -0.01% | 45.78% | -4.00% | -32.89% | 1.30% | 12.3 |
| 探索段 | 短線池 | 20 | 簡單動能 | 61 | 6115 | 6104 | 99.8% | 44.5% | 0.94% | 0.25% | 0.39% | 25.52% | -17.38% | -64.14% | 2.27% | 12.4 |
| 探索段 | 短線池 | 20 | 同池等權 | 61 | 33983 | 33935 | 99.9% | 45.9% | 0.57% | -0.12% | — | 40.39% | -7.63% | -27.05% | 0.98% | 12.4 |
| 探索段 | 短線池 | 20 | 加權指數（參考值） | — | — | — | — | — | — | — | — | 30.31% | 30.31% | -25.70% | 0.82% | — |
| 探索段 | 候選池 | 5 | 現行名單 | 247 | 6194 | 6103 | 98.5% | 41.3% | 0.18% | -0.51% | -0.51% | 31.19% | -75.32% | -79.93% | 1.57% | 49.4 |
| 探索段 | 候選池 | 5 | 簡單動能 | 247 | 6190 | 6181 | 99.9% | 41.5% | -0.31% | -0.99% | -0.24% | -66.32% | -93.78% | -94.60% | 2.27% | 50.0 |
| 探索段 | 候選池 | 5 | 同池等權 | 247 | 49520 | 49302 | 99.6% | 39.1% | 0.02% | -0.66% | — | -0.36% | -81.54% | -81.61% | 1.09% | 49.8 |
| 探索段 | 候選池 | 5 | 加權指數（參考值） | — | — | — | — | — | — | — | — | 30.31% | 30.31% | -25.70% | 0.82% | — |
| 探索段 | 候選池 | 10 | 現行名單 | 123 | 6169 | 6078 | 98.5% | 44.9% | 1.04% | 0.35% | 0.01% | 214.72% | 37.08% | -38.07% | 1.44% | 24.6 |
| 探索段 | 候選池 | 10 | 簡單動能 | 123 | 6165 | 6156 | 99.9% | 42.3% | -0.21% | -0.89% | 0.12% | -46.94% | -77.14% | -83.88% | 2.26% | 24.9 |
| 探索段 | 候選池 | 10 | 同池等權 | 123 | 49320 | 49102 | 99.6% | 43.4% | 0.47% | -0.21% | — | 66.68% | -28.02% | -35.53% | 1.09% | 24.8 |
| 探索段 | 候選池 | 10 | 加權指數（參考值） | — | — | — | — | — | — | — | — | 30.31% | 30.31% | -25.70% | 0.82% | — |
| 探索段 | 候選池 | 20（主看） | 現行名單 | 61 | 6119 | 6029 | 98.5% | 45.4% | 1.60% | 0.90% | 0.32% | 117.91% | 44.34% | -34.38% | 1.38% | 12.2 |
| 探索段 | 候選池 | 20（主看） | 簡單動能 | 61 | 6115 | 6106 | 99.9% | 41.7% | -0.15% | -0.83% | 1.05% | -37.21% | -58.67% | -73.50% | 2.23% | 12.4 |
| 探索段 | 候選池 | 20（主看） | 同池等權 | 61 | 48920 | 48703 | 99.6% | 45.3% | 0.87% | 0.18% | — | 57.11% | 3.55% | -31.12% | 1.09% | 12.3 |
| 探索段 | 候選池 | 20（主看） | 加權指數（參考值） | — | — | — | — | — | — | — | — | 30.31% | 30.31% | -25.70% | 0.82% | — |
| 已用段 | 短線池 | 5（主看） | 現行名單 | 101 | 2545 | 2530 | 99.4% | 42.2% | 0.54% | -0.14% | -0.44% | 60.83% | -19.57% | -43.72% | 1.94% | 49.7 |
| 已用段 | 短線池 | 5（主看） | 簡單動能 | 101 | 2545 | 2537 | 99.7% | 45.3% | 0.20% | -0.49% | -1.09% | -11.32% | -55.70% | -60.27% | 3.02% | 49.7 |
| 已用段 | 短線池 | 5（主看） | 同池等權 | 101 | 19958 | 19832 | 99.4% | 40.7% | 0.17% | -0.52% | — | 11.71% | -44.18% | -46.64% | 1.44% | 49.7 |
| 已用段 | 短線池 | 5（主看） | 加權指數（參考值） | — | — | — | — | — | — | — | — | 96.52% | 96.52% | -26.71% | 1.66% | — |
| 已用段 | 短線池 | 10 | 現行名單 | 50 | 2520 | 2505 | 99.4% | 43.4% | 1.50% | 0.80% | 0.72% | 97.76% | 40.29% | -27.72% | 1.86% | 24.6 |
| 已用段 | 短線池 | 10 | 簡單動能 | 50 | 2520 | 2512 | 99.7% | 46.3% | 0.89% | 0.20% | 0.34% | 19.75% | -15.12% | -47.19% | 3.07% | 24.7 |
| 已用段 | 短線池 | 10 | 同池等權 | 50 | 19786 | 19661 | 99.4% | 43.8% | 0.92% | 0.23% | — | 46.83% | 4.16% | -30.09% | 1.51% | 24.6 |
| 已用段 | 短線池 | 10 | 加權指數（參考值） | — | — | — | — | — | — | — | — | 96.52% | 96.52% | -26.71% | 1.66% | — |
| 已用段 | 短線池 | 20 | 現行名單 | 24 | 2470 | 2455 | 99.4% | 45.7% | 2.88% | 2.17% | 1.60% | 77.52% | 50.02% | -30.06% | 1.84% | 12.1 |
| 已用段 | 短線池 | 20 | 簡單動能 | 24 | 2470 | 2457（更正，原 2462） | 99.5%（更正，原 99.7%） | 47.3% | 2.41% | 1.71% | 2.28% | 40.20% | 18.46% | -45.72% | 3.09% | 12.1 |
| 已用段 | 短線池 | 20 | 同池等權 | 24 | 19457 | 19332 | 99.4% | 47.1% | 2.64% | 1.94% | — | 66.59% | 40.79% | -28.47% | 1.57% | 12.1 |
| 已用段 | 短線池 | 20 | 加權指數（參考值） | — | — | — | — | — | — | — | — | 96.52% | 96.52% | -26.71% | 1.66% | — |
| 已用段 | 候選池 | 5 | 現行名單 | 101 | 2545 | 2479 | 97.4% | 42.9% | 0.52% | -0.17% | -0.31% | 40.66% | -28.71% | -52.75% | 2.22% | 48.7 |
| 已用段 | 候選池 | 5 | 簡單動能 | 101 | 2545 | 2536 | 99.6% | 44.3% | 0.17% | -0.52% | -0.60% | -8.51% | -54.34% | -59.38% | 3.07% | 49.8 |
| 已用段 | 候選池 | 5 | 同池等權 | 101 | 20360 | 20085 | 98.6% | 41.1% | 0.10% | -0.58% | — | 2.56% | -48.35% | -51.86% | 1.71% | 49.2 |
| 已用段 | 候選池 | 5 | 加權指數（參考值） | — | — | — | — | — | — | — | — | 96.52% | 96.52% | -26.71% | 1.66% | — |
| 已用段 | 候選池 | 10 | 現行名單 | 50 | 2520 | 2454 | 97.4% | 44.7% | 2.04% | 1.34% | 1.14% | 146.64% | 76.50% | -40.31% | 2.21% | 24.1 |
| 已用段 | 候選池 | 10 | 簡單動能 | 50 | 2520 | 2511 | 99.6% | 46.0% | 0.73% | 0.04% | 0.11% | 9.91% | -22.08% | -52.10% | 3.14% | 24.6 |
| 已用段 | 候選池 | 10 | 同池等權 | 50 | 20160 | 19885 | 98.6% | 43.8% | 0.91% | 0.22% | — | 45.07% | 3.26% | -36.76% | 1.77% | 24.4 |
| 已用段 | 候選池 | 10 | 加權指數（參考值） | — | — | — | — | — | — | — | — | 96.52% | 96.52% | -26.71% | 1.66% | — |
| 已用段 | 候選池 | 20（主看） | 現行名單 | 24 | 2470 | 2404 | 97.3% | 45.5% | 3.36% | 2.65% | 1.72% | 85.49% | 57.33% | -42.96% | 2.13% | 11.8 |
| 已用段 | 候選池 | 20（主看） | 簡單動能 | 24 | 2470 | 2461 | 99.6% | 45.3% | 2.13% | 1.43% | -0.14% | 26.36% | 6.81% | -53.09% | 3.11% | 12.1 |
| 已用段 | 候選池 | 20（主看） | 同池等權 | 24 | 19760 | 19489 | 98.6% | 44.9% | 2.32% | 1.62% | — | 58.30% | 34.02% | -36.50% | 1.80% | 11.9 |
| 已用段 | 候選池 | 20（主看） | 加權指數（參考值） | — | — | — | — | — | — | — | — | 96.52% | 96.52% | -26.71% | 1.66% | — |

`evidence/1875` 裡有四格的買進筆數比進統計的筆數多。`backtest_baseline.trade_return` 排除兩種：

- **買進金額是 0**：已用段短線池 K＝20 的動能，引擎記了 2,462 筆買進、進統計 2,457 筆，差的 5 筆是這種，也就是輪到的子帳戶當時沒有現金。
  - **原因**（[#1934](https://github.com/YiCheng0608/stock-lab/issues/1934)）：那個子帳戶 2025-03-07 買的 5 檔 2025-04-07 到期，當天全部鎖跌停；2025-04-08 又輪到它時 5 檔仍鎖跌停，4 月 9、10 日才賣掉。
  - **更正**：沒有現金的不算買進，上表那一格少 5 筆。勝率、期望與組合報酬不變：這 5 筆本來就沒有進統計，金額是 0。續抱比例那格（57.1%）的分母仍含這 5 筆，拿掉後在 57.0%～57.2% 之間。`evidence/1875` 不改。
  - 規則見[沒有現金的買進](#沒有現金的買進)。
- **期末還沒賣掉**：已用段候選池的同池等權，K＝5、10、20 各差 2、2、5 筆。為什麼沒賣掉，沒有查 DB。

續抱比例：

| 段 | 池 | K | 現行：續抱比例 | 最多省下（百分點） | 淨期望（第一筆） | 淨期望（全部） | 動能：續抱比例 | 最多省下（百分點） | 兩份名單每天重疊 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5（主看） | 10.4% | +0.07 | -0.59% | -0.62% | 80.8% | +0.55 | 4.5% |
| 探索段 | 短線池 | 10 | 4.5% | +0.03 | -0.37% | -0.28% | 70.1% | +0.48 | 4.6% |
| 探索段 | 短線池 | 20 | 3.2% | +0.02 | -0.01% | 0.07% | 56.7% | +0.39 | 4.6% |
| 探索段 | 候選池 | 5 | 6.4% | +0.04 | -0.51% | -0.51% | 82.0% | +0.56 | 1.7% |
| 探索段 | 候選池 | 10 | 2.2% | +0.01 | 0.01% | 0.35% | 72.4% | +0.50 | 1.7% |
| 探索段 | 候選池 | 20（主看） | 1.4% | +0.01 | 0.32% | 0.90% | 59.8% | +0.41 | 1.7% |
| 已用段 | 短線池 | 5（主看） | 6.8% | +0.05 | -0.44% | -0.14% | 80.8% | +0.55 | 1.5% |
| 已用段 | 短線池 | 10 | 2.6% | +0.02 | 0.72% | 0.80% | 70.8% | +0.48 | 1.5% |
| 已用段 | 短線池 | 20 | 1.4% | +0.01 | 1.60% | 2.17% | 57.1% | +0.39 | 1.5% |
| 已用段 | 候選池 | 5 | 4.5% | +0.03 | -0.31% | -0.17% | 81.0% | +0.55 | 1.1% |
| 已用段 | 候選池 | 10 | 2.0% | +0.01 | 1.14% | 1.34% | 71.2% | +0.49 | 1.1% |
| 已用段 | 候選池 | 20（主看） | 0.7% | +0.01 | 1.72% | 2.65% | 58.2% | +0.40 | 1.0% |

動能的缺值只有「日線不足 241 根」：短線池母體 143,012 檔次中 780（探索段）、109,504 中 446（已用段），候選池 530,421 中 7,413、307,974 中 3,508。沒有一天不足 5 檔。

### 四方比較的限制

- **不是盲的**：現行名單、同池與對指數的數字先前就公開過；動能的近親 X1、BZ3、M1、M2、CC1、CC2、AV1 沒過，H2、F2、CC3 過了或在觀察。候選池的續抱占比 #1607 也公開過（K＝20，「前一天也在名單裡」，現行前 5 名 23.3%、22.4%）。
- **門檻不嚴**：兩邊一樣好時，光是「20 個窗贏 12 個」碰巧發生的機率約 25%。已用段只有 8 個與 4 個窗，樣本不足。
- **「簡單動能 − 同池」不是動能的選股能力**：動能不是從池裡選的，只能說它和池的等權組合差多少。
- **做不到完全相同的地方**：動能要 241 根日線，新上市的進不來；同池買全部入選股，不是 5 檔；加權指數不扣成本、不含股利、第一天就滿倉，而且從前一日收盤算起。
- **動能集中**：同一批股票連續很多天在名單裡，前 5 名常常等於長抱幾檔，筆數多但獨立的股票少；「第一筆」只剩 88～353 筆。
- **續抱只看到期那天**：這個比例不回答「中間離開過又回來」或「名次放寬」的做法。
- 已用段最前面約 240 天的動能會讀到驗證段的收盤價，只當排名的輸入，不算那段的損益。
- 每個窗的獨立性、段首建倉期與資料缺口同[配對比較的限制](#配對比較的限制)；重建池的限制同[輸出與指標](#輸出與指標)。

## 動能差距

**只列不判，探索段與已用段都看過，不能當成樣本外證據。** [四方比較](#簡單動能四方比較)的短線池分不出現行名單和簡單動能，這裡回答原因是歷史太短還是兩者差不多，並把差距拆成四塊看卡在哪裡；另外量流動門檻的鄰近帶，決定 #1314 第 137 項開不開（[#1896](https://github.com/YiCheng0608/stock-lab/issues/1896)，#1314 第 135 項）。定義在算之前核准：[草案 8058551836](https://github.com/YiCheng0608/stock-lab/issues/1896#issuecomment-8058551836)、[決定 8058589742](https://github.com/YiCheng0608/stock-lab/issues/1896#issuecomment-8058589742)。不登記假設、不計入累計、不改正式名單。

### 動能差距的跑法

```bash
python tools/research/momentum_gap.py --db <研究 DB> --out <新目錄> --lists <evidence/1842> --evidence <evidence/1875> [--segment explore|used] [--pool short_pool|candidate_pool] [--hold 5|10|20]
```

- 只讀，拒絕的情況與容器參數同[純量化基線](#純量化基線)。沒有跑驗證段與保留段的選項。`--out` 不是空的就拒絕，不接續舊的輸出。
- **先核對**：`evidence/1842`、`1875` 的 `SHA256SUMS`；重算的動能名單，以及每一格現行、動能、同池三方的成交、報酬與配對窗，都要和 `evidence/1875` 完全相同，不同就以 exit 3 停下。
- 輸出：`cells/`、`daily/`（每個組合的逐日報酬）、`band/`（鄰近帶每個名單日的平均）、`summary.md`、`verdict.json`。有逐日報酬，之後不用重跑就能重算區間。不含時間（耗時在 `timings.json`），重跑逐位元相同。

### 動能差距的定義

名單、動能、成交與成本都照[四方比較的定義](#四方比較的定義)。

**四塊。** 每一邊都跑同一串組合，用每日報酬相減。起點（流動母體等權）兩邊相同，所以四塊的差每一天都加總成「現行名單 − 簡單動能」（成本後）。

| 塊 | 公式 |
| --- | --- |
| 篩池 | 候選等權 − 流動母體等權。候選在現行是同池，在動能是母體裡排得出名次的股票 |
| 池內排序 | 前 5 名 − 候選等權 |
| 成交 | 實際成交 − 理想成交。理想是鎖漲停也照開盤價買到、鎖跌停也照收盤價賣掉；停牌沒有價格可用，不算進這一塊 |
| 成本 | 扣 68.5 bps 之後 − 之前 |

- 前三塊都不扣成本，篩池與排序用理想成交。換順序時總差距不變，各塊會變，所以另列「成交先算」。
- 四塊是每日報酬的平均相加；複利的 60／120 日窗報酬不能這樣拆。

**區間。** 對每日報酬差的平均，用環狀區塊重抽的標準誤（公式解，乘 √(b/(b−1))，b 是區塊數）與自由度 b−1 的 t，雙尾 95%。區塊長度是 max(20, 2K) 日，另用 60 日再算一次。真的重抽 10,000 次（種子 1896）的百分位只當核對。

- **最小可偵測差距**：檢定力 80%。**要多少交易日**：現有天數 ×（最小可偵測差距 ÷ 界線）²，假設波動不變；換算成年用一年 245 天。
- **經濟界線**：每筆 0.34 個百分點，來回成本的一半。每個子帳戶每 K 天買賣一輪，所以每日是 0.34 ÷ K：K＝5、10、20 是 0.068、0.034、0.017 個百分點，60 日窗約 4.08、2.04、1.02。

**結論的條件**（每個池只看主看 K 的總差距，由上往下符合就停）：

1. **分得出而且夠大**：探索段兩種區塊的區間都不含 0、平均的絕對值 ≥ 界線，而且已用段平均同方向。
2. **可以排除有意義的差距**：探索段兩種區塊的區間都整個落在正負界線之內，而且已用段沒有自己分得出又夠大。
3. **分不出來**：其他全部。這是樣本不夠，不等於兩者一樣好。

各塊套同樣的標記，只描述。

**鄰近帶。** 20 日均量是該池門檻的 50%～100%（門檻外，含下限）減 100%～200%（門檻內，含下限），只有這一組寬度。短線池是 2,500～5,000 張對 5,000～10,000 張，候選池是 500～1,000 張對 1,000～2,000 張。

- T＋1 開盤買、第 K 根收盤賣，實際成交、扣成本。每個名單日先算兩側各自的等權平均再相減，然後對名單日平均。
- **第 137 項的條件**：同一個池主看 K，兩段每筆都 ≥ +0.34 個百分點。
- 不當條件的參考：成交比例；每檔能進的錢（20 日均量的 1% × T 的原始收盤價）；讓那一側平均淨報酬歸零的單邊滑價；全部可交易 − 流動母體（全部可交易是同樣條件但沒有量的門檻，包含流動母體）。

### 動能差距的結論

- **短線池分不出來：以現有波動，大約要 24 年（5,928 個交易日）的資料，才分得出每筆 0.34 個百分點的差距**，探索段只有約 5 年（1,242 天）。跑之前用假設的相關係數粗算是 4,700～9,300 天。
- **候選池也分不出來：大約要 421 年（103,070 個交易日）**，等於用這個方法量不出來；粗算是 69,500～136,000 天。K＝20 每天只換 1/20，同樣每筆 0.34 分攤到每天只剩 0.017。
- **短線池分不出來，是因為池內排序的波動**。篩池、成交、成本三塊的差都可以排除有意義的差距，只有排序那一塊的區間還很寬（每日 −0.084～+0.106）。
- **成本兩邊一樣，所以在差距裡抵銷，不是沒有成本**：短線池主看 K 兩邊每天都付約 0.136 個百分點。
- **候選池的篩池那一塊分得出而且夠大**（探索段每日 +0.028，區間 +0.009～+0.046；已用段 +0.047，同方向但區間含 0）。只描述候選池比流動母體等權好，不代表前 5 名或整套名單有效。
- **第 137 項的條件兩個池都不成立**：短線池每筆 −0.03（探索段）、−0.07（已用段），候選池 +0.13、−0.22。平均看不出跡象，不值得先花一張單；這**不代表門檻外沒有機會**。
- 到這裡停：不改門檻、不切子群、不再開同一題。重開條件在 `tools/research/topic_notes.json`。
- **和加權指數比是另一個問題**：短線池前 5 名輸給加權指數是分得出來的（探索段 t −4.31，見[持有期網格](#持有期網格)），不能拿來回答和動能比。

| 池 | 主看 K | 結論 | 探索段天數 | 大約要幾年 | 要多少交易日 | 篩池（只描述） | 池內排序（只描述） | 成交（只描述） | 成本（只描述） |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 短線池 | 5 | 分不出來 | 1242 | 24 年 | 5928 | 可以排除有意義的差距 | 分不出來 | 可以排除有意義的差距 | 可以排除有意義的差距 |
| 候選池 | 20 | 分不出來 | 1242 | 421 年 | 103070 | 分得出而且夠大 | 分不出來 | 可以排除有意義的差距 | 可以排除有意義的差距 |

### 動能差距的結果

研究 DB 實跑兩次，輸出（`timings.json`、`run.log` 除外）逐位元相同；12 格都和 `evidence/1875` 的同一格完全相同。

- 命令：`python -B tools/research/momentum_gap.py --db /research/stock.db --lists /evidence/1842 --evidence /evidence/1875 --out /out`（image `stock-lab-backend:v1.2.151`、研究 volume 唯讀、`--network none --memory 4g`）。
- `tool_commit` `8fbfc02d769a45a2b45fa0f77861c9ceb1e118a9`；`definitions_sha256` `84a3b534c55b47e9ba3bb3ec6d87807c9fc88fa0d9f61000627b16699b2e1dfc`。
- 研究 DB 最新交易日 2026-11-13，alembic `0086_finmind_institutional`；驗證段沒有輸出。輸出與 `SHA256SUMS` 在 `stock-lab-data/evidence/1896/`（`run1/`、`run2/`），不進 Git；耗時見[研究工具的耗時](../ops/RESEARCH_DB.md#研究工具的耗時與記憶體)。

現行名單 − 簡單動能，主看的 K（每日，百分點）：

| 段 | 池 | K | 塊 | 每日平均 | 95% 區間 | 95% 區間（60 日區塊） | 最小可偵測差距 | 界線 | 要多少交易日 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5（主看） | 總差距 | +0.035 | -0.069～+0.140 | -0.073～+0.144 | 0.149 | 0.068 | 5928 |
| 探索段 | 短線池 | 5（主看） | 篩池 | +0.024 | -0.001～+0.050 | -0.006～+0.055 | 0.037 | 0.068 | 359 |
| 探索段 | 短線池 | 5（主看） | 池內排序 | +0.011 | -0.084～+0.106 | -0.088～+0.110 | 0.135 | 0.068 | 4927 |
| 探索段 | 短線池 | 5（主看） | 成交 | +0.000 | -0.003～+0.003 | -0.002～+0.003 | 0.004 | 0.068 | 5 |
| 探索段 | 短線池 | 5（主看） | 成本 | +0.000 | -0.000～+0.000 | -0.000～+0.000 | 0.001 | 0.068 | 1 |
| 探索段 | 候選池 | 20（主看） | 總差距 | +0.085 | -0.024～+0.195 | -0.027～+0.197 | 0.155 | 0.017 | 103070 |
| 探索段 | 候選池 | 20（主看） | 篩池 | +0.028 | +0.009～+0.046 | +0.009～+0.047 | 0.026 | 0.017 | 2951 |
| 探索段 | 候選池 | 20（主看） | 池內排序 | +0.062 | -0.042～+0.166 | -0.044～+0.168 | 0.148 | 0.017 | 94092 |
| 探索段 | 候選池 | 20（主看） | 成交 | -0.005 | -0.012～+0.002 | -0.012～+0.002 | 0.011 | 0.017 | 484 |
| 探索段 | 候選池 | 20（主看） | 成本 | +0.000 | +0.000～+0.001 | +0.000～+0.001 | 0.000 | 0.017 | 1 |
| 已用段 | 短線池 | 5（主看） | 總差距 | +0.089 | -0.155～+0.334 | -0.201～+0.379 | 0.346 | 0.068 | 13290 |
| 已用段 | 短線池 | 5（主看） | 篩池 | -0.004 | -0.067～+0.059 | -0.065～+0.056 | 0.089 | 0.068 | 885 |
| 已用段 | 短線池 | 5（主看） | 池內排序 | +0.080 | -0.127～+0.286 | -0.169～+0.328 | 0.293 | 0.068 | 9506 |
| 已用段 | 短線池 | 5（主看） | 成交 | +0.014 | -0.013～+0.041 | -0.015～+0.042 | 0.038 | 0.068 | 165 |
| 已用段 | 短線池 | 5（主看） | 成本 | +0.000 | -0.001～+0.001 | -0.001～+0.001 | 0.001 | 0.068 | 1 |
| 已用段 | 候選池 | 20（主看） | 總差距 | +0.050 | -0.158～+0.258 | -0.167～+0.267 | 0.290 | 0.017 | 149628 |
| 已用段 | 候選池 | 20（主看） | 篩池 | +0.047 | -0.017～+0.112 | -0.027～+0.121 | 0.090 | 0.017 | 14427 |
| 已用段 | 候選池 | 20（主看） | 池內排序 | +0.016 | -0.198～+0.229 | -0.211～+0.243 | 0.298 | 0.017 | 157997 |
| 已用段 | 候選池 | 20（主看） | 成交 | -0.014 | -0.043～+0.015 | -0.047～+0.019 | 0.041 | 0.017 | 2955 |
| 已用段 | 候選池 | 20（主看） | 成本 | +0.001 | +0.000～+0.001 | +0.000～+0.001 | 0.001 | 0.017 | 1 |

其他 K 的總差距（每日，百分點；四塊在 `summary.md`）：

| 段 | 池 | K | 每日平均 | 95% 區間 | 95% 區間（60 日區塊） | 最小可偵測差距 | 界線 | 要多少交易日 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 10 | +0.021 | -0.085～+0.126 | -0.094～+0.135 | 0.150 | 0.034 | 24043 |
| 探索段 | 短線池 | 20 | -0.005 | -0.116～+0.105 | -0.122～+0.112 | 0.157 | 0.017 | 105737 |
| 探索段 | 候選池 | 5 | +0.097 | -0.032～+0.226 | -0.036～+0.231 | 0.184 | 0.068 | 9072 |
| 探索段 | 候選池 | 10 | +0.129 | +0.005～+0.253 | +0.004～+0.254 | 0.177 | 0.034 | 33595 |
| 已用段 | 短線池 | 10 | +0.068 | -0.168～+0.304 | -0.165～+0.301 | 0.334 | 0.034 | 49422 |
| 已用段 | 短線池 | 20 | +0.015 | -0.178～+0.208 | -0.188～+0.218 | 0.270 | 0.017 | 128958 |
| 已用段 | 候選池 | 5 | +0.064 | -0.178～+0.306 | -0.245～+0.374 | 0.342 | 0.068 | 13005 |
| 已用段 | 候選池 | 10 | +0.135 | -0.089～+0.358 | -0.125～+0.394 | 0.317 | 0.034 | 44544 |

兩邊各自的四塊，主看的 K（每日，百分點）：

| 段 | 池 | K | 哪一邊 | 塊 | 每日平均 | 95% 區間 | 最小可偵測差距 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5（主看） | 現行名單 | 篩池 | +0.025 | -0.001～+0.050 | 0.036 |
| 探索段 | 短線池 | 5（主看） | 現行名單 | 池內排序 | +0.003 | -0.040～+0.046 | 0.062 |
| 探索段 | 短線池 | 5（主看） | 現行名單 | 成交 | -0.001 | -0.004～+0.002 | 0.004 |
| 探索段 | 短線池 | 5（主看） | 現行名單 | 成本 | -0.136 | -0.137～-0.135 | 0.001 |
| 探索段 | 短線池 | 5（主看） | 簡單動能 | 篩池 | +0.000 | -0.000～+0.001 | 0.001 |
| 探索段 | 短線池 | 5（主看） | 簡單動能 | 池內排序 | -0.008 | -0.102～+0.086 | 0.134 |
| 探索段 | 短線池 | 5（主看） | 簡單動能 | 成交 | -0.001 | -0.003～+0.001 | 0.003 |
| 探索段 | 短線池 | 5（主看） | 簡單動能 | 成本 | -0.136 | -0.137～-0.135 | 0.001 |
| 探索段 | 候選池 | 20（主看） | 現行名單 | 篩池 | +0.029 | +0.010～+0.047 | 0.026 |
| 探索段 | 候選池 | 20（主看） | 現行名單 | 池內排序 | +0.036 | +0.001～+0.072 | 0.050 |
| 探索段 | 候選池 | 20（主看） | 現行名單 | 成交 | -0.008 | -0.015～-0.002 | 0.009 |
| 探索段 | 候選池 | 20（主看） | 現行名單 | 成本 | -0.033 | -0.034～-0.032 | 0.001 |
| 探索段 | 候選池 | 20（主看） | 簡單動能 | 篩池 | +0.001 | -0.000～+0.002 | 0.001 |
| 探索段 | 候選池 | 20（主看） | 簡單動能 | 池內排序 | -0.026 | -0.127～+0.075 | 0.143 |
| 探索段 | 候選池 | 20（主看） | 簡單動能 | 成交 | -0.003 | -0.007～+0.000 | 0.005 |
| 探索段 | 候選池 | 20（主看） | 簡單動能 | 成本 | -0.034 | -0.035～-0.033 | 0.001 |
| 已用段 | 短線池 | 5（主看） | 現行名單 | 篩池 | -0.004 | -0.067～+0.059 | 0.089 |
| 已用段 | 短線池 | 5（主看） | 現行名單 | 池內排序 | +0.077 | -0.025～+0.179 | 0.144 |
| 已用段 | 短線池 | 5（主看） | 現行名單 | 成交 | -0.007 | -0.017～+0.004 | 0.015 |
| 已用段 | 短線池 | 5（主看） | 現行名單 | 成本 | -0.135 | -0.137～-0.133 | 0.003 |
| 已用段 | 短線池 | 5（主看） | 簡單動能 | 篩池 | +0.000 | -0.001～+0.002 | 0.002 |
| 已用段 | 短線池 | 5（主看） | 簡單動能 | 池內排序 | -0.003 | -0.177～+0.172 | 0.247 |
| 已用段 | 短線池 | 5（主看） | 簡單動能 | 成交 | -0.020 | -0.050～+0.010 | 0.043 |
| 已用段 | 短線池 | 5（主看） | 簡單動能 | 成本 | -0.135 | -0.137～-0.133 | 0.003 |
| 已用段 | 候選池 | 20（主看） | 現行名單 | 篩池 | +0.047 | -0.017～+0.112 | 0.090 |
| 已用段 | 候選池 | 20（主看） | 現行名單 | 池內排序 | +0.049 | -0.027～+0.125 | 0.106 |
| 已用段 | 候選池 | 20（主看） | 現行名單 | 成交 | -0.020 | -0.046～+0.007 | 0.037 |
| 已用段 | 候選池 | 20（主看） | 現行名單 | 成本 | -0.032 | -0.035～-0.030 | 0.003 |
| 已用段 | 候選池 | 20（主看） | 簡單動能 | 篩池 | -0.000 | -0.002～+0.001 | 0.002 |
| 已用段 | 候選池 | 20（主看） | 簡單動能 | 池內排序 | +0.033 | -0.191～+0.257 | 0.313 |
| 已用段 | 候選池 | 20（主看） | 簡單動能 | 成交 | -0.006 | -0.014～+0.002 | 0.011 |
| 已用段 | 候選池 | 20（主看） | 簡單動能 | 成本 | -0.033 | -0.035～-0.030 | 0.003 |

換順序，主看的 K（每日平均，百分點）：

| 段 | 池 | K | 篩池 | 池內排序 | 成交 | 篩池（成交先算） | 池內排序（成交先算） | 母體的成交（兩邊抵銷） |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5（主看） | +0.024 | +0.011 | +0.000 | +0.024 | +0.011 | -0.002 |
| 探索段 | 候選池 | 20（主看） | +0.028 | +0.062 | -0.005 | +0.026 | +0.059 | -0.001 |
| 已用段 | 短線池 | 5（主看） | -0.004 | +0.080 | +0.014 | -0.005 | +0.095 | -0.008 |
| 已用段 | 候選池 | 20（主看） | +0.047 | +0.016 | -0.014 | +0.042 | +0.007 | -0.003 |

逐年，主看的 K（每日差的合計，百分點；只算描述）：

| 段 | 池 | K | 年 | 天數 | 總差距 | 篩池 | 池內排序 | 成交 | 成本 | 現行名單報酬 | 簡單動能報酬 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5（主看） | 2014（不滿一年） | 19 | -5.26 | -1.04 | -4.23 | +0.00 | +0.01 | -2.71% | 2.38% |
| 探索段 | 短線池 | 5（主看） | 2015 | 244 | -4.05 | +15.45 | -19.81 | +0.23 | +0.09 | -36.27% | -36.30% |
| 探索段 | 短線池 | 5（主看） | 2016 | 244 | -2.02 | +5.94 | -7.12 | -0.71 | -0.12 | -33.03% | -32.96% |
| 探索段 | 短線池 | 5（主看） | 2017 | 246 | +40.53 | +6.61 | +33.65 | +0.21 | +0.06 | -1.07% | -36.19% |
| 探索段 | 短線池 | 5（主看） | 2018 | 247 | +39.76 | +6.30 | +33.19 | +0.30 | -0.03 | -42.46% | -64.27% |
| 探索段 | 短線池 | 5（主看） | 2019 | 242 | -25.03 | -3.14 | -22.00 | +0.11 | +0.00 | -20.40% | -0.74% |
| 探索段 | 候選池 | 20（主看） | 2014（不滿一年） | 19 | +3.46 | -0.07 | +3.43 | +0.10 | -0.00 | 3.76% | 0.18% |
| 探索段 | 候選池 | 20（主看） | 2015 | 244 | +34.05 | +9.77 | +23.99 | +0.23 | +0.06 | -2.83% | -33.73% |
| 探索段 | 候選池 | 20（主看） | 2016 | 244 | -9.70 | +6.92 | -14.36 | -2.42 | +0.15 | 0.43% | 7.11% |
| 探索段 | 候選池 | 20（主看） | 2017 | 246 | +59.21 | +4.62 | +55.84 | -1.31 | +0.06 | 30.12% | -30.11% |
| 探索段 | 候選池 | 20（主看） | 2018 | 247 | +33.58 | +14.11 | +22.78 | -3.51 | +0.20 | -11.17% | -40.04% |
| 探索段 | 候選池 | 20（主看） | 2019 | 242 | -14.66 | -0.99 | -14.50 | +0.70 | +0.13 | 23.33% | 38.68% |
| 已用段 | 短線池 | 5（主看） | 2024（不滿一年） | 62 | +7.38 | +6.02 | +1.61 | -0.29 | +0.04 | -7.28% | -14.31% |
| 已用段 | 短線池 | 5（主看） | 2025 | 243 | -12.02 | -4.74 | -9.90 | +2.75 | -0.13 | -35.52% | -30.13% |
| 已用段 | 短線池 | 5（主看） | 2026（不滿一年） | 208 | +50.39 | -3.49 | +49.13 | +4.62 | +0.13 | 34.53% | -26.00% |
| 已用段 | 候選池 | 20（主看） | 2024（不滿一年） | 62 | -17.18 | -0.02 | -15.57 | -1.65 | +0.06 | -10.22% | 6.27% |
| 已用段 | 候選池 | 20（主看） | 2025 | 243 | +17.42 | +9.52 | +7.82 | +0.05 | +0.04 | 8.72% | -11.40% |
| 已用段 | 候選池 | 20（主看） | 2026（不滿一年） | 208 | +25.36 | +14.79 | +15.90 | -5.58 | +0.24 | 61.18% | 13.44% |

鄰近帶，每筆淨報酬（差與區間是百分點）：

| 段 | 池 | K | 名單日 | 門檻外 − 門檻內（每筆） | 95% 區間 | 95% 區間（60 日區塊） | 最小可偵測差距 | 門檻外淨報酬 | 門檻內淨報酬 | 全部可交易 − 流動母體（參考） | 它的 95% 區間 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5（主看） | 1238 | -0.03 | -0.15～+0.08 | -0.16～+0.10 | 0.16 | -0.80% | -0.77% | +0.09 | -0.02～+0.21 |
| 探索段 | 短線池 | 10 | 1233 | -0.09 | -0.30～+0.12 | -0.34～+0.15 | 0.30 | -0.65% | -0.55% | +0.07 | -0.16～+0.31 |
| 探索段 | 短線池 | 20 | 1223 | -0.18 | -0.57～+0.21 | -0.59～+0.23 | 0.55 | -0.34% | -0.16% | +0.06 | -0.44～+0.56 |
| 探索段 | 候選池 | 5 | 1238 | +0.06 | -0.00～+0.13 | -0.01～+0.13 | 0.09 | -0.74% | -0.80% | +0.13 | +0.06～+0.20 |
| 探索段 | 候選池 | 10 | 1233 | +0.07 | -0.05～+0.20 | -0.06～+0.20 | 0.18 | -0.59% | -0.66% | +0.14 | +0.01～+0.28 |
| 探索段 | 候選池 | 20（主看） | 1223 | +0.13 | -0.09～+0.35 | -0.10～+0.35 | 0.31 | -0.28% | -0.41% | +0.19 | -0.08～+0.46 |
| 已用段 | 短線池 | 5（主看） | 509 | -0.07 | -0.29～+0.16 | -0.31～+0.18 | 0.32 | -0.65% | -0.59% | -0.32 | -0.64～-0.01 |
| 已用段 | 短線池 | 10 | 504 | -0.13 | -0.59～+0.32 | -0.68～+0.41 | 0.65 | -0.26% | -0.12% | -0.73 | -1.37～-0.09 |
| 已用段 | 短線池 | 20 | 494 | -0.34 | -1.25～+0.58 | -1.25～+0.58 | 1.28 | 0.75% | 1.09% | -1.68 | -3.22～-0.14 |
| 已用段 | 候選池 | 5 | 509 | -0.03 | -0.19～+0.13 | -0.22～+0.16 | 0.22 | -0.93% | -0.90% | -0.13 | -0.35～+0.09 |
| 已用段 | 候選池 | 10 | 504 | -0.05 | -0.35～+0.25 | -0.44～+0.33 | 0.42 | -0.83% | -0.78% | -0.34 | -0.79～+0.11 |
| 已用段 | 候選池 | 20（主看） | 494 | -0.22 | -0.91～+0.48 | -1.03～+0.60 | 0.97 | -0.48% | -0.27% | -0.87 | -1.97～+0.23 |

鄰近帶的成交、容量與滑價，主看的 K。「不適用」是滑價 0 時平均就已經賠：

| 段 | 池 | K | 哪一側 | 應買 | T＋1 買得到 | 沒買到：鎖漲停／不能買／已下市 | 到期日賣得掉 | 延後賣／段末沒賣掉 | 到期日沒賣掉的原因：鎖跌停／停牌或沒有日線 | 每檔能進（萬元）：中位數 | 第 25 百分位 | 第 10 百分位 | 損益歸零的單邊滑價（bps） |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5（主看） | 門檻外 | 124694 | 99.92% | 52／37／7 | 99.85% | 186／0 | 74／112 | 113.3 | 58.3 | 36.0 | 不適用 |
| 探索段 | 短線池 | 5（主看） | 門檻內 | 80381 | 99.91% | 39／27／4 | 99.87% | 107／0 | 48／59 | 236.4 | 123.4 | 72.9 | 不適用 |
| 探索段 | 候選池 | 20（主看） | 門檻外 | 248348 | 99.91% | 162／57／13 | 99.83% | 421／0 | 126／295 | 18.4 | 10.1 | 6.5 | 不適用 |
| 探索段 | 候選池 | 20（主看） | 門檻內 | 206904 | 99.91% | 125／49／15 | 99.80% | 418／0 | 127／291 | 40.3 | 21.6 | 14.0 | 不適用 |
| 已用段 | 短線池 | 5（主看） | 門檻外 | 70268 | 99.73% | 166／20／2 | 99.63% | 260／0 | 209／51 | 222.9 | 109.3 | 58.1 | 不適用 |
| 已用段 | 短線池 | 5（主看） | 門檻內 | 48240 | 99.75% | 117／5／0 | 99.66% | 160／4 | 153／11 | 460.0 | 241.9 | 132.0 | 不適用 |
| 已用段 | 候選池 | 20（主看） | 門檻外 | 109290 | 99.75% | 247／28／1 | 99.56% | 465／10 | 354／121 | 32.5 | 16.2 | 9.5 | 不適用 |
| 已用段 | 候選池 | 20（主看） | 門檻內 | 95701 | 99.78% | 183／24／1 | 99.50% | 462／20 | 355／127 | 74.9 | 34.8 | 19.9 | 不適用 |

### 動能差距的限制

- **不是盲的**：#1875 已公開 60／120 日窗的中位數、贏的窗數、成本前後的報酬與沒買到的筆數，所以排序、成交、成本的大概方向先前就看得出來。沒看過的是每日差的區間、流動母體等權、逐年與鄰近帶。
- **碰巧**：12 格 × 4 塊有 48 個區間，碰巧不含 0 的平均會有 2～3 個。結論只提主看 K 的四塊，其他格只放表裡。
- **鄰近帶的滑價是低估的**：兩側都用單邊 5 bps，但量少的股票實際滑價通常較大，所以這個差偏向對門檻外有利。
- **鄰近帶只看平均**：看不出「同一個排序在門檻外選得好不好」。日線也看不到開盤那一盤的量，買得到的比例只排除鎖漲停、停牌與下市。
- **要多少交易日是粗估**：假設之後的波動和探索段一樣。用已用段算，短線池是 13,290 天、候選池 149,628 天。短線池是因為波動大得多（標準誤換算成每日，1.84 → 2.68 個百分點，多約 46%）；候選池只多約 13%（1.89 → 2.14），有一部分是區塊只有 12 個、t 分位較大。
- **逐年的 2026 不滿一年**：資料只到 2026-11-13。工具沒有把資料結尾那一年標出來，2026 是手動標的。
- 已用段只有 513 天，區塊數少（K＝20 只有 12 個），區間不穩，所以只用來否決。
- 已用段最前面的動能與均量會讀到驗證段的價量，只當排名輸入，不算那段的損益。其餘限制同[四方比較的限制](#四方比較的限制)。

## 名次拆解

**只列不判，探索段與已用段都看過，不能當成樣本外證據。** 現行名次是「來源數多的先，同分再比 5 日報酬絕對值」。這裡逐一拿掉一個來源或 5 日報酬，看前 5 名贏同池的部分來自哪一項；另外把短線池同一批買進持有 5、10、20 日並列（[#1905](https://github.com/YiCheng0608/stock-lab/issues/1905)，#1314 第 138 項）。定義在算之前核准：[草案 8073824969](https://github.com/YiCheng0608/stock-lab/issues/1905#issuecomment-8073824969)、[決定 8073919854](https://github.com/YiCheng0608/stock-lab/issues/1905#issuecomment-8073919854)。不登記假設、不計入累計、不改正式排序。

### 名次拆解的跑法

```bash
python tools/research/rank_ablation.py --db <研究 DB> --out <新目錄> --lists <evidence/1842> --evidence <evidence> [--jobs 1|2|3] [--segment explore|used] [--pool short_pool|candidate_pool] [--hold 5|10|20]
python tools/research/rank_ablation.py --ranks --db <研究 DB> --out <新目錄> --lists <evidence/1842>
```

- 只讀，拒絕的情況與容器參數同[純量化基線](#純量化基線)。沒有跑驗證段與保留段的選項。`--out` 不是空的就拒絕。`--evidence` 是放 `1697/`、`1875/`、`1896/` 的目錄。
- `--ranks` 只做第一步：重建名次、數前 5 名重疊，不讀 T 之後的價格、不算報酬。
- `--jobs` 在同一個容器裡分幾個程序，輸出逐位元相同。
- 只跑 `--segment used` 時沒有探索段的重疊可讀，會連月營收也算，校正從 11 個變成 12 個，區間會和存證不同。
- **先核對**：四份存證的 `SHA256SUMS`；重建的股票與順序每天都要和 `evidence/1842` 相同；每一格的現行前 5 名與同池要和 `evidence/1697`、`1875`、`1896` 的同一格完全相同。不同就以 exit 3 停下。
- 輸出：`ranks/`（每天每檔的來源與 5 日報酬）、`overlap.json`、`cells/`、`daily/`（每種排法的逐日報酬）、`batch/`（同一批的每一筆）、`summary.md`、`verdict.json`。不含時間（耗時在 `timings.json`）。

### 名次拆解的定義

- **拿掉一個來源**：來源數不算它，其餘鍵不變。只靠它進池的股票留在池裡，排最後。
- **拿掉 5 日報酬**：來源數相同的用固定種子的雜湊排，取 20 種順序的每日報酬平均，不照股票編號，免得帶進別的東西。
- **只改順序**：池的成員、名單日、資金、成交與成本都和現行相同。名次只用 T 日以前的資料。探索段開頭的 5 日報酬與近 240 日高點會讀到 2014-12-05 以前的日線，已用段開頭會讀到驗證段的日線，只當排名的輸入，不算那兩段的損益。
- **差**：現行前 5 名 − 拿掉後的前 5 名，每日配對，實際成交、扣成本。正數是這一項讓前 5 名比較好。理想成交、不扣成本另列，只描述，用來對回[動能差距](#動能差距)的池內排序。
- **不算報酬的排法**：探索段前 5 名重疊 ≥ 90%。那時換掉的每筆要差 3.4 個百分點以上，整體才到 0.34。
- **區間、最小可偵測差距與界線**：算法同[動能差距的定義](#動能差距的定義)，界線是每日 0.34 ÷ K 個百分點。
- **校正**：算報酬的 11 項（短線池 4、候選池 7）一起 95%，Bonferroni。

**結論的條件**（每項一個，只看主看 K，由上往下符合就停）：

1. **有貢獻／是扣分**：探索段兩種區塊的校正後區間都不含 0、平均的絕對值 ≥ 界線，而且已用段平均同方向。
2. **可以排除有意義的差距**：探索段兩種區塊的校正後區間都整個在正負界線之內，而且已用段沒有自己分得出又夠大（同樣用校正後）。
3. **分不出來**：其他全部。

第 2 條和動能差距不同，那裡用沒校正的 95%：這裡有 11 個結論，用沒校正的區間時，至少誤排除一個的機會最多約 24%。沒校正的 95% 區間照列，只描述。

**同一批持有 5、10、20 日**（只描述）：

- 短線池現行前 5 名，只取第 20 根收盤落在段內的共同名單日。三個持有期是同一天、同一檔、同一個 T＋1 開盤買進，買不到的三邊同時沒有。
- 重疊的同一檔全部都算；「不重疊」是同一檔計入後 20 個交易日內不再算，三個持有期用同一條規則。
- 到期日賣不掉就順延到能賣那天的開盤；段末還賣不掉的以最後收盤計價、照扣成本並計數，不排除。
- **每持有一日**＝每筆平均 ÷ K，拆成扣成本前、成本、扣成本後。抱得久，每日成本本來就低，不拆開會把省下的成本看成選股比較好。
- 組合每日報酬與回撤用同一段日曆：第一個買進日到最後一筆 5 日的賣出日。

### 名次拆解的結論

- **短線池：四項都可以排除有意義的差距。** 拿掉任何一個來源或 5 日報酬，前 5 名每日只差 −0.004～+0.025 個百分點，校正後區間都在 ±0.068 之內。所以整塊名次看不出貢獻，不是有加有減剛好抵銷，而是每一項都沒有夠大的作用。
- **候選池：只有「近 240 日高點」分得出貢獻，而且夠大。** 探索段每日 +0.045（校正後 +0.007～+0.084，60 日區塊 +0.004～+0.087）；已用段 +0.040，同方向但區間含 0。分得出來的只有「有它」和「沒有它」的差；前 5 名贏不贏同池，兩種排法都分不出來：現行 − 同池，探索段 +0.030（95% −0.003～+0.064）、已用段 +0.038（−0.037～+0.112）；拿掉近 240 日高點 − 同池，探索段 −0.015（−0.049～+0.019）、已用段 −0.003（−0.060～+0.055）。後一組由 `daily/` 用同一套區間算出，不在 `summary.md`。
- **這不是新的訊號，也不是可以賺錢的證據。** 近高點是 52 週高點效應，H2 已經在用同一個機制。兩段都看過，候選池前 5 名也分不出贏加權指數。CC1 在短線池把創 240 日新高的往前排，沒有通過。所以不能從這裡推出要加重它。
- **候選池其他六項分不出來。** 以現有波動，要 2,915～10,431 個交易日（約 12～43 年）才分得出每筆 0.34 個百分點。這是樣本不夠，不等於沒有作用。
- **月營收沒有算報酬**：拿掉它，前 5 名仍有 92.4%（探索段）、93.4%（已用段）相同。
- **同一批扣成本後，探索段抱得久比較好，大部分是省下的成本。** 探索段每持有一日，10 日比 5 日多 0.097 個百分點，其中 0.068 是成本；20 日比 5 日多 0.129，其中 0.102 是成本。已用段 10 日比 5 日多 0.118（+0.020～+0.217），20 日比 5 日多 0.130，但區間含 0（−0.039～+0.300）。扣成本前的差，兩段只有探索段 10 日對 5 日分得出來（+0.029，+0.006～+0.052），其餘都分不出來。
- **三個持有期都分不出贏同池，對加權指數的平均都是負的**，其中 5 日兩段的區間都在 0 以下。
- 到這裡停：不拿掉兩項以上、不換權重、不切子群、不改正式排序。重開條件在 `tools/research/topic_notes.json`。

| 池 | 主看 K | 拿掉 | 前 5 名重疊（探索段） | 前 5 名重疊（已用段） | 結論 | 理想成交、不扣成本（只描述） | 探索段天數 | 要多少交易日 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 短線池 | 5 | 放量紅 K | 74.0% | 71.6% | 可以排除有意義的差距 | 可以排除有意義的差距 | 1242 | 673 |
| 短線池 | 5 | 20 日突破 | 79.8% | 75.0% | 可以排除有意義的差距 | 可以排除有意義的差距 | 1242 | 550 |
| 短線池 | 5 | 法人買超前 20 | 73.5% | 61.9% | 可以排除有意義的差距 | 可以排除有意義的差距 | 1242 | 628 |
| 短線池 | 5 | 5 日報酬 | 73.3% | 74.1% | 可以排除有意義的差距 | 可以排除有意義的差距 | 1242 | 632 |
| 候選池 | 20 | 重大訊息 | 79.0% | 79.3% | 分不出來 | 分不出來 | 1242 | 3101 |
| 候選池 | 20 | 月營收 | 92.4% | 93.4% | 前 5 名幾乎不變，不算報酬 | — | — | — |
| 候選池 | 20 | 法人買超前 30 | 72.9% | 80.4% | 分不出來 | 分不出來 | 1242 | 10431 |
| 候選池 | 20 | 爆量紅 K | 67.6% | 69.2% | 分不出來 | 分不出來 | 1242 | 4929 |
| 候選池 | 20 | 近 240 日高點 | 72.4% | 74.2% | 有貢獻，分得出而且夠大 | 有貢獻，分得出而且夠大 | 1242 | 10266 |
| 候選池 | 20 | 漲停級漲幅 | 82.7% | 70.8% | 分不出來 | 分不出來 | 1242 | 6367 |
| 候選池 | 20 | 跳空未補 | 85.0% | 75.8% | 分不出來 | 分不出來 | 1242 | 2915 |
| 候選池 | 20 | 5 日報酬 | 69.7% | 71.9% | 分不出來 | 分不出來 | 1242 | 6401 |

### 名次拆解的結果

研究 DB 實跑兩次，輸出（`timings.json`、`run.log` 除外）逐位元相同；1,755 個名單日的股票與順序和 `evidence/1842` 相同，12 格都和 `evidence/1697`、`1875`、`1896` 的同一格完全相同。

- 命令：`python -B tools/research/rank_ablation.py --db /research/stock.db --out /out --lists /evidence/1842 --evidence /evidence --jobs 3`（image `stock-lab-backend:v1.2.152`、研究 volume 唯讀、`--network none --memory 4g`）。
- `tool_commit` `43cb72e448af11089cdc310ba0dd0c564241aa38`；`definitions_sha256` `865af99b4d1e3128b88f4f8b7b59db3489598bddef3a3c34ff1072ecc3b416b7`。
- 研究 DB 最新交易日 2026-11-13，alembic `0086_finmind_institutional`；驗證段沒有輸出。輸出與 `SHA256SUMS` 在 `stock-lab-data/evidence/1905/`（`run1/`、`run2/`），不進 Git；耗時見[研究工具的耗時](../ops/RESEARCH_DB.md#研究工具的耗時與記憶體)。

前 5 名重疊（不看報酬）：

| 段 | 池 | 拿掉 | 前 5 名重疊 | 前 5 名有變的天數 | 名次有變的天數 | 前 5 名裡有這個來源 | 池裡有這個來源 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 放量紅 K | 74.0% | 79.1% | 98.6% | 78.2% | 35.4% |
| 探索段 | 短線池 | 20 日突破 | 79.8% | 64.6% | 88.1% | 71.4% | 25.9% |
| 探索段 | 短線池 | 法人買超前 20 | 73.5% | 79.6% | 96.1% | 75.9% | 72.0% |
| 探索段 | 短線池 | 5 日報酬 | 73.3% | 77.8% | 100.0% | — | — |
| 探索段 | 候選池 | 重大訊息 | 79.0% | 69.4% | 99.4% | 35.4% | 18.3% |
| 探索段 | 候選池 | 月營收 | 92.4% | 21.3% | 24.0% | 16.6% | 14.2% |
| 探索段 | 候選池 | 法人買超前 30 | 72.9% | 82.0% | 100.0% | 46.8% | 46.0% |
| 探索段 | 候選池 | 爆量紅 K | 67.6% | 88.4% | 99.7% | 70.6% | 30.5% |
| 探索段 | 候選池 | 近 240 日高點 | 72.4% | 80.6% | 99.9% | 77.8% | 64.6% |
| 探索段 | 候選池 | 漲停級漲幅 | 82.7% | 57.2% | 80.9% | 36.3% | 10.1% |
| 探索段 | 候選池 | 跳空未補 | 85.0% | 55.6% | 92.8% | 28.9% | 10.4% |
| 探索段 | 候選池 | 5 日報酬 | 69.7% | 82.8% | 100.0% | — | — |
| 已用段 | 短線池 | 放量紅 K | 71.6% | 78.6% | 100.0% | 91.5% | 50.9% |
| 已用段 | 短線池 | 20 日突破 | 75.0% | 74.9% | 96.3% | 86.6% | 37.7% |
| 已用段 | 短線池 | 法人買超前 20 | 61.9% | 89.5% | 100.0% | 70.9% | 50.0% |
| 已用段 | 短線池 | 5 日報酬 | 74.1% | 78.8% | 100.0% | — | — |
| 已用段 | 候選池 | 重大訊息 | 79.3% | 66.9% | 99.8% | 36.5% | 24.7% |
| 已用段 | 候選池 | 月營收 | 93.4% | 20.5% | 25.1% | 20.3% | 18.6% |
| 已用段 | 候選池 | 法人買超前 30 | 80.4% | 67.8% | 100.0% | 36.3% | 33.0% |
| 已用段 | 候選池 | 爆量紅 K | 69.2% | 90.4% | 100.0% | 72.2% | 38.8% |
| 已用段 | 候選池 | 近 240 日高點 | 74.2% | 81.9% | 99.2% | 77.8% | 56.7% |
| 已用段 | 候選池 | 漲停級漲幅 | 70.8% | 84.0% | 98.6% | 70.5% | 33.0% |
| 已用段 | 候選池 | 跳空未補 | 75.8% | 75.4% | 97.5% | 48.7% | 24.6% |
| 已用段 | 候選池 | 5 日報酬 | 71.9% | 81.5% | 100.0% | — | — |

拿掉一項，主看的 K：實際成交、扣成本（每日，百分點）：

| 段 | 池 | K | 拿掉 | 天數 | 現行 − 拿掉後，每日平均 | 95% 區間 | 95% 區間（60 日區塊） | 校正後區間 | 校正後區間（60 日區塊） | 最小可偵測差距 | 最小可偵測差距（校正後） | 界線 | 要多少交易日 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5（主看） | （前 5 名 − 同池） | 1242 | +0.004 | -0.039～+0.047 | -0.039～+0.047 | -0.060～+0.068 | -0.062～+0.070 | 0.062 | 0.082 | 0.068 | 1816 |
| 探索段 | 短線池 | 5（主看） | 放量紅 K | 1242 | +0.007 | -0.019～+0.033 | -0.026～+0.040 | -0.032～+0.046 | -0.044～+0.058 | 0.038 | 0.050 | 0.068 | 673 |
| 探索段 | 短線池 | 5（主看） | 20 日突破 | 1242 | +0.013 | -0.011～+0.037 | -0.013～+0.038 | -0.022～+0.048 | -0.026～+0.052 | 0.034 | 0.045 | 0.068 | 550 |
| 探索段 | 短線池 | 5（主看） | 法人買超前 20 | 1242 | +0.025 | -0.000～+0.051 | +0.001～+0.050 | -0.012～+0.063 | -0.012～+0.063 | 0.036 | 0.048 | 0.068 | 628 |
| 探索段 | 短線池 | 5（主看） | 5 日報酬 | 1242 | -0.004 | -0.030～+0.021 | -0.029～+0.021 | -0.042～+0.033 | -0.042～+0.034 | 0.036 | 0.048 | 0.068 | 632 |
| 探索段 | 候選池 | 20（主看） | （前 5 名 − 同池） | 1242 | +0.030 | -0.003～+0.064 | -0.004～+0.064 | -0.020～+0.081 | -0.022～+0.082 | 0.047 | 0.064 | 0.017 | 17776 |
| 探索段 | 候選池 | 20（主看） | 重大訊息 | 1242 | -0.002 | -0.016～+0.012 | -0.016～+0.012 | -0.023～+0.019 | -0.023～+0.019 | 0.020 | 0.027 | 0.017 | 3101 |
| 探索段 | 候選池 | 20（主看） | 法人買超前 30 | 1242 | +0.010 | -0.015～+0.036 | -0.014～+0.035 | -0.028～+0.049 | -0.027～+0.048 | 0.036 | 0.049 | 0.017 | 10431 |
| 探索段 | 候選池 | 20（主看） | 爆量紅 K | 1242 | +0.002 | -0.016～+0.020 | -0.016～+0.020 | -0.025～+0.028 | -0.025～+0.029 | 0.025 | 0.034 | 0.017 | 4929 |
| 探索段 | 候選池 | 20（主看） | 近 240 日高點 | 1242 | +0.045 | +0.020～+0.071 | +0.019～+0.072 | +0.007～+0.084 | +0.004～+0.087 | 0.036 | 0.049 | 0.017 | 10266 |
| 探索段 | 候選池 | 20（主看） | 漲停級漲幅 | 1242 | +0.001 | -0.019～+0.021 | -0.019～+0.020 | -0.029～+0.031 | -0.029～+0.031 | 0.028 | 0.038 | 0.017 | 6367 |
| 探索段 | 候選池 | 20（主看） | 跳空未補 | 1242 | -0.001 | -0.014～+0.013 | -0.013～+0.012 | -0.021～+0.020 | -0.020～+0.019 | 0.019 | 0.026 | 0.017 | 2915 |
| 探索段 | 候選池 | 20（主看） | 5 日報酬 | 1242 | +0.001 | -0.019～+0.021 | -0.019～+0.022 | -0.029～+0.032 | -0.030～+0.033 | 0.029 | 0.039 | 0.017 | 6401 |
| 已用段 | 短線池 | 5（主看） | （前 5 名 − 同池） | 513 | +0.080 | -0.020～+0.179 | -0.060～+0.219 | -0.072～+0.231 | -0.162～+0.321 | 0.141 | 0.193 | 0.068 | 4114 |
| 已用段 | 短線池 | 5（主看） | 放量紅 K | 513 | -0.004 | -0.066～+0.058 | -0.072～+0.065 | -0.098～+0.091 | -0.123～+0.116 | 0.088 | 0.120 | 0.068 | 1594 |
| 已用段 | 短線池 | 5（主看） | 20 日突破 | 513 | +0.007 | -0.052～+0.065 | -0.072～+0.086 | -0.082～+0.096 | -0.131～+0.144 | 0.083 | 0.113 | 0.068 | 1419 |
| 已用段 | 短線池 | 5（主看） | 法人買超前 20 | 513 | +0.151 | +0.030～+0.273 | -0.018～+0.320 | -0.033～+0.336 | -0.142～+0.445 | 0.172 | 0.235 | 0.068 | 6149 |
| 已用段 | 短線池 | 5（主看） | 5 日報酬 | 513 | +0.013 | -0.049～+0.074 | -0.076～+0.101 | -0.080～+0.106 | -0.141～+0.167 | 0.087 | 0.119 | 0.068 | 1565 |
| 已用段 | 候選池 | 20（主看） | （前 5 名 − 同池） | 513 | +0.038 | -0.037～+0.112 | -0.048～+0.124 | -0.082～+0.158 | -0.111～+0.187 | 0.104 | 0.150 | 0.017 | 39899 |
| 已用段 | 候選池 | 20（主看） | 重大訊息 | 513 | +0.024 | -0.012～+0.060 | -0.019～+0.066 | -0.034～+0.082 | -0.050～+0.097 | 0.050 | 0.072 | 0.017 | 9274 |
| 已用段 | 候選池 | 20（主看） | 法人買超前 30 | 513 | +0.003 | -0.037～+0.043 | -0.042～+0.048 | -0.061～+0.067 | -0.075～+0.081 | 0.056 | 0.080 | 0.017 | 11399 |
| 已用段 | 候選池 | 20（主看） | 爆量紅 K | 513 | +0.003 | -0.039～+0.046 | -0.043～+0.049 | -0.065～+0.072 | -0.076～+0.083 | 0.059 | 0.085 | 0.017 | 12952 |
| 已用段 | 候選池 | 20（主看） | 近 240 日高點 | 513 | +0.040 | -0.002～+0.083 | -0.004～+0.085 | -0.027～+0.108 | -0.036～+0.117 | 0.059 | 0.085 | 0.017 | 12709 |
| 已用段 | 候選池 | 20（主看） | 漲停級漲幅 | 513 | +0.008 | -0.024～+0.041 | -0.025～+0.042 | -0.044～+0.061 | -0.050～+0.067 | 0.045 | 0.065 | 0.017 | 7553 |
| 已用段 | 候選池 | 20（主看） | 跳空未補 | 513 | +0.032 | -0.005～+0.069 | -0.010～+0.073 | -0.028～+0.091 | -0.040～+0.104 | 0.051 | 0.074 | 0.017 | 9733 |
| 已用段 | 候選池 | 20（主看） | 5 日報酬 | 513 | +0.027 | -0.006～+0.060 | -0.011～+0.065 | -0.027～+0.081 | -0.040～+0.094 | 0.047 | 0.067 | 0.017 | 7956 |

其他 K（每日，百分點；只放表，不下結論）：

| 段 | 池 | K | 拿掉 | 現行 − 拿掉後，每日平均 | 95% 區間 | 校正後區間 | 最小可偵測差距 | 最小可偵測差距（校正後） | 界線 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 10 | （前 5 名 − 同池） | +0.006 | -0.024～+0.036 | -0.038～+0.050 | 0.043 | 0.057 | 0.034 |
| 探索段 | 短線池 | 10 | 放量紅 K | -0.001 | -0.018～+0.015 | -0.026～+0.023 | 0.024 | 0.031 | 0.034 |
| 探索段 | 短線池 | 10 | 20 日突破 | +0.001 | -0.016～+0.018 | -0.025～+0.026 | 0.024 | 0.032 | 0.034 |
| 探索段 | 短線池 | 10 | 法人買超前 20 | +0.011 | -0.009～+0.031 | -0.019～+0.041 | 0.029 | 0.039 | 0.034 |
| 探索段 | 短線池 | 10 | 5 日報酬 | -0.003 | -0.020～+0.015 | -0.029～+0.023 | 0.025 | 0.033 | 0.034 |
| 探索段 | 短線池 | 20 | （前 5 名 − 同池） | +0.007 | -0.020～+0.033 | -0.033～+0.047 | 0.038 | 0.051 | 0.017 |
| 探索段 | 短線池 | 20 | 放量紅 K | +0.000 | -0.013～+0.014 | -0.020～+0.021 | 0.019 | 0.026 | 0.017 |
| 探索段 | 短線池 | 20 | 20 日突破 | +0.003 | -0.011～+0.018 | -0.018～+0.025 | 0.020 | 0.027 | 0.017 |
| 探索段 | 短線池 | 20 | 法人買超前 20 | -0.003 | -0.021～+0.014 | -0.030～+0.023 | 0.025 | 0.034 | 0.017 |
| 探索段 | 短線池 | 20 | 5 日報酬 | -0.001 | -0.015～+0.014 | -0.022～+0.021 | 0.020 | 0.027 | 0.017 |
| 探索段 | 候選池 | 5 | （前 5 名 − 同池） | +0.030 | -0.026～+0.085 | -0.052～+0.111 | 0.079 | 0.105 | 0.068 |
| 探索段 | 候選池 | 5 | 重大訊息 | -0.046 | -0.079～-0.014 | -0.094～+0.001 | 0.046 | 0.061 | 0.068 |
| 探索段 | 候選池 | 5 | 法人買超前 30 | +0.022 | -0.017～+0.060 | -0.035～+0.079 | 0.055 | 0.073 | 0.068 |
| 探索段 | 候選池 | 5 | 爆量紅 K | -0.015 | -0.049～+0.020 | -0.066～+0.037 | 0.049 | 0.066 | 0.068 |
| 探索段 | 候選池 | 5 | 近 240 日高點 | +0.065 | +0.024～+0.106 | +0.005～+0.126 | 0.058 | 0.078 | 0.068 |
| 探索段 | 候選池 | 5 | 漲停級漲幅 | -0.002 | -0.029～+0.025 | -0.041～+0.038 | 0.039 | 0.051 | 0.068 |
| 探索段 | 候選池 | 5 | 跳空未補 | -0.024 | -0.056～+0.007 | -0.070～+0.022 | 0.045 | 0.059 | 0.068 |
| 探索段 | 候選池 | 5 | 5 日報酬 | -0.022 | -0.056～+0.011 | -0.072～+0.027 | 0.048 | 0.064 | 0.068 |
| 探索段 | 候選池 | 10 | （前 5 名 − 同池） | +0.056 | +0.016～+0.097 | -0.003～+0.116 | 0.058 | 0.077 | 0.034 |
| 探索段 | 候選池 | 10 | 重大訊息 | -0.007 | -0.027～+0.013 | -0.037～+0.023 | 0.029 | 0.038 | 0.034 |
| 探索段 | 候選池 | 10 | 法人買超前 30 | +0.019 | -0.012～+0.049 | -0.026～+0.064 | 0.044 | 0.058 | 0.034 |
| 探索段 | 候選池 | 10 | 爆量紅 K | -0.006 | -0.032～+0.020 | -0.044～+0.032 | 0.037 | 0.049 | 0.034 |
| 探索段 | 候選池 | 10 | 近 240 日高點 | +0.069 | +0.039～+0.099 | +0.025～+0.113 | 0.043 | 0.057 | 0.034 |
| 探索段 | 候選池 | 10 | 漲停級漲幅 | +0.004 | -0.018～+0.026 | -0.028～+0.037 | 0.031 | 0.042 | 0.034 |
| 探索段 | 候選池 | 10 | 跳空未補 | -0.009 | -0.029～+0.011 | -0.039～+0.021 | 0.029 | 0.038 | 0.034 |
| 探索段 | 候選池 | 10 | 5 日報酬 | +0.008 | -0.016～+0.032 | -0.028～+0.044 | 0.034 | 0.046 | 0.034 |
| 已用段 | 短線池 | 10 | （前 5 名 − 同池） | +0.064 | -0.015～+0.143 | -0.056～+0.184 | 0.112 | 0.153 | 0.034 |
| 已用段 | 短線池 | 10 | 放量紅 K | +0.000 | -0.050～+0.051 | -0.076～+0.076 | 0.071 | 0.097 | 0.034 |
| 已用段 | 短線池 | 10 | 20 日突破 | +0.012 | -0.036～+0.060 | -0.061～+0.084 | 0.068 | 0.092 | 0.034 |
| 已用段 | 短線池 | 10 | 法人買超前 20 | +0.075 | -0.018～+0.167 | -0.066～+0.215 | 0.131 | 0.179 | 0.034 |
| 已用段 | 短線池 | 10 | 5 日報酬 | +0.020 | -0.027～+0.067 | -0.052～+0.091 | 0.067 | 0.091 | 0.034 |
| 已用段 | 短線池 | 20 | （前 5 名 − 同池） | +0.017 | -0.046～+0.080 | -0.085～+0.119 | 0.088 | 0.127 | 0.017 |
| 已用段 | 短線池 | 20 | 放量紅 K | -0.019 | -0.053～+0.016 | -0.074～+0.037 | 0.048 | 0.069 | 0.017 |
| 已用段 | 短線池 | 20 | 20 日突破 | -0.004 | -0.041～+0.033 | -0.064～+0.055 | 0.052 | 0.074 | 0.017 |
| 已用段 | 短線池 | 20 | 法人買超前 20 | +0.007 | -0.075～+0.088 | -0.125～+0.138 | 0.114 | 0.164 | 0.017 |
| 已用段 | 短線池 | 20 | 5 日報酬 | +0.006 | -0.030～+0.041 | -0.051～+0.063 | 0.049 | 0.071 | 0.017 |
| 已用段 | 候選池 | 5 | （前 5 名 − 同池） | +0.073 | -0.028～+0.174 | -0.080～+0.226 | 0.143 | 0.195 | 0.068 |
| 已用段 | 候選池 | 5 | 重大訊息 | +0.019 | -0.044～+0.082 | -0.077～+0.114 | 0.089 | 0.122 | 0.068 |
| 已用段 | 候選池 | 5 | 法人買超前 30 | +0.033 | -0.037～+0.103 | -0.074～+0.139 | 0.099 | 0.136 | 0.068 |
| 已用段 | 候選池 | 5 | 爆量紅 K | -0.020 | -0.107～+0.068 | -0.153～+0.113 | 0.124 | 0.169 | 0.068 |
| 已用段 | 候選池 | 5 | 近 240 日高點 | +0.099 | +0.022～+0.177 | -0.017～+0.216 | 0.109 | 0.149 | 0.068 |
| 已用段 | 候選池 | 5 | 漲停級漲幅 | +0.033 | -0.032～+0.099 | -0.066～+0.133 | 0.093 | 0.127 | 0.068 |
| 已用段 | 候選池 | 5 | 跳空未補 | -0.039 | -0.107～+0.029 | -0.143～+0.065 | 0.097 | 0.132 | 0.068 |
| 已用段 | 候選池 | 5 | 5 日報酬 | +0.036 | -0.031～+0.103 | -0.066～+0.138 | 0.095 | 0.130 | 0.068 |
| 已用段 | 候選池 | 10 | （前 5 名 − 同池） | +0.113 | +0.027～+0.200 | -0.017～+0.244 | 0.122 | 0.166 | 0.034 |
| 已用段 | 候選池 | 10 | 重大訊息 | +0.025 | -0.022～+0.072 | -0.047～+0.096 | 0.067 | 0.091 | 0.034 |
| 已用段 | 候選池 | 10 | 法人買超前 30 | +0.020 | -0.025～+0.065 | -0.048～+0.088 | 0.064 | 0.087 | 0.034 |
| 已用段 | 候選池 | 10 | 爆量紅 K | -0.017 | -0.075～+0.041 | -0.106～+0.072 | 0.083 | 0.113 | 0.034 |
| 已用段 | 候選池 | 10 | 近 240 日高點 | +0.075 | +0.026～+0.125 | +0.000～+0.151 | 0.070 | 0.096 | 0.034 |
| 已用段 | 候選池 | 10 | 漲停級漲幅 | +0.023 | -0.032～+0.077 | -0.060～+0.105 | 0.077 | 0.105 | 0.034 |
| 已用段 | 候選池 | 10 | 跳空未補 | +0.025 | -0.032～+0.082 | -0.061～+0.111 | 0.080 | 0.110 | 0.034 |
| 已用段 | 候選池 | 10 | 5 日報酬 | +0.032 | -0.019～+0.082 | -0.045～+0.108 | 0.071 | 0.097 | 0.034 |

理想成交、不扣成本，主看的 K（只描述；「前 5 名 − 同池」就是[動能差距](#動能差距)裡現行名單的池內排序）：

| 段 | 池 | K | 拿掉 | 現行 − 拿掉後，每日平均 | 95% 區間 | 校正後區間 | 最小可偵測差距 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5（主看） | （前 5 名 − 同池） | +0.003 | -0.040～+0.046 | -0.061～+0.067 | 0.062 |
| 探索段 | 短線池 | 5（主看） | 放量紅 K | +0.006 | -0.020～+0.032 | -0.033～+0.044 | 0.037 |
| 探索段 | 短線池 | 5（主看） | 20 日突破 | +0.012 | -0.012～+0.036 | -0.023～+0.047 | 0.034 |
| 探索段 | 短線池 | 5（主看） | 法人買超前 20 | +0.022 | -0.002～+0.047 | -0.014～+0.059 | 0.035 |
| 探索段 | 短線池 | 5（主看） | 5 日報酬 | -0.005 | -0.030～+0.021 | -0.042～+0.033 | 0.036 |
| 探索段 | 候選池 | 20（主看） | （前 5 名 − 同池） | +0.036 | +0.001～+0.072 | -0.017～+0.090 | 0.050 |
| 探索段 | 候選池 | 20（主看） | 重大訊息 | -0.002 | -0.017～+0.014 | -0.025～+0.021 | 0.022 |
| 探索段 | 候選池 | 20（主看） | 法人買超前 30 | +0.008 | -0.017～+0.034 | -0.030～+0.046 | 0.036 |
| 探索段 | 候選池 | 20（主看） | 爆量紅 K | +0.001 | -0.016～+0.019 | -0.024～+0.027 | 0.024 |
| 探索段 | 候選池 | 20（主看） | 近 240 日高點 | +0.046 | +0.020～+0.072 | +0.007～+0.085 | 0.036 |
| 探索段 | 候選池 | 20（主看） | 漲停級漲幅 | +0.003 | -0.017～+0.022 | -0.027～+0.032 | 0.028 |
| 探索段 | 候選池 | 20（主看） | 跳空未補 | +0.002 | -0.011～+0.016 | -0.018～+0.023 | 0.019 |
| 探索段 | 候選池 | 20（主看） | 5 日報酬 | +0.004 | -0.016～+0.024 | -0.026～+0.034 | 0.028 |
| 已用段 | 短線池 | 5（主看） | （前 5 名 − 同池） | +0.077 | -0.025～+0.179 | -0.077～+0.232 | 0.144 |
| 已用段 | 短線池 | 5（主看） | 放量紅 K | -0.006 | -0.068～+0.055 | -0.100～+0.087 | 0.087 |
| 已用段 | 短線池 | 5（主看） | 20 日突破 | +0.007 | -0.053～+0.066 | -0.084～+0.097 | 0.084 |
| 已用段 | 短線池 | 5（主看） | 法人買超前 20 | +0.142 | +0.023～+0.262 | -0.039～+0.323 | 0.169 |
| 已用段 | 短線池 | 5（主看） | 5 日報酬 | +0.015 | -0.047～+0.076 | -0.078～+0.108 | 0.087 |
| 已用段 | 候選池 | 20（主看） | （前 5 名 − 同池） | +0.049 | -0.027～+0.125 | -0.073～+0.171 | 0.106 |
| 已用段 | 候選池 | 20（主看） | 重大訊息 | +0.027 | -0.009～+0.064 | -0.032～+0.086 | 0.051 |
| 已用段 | 候選池 | 20（主看） | 法人買超前 30 | +0.000 | -0.042～+0.042 | -0.068～+0.068 | 0.059 |
| 已用段 | 候選池 | 20（主看） | 爆量紅 K | +0.002 | -0.036～+0.041 | -0.059～+0.064 | 0.054 |
| 已用段 | 候選池 | 20（主看） | 近 240 日高點 | +0.039 | -0.011～+0.089 | -0.042～+0.120 | 0.070 |
| 已用段 | 候選池 | 20（主看） | 漲停級漲幅 | +0.017 | -0.022～+0.055 | -0.045～+0.078 | 0.053 |
| 已用段 | 候選池 | 20（主看） | 跳空未補 | +0.039 | +0.002～+0.077 | -0.020～+0.099 | 0.052 |
| 已用段 | 候選池 | 20（主看） | 5 日報酬 | +0.028 | -0.006～+0.063 | -0.027～+0.084 | 0.048 |

不同中性順序的範圍與 60／120 日窗在 `summary.md`，只描述。那裡的 60 日窗是歷史報酬，和 [#1695](https://github.com/YiCheng0608/stock-lab/issues/1695) 的 60 日前瞻紀錄是兩回事。

短線池同一批買進，每筆淨報酬：

| 段 | K | 筆數 | 每筆淨報酬 | 每持有一日：扣成本前 | 成本 | 扣成本後 | 勝率 | 尾損 p05 | 最差 5% 平均 | 不重疊筆數 | 每筆淨報酬（不重疊） | ÷ K（不重疊） | 勝率（不重疊） | 尾損 p05（不重疊） | 獨立樣本 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 5（主看） | 6098 | -0.62% | +0.012 | -0.137 | -0.125 | 39.3% | -10.31% | -14.15% | 2631 | -0.64% | -0.127 | 39.0% | -10.02% | 244 |
| 探索段 | 10 | 6098 | -0.28% | +0.041 | -0.069 | -0.028 | 44.1% | -13.34% | -18.27% | 2631 | -0.38% | -0.038 | 43.2% | -13.33% | 122 |
| 探索段 | 20 | 6098 | 0.07% | +0.038 | -0.034 | +0.003 | 44.9% | -17.59% | -23.80% | 2631 | -0.04% | -0.002 | 44.8% | -17.24% | 61 |
| 已用段 | 5（主看） | 2455 | -0.12% | +0.114 | -0.137 | -0.024 | 42.1% | -14.36% | -18.68% | 1344 | -0.51% | -0.101 | 40.3% | -14.34% | 98 |
| 已用段 | 10 | 2455 | 0.97% | +0.166 | -0.069 | +0.097 | 43.7% | -17.94% | -23.70% | 1344 | 0.77% | +0.077 | 43.8% | -17.76% | 49 |
| 已用段 | 20 | 2455 | 2.17% | +0.144 | -0.035 | +0.109 | 45.7% | -23.46% | -29.60% | 1344 | 1.53% | +0.076 | 46.0% | -23.48% | 24 |

同一批對同池、對加權指數與組合：

| 段 | K | 對同池（每筆，百分點） | 95% 區間 | ÷ K | 對加權指數（每筆，百分點） | 95% 區間 | ÷ K | 組合每日報酬 | 組合對同池（每日） | 組合對加權指數（每日） | 組合最大回撤 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 5（主看） | +0.03 | -0.19～+0.25 | +0.006 | -0.74 | -1.07～-0.42 | -0.149 | -0.126 | +0.004 | -0.148 | -81.69% |
| 探索段 | 10 | +0.08 | -0.23～+0.38 | +0.008 | -0.53 | -1.09～+0.02 | -0.053 | -0.029 | +0.007 | -0.051 | -42.90% |
| 探索段 | 20 | +0.13 | -0.39～+0.64 | +0.006 | -0.44 | -1.37～+0.49 | -0.022 | +0.004 | +0.006 | -0.018 | -32.89% |
| 已用段 | 5（主看） | +0.35 | -0.26～+0.95 | +0.070 | -0.91 | -1.75～-0.08 | -0.183 | -0.017 | +0.072 | -0.180 | -43.72% |
| 已用段 | 10 | +0.66 | -0.18～+1.50 | +0.066 | -0.60 | -1.93～+0.73 | -0.060 | +0.103 | +0.065 | -0.060 | -27.72% |
| 已用段 | 20 | +0.48 | -0.72～+1.68 | +0.024 | -0.78 | -3.11～+1.55 | -0.039 | +0.120 | +0.019 | -0.043 | -30.06% |

同一批，10 日、20 日對 5 日，每持有一日的報酬差（百分點）：

| 段 | K | 哪一部分 | 名單日 | 平均 | 95% 區間（40 日區塊） | 95% 區間（60 日區塊） | 最小可偵測差距 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 10 − 5 | 扣成本前的差 | 1223 | +0.029 | +0.006～+0.052 | +0.008～+0.050 | 0.033 |
| 探索段 | 10 − 5 | 成本的差 | 1223 | +0.068 | +0.068～+0.068 | +0.068～+0.068 | 0.000 |
| 探索段 | 10 − 5 | 扣成本後的差 | 1223 | +0.097 | +0.074～+0.120 | +0.076～+0.118 | 0.033 |
| 探索段 | 20 − 5 | 扣成本前的差 | 1223 | +0.027 | -0.012～+0.065 | -0.012～+0.065 | 0.054 |
| 探索段 | 20 − 5 | 成本的差 | 1223 | +0.102 | +0.102～+0.103 | +0.102～+0.103 | 0.000 |
| 探索段 | 20 − 5 | 扣成本後的差 | 1223 | +0.129 | +0.091～+0.167 | +0.091～+0.167 | 0.054 |
| 已用段 | 10 − 5 | 扣成本前的差 | 494 | +0.050 | -0.049～+0.150 | -0.061～+0.162 | 0.139 |
| 已用段 | 10 − 5 | 成本的差 | 494 | +0.068 | +0.067～+0.069 | +0.067～+0.069 | 0.001 |
| 已用段 | 10 − 5 | 扣成本後的差 | 494 | +0.118 | +0.020～+0.217 | +0.007～+0.229 | 0.138 |
| 已用段 | 20 − 5 | 扣成本前的差 | 494 | +0.028 | -0.143～+0.199 | -0.155～+0.211 | 0.239 |
| 已用段 | 20 − 5 | 成本的差 | 494 | +0.102 | +0.101～+0.104 | +0.101～+0.104 | 0.002 |
| 已用段 | 20 − 5 | 扣成本後的差 | 494 | +0.130 | -0.039～+0.300 | -0.051～+0.312 | 0.237 |

同一批排除幾筆與原因：

| 段 | K | 名單日 | 自己還沒到期 | 為了同一批而不用 | 共同名單日 | 應買 | 鎖漲停 | 停牌或沒有日線 | 已下市 | 買進 | 延後賣 | 下市後以最後收盤賣 | 段末還賣不掉、以最後收盤計價 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 5（主看） | 1242 | 4 | 15 | 1223 | 6115 | 14 | 3 | 0 | 6098 | 6 | 2 | 0 |
| 探索段 | 10 | 1242 | 9 | 10 | 1223 | 6115 | 14 | 3 | 0 | 6098 | 16 | 3 | 0 |
| 探索段 | 20 | 1242 | 19 | 0 | 1223 | 6115 | 14 | 3 | 0 | 6098 | 19 | 4 | 0 |
| 已用段 | 5（主看） | 513 | 4 | 15 | 494 | 2470 | 15 | 0 | 0 | 2455 | 10 | 0 | 0 |
| 已用段 | 10 | 513 | 9 | 10 | 494 | 2470 | 15 | 0 | 0 | 2455 | 9 | 0 | 0 |
| 已用段 | 20 | 513 | 19 | 0 | 494 | 2470 | 15 | 0 | 0 | 2455 | 9 | 3 | 0 |

各自全部的樣本（不是同一批；每筆統計只算同一檔的第一筆，和 `evidence/1697`、`1875`、`1896` 核對相同）：

| 段 | 池 | K | 名單日 | 獨立樣本 | 買進 | 第一筆的筆數 | 淨期望 | 勝率 | 尾損 p05 | 最大回撤 | 組合每日報酬 | 對同池（每日） | t | 對加權指數（每日） | t |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5（主看） | 1238 | 247 | 6173 | 3398 | -0.59% | 38.9% | -10.17% | -81.69% | -0.124 | +0.004 | 0.19 | -0.148 | -4.31 |
| 探索段 | 短線池 | 10 | 1233 | 123 | 6148 | 2925 | -0.37% | 43.1% | -13.47% | -42.90% | -0.029 | +0.006 | 0.34 | -0.053 | -1.80 |
| 探索段 | 短線池 | 20 | 1223 | 61 | 6098 | 2350 | -0.01% | 44.9% | -17.28% | -32.89% | +0.005 | +0.007 | 0.49 | -0.020 | -0.74 |
| 探索段 | 候選池 | 5 | 1238 | 247 | 6103 | 4016 | -0.51% | 41.3% | -12.36% | -79.93% | -0.100 | +0.030 | 1.23 | -0.125 | -3.13 |
| 探索段 | 候選池 | 10 | 1233 | 123 | 6078 | 3765 | 0.01% | 43.7% | -15.56% | -38.07% | +0.036 | +0.056 | 3.07 | +0.011 | 0.32 |
| 探索段 | 候選池 | 20（主看） | 1223 | 61 | 6029 | 3424 | 0.32% | 45.2% | -19.92% | -34.38% | +0.039 | +0.030 | 2.05 | +0.014 | 0.46 |
| 已用段 | 短線池 | 5（主看） | 509 | 101 | 2530 | 1599 | -0.44% | 40.8% | -14.06% | -43.72% | -0.024 | +0.080 | 1.86 | -0.169 | -2.31 |
| 已用段 | 短線池 | 10 | 504 | 50 | 2505 | 1459 | 0.72% | 43.2% | -17.74% | -27.72% | +0.083 | +0.064 | 2.01 | -0.062 | -0.96 |
| 已用段 | 短線池 | 20 | 494 | 24 | 2455 | 1297 | 1.60% | 45.8% | -23.81% | -30.06% | +0.096 | +0.017 | 0.75 | -0.049 | -0.86 |
| 已用段 | 候選池 | 5 | 509 | 101 | 2479 | 1741 | -0.31% | 42.4% | -15.69% | -52.75% | -0.041 | +0.073 | 1.53 | -0.187 | -2.18 |
| 已用段 | 候選池 | 10 | 504 | 50 | 2454 | 1618 | 1.14% | 44.4% | -20.45% | -40.31% | +0.135 | +0.113 | 3.02 | -0.010 | -0.13 |
| 已用段 | 候選池 | 20（主看） | 494 | 24 | 2404 | 1474 | 1.72% | 43.5% | -26.02% | -42.96% | +0.111 | +0.038 | 1.36 | -0.034 | -0.49 |

### 名次拆解的限制

- **不是盲的**：前 5 名 − 同池的每日平均與區間（#1896）、短線池各持有期的報酬（#1697、#1832）先前都看過。沒看過的是拿掉任何一項之後的報酬，與同一批的並列。
- **不能相加**：各項一起決定名次，拿掉一項的差加起來不等於前 5 名贏同池的部分。
- **「有貢獻」只說它在現行名次裡的作用**，不是照它買會賺。
- **候選池幾乎不可能得到「可以排除」**：界線每日只有 0.017，就算真的沒差，區間也比界線寬。
- **已用段短線池的法人買超**：每日 +0.151，20 日區塊的 95% 區間不含 0，但 60 日區塊與校正後都含 0。已用段只有 513 天，只用來否決，不下結論。
- 其餘限制同[輸出與指標](#輸出與指標)的「限制」與[動能差距的限制](#動能差距的限制)。
- 候選池第 6 名以後的來源與名次，在剛好等於門檻或剛好同分時，會受名單日之後的還原係數影響最後一位元；抽查的 40 天裡，池成員與前 5 名都沒有因此改變（[截尾一致性稽核](#截尾稽核的結論)）。

## 買賣時點

**只列不判，探索段與已用段都看過，不能當成樣本外證據。** 同一份名單，只換買賣的時點：隔天開盤或收盤買，第 K 根收盤或下一根開盤賣（[#1909](https://github.com/YiCheng0608/stock-lab/issues/1909)，#1314 第 140 項）。定義在算之前核准：[草案 8074738889](https://github.com/YiCheng0608/stock-lab/issues/1909#issuecomment-8074738889)、[決定 8074761375](https://github.com/YiCheng0608/stock-lab/issues/1909#issuecomment-8074761375)。不登記假設、不計入累計、不改正式名單、08:45 通知與進場規則。

### 買賣時點的跑法

```bash
python tools/research/trade_timing.py inventory --db <研究 DB> --out <新目錄> --lists <evidence/1842>
python tools/research/trade_timing.py run --db <研究 DB> --out <新目錄> --lists <evidence/1842> --evidence <evidence/1697> [--segment explore|used] [--pool short_pool|candidate_pool]
```

- 只讀，拒絕的情況與容器參數同[純量化基線](#純量化基線)。沒有跑驗證段與保留段的選項。`--out` 不是空的就拒絕。
- `inventory` 只數買不到、賣不掉的筆數，不輸出價格與報酬。
- **先核對**：現行那一格要和 `evidence/1697`、`evidence/1842` 的同一格完全相同，再逐筆和引擎的報酬比；不同就以 exit 3 停下。
- 輸出：`cells/`、`daily/`（每個名單日的差）、`trades/`（前 5 名逐筆）、`summary.md`、`verdict.json`。不含時間（耗時在 `timings.json`），重跑逐位元相同。

### 買賣時點的定義

| 時點 | 買 | 賣 |
| --- | --- | --- |
| 現行 | T＋1 開盤 | 第 K 根收盤 |
| 甲 | T＋1 收盤 | 第 K 根收盤 |
| 乙 | T＋1 開盤 | 第 K＋1 根開盤 |
| 丙 | T＋1 收盤 | 第 K＋1 根開盤 |

- **名單**：重建池的前 5 名，短線池 K＝5、候選池 K＝20，讀 `evidence/1842` 存下的名單。四種時點用同一批名單日，第 K＋1 根也要在段內，所以比現行的那一格少一個名單日。
- **買不到**：停牌、沒有日線、缺開盤或收盤價、一字鎖漲停，四種都買不到；收盤等於漲停價時，甲、丙也買不到。
- **賣不掉**：那一根停牌、沒有日線或一字鎖跌停，順延到下一個能賣的開盤，規則同引擎。
- **每筆差**：換時點的淨報酬減現行的淨報酬，分母是全部應買的前 5 名。買不到是現金，報酬 0；到段末沒賣掉的排除並計數。同一檔重疊持有照算；勝率與淨期望只算第一筆，同[持有期網格](#持有期網格)。
- **減同池**：同池全部用同一種時點、同一個名單日算同樣的差，再相減，看是不是這幾檔特有的。同池如果固定用現行時點，相減時會抵銷，結果就等於絕對的差。
- **統計單位是名單日**：先平均當天的前 5 名，再對名單日平均。區間沿用[動能差距](#動能差距的定義)的區塊標準誤，區塊 max(20, 2K) 個名單日，另用 60 日再算一次。
- **校正**：主看甲、乙 × 兩個池共 4 個結論，共用 5%，每個用 98.75% 區間；最小可偵測差距用同一個水準、檢定力 80%。丙大約是甲加乙，只描述。
- **成本與界線**：四種都用來回 68.5 bps。界線是每筆 0.34 個百分點，單位已經是每筆，不除以 K。
- **組合層級不做**：四種都是每個子帳戶每 K 天買賣一輪。

**結論的條件**（看絕對的差、校正後的區間，由上往下符合就停）：

1. **分得出而且夠大**：探索段兩種區塊都不含 0、平均的絕對值 ≥ 界線，已用段平均同方向，而且去掉差距最大的 1% 名單日（依絕對值）後還是同方向。
2. **可以排除有意義的差距**：探索段兩種區塊都整個落在正負界線之內，而且已用段沒有自己分得出又夠大。
3. **分得出方向，平均不到界線**：探索段兩種區塊都不含 0，已用段與去掉 1% 後都同方向。
4. **分不出來**：其他全部。

「方向分不分得出」另列一欄，條件同第 3 項。只有第 1 種而且差是正的，才提案改規則。

### 買賣時點的結論

- **不建議改買賣時點。** 四個主看的結論都不是「分得出而且夠大」。每筆差（探索段／已用段，百分點）：
  - 短線池：隔天收盤買（甲）+0.25／+0.24，下一根開盤賣（乙）+0.31／+0.46；
  - 候選池：甲 −0.26／−0.29，乙 +0.32／+0.52。
- **乙的方向很穩，但平均差一點到界線**。兩個池、兩段、每一年都是正的，探索段兩種區塊的區間都不含 0。探索段平均 0.31、0.32，界線是 0.34；區間上緣超過 0.34，所以真正的差可能到、也可能不到。界線是事先定的，不因為只差一點就改。
- **乙多半不是選股的功勞**：同池全部也有 +0.23～+0.42。減掉同池後，探索段只剩 +0.08（短線池）、+0.05（候選池），可以排除有意義的差距。多抱一晚也多承擔一晚的漲跌。
- **甲在短線池分得出是正的，但平均不到界線。**
- **甲在候選池平均是負的，但分不出來**。探索段校正後區間是 −0.68～+0.16，去掉差距最大的 1% 名單日後平均是 −0.00；已用段是 −2.20～+1.62，去掉後是 +0.09。
  - 平均是負的，是因為買得到的那些讓每筆差多 0.52、1.18，漏掉收盤漲停的卻少 0.78、1.46。
  - 漏掉的只占應買的 6.4%、14.8%，照現行買平均賺 12.04%、9.92%。
- **候選池的甲減掉同池後，探索段是負的而且夠大**（−0.36），只描述。已用段是 −0.00，幾乎沒有方向，不能多說。
- **丙在短線池是 +0.55／+0.63，達到第 1 種的條件，但事先寫明只描述**，不拿來提案。它的淨期望也只從 −0.59%、−0.44% 變成 −0.05%、+0.27%。
- 到這裡停：不試別的 K、名次、分批，也不降低界線。重開條件在 `tools/research/topic_notes.json`。

| 池 | K | 時點 | 結論（絕對的差） | 方向分不分得出 | 減同池（只描述） | 探索段每筆差 | 已用段每筆差 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 短線池 | 5 | 甲 | 分得出方向，平均不到界線 | 分得出 | 可以排除有意義的差距 | +0.25 | +0.24 |
| 短線池 | 5 | 乙 | 分得出方向，平均不到界線 | 分得出 | 可以排除有意義的差距 | +0.31 | +0.46 |
| 短線池 | 5 | 丙（只描述） | 分得出而且夠大 | 分得出 | 可以排除有意義的差距 | +0.55 | +0.63 |
| 候選池 | 20 | 甲 | 分不出來 | 分不出 | 分得出而且夠大 | -0.26 | -0.29 |
| 候選池 | 20 | 乙 | 分得出方向，平均不到界線 | 分得出 | 可以排除有意義的差距 | +0.32 | +0.52 |
| 候選池 | 20 | 丙（只描述） | 分不出來 | 分不出 | 分不出來 | +0.04 | +0.12 |

### 買賣時點的結果

研究 DB 實跑兩次，輸出（`timings.json`、`run.log` 除外）逐位元相同；四格的現行都和 `evidence/1697`、`evidence/1842` 的同一格完全相同。

- 命令：`python -B tools/research/trade_timing.py run --db /research/stock.db --out /out --lists /evidence/1842 --evidence /evidence/1697`（image `stock-lab-backend:v1.2.152`、研究 volume 唯讀、`--network none --memory 4g`）。
- `tool_commit` `909a37135e695b2903f5244c277c2f9b447ace44`；`definitions_sha256` `57d5fd44bae8c3ca6647a9fb9b6abb6def7c205557f49e0b361af2d3b4c3db85`。
- 研究 DB 最新交易日 2026-11-13，alembic `0086_finmind_institutional`；驗證段沒有讀報酬。輸出與 `SHA256SUMS` 在 `stock-lab-data/evidence/1909/`（`run1/`、`run2/`、`inventory/`），不進 Git；耗時見[研究工具的耗時](../ops/RESEARCH_DB.md#研究工具的耗時與記憶體)。

成交與每筆：

| 段 | 池 | 時點 | 應買 | 買進 | 成交率 | 沒買到：一字鎖漲停／收盤在漲停價／不能買 | 順延賣出 | 段末沒賣掉 | 筆數（第一筆） | 勝率 | 淨期望 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 現行 | 6185 | 6168 | 99.7% | 14／0／3 | 6 | 0 | 3395 | 38.9% | -0.59% |
| 探索段 | 短線池 | 甲 | 6185 | 5984 | 96.8% | 14／184／3 | 5 | 0 | 3385 | 40.9% | -0.37% |
| 探索段 | 短線池 | 乙 | 6185 | 6168 | 99.7% | 14／0／3 | 6 | 0 | 3395 | 42.2% | -0.29% |
| 探索段 | 短線池 | 丙 | 6185 | 5984 | 96.8% | 14／184／3 | 6 | 0 | 3385 | 43.2% | -0.05% |
| 探索段 | 候選池 | 現行 | 6110 | 6024 | 98.6% | 82／0／4 | 32 | 0 | 3419 | 45.2% | 0.32% |
| 探索段 | 候選池 | 甲 | 6110 | 5630 | 92.1% | 82／394／4 | 29 | 0 | 3404 | 44.6% | 0.34% |
| 探索段 | 候選池 | 乙 | 6110 | 6024 | 98.6% | 82／0／4 | 29 | 0 | 3419 | 46.2% | 0.63% |
| 探索段 | 候選池 | 丙 | 6110 | 5630 | 92.1% | 82／394／4 | 26 | 0 | 3404 | 45.6% | 0.62% |
| 已用段 | 短線池 | 現行 | 2540 | 2525 | 99.4% | 15／0／0 | 10 | 0 | 1597 | 40.7% | -0.44% |
| 已用段 | 短線池 | 甲 | 2540 | 2295 | 90.4% | 15／230／0 | 8 | 0 | 1562 | 42.3% | -0.17% |
| 已用段 | 短線池 | 乙 | 2540 | 2525 | 99.4% | 15／0／0 | 10 | 0 | 1597 | 42.9% | -0.02% |
| 已用段 | 短線池 | 丙 | 2540 | 2295 | 90.4% | 15／230／0 | 7 | 0 | 1562 | 44.6% | 0.27% |
| 已用段 | 候選池 | 現行 | 2465 | 2399 | 97.3% | 64／0／2 | 10 | 0 | 1469 | 43.4% | 1.72% |
| 已用段 | 候選池 | 甲 | 2465 | 2035 | 82.6% | 64／364／2 | 9 | 0 | 1423 | 43.9% | 1.98% |
| 已用段 | 候選池 | 乙 | 2465 | 2399 | 97.3% | 64／0／2 | 10 | 0 | 1469 | 44.8% | 2.26% |
| 已用段 | 候選池 | 丙 | 2465 | 2035 | 82.6% | 64／364／2 | 10 | 0 | 1423 | 45.5% | 2.50% |

和現行的每筆差（百分點），以名單日為單位：

| 段 | 池 | 時點 | 差 | 名單日 | 平均 | 95% 區間 | 校正後區間 | 校正後區間（60 日區塊） | 最小可偵測差距 | 去掉差距最大的 1% 名單日 | 比現行好的名單日 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 甲 | 絕對 | 1237 | +0.25 | +0.13～+0.37 | +0.09～+0.40 | +0.10～+0.39 | 0.20 | +0.33 | 59.5% |
| 探索段 | 短線池 | 甲 | 減同池 | 1237 | +0.07 | -0.02～+0.16 | -0.04～+0.19 | -0.03～+0.18 | 0.16 | +0.14 | 55.6% |
| 探索段 | 短線池 | 乙 | 絕對 | 1237 | +0.31 | +0.26～+0.37 | +0.24～+0.39 | +0.22～+0.41 | 0.10 | +0.32 | 71.3% |
| 探索段 | 短線池 | 乙 | 減同池 | 1237 | +0.08 | +0.06～+0.11 | +0.05～+0.12 | +0.05～+0.12 | 0.05 | +0.08 | 56.6% |
| 探索段 | 短線池 | 丙 | 絕對 | 1237 | +0.55 | +0.42～+0.68 | +0.38～+0.72 | +0.38～+0.73 | 0.23 | +0.62 | 64.1% |
| 探索段 | 短線池 | 丙 | 減同池 | 1237 | +0.15 | +0.06～+0.25 | +0.03～+0.28 | +0.04～+0.27 | 0.17 | +0.22 | 58.1% |
| 探索段 | 候選池 | 甲 | 絕對 | 1222 | -0.26 | -0.58～+0.06 | -0.68～+0.16 | -0.66～+0.14 | 0.55 | -0.00 | 54.3% |
| 探索段 | 候選池 | 甲 | 減同池 | 1222 | -0.36 | -0.62～-0.11 | -0.69～-0.03 | -0.69～-0.03 | 0.44 | -0.15 | 51.4% |
| 探索段 | 候選池 | 乙 | 絕對 | 1222 | +0.32 | +0.26～+0.39 | +0.24～+0.40 | +0.24～+0.41 | 0.11 | +0.34 | 70.1% |
| 探索段 | 候選池 | 乙 | 減同池 | 1222 | +0.05 | +0.00～+0.09 | -0.01～+0.10 | -0.01～+0.10 | 0.08 | +0.06 | 51.9% |
| 探索段 | 候選池 | 丙 | 絕對 | 1222 | +0.04 | -0.27～+0.34 | -0.36～+0.43 | -0.33～+0.40 | 0.52 | +0.29 | 59.5% |
| 探索段 | 候選池 | 丙 | 減同池 | 1222 | -0.33 | -0.58～-0.09 | -0.65～-0.01 | -0.64～-0.02 | 0.42 | -0.13 | 52.6% |
| 已用段 | 短線池 | 甲 | 絕對 | 508 | +0.24 | -0.10～+0.59 | -0.21～+0.69 | -0.22～+0.71 | 0.59 | +0.34 | 57.1% |
| 已用段 | 短線池 | 甲 | 減同池 | 508 | +0.02 | -0.21～+0.25 | -0.29～+0.32 | -0.38～+0.41 | 0.40 | +0.13 | 55.3% |
| 已用段 | 短線池 | 乙 | 絕對 | 508 | +0.46 | +0.29～+0.62 | +0.24～+0.67 | +0.19～+0.72 | 0.28 | +0.54 | 70.1% |
| 已用段 | 短線池 | 乙 | 減同池 | 508 | +0.14 | +0.03～+0.24 | +0.00～+0.27 | +0.00～+0.27 | 0.18 | +0.14 | 56.5% |
| 已用段 | 短線池 | 丙 | 絕對 | 508 | +0.63 | +0.24～+1.02 | +0.11～+1.15 | +0.06～+1.20 | 0.68 | +0.79 | 59.8% |
| 已用段 | 短線池 | 丙 | 減同池 | 508 | +0.11 | -0.16～+0.38 | -0.24～+0.46 | -0.35～+0.56 | 0.46 | +0.23 | 54.1% |
| 已用段 | 候選池 | 甲 | 絕對 | 493 | -0.29 | -1.70～+1.12 | -2.20～+1.62 | -2.67～+2.10 | 2.47 | +0.09 | 62.3% |
| 已用段 | 候選池 | 甲 | 減同池 | 493 | -0.00 | -0.79～+0.78 | -1.07～+1.06 | -1.34～+1.34 | 1.38 | +0.32 | 59.0% |
| 已用段 | 候選池 | 乙 | 絕對 | 493 | +0.52 | +0.29～+0.76 | +0.20～+0.84 | +0.17～+0.87 | 0.41 | +0.64 | 70.6% |
| 已用段 | 候選池 | 乙 | 減同池 | 493 | +0.10 | -0.00～+0.21 | -0.04～+0.24 | -0.04～+0.24 | 0.18 | +0.09 | 52.1% |
| 已用段 | 候選池 | 丙 | 絕對 | 493 | +0.12 | -1.19～+1.43 | -1.66～+1.90 | -2.08～+2.32 | 2.30 | +0.50 | 64.9% |
| 已用段 | 候選池 | 丙 | 減同池 | 493 | +0.05 | -0.72～+0.82 | -1.00～+1.09 | -1.28～+1.38 | 1.35 | +0.37 | 58.0% |

逐筆拆帳（百分點）。「其中買到的」加「其中沒買到的」等於每筆差；「如果收盤買得到」是假設，做不到：

| 段 | 池 | 時點 | 計入筆數 | 每筆差 | 其中買到的 | 其中沒買到的 | 買到的比現行好的比例 | 沒買到筆數 | 沒買到的照現行買 | 沒買到的如果收盤買得到 | 同池全部的差 | 減同池其餘 | 去掉現行賣在跌停價的（筆數） |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 甲 | 6185 | +0.25 | +0.45 | -0.21 | 57.0% | 184 | 6.94% | 0.52% | +0.17 | +0.09 | +0.25（40） |
| 探索段 | 短線池 | 乙 | 6185 | +0.31 | +0.31 | +0.00 | 56.0% | 0 | — | — | +0.23 | +0.10 | +0.33（40） |
| 探索段 | 短線池 | 丙 | 6185 | +0.55 | +0.76 | -0.21 | 61.7% | 184 | 6.94% | 0.86% | +0.40 | +0.19 | +0.57（40） |
| 探索段 | 候選池 | 甲 | 6110 | -0.26 | +0.52 | -0.78 | 56.5% | 394 | 12.04% | 6.43% | +0.10 | -0.41 | -0.25（69） |
| 探索段 | 候選池 | 乙 | 6110 | +0.32 | +0.32 | +0.00 | 54.9% | 0 | — | — | +0.28 | +0.05 | +0.35（69） |
| 探索段 | 候選池 | 丙 | 6110 | +0.04 | +0.81 | -0.78 | 61.3% | 394 | 12.04% | 6.90% | +0.37 | -0.38 | +0.07（69） |
| 已用段 | 短線池 | 甲 | 2540 | +0.24 | +1.00 | -0.76 | 59.5% | 230 | 8.40% | 2.47% | +0.23 | +0.02 | +0.23（38） |
| 已用段 | 短線池 | 乙 | 2540 | +0.46 | +0.46 | +0.00 | 56.3% | 0 | — | — | +0.32 | +0.16 | +0.50（38） |
| 已用段 | 短線池 | 丙 | 2540 | +0.63 | +1.39 | -0.76 | 64.6% | 230 | 8.40% | 3.21% | +0.52 | +0.13 | +0.64（38） |
| 已用段 | 候選池 | 甲 | 2465 | -0.29 | +1.18 | -1.46 | 61.0% | 364 | 9.92% | 4.68% | -0.29 | -0.00 | -0.07（42） |
| 已用段 | 候選池 | 乙 | 2465 | +0.52 | +0.52 | +0.00 | 57.9% | 0 | — | — | +0.42 | +0.12 | +0.56（42） |
| 已用段 | 候選池 | 丙 | 2465 | +0.12 | +1.59 | -1.46 | 64.9% | 364 | 9.92% | 5.43% | +0.07 | +0.05 | +0.36（42） |

逐年的每筆差（百分點），只算描述：

| 段 | 池 | 年 | 名單日 | 甲：絕對 | 甲：減同池 | 乙：絕對 | 乙：減同池 | 丙：絕對 | 丙：減同池 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 2014 | 20 | +0.28 | -0.04 | +0.26 | -0.01 | +0.57 | -0.03 |
| 探索段 | 短線池 | 2015 | 244 | +0.34 | +0.06 | +0.39 | +0.13 | +0.70 | +0.18 |
| 探索段 | 短線池 | 2016 | 244 | +0.32 | +0.20 | +0.26 | +0.07 | +0.58 | +0.27 |
| 探索段 | 短線池 | 2017 | 246 | +0.23 | +0.03 | +0.48 | +0.13 | +0.69 | +0.16 |
| 探索段 | 短線池 | 2018 | 247 | +0.28 | +0.09 | +0.17 | +0.03 | +0.44 | +0.11 |
| 探索段 | 短線池 | 2019 | 236 | +0.06 | -0.01 | +0.27 | +0.07 | +0.33 | +0.06 |
| 探索段 | 候選池 | 2014 | 20 | -0.29 | -0.46 | +0.48 | +0.21 | +0.10 | -0.35 |
| 探索段 | 候選池 | 2015 | 244 | -0.18 | -0.36 | +0.29 | +0.03 | +0.08 | -0.35 |
| 探索段 | 候選池 | 2016 | 244 | -0.13 | -0.28 | +0.36 | +0.07 | +0.19 | -0.23 |
| 探索段 | 候選池 | 2017 | 246 | -0.40 | -0.44 | +0.39 | +0.01 | -0.04 | -0.44 |
| 探索段 | 候選池 | 2018 | 247 | -0.29 | -0.33 | +0.32 | +0.07 | -0.01 | -0.28 |
| 探索段 | 候選池 | 2019 | 221 | -0.29 | -0.39 | +0.25 | +0.04 | -0.04 | -0.35 |
| 已用段 | 短線池 | 2024 | 63 | +0.25 | -0.05 | +0.24 | +0.08 | +0.43 | -0.02 |
| 已用段 | 短線池 | 2025 | 243 | +0.45 | +0.27 | +0.48 | +0.20 | +0.88 | +0.43 |
| 已用段 | 短線池 | 2026 | 202 | -0.02 | -0.27 | +0.49 | +0.08 | +0.39 | -0.23 |
| 已用段 | 候選池 | 2024 | 63 | +1.21 | +0.65 | +0.52 | +0.28 | +1.69 | +0.90 |
| 已用段 | 候選池 | 2025 | 243 | +0.24 | +0.39 | +0.51 | +0.10 | +0.63 | +0.42 |
| 已用段 | 候選池 | 2026 | 187 | -1.47 | -0.73 | +0.54 | +0.04 | -1.07 | -0.73 |

### 買賣時點的限制

- **不是盲的**：隔天盤中的平均報酬在 #1697 已公開，#1874 也公開過前 5 名平均開高，所以甲的方向大致知道，乙的方向也不完全是盲的。沒看過的是扣掉買不到的之後、第 K＋1 根開盤與區間。
- **收盤等於漲停價一律算買不到**，對甲、丙偏保守；日線看不到收盤那一盤的委託量，不知道實際排不排得到。
- **成交是假設**：開盤與收盤都當作用集合競價的價格成交，加單邊 5 bps 滑價，看不到自己的單會不會推動價格。換時點那一邊每多 1 bp 滑價，好處約少 0.01 個百分點。
- **現行賣在跌停價的照引擎算賣得掉**，實際可能賣不掉；去掉這些之後乙的差略大（拆帳表最右欄）。
- **持有時間不同**：甲少一個盤中，乙多一晚，承擔的大盤漲跌不同，這裡沒有扣掉大盤。
- **看不到最大回撤的差別**，因為沒有做組合層級。
- 已用段只有約 500 個名單日，候選池的甲區間很寬（−2.20～+1.62），所以只用來否決。2014、2024、2026 都不滿一年。
- 重建池的限制同[輸出與指標](#輸出與指標)。

## 簡單規則基準

**只列不判，探索段與已用段都看過，不能當成樣本外證據。** 在現行名單、簡單動能、同池等權與加權指數旁邊，再放兩條事先寫死的簡單規則：5 日反轉與 60 日低波動，用同樣的名單日、資金、成交條件與成本並列（[#1917](https://github.com/YiCheng0608/stock-lab/issues/1917)，#1314 第 142 項）。定義在算之前核准：[草案 8092534586](https://github.com/YiCheng0608/stock-lab/issues/1917#issuecomment-8092534586)、[決定 8092613208](https://github.com/YiCheng0608/stock-lab/issues/1917#issuecomment-8092613208)。

**兩條都只拿來對照，不是新策略**：和登記過的 V2（反轉）、V1（低波動）是同一個機制，兩個在探索段都沒有通過。不登記假設、不計入累計、不改正式名單。

### 簡單規則基準的跑法

```bash
python tools/research/simple_baselines.py --db <研究 DB> --out <新目錄> --lists <evidence/1842> --evidence <evidence> [--jobs 1|2|3] [--segment explore|used] [--pool short_pool|candidate_pool] [--hold 5|10|20]
python tools/research/simple_baselines.py --ranks --db <研究 DB> --out <新目錄> --lists <evidence/1842> --evidence <evidence>
```

- 只讀，拒絕的情況與容器參數同[純量化基線](#純量化基線)。沒有跑驗證段與保留段的選項，也沒有改動能與規則定義的選項。`--out` 不是空的就拒絕。`--evidence` 是放 `1875/`、`1905/` 的目錄。
- `--ranks` 只排名單與盤點，不讀 T 之後的價格、不算報酬。
- **先核對**：三份存證的 `SHA256SUMS`；重算的動能名單，以及每一格的現行、動能、同池都要和 `evidence/1875` 完全相同；短線池現行名單的同一批要和 `evidence/1905` 逐筆相同。不同就以 exit 3 停下。
- 輸出：`lists/`、`inventory.json`、`cells/`、`daily/`（每個對象的逐日報酬）、`batch/`（同一批的每一筆）、`summary.md`、`verdict.json`。不含時間（耗時在 `timings.json`），重跑逐位元相同。

### 簡單規則基準的定義

| | 5 日反轉 | 60 日低波動 |
| --- | --- | --- |
| 公式 | 還原收盤 T ÷ T−5 − 1，小者先 | `round5_research.vol_60`：近 60 個日報酬的樣本標準差，小者先 |
| 缺值，不排、依原因計數 | T 停牌或沒有收盤；不足 6 根；T−5 停牌或缺值 | T 停牌或沒有收盤；不足 61 根；61 根內有停牌或缺值 |
| 文獻 | Lehmann 1990、Jegadeesh 1990 | Blitz & van Vliet 2007、Ang et al. 2006 |
| 和原登記差在哪 | V2 看 20 日報酬、只取成交金額前 150 名、買 20 檔抱 20 日 | V1 的公式相同，母體是均量 1,000 張以上，買 20 檔抱 20 日 |

- **從哪裡選、同分、成交與成本**：照[四方比較的定義](#四方比較的定義)。從每個池自己的流動母體選前 5 名，不是從池裡重排；同分用日期加代號的雜湊；T＋1 開盤買、第 K 根收盤賣，來回 68.5 bps。每條只有一個定義，沒有掃參數。
- **下結論的差**：只有短線池 K＝5 的「現行前 5 名 − 規則前 5 名」，每日配對、實際成交、扣成本。其他對象、持有期與候選池都只描述。
- **區間、最小可偵測差距與界線**：算法同[動能差距的定義](#動能差距的定義)，界線是每日 0.34 ÷ K 個百分點。
- **校正**：3 個比較一起 95%（Bonferroni），包含 #1896 做過的「現行 − 簡單動能」。那一個在這裡只描述，類別照 #1896。

**結論的條件**（兩條規則各一個，由上往下符合就停）：

1. **分得出而且夠大**：探索段兩種區塊的校正後區間都不含 0、平均的絕對值 ≥ 界線，而且已用段平均同方向。
2. **可以排除有意義的差距**：探索段兩種區塊的校正後區間都整個在正負界線之內，而且已用段沒有自己分得出又夠大。
3. **分不出來**：其他全部。校正後兩種區塊的區間都不含 0、卻沒有符合第 1 條時，另外寫「方向分得出，不能說夠大」。

**同一批持有 5、10、20 日**（只描述）：取法照[名次拆解的定義](#名次拆解的定義)，兩個池、四種前 5 名各自一批；對同池比的是同一天、同一個持有期的整個池。子帳戶的前一批到期全部賣不掉、現金還沒回來時，引擎裡那天實際買不到；同一批只比價格，所以仍照同樣的買價、賣價與成本算每筆，另列筆數（[決定 8093012059](https://github.com/YiCheng0608/stock-lab/issues/1917#issuecomment-8093012059)，第一次實跑當掉、沒有看任何報酬之後補的）。

### 簡單規則基準的結論

- **兩條都是「分不出來」，方向也分不出**（短線池 K＝5，校正後）：
  - **現行 − 5 日反轉**：探索段每日 −0.001 個百分點（−0.097～+0.094），已用段 +0.158（−0.078～+0.394）。
  - **現行 − 60 日低波動**：探索段每日 −0.029（−0.119～+0.061），已用段 +0.075（−0.148～+0.298）。**這只說這個前 5 名，不能說「低波動」**：探索段短線池只出現過 33 檔，10 檔就占 86% 的名額（已用段 29 檔、78%）。
- **也不能說兩者一樣好**：探索段的校正後區間超出每日 ±0.068 的界線，排除不了有意義的差距。以現有波動、20 日區塊計，大約要 4,429 個交易日（約 18 年，5 日反轉）與 3,917 個交易日（約 16 年，60 日低波動），才分得出每筆 0.34 個百分點；60 日區塊要 5,559 與 4,451 天，而結論條件要兩種區塊都成立。探索段只有 1,242 天。
- **扣成本前的平均與成本**（短線池 K＝5 的同一批，四種前 5 名；只描述，沒有算區間）：每持有一日的平均，探索段是 −0.023～+0.042 個百分點，已用段是 +0.004～+0.114；成本兩段都是 0.137。
- **三個比較的校正不改 #1896 的類別**：「現行 − 簡單動能」這裡的校正後區間是 −0.093～+0.164，比 #1896 的 95% 區間（−0.069～+0.140）寬，要的交易日從 5,928 變成 8,009，都是校正造成的；平均與每日報酬完全相同，類別仍是「分不出來」。
- 到這裡停：不換回看天數、不加條件、不切子群、不登記、不改正式名單。重開條件在 `tools/research/topic_notes.json`。

### 簡單規則基準的結果

2026-12-26 在研究 DB（日線到 2026-11-13）實跑兩次，輸出（`timings.json` 除外）逐位元相同；`tool_commit` `62db957e`，`definitions_sha256` `ee17d968`。重算的動能名單與 12 格的現行、動能、同池都和 `evidence/1875` 完全相同，短線池現行名單的同一批和 `evidence/1905` 相同。探索段 1,242 個名單日、已用段 513 個，驗證段沒有輸出。輸出與 `SHA256SUMS` 在 `stock-lab-data/evidence/1917/`（`run1/`、`run2/`，另有當掉那次的 `crashed1/` 與盤點 `ranks1/`），不進 Git；耗時見[研究工具的耗時](../ops/RESEARCH_DB.md#研究工具的耗時與記憶體)。

現行名單 − 三個簡單基準，短線池 K＝5（每日，百分點，扣成本後；最後一條只描述）：

| 段 | 差 | 天數 | 每日平均 | 95% 區間 | 95% 區間（60 日區塊） | 校正後區間 | 校正後區間（60 日區塊） | 最小可偵測差距（校正後） | 要多少交易日 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 現行名單 − 5 日反轉 | 1242 | -0.001 | -0.079～+0.076 | -0.088～+0.085 | -0.097～+0.094 | -0.110～+0.107 | 0.128 | 4429 |
| 探索段 | 現行名單 − 60 日低波動 | 1242 | -0.029 | -0.102～+0.044 | -0.107～+0.048 | -0.119～+0.061 | -0.126～+0.068 | 0.121 | 3917 |
| 探索段 | 現行名單 − 簡單動能 | 1242 | +0.035 | -0.069～+0.140 | -0.073～+0.144 | -0.093～+0.164 | -0.100～+0.171 | 0.173 | 8009 |
| 已用段 | 現行名單 − 5 日反轉 | 513 | +0.158 | -0.031～+0.348 | -0.056～+0.373 | -0.078～+0.394 | -0.126～+0.442 | 0.315 | 10989 |
| 已用段 | 現行名單 − 60 日低波動 | 513 | +0.075 | -0.104～+0.254 | -0.123～+0.272 | -0.148～+0.298 | -0.186～+0.336 | 0.297 | 9815 |
| 已用段 | 現行名單 − 簡單動能 | 513 | +0.089 | -0.155～+0.334 | -0.201～+0.379 | -0.216～+0.394 | -0.294～+0.472 | 0.407 | 18333 |

並列，主看的 K（組合每日報酬是百分點；勝率只列出，不當標準）：

| 段 | 池 | K | 對象 | 名單日 | 獨立樣本 | 買進 | 成交率 | 沒買到：鎖漲停／不能買／已下市 | 淨期望：第一筆（筆數） | 淨期望：全部 | 勝率 | 尾損 p05 | 組合每日報酬 | 組合報酬 | 最大回撤 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5 | 現行名單 | 1238 | 247 | 6173 | 99.7% | 14／3／0 | -0.59%（3398） | -0.62% | 39.3% | -10.31% | -0.124 | -81.19% | -81.69% |
| 探索段 | 短線池 | 5 | 簡單動能 | 1238 | 247 | 6179 | 99.8% | 8／3／0 | -0.92%（353） | -0.80% | 42.6% | -13.22% | -0.159 | -90.11% | -92.09% |
| 探索段 | 短線池 | 5 | 5 日反轉 | 1238 | 247 | 6179 | 99.8% | 4／7／1 | -0.66%（2647） | -0.63% | 41.9% | -10.81% | -0.122 | -82.11% | -82.65% |
| 探索段 | 短線池 | 5 | 60 日低波動 | 1238 | 247 | 6190 | 100.0% | 0／0／1 | -0.32%（180） | -0.47% | 34.7% | -2.79% | -0.094 | -69.55% | -69.55% |
| 探索段 | 短線池 | 5 | 同池等權 | 1238 | 247 | 34366 | 99.9% | 35／12／1 | — | -0.68% | 38.4% | -8.38% | -0.128 | -80.72% | -80.93% |
| 探索段 | 短線池 | 5 | 加權指數（參考值） | — | — | — | — | — | — | — | — | — | +0.025 | 30.31% | -25.70% |
| 探索段 | 候選池 | 20 | 現行名單 | 1223 | 61 | 6029 | 98.5% | 82／4／4 | 0.32%（3424） | 0.90% | 45.4% | -21.24% | +0.039 | 44.34% | -34.38% |
| 探索段 | 候選池 | 20 | 簡單動能 | 1223 | 61 | 6106 | 99.9% | 8／1／0 | 1.05%（199） | -0.83% | 41.7% | -29.06% | -0.046 | -58.67% | -73.50% |
| 探索段 | 候選池 | 20 | 5 日反轉 | 1223 | 61 | 6093 | 99.5% | 15／7／7 | -0.70%（2348） | -1.69% | 41.9% | -27.20% | -0.084 | -69.53% | -80.10% |
| 探索段 | 候選池 | 20 | 60 日低波動 | 1223 | 61 | 6113 | 99.9% | 1／1／3 | 0.38%（167） | 0.17% | 52.0% | -4.22% | +0.008 | 9.50% | -17.34% |
| 探索段 | 候選池 | 20 | 同池等權 | 1223 | 61 | 48703 | 99.6% | 180／25／12 | — | 0.18% | 45.3% | -17.92% | +0.009 | 3.55% | -31.12% |
| 探索段 | 候選池 | 20 | 加權指數（參考值） | — | — | — | — | — | — | — | — | — | +0.025 | 30.31% | -25.70% |
| 已用段 | 短線池 | 5 | 現行名單 | 509 | 101 | 2530 | 99.4% | 15／0／0 | -0.44%（1599） | -0.14% | 42.2% | -14.61% | -0.024 | -19.57% | -43.72% |
| 已用段 | 短線池 | 5 | 簡單動能 | 509 | 101 | 2537 | 99.7% | 5／3／0 | -1.09%（142） | -0.49% | 45.3% | -16.66% | -0.113 | -55.70% | -60.27% |
| 已用段 | 短線池 | 5 | 5 日反轉 | 509 | 101 | 2536 | 99.6% | 7／2／0 | -0.43%（1269） | -0.80% | 39.8% | -14.21% | -0.182 | -66.05% | -70.30% |
| 已用段 | 短線池 | 5 | 60 日低波動 | 509 | 101 | 2545 | 100.0% | 0／0／0 | -0.76%（88） | -0.50% | 35.4% | -3.45% | -0.098 | -40.32% | -42.79% |
| 已用段 | 短線池 | 5 | 同池等權 | 509 | 101 | 19832 | 99.4% | 120／4／2 | — | -0.52% | 40.7% | -13.39% | -0.103 | -44.18% | -46.64% |
| 已用段 | 短線池 | 5 | 加權指數（參考值） | — | — | — | — | — | — | — | — | — | +0.145 | 96.52% | -26.71% |
| 已用段 | 候選池 | 20 | 現行名單 | 494 | 24 | 2404 | 97.3% | 64／2／0 | 1.72%（1474） | 2.65% | 45.5% | -27.17% | +0.111 | 57.33% | -42.96% |
| 已用段 | 候選池 | 20 | 簡單動能 | 494 | 24 | 2461 | 99.6% | 6／3／0 | -0.14%（89） | 1.43% | 45.3% | -29.18% | +0.061 | 6.81% | -53.09% |
| 已用段 | 候選池 | 20 | 5 日反轉 | 494 | 24 | 2454 | 99.3% | 11／5／1 | -0.67%（1148） | -0.17% | 40.4% | -25.09% | -0.008 | -13.32% | -40.04% |
| 已用段 | 候選池 | 20 | 60 日低波動 | 494 | 24 | 2470 | 100.0% | 0／0／1 | 0.20%（80） | -0.17% | 44.2% | -5.39% | -0.007 | -4.66% | -12.26% |
| 已用段 | 候選池 | 20 | 同池等權 | 494 | 24 | 19489 | 98.6% | 258／11／2 | — | 1.62% | 44.9% | -24.90% | +0.073 | 34.02% | -36.50% |
| 已用段 | 候選池 | 20 | 加權指數（參考值） | — | — | — | — | — | — | — | — | — | +0.145 | 96.52% | -26.71% |

其他持有期與候選池，現行名單 − 規則（每日，百分點；**沒有校正，只描述**，有些區間不含 0，不能當結論）：

| 段 | 池 | K | 差 | 每日平均 | 95% 區間 | 95% 區間（60 日區塊） | 最小可偵測差距 | 界線 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 10 | 現行名單 − 5 日反轉 | +0.038 | -0.023～+0.100 | -0.027～+0.104 | 0.088 | 0.034 |
| 探索段 | 短線池 | 10 | 現行名單 − 60 日低波動 | -0.000 | -0.063～+0.062 | -0.069～+0.069 | 0.089 | 0.034 |
| 探索段 | 短線池 | 20 | 現行名單 − 5 日反轉 | +0.022 | -0.034～+0.078 | -0.035～+0.079 | 0.079 | 0.017 |
| 探索段 | 短線池 | 20 | 現行名單 − 60 日低波動 | -0.002 | -0.063～+0.059 | -0.064～+0.061 | 0.086 | 0.017 |
| 探索段 | 候選池 | 5 | 現行名單 − 5 日反轉 | +0.115 | -0.003～+0.233 | -0.000～+0.231 | 0.168 | 0.068 |
| 探索段 | 候選池 | 5 | 現行名單 − 60 日低波動 | -0.010 | -0.101～+0.082 | -0.110～+0.091 | 0.130 | 0.068 |
| 探索段 | 候選池 | 10 | 現行名單 − 5 日反轉 | +0.206 | +0.112～+0.300 | +0.111～+0.301 | 0.134 | 0.034 |
| 探索段 | 候選池 | 10 | 現行名單 − 60 日低波動 | +0.058 | -0.018～+0.135 | -0.026～+0.142 | 0.109 | 0.034 |
| 探索段 | 候選池 | 20 | 現行名單 − 5 日反轉 | +0.123 | +0.048～+0.199 | +0.045～+0.201 | 0.107 | 0.017 |
| 探索段 | 候選池 | 20 | 現行名單 − 60 日低波動 | +0.031 | -0.046～+0.107 | -0.047～+0.108 | 0.108 | 0.017 |
| 已用段 | 短線池 | 10 | 現行名單 − 5 日反轉 | +0.146 | -0.041～+0.333 | -0.030～+0.322 | 0.265 | 0.034 |
| 已用段 | 短線池 | 10 | 現行名單 − 60 日低波動 | +0.111 | -0.063～+0.285 | -0.098～+0.319 | 0.246 | 0.034 |
| 已用段 | 短線池 | 20 | 現行名單 − 5 日反轉 | +0.063 | -0.084～+0.209 | -0.102～+0.227 | 0.205 | 0.017 |
| 已用段 | 短線池 | 20 | 現行名單 − 60 日低波動 | +0.090 | -0.121～+0.301 | -0.142～+0.323 | 0.295 | 0.017 |
| 已用段 | 候選池 | 5 | 現行名單 − 5 日反轉 | +0.164 | +0.006～+0.321 | +0.003～+0.324 | 0.222 | 0.068 |
| 已用段 | 候選池 | 5 | 現行名單 − 60 日低波動 | +0.073 | -0.099～+0.245 | -0.140～+0.286 | 0.243 | 0.068 |
| 已用段 | 候選池 | 10 | 現行名單 − 5 日反轉 | +0.194 | +0.051～+0.337 | +0.057～+0.331 | 0.203 | 0.034 |
| 已用段 | 候選池 | 10 | 現行名單 − 60 日低波動 | +0.179 | -0.004～+0.361 | -0.064～+0.421 | 0.259 | 0.034 |
| 已用段 | 候選池 | 20 | 現行名單 − 5 日反轉 | +0.119 | -0.029～+0.267 | -0.053～+0.291 | 0.207 | 0.017 |
| 已用段 | 候選池 | 20 | 現行名單 − 60 日低波動 | +0.118 | -0.111～+0.348 | -0.154～+0.390 | 0.321 | 0.017 |

規則對同池與對加權指數，主看的 K（每日，百分點；沒有校正，只描述）：

| 段 | 池 | K | 差 | 每日平均 | 95% 區間 | 95% 區間（60 日區塊） | 最小可偵測差距 | 界線 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5 | 5 日反轉 − 同池等權 | +0.005 | -0.064～+0.075 | -0.079～+0.090 | 0.099 | 0.068 |
| 探索段 | 短線池 | 5 | 60 日低波動 − 同池等權 | +0.033 | -0.007～+0.074 | -0.011～+0.078 | 0.058 | 0.068 |
| 探索段 | 短線池 | 5 | 5 日反轉 − 加權指數 | -0.147 | -0.219～-0.076 | -0.226～-0.068 | 0.102 | 0.068 |
| 探索段 | 短線池 | 5 | 60 日低波動 − 加權指數 | -0.119 | -0.151～-0.087 | -0.152～-0.086 | 0.045 | 0.068 |
| 探索段 | 候選池 | 20 | 5 日反轉 − 同池等權 | -0.093 | -0.160～-0.025 | -0.162～-0.024 | 0.095 | 0.017 |
| 探索段 | 候選池 | 20 | 60 日低波動 − 同池等權 | -0.000 | -0.053～+0.052 | -0.052～+0.051 | 0.074 | 0.017 |
| 探索段 | 候選池 | 20 | 5 日反轉 − 加權指數 | -0.109 | -0.186～-0.031 | -0.184～-0.033 | 0.110 | 0.017 |
| 探索段 | 候選池 | 20 | 60 日低波動 − 加權指數 | -0.016 | -0.050～+0.018 | -0.051～+0.018 | 0.048 | 0.017 |
| 已用段 | 短線池 | 5 | 5 日反轉 − 同池等權 | -0.079 | -0.228～+0.070 | -0.229～+0.072 | 0.211 | 0.068 |
| 已用段 | 短線池 | 5 | 60 日低波動 − 同池等權 | +0.005 | -0.118～+0.128 | -0.136～+0.146 | 0.174 | 0.068 |
| 已用段 | 短線池 | 5 | 5 日反轉 − 加權指數 | -0.327 | -0.485～-0.170 | -0.478～-0.176 | 0.223 | 0.068 |
| 已用段 | 短線池 | 5 | 60 日低波動 − 加權指數 | -0.244 | -0.383～-0.105 | -0.412～-0.076 | 0.197 | 0.068 |
| 已用段 | 候選池 | 20 | 5 日反轉 − 同池等權 | -0.081 | -0.183～+0.021 | -0.199～+0.037 | 0.142 | 0.017 |
| 已用段 | 候選池 | 20 | 60 日低波動 − 同池等權 | -0.080 | -0.263～+0.102 | -0.286～+0.126 | 0.255 | 0.017 |
| 已用段 | 候選池 | 20 | 5 日反轉 − 加權指數 | -0.153 | -0.267～-0.039 | -0.267～-0.039 | 0.159 | 0.017 |
| 已用段 | 候選池 | 20 | 60 日低波動 − 加權指數 | -0.153 | -0.299～-0.006 | -0.310～+0.005 | 0.205 | 0.017 |

60／120 日窗的複利報酬差，短線池 K＝5（百分點，只描述）：

| 段 | 差 | 窗 | 窗數 | 中位數 | 最差窗（終點） | 贏的窗 | 各起點中位數 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 現行名單 − 5 日反轉 | 60 | 20 | +1.96 | -17.26（2019-05-09） | 13/20 | +0.59～+1.96 |
| 探索段 | 現行名單 − 5 日反轉 | 120 | 10 | +3.15 | -31.73（2019-05-09） | 7/10 | -4.32～+9.16 |
| 探索段 | 現行名單 − 60 日低波動 | 60 | 20 | -2.21 | -17.13（2018-11-05） | 9/20 | -2.21～+0.24 |
| 探索段 | 現行名單 − 60 日低波動 | 120 | 10 | -0.43 | -24.80（2018-11-05） | 4/10 | -8.99～-0.43 |
| 已用段 | 現行名單 − 5 日反轉 | 60 | 8 | +7.16 | -18.30（2025-12-23） | 6/8 | +1.87～+9.29 |
| 已用段 | 現行名單 − 5 日反轉 | 120 | 4 | +19.82 | -13.97（2026-03-31） | 3/4 | -0.85～+27.20 |
| 已用段 | 現行名單 − 60 日低波動 | 60 | 8 | -1.27 | -13.36（2025-04-07） | 4/8 | -2.45～+3.53 |
| 已用段 | 現行名單 − 60 日低波動 | 120 | 4 | +3.43 | -9.83（2025-04-07） | 2/4 | +1.23～+12.81 |

- 已用段只有 8 個與 4 個窗，樣本不足。

同一批買進持有 5、10、20 日，短線池（只描述；每持有一日與它的差是百分點，括號是 95% 區間）：

| 段 | 對象 | K | 買進 | 獨立樣本 | 每筆淨報酬 | 每持有一日：扣成本前 | 成本 | 扣成本後 | 扣成本後 − 5 日 | 勝率 | 尾損 p05 | 對同池（每筆） | 對加權指數（每筆） | 組合最大回撤 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 現行名單 | 5 | 6098 | 244 | -0.62% | +0.012 | -0.137 | -0.125 | — | 39.3% | -10.31% | +0.03（-0.19～+0.25） | -0.74（-1.07～-0.42） | -81.69% |
| 探索段 | 現行名單 | 10 | 6098 | 122 | -0.28% | +0.041 | -0.069 | -0.028 | +0.097（+0.074～+0.120） | 44.1% | -13.34% | +0.08（-0.23～+0.38） | -0.53（-1.09～+0.02） | -42.90% |
| 探索段 | 現行名單 | 20 | 6098 | 61 | 0.07% | +0.038 | -0.034 | +0.003 | +0.129（+0.091～+0.167） | 44.9% | -17.59% | +0.13（-0.39～+0.64） | -0.44（-1.37～+0.49） | -32.89% |
| 探索段 | 簡單動能 | 5 | 6104 | 244 | -0.80% | -0.023 | -0.137 | -0.160 | — | 42.6% | -13.26% | -0.15（-0.69～+0.40） | -0.92（-1.49～-0.34） | -92.09% |
| 探索段 | 簡單動能 | 10 | 6104 | 122 | -0.49% | +0.019 | -0.068 | -0.049 | +0.111（+0.079～+0.142） | 43.6% | -17.30% | -0.13（-1.29～+1.02） | -0.74（-1.97～+0.48） | -77.45% |
| 探索段 | 簡單動能 | 20 | 6104 | 61 | 0.25% | +0.047 | -0.034 | +0.013 | +0.173（+0.114～+0.232） | 44.5% | -24.82% | +0.32（-1.91～+2.55） | -0.25（-2.64～+2.15） | -64.14% |
| 探索段 | 5 日反轉 | 5 | 6104 | 244 | -0.62% | +0.013 | -0.137 | -0.124 | — | 42.1% | -10.82% | +0.04（-0.34～+0.41） | -0.74（-1.10～-0.37） | -82.60% |
| 探索段 | 5 日反轉 | 10 | 6104 | 122 | -0.68% | -0.000 | -0.068 | -0.068 | +0.056（+0.022～+0.089） | 42.6% | -15.17% | -0.33（-0.94～+0.29） | -0.93（-1.55～-0.32） | -70.00% |
| 探索段 | 5 日反轉 | 20 | 6104 | 61 | -0.45% | +0.012 | -0.034 | -0.023 | +0.101（+0.055～+0.147） | 43.7% | -19.89% | -0.39（-1.44～+0.66） | -0.95（-2.14～+0.23） | -54.81% |
| 探索段 | 60 日低波動 | 5 | 6115 | 244 | -0.47% | +0.042 | -0.137 | -0.095 | — | 34.8% | -2.80% | +0.18（-0.03～+0.40） | -0.59（-0.75～-0.43） | -69.17% |
| 探索段 | 60 日低波動 | 10 | 6115 | 122 | -0.29% | +0.040 | -0.069 | -0.029 | +0.066（+0.058～+0.073） | 44.2% | -3.71% | +0.07（-0.35～+0.50） | -0.54（-0.85～-0.22） | -32.44% |
| 探索段 | 60 日低波動 | 20 | 6115 | 61 | 0.13% | +0.041 | -0.034 | +0.007 | +0.101（+0.086～+0.116） | 52.6% | -4.76% | +0.20（-0.60～+0.99） | -0.37（-0.98～+0.24） | -20.52% |
| 已用段 | 現行名單 | 5 | 2455 | 98 | -0.12% | +0.114 | -0.137 | -0.024 | — | 42.1% | -14.36% | +0.35（-0.26～+0.95） | -0.91（-1.75～-0.08） | -43.72% |
| 已用段 | 現行名單 | 10 | 2455 | 49 | 0.97% | +0.166 | -0.069 | +0.097 | +0.118（+0.020～+0.217） | 43.7% | -17.94% | +0.66（-0.18～+1.50） | -0.60（-1.93～+0.73） | -27.72% |
| 已用段 | 現行名單 | 20 | 2455 | 24 | 2.17% | +0.144 | -0.035 | +0.109 | +0.130（-0.039～+0.300） | 45.7% | -23.46% | +0.48（-0.72～+1.68） | -0.78（-3.11～+1.55） | -30.06% |
| 已用段 | 簡單動能 | 5 | 2462 | 98 | -0.23% | +0.090 | -0.137 | -0.047 | — | 46.1% | -15.70% | +0.25（-0.67～+1.17） | -1.01（-1.98～-0.04） | -55.37% |
| 已用段 | 簡單動能 | 10 | 2462 | 49 | 0.67% | +0.136 | -0.069 | +0.067 | +0.114（+0.035～+0.193） | 47.2% | -18.58% | +0.42（-1.40～+2.24） | -0.83（-2.75～+1.08） | -47.19% |
| 已用段 | 簡單動能 | 20 | 2462 | 24 | 1.72% | +0.121 | -0.035 | +0.086 | +0.130（-0.035～+0.295） | 47.3% | -28.28% | +0.08（-3.26～+3.42） | -1.18（-4.63～+2.28） | -45.72% |
| 已用段 | 5 日反轉 | 5 | 2461 | 98 | -0.66% | +0.004 | -0.137 | -0.133 | — | 40.3% | -13.68% | -0.19（-0.92～+0.54） | -1.45（-2.24～-0.66） | -68.94% |
| 已用段 | 5 日反轉 | 10 | 2461 | 49 | -0.21% | +0.047 | -0.069 | -0.021 | +0.111（+0.020～+0.202） | 41.0% | -18.36% | -0.49（-1.76～+0.78） | -1.74（-3.04～-0.45） | -48.43% |
| 已用段 | 5 日反轉 | 20 | 2461 | 24 | 0.70% | +0.070 | -0.035 | +0.035 | +0.166（-0.003～+0.335） | 42.2% | -24.03% | -0.94（-3.16～+1.27） | -2.21（-4.35～-0.06） | -40.21% |
| 已用段 | 60 日低波動 | 5 | 2470 | 98 | -0.45% | +0.047 | -0.137 | -0.091 | — | 35.7% | -3.26% | +0.00（-0.68～+0.68） | -1.26（-2.02～-0.50） | -42.79% |
| 已用段 | 60 日低波動 | 10 | 2470 | 49 | -0.22% | +0.047 | -0.069 | -0.022 | +0.069（+0.052～+0.086） | 42.6% | -4.10% | -0.53（-2.03～+0.97） | -1.79（-3.28～-0.29） | -24.28% |
| 已用段 | 60 日低波動 | 20 | 2470 | 24 | 0.10% | +0.039 | -0.034 | +0.005 | +0.095（+0.066～+0.125） | 47.3% | -5.29% | -1.60（-4.93～+1.73） | -2.86（-5.89～+0.17） | -13.89% |

同一批排除幾筆，短線池（用斜線分開的三個數字依序是 K＝5、10、20；「沒買到」是鎖漲停、停牌或沒有日線、已下市）：

| 段 | 對象 | 共同名單日 | 自己還沒到期 | 為了同一批而不用 | 應買 | 沒買到 | 買進 | 延後賣 | 段末以最後收盤計價 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 現行名單 | 1223 | 4／9／19 | 15／10／0 | 6115 | 14／3／0 | 6098 | 6／16／19 | 0／0／0 |
| 探索段 | 簡單動能 | 1223 | 4／9／19 | 15／10／0 | 6115 | 8／3／0 | 6104 | 11／16／14 | 0／0／0 |
| 探索段 | 5 日反轉 | 1223 | 4／9／19 | 15／10／0 | 6116 | 4／7／1 | 6104 | 23／26／27 | 0／0／0 |
| 探索段 | 60 日低波動 | 1223 | 4／9／19 | 15／10／0 | 6116 | 0／0／1 | 6115 | 2／2／2 | 0／0／0 |
| 已用段 | 現行名單 | 494 | 4／9／19 | 15／10／0 | 2470 | 15／0／0 | 2455 | 10／9／9 | 0／0／0 |
| 已用段 | 簡單動能 | 494 | 4／9／19 | 15／10／0 | 2470 | 5／3／0 | 2462 | 21／22／23 | 0／0／0 |
| 已用段 | 5 日反轉 | 494 | 4／9／19 | 15／10／0 | 2470 | 7／2／0 | 2461 | 22／10／13 | 0／0／0 |
| 已用段 | 60 日低波動 | 494 | 4／9／19 | 15／10／0 | 2470 | 0／0／0 | 2470 | 1／1／1 | 0／0／0 |

- **子帳戶沒有現金**：只有已用段、短線池、簡單動能、K＝20 的 5 筆（同一天）。引擎裡這幾筆實際買不到，這張表照同樣的買價、賣價與成本算，所以上表的 2,462 筆含這 5 筆。並列表的每筆統計跳過它們。這裡的 `no_cash` 只數得到金額是負的與 0 的；正的（浮點誤差）不會被數進去，報酬照算、數字一樣。現行名單、簡單動能與同池的並列表查過，沒有正的；同一批、5 日反轉與 60 日低波動沒有查（[沒有現金的買進](#沒有現金的買進)）。
- 候選池的同一批、逐日報酬與成本前的區間在 `summary.md`、`batch/`、`cells/`。

盤點（不看報酬）：

| 段 | 池 | 規則 | 名單日 | 排得滿 5 檔的天數 | 流動母體（檔次） | 排得出名次 | T 停牌或沒有收盤 | 日線不夠長 | 窗口內停牌或缺值 | 第 5、6 名同值的天數 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5 日反轉 | 1242 | 1242 | 143012 | 143012 | 0 | 0 | 0 | 2 |
| 探索段 | 短線池 | 60 日低波動 | 1242 | 1242 | 143012 | 142834 | 0 | 178 | 0 | 0 |
| 探索段 | 候選池 | 5 日反轉 | 1242 | 1242 | 530421 | 530421 | 0 | 0 | 0 | 0 |
| 探索段 | 候選池 | 60 日低波動 | 1242 | 1242 | 530421 | 528856 | 0 | 1565 | 0 | 0 |
| 已用段 | 短線池 | 5 日反轉 | 513 | 513 | 109504 | 109504 | 0 | 0 | 0 | 3 |
| 已用段 | 短線池 | 60 日低波動 | 513 | 513 | 109504 | 109445 | 0 | 59 | 0 | 0 |
| 已用段 | 候選池 | 5 日反轉 | 513 | 513 | 307974 | 307974 | 0 | 0 | 0 | 0 |
| 已用段 | 候選池 | 60 日低波動 | 513 | 513 | 307974 | 307524 | 0 | 450 | 0 | 0 |

每天前 5 名重疊幾檔（括號是完全不重疊的天數）：

| 段 | 池 | 規則 | 對象 1 | 對象 2 | 對象 3 | 對象 4 | 隔天還在的檔數 | 全段出現過幾檔 | 最常出現的 10 檔占名額 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 短線池 | 5 日反轉 | 現行名單 0.07 檔（93.5%） | 簡單動能 0.60 檔（54.4%） | 60 日低波動 0.01 檔（99.1%） | 同池 0.25 檔（79.2%） | 2.41 | 465 | 14.1% |
| 探索段 | 短線池 | 60 日低波動 | 現行名單 0.13 檔（87.9%） | 簡單動能 0.00 檔（100.0%） | 5 日反轉 0.01 檔（99.1%） | 同池 1.78 檔（21.4%） | 4.77 | 33 | 86.2% |
| 探索段 | 候選池 | 5 日反轉 | 現行名單 0.08 檔（92.6%） | 簡單動能 0.32 檔（71.8%） | 60 日低波動 0.00 檔（100.0%） | 同池 0.72 檔（53.3%） | 2.39 | 847 | 7.3% |
| 探索段 | 候選池 | 60 日低波動 | 現行名單 0.02 檔（97.7%） | 簡單動能 0.00 檔（100.0%） | 5 日反轉 0.00 檔（100.0%） | 同池 0.70 檔（50.0%） | 4.69 | 67 | 69.2% |
| 已用段 | 短線池 | 5 日反轉 | 現行名單 0.02 檔（98.4%） | 簡單動能 0.32 檔（71.9%） | 60 日低波動 0.00 檔（99.6%） | 同池 0.11 檔（90.1%） | 2.17 | 506 | 8.8% |
| 已用段 | 短線池 | 60 日低波動 | 現行名單 0.11 檔（90.8%） | 簡單動能 0.00 檔（100.0%） | 5 日反轉 0.00 檔（99.6%） | 同池 1.62 檔（20.9%） | 4.72 | 29 | 77.7% |
| 已用段 | 候選池 | 5 日反轉 | 現行名單 0.02 檔（97.7%） | 簡單動能 0.18 檔（84.0%） | 60 日低波動 0.00 檔（100.0%） | 同池 0.51 檔（63.2%） | 2.14 | 704 | 6.8% |
| 已用段 | 候選池 | 60 日低波動 | 現行名單 0.02 檔（97.9%） | 簡單動能 0.00 檔（100.0%） | 5 日反轉 0.00 檔（100.0%） | 同池 0.60 檔（58.5%） | 4.62 | 42 | 73.9% |

### 簡單規則基準的限制

- **不是盲的**：現行、動能、同池與加權指數的數字先前都公開過，V1、V2、Y4、AB2、AU1 也都沒有通過。沒看過的只有這兩條規則在這兩個流動母體上前 5 名的報酬。
- **「規則 − 同池」不是規則的選股能力**：規則不是從池裡選的，只能說它和池的等權組合差多少。
- **低波動的獨立股票很少**：區塊重抽只反映這幾檔每天的波動，反映不了換成別的低波動股會怎樣。它幾乎是長抱同幾檔，引擎仍每 K 天賣掉再買、照付成本，所以扣成本後的數字不是長抱的報酬。
- **5 日反轉和簡單動能不是完全獨立**：短線池每天平均重疊 0.60 檔（探索段）、0.32 檔（已用段），過去一年大漲、最近急跌的股票兩邊都會選到。
- **盤點表的「窗口內停牌或缺值」是 0，不代表沒有停過牌**：研究 DB 停牌日沒有日線列，所以波動會用跨過停牌期的 61 根算，5 日反轉也會用跨過停牌期的 6 根算。
- 只描述的區間沒有校正，數量很多，碰巧不含 0 的會有一些，不從裡面挑。
- 已用段只有 513 天，只用來否決。已用段最前面約 60 天的低波動會讀到驗證段的收盤價，只當排名的輸入，不算那段的損益；探索段開頭同樣會讀到 2014-12-05 以前的日線。
- 其餘限制同[四方比較的限制](#四方比較的限制)與[動能差距的限制](#動能差距的限制)。

## 貢獻集中度

**只列不判，探索段看過，不能當成樣本外證據。** 短線池現行前 5 名對同池等權的淨報酬差，是不是比同池的隨機名單更集中在少數股票（[#1926](https://github.com/YiCheng0608/stock-lab/issues/1926)，#1314 第 144 項）。照[研究規則](evidence.md#研究規則)第 9 條的探索性回測做，定義在讀逐股報酬之前核准：[草案 8100932893](https://github.com/YiCheng0608/stock-lab/issues/1926#issuecomment-8100932893)、[決定 8100966525](https://github.com/YiCheng0608/stock-lab/issues/1926#issuecomment-8100966525)。不登記假設、不計入累計、不改正式名單。

### 貢獻集中度的跑法

```bash
python tools/research/pool_gap_concentration.py --db <研究 DB> --out <新目錄> --lists <evidence/1842> --evidence <evidence>
python tools/research/pool_gap_concentration.py --ranks --db <研究 DB> --out <新目錄> --lists <evidence/1842> --evidence <evidence>
```

- 只讀，拒絕的情況與容器參數同[純量化基線](#純量化基線)。只有探索段、短線池，沒有換段、換池、換種子或換定義的選項。`--evidence` 是放 `1905/`、`1917/` 的目錄。
- **先印盤點，再算報酬**：三邊的重複比例與檔數先寫進 `inventory.md`；`--ranks` 做到這裡就停。
- **先核對**：三份存證的 `SHA256SUMS`；同一批的每一筆要和 `evidence/1905`、對同池要和 `evidence/1917` 逐位相同，也要等於[名次拆解](#名次拆解的結果)公布的 +0.03、+0.08、+0.13；逐股加總和逐日加總的差 ≤ 1e-12。不符就以 exit 3 停下，不寫結果。
- 輸出：`inventory.json`、`result.json`（含每條路徑的 HHI）、`stocks.csv`（逐股）、`summary.md`。不含時間（耗時在 `timings.json`），重跑逐位元相同。

### 貢獻集中度的定義

- **同一批**：取法照[名次拆解的定義](#名次拆解的定義)，1,223 個名單日，同一天、同一個 T＋1 開盤買、第 K 根收盤賣，扣成本。
- **逐股貢獻**：每個名單日（名單權重 − 同池權重）× 這一筆的淨報酬，跨日加總後 ÷ 名單日數。每邊等權分給買得到的股票，所以沒有現金項；名單沒選到的股票，名單權重是 0，仍算同池那一邊。同一檔重疊持有的每一筆都算，不同日的正負先互抵。加起來就是「對同池（每筆）」。
- **HHI**：逐股貢獻絕對值占比的平方和；絕對值合計是 0 就不算。1 ÷ HHI 是相當於幾檔一樣大的股票。
- **甲（每天重抽）**：每個名單日從同池等機率、不放回抽相同檔數。
- **乙（連續在池只抽一次）**：一檔股票每次連續留在池內只抽一次順位，每天取順位最前的相同檔數。以名單日計，少一個名單日就斷，不分原因。
- **亂數**：順位是「種子 1314、對照、路徑、日期、股票」的 SHA-256，小的先；甲的日期是名單日，乙是這一段的第一個名單日。各 199 條路徑，第 95 百分位是由小到大第 190 個，嚴格大於才算高於。
- **決定只看 K＝5**：同時高於甲、乙，之後和同池比較時附逐股敏感度表；其他情形沿用現表；對不上或資料不足就不採用。
- **觀察窗**：60、120 個名單日，從第一個名單日起接續、不重疊，只列。

### 貢獻集中度的結論

- **K＝5：高於每日隨機，沒有高於連續持有的隨機；兩種對照的重複比例一個太少、一個太多，分不出是連續選同一檔還是真的集中，沿用現表。** 現行的 HHI 是 0.00564，甲的第 95 百分位是 0.00529，乙是 0.00659。
- **重複比例**：現行名單有 28.6% 的名額前一個名單日也在名單上，甲的中位數是 12.6%，乙是 58.0%。
- **正負幾乎抵銷**：506 檔裡 262 檔是正的、244 檔是負的，合計 +0.654 與 −0.627 個百分點，淨額只有 +0.028（95% 區間 −0.19～+0.25，分不出贏同池）。絕對值最大的 10 檔占 13.8%。
- 10、20 日（只列）也是高於甲、沒有高於乙。
- 到這裡停：不換種子、路徑數、百分位或觀察窗，不刪股重算，不改正式名單。重開條件在 `tools/research/topic_notes.json`。

### 貢獻集中度的結果

2026-12-27 在研究 DB（日線到 2026-11-13）實跑兩次，輸出（`timings.json` 除外）逐位元相同；`tool_commit` `a9febe6f`，`definitions_sha256` `658db0b3`。對帳全部相符。輸出與 `SHA256SUMS` 在 `stock-lab-data/evidence/1926/`，不進 Git；耗時見[研究工具的耗時](../ops/RESEARCH_DB.md#研究工具的耗時與記憶體)。

不看報酬的盤點（甲、乙是 199 條路徑的中位數，括號是第 5～95 百分位）。同池每天 20～60 檔（中位數 27），出現過 506 檔，平均連續在池 2.95 個名單日：

| 名單 | 前一個名單日也在名單上 | 出現過的檔數 |
| --- | --- | --- |
| 現行前 5 名 | 28.6% | 434 |
| 甲（每天重抽） | 12.6%（11.9%～13.2%） | 406（397～417） |
| 乙（連續在池只抽一次） | 58.0%（56.2%～59.7%） | 369（357～385） |

HHI：

| K | 現行 | 甲：中位數 | 甲：第 95 百分位 | 甲：最高 | 乙：中位數 | 乙：第 95 百分位 | 乙：最高 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 5 | 0.00564 | 0.00474 | 0.00529 | 0.00608 | 0.00555 | 0.00659 | 0.00725 |
| 10 | 0.00605 | 0.00492 | 0.00560 | 0.00637 | 0.00603 | 0.00689 | 0.00916 |
| 20 | 0.00674 | 0.00525 | 0.00597 | 0.00663 | 0.00619 | 0.00735 | 0.01128 |

逐股貢獻：

| K | 對同池（每筆，百分點） | 檔數 | 正／負／零 | 正的合計 | 負的合計 | 相當於幾檔一樣大 | 最大 1 檔占絕對值 | 最大 5 檔占絕對值 | 最大 10 檔占絕對值 | 現金 | 無法分攤（浮點） |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 5 | +0.0277 | 506 | 262／244／0 | +0.6544 | -0.6266 | 177 | 2.9% | 9.1% | 13.8% | 0 | -4e-17 |
| 10 | +0.0750 | 506 | 241／265／0 | +0.9566 | -0.8815 | 165 | 2.6% | 9.1% | 15.2% | 0 | 0e+00 |
| 20 | +0.1269 | 506 | 226／280／0 | +1.3356 | -1.2087 | 148 | 3.0% | 10.9% | 17.6% | 0 | 4e-17 |

和同池等權並列。扣成本前、手續費與稅、滑價、淨報酬是各名單日平均的平均（百分點），所以和名次拆解逐筆平均的 -0.62% 差一點；勝率與尾損是逐筆的：

| K | 對象 | 扣成本前 | 手續費與稅 | 滑價 | 淨報酬 | 勝率 | 尾損 p05 | 最差 5% 平均 | 買進／應買 | 沒買到：鎖漲停／不能買／已下市 | 延後賣／段末計價／沒有現金 | 檔數 | 20 日內不重複的筆數 | 獨立樣本 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 5 | 現行前 5 名 | +0.06 | -0.58 | -0.10 | -0.63 | 39.3% | -10.31% | -14.15% | 6098／6115（99.7%） | 14／3／0 | 6／0／0 | 434 | 2631 | 244 |
| 5 | 同池等權 | +0.03 | -0.58 | -0.10 | -0.66 | 38.4% | -8.41% | -12.02% | 33935／33983（99.9%） | 35／12／1 | 40／0／0 | 506 | 5489 | 244 |
| 10 | 現行前 5 名 | +0.40 | -0.59 | -0.10 | -0.28 | 44.1% | -13.34% | -18.27% | 6098／6115（99.7%） | 14／3／0 | 16／0／0 | 434 | 2631 | 122 |
| 10 | 同池等權 | +0.33 | -0.59 | -0.10 | -0.36 | 43.3% | -11.24% | -15.60% | 33935／33983（99.9%） | 35／12／1 | 85／0／0 | 506 | 5489 | 122 |
| 20 | 現行前 5 名 | +0.75 | -0.59 | -0.10 | +0.07 | 44.9% | -17.59% | -23.80% | 6098／6115（99.7%） | 14／3／0 | 19／0／0 | 434 | 2631 | 61 |
| 20 | 同池等權 | +0.63 | -0.59 | -0.10 | -0.06 | 45.9% | -15.27% | -20.84% | 33935／33983（99.9%） | 35／12／1 | 58／0／0 | 506 | 5489 | 61 |

60／120 個名單日的窗（K＝5，只列；尾端不滿一窗的 23 個名單日不列）：

| 窗（名單日） | 起訖 | 對同池（每筆，百分點） | 現行 HHI | 甲：第 95 百分位 | 乙：第 95 百分位 |
| --- | --- | --- | --- | --- | --- |
| 60 | 2014-12-05～2015-03-10 | -0.10 | 0.01577 | 0.02018 | 0.02385 |
| 60 | 2015-03-11～2015-06-05 | -0.08 | 0.01350 | 0.01612 | 0.01984 |
| 60 | 2015-06-08～2015-09-01 | +0.13 | 0.02272 | 0.02059 | 0.03128 |
| 60 | 2015-09-02～2015-11-27 | +0.34 | 0.02120 | 0.01790 | 0.03409 |
| 60 | 2015-11-30～2016-03-02 | -0.54 | 0.01687 | 0.01743 | 0.02229 |
| 60 | 2016-03-03～2016-05-30 | -0.61 | 0.02359 | 0.02283 | 0.03135 |
| 60 | 2016-05-31～2016-08-24 | -0.03 | 0.01938 | 0.02169 | 0.02943 |
| 60 | 2016-08-25～2016-11-22 | -0.11 | 0.02199 | 0.02513 | 0.03103 |
| 60 | 2016-11-23～2017-02-22 | +0.61 | 0.03404 | 0.02434 | 0.05383 |
| 60 | 2017-02-23～2017-05-24 | -0.21 | 0.01534 | 0.01958 | 0.03325 |
| 60 | 2017-05-25～2017-08-17 | +0.96 | 0.03269 | 0.02268 | 0.03630 |
| 60 | 2017-08-18～2017-11-13 | +0.37 | 0.01302 | 0.01315 | 0.01810 |
| 60 | 2017-11-14～2018-02-06 | -0.55 | 0.01166 | 0.01367 | 0.01508 |
| 60 | 2018-02-07～2018-05-15 | +1.67 | 0.01794 | 0.01729 | 0.02071 |
| 60 | 2018-05-16～2018-08-08 | -0.85 | 0.01330 | 0.01753 | 0.02255 |
| 60 | 2018-08-09～2018-11-02 | -0.43 | 0.02150 | 0.01705 | 0.02399 |
| 60 | 2018-11-05～2019-01-28 | -0.13 | 0.01625 | 0.01835 | 0.02345 |
| 60 | 2019-01-29～2019-05-08 | -0.22 | 0.01415 | 0.01493 | 0.01960 |
| 60 | 2019-05-09～2019-08-01 | +0.17 | 0.01495 | 0.01620 | 0.02513 |
| 60 | 2019-08-02～2019-10-31 | +0.27 | 0.02033 | 0.02226 | 0.03598 |
| 120 | 2014-12-05～2015-06-05 | -0.09 | 0.01150 | 0.01342 | 0.01690 |
| 120 | 2015-06-08～2015-11-27 | +0.24 | 0.01491 | 0.01454 | 0.02053 |
| 120 | 2015-11-30～2016-05-30 | -0.58 | 0.01377 | 0.01464 | 0.01884 |
| 120 | 2016-05-31～2016-11-22 | -0.07 | 0.01767 | 0.01895 | 0.02163 |
| 120 | 2016-11-23～2017-05-24 | +0.20 | 0.01785 | 0.01720 | 0.02979 |
| 120 | 2017-05-25～2017-11-13 | +0.66 | 0.01419 | 0.01233 | 0.01847 |
| 120 | 2017-11-14～2018-05-15 | +0.56 | 0.01092 | 0.01074 | 0.01248 |
| 120 | 2018-05-16～2018-11-02 | -0.64 | 0.01049 | 0.01190 | 0.01473 |
| 120 | 2018-11-05～2019-05-08 | -0.17 | 0.01163 | 0.01275 | 0.01562 |
| 120 | 2019-05-09～2019-10-31 | +0.22 | 0.01268 | 0.01444 | 0.02028 |

### 貢獻集中度的限制

- **兩種對照的重複比例都和現行不同**：甲太少、乙太多，現行在中間，所以「只高於甲」不能說是連續選同一檔造成的，也不能說名單真的比較集中。
- **HHI 高不等於選股不好**：現行名次用到 5 日報酬絕對值，會選到波動比較大的股票，逐股貢獻的絕對值本來就比較大。就算同時高於甲、乙，也只能說比隨機名單集中。
- **是配對帳，不是可以交易的組合**：只比同一批、同樣價格的每筆報酬；把某幾檔的貢獻扣掉不是績效。
- **高於第 95 百分位不是顯著性檢定**，10、20 日與 30 個觀察窗也沒有校正。窗越短，HHI 本來就越高，不同長度不能互比。
- **樣本重疊**：6,098 筆裡，20 日內不重複的只有 2,631 筆；K＝5 的獨立樣本是 244 個名單日。
- **存檔的 `stocks.csv` 有一欄是錯的**：`pool_buys` 應該是同池買進次數，實跑的版本寫成報酬的合計。這一欄沒有用在貢獻、HHI 或結論；看過數字後不重跑，所以存檔照留，程式已修正。
- 只有探索段的短線池，不能推到候選池或其他期間。其餘限制同[名次拆解的限制](#名次拆解的限制)。

## 續榜與雙榜

**只列不判，探索段與已用段都看過，不能當成樣本外證據。** 短線池現行前 5 名裡，「續榜」（前一個名單日已在前 5 名）與「雙榜」（同一天也在候選池前 5 名）的股票，讓名單變好還是變差。各拿掉一次、由同池後面名次遞補，和現行比（[#1937](https://github.com/YiCheng0608/stock-lab/issues/1937)，#1314 第 146 項）。照[研究規則](evidence.md#研究規則)第 9 條的探索性回測做，定義在讀報酬之前核准：[草案 8118143087](https://github.com/YiCheng0608/stock-lab/issues/1937#issuecomment-8118143087)、[決定 8118251497](https://github.com/YiCheng0608/stock-lab/issues/1937#issuecomment-8118251497)。不登記假設、不計入累計、不改正式名單。

### 續榜與雙榜的跑法

```bash
python tools/research/list_overlap_ablation.py --db <研究 DB> --out <新目錄> --lists <evidence/1842> --evidence <evidence/1905>
python tools/research/list_overlap_ablation.py --inventory --out <新目錄> --lists <evidence/1842>
```

- 只讀，拒絕的情況與容器參數同[純量化基線](#純量化基線)。只有探索段與已用段的短線池，沒有換段、換池、換持有期或換定義的選項。
- `--inventory` 只數名單裡的股票代號，不開 DB、不讀價格。整支跑時也先寫這份盤點。
- **先核對**：兩份存證的 `SHA256SUMS`；每一格的日期、現行與同池的每日報酬要和 `evidence/1905` 逐位相同，過了才算那一格拿掉後的報酬；同一批的每一筆與「對同池（每筆）」也要逐位相同；各群貢獻的加總和總差的差 ≤ 1e-12。不符就以 exit 3 停下，不寫結論。
- 輸出：`inventory.json`、`inventory.md`、`cells/`、`daily/`（四份名單的逐日報酬）、`parts/`（同一批每一筆屬於哪一群）、`swaps/`（被拿掉與遞補進來的每一筆）、`summary.md`、`verdict.json`。不含時間（耗時在 `timings.json`），重跑逐位元相同。

### 續榜與雙榜的定義

- **續榜**：前一個名單日在**現行**短線池前 5 名裡，不是遞補後的名單。每段第一個名單日沒有前一天，記「不知道」：不當新進，也不拿掉。
- **雙榜**：同一個名單日在候選池前 5 名裡。
- **拿掉**：從當天的短線池拿掉整群，不只前 5 名裡的，其餘順序不變，取前 5 名。兩刀各做一次，不疊在一起。買進前已下市的先拿掉再取；鎖漲停、停牌的不遞補，都和現行相同。不足 5 檔時有幾檔買幾檔，每檔仍是五分之一，其餘留現金；實跑扣掉已下市的再數，兩刀都是 0 天。
- **差**：現行 − 拿掉後，每日配對、實際成交、扣成本。正數是有這一群比較好。
- **區間、界線與結論**：直接用[名次拆解的定義](#名次拆解的定義)的那一套，只看 K＝5，界線是每日 0.34 ÷ 5 個百分點，兩刀一起 95%（Bonferroni）。10、20 日只列。
- **貢獻**：用名次拆解的同一批。每一筆的貢獻是（這筆淨報酬 − 當天同池平均）÷ 當天買到的檔數，跨日加總後 ÷ 名單日數，加起來就是「對同池（每筆）」。
- **換掉了什麼**：同一批裡，「被拿掉的」在現行前 5 名、不在拿掉後的；「遞補進來的」相反。兩邊並列，不算區間、不下結論。
- **沒有現金的買進**不算買進，見[沒有現金的買進](#沒有現金的買進)。

### 續榜與雙榜的結論

- **兩刀都可以排除有意義的差距**（只看 K＝5，由探索段決定）。現行 − 拿掉續榜，探索段每日 +0.006 個百分點，校正後區間 −0.029～+0.041；現行 − 拿掉雙榜 +0.009，校正後區間 −0.019～+0.037。60 日區塊的區間也都在 ±0.068 之內。
- **已用段自己分不出來。** 續榜 +0.070（校正後 −0.011～+0.152），平均略高於 0.068 的界線，區間含 0；雙榜 +0.031（−0.044～+0.106）。兩個區間都伸到界線之外，所以已用段單獨看，不能排除有意義的差距。照事先寫死的條件，已用段要自己分得出又夠大才會否決，這裡沒有。續榜沒校正的 95% 區間，20 日區塊是 +0.0003～+0.140，不含 0；但 60 日區塊（−0.022～+0.163）與校正後都含 0，不能拿來當作有貢獻。
- **之後怎麼做**：照[核准的表](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8117907800)，不再從這兩刀找改進，名單與報告不分列續榜、雙榜，現行名單不動。
- **各群的貢獻**（K＝5，只描述）：對同池（每筆）的總差探索段 +0.028、已用段 +0.348 個百分點。九種分群在兩段的 95% 區間（未校正）都含 0，看不出哪一群分得出來。
- **換掉了什麼**（K＝5，只列，沒有區間）：探索段拿掉續榜，換掉 1,741 筆，其中 708 筆賺錢，平均 −0.64%；遞補進來 1,740 筆，689 筆賺錢，平均 −0.70%。拿掉雙榜，換掉 1,281 筆，541 筆賺錢，平均 −0.50%；遞補進來 1,288 筆，488 筆賺錢，平均 −0.76%。已用段四個數依序是 +0.33%、−0.68%、−0.18%、−0.28%。
- **四份名單在 K＝5 的每筆淨報酬與整段報酬，兩段都是負的**，包括拿掉後的兩份與同池。
- 到這裡停：不切第三刀、不把兩刀疊在一起、不換前幾名或持有期。重開條件在 `tools/research/topic_notes.json`。

### 續榜與雙榜的結果

2026-12-27 在研究 DB（日線到 2026-11-13）實跑兩次，輸出（`timings.json` 除外）逐位元相同；`tool_commit` `6b9cd4c1`，`definitions_sha256` `992f561a`。對帳全部相符。第 2 次曾被工具的記憶體門檻擋下、沒有讀 DB，之後以同一個 commit、同設定補跑。輸出與 `SHA256SUMS` 在 `stock-lab-data/evidence/1937/`，不進 Git；耗時見[研究工具的耗時](../ops/RESEARCH_DB.md#研究工具的耗時與記憶體)。

**不是盲的**：現行與同池的每日報酬、對同池（每筆）的總差、現行的每筆淨報酬、勝率與尾損，在 [#1905](#名次拆解) 與 [#1926](#貢獻集中度) 就看過，逐股貢獻也看過。兩群各自的報酬與拿掉後名單的報酬是第一次看。

**拿掉一群：實際成交、扣成本，每日（百分點）**

| 段 | K | 拿掉 | 天數 | 現行 − 拿掉後，每日平均 | 95% 區間 | 校正後區間 | 校正後區間（60 日區塊） | 最小可偵測差距（校正後） | 界線 | 要多少交易日 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 5（主看） | 續榜 | 1242 | +0.006 | -0.025～+0.037 | -0.029～+0.041 | -0.030～+0.042 | 0.048 | 0.068 | 626 |
| 探索段 | 5（主看） | 雙榜 | 1242 | +0.009 | -0.016～+0.034 | -0.019～+0.037 | -0.022～+0.040 | 0.039 | 0.068 | 401 |
| 探索段 | 10 | 續榜 | 1242 | +0.006 | -0.016～+0.029 | -0.020～+0.032 | -0.018～+0.031 | 0.035 | 0.034 | 1353 |
| 探索段 | 10 | 雙榜 | 1242 | +0.009 | -0.008～+0.026 | -0.010～+0.028 | -0.010～+0.028 | 0.026 | 0.034 | 739 |
| 探索段 | 20 | 續榜 | 1242 | +0.001 | -0.014～+0.016 | -0.016～+0.018 | -0.016～+0.018 | 0.023 | 0.017 | 2346 |
| 探索段 | 20 | 雙榜 | 1242 | +0.009 | -0.005～+0.022 | -0.007～+0.024 | -0.007～+0.024 | 0.021 | 0.017 | 1910 |
| 已用段 | 5（主看） | 續榜 | 513 | +0.070 | +0.000～+0.140 | -0.011～+0.152 | -0.041～+0.182 | 0.110 | 0.068 | 1350 |
| 已用段 | 5（主看） | 雙榜 | 513 | +0.031 | -0.034～+0.095 | -0.044～+0.106 | -0.062～+0.124 | 0.102 | 0.068 | 1150 |
| 已用段 | 10 | 續榜 | 513 | +0.030 | -0.019～+0.078 | -0.027～+0.086 | -0.037～+0.097 | 0.077 | 0.034 | 2602 |
| 已用段 | 10 | 雙榜 | 513 | +0.040 | -0.002～+0.082 | -0.009～+0.089 | -0.014～+0.095 | 0.066 | 0.034 | 1945 |
| 已用段 | 20 | 續榜 | 513 | +0.004 | -0.028～+0.037 | -0.034～+0.043 | -0.035～+0.044 | 0.051 | 0.017 | 4681 |
| 已用段 | 20 | 雙榜 | 513 | +0.018 | -0.013～+0.050 | -0.019～+0.056 | -0.022～+0.059 | 0.050 | 0.017 | 4423 |

**四份名單並列**

| 段 | K | 名單 | 每日平均（百分點） | 整段報酬 | 最大回撤 | 賣出筆數 | 每筆淨報酬 | 勝率 | 尾損 p05 | 買進 | 成交率 | 沒買到：鎖漲停／不能買 | 段末未賣 | 沒有現金 | 平均投入 | 獨立樣本 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 5（主看） | 現行前 5 名 | -0.124 | -81.19% | -81.69% | 6173 | -0.62% | 39.3% | -10.31% | 6173 | 99.7% | 14／3 | 0 | 0 | 79.5% | 247 |
| 探索段 | 5（主看） | 拿掉續榜 | -0.129 | -82.02% | -82.17% | 6172 | -0.64% | 39.0% | -9.97% | 6172 | 99.7% | 15／3 | 0 | 0 | 79.5% | 247 |
| 探索段 | 5（主看） | 拿掉雙榜 | -0.133 | -82.92% | -83.32% | 6180 | -0.68% | 38.4% | -9.71% | 6180 | 99.8% | 8／2 | 0 | 0 | 79.7% | 247 |
| 探索段 | 5（主看） | 同池等權 | -0.128 | -80.72% | -80.93% | 34366 | -0.68% | 38.4% | -8.38% | 34366 | 99.9% | 35／12 | 0 | 0 | 79.7% | 247 |
| 探索段 | 10 | 現行前 5 名 | -0.029 | -37.52% | -42.90% | 6148 | -0.28% | 44.0% | -13.34% | 6148 | 99.7% | 14／3 | 0 | 0 | 89.1% | 123 |
| 探索段 | 10 | 拿掉續榜 | -0.035 | -41.25% | -45.51% | 6147 | -0.33% | 43.5% | -13.35% | 6147 | 99.7% | 15／3 | 0 | 0 | 89.0% | 123 |
| 探索段 | 10 | 拿掉雙榜 | -0.037 | -43.51% | -48.50% | 6155 | -0.37% | 43.2% | -13.01% | 6155 | 99.8% | 8／2 | 0 | 0 | 89.2% | 123 |
| 探索段 | 10 | 同池等權 | -0.034 | -38.42% | -42.40% | 34220 | -0.40% | 43.4% | -11.22% | 34220 | 99.9% | 35／12 | 0 | 0 | 89.2% | 123 |
| 探索段 | 20 | 現行前 5 名 | +0.005 | -4.00% | -32.89% | 6098 | 0.07% | 44.9% | -17.59% | 6098 | 99.7% | 14／3 | 0 | 0 | 93.3% | 61 |
| 探索段 | 20 | 拿掉續榜 | +0.004 | -4.09% | -34.10% | 6097 | 0.07% | 45.3% | -17.22% | 6097 | 99.7% | 15／3 | 0 | 0 | 93.2% | 61 |
| 探索段 | 20 | 拿掉雙榜 | -0.003 | -12.94% | -34.46% | 6105 | -0.09% | 44.7% | -17.16% | 6105 | 99.8% | 8／2 | 0 | 0 | 93.4% | 61 |
| 探索段 | 20 | 同池等權 | -0.002 | -7.63% | -27.05% | 33935 | -0.12% | 45.9% | -15.27% | 33935 | 99.9% | 35／12 | 0 | 0 | 93.4% | 61 |
| 已用段 | 5（主看） | 現行前 5 名 | -0.024 | -19.57% | -43.72% | 2530 | -0.14% | 42.2% | -14.61% | 2530 | 99.4% | 15／0 | 0 | 0 | 78.9% | 101 |
| 已用段 | 5（主看） | 拿掉續榜 | -0.094 | -43.40% | -48.91% | 2529 | -0.46% | 40.9% | -14.58% | 2529 | 99.4% | 15／1 | 0 | 0 | 78.9% | 101 |
| 已用段 | 5（主看） | 拿掉雙榜 | -0.054 | -30.55% | -42.73% | 2533 | -0.24% | 40.9% | -14.12% | 2533 | 99.5% | 12／0 | 0 | 0 | 79.0% | 101 |
| 已用段 | 5（主看） | 同池等權 | -0.103 | -44.18% | -46.64% | 19832 | -0.52% | 40.7% | -13.39% | 19832 | 99.4% | 120／4 | 0 | 0 | 79.0% | 101 |
| 已用段 | 10 | 現行前 5 名 | +0.083 | 40.29% | -27.72% | 2505 | 0.80% | 43.4% | -18.25% | 2505 | 99.4% | 15／0 | 0 | 0 | 87.8% | 50 |
| 已用段 | 10 | 拿掉續榜 | +0.054 | 21.38% | -34.26% | 2504 | 0.50% | 43.1% | -18.44% | 2504 | 99.4% | 15／1 | 0 | 0 | 87.9% | 50 |
| 已用段 | 10 | 拿掉雙榜 | +0.043 | 15.31% | -29.01% | 2508 | 0.46% | 43.1% | -17.75% | 2508 | 99.5% | 12／0 | 0 | 0 | 87.9% | 50 |
| 已用段 | 10 | 同池等權 | +0.019 | 4.16% | -30.09% | 19661 | 0.23% | 43.8% | -16.98% | 19661 | 99.4% | 119／4 | 0 | 0 | 87.9% | 50 |
| 已用段 | 20 | 現行前 5 名 | +0.096 | 50.02% | -30.06% | 2455 | 2.17% | 45.7% | -23.46% | 2455 | 99.4% | 15／0 | 0 | 0 | 91.0% | 24 |
| 已用段 | 20 | 拿掉續榜 | +0.092 | 47.34% | -31.93% | 2454 | 2.05% | 46.3% | -23.87% | 2454 | 99.4% | 15／1 | 0 | 0 | 91.0% | 24 |
| 已用段 | 20 | 拿掉雙榜 | +0.078 | 37.66% | -29.75% | 2458 | 1.73% | 45.5% | -22.87% | 2458 | 99.5% | 12／0 | 0 | 0 | 91.1% | 24 |
| 已用段 | 20 | 同池等權 | +0.079 | 40.79% | -28.47% | 19332 | 1.94% | 47.1% | -22.31% | 19332 | 99.4% | 119／4 | 0 | 0 | 91.0% | 24 |

**換掉了什麼（同一批，只列）**

| 段 | K | 拿掉 | 哪一邊 | 買進筆數 | 賺錢的筆數 | 平均每筆淨報酬 | 沒買到的筆數 | 鎖漲停／不能買／沒有現金 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 5 | 續榜 | 被拿掉的 | 1741 | 708 | -0.64% | 5 | 4／1／0 |
| 探索段 | 5 | 續榜 | 遞補進來的 | 1740 | 689 | -0.70% | 6 | 5／1／0 |
| 探索段 | 5 | 雙榜 | 被拿掉的 | 1281 | 541 | -0.50% | 9 | 7／2／0 |
| 探索段 | 5 | 雙榜 | 遞補進來的 | 1288 | 488 | -0.76% | 2 | 1／1／0 |
| 探索段 | 10 | 續榜 | 被拿掉的 | 1741 | 788 | -0.26% | 5 | 4／1／0 |
| 探索段 | 10 | 續榜 | 遞補進來的 | 1740 | 755 | -0.44% | 6 | 5／1／0 |
| 探索段 | 10 | 雙榜 | 被拿掉的 | 1281 | 588 | 0.14% | 9 | 7／2／0 |
| 探索段 | 10 | 雙榜 | 遞補進來的 | 1288 | 542 | -0.28% | 2 | 1／1／0 |
| 探索段 | 20 | 續榜 | 被拿掉的 | 1741 | 771 | 0.14% | 5 | 4／1／0 |
| 探索段 | 20 | 續榜 | 遞補進來的 | 1740 | 794 | 0.15% | 6 | 5／1／0 |
| 探索段 | 20 | 雙榜 | 被拿掉的 | 1281 | 574 | 0.84% | 9 | 7／2／0 |
| 探索段 | 20 | 雙榜 | 遞補進來的 | 1288 | 561 | 0.06% | 2 | 1／1／0 |
| 已用段 | 5 | 續榜 | 被拿掉的 | 590 | 253 | 0.33% | 7 | 7／0／0 |
| 已用段 | 5 | 續榜 | 遞補進來的 | 589 | 223 | -0.68% | 8 | 7／1／0 |
| 已用段 | 5 | 雙榜 | 被拿掉的 | 629 | 283 | -0.18% | 9 | 9／0／0 |
| 已用段 | 5 | 雙榜 | 遞補進來的 | 632 | 255 | -0.28% | 6 | 6／0／0 |
| 已用段 | 10 | 續榜 | 被拿掉的 | 590 | 259 | 1.02% | 7 | 7／0／0 |
| 已用段 | 10 | 續榜 | 遞補進來的 | 589 | 255 | -0.07% | 8 | 7／1／0 |
| 已用段 | 10 | 雙榜 | 被拿掉的 | 629 | 278 | 1.06% | 9 | 9／0／0 |
| 已用段 | 10 | 雙榜 | 遞補進來的 | 632 | 275 | -0.04% | 6 | 6／0／0 |
| 已用段 | 20 | 續榜 | 被拿掉的 | 590 | 251 | 2.25% | 7 | 7／0／0 |
| 已用段 | 20 | 續榜 | 遞補進來的 | 589 | 266 | 1.72% | 8 | 7／1／0 |
| 已用段 | 20 | 雙榜 | 被拿掉的 | 629 | 278 | 2.78% | 9 | 9／0／0 |
| 已用段 | 20 | 雙榜 | 遞補進來的 | 632 | 276 | 1.05% | 6 | 6／0／0 |

**各群對「對同池（每筆）」的貢獻（同一批，只描述）**

| 段 | K | 哪一群 | 買進筆數 | 貢獻（百分點） | 貢獻的 95% 區間（未校正） | 這一群每筆對同池（百分點） | 每筆淨報酬 | 勝率 | 尾損 p05 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 5 | **對同池（每筆）** |  | +0.0277 |  |  |  |  |  |
| 探索段 | 5 | 續榜 | 1741 | +0.0030 | -0.11～+0.12 | +0.01 | -0.64% | 40.7% | -10.83% |
| 探索段 | 5 | 不是續榜 | 4352 | +0.0238 | -0.12～+0.17 | +0.03 | -0.62% | 38.8% | -10.09% |
| 探索段 | 5 | 不知道（每段第一個名單日） | 5 | +0.0009 | -0.00～+0.00 | +1.12 | -1.13% | 40.0% | -6.19% |
| 探索段 | 5 | 雙榜 | 1281 | +0.0488 | -0.07～+0.17 | +0.24 | -0.50% | 42.2% | -11.29% |
| 探索段 | 5 | 不是雙榜 | 4817 | -0.0211 | -0.16～+0.12 | -0.03 | -0.66% | 38.6% | -9.88% |
| 探索段 | 5 | 只續榜 | 1233 | +0.0183 | -0.05～+0.09 | +0.09 | -0.54% | 39.6% | -10.09% |
| 探索段 | 5 | 只雙榜 | 773 | +0.0641 | -0.02～+0.15 | +0.51 | -0.25% | 41.5% | -10.80% |
| 探索段 | 5 | 續榜又雙榜 | 508 | -0.0152 | -0.08～+0.05 | -0.18 | -0.88% | 43.3% | -12.49% |
| 探索段 | 5 | 都不是 | 3579 | -0.0403 | -0.15～+0.07 | -0.07 | -0.70% | 38.2% | -9.71% |
| 探索段 | 10 | **對同池（每筆）** |  | +0.0750 |  |  |  |  |  |
| 探索段 | 10 | 續榜 | 1741 | +0.0242 | -0.14～+0.19 | +0.09 | -0.26% | 45.3% | -13.46% |
| 探索段 | 10 | 不是續榜 | 4352 | +0.0511 | -0.15～+0.25 | +0.07 | -0.28% | 43.6% | -13.33% |
| 探索段 | 10 | 不知道（每段第一個名單日） | 5 | -0.0003 | -0.00～+0.00 | -0.31 | -4.85% | 20.0% | -10.10% |
| 探索段 | 10 | 雙榜 | 1281 | +0.1208 | -0.05～+0.29 | +0.58 | 0.14% | 45.9% | -14.53% |
| 探索段 | 10 | 不是雙榜 | 4817 | -0.0457 | -0.24～+0.15 | -0.06 | -0.39% | 43.6% | -12.99% |
| 探索段 | 10 | 只續榜 | 1233 | +0.0232 | -0.08～+0.13 | +0.12 | -0.19% | 44.8% | -12.87% |
| 探索段 | 10 | 只雙榜 | 773 | +0.1197 | +0.00～+0.24 | +0.95 | 0.52% | 45.7% | -13.84% |
| 探索段 | 10 | 續榜又雙榜 | 508 | +0.0010 | -0.09～+0.09 | +0.03 | -0.44% | 46.3% | -16.30% |
| 探索段 | 10 | 都不是 | 3579 | -0.0686 | -0.20～+0.07 | -0.12 | -0.46% | 43.2% | -13.10% |
| 探索段 | 20 | **對同池（每筆）** |  | +0.1269 |  |  |  |  |  |
| 探索段 | 20 | 續榜 | 1741 | +0.0537 | -0.25～+0.36 | +0.19 | 0.14% | 44.3% | -19.63% |
| 探索段 | 20 | 不是續榜 | 4352 | +0.0712 | -0.23～+0.37 | +0.10 | 0.03% | 45.2% | -17.13% |
| 探索段 | 20 | 不知道（每段第一個名單日） | 5 | +0.0021 | -0.00～+0.01 | +2.59 | 4.68% | 60.0% | -4.72% |
| 探索段 | 20 | 雙榜 | 1281 | +0.2219 | -0.07～+0.52 | +1.07 | 0.84% | 44.8% | -20.14% |
| 探索段 | 20 | 不是雙榜 | 4817 | -0.0950 | -0.41～+0.22 | -0.12 | -0.14% | 44.9% | -17.01% |
| 探索段 | 20 | 只續榜 | 1233 | +0.0052 | -0.19～+0.20 | +0.03 | 0.09% | 44.8% | -17.88% |
| 探索段 | 20 | 只雙榜 | 773 | +0.1735 | -0.02～+0.36 | +1.38 | 1.22% | 45.9% | -18.41% |
| 探索段 | 20 | 續榜又雙榜 | 508 | +0.0484 | -0.11～+0.21 | +0.59 | 0.25% | 43.1% | -21.48% |
| 探索段 | 20 | 都不是 | 3579 | -0.1023 | -0.31～+0.11 | -0.17 | -0.22% | 45.0% | -16.81% |
| 已用段 | 5 | **對同池（每筆）** |  | +0.3476 |  |  |  |  |  |
| 已用段 | 5 | 續榜 | 590 | +0.1629 | -0.12～+0.45 | +0.66 | 0.33% | 42.9% | -15.22% |
| 已用段 | 5 | 不是續榜 | 1860 | +0.1889 | -0.25～+0.62 | +0.24 | -0.25% | 42.0% | -13.93% |
| 已用段 | 5 | 不知道（每段第一個名單日） | 5 | -0.0042 | -0.01～+0.01 | -2.06 | -5.26% | 0.0% | -9.14% |
| 已用段 | 5 | 雙榜 | 629 | -0.0081 | -0.29～+0.27 | -0.03 | -0.18% | 45.0% | -15.80% |
| 已用段 | 5 | 不是雙榜 | 1826 | +0.3557 | -0.14～+0.86 | +0.47 | -0.10% | 41.1% | -13.62% |
| 已用段 | 5 | 只續榜 | 370 | +0.1711 | -0.03～+0.38 | +1.11 | 0.56% | 41.6% | -13.70% |
| 已用段 | 5 | 只雙榜 | 407 | +0.0024 | -0.20～+0.21 | +0.01 | -0.22% | 45.2% | -15.21% |
| 已用段 | 5 | 續榜又雙榜 | 220 | -0.0082 | -0.18～+0.16 | -0.09 | -0.05% | 45.0% | -17.77% |
| 已用段 | 5 | 都不是 | 1453 | +0.1866 | -0.19～+0.57 | +0.31 | -0.25% | 41.1% | -13.55% |
| 已用段 | 10 | **對同池（每筆）** |  | +0.6571 |  |  |  |  |  |
| 已用段 | 10 | 續榜 | 590 | +0.2088 | -0.16～+0.58 | +0.86 | 1.02% | 43.9% | -18.60% |
| 已用段 | 10 | 不是續榜 | 1860 | +0.4496 | -0.15～+1.05 | +0.60 | 0.96% | 43.7% | -17.74% |
| 已用段 | 10 | 不知道（每段第一個名單日） | 5 | -0.0013 | -0.00～+0.00 | -0.63 | -3.15% | 20.0% | -5.65% |
| 已用段 | 10 | 雙榜 | 629 | +0.1437 | -0.19～+0.47 | +0.56 | 1.06% | 44.2% | -21.06% |
| 已用段 | 10 | 不是雙榜 | 1826 | +0.5134 | -0.26～+1.29 | +0.70 | 0.93% | 43.5% | -17.19% |
| 已用段 | 10 | 只續榜 | 370 | +0.1834 | -0.11～+0.47 | +1.21 | 1.27% | 43.5% | -17.18% |
| 已用段 | 10 | 只雙榜 | 407 | +0.1204 | -0.11～+0.35 | +0.73 | 1.34% | 44.2% | -19.97% |
| 已用段 | 10 | 續榜又雙榜 | 220 | +0.0253 | -0.21～+0.26 | +0.27 | 0.60% | 44.5% | -22.80% |
| 已用段 | 10 | 都不是 | 1453 | +0.3292 | -0.24～+0.90 | +0.56 | 0.85% | 43.6% | -17.09% |
| 已用段 | 20 | **對同池（每筆）** |  | +0.4801 |  |  |  |  |  |
| 已用段 | 20 | 續榜 | 590 | +0.1568 | -0.41～+0.72 | +0.66 | 2.25% | 42.5% | -23.68% |
| 已用段 | 20 | 不是續榜 | 1860 | +0.3170 | -0.49～+1.13 | +0.43 | 2.16% | 46.7% | -23.45% |
| 已用段 | 20 | 不知道（每段第一個名單日） | 5 | +0.0064 | -0.01～+0.02 | +3.14 | -1.41% | 40.0% | -7.55% |
| 已用段 | 20 | 雙榜 | 629 | +0.2350 | -0.32～+0.79 | +0.92 | 2.78% | 44.2% | -25.66% |
| 已用段 | 20 | 不是雙榜 | 1826 | +0.2451 | -0.88～+1.37 | +0.34 | 1.96% | 46.2% | -22.57% |
| 已用段 | 20 | 只續榜 | 370 | -0.0027 | -0.36～+0.35 | -0.01 | 1.15% | 42.2% | -22.03% |
| 已用段 | 20 | 只雙榜 | 407 | +0.0720 | -0.21～+0.35 | +0.43 | 2.09% | 44.7% | -24.56% |
| 已用段 | 20 | 續榜又雙榜 | 220 | +0.1594 | -0.29～+0.61 | +1.80 | 4.09% | 43.2% | -27.12% |
| 已用段 | 20 | 都不是 | 1453 | +0.2450 | -0.62～+1.11 | +0.43 | 2.18% | 47.2% | -22.66% |

**60／120 日窗的複利報酬差（K＝5，百分點，只描述）**

| 段 | 拿掉 | 窗 | 不重疊的窗 | 中位數 | 最差 | 現行贏幾窗 | 註 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 續榜 | 60 | 20 | -0.48 | -5.65 | 7 |  |
| 探索段 | 續榜 | 120 | 10 | -0.52 | -7.09 | 4 |  |
| 探索段 | 雙榜 | 60 | 20 | +0.63 | -7.28 | 11 |  |
| 探索段 | 雙榜 | 120 | 10 | +1.38 | -7.18 | 6 |  |
| 已用段 | 續榜 | 60 | 8 | +3.87 | -7.19 | 7 | 樣本不足 |
| 已用段 | 續榜 | 120 | 4 | +3.70 | +0.37 | 4 | 樣本不足 |
| 已用段 | 雙榜 | 60 | 8 | +0.10 | -4.69 | 4 | 樣本不足 |
| 已用段 | 雙榜 | 120 | 4 | +1.87 | -4.66 | 3 | 樣本不足 |

**不看報酬的盤點**

| 段 | 名單日 | 前 5 名檔數 | 只續榜 | 只雙榜 | 兩者都是 | 都不是 | 不知道 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 1242（2014-12-05～2019-12-30） | 6210 | 1258 | 787 | 519 | 3641 | 5 |
| 已用段 | 513（2024-09-30～2026-11-12） | 2565 | 387 | 423 | 233 | 1517 | 5 |

| 段 | 拿掉 | 占前 5 名 | 占整個池 | 拿掉後和現行的重疊 | 一天拿掉 0／1／2／3／4／5 檔的天數 | 遞補不足 5 檔的天數 | 遞補的原名次（中位數／最深） | 只拿掉前 5 名裡的話，會遞補進來的同一群 | 名單自己的續留比例：現行 → 拿掉後 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 續榜 | 1,777／6,205（28.6%） | 4,641／34,492（13.5%） | 71.4% | 203／496／364／159／19／0 | 0 | 7／10 | 351 | 28.6% → 6.9% |
| 探索段 | 雙榜 | 1,306／6,210（21.0%） | 1,777／34,515（5.1%） | 79.0% | 368／513／294／63／4／0 | 0 | 6／10 | 95 | 28.6% → 23.9% |
| 已用段 | 續榜 | 620／2,560（24.2%） | 1,817／20,058（9.1%） | 75.8% | 114／219／139／37／3／0 | 0 | 6／10 | 79 | 24.2% → 5.0% |
| 已用段 | 雙榜 | 658／2,565（25.7%） | 1,107／20,089（5.5%） | 74.3% | 108／203／157／39／6／0 | 0 | 6／9 | 63 | 24.2% → 17.0% |

### 續榜與雙榜的限制

- **「可以排除」只到界線為止**：排除的是每日 0.34 ÷ 5 個百分點以上的差，不是證明沒有差；而且來自探索段，已用段的區間比界線寬。
- **續榜照現行名單認**：前一天遞補進來、今天又在拿掉後名單上的不算續榜，所以拿掉後的名單自己還有 6.9%（探索段）、5.0%（已用段）的名額會續留。
- **兩刀的差不能相加**：同時是續榜與雙榜的，探索段 519 檔次、已用段 233 檔次；遞補進來的也不是同一批。
- **貢獻和拿掉的差是兩件事**：貢獻是現行 5 個位置的帳，不看換誰進來。
- **換掉了什麼的兩邊沒有配對**，同一天的筆數可以不同，重疊持有的每一筆都算，不能當成差距的檢定。
- **已用段短**：K＝5 只有 101 個獨立樣本，60／120 日窗的窗數不足。
- 只有短線池，不能推到候選池。其餘限制同[名次拆解的限制](#名次拆解的限制)。

## 早年段

**只列不判：2014-12 以前有 74 個登記的假設判定過，不能當成乾淨的樣本外證據。** 兩個池的現行前 5 名，在現行定義沒讀過的 2012-05～2014-12，扣成本後有沒有賺、有沒有贏同池（[#1950](https://github.com/YiCheng0608/stock-lab/issues/1950)，#1314 第 158 項）。照[研究規則](evidence.md#研究規則)第 9 條的探索性回測做；第 9 條只准讀探索段與已用段，2014-12 以前這一段由[決定 8127723317](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8127723317) 另外核准。定義在讀報酬之前核准：[核准的表](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8127723317)、[草案 8128156301](https://github.com/YiCheng0608/stock-lab/issues/1950#issuecomment-8128156301)、[決定 8128191444](https://github.com/YiCheng0608/stock-lab/issues/1950#issuecomment-8128191444)。不登記假設、不計入累計、不改正式名單。

### 早年段的跑法

```bash
python tools/research/early_history.py --db <研究 DB> --out <新目錄> --lists <evidence/1842> --evidence <evidence> --jobs 3
python tools/research/early_history.py --inventory --db <研究 DB> --out <新目錄> --lists <evidence/1842> --jobs 3
```

- 只讀，拒絕的情況與容器參數同[純量化基線](#純量化基線)。沒有換段、換池、換持有期或換定義的選項。
- `--inventory` 只重建名單、數檔數與缺值，不算報酬。
- **先核對**：存證的 `SHA256SUMS`；重建的探索段名單和 `evidence/1842` 相同；探索段 6 格的前 5 名每日淨報酬和 `evidence/1896`、同池和 `evidence/1905` 逐位相同。全過才算早年段，不符就以 exit 3 停下。
- 輸出：`ranks/`（兩段的名單）、`cells/`、`daily/`（前 5 名、同池、加權指數的逐日報酬）、`batch/`（同一批買進）、`summary.md`。不含時間（耗時在 `timings.json`），重跑逐位元相同。

### 早年段的定義

- **只換一個輸入**：2014-12-01 以前的上櫃三大法人讀 `finmind_institutional_daily`（[來源](../DATA_SOURCES.md#上櫃三大法人早年finmind)）。沒有列是缺值，不當 0；5 天缺任何一天就沒有 5 日比率。上市股與 2014-12-01 起一律是官方值。
- **名單日**：短線池 2012-05-08 起（上市法人滿 5 天），候選池 2013-02-18 起（第一批月營收公布後的第一個交易日）。每一筆都在 2014-12-04 以前到期，和探索段不共用任何一天的報酬。
- **名單、名次、進出場、成交與成本**：和[純量化基線](#純量化基線)相同。[沒有現金的買進](#沒有現金的買進)不算買進。
- **E**：前 5 名已賣出的每一筆，扣成本後的平均。**X**：前 5 名減同池等權，每日淨報酬差的平均。
- **主看**短線池 K＝5、候選池 K＝20，兩個一起 95%（Bonferroni）。區間直接用[名次拆解的定義](#名次拆解的定義)那一套，界線是每日 0.34 ÷ K 個百分點。其他格、對加權指數與同一批都只列。
- **落在哪一列**由上往下：兩種區塊的校正後區間都整段 < 0；E > 0 而且 X > 0（只看平均的正負）；其他。

### 早年段的結論

- **候選池早年等於少一個來源**：當時漲跌幅是 7%，「漲停級漲幅」占前 5 名的比例從探索段的 36.3% 降到 0.1%，所以早年的候選池和現在的不完全一樣。#1905 在探索段拿掉這個來源，前 5 名重疊 82.7%，差距分不出來（[名次拆解的結果](#名次拆解)）。
- **短線池（K＝5）：不支持決策條件第 4 點。** E 是 −0.90%；X 平均是負的（每日 −0.038 個百分點），但分不出來，校正後區間 −0.101～+0.025，60 日區塊 −0.120～+0.045。要分得出每日 0.068 的差，20 日區塊要 1,018 個交易日、60 日區塊要 1,660 個，現在有 641 個，還差 377 與 1,019 個。
- **候選池（K＝20）：平均為正，但分不出來。** E 是 +0.87%；X 每日 +0.015 個百分點，校正後區間 −0.023～+0.053，60 日區塊 −0.025～+0.055。界線是每日 0.017，40 日區塊要 3,948 個交易日、60 日區塊要 4,229 個，現在有 447 個，還差 3,501 與 3,782 個。
- **對加權指數**（只列，95% 區間未校正）：短線池 K＝5 每日 −0.214 個百分點（−0.295～−0.134）；候選池 K＝20 每日 +0.010（−0.063～+0.082），分不出來。
- **之後怎麼做**，照[核准的表](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8127723317)：短線池落在「其他」，這段歷史不支持第 4 點；候選池落在「E > 0 而且 X > 0」，但分不出來，而且少一個來源。兩件事都在 #1 問過，使用者 2026-12-28 決定（[#1 決定 8133724328](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8133724328)）：
  - 短線區現在結束，定案不獨立推薦；做法見[向前紀錄](#向前紀錄)。
  - 波段區照原計畫累積 60 個交易日，不用這段歷史代替。趨勢區不變。之後改了：提案不等 60 個交易日，改看[歷史回測](#歷史回測)；趨勢區在 2026-12-31 併進波段區（[#1 決定 8249839906](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8249839906)）。
- 到這裡停：不換起日、持有期、名次或缺值的處理。重開條件在 `tools/research/topic_notes.json`。

### 早年段的結果

2026-12-28 在研究 DB（日線到 2026-11-13）實跑兩次，輸出（`timings.json` 除外）逐位元相同；`tool_commit` `363891df`，`definitions_sha256` `3c56e8cd`。對帳全部相符。輸出與 `SHA256SUMS` 在 `stock-lab-data/evidence/1950/`，不進 Git；耗時見[研究工具的耗時](../ops/RESEARCH_DB.md#研究工具的耗時與記憶體)。

| 池 | K | E：每筆淨報酬 | X：每日平均 | X 校正後區間 | X 校正後區間（60 日區塊） | 界線 | 交易日 | 要多少交易日（兩種區塊） | 還差多少交易日 | 落在哪一列 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 短線池 | 5（主看） | -0.90% | -0.038 | -0.101～+0.025 | -0.120～+0.045 | 0.068 | 641 | 1018 ／ 1660 | 377 ／ 1019 | 其他：這段歷史不支持決策條件第 4 點 |
| 候選池 | 20（主看） | 0.87% | +0.015 | -0.023～+0.053 | -0.025～+0.055 | 0.017 | 447 | 3948 ／ 4229 | 3501 ／ 3782 | E > 0 而且 X > 0（只看平均的正負，分不分得出來看區間）：不用這段歷史代替 60 日（[決定](#早年段的結論)） |

**上櫃缺法人的差別**（只列名單，不另算報酬）

| 池 | 上櫃股算不出 5 日比率：早年段 | 探索段 2015～2019 年 | 不用 FinMind 重建，前 5 名的重疊 |
| --- | --- | --- | ---: |
| 短線池 | 2012 年 6.3%、2013 年 4.1%、2014 年 1.5% | 0.1～1.7% | 94.9% |
| 候選池 | 2013 年 21.3%、2014 年 13.9% | 2.0～5.6% | 91.5% |

**每日差的區間（百分點）**

| 池 | K | 比較 | 交易日 | 平均 | 95% 區間 | 95% 區間（60 日區塊） | 校正後區間 | 校正後區間（60 日區塊） |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 短線池 | 5（主看） | 前 5 名 − 同池 | 641 | -0.038 | -0.092～+0.017 | -0.107～+0.032 | -0.101～+0.025 | -0.120～+0.045 |
| 短線池 | 5（主看） | 前 5 名 − 加權指數 | 641 | -0.214 | -0.295～-0.134 | -0.313～-0.116 | -0.308～-0.121 | -0.332～-0.097 |
| 短線池 | 5（主看） | 前 5 名自己 | 641 | -0.180 | -0.280～-0.080 | -0.299～-0.061 | -0.296～-0.064 | -0.322～-0.038 |
| 短線池 | 10 | 前 5 名 − 同池 | 641 | -0.019 | -0.063～+0.025 | -0.073～+0.035 | -0.070～+0.032 | -0.083～+0.045 |
| 短線池 | 10 | 前 5 名 − 加權指數 | 641 | -0.085 | -0.149～-0.021 | -0.158～-0.012 | -0.159～-0.011 | -0.171～+0.001 |
| 短線池 | 10 | 前 5 名自己 | 641 | -0.051 | -0.136～+0.035 | -0.145～+0.043 | -0.149～+0.048 | -0.162～+0.061 |
| 短線池 | 20 | 前 5 名 − 同池 | 641 | -0.003 | -0.042～+0.035 | -0.046～+0.040 | -0.048～+0.042 | -0.054～+0.048 |
| 短線池 | 20 | 前 5 名 − 加權指數 | 641 | -0.028 | -0.082～+0.026 | -0.085～+0.029 | -0.091～+0.035 | -0.095～+0.040 |
| 短線池 | 20 | 前 5 名自己 | 641 | +0.007 | -0.074～+0.087 | -0.077～+0.091 | -0.087～+0.101 | -0.093～+0.107 |
| 候選池 | 5 | 前 5 名 − 同池 | 447 | +0.046 | -0.017～+0.110 | -0.020～+0.113 | -0.028～+0.121 | -0.035～+0.127 |
| 候選池 | 5 | 前 5 名 − 加權指數 | 447 | -0.101 | -0.207～+0.006 | -0.227～+0.026 | -0.224～+0.023 | -0.254～+0.053 |
| 候選池 | 5 | 前 5 名自己 | 447 | -0.065 | -0.190～+0.060 | -0.217～+0.088 | -0.210～+0.080 | -0.250～+0.121 |
| 候選池 | 10 | 前 5 名 − 同池 | 447 | +0.031 | -0.009～+0.072 | -0.019～+0.081 | -0.016～+0.078 | -0.029～+0.092 |
| 候選池 | 10 | 前 5 名 − 加權指數 | 447 | -0.013 | -0.086～+0.059 | -0.094～+0.067 | -0.097～+0.070 | -0.112～+0.085 |
| 候選池 | 10 | 前 5 名自己 | 447 | +0.023 | -0.069～+0.114 | -0.079～+0.125 | -0.083～+0.128 | -0.101～+0.146 |
| 候選池 | 20（主看） | 前 5 名 − 同池 | 447 | +0.015 | -0.017～+0.047 | -0.018～+0.048 | -0.023～+0.053 | -0.025～+0.055 |
| 候選池 | 20（主看） | 前 5 名 − 加權指數 | 447 | +0.010 | -0.063～+0.082 | -0.072～+0.092 | -0.076～+0.096 | -0.090～+0.109 |
| 候選池 | 20（主看） | 前 5 名自己 | 447 | +0.046 | -0.046～+0.137 | -0.052～+0.144 | -0.062～+0.154 | -0.073～+0.164 |

**成交與每筆**

| 池 | K | 名單 | 第一個名單日 | 最後一個名單日 | 最後一個交易日 | 名單日 | 獨立樣本 | 買進 | 鎖漲停 | 停牌或沒有日線 | 段末沒賣掉 | 沒有現金 | 已賣出 | 每筆淨報酬 | 勝率 | 尾損 p05 | 整段報酬 | 最大回撤 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 短線池 | 5（主看） | 前 5 名 | 2012-05-08 | 2014-11-27 | 2014-12-04 | 637 | 127 | 3173 | 10 | 2 | 0 | 0 | 3173 | -0.90% | 36.5% | -8.60% | -69.83% | -71.10% |
| 短線池 | 5（主看） | 同池等權 | 2012-05-08 | 2014-11-27 | 2014-12-04 | 637 | 127 | 17642 | 28 | 6 | 0 | 0 | 17642 | -0.73% | 37.9% | -7.07% | -60.82% | -61.55% |
| 短線池 | 10 | 前 5 名 | 2012-05-08 | 2014-11-20 | 2014-12-04 | 632 | 63 | 3148 | 10 | 2 | 0 | 0 | 3148 | -0.48% | 42.2% | -10.47% | -30.54% | -33.76% |
| 短線池 | 10 | 同池等權 | 2012-05-08 | 2014-11-20 | 2014-12-04 | 632 | 63 | 17516 | 28 | 6 | 0 | 0 | 17516 | -0.37% | 43.2% | -8.95% | -20.35% | -23.69% |
| 短線池 | 20 | 前 5 名 | 2012-05-08 | 2014-11-06 | 2014-12-04 | 622 | 31 | 3098 | 10 | 2 | 0 | 0 | 3098 | 0.15% | 47.9% | -14.85% | 0.81% | -18.86% |
| 短線池 | 20 | 同池等權 | 2012-05-08 | 2014-11-06 | 2014-12-04 | 622 | 31 | 17278 | 27 | 6 | 0 | 0 | 17278 | 0.04% | 47.8% | -12.67% | 4.01% | -13.35% |
| 候選池 | 5 | 前 5 名 | 2013-02-18 | 2014-11-27 | 2014-12-04 | 443 | 88 | 2186 | 29 | 0 | 0 | 0 | 2186 | -0.31% | 42.4% | -11.16% | -27.69% | -37.17% |
| 候選池 | 5 | 同池等權 | 2013-02-18 | 2014-11-27 | 2014-12-04 | 443 | 88 | 17594 | 120 | 4 | 0 | 0 | 17594 | -0.56% | 39.2% | -9.18% | -40.23% | -42.50% |
| 候選池 | 10 | 前 5 名 | 2013-02-18 | 2014-11-20 | 2014-12-04 | 438 | 43 | 2161 | 29 | 0 | 0 | 0 | 2161 | 0.16% | 45.8% | -12.88% | 7.42% | -17.35% |
| 候選池 | 10 | 同池等權 | 2013-02-18 | 2014-11-20 | 2014-12-04 | 438 | 43 | 17394 | 120 | 4 | 0 | 0 | 17394 | -0.10% | 43.8% | -11.49% | -5.59% | -22.13% |
| 候選池 | 20（主看） | 前 5 名 | 2013-02-18 | 2014-11-06 | 2014-12-04 | 428 | 21 | 2112 | 28 | 0 | 0 | 0 | 2112 | 0.87% | 47.4% | -16.96% | 19.65% | -16.73% |
| 候選池 | 20（主看） | 同池等權 | 2013-02-18 | 2014-11-06 | 2014-12-04 | 428 | 21 | 16997 | 118 | 4 | 0 | 0 | 16997 | 0.63% | 47.3% | -15.31% | 12.62% | -17.88% |

**早年段＋探索段**（探索段先前看過，不下結論；區間未校正）

| 池 | K | E：早年段 | E：合併 | X：早年段 | X：合併 | 95% 區間 | 95% 區間（60 日區塊） | 對加權指數：合併 | 95% 區間 | 合併交易日 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 短線池 | 5（主看） | -0.90% | -0.71% | -0.038 | -0.010 | -0.044～+0.024 | -0.045～+0.025 | -0.171 | -0.220～-0.121 | 1883 |
| 短線池 | 10 | -0.48% | -0.35% | -0.019 | -0.003 | -0.027～+0.022 | -0.029～+0.024 | -0.064 | -0.104～-0.024 | 1883 |
| 短線池 | 20 | 0.15% | 0.10% | -0.003 | +0.003 | -0.018～+0.024 | -0.018～+0.025 | -0.022 | -0.058～+0.013 | 1883 |
| 候選池 | 5 | -0.31% | -0.45% | +0.046 | +0.034 | -0.009～+0.078 | -0.014～+0.082 | -0.119 | -0.182～-0.055 | 1689 |
| 候選池 | 10 | 0.16% | 0.30% | +0.031 | +0.050 | +0.018～+0.081 | +0.015～+0.085 | +0.005 | -0.046～+0.055 | 1689 |
| 候選池 | 20（主看） | 0.87% | 0.90% | +0.015 | +0.026 | +0.001～+0.052 | +0.001～+0.052 | +0.013 | -0.033～+0.060 | 1689 |

**同一批買進，5／10／20 日**（每筆，百分點；未校正）

| 池 | K | 名單日 | 筆數 | 每筆淨報酬 | ÷ K | 勝率 | 尾損 p05 | 對同池 | 95% 區間 | 對加權指數 | 95% 區間 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 短線池 | 5 | 622 | 3098 | -0.94% | -0.187 | 36.3% | -8.66% | -0.21 | -0.55～+0.13 | -1.11 | -1.60～-0.61 |
| 短線池 | 10 | 622 | 3098 | -0.53% | -0.053 | 41.8% | -10.55% | -0.18 | -0.69～+0.33 | -0.88 | -1.59～-0.17 |
| 短線池 | 20 | 622 | 3098 | 0.15% | +0.007 | 47.9% | -14.85% | -0.04 | -0.86～+0.77 | -0.62 | -1.69～+0.45 |
| 候選池 | 5 | 428 | 2112 | -0.36% | -0.073 | 41.8% | -11.17% | +0.19 | -0.16～+0.54 | -0.53 | -1.12～+0.06 |
| 候選池 | 10 | 428 | 2112 | 0.11% | +0.011 | 45.4% | -12.89% | +0.22 | -0.21～+0.65 | -0.20 | -0.97～+0.57 |
| 候選池 | 20 | 428 | 2112 | 0.87% | +0.044 | 47.4% | -16.96% | +0.21 | -0.47～+0.88 | +0.19 | -1.17～+1.54 |

**不看報酬的盤點：短線池**

| 段 | 年 | 名單日 | 平均檔數 | 最少～最多 | 不滿 5 檔的天數 | 前 5 名裡的上櫃 | 漲停級漲幅命中 | 母體上櫃檔數 | 上櫃當天缺外資 | 上櫃沒有 5 日比率 | 母體上市檔數 | 上市當天缺外資 | 上市沒有 5 日比率 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 早年段 | 2012 | 168 | 27.1 | 20～57 | 0 | 6.7% | 0 | 6 | 2.8% | 6.3% | 90 | 0.1% | 0.2% |
| 早年段 | 2013 | 246 | 28.0 | 20～54 | 0 | 9.4% | 0 | 9 | 1.1% | 4.1% | 101 | 0.1% | 0.5% |
| 早年段 | 2014 | 227 | 28.0 | 20～47 | 0 | 10.2% | 0 | 11 | 0.3% | 1.5% | 106 | 0.1% | 0.2% |
| 探索段 | 2014 | 20 | 25.2 | 21～31 | 0 | 14.0% | 0 | 10 | 1.0% | 4.8% | 85 | 0.2% | 0.8% |
| 探索段 | 2015 | 244 | 25.9 | 20～47 | 0 | 15.8% | 0 | 12 | 0.0% | 0.1% | 93 | 0.0% | 0.2% |
| 探索段 | 2016 | 244 | 25.5 | 20～48 | 0 | 9.8% | 0 | 8 | 0.5% | 1.7% | 83 | 0.1% | 0.4% |
| 探索段 | 2017 | 246 | 29.4 | 20～53 | 0 | 16.4% | 0 | 19 | 0.4% | 1.4% | 105 | 0.2% | 0.8% |
| 探索段 | 2018 | 247 | 29.4 | 20～60 | 0 | 13.4% | 0 | 19 | 0.2% | 1.0% | 115 | 0.1% | 0.2% |
| 探索段 | 2019 | 241 | 28.9 | 20～52 | 0 | 14.2% | 0 | 17 | 0.0% | 0.1% | 106 | 0.1% | 0.2% |

**不看報酬的盤點：候選池**

| 段 | 年 | 名單日 | 平均檔數 | 最少～最多 | 不滿 5 檔的天數 | 前 5 名裡的上櫃 | 漲停級漲幅命中 | 母體上櫃檔數 | 上櫃當天缺外資 | 上櫃沒有 5 日比率 | 母體上市檔數 | 上市當天缺外資 | 上市沒有 5 日比率 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 早年段 | 2013 | 220 | 40.0 | 40～40 | 0 | 26.1% | 1 | 108 | 8.8% | 21.3% | 358 | 0.8% | 2.8% |
| 早年段 | 2014 | 227 | 40.0 | 40～40 | 0 | 32.6% | 1 | 144 | 5.7% | 13.9% | 389 | 0.5% | 1.6% |
| 探索段 | 2014 | 20 | 40.0 | 40～40 | 0 | 39.0% | 0 | 102 | 3.3% | 9.5% | 316 | 1.2% | 4.2% |
| 探索段 | 2015 | 244 | 40.0 | 40～40 | 0 | 30.9% | 736 | 103 | 2.1% | 5.6% | 326 | 0.3% | 0.8% |
| 探索段 | 2016 | 244 | 40.0 | 40～40 | 0 | 30.6% | 748 | 94 | 1.7% | 5.2% | 290 | 0.4% | 1.4% |
| 探索段 | 2017 | 246 | 40.0 | 40～40 | 0 | 34.1% | 1337 | 121 | 1.4% | 5.2% | 347 | 0.7% | 2.5% |
| 探索段 | 2018 | 247 | 40.0 | 40～40 | 0 | 32.6% | 1456 | 109 | 1.1% | 3.7% | 331 | 0.4% | 1.4% |
| 探索段 | 2019 | 241 | 40.0 | 40～40 | 0 | 31.0% | 744 | 97 | 0.6% | 2.0% | 318 | 0.1% | 0.3% |

### 早年段的限制

- **不是乾淨的樣本外**：2014-12 以前的行情有 74 個登記的假設判定過。沒讀過的只是現行兩個池的定義。
- **「分不出來」不等於沒有差別**，是交易日不夠。候選池只有 21 個獨立樣本，60 日區塊只有 7 個。
- **上市三大法人從 2012-05-02 才有**，所以短線池不能再往前延；候選池另受月營收 2013-02 起的限制。
- **上櫃的投信與自營商**沒有官方核對過；候選池的上櫃股缺值比探索段多。
- **上櫃法人的可得日**是照現在的公布時間定的（當天收盤後），早年當時幾點公布沒有查證（[來源](../DATA_SOURCES.md#上櫃三大法人早年finmind)）。
- **2013 年以前的上櫃減資沒有還原**：官方的上櫃減資停止買賣從 2013 年才有，之前的價格跳動留在日線裡。會影響短線池 2012 年的上櫃股，以及候選池 2013 年初往回看 240 日的高點；影響多大沒有量化。
- **第一批月營收**沒有前一個月可比，「由負轉正」那條不會命中。
- **合併那張表**有看過的探索段，候選池 K＝10、20 的未校正區間不含 0 也不能當證據。
- 其餘限制同[名次拆解的限制](#名次拆解的限制)。

## 多策略疊加

**只列不判，兩段都是歷史，不能當成樣本外證據。** 把登記過、還在前瞻的五個策略（H2、X4、F2、P2、A1）疊起來，勝率會不會變高（[#1985](https://github.com/YiCheng0608/stock-lab/issues/1985)，#1314 第 160 項）。兩種疊法分開看：**並列**是五個各放五分之一的錢；**共振**是同一檔股票同時被別的策略持有或選到。照[研究規則](evidence.md#研究規則)第 9 條的探索性回測做，定義在讀報酬之前核准：[四項與怎麼處理](https://github.com/YiCheng0608/stock-lab/issues/1314#issuecomment-8231425291)、[草案 8233010305](https://github.com/YiCheng0608/stock-lab/issues/1985#issuecomment-8233010305)、[決定 8233064571](https://github.com/YiCheng0608/stock-lab/issues/1985#issuecomment-8233064571)。不登記假設、不計入累計，不改正式名單、C1 與前瞻紀錄。

### 多策略疊加的跑法

```bash
python tools/research/strategy_stack.py --db <研究 DB> --source <存證> --out <新目錄> --inventory
python tools/research/strategy_stack.py --db <研究 DB> --source <存證> --out <新目錄>
```

- 只讀。探索段用當初各策略存下來的 `equity.csv`、`trades.csv`、`picks.csv`，每個檔的 SHA256 寫死在工具裡；已用段呼叫各來源工具的 `run_one` 重跑，不經過判定、不讀寫登記紀錄。沒有換策略、換權重、換窗口或換門檻的選項。
- `--inventory` 只數買賣日與代號，寫出的檔沒有金額。
- **先核對**：五個來源工具的版本與 `definitions_sha256` 和前瞻清單相同；探索段的並列、五個成分與兩兩相關和 #1316 公布的差 ≤ 1e-12；已用段的 H2 和 #864 的存證逐格相同。不符就以 exit 3 停下。
- 輸出：`inventory.json`、`inventory.md`、`used/`（五個策略的淨值、名單、成交）、`daily/`、`buys/`（每一筆買進屬於哪一種）、`result.json`、`summary.md`。耗時只在 `timings.json`，其餘重跑逐位元相同。

### 多策略疊加的定義

- **窗口**：五個策略都買進過的那天起。探索段 2014-08-15～2019-12-31；已用段主看 2024-11-15～2026-08-14，到 2026-11-13 的全段只列（原因見[限制](#多策略疊加的限制)）。
- **20 日勝率**：每一個往後 20 個交易日都在窗口內的起點，扣成本後的 20 日複利報酬大於母體同期的比例。窗口互相重疊，剛好相等不算贏。並列對合成的母體，單一策略對各自的母體。
- **並列**：同 C1，每天回到各五分之一，不計再平衡的成本。主看並列的勝率減五個單一策略勝率的平均；最好的那個只列。
- **共振**：買進日前一個交易日 T 收盤後，別的策略已經持有同一個代號，或它 T 的前 20 名有這個代號。T 收盤才賣掉的不算持有；自己重複持有不算；兩個交易所的同一代號算同一檔。
- **共振的差**：同一策略、同一買進日裡，共振的平均減只有自己的平均，以 n₁n₂ ÷（n₁＋n₂）加權。主看 H2、X4、F2 合成一個數字；P2、A1 的買進日太少（到期的探索段 21 個、已用段 7 個），只列。每筆報酬扣掉買賣成本；段末還沒到期的不算；到期賣不掉的用段末以前最後一個能成交的收盤價，另列「不算」與「當成全部賠光」。已用段的買進日到 2026-08-14，賣出讀到 2026-11-13。
- **區間**：和[動能差距](#動能差距)同一支函式，60 與 120 日兩種區塊都列。
- **一起輸的對照**：其他四個策略的輸贏序列各自循環錯開隨機天數，10,000 次、種子 1985。只列。
- **結論的條件**：並列要兩段都高 5 個百分點以上，而且最大回撤不比五個的中位數深，才請使用者決定要不要做研究預覽。共振要兩段都多 0.34 個百分點以上、探索段兩種區間都大於 0，才登記成前瞻觀察；探索段兩種區間的上緣都小於 0.34 且已用段的差小於 0.34，就不拿它排序；其餘是分不出來。

### 多策略疊加的結論

- **並列的勝率比單一策略的平均高，但近兩年沒有達到事先定的門檻。** 探索段 70.0% 對 59.7%，差 +10.32 個百分點；已用段 56.8% 對 52.0%，差 +4.84，低於 5，95% 區間 −14.89～+24.57（120 日區塊）、−4.25～+13.93（60 日區塊），都含 0。回撤那一條兩段都符合。全段的差是 +3.48，落在同一列。照事先寫死的條件**不提案**，C1 照舊只當前瞻紀錄。
- **和母體的差距比較穩，不是賺比較多。** 每天等權合成，並列對母體的每日多賺在算術上就等於五個的平均（探索段 0.0361%、已用段 0.0096%）。20 日超額的標準差，並列是 1.38%（探索段）、1.47%（已用段），五個的平均是 2.65%、3.27%；勝率較高來自這個差距的波動較小，是推論，沒有另外檢定。
- **不是比較不會跌**：已用段並列的最大回撤 −29.41%，只比五個的中位數淺 0.65 個百分點；最長水下 258 日，比五個裡的四個都長。
- **就算過了也只是弱證據**：五個都沒有優勢時，已用段（424 日）碰巧差到 5 個百分點以上的機會約 20%～22%（模擬 4,000 次，常態、逐日獨立，沒有算回撤那一條）。探索段會過，讀報酬之前從 #1316 的數字就推得出來。
- **和最好的單一策略比**：已用段的並列（56.8%）低於最好的 H2（65.2%），事先不會知道是它；探索段的並列（70.0%）高於最好的 P2（67.7%）。只列，沒有區間。
- **對加權指數，已用段平均落後、探索段平均領先，但都分不出來**：已用段年化 −19.60%（t −1.65；120 日區塊 −40.82%～+1.62%，60 日區塊 −36.12%～−3.08%）；探索段年化 +7.70%（t 1.86；120 日區塊 +0.71%～+14.70%，60 日區塊 −0.23%～+15.63%）。兩段都是一種區塊含 0、另一種不含，要兩種都不含才算分得出來。區間是跑完後從存下的每日報酬另外算的，不在事先的定義裡。
- **共振分不出來。** 主看的差探索段 +1.22 個百分點（120 日區塊 −0.70～+3.14、60 日區塊 −0.41～+2.85），已用段 −1.67（−11.08～+7.74、−6.86～+3.52），兩段方向相反、區間都含 0。最小可偵測差距 2.30～11.73，遠大於 0.34；這是量不出來，不是沒有好處。到 2026-11-13 的全段也是 −1.67（−11.06～+7.72、−6.84～+3.50），同樣分不出來。探索段的 A1 差 +5.53，但只有 21 個買進日，沒有區間，不能單獨拿出來用。
- **同一段時間一起輸**：20 日窗裡五個輸四個以上，探索段 11.6%，錯開時間的對照平均 8.8%（95% 範圍 5.9%～11.9%）；已用段 18.0%，對照 16.0%（10.4%～21.7%）。兩段都在對照的 95% 範圍內，探索段靠近上緣。
- 到這裡停：不挑兩兩組合、不換權重、不加策略、不換窗口或門檻。重開條件在 `tools/research/topic_notes.json`。

### 多策略疊加的結果

2026-12-31 在研究 DB（日線到 2026-11-13）實跑兩次，輸出（`timings.json` 除外）逐檔相同；`tool_commit` `fe541e74`，`definitions_sha256` `3dfad40e`，對帳全部相符。輸出與 `SHA256SUMS` 在 `stock-lab-data/evidence/1985/`，不進 Git；耗時見[研究工具的耗時](../ops/RESEARCH_DB.md#研究工具的耗時與記憶體)。

**不是盲的**：探索段的並列與五個成分的 t、年化、回撤在 #1316 就公布過，H2 的已用段在 #864 看過。20 日勝率、共振的差，以及 X4、F2、P2、A1 的已用段是第一次看。

**並列 − 五個的平均，20 日勝率（百分點）**

| 段 | 窗數 | 並列的勝率 | 五個的平均 | 最好的一個 | 差 | 95% 區間（120 日區塊） | 95% 區間（60 日區塊） | 最小可偵測差距 | 要多少交易日（120／60 日區塊） | 並列的最大回撤 | 五個的中位數 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 1302 | 70.0% | 59.7% | P2 | +10.32 | +4.92～+15.72 | +5.37～+15.28 | 7.5%／7.0% | 2938／2549 | -24.11% | -27.76% |
| 已用段（主看） | 405 | 56.8% | 52.0% | H2 | +4.84 | -14.89～+24.57 | -4.25～+13.93 | 24.6%／12.3% | 9801／2467 | -29.41% | -30.06% |
| 已用段全段（只列） | 465 | 55.9% | 52.4% | H2 | +3.48 | -11.10～+18.06 | -3.47～+10.44 | 18.2%／9.5% | 6144／1688 | -29.41% | -30.06% |

**並列與單一策略**

| 段 | 對象 | 20 日勝率 | 20 日賺錢的比例 | 對母體 t | 對母體年化 | 對加權指數年化 | 對加權指數 t | 最大回撤 | 最長水下日數 | 平均持股檔數 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 五個並列 | 70.0% | 63.5% | 5.31 | 9.11% | 7.70% | 1.86 | -24.11% | 440 | 291.7 |
| 探索段 | H2 | 56.1% | 64.9% | 1.91 | 5.51% | 3.60% | 0.98 | -19.26% | 327 | 216.7 |
| 探索段 | X4 | 56.1% | 58.4% | 2.52 | 7.76% | 6.60% | 1.33 | -27.76% | 448 | 59.7 |
| 探索段 | F2 | 58.1% | 58.9% | 1.95 | 5.46% | 3.69% | 0.99 | -24.56% | 456 | 62.7 |
| 探索段 | P2 | 67.7% | 63.3% | 3.24 | 14.85% | 13.75% | 1.97 | -37.08% | 389 | 19.7 |
| 探索段 | A1 | 60.6% | 64.0% | 2.64 | 11.97% | 10.87% | 1.71 | -33.20% | 351 | 19.7 |
| 已用段（主看） | 五個並列 | 56.8% | 64.2% | 0.59 | 2.42% | -19.60% | -1.65 | -29.41% | 258 | 330.6 |
| 已用段（主看） | H2 | 65.2% | 65.7% | 0.86 | 6.64% | -14.35% | -1.09 | -29.47% | 169 | 240.4 |
| 已用段（主看） | X4 | 48.1% | 63.0% | -0.50 | -4.58% | -25.56% | -1.91 | -30.06% | 271 | 63.5 |
| 已用段（主看） | F2 | 46.9% | 60.7% | 0.47 | 3.90% | -17.09% | -1.45 | -23.30% | 212 | 68.6 |
| 已用段（主看） | P2 | 55.3% | 64.7% | 1.10 | 10.80% | -12.79% | -0.76 | -36.17% | 185 | 19.7 |
| 已用段（主看） | A1 | 44.2% | 60.7% | -0.58 | -4.64% | -28.22% | -1.85 | -34.88% | 224 | 19.7 |

**同一個 20 日窗有幾個策略輸給母體**

| 段 | 輸 0／1／2／3／4／5 個的窗數 | 平均輸幾個 | 輸 4 個以上 | 錯開後的平均 | 錯開後的 95% 範圍 | 錯開後 ≥ 實際的比例 |
| --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 165／286／392／308／127／24 | 2.01 | 11.6% | 8.8% | 5.9%～11.9% | 4.2% |
| 已用段（主看） | 23／70／119／120／60／13 | 2.40 | 18.0% | 16.0% | 10.4%～21.7% | 25.8% |
| 已用段全段（只列） | 32／80／132／137／69／15 | 2.38 | 18.1% | 15.6% | 10.3%～21.3% | 19.7% |

**共振 − 只有自己，每筆扣成本後（百分點）**

| 段 | 策略 | 差 | 95% 區間（120 日區塊） | 95% 區間（60 日區塊） | 最小可偵測差距 | 要多少交易日（120／60 日區塊） | 共振筆數 | 只有自己筆數 | 共振每筆 | 只有自己每筆 | 共振勝率 | 只有自己勝率 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | H2、X4、F2（主看） | +1.22 | -0.70～+3.14 | -0.41～+2.85 | 2.67%／2.30% | 77940／57816 | 43087 | 32522 | 3.21% | 2.00% | 51.6% | 52.6% |
| 探索段 | H2 | +1.44 | -0.11～+3.00 | +0.01～+2.87 | 2.16%／2.02% | 51000／44659 | 8118 | 17040 | 3.78% | 2.03% | 55.4% | 53.5% |
| 探索段 | X4 | +1.43 | -2.17～+5.03 | -1.69～+4.55 | 5.00%／4.40% | 273271／211545 | 16585 | 8641 | 3.71% | 1.78% | 50.4% | 49.7% |
| 探索段 | F2 | +0.73 | -1.45～+2.92 | -1.33～+2.79 | 3.04%／2.91% | 100817／92656 | 18384 | 6841 | 2.51% | 2.21% | 51.0% | 54.2% |
| 探索段 | P2 | +1.38 | — | — | — | — | 241 | 178 | 5.10% | 4.65% | 53.5% | 55.6% |
| 探索段 | A1 | +5.53 | — | — | — | — | 250 | 170 | 7.10% | -0.02% | 58.8% | 40.6% |
| 已用段（主看） | H2、X4、F2（主看） | -1.67 | -11.08～+7.74 | -6.86～+3.52 | 11.73%／7.11% | 504583／185302 | 12896 | 12395 | 6.51% | 7.61% | 51.9% | 50.6% |
| 已用段（主看） | H2 | -6.68 | -22.99～+9.63 | -14.62～+1.26 | 20.33%／10.88% | 1516592／434292 | 2213 | 6154 | 4.73% | 10.42% | 52.5% | 55.3% |
| 已用段（主看） | X4 | +4.00 | -25.12～+33.12 | -8.42～+16.42 | 36.30%／17.01% | 4832032／1061533 | 5174 | 3288 | 6.51% | 1.74% | 50.2% | 40.1% |
| 已用段（主看） | F2 | -3.51 | -19.26～+12.24 | -13.04～+6.02 | 19.63%／13.06% | 1413797／625378 | 5509 | 2953 | 7.22% | 8.28% | 53.1% | 52.7% |
| 已用段（主看） | P2 | -1.28 | — | — | — | — | 76 | 64 | 8.57% | 5.89% | 52.6% | 50.0% |
| 已用段（主看） | A1 | -3.49 | — | — | — | — | 70 | 70 | 2.66% | 4.99% | 44.3% | 41.4% |

**到期賣不掉的換一種算法（主看的差）**

| 段 | 買進日數 | 最後一個買進日 | 最後收盤價（主看） | 不算 | 當成全部賠光 |
| --- | --- | --- | --- | --- | --- |
| 探索段 | 1262 | 2019-10-07 | +1.22 | +1.21 | +1.39 |
| 已用段（主看） | 424 | 2026-08-14 | -1.67 | -1.68 | -1.54 |
| 已用段全段（只列） | 425 | 2026-08-17 | -1.67 | -1.68 | -1.53 |

### 多策略疊加的限制

- **選擇偏差**：五個策略是在探索段與驗證段表現好才留下來的，探索段的數字偏高。已用段沒有參與挑選，但只有約兩年：並列的 405 個窗只有 6 個 60 日區塊、3 個 120 日區塊，共振是 7 個與 3 個。
- **2026Q2 季報的缺口**：研究 DB 那一季 1,989 列裡有 1,985 列是快照來源，沒有 P2、A1 要用的 `report_format`。2026-08-14 收盤後的名單 P2 是空的、A1 等於用雜湊排序抽 20 檔，所以**從 2026-08-17 起 P2、A1 不能用**，主看的窗口停在前一個交易日。沒有補資料，也沒有改來源工具。
- **窗口互相重疊**，20 日勝率的有效樣本遠少於窗數；區塊少時，區間本身也不準。
- **「要多少交易日」在區塊少時偏大**：表裡的算法沿用現在的 t 分位，而並列的已用段只有 3 個 120 日區塊，分位很大。同樣的波動、讓分位跟著天數變，9,801 天約是 2,900 天，60 日區塊的 2,467 天約是 1,700 天。都是粗估，假設之後的波動和已用段一樣。
- **持股數沒有對齊**：並列平均持有約 292～331 檔不同的股票，P2、A1 只有約 20 檔，分散本身就會讓波動變小。改成同樣檔數等於改各策略凍結的前 20 名，存證也沒有每檔每天的價格，所以沒有做。
- **共振不是隨機分到的**：被兩個策略選到的股票本來就比較像（例如 X4 與 F2 的日超額相關在已用段是 0.52），差別可能來自股票的性質。它也是每筆的比較，不是可以交易的組合。
- **到期賣不掉的**探索段有 240 筆（H2 215、F2 25）；當成全部賠光時探索段的差是 +1.39，不改變結論。下市或轉板、賣不掉的部位照定義一直算「持有」，會讓之後同代號的買進算成共振；改成到期後就不算，探索段的差是 +1.246、已用段不變，結論也不變。
- 並列不計每天回到等權的成本，實際會比較差。

## 第一批歷史初篩

**初篩，不是策略有效的證據。** 初篩當時沒有登記；提名的 REV 後來在 [#2007](https://github.com/YiCheng0608/stock-lab/issues/2007) 登記成前瞻觀察（初篩提名），沒有跑過驗證段（[REV 的登記](evidence.md#rev-的登記)）。同樣買 20 檔，把 H2 名單裡的幾檔換掉，每筆扣成本後能不能賺得比較多（[#2004](https://github.com/YiCheng0608/stock-lab/issues/2004)，#1314 第 170 項）。規則是 #1 [決定 8270763259](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8270763259) 與 [補充 8271346031](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8271346031)：只讀探索段，一批最多提名一個，不判定、不改正式名單。定義在讀報酬之前凍結：[送審](https://github.com/YiCheng0608/stock-lab/issues/2004#issuecomment-8271211932)、[決定](https://github.com/YiCheng0608/stock-lab/issues/2004#issuecomment-8271350567)、[凍結紀錄](https://github.com/YiCheng0608/stock-lab/issues/2004#issuecomment-8271378803)。

### 第一批歷史初篩的跑法

```bash
python tools/research/first_screen.py --db <研究 DB> --source <#1985 存證的 out/source> --out <新目錄> --inventory
python tools/research/first_screen.py --db <研究 DB> --source <#1985 存證的 out/source> --out <新目錄>
```

- 只讀。沒有換段、訊號、檔數或種子的選項。`--inventory` 只數名單，不算報酬。
- **先對帳**：H2 整個探索段重跑，淨值、名單、成交和 #864 的存證逐格相同才往下算，不同就以 exit 3 停下。#864 在 [#922](https://github.com/YiCheng0608/stock-lab/issues/922) 之前跑，所以只有這一步用當時的 ±10%，其餘都用依日期的漲跌幅。
- 輸出：`definitions.json`（凍結的定義）、`results.json`（整批結果）、`report.json`、`summary.md`、`trades.csv`（每一席的每筆報酬）、`inventory.json`、`h2/`（對帳檔）。耗時只在 `timings.json`，其餘重跑逐位元相同。

### 第一批歷史初篩的定義

| 代號 | 角色 | 做法 |
| --- | --- | --- |
| SEAT | 補席 | H2、X4、F2 輪流各取一檔，湊滿 20 檔；先取的榜每個名單日往後移一個，重複的往下一名，算給先取到的榜 |
| TAIL | 補席的對照，不提名 | 同 SEAT，但每榜只取第 11～20 名 |
| REV | 排除 | 拿掉月營收年增率最低的 5 檔 |
| PB | 排除 | 拿掉股價淨值比最高的 5 檔 |
| INST | 排除 | 拿掉三大法人 20 日淨買超 ÷ 均量最少的 5 檔 |

- **底名單**：凍結的 H2（前 20 名，持有 60 日）。排除的由 H2 第 21～25 名遞補。
- **時點**：三個排除訊號一律算到 T−1，因為法人與淨值比是 T 收盤後才公布。缺值不排除。INST 在 2014-12 底以前不換，因為上櫃法人資料從 2014-12-01 才有。
- **窗口**：名單日 2014-08-14～2019-10-04 共 1,262 個，都能在探索段內持有滿 60 日；後半從 2017-03-15 起。
- **每筆**：買到的每一筆扣買賣成本後的平均。買不到的留現金；到段末還沒賣掉的用最後能成交的收盤價扣賣出成本。
- **隨機對照**：同一天換同樣檔數，1,000 個種子。排除的遞補者相同；補席的從 X4、F2 各補同樣席數。兩種抽法：每天重抽，以及同一檔整年用同一個亂數。只做每天重抽會低估雜訊，因為三個排除訊號會讓同一檔連續約 2 天被換掉，每天重抽只有約 1.2 天；SEAT、TAIL 差得少，是 1.7 天對 1.6 天。
- **分數**：（和 H2 的差 − 自己隨機名單的平均）÷ 自己隨機名單的標準差。門檻是每個種子取整批最高分，再取第 95 百分位。
- **提名**：前半、後半的平均都比 H2 高，而且兩種抽法裡較低的分數大於較高的門檻；過線的取全期差最大的一個。
- **沒有開的**：「排除融資增加最多的」，C3（第四輪）已經用同一個機制、同一個角色試過。

### 第一批歷史初篩的結論

- **提名 REV：拿掉月營收年增率最低的 5 檔。** 每筆 3.16%，H2 是 2.60%，差 +0.56 個百分點（95% 區間 120 日區塊 +0.22～+0.91、60 日區塊 +0.25～+0.87）。前半 +0.63（120 日區塊 −0.16～+1.42，含 0；60 日區塊 +0.05～+1.20），後半 +0.50（+0.11～+0.88、+0.13～+0.86）。分數 2.65，門檻 2.27。最多只能提名為前瞻觀察，因為 H2 讀過驗證段；登記時要把這一批 5 個全部計入累計。
- **這 0.56 裡約 0.21 不是營收的功勞。** 隨機拿掉 5 檔、換上同樣的第 21～25 名，平均也多 0.21 個百分點。分前後半看的區間在[限制](#第一批歷史初篩的限制)。
- **拿掉的確實比較差**：被拿掉的每筆 1.18%，遞補的 3.43%，差 +2.25（120 日區塊 +0.86～+3.64、60 日區塊 +1.02～+3.48）。前半單獨看，120 日區塊的區間含 0（−0.63～+5.66）。
- **回撤沒有變淺**：REV −21.04%，H2 −20.99%。勝率 55.4% 對 54.1%，年換手 3.75 對 3.77。
- **三榜輪流（SEAT）分不出來**：差 +0.09（120 日區塊 −1.42～+1.61、60 日區塊 −1.32～+1.51），前半平均是負的，但分不出來（−0.09，120 日區塊 −3.41～+3.23、60 日區塊 −2.40～+2.21），分數 0.19。讀報酬之前從 #1985 公開的數字就推得出三榜平均比 H2 高約 0.1，所以這 0.09 不是新的資訊。
- **看不出各榜前幾名比較好**：只取後段的 TAIL 差 +0.14（120 日區塊 −0.79～+1.06、60 日區塊 −0.73～+1.00），沒有比 SEAT 低。三榜各自第 1～7 名減第 8～20 名，區間也都含 0（120 日區塊：H2 −1.52～+0.94、X4 −2.87～+4.04、F2 −2.18～+2.28）。
- **PB、INST 沒有過線**：PB 差 +0.11（120 日區塊 −0.49～+0.71、60 日區塊 −0.41～+0.63），INST 差 +0.11（−0.22～+0.44、−0.16～+0.39），都分不出來；兩個的前半平均都是負的，但也分不出來（PB −0.11，120 日區塊 −1.37～+1.15、60 日區塊 −1.07～+0.85；INST −0.01，−0.69～+0.66、−0.48～+0.46）。全期平均都低於自己的隨機名單（分數 −1.94、−1.27）。
- **三榜會一起賠**：高虧損是虧損占比在該半段的第 80 百分位以上（同值都算，所以比五分之一的日子多）；三個來源同一天都高虧損的日子，前半 4.9%、後半 6.7%；各自錯開時間後平均是 0.9%、1.3%（95% 範圍 0.0%～2.7%、0.3%～2.5%）。錯開會一起打散整個市場的漲跌，所以只能說比各自獨立時更常一起賠，不是原因，也不能當成可交易的對照。
- 到這裡停：不換檔數、門檻、窗口或訊號，不加定義。重開條件在 `tools/research/topic_notes.json`。

### 第一批歷史初篩的結果

2027-01-01 在研究 DB 實跑兩次（日線只讀到 2019-12-31），輸出（`timings.json` 除外）逐檔相同；`tool_commit` `7af93e84`，`definitions_sha256` `bdf92f1b`。輸出與 `SHA256SUMS` 在 `stock-lab-data/evidence/2004/`，不進 Git。一次 1,072 秒、峰值 1.88 GB，第 2 次 1,020 秒（容器 `--memory 3g`）。

**和 H2 比，每筆扣成本後（百分點）**

| 代號 | 每天換掉 | 差 | 95% 區間（120 日區塊） | 95% 區間（60 日區塊） | 每天重抽的平均／分數 | 每年重抽的平均／分數 | 勝率 | 最大回撤 | 年換手 | 20 日視窗贏 H2 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| SEAT | 12.7 檔 | +0.09 | -1.42～+1.61 | -1.32～+1.51 | -0.00／0.97 | +0.01／0.19 | 49.8% | -25.95% | 3.85 | 43.9% |
| TAIL（對照） | 12.4 檔 | +0.14 | -0.79～+1.06 | -0.73～+1.00 | +0.03／1.06 | +0.02／0.25 | 52.9% | -23.62% | 3.94 | 51.8% |
| REV | 5.0 檔 | +0.56 | +0.22～+0.91 | +0.25～+0.87 | +0.21／7.05 | +0.21／2.65 | 55.4% | -21.04% | 3.75 | 66.1% |
| PB | 5.0 檔 | +0.11 | -0.49～+0.71 | -0.41～+0.63 | +0.21／-1.94 | +0.21／-0.77 | 56.3% | -21.60% | 3.77 | 52.5% |
| INST | 4.6 檔 | +0.11 | -0.22～+0.44 | -0.16～+0.39 | +0.17／-1.27 | +0.17／-0.48 | 54.9% | -22.74% | 3.78 | 52.7% |

**前半、後半分開，和 H2 的差（百分點；括號是 95% 區間，120 日區塊／60 日區塊）**

| 代號 | 前半 | 後半 |
| --- | --- | --- |
| SEAT | −0.09（−3.41～+3.23／−2.40～+2.21） | +0.28（−2.11～+2.66／−1.69～+2.25） |
| TAIL（對照） | −0.50（−2.35～+1.36／−2.06～+1.07） | +0.77（−0.07～+1.60／−0.13～+1.67） |
| REV | +0.63（−0.16～+1.42／+0.05～+1.20） | +0.50（+0.11～+0.88／+0.13～+0.86） |
| PB | −0.11（−1.37～+1.15／−1.07～+0.85） | +0.33（−0.48～+1.14／−0.27～+0.93） |
| INST | −0.01（−0.69～+0.66／−0.48～+0.46） | +0.24（−0.30～+0.78／−0.15～+0.63） |

- H2：每筆 2.60%（前半 2.52%、後半 2.67%），勝率 54.1%，最大回撤 -20.99%，年換手 3.77。門檻：每天重抽 2.27、每年重抽 2.25。
- 「20 日視窗贏 H2」是每個 20 個交易日的窗裡報酬高於 H2 的比例，不是贏過大盤或母體，也不是每筆的勝率。
- 百分點的線只列出：整批最好的隨機名單 95% 線，每天重抽 +0.31、每年重抽 +0.89。REV 的差沒有超過後面那一條；那一條幾乎由換 12 檔的 SEAT、TAIL 決定，所以讀報酬前就改成用分數比。

**換出與換入，每筆扣成本後**

| 代號 | 換出 | 換入 | 差（百分點） | 95% 區間（120 日區塊） | 95% 區間（60 日區塊） | 前半的差 | 後半的差 | 換出／換入的勝率 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| SEAT | 2.78% | 2.93% | +0.15 | -2.24～+2.54 | -2.08～+2.37 | -0.15 | +0.43 | 55.8%／48.9% |
| TAIL | 2.38% | 2.60% | +0.22 | -1.27～+1.71 | -1.16～+1.61 | -0.81 | +1.22 | 53.4%／51.4% |
| REV | 1.18% | 3.43% | +2.25 | +0.86～+3.64 | +1.02～+3.48 | +2.51 | +1.98 | 53.4%／58.5% |
| PB | 2.99% | 3.43% | +0.44 | -1.96～+2.83 | -1.65～+2.52 | -0.45 | +1.32 | 49.7%／58.5% |
| INST | 2.83% | 3.31% | +0.48 | -0.93～+1.89 | -0.70～+1.67 | -0.07 | +0.94 | 55.7%／59.1% |

各來源的名次層、三榜同一天同名次的差，以及上表前後半的區間，在存證的 `summary.md`；和 H2 比的前後半區間在 `report.json`。

**買不到與到期賣不掉的換一種算法，和 H2 的差（百分點，沒有算區間）**

| 代號 | 主要算法 | 賣不掉的不算 | 賣不掉的當成全部賠光 | 買不到的算 0 |
| --- | --- | --- | --- | --- |
| SEAT | +0.09 | +0.07 | +0.37 | +0.09 |
| TAIL（對照） | +0.14 | +0.10 | +0.73 | +0.14 |
| REV | +0.56 | +0.58 | +0.50 | +0.56 |
| PB | +0.11 | +0.10 | +0.12 | +0.11 |
| INST | +0.11 | +0.11 | +0.22 | +0.11 |

賣不掉的當成全部賠光時，對照的 TAIL 比 REV 高。

### 第一批歷史初篩的限制

- **提名不是通過。** 探索段已經被一百多個假設看過。BZ5 把趨勢、估值、法人、營收合起來排序，探索段 t 2.93、驗證段 −0.33（反轉）；REV 也可能一樣只在探索段有效。
- **REV 不是盲的**：X4 本來就只取月營收年增率 > 0 的股票；#1985 公開過探索段 H2 裡同時被別的策略持有或選到的，每筆多 1.44 個百分點（95% 區間 120 日區塊 −0.11～+3.00，含 0；60 日區塊 +0.01～+2.87，不含 0）。這一點送審時沒有寫，是跑完之後才補的。
- **後半多出的 0.50 裡，約 0.33 是遞補的，營收那一塊後半分不出來。** 下表看過結果之後才算，只描述、不參與提名（百分點；括號是 95% 區間，120 日區塊／60 日區塊；腳本與輸出在 `stock-lab-data/evidence/2004/review/`）。營收那一塊是 REV 減「隨機拿掉 5 檔、換上同樣的第 21～25 名」的平均，遞補那一塊是後者減 H2：

  | 段 | 營收那一塊 | 遞補那一塊 |
  | --- | --- | --- |
  | 全期 | +0.35（+0.02～+0.69／+0.08～+0.63） | +0.21（+0.03～+0.39／+0.03～+0.39） |
  | 前半 | +0.54（−0.15～+1.23／+0.07～+1.01） | +0.09（−0.26～+0.43／−0.23～+0.41） |
  | 後半 | +0.17（−0.21～+0.54／−0.17～+0.50） | +0.33（+0.07～+0.59／+0.12～+0.54） |

- **隨機對照和 REV 有一點不同**：平均 7.2% 的席次缺營收，REV 不會拿掉它們，隨機對照卻可能拿掉。
- **沒有檢查產業集中**：隨機名單不會集中在同一個產業，營收差的股票可能會，所以實際的雜訊可能比隨機對照大。
- **前半與後半不獨立**：前半最後 60 日買的，賣出落在後半。
- **H2 的前幾名有一部分是雜湊排的**：20 檔裡平均 20% 收在 240 日最高、同分，所以 H2 榜內的名次層本來就比較看不清楚。
- **H2 的數字和 #864、#1985 的存檔略有不同**：2015-05-29 以前的漲跌幅是 7%，#864 當時用 10%，把鎖漲停的當成買得到。全期少買 415 筆，這次的比較期間 21 筆。
- **對帳停過一次**：送審時漏看上一點，第一次實跑停在對帳，沒有算任何定義的報酬；改好對帳後才重跑，定義沒有動。

## 第二批歷史初篩

**初篩，不是策略有效的證據，也沒有登記。** 買進 H2 之後，持有途中出現「該走了」的訊號就換成當天 H2 最前面、還沒持有的一檔，扣掉多換一次的成本後，有沒有比一直抱到期好（[#2012](https://github.com/YiCheng0608/stock-lab/issues/2012)，#1314 第 171 項）。規則見[歷史初篩](evidence.md#歷史初篩)。讀報酬之前就凍結：[裁決](https://github.com/YiCheng0608/stock-lab/issues/1314#issuecomment-8275758110)、[送審](https://github.com/YiCheng0608/stock-lab/issues/2012#issuecomment-8276842033)、[決定](https://github.com/YiCheng0608/stock-lab/issues/2012#issuecomment-8277097534)、[凍結紀錄](https://github.com/YiCheng0608/stock-lab/issues/2012#issuecomment-8277152396)。

### 第二批歷史初篩的跑法

```bash
python tools/research/swap_screen.py --db <研究 DB> --source <#1985 存證的 out/source> --out <新目錄> --inventory
python tools/research/swap_screen.py --db <研究 DB> --source <#1985 存證的 out/source> --out <新目錄> --freeze <freeze.json>
```

- 只讀。`--inventory` 只讀名單、成交量與融資餘額，不讀價格。沒有換段、訊號、門檻或種子的選項。
- `--freeze` 要給 `topic_index.py screen freeze` 產生的檔。和程式的定義不同就拒跑；換股席次和核准的不同，或[重算](https://github.com/YiCheng0608/stock-lab/issues/1314#issuecomment-8275552707)的次數對不上，以 exit 3 停下。
- **先對帳**：H2 整個探索段和 #864 的存證逐格相同（同[第一批](#第一批歷史初篩的跑法)），一直抱到期的每席與淨值也和原引擎相同，才往下算；不同就以 exit 3 停下。
- 輸出：`definitions.json`、`inventory.json`、`screen.json`（給 `screen results`）、`report.json`、`summary.md`、`seats.csv`（每一席抱到期與換股後的報酬）、`h2/`。耗時只在 `timings.json`，其餘重跑逐位元相同。

### 第二批歷史初篩的定義

| 代號 | 持有途中什麼時候換 |
| --- | --- |
| SUP | 買進時也在 X4 或 F2 前 20 名，當天收盤後兩榜都沒有它 |
| MARG | 融資餘額 20 日增加的股數，從低於變成達到或超過前 20 日平均成交量 |
| LIQ | 20 日平均成交量從至少 1,000 張變成低於 1,000 張 |

- **底名單**：凍結的 H2（前 20 名、持有 60 日），名單日 2014-08-14～2019-10-03 共 1,261 批、25,220 席。後半從 2017-03-14 起。
- **時點**：第 1～59 個交易日收盤後決定，次一開盤成交，每席最多換一次，抱到原本的到期日。融資與成交量只用到決定日的前一天。
- **補位**：前一晚 H2 名單裡這一批還沒持有、也沒被預留的最前面一檔；同一天換兩席以上，原名次在前的先挑。
- **賣不掉**（一字跌停、停牌、沒有日線）就留著，每天晚上重選補位、隔天再試；到期日收盤起照原引擎處理。**買不到**就留現金到原到期日。
- **缺量照原因分開**：官方無成交記 0、繼續看（那天沒有融資餘額就當天不判斷、不補值）；減資停牌期間不看，恢復後重新累積，前後不相加，累積滿後第一次看就已經超過門檻的不算觸發；下市、查不出原因、融資餘額沒有紀錄的停止觀察。所有席次都留在分母。
- **隨機換股**：同批、同日、同檔數、同剩餘天數、同成本，1,000 個種子，從當天還持有而且看得到資料的席次抽，不看賣不賣得掉。抽法是每天重抽與每年重抽；分數取低的、門檻取高的。實際訊號會同時打中好幾批裡的同一檔：每天重抽的集中度只有實際的 0.47～0.55 倍，每年重抽是 0.89～1.12 倍。
- **提名**：同[第一批](#第一批歷史初篩的定義)。過線但改善只來自留現金時，不支持換股、不登記，也不改提名第二名。
- **移出的**：法人撤離只數過次數（會換掉 57.91% 的席次），沒有算報酬。

### 第二批歷史初篩的結論

- **沒有提名，整批停。** 三個定義的前半、後半平均都比一直抱到期低，分數也都沒有過線。
- **失去支持（SUP）比一直抱到期差，和隨機換股分不出來。** 每席少 0.40 個百分點（95% 區間 120 日區塊 −0.59～−0.20、60 日區塊 −0.59～−0.21），前後半的區間都整段小於 0。隨機換股平均也少 0.40～0.41。這次只能說沒有比隨機換股好，不能說失去支持沒有用。
- **流動性（LIQ）也比一直抱到期差，但比較勉強，和隨機換股分不出來。** 每席少 0.40（120 日區塊 −0.81～−0.00，上緣貼著 0；60 日區塊 −0.78～−0.02），前半單獨看分不出來（−0.15，120 日區塊 −0.87～+0.56、60 日區塊 −0.84～+0.53）。隨機換股平均也少 0.40。
- **融資擁擠（MARG）和一直抱到期分不出來。** 每席少 0.19（120 日區塊 −0.54～+0.16、60 日區塊 −0.52～+0.14）。它比隨機換股的平均（少 0.09）還低，方向和假設相反；有沒有比隨機差不在事先寫的判定裡，不下結論。
- **換股多付的成本只占一部分。** 每換一席約多付 0.68 個百分點，攤到整份名單是 0.07（SUP）、0.08（MARG）、0.15（LIQ）。其餘的部分沒有事先定好怎麼判，不下結論。
- **不是留現金造成的**：補位買不到的只有 34、60、61 席，沒有一席是沒有可補的。扣掉這些席次，差是 −0.39、−0.18、−0.41。
- 到這裡停：不換門檻、窗口、檔數或補位方式，不反過來用，不只挑 5 日內恢復或沒恢復的席次。重開條件在 `tools/research/topic_notes.json`。

### 第二批歷史初篩的結果

2027-01-01 在研究 DB 實跑兩次（日線只讀到 2019-12-31），輸出（`timings.json` 除外）逐檔相同；`tool_commit` `9fde1d5a`，`definitions_sha256` `f21d1603`。輸出與 `SHA256SUMS` 在 `stock-lab-data/evidence/2012/`，不進 Git。一次 1,214 秒、第 2 次 1,180 秒，峰值 2.15 GB（容器 `--memory 3g`）。

**和一直抱到期比，每席扣成本後（百分點；括號是 95% 區間，120 日區塊／60 日區塊）**

| 代號 | 全期 | 前半 | 後半 |
| --- | --- | --- | --- |
| SUP | −0.40（−0.59～−0.20／−0.59～−0.21） | −0.47（−0.88～−0.07／−0.83～−0.11） | −0.32（−0.58～−0.06／−0.53～−0.12） |
| MARG | −0.19（−0.54～+0.16／−0.52～+0.14） | −0.11（−0.92～+0.70／−0.77～+0.55） | −0.27（−0.65～+0.12／−0.60～+0.06） |
| LIQ | −0.40（−0.81～−0.00／−0.78～−0.02） | −0.15（−0.87～+0.56／−0.84～+0.53） | −0.65（−1.23～−0.07／−1.08～−0.23） |

**前半與後半各自的每席平均與勝率**

| 代號 | 前半：席／每席／勝率 | 後半：席／每席／勝率 |
| --- | --- | --- |
| 一直抱到期 | 12,560／2.52%／50.8% | 12,557／2.67%／57.4% |
| SUP | 12,560／2.05%／49.2% | 12,557／2.34%／56.2% |
| MARG | 12,560／2.41%／49.9% | 12,557／2.40%／57.0% |
| LIQ | 12,560／2.37%／50.1% | 12,557／2.01%／55.7% |

回撤與換手只列全期，見下表。

**和隨機換股比，以及其他數字**

| 代號 | 每席 | 每天重抽的平均／標準差／分數 | 每年重抽的平均／標準差／分數 | 勝率 | 最大回撤 | 年換手 | 20 日視窗贏一直抱到期 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 一直抱到期 | 2.59% | — | — | 54.1% | -20.99% | 3.77 | — |
| SUP | 2.20% | -0.40／0.05／0.16 | -0.41／0.06／0.18 | 52.7% | -21.63% | 4.16 | 31.0% |
| MARG | 2.40% | -0.09／0.05／-2.19 | -0.09／0.06／-1.57 | 53.4% | -20.88% | 4.19 | 38.9% |
| LIQ | 2.19% | -0.40／0.06／-0.00 | -0.40／0.08／0.01 | 52.9% | -22.44% | 4.52 | 36.6% |

- 門檻 2.06（每天重抽 2.01、每年重抽 2.06）。換成百分點，SUP、MARG 要比隨機換股多約 0.13，LIQ 約 0.16；小於這個的好處這次看不出來。
- 買到 25,117 席（99.6%）。隨機換股每天都抽得滿。
- 「20 日視窗贏」不是贏過大盤或母體，也不是每席的勝率。

**訊號之後怎麼了（席）**

| 代號 | 觸發 | 觸發但一開始沒買到 | 賣出 | 其中延後 | 一直賣不掉，抱到期 | 換到新股 | 補位買不到，留現金 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SUP | 2,743 | 9 | 2,728 | 19 | 15 | 2,694 | 34 |
| MARG | 3,019 | 24 | 3,013 | 3 | 6 | 2,953 | 60 |
| LIQ | 5,510 | 19 | 5,510 | 10 | 0 | 5,449 | 61 |

**觸發的那些席次，換掉比抱著差多少（每席，百分點；沒有算區間，只描述）**

| 代號 | 全部 | 5 日內訊號消失 | 5 日內沒有消失 | 看不滿 5 日 |
| --- | --- | --- | --- | --- |
| SUP | −3.64（2,743 席） | −3.32（1,004） | −3.87（1,687） | −2.20（52） |
| MARG | −1.57（3,019 席） | +0.28（1,947） | −5.66（920） | −0.57（152） |
| LIQ | −1.84（5,510 席） | −5.70（994） | −1.04（4,250） | −0.19（266） |

5 日內有沒有消失，觸發當下不知道，不能拿來當交易條件。MARG 觸發當天餘額增加的 2,911 席是 −1.63，減少的 94 席 −0.02，不變的 14 席 +0.74。前後半在存證的 `summary.md`。

**賣不掉與買不到的換一種算法，和一直抱到期的差（百分點，沒有算區間）**

| 代號 | 主要算法 | 賣不掉的不算 | 賣不掉的當成全部賠光 | 買不到的算 0 |
| --- | --- | --- | --- | --- |
| SUP | −0.40 | −0.40 | −0.41 | −0.40 |
| MARG | −0.19 | −0.18 | −0.27 | −0.19 |
| LIQ | −0.40 | −0.39 | −0.41 | −0.40 |

### 第二批歷史初篩的限制

- **對照偏保守**：兩種抽法取低的分數、高的門檻，可能漏掉真的有用的。每年重抽的順位整年固定，後來才看得到資料的席次比較容易被抽到，不是完全均勻。
- **SUP 和隨機換股比，對 SUP 不利**：它換掉的是買進時另一榜也選到的股票，#1985 公開過這一類每筆多 1.44 個百分點（95% 區間 120 日區塊 −0.11～+3.00，含 0；60 日區塊 +0.01～+2.87，不含 0）。
- **MARG 的訊號可能只是在門檻附近來回**：看得滿 5 日的 2,867 席裡，1,947 席（68%）在 5 日內就消失。上漲趨勢也會吸引有資訊的融資買盤。
- **LIQ 可能是惜售縮量**。滑價是固定的，這裡證明不了退出成本有沒有變低。
- **MARG 有 122 席一開始就沒有融資餘額紀錄**，前後 5 天也沒有；推論是那段期間不能融資，沒有逐檔查證。
- **換進來的是當天最強的 H2**，所以和一直抱到期比，量到的是訊號加上重新選股，兩者要靠隨機換股分開。
- **前半與後半不獨立**：前半最後 60 日買的，賣出落在後半。
- 探索段已經被一百多個假設看過，H2、X4、F2 都讀過驗證段。

## 第三批歷史初篩

**初篩，不是策略有效的證據，也沒有登記。** 買進前先從 H2 的名單拿掉有警訊的股票、由下一名遞補，扣成本後有沒有比 H2 好（[#2014](https://github.com/YiCheng0608/stock-lab/issues/2014)，#1314 第 173 項）。規則見[歷史初篩](evidence.md#歷史初篩)。讀報酬之前就凍結：[裁決](https://github.com/YiCheng0608/stock-lab/issues/1314#issuecomment-8276992363)、[送審](https://github.com/YiCheng0608/stock-lab/issues/2014#issuecomment-8277942593)、決定 [8278110435](https://github.com/YiCheng0608/stock-lab/issues/2014#issuecomment-8278110435) 與 [8278138872](https://github.com/YiCheng0608/stock-lab/issues/2014#issuecomment-8278138872)、[凍結紀錄](https://github.com/YiCheng0608/stock-lab/issues/2014#issuecomment-8278291661)。

### 第三批歷史初篩的跑法

```bash
python tools/research/exclude_screen.py --db <研究 DB> --source <#1985 存證的 out/source> --out <新目錄> --inventory
python tools/research/exclude_screen.py --db <研究 DB> --source <#1985 存證的 out/source> --out <新目錄> --freeze <freeze.json>
```

- 只讀。`--inventory` 只數席次、遞補名次與折扣倍數，不算報酬。沒有換段、訊號、檔數或種子的選項。
- `--freeze` 要給 `topic_index.py screen freeze` 產生的檔，和程式的定義不同就拒跑；拿掉的席次或折扣倍數和核准的不同，以 exit 3 停下。
- **先對帳**：H2 整個探索段和 #864 的存證逐格相同（同[第一批](#第一批歷史初篩的跑法)）才往下算，不同就以 exit 3 停下。
- 輸出：`definitions.json`、`inventory.json`、`screen.json`（給 `screen results`）、`report.json`、`summary.md`、`names.csv`（每天用到的每一檔、有沒有警訊、每筆報酬）、`h2/`。耗時只在 `timings.json`，其餘重跑逐位元相同。

### 第三批歷史初篩的定義

| 代號 | 符合就拿掉（只用 T 以前公布的，T 當天的不算） | 拿掉 | 平均每天 | 沒有值 |
| --- | --- | --- | --- | --- |
| DIR | 最新一份董監持股月報，持股比例低於前一個月 | 3,769 席 | 2.99 檔 | 0.06% |
| NOTE | 最近 30 個交易日內公布過注意交易資訊，不分款次 | 3,087 席 | 2.45 檔 | 0% |
| FINO | 最近 240 個交易日內公告過財務主管或會計主管異動，補充更正不算 | 4,808 席 | 3.81 檔 | 0% |
| ACCR | 最新一季，近 4 季營業利益減近 4 季營業現金流大於 0 | 5,257 席 | 4.17 檔 | 24.87% |

- **底名單**：凍結的 H2（前 20 名、持有 60 日），名單日 2014-08-14～2019-10-04 共 1,262 個、25,240 席。後半從 2017-03-15 起。
- **拿掉與遞補**：不限檔數；沒有值的留下。從第 21 名起依序遞補到 20 檔，遞補的也不能符合同一個條件。每天都補得滿，最深用到第 37～40 名。
- **沒有值**：DIR 是 T 以前不到兩份月報（前 20 名沒有值的 16 席都是這種）、兩份不連續，或最新一份比 T 早超過兩個月；ACCR 是金融業、缺季，或季底離 T 超過 200 天。
- **隨機名單**：同一天從 H2 有值的股票拿掉同樣檔數，補進和定義當天相同的股票，1,000 個種子，每天重抽與每年重抽兩種。分數取低的、門檻取高的。沿用第一批的抽法，實際的種子字串用 `2004:` 開頭；`freeze.json` 的 `seed` 寫 2014，抽籤時沒有用到。
- **折扣**（第三批起使用）：同一檔一年內被拿掉的名單日數，實際比每年重抽多時，分數除以倍數的平方根：FINO 除以 1.2605、ACCR 除以 1.0748，DIR、NOTE 不變。提名用原本的和打過折的較低的一個。
- **提名**：同[第一批](#第一批歷史初篩的定義)。提名用的分數沒過就不提名，和 H2 的差再大也一樣。

### 第三批歷史初篩的結論

- **沒有提名，整批停。** 提名要同時符合兩件事：前半、後半都比 H2 高，而且分數高過 2.25。四個都只符合一件或都不符合。
- **應計項目為正（ACCR）：全期比 H2 好，但沒有過隨機對照的門檻，不提名。** 每筆多 0.47 個百分點（95% 區間 120 日區塊 +0.16～+0.78、60 日區塊 +0.12～+0.82），前半 +0.28（120 日區塊 −0.15～+0.71，單獨看分不出來）、後半 +0.65（+0.10～+1.21）。其中 0.25 是遞補的股票帶來的（95% 區間 120 日區塊 +0.02～+0.48、60 日區塊 +0.01～+0.49），隨機拿掉同樣檔數也有；拿掉誰占 0.22（120 日區塊 +0.03～+0.41、60 日區塊 +0.01～+0.43）。提名用的分數 1.72。
- **公布過注意（NOTE）：分數 2.64 過了門檻，但前半沒有比 H2 高，不提名。** 前半的差是 −0.001 個百分點，點估計接近 0，分不出來（120 日區塊 −0.88～+0.88、60 日區塊 −0.65～+0.65）；全期 +0.38（120 日區塊 −0.27～+1.04、60 日區塊 −0.16～+0.93），和 H2 分不出來。
- **持股比例下降（DIR）和 H2 分不出來。** 每筆 −0.18（120 日區塊 −0.59～+0.22、60 日區塊相同），分數 −4.49。當月淨賣出的和沒有淨賣出的（增資稀釋等）分開看，和留下的相比也都分不出來。
- **財務或會計主管異動（FINO）和 H2 分不出來。** 每筆 +0.02（120 日區塊 −0.44～+0.48、60 日區塊 −0.34～+0.38），分數 −2.72。
- **分不出來不等於沒有用。** 換成百分點，整份名單要比隨機名單多約 0.23（DIR）、0.19（NOTE）、0.31（FINO）、0.28（ACCR）才過門檻；小於這個的好處這次看不出來。
- 到這裡停：不換門檻、窗口、檔數或遞補方式，不把條件疊在一起，不反過來用，不只挑前半或後半。重開條件在 `tools/research/topic_notes.json`。

### 第三批歷史初篩的結果

2027-01-01 在研究 DB 實跑兩次（日線只讀到 2019-12-31），輸出（`timings.json` 除外）逐檔相同；`tool_commit` `098a0196`，`definitions_sha256` `c059242a`。輸出與 `SHA256SUMS` 在 `stock-lab-data/evidence/2014/`，不進 Git。一次 863 秒、第 2 次 838 秒，峰值 1.92 GB（容器 `--memory 3g`）；加上兩次盤點共 40 分鐘。

**和 H2 比，每筆扣成本後（百分點；括號是 95% 區間，120 日區塊／60 日區塊）**

| 代號 | 全期 | 前半 | 後半 |
| --- | --- | --- | --- |
| DIR | −0.18（−0.59～+0.22／−0.59～+0.22） | −0.43（−1.26～+0.39／−1.20～+0.34） | +0.07（−0.26～+0.39／−0.28～+0.41） |
| NOTE | +0.38（−0.27～+1.04／−0.16～+0.93） | −0.00（−0.88～+0.88／−0.65～+0.65） | +0.77（−0.53～+2.06／−0.18～+1.71） |
| FINO | +0.02（−0.44～+0.48／−0.34～+0.38） | +0.08（−0.77～+0.93／−0.47～+0.63） | −0.04（−0.82～+0.74／−0.61～+0.53） |
| ACCR | +0.47（+0.16～+0.78／+0.12～+0.82） | +0.28（−0.15～+0.71／−0.22～+0.78） | +0.65（+0.10～+1.21／+0.09～+1.21） |

**前半與後半各自的每筆平均與勝率**

| 代號 | 前半：筆／每筆／勝率 | 後半：筆／每筆／勝率 |
| --- | --- | --- |
| H2 | 12,580／2.52%／50.8% | 12,557／2.67%／57.4% |
| DIR | 12,582／2.09%／51.5% | 12,560／2.74%／59.1% |
| NOTE | 12,593／2.52%／52.3% | 12,587／3.44%／61.2% |
| FINO | 12,593／2.60%／51.4% | 12,558／2.64%／57.2% |
| ACCR | 12,588／2.80%／51.9% | 12,579／3.33%／61.3% |

**和隨機名單比，以及其他數字**

| 代號 | 每筆 | 每天重抽的平均／標準差／分數 | 每年重抽的平均／標準差／分數 | 較低的分數：原本／打過折 | 勝率 | 最大回撤 | 年換手 | 20 日視窗贏 H2 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| H2 | 2.60% | — | — | — | 54.1% | −20.99% | 3.77 | — |
| DIR | 2.41% | +0.01／+0.04／−4.49 | +0.01／+0.10／−1.94 | −4.49／−4.49 | 55.3% | −20.98% | 3.81 | 47.8% |
| NOTE | 2.98% | +0.16／+0.04／5.66 | +0.16／+0.08／2.64 | 2.64／2.64 | 56.7% | −20.31% | 3.78 | 56.1% |
| FINO | 2.62% | +0.14／+0.04／−2.72 | +0.14／+0.11／−1.11 | −2.72／−2.16 | 54.3% | −21.00% | 3.76 | 50.8% |
| ACCR | 3.06% | +0.25／+0.05／4.46 | +0.25／+0.12／1.85 | 1.85／1.72 | 56.6% | −20.44% | 3.79 | 58.4% |

**差在拿掉誰，還是遞補的本來就比較好（百分點；括號是 95% 區間，120 日區塊／60 日區塊）**

| 代號 | 哪一塊 | 全期 | 前半 | 後半 |
| --- | --- | --- | --- | --- |
| DIR | 拿掉誰 | −0.19（−0.47～+0.09／−0.48～+0.09） | −0.33（−0.86～+0.20／−0.84～+0.17） | −0.05（−0.40～+0.31／−0.36～+0.27） |
| DIR | 遞補 | +0.01（−0.15～+0.17／−0.15～+0.17） | −0.10（−0.42～+0.23／−0.39～+0.20） | +0.11（−0.08～+0.30／−0.05～+0.28） |
| NOTE | 拿掉誰 | +0.22（−0.28～+0.72／−0.19～+0.63） | +0.00（−0.80～+0.80／−0.56～+0.56） | +0.44（−0.48～+1.35／−0.24～+1.11） |
| NOTE | 遞補 | +0.16（−0.05～+0.38／−0.01～+0.34） | −0.00（−0.22～+0.21／−0.18～+0.17） | +0.33（−0.09～+0.75／+0.02～+0.64） |
| FINO | 拿掉誰 | −0.12（−0.51～+0.27／−0.41～+0.18） | −0.03（−0.81～+0.76／−0.52～+0.47） | −0.21（−0.76～+0.34／−0.63～+0.21） |
| FINO | 遞補 | +0.14（+0.01～+0.27／+0.01～+0.26） | +0.11（−0.08～+0.30／−0.07～+0.28） | +0.17（−0.13～+0.47／−0.06～+0.40） |
| ACCR | 拿掉誰 | +0.22（+0.03～+0.41／+0.01～+0.43） | +0.21（−0.07～+0.48／−0.11～+0.53） | +0.23（−0.12～+0.59／−0.11～+0.58） |
| ACCR | 遞補 | +0.25（+0.02～+0.48／+0.01～+0.49） | +0.07（−0.25～+0.40／−0.24～+0.39） | +0.42（+0.02～+0.82／+0.03～+0.81） |

**拿掉的、遞補的、留下的**

| 代號 | 哪些 | 筆 | 每筆 | 勝率 | 每筆：前半／後半 | 勝率：前半／後半 |
| --- | --- | --- | --- | --- | --- | --- |
| DIR | 拿掉的 | 3,761 | 3.79% | 48.4% | 3.79%／3.79% | 46.1%／51.7% |
| DIR | 拿掉的：當月淨賣出 | 2,066 | 2.70% | 47.5% | 2.35%／3.22% | 42.0%／55.7% |
| DIR | 拿掉的：沒有淨賣出（增資稀釋等） | 1,695 | 5.12% | 49.6% | 5.67%／4.42% | 51.6%／47.1% |
| DIR | 遞補的 | 3,766 | 2.56% | 56.5% | 1.31%／4.31% | 50.0%／65.4% |
| DIR | 有值、留下的 | 21,360 | 2.37% | 55.1% | 2.23%／2.50% | 51.8%／58.2% |
| NOTE | 拿掉的 | 3,042 | 0.72% | 40.8% | 2.39%／−0.49% | 39.7%／41.6% |
| NOTE | 遞補的 | 3,085 | 3.86% | 62.1% | 2.38%／4.92% | 53.7%／68.1% |
| NOTE | 有值、留下的 | 22,095 | 2.86% | 55.9% | 2.53%／3.19% | 52.1%／60.0% |
| FINO | 拿掉的 | 4,787 | 3.72% | 58.7% | 3.60%／3.82% | 54.0%／62.4% |
| FINO | 遞補的 | 4,801 | 3.83% | 59.5% | 4.07%／3.64% | 57.2%／61.4% |
| FINO | 有值、留下的 | 20,350 | 2.33% | 53.0% | 2.30%／2.37% | 50.2%／56.0% |
| ACCR | 拿掉的 | 5,222 | 1.59% | 47.8% | 1.29%／1.86% | 44.6%／50.7% |
| ACCR | 遞補的 | 5,252 | 3.84% | 59.6% | 2.73%／4.83% | 50.0%／68.3% |
| ACCR | 遞補的：金融業 | 1,737 | 2.56% | 70.8% | −1.19%／4.17% | 45.4%／81.8% |
| ACCR | 遞補的：非金融 | 3,515 | 4.47% | 54.1% | 3.77%／5.34% | 51.2%／57.8% |
| ACCR | 有值、留下的 | 13,642 | 3.35% | 51.0% | 3.57%／3.06% | 51.8%／49.9% |
| ACCR | 沒有值、留下的 | 6,273 | 1.79% | 66.2% | 0.16%／2.68% | 54.6%／72.5% |

**同一天比，差多少（只算兩邊都有的日子，百分點；括號是 95% 區間，120 日區塊／60 日區塊）**

| 代號 | 比較 | 全期 | 前半 | 後半 |
| --- | --- | --- | --- | --- |
| DIR | 拿掉的 減 有值留下的 | +1.39（−0.93～+3.70／−1.21～+3.99） | +1.72（−2.53～+5.98／−2.48～+5.93） | +1.05（−2.78～+4.89／−2.14～+4.25） |
| DIR | 遞補的 減 第 21 名起（不管條件） | −0.79（−1.36～−0.21／−1.39～−0.18） | −1.06（−2.09～−0.03／−2.08～−0.04） | −0.41（−1.23～+0.42／−0.96～+0.15） |
| DIR | 淨賣出 減 有值留下的 | +0.20（−3.34～+3.75／−3.35～+3.76） | +0.42（−7.27～+8.11／−5.53～+6.37） | +0.13（−10.13～+10.39／−4.70～+4.97） |
| DIR | 沒有淨賣出 減 有值留下的 | +2.77（−0.34～+5.87／−0.18～+5.72） | +3.93（−4.36～+12.23／−0.65～+8.52） | +1.47（−4.67～+7.60／−3.28～+6.21） |
| DIR | 淨賣出 減 沒有淨賣出 | −3.13（−9.99～+3.73／−8.41～+2.15） | −3.67（−22.23～+14.89／−13.13～+5.78） | −2.26（−52.61～+48.09／−11.24～+6.72） |
| NOTE | 拿掉的 減 有值留下的 | −2.25（−7.54～+3.04／−6.73～+2.23） | −0.04（−10.93～+10.86／−7.26～+7.19） | −3.97（−13.90～+5.95／−10.56～+2.61） |
| NOTE | 遞補的 減 第 21 名起（不管條件） | −0.12（−0.66～+0.43／−0.59～+0.36） | −0.43（−1.01～+0.15／−0.89～+0.03） | +0.11（−1.08～+1.30／−0.69～+0.90） |
| FINO | 拿掉的 減 有值留下的 | +1.33（−1.41～+4.08／−0.76～+3.43） | +1.18（−4.78～+7.15／−2.44～+4.80） | +1.46（−2.40～+5.32／−1.39～+4.31） |
| FINO | 遞補的 減 第 21 名起（不管條件） | +0.07（−0.31～+0.44／−0.27～+0.41） | +0.18（−0.36～+0.73／−0.28～+0.65） | −0.03（−0.75～+0.70／−0.58～+0.53） |
| ACCR | 拿掉的 減 有值留下的 | −1.71（−3.36～−0.05／−3.37～−0.05） | −2.19（−4.97～+0.60／−4.79～+0.42） | −1.19（−3.75～+1.36／−3.53～+1.15） |
| ACCR | 遞補的 減 第 21 名起（不管條件） | +0.03（−0.35～+0.40／−0.37～+0.42） | +0.05（−0.44～+0.55／−0.58～+0.69） | +0.00（−0.76～+0.77／−0.59～+0.60） |

**賣不掉與買不到的換一種算法，和 H2 的差（百分點，沒有算區間）**

| 代號 | 主要算法 | 賣不掉的不算 | 賣不掉的當成全部賠光 | 買不到的算 0 |
| --- | --- | --- | --- | --- |
| DIR | −0.18 | −0.18 | −0.00 | −0.18 |
| NOTE | +0.38 | +0.38 | +0.39 | +0.39 |
| FINO | +0.02 | +0.00 | −0.04 | +0.02 |
| ACCR | +0.47 | +0.48 | +0.56 | +0.47 |

- 門檻 2.25（每天重抽 2.17、每年重抽 2.25）。ACCR 改從全部 20 檔抽，分數是每天重抽 4.87、每年重抽 2.06，只列出、不參與提名。
- 全期勝率和 H2 的差（百分點；95% 區間，120 日區塊）：DIR +1.20（+0.23～+2.17）、NOTE +2.59（+1.15～+4.02）、FINO +0.16（−0.64～+0.96）、ACCR +2.47（+0.95～+3.98）。勝率不在提名條件裡，只列出。
- 前半與後半的回撤、換手、勝率差的區間在存證的 `summary.md`。「20 日視窗贏 H2」不是贏過大盤或母體，也不是每筆的勝率。
- 「拿掉誰」是定義減隨機名單的平均，「遞補」是隨機名單的平均減 H2，兩個加起來就是和 H2 的差。
- ACCR 拿掉的與有值留下的都不是金融業；沒有值、留下的以金融業為主。

### 第三批歷史初篩的限制

- **ACCR 兩個差的區間都不含 0，只有全期成立**：全期和 H2 的差、拿掉誰的差都不含 0；前半兩個都含 0，後半拿掉誰的差也含 0。改從全部 20 檔抽，全期拿掉誰的差是 +0.23（120 日區塊 −0.01～+0.47、60 日區塊 −0.02～+0.48），含 0。區間也沒有計入一次看了 4 個定義。同樣用應計的 AF2（買應計最低的）探索段 t −1.11，沒有過。
- **隨機對照可能對定義偏嚴**：補進來的股票和定義相同，而它們已經過同一個條件篩選；如果條件有用，篩遞補的好處也會算給隨機名單。實際量到篩過的遞補減不管條件、從第 21 名補的（全期，百分點）：DIR −0.79（120 日區塊 −1.36～−0.21、60 日區塊 −1.39～−0.18）、NOTE −0.12（−0.66～+0.43、−0.59～+0.36）、FINO +0.07（−0.31～+0.44、−0.27～+0.41）、ACCR +0.03（−0.35～+0.40、−0.37～+0.42）。取低的分數、高的門檻與折扣也只會更嚴，可能漏掉真的有用的。
- **ACCR 與 DIR 有重疊**：ACCR 拿掉的有 25.2% 也被 DIR 拿掉，反過來是 35.1%，不能當成兩個獨立的結果。
- **DIR 不等於董監賣股**：拿掉的有 45.1% 當月沒有淨賣出。買董監淨增加的 AL2，探索段 t 1.38，也沒有過。
- **主管異動很多是例行輪調**，從主旨看不出原因。
- **季報用法定期限當公布日**，遲交的會早看到幾天；存的是更正後的值。轉板前的公告掛在舊標的，轉板後一段時間會少算。
- **沒有檢查產業集中**：如果拿掉的集中在同一個產業，雜訊會比隨機名單大。
- **前半與後半不獨立**：前半最後 60 日買的，賣出落在後半。
- 探索段已經被一百多個假設看過，H2 讀過驗證段。BZ5 探索段 t 2.93、驗證段 −0.33，探索段好看的也可能反轉。

## 第四批歷史初篩

**初篩，不是策略有效的證據，也沒有登記。** 買進前先從 H2 的名單拿掉「有人低價鉅額賣出」或「同產業沒有別的名單支持」的股票、由下一名遞補，扣成本後有沒有比 H2 好（[#2017](https://github.com/YiCheng0608/stock-lab/issues/2017)，#1314 第 175 項）。規則見[歷史初篩](evidence.md#歷史初篩)。讀報酬之前就凍結：[裁決](https://github.com/YiCheng0608/stock-lab/issues/1314#issuecomment-8279694714)、[送審](https://github.com/YiCheng0608/stock-lab/issues/2017#issuecomment-8280166617)、[決定](https://github.com/YiCheng0608/stock-lab/issues/2017#issuecomment-8280252895)、[凍結紀錄](https://github.com/YiCheng0608/stock-lab/issues/2017#issuecomment-8280282480)。

### 第四批歷史初篩的跑法

```bash
python tools/research/block_lone_screen.py --db <研究 DB> --source <#1985 存證的 out/source> --out <新目錄> --inventory
python tools/research/block_lone_screen.py --db <研究 DB> --source <#1985 存證的 out/source> --out <新目錄> --freeze <freeze.json>
```

- 選項、拒跑與對帳同[第三批](#第三批歷史初篩的跑法)。另外讀 DB 旁的[官方產業逐月成員表](../ops/RESEARCH_DB.md#官方產業的逐月成員表)，sha256 不同就拒跑。
- 席次、沒有值的席次、兩個條件重疊的席次、折扣倍數，任一個和核准的不同就以 exit 3 停下。
- 輸出同第三批，另有 `seats.csv`（每一席有沒有被拿掉，不含報酬）與 `covered.json`（`definitions_sha256` 涵蓋的每一項）。涵蓋的範圍由程式沿著用到的函式與常數自己找；引擎（`portfolio_research` 等）只追一層，再往下以 `tool_commit` 為準。載入資料與對帳（`load_context`、`LOAD_FROM`、`same_as_864`）不在雜湊裡，靠 `tool_commit` 與 H2 對帳；對帳擋不到只影響第 21 名以後遞補股票的改動。

### 第四批歷史初篩的定義

| 代號 | 符合就拿掉 | 拿掉 | 平均每天 | 沒有值 |
| --- | --- | --- | --- | --- |
| BLOCK | 名單日前 30 個交易日（不含當天）有任一天，鉅額成交的股數加權均價同時低於當天與前一天收盤 | 4,181 席 | 3.31 檔 | 17.19%（上櫃沒有資料） |
| LONE | 同一天的 X4 或 F2 前 20 名裡，沒有另一檔同產業的股票；自己在裡面不算 | 5,766 席 | 4.57 檔 | 1.48% |

- **底名單**：凍結的 H2（前 20 名、持有 60 日），名單日 2014-08-14～2019-10-04，1,262 個交易日、25,240 席。後半從 2017-03-15 起。
- **拿掉與遞補**：不限檔數，沒有值的留下；從第 21 名起依序遞補到 20 檔，遞補的也不能符合同一個條件。每天都補得滿，最深用到第 40 名（BLOCK）與第 65 名（LONE）。
- **BLOCK**：遇除權息或減資，前一天收盤換成當天的基準再比。
- **LONE**：產業用名單日當天以前最新的成員表；不在表裡，或分類是後來才有的（`retroactive_category`），沒有值。
- **隨機名單**：同一天從 H2 有值的股票拿掉同樣檔數，補進和定義當天相同的股票，1,000 個種子。BLOCK 有每天重抽、每年重抽兩種；LONE 再加兩種：
  - **同產業規模組**：產業依當月上市櫃家數等數分三組，每組拿掉和定義當天相同的檔數。
  - **整個產業一起**：每年給每個產業一個亂數，照順序整個產業拿掉，最後一個可以只拿一部分。
- **分數與門檻**：分數取自己各抽法最低的。每種抽法的門檻都是兩個定義取最高分的第 95 百分位，只有 LONE 有的兩種配上 BLOCK 的每年重抽；四個門檻取最高的，兩個定義都用它。
- **折扣**：算法同[第三批](#第三批歷史初篩的定義)，BLOCK 除以 1.3167、LONE 除以 1.0258，取原本的與打過折的較低的一個。
- **提名**：同[第一批](#第一批歷史初篩的定義)。LONE 只贏一檔一檔抽的兩種時寫「差別來自產業」，不提名。

### 第四批歷史初篩的結論

- **沒有提名，整批停。** 提名要同時符合兩件事：前半、後半都比 H2 高，而且分數高過 1.98。兩個定義前後半的點估計都比 H2 高，分數都沒過。
- **低價鉅額賣出（BLOCK）：全期比 H2 好，分數差一點沒過，不提名。** 每筆多 0.43 個百分點（95% 區間 120 日、60 日區塊都是 +0.16～+0.70）。
  - **分數**：原本是 2.56，過了門檻；照讀報酬前凍結的集中程度折扣（除以 1.3167）是 1.94，沒有過 1.98。整份名單比隨機名單多 0.20 個百分點，要多約 0.21 才過。
  - **離門檻只差 0.04，換一組種子可能翻面**：統籌另外用三組種子各抽 1,000 次，只算每年重抽，打過折的分數／門檻是 1.89／1.92（不過）、1.94／1.96（不過）、1.96／1.93（過）。這三組是看過結果之後才算的，只當限制，不能拿來改判定；判定只看讀報酬前凍結的那一組，不重抽（[決定](https://github.com/YiCheng0608/stock-lab/issues/2017#issuecomment-8281622929)，程式與輸出在存證的 `recount/`）。
  - **前後半**：前半 +0.62（120 日區塊 +0.22～+1.02、60 日區塊 +0.29～+0.95）；後半 +0.24（−0.28～+0.76、−0.24～+0.72），分不出來。
  - **哪一塊**（全期）：拿掉誰占 +0.21（120 日區塊 +0.03～+0.39、60 日區塊 +0.00～+0.42，下限是 0.0009）；遞補占 +0.22（+0.06～+0.39、+0.07～+0.38），隨機拿掉同樣檔數也有。
- **同產業沒有別的名單支持（LONE）和 H2 分不出來。** 每筆 +0.26（120 日區塊 −0.42～+0.95、60 日區塊 −0.28～+0.81），前半的差幾乎是 0（+0.00，−1.48～+1.49、−1.00～+1.01）。四種抽法的分數是 1.59、0.71、0.39、0.45，一種都沒過。
- **分不出來不等於沒有用。** 整份名單要比隨機名單多約 0.21（BLOCK）、0.28（LONE）個百分點才過門檻，小於這個的好處這次看不出來。
- 到這裡停：不拿掉折扣，不換種子、門檻、窗口、檔數、產業分類或要看的名單，不把兩個條件疊在一起，不反過來用，不只看上市、不挑產業，不只挑前半或後半。重開條件在 `tools/research/topic_notes.json`。

### 第四批歷史初篩的結果

2027-01-01 在研究 DB 實跑兩次（日線只讀到 2019-12-31），輸出（`timings.json` 除外）逐檔相同；`tool_commit` `1e6d647e`，`definitions_sha256` `32424213`，凍結雜湊 `ddcc97b1`。先對帳：H2 探索段 2,901 日和 #864 的存證逐格相同。輸出與 `SHA256SUMS` 在 `stock-lab-data/evidence/2017/`，不進 Git。一次 981 秒、第 2 次 1,008 秒，峰值 1.89 GB（容器 `--memory 3g`）；加上盤點共 42 分鐘。

**和 H2 比，每筆扣成本後（百分點；括號是 95% 區間，120 日區塊／60 日區塊）**

| 代號 | 全期 | 前半 | 後半 |
| --- | --- | --- | --- |
| BLOCK | +0.43（+0.16～+0.70／+0.16～+0.70） | +0.62（+0.22～+1.02／+0.29～+0.95） | +0.24（−0.28～+0.76／−0.24～+0.72） |
| LONE | +0.26（−0.42～+0.95／−0.28～+0.81） | +0.00（−1.48～+1.49／−1.00～+1.01） | +0.53（−0.25～+1.30／−0.09～+1.15） |

**前半與後半各自的每筆平均與勝率**

| 代號 | 前半：筆／每筆／勝率 | 後半：筆／每筆／勝率 |
| --- | --- | --- |
| H2 | 12,580／2.52%／50.8% | 12,557／2.67%／57.4% |
| BLOCK | 12,576／3.14%／51.7% | 12,558／2.91%／57.2% |
| LONE | 12,578／2.52%／50.7% | 12,573／3.20%／59.0% |

**前半與後半各自的最大回撤與年換手**

| 代號 | 前半：最大回撤／年換手 | 後半：最大回撤／年換手 |
| --- | --- | --- |
| H2 | −20.99%／3.76 | −13.03%／3.57 |
| BLOCK | −22.26%／3.76 | −13.79%／3.60 |
| LONE | −23.85%／3.75 | −12.52%／3.60 |

**和每種隨機名單比**

| 代號 | 抽法 | 隨機名單比 H2（百分點） | 標準差 | 分數 | 1,000 個隨機名單裡不輸它的 | 這種抽法的門檻 |
| --- | --- | --- | --- | --- | --- | --- |
| BLOCK | 每天重抽 | +0.22 | +0.03 | 6.07 | 0.0% | 1.94 |
| BLOCK | 每年重抽 | +0.23 | +0.08 | 2.56 | 0.4% | 1.98 |
| LONE | 每天重抽 | +0.20 | +0.04 | 1.59 | 5.4% | 1.94 |
| LONE | 每年重抽 | +0.19 | +0.10 | 0.71 | 23.8% | 1.98 |
| LONE | 同產業規模組 | +0.23 | +0.08 | 0.39 | 35.0% | 1.93 |
| LONE | 整個產業一起 | +0.20 | +0.14 | 0.45 | 35.7% | 1.95 |

**提名用的分數與其他數字（門檻 1.98）**

| 代號 | 每筆 | 最低的分數：原本／打過折 | 提名用的分數 | 勝率 | 最大回撤 | 年換手 | 20 日視窗贏 H2 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| H2 | 2.60% | — | — | 54.1% | −20.99% | 3.77 | — |
| BLOCK | 3.03% | 2.56／1.94 | 1.94 | 54.4% | −22.26% | 3.82 | 65.1% |
| LONE | 2.86% | 0.39／0.38 | 0.38 | 54.8% | −23.85% | 3.77 | 57.7% |

**差在拿掉誰，還是遞補的本來就比較好（百分點；括號是 95% 區間，120 日區塊／60 日區塊）**

| 代號 | 隨機名單 | 哪一塊 | 全期 | 前半 | 後半 |
| --- | --- | --- | --- | --- | --- |
| BLOCK | 一檔一檔抽 | 拿掉誰 | +0.21（+0.03～+0.39／+0.00～+0.42） | +0.33（+0.01～+0.65／+0.05～+0.62） | +0.08（−0.24～+0.41／−0.26～+0.43） |
| BLOCK | 一檔一檔抽 | 遞補 | +0.22（+0.06～+0.39／+0.07～+0.38） | +0.29（+0.03～+0.55／+0.05～+0.52） | +0.15（−0.17～+0.48／−0.09～+0.40） |
| LONE | 一檔一檔抽 | 拿掉誰 | +0.07（−0.41～+0.55／−0.31～+0.44） | −0.08（−1.11～+0.95／−0.76～+0.60） | +0.22（−0.36～+0.80／−0.25～+0.68） |
| LONE | 一檔一檔抽 | 遞補 | +0.20（−0.08～+0.47／−0.05～+0.44） | +0.08（−0.53～+0.69／−0.39～+0.56） | +0.31（+0.03～+0.59／+0.05～+0.57） |
| LONE | 同產業規模組 | 拿掉誰 | +0.03（−0.30～+0.36／−0.25～+0.31） | −0.05（−0.69～+0.59／−0.48～+0.38） | +0.11（−0.43～+0.66／−0.33～+0.55） |
| LONE | 同產業規模組 | 遞補 | +0.23（−0.22～+0.69／−0.15～+0.62） | +0.05（−0.97～+1.08／−0.68～+0.79） | +0.41（−0.04～+0.87／+0.03～+0.80） |
| LONE | 整個產業一起 | 拿掉誰 | +0.06（−0.41～+0.53／−0.31～+0.43） | −0.07（−1.12～+0.97／−0.75～+0.60） | +0.20（−0.34～+0.73／−0.26～+0.65） |
| LONE | 整個產業一起 | 遞補 | +0.20（−0.08～+0.48／−0.05～+0.46） | +0.08（−0.53～+0.68／−0.39～+0.55） | +0.33（+0.01～+0.66／+0.04～+0.62） |

**拿掉的、遞補的、留下的**

| 代號 | 哪些 | 筆 | 每筆 | 勝率 | 每筆：前半／後半 | 勝率：前半／後半 |
| --- | --- | --- | --- | --- | --- | --- |
| BLOCK | 拿掉的 | 4,179 | 1.07% | 55.6% | −0.08%／2.06% | 49.2%／61.0% |
| BLOCK | 遞補的 | 4,176 | 3.65% | 57.5% | 3.97%／3.39% | 54.7%／59.9% |
| BLOCK | 有值、留下的 | 16,660 | 2.98% | 56.0% | 2.88%／3.07% | 52.8%／59.2% |
| BLOCK | 沒有值、留下的 | 4,298 | 2.61% | 45.2% | 3.37%／1.63% | 45.3%／45.1% |
| BLOCK | 第 21 名起同樣檔數（不管條件） | 4,176 | 3.38% | 58.1% | 3.56%／3.22% | 54.6%／61.1% |
| LONE | 拿掉的 | 5,747 | 2.51% | 55.1% | 3.02%／1.95% | 53.9%／56.5% |
| LONE | 遞補的 | 5,761 | 3.67% | 58.3% | 3.04%／4.37% | 53.2%／63.9% |
| LONE | 有值、留下的 | 19,018 | 2.53% | 53.8% | 2.32%／2.73% | 50.0%／57.5% |
| LONE | 沒有值、留下的 | 372 | 7.26% | 53.0% | 4.09%／10.87% | 43.4%／63.8% |
| LONE | 第 21 名起同樣檔數（不管條件） | 5,760 | 3.58% | 58.9% | 3.30%／3.90% | 53.9%／64.4% |

**同一天比，差多少（只算兩邊都有的日子，百分點；括號是 95% 區間，120 日區塊／60 日區塊）**

| 代號 | 比較 | 全期 | 前半 | 後半 |
| --- | --- | --- | --- | --- |
| BLOCK | 拿掉的 減 有值留下的 | −1.91（−3.60～−0.21／−3.80～−0.01） | −2.93（−6.79～+0.93／−5.75～−0.11） | −1.04（−4.34～+2.27／−4.09～+2.01） |
| BLOCK | 遞補的 減 第 21 名起（不管條件） | +0.28（−0.01～+0.56／−0.06～+0.62） | +0.41（−0.07～+0.88／−0.00～+0.82） | +0.17（−0.42～+0.75／−0.42～+0.75） |
| LONE | 拿掉的 減 有值留下的 | +0.04（−2.62～+2.70／−2.07～+2.16） | +0.74（−5.05～+6.52／−3.05～+4.52） | −0.72（−3.93～+2.50／−3.23～+1.80） |
| LONE | 遞補的 減 第 21 名起（不管條件） | +0.08（−0.46～+0.63／−0.45～+0.62） | −0.26（−1.28～+0.76／−1.17～+0.65） | +0.46（−0.29～+1.22／−0.16～+1.09） |

**BLOCK 只看上市（百分點；括號是 95% 區間，120 日區塊／60 日區塊）**

| 段 | BLOCK：筆／每筆 | H2：筆／每筆 | 差 |
| --- | --- | --- | --- |
| 全期 | 20,121／3.09% | 20,839／2.60% | +0.49（+0.22～+0.76／+0.21～+0.77） |
| 前半 | 9,779／2.99% | 10,164／2.32% | +0.67（+0.13～+1.22／+0.26～+1.09） |
| 後半 | 10,342／3.18% | 10,675／2.86% | +0.32（−0.19～+0.83／−0.14～+0.78） |

**LONE 按產業（全期，只列出，沒有算區間）**

| 產業 | 拿掉的：筆／每筆／勝率 | 留下的：筆／每筆／勝率 | 拿掉它的影響（百分點） |
| --- | --- | --- | --- |
| 金融保險 | 897／3.81%／79.7% | 5,308／1.41%／64.1% | −0.04 |
| 通信網路 | 893／3.65%／57.2% | 1,391／2.76%／56.8% | −0.04 |
| 生技醫療 | 475／−2.04%／43.6% | 87／−4.36%／47.1% | +0.09 |
| 航運 | 337／2.59%／50.7% | 112／−1.51%／25.0% | +0.00 |
| 食品 | 320／2.96%／48.1% | 284／0.71%／52.8% | −0.00 |
| 塑膠 | 278／0.94%／53.6% | 373／−0.18%／46.6% | +0.02 |
| 紡織纖維 | 260／7.66%／45.4% | 309／−0.37%／40.8% | −0.05 |
| 汽車 | 240／2.68%／52.9% | 43／3.06%／58.1% | −0.00 |
| 電機機械 | 226／2.92%／49.1% | 331／2.32%／45.9% | −0.00 |
| 橡膠 | 211／2.48%／44.5% | 52／−2.34%／38.5% | +0.00 |
| 油電燃氣 | 206／1.49%／57.8% | 2／4.16%／50.0% | +0.01 |
| 化學 | 202／3.32%／48.0% | 258／−2.36%／43.8% | −0.01 |
| 水泥 | 140／−0.79%／43.6% | 28／11.43%／100.0% | +0.02 |
| 電器電纜 | 130／2.99%／66.2% | 48／0.22%／41.7% | −0.00 |
| 其他 | 130／7.99%／52.3% | 301／−2.52%／38.5% | −0.03 |
| 文化創意 | 126／9.64%／50.8% | 2／−28.73%／0.0% | −0.04 |
| 貿易百貨 | 105／3.48%／72.4% | 156／−1.67%／37.2% | −0.00 |
| 資訊服務 | 81／−6.30%／40.7% | 30／−1.82%／40.0% | +0.03 |
| 其他電子 | 77／7.11%／51.9% | 840／10.63%／56.7% | −0.01 |
| 造紙 | 77／7.01%／63.6% | 38／10.83%／76.3% | −0.01 |
| 光電 | 53／−13.35%／9.4% | 1,050／2.03%／45.4% | +0.03 |
| 電子通路 | 48／5.20%／72.9% | 375／−1.82%／42.7% | −0.00 |
| 鋼鐵 | 47／−3.03%／25.5% | 431／3.01%／44.8% | +0.01 |
| 電子零組件 | 45／−18.00%／15.6% | 2,462／3.85%／50.2% | +0.04 |
| 半導體 | 45／2.34%／55.6% | 2,305／5.03%／51.7% | +0.00 |
| 玻璃陶瓷 | 27／−13.78%／3.7% | — | +0.02 |
| 觀光 | 25／−2.72%／28.0% | 9／−13.06%／0.0% | +0.01 |
| 電腦及週邊 | 24／−4.34%／33.3% | 1,484／1.89%／49.5% | +0.01 |
| 建材營造 | 22／10.48%／81.8% | 909／2.32%／53.4% | −0.01 |

**賣不掉與買不到的換一種算法，和 H2 的差（百分點，沒有算區間）**

| 代號 | 主要算法 | 賣不掉的不算 | 賣不掉的當成全部賠光 | 買不到的算 0 |
| --- | --- | --- | --- | --- |
| BLOCK | +0.43 | +0.44 | +0.60 | +0.43 |
| LONE | +0.26 | +0.28 | +0.36 | +0.27 |

- 「拿掉誰」是定義減隨機名單的平均，「遞補」是隨機名單的平均減 H2，兩個加起來就是和 H2 的差。「一檔一檔抽」的每天重抽與每年重抽，平均的隨機名單相同。
- 全期勝率和 H2 的差（百分點；95% 區間，120 日區塊／60 日區塊）：BLOCK +0.32（−0.80～+1.43／−0.92～+1.56）、LONE +0.73（−0.80～+2.25／−0.57～+2.02）。勝率不在提名條件裡，只列出。
- 「拿掉它的影響」是（H2 平均 − 拿掉的每筆）× 拿掉的筆數 ÷ H2 全部筆數，不含遞補。
- 前半與後半的回撤、換手各用自己的帳戶，從空手開始，抱到該半段最後一份名單到期。前半與後半勝率差的區間在存證的 `summary.md`。「20 日視窗贏 H2」不是贏過大盤或母體，也不是每筆的勝率。

### 第四批歷史初篩的限制

- **LONE 拿掉的是產業，不是個股**：12,455 個「產業×日」裡只有 180 個是同產業有拿有留。它比的是避開 X4、F2 當天沒有選到的產業，不是個股有沒有同業支持。
- **上市的產業是現在或下市前最後的分類往回填**，不是當時可得；上櫃是當時的。
- **整個產業一起抽比 LONE 更集中**：以「產業×年」算，隨機名單約等於 29 個獨立的單位，LONE 是 54 個，所以這種抽法對 LONE 偏嚴。
- **BLOCK 沒有按產業抽的對照**：拿掉的每席同一天平均有 0.84 檔同產業的夥伴，每年重抽的隨機名單是 0.60 檔，分數可能略為虛高。
- **鉅額多半是事先談好的配對交易**，官方沒有買賣方，看不出是不是看壞。買溢價鉅額的 BG2 探索段 t 1.33，沒有過。
- **隨機對照可能對定義偏嚴**：補進來的股票和定義相同；如果條件有用，篩遞補的好處也會算給隨機名單。篩過的遞補減不管條件、從第 21 名補的（全期，百分點）：BLOCK +0.28（120 日區塊 −0.01～+0.56、60 日區塊 −0.06～+0.62）、LONE +0.08（−0.46～+0.63、−0.45～+0.62）。取低的分數、高的門檻與折扣也只會更嚴，可能漏掉真的有用的。
- **折扣是近似**，不是精確的修正。BLOCK 過不過門檻就差在它。
- **區間沒有計入一次看了 2 個定義**，也沒有計入前三批。
- **前半與後半不獨立**：前半最後 60 日買的，賣出落在後半。
- 探索段已經被一百多個假設看過，H2 讀過驗證段。BZ5 探索段 t 2.93、驗證段 −0.33，探索段好看的也可能反轉。

## 第五批歷史初篩

**初篩，不是策略有效的證據，也沒有登記。** 買進前先從 H2 的名單拿掉最近一年公告過背書保證的股票、由下一名遞補，扣成本後有沒有比 H2 好（[#2025](https://github.com/YiCheng0608/stock-lab/issues/2025)，#1314 第 177 項）。規則見[歷史初篩](evidence.md#歷史初篩)。讀報酬之前就凍結：[裁決](https://github.com/YiCheng0608/stock-lab/issues/1314#issuecomment-8299536021)、[送審](https://github.com/YiCheng0608/stock-lab/issues/2025#issuecomment-8299787363)、[決定](https://github.com/YiCheng0608/stock-lab/issues/2025#issuecomment-8299817028)、[凍結紀錄](https://github.com/YiCheng0608/stock-lab/issues/2025#issuecomment-8299848393)。

### 第五批歷史初篩的跑法

```bash
python tools/research/guarantee_screen.py --db <研究 DB> --source <#1985 存證的 out/source> --out <新目錄> --inventory
python tools/research/guarantee_screen.py --db <研究 DB> --source <#1985 存證的 out/source> --out <新目錄> --freeze <freeze.json>
```

- 選項與拒跑同[第四批](#第四批歷史初篩的跑法)，也讀官方產業逐月成員表。實跑時先對帳（H2 整個探索段和 #864 的存證逐格相同），通過才建新名單。
- 名單日數、席次、折扣倍數，任一個和核准的不同，或有一天補不滿 20 檔，就以 exit 3 停下。
- 輸出同第四批。`definitions_sha256` 這次也涵蓋載入資料與對帳；引擎（`portfolio_research` 等）一樣只追一層，再往下以 `tool_commit` 為準。

### 第五批歷史初篩的定義

- **底名單**：凍結的 H2（前 20 名、持有 60 日），名單日 2014-08-14～2019-10-04，1,262 天、25,240 席。後半從 2017-03-15 起。
- **GUAR**：名單日前 240 個交易日內（不含當天），公司本身公告過背書保證達公告標準就拿掉。只看重大訊息的主旨：去掉「資金貸與及背書保證處理準則」這個法規名稱之後還有「背書」，或引第 25 條。補充、更正、代子公司公告不算。
- **拿掉**：5,224 席、401 檔股票，平均每天 4.14 檔（前半 4.64、後半 3.64）。沒有公告的留下。
- **遞補**：從第 21 名起依序補到 20 檔，遞補的也不能符合同一個條件。每天都補得滿，最深用到第 38 名。
- **轉板**：研究 DB 把舊交易所的公告在新代號也存了一份；逐席查過，沒有因為換代號而漏掉的。
- **隨機名單**：同一天從 H2 拿掉同樣檔數，補進和定義當天相同的股票，1,000 個種子，每天重抽與每年重抽兩種。抽的範圍也有兩種，所以共四種：
  - 從 20 檔抽。
  - 沒有公告的金融股不抽：金融股占 H2 的 24.6%，只占拿掉的 0.6%。只贏第一種，分不出差別是不是來自留下比較多金融股。
- **分數與門檻**：分數取四種最低的；要嚴格超過四種各自第 95 百分位最高的，以及 **2.25**。一批只有一個定義，門檻會降到約 1.65，所以用第三批的 2.25 當下限。
- **折扣**：算法同[第三批](#第三批歷史初篩的定義)，從 20 檔抽的除以 1.072、金融股不抽的除以 1.1667，取原本的與打過折的較低的一個。
- **提名**：同[第一批](#第一批歷史初篩的定義)。

### 第五批歷史初篩的結論

- **沒有提名，整批停。** 提名要前半、後半都比 H2 高，而且分數高過 2.25，兩件都不符合：前半的點估計比 H2 低，分數是 −3.54。
- **拿掉公告過背書保證的公司，和 H2 分不出來。** 每筆平均少 0.11 個百分點（95% 區間 120 日區塊 −0.54～+0.32、60 日區塊 −0.49～+0.27）。前半 −0.41（−1.25～+0.44、−1.01～+0.20），後半 +0.19（−0.29～+0.66、−0.32～+0.70），也都分不出來。
- **四種隨機名單一種都沒贏過。** 分數是 −3.54、−1.48、−3.34、−1.22。拿掉誰占 −0.17（120 日區塊 −0.47～+0.13、60 日區塊 −0.45～+0.10），分不出來，所以也不能說拿掉它們會變差。
- **勝率比 H2 高，但不能算在這個條件頭上。** 全期多 1.59 個百分點（120 日區塊 +0.48～+2.71、60 日區塊 +0.64～+2.55）；前半 +0.73（−1.13～+2.59、−0.65～+2.10）分不出來，後半 +2.46（+0.91～+4.02、+1.08～+3.85）。沒有算隨機名單的勝率；而且換股之後，名單裡的金融股從平均每天 4.92 檔變成 6.23 檔，留下的金融股勝率 66.6%、每筆 1.78%。勝率不在提名條件裡。
  - **這一批不寫「比較穩」**：[歷史初篩](evidence.md#歷史初篩)第 3 點規定，勝率提高但平均沒有提高要寫「比較穩，不是賺比較多」。這次最大回撤沒有比較小（−21.21%，H2 −20.99%），勝率也沒有和隨機名單比過，寫了會比判定強（[裁定](https://github.com/YiCheng0608/stock-lab/pull/2026#issuecomment-8301012837)）。
- **分不出來不等於沒有影響。** 四種都要過線，拿掉的每席大約要差 1.6 個百分點（從 20 檔抽的 1.35、金融股不抽的 1.60，用實跑的標準差算；讀報酬前估 1.4），更小的差別看不出來。
- 到這裡停：不換字詞、天數、檔數、種子、門檻或遞補方式，不和別的條件疊在一起，不反過來用，不只看非金融，不只挑前半或後半。重開條件在 `tools/research/topic_notes.json`。

### 第五批歷史初篩的結果

2027-01-02 在研究 DB 實跑兩次（日線只讀到 2019-12-31），輸出（`timings.json` 除外）逐檔相同；`tool_commit` `fc97a010`，`definitions_sha256` `cfc0a6db`，凍結雜湊 `3df1f367`。先對帳：H2 探索段 2,901 日和 #864 的存證逐格相同。輸出與 `SHA256SUMS` 在 `stock-lab-data/evidence/2025/`，不進 Git。一次 648 秒、第 2 次 650 秒，峰值 1.86 GB（容器 `--memory 3g`）；加上盤點共 27 分鐘。

**和 H2 比，每筆扣成本後（百分點；括號是 95% 區間，120 日區塊／60 日區塊）**

| 比什麼 | 全期 | 前半 | 後半 |
| --- | --- | --- | --- |
| 每筆報酬 | −0.11（−0.54～+0.32／−0.49～+0.27） | −0.41（−1.25～+0.44／−1.01～+0.20） | +0.19（−0.29～+0.66／−0.32～+0.70） |
| 勝率 | +1.59（+0.48～+2.71／+0.64～+2.55） | +0.73（−1.13～+2.59／−0.65～+2.10） | +2.46（+0.91～+4.02／+1.08～+3.85） |

**各自的每筆、勝率、回撤與換手**

| 名單 | 段 | 筆 | 每筆 | 勝率 | 最大回撤 | 年換手 |
| --- | --- | --- | --- | --- | --- | --- |
| H2 | 全期 | 25,137 | 2.60% | 54.1% | −20.99% | 3.77 |
| H2 | 前半 | 12,580 | 2.52% | 50.8% | −20.99% | 3.76 |
| H2 | 後半 | 12,557 | 2.67% | 57.4% | −13.03% | 3.57 |
| GUAR | 全期 | 25,148 | 2.49% | 55.7% | −21.21% | 3.78 |
| GUAR | 前半 | 12,583 | 2.12% | 51.6% | −21.21% | 3.76 |
| GUAR | 後半 | 12,565 | 2.86% | 59.9% | −11.36% | 3.60 |

**和每種隨機名單比**

| 隨機名單 | 抽法 | 隨機名單比 H2（百分點） | 標準差 | 分數 | 1,000 個隨機名單裡不輸它的 | 自己的第 95 百分位 |
| --- | --- | --- | --- | --- | --- | --- |
| 從 20 檔抽 | 每天重抽 | +0.06 | +0.05 | −3.54 | 100.0% | 1.65 |
| 從 20 檔抽 | 每年重抽 | +0.06 | +0.12 | −1.48 | 92.4% | 1.62 |
| 金融股不抽 | 每天重抽 | +0.05 | +0.05 | −3.34 | 100.0% | 1.62 |
| 金融股不抽 | 每年重抽 | +0.05 | +0.13 | −1.22 | 89.0% | 1.64 |

**分數：折扣前後（套用的門檻是下限 2.25）**

| 隨機名單 | 較低的分數 | 折扣 | 打過折 | 取較低的 |
| --- | --- | --- | --- | --- |
| 從 20 檔抽 | −3.54 | 1.0720 | −3.30 | −3.54 |
| 金融股不抽 | −3.34 | 1.1667 | −2.86 | −3.34 |

**差在拿掉誰，還是遞補的本來就比較好（百分點；括號是 95% 區間，120 日區塊／60 日區塊）**

| 隨機名單 | 哪一塊 | 全期 | 前半 | 後半 |
| --- | --- | --- | --- | --- |
| 從 20 檔抽 | 拿掉誰 | −0.17（−0.47～+0.13／−0.45～+0.10） | −0.31（−0.98～+0.36／−0.78～+0.16） | −0.03（−0.35～+0.29／−0.41～+0.34） |
| 從 20 檔抽 | 遞補 | +0.06（−0.14～+0.27／−0.11～+0.24） | −0.10（−0.43～+0.24／−0.37～+0.18） | +0.22（−0.09～+0.53／−0.02～+0.46） |
| 金融股不抽 | 拿掉誰 | −0.16（−0.43～+0.12／−0.42～+0.10） | −0.21（−0.82～+0.39／−0.66～+0.24） | −0.10（−0.47～+0.27／−0.46～+0.25） |
| 金融股不抽 | 遞補 | +0.05（−0.24～+0.33／−0.20～+0.30） | −0.19（−0.64～+0.25／−0.55～+0.17） | +0.29（−0.11～+0.69／−0.06～+0.64） |

**拿掉的、遞補的、留下的**

| 哪些 | 筆 | 每筆 | 勝率 | 每筆：前半／後半 | 勝率：前半／後半 |
| --- | --- | --- | --- | --- | --- |
| 拿掉的 | 5,204 | 3.53% | 50.0% | 3.82%／3.17% | 48.8%／51.5% |
| 遞補的 | 5,215 | 3.01% | 57.7% | 2.07%／4.20% | 51.9%／65.1% |
| 留下的 | 19,933 | 2.35% | 55.2% | 2.13%／2.56% | 51.5%／58.7% |
| 第 21 名起同樣檔數（不管條件） | 5,216 | 3.34% | 57.4% | 2.47%／4.45% | 52.5%／63.6% |
| 留下的非金融 | 13,757 | 2.61% | 50.1% | 2.71%／2.49% | 50.4%／49.6% |
| 留下的金融股 | 6,176 | 1.78% | 66.6% | 0.07%／2.68% | 55.0%／72.7% |

**同一天比，差多少（只算兩邊都有的日子，百分點；括號是 95% 區間，120 日區塊／60 日區塊）**

| 比較 | 全期 | 前半 | 後半 |
| --- | --- | --- | --- |
| 拿掉的 減 留下的 | +1.21（−0.58～+3.00／−0.46～+2.88） | +1.77（−1.77～+5.30／−0.90～+4.43） | +0.59（−1.72～+2.89／−2.11～+3.28） |
| 遞補的 減 第 21 名起（不管條件） | −0.33（−0.84～+0.17／−0.77～+0.11） | −0.40（−1.25～+0.45／−0.96～+0.16） | −0.25（−1.15～+0.64／−1.05～+0.55） |
| 拿掉的 減 留下的非金融 | +0.98（−1.00～+2.96／−0.84～+2.80） | +1.21（−2.55～+4.97／−1.63～+4.05） | +0.68（−2.08～+3.44／−2.09～+3.45） |

**兩邊都不算金融股（百分點；括號是 95% 區間，120 日區塊／60 日區塊）**

| 段 | GUAR：筆／每筆 | H2：筆／每筆 | 差 |
| --- | --- | --- | --- |
| 全期 | 17,287／2.77% | 18,932／2.87% | −0.10（−0.65～+0.46／−0.59～+0.40） |
| 前半 | 9,734／2.73% | 10,415／3.04% | −0.31（−1.33～+0.72／−1.03～+0.42） |
| 後半 | 7,553／2.83% | 8,517／2.67% | +0.16（−0.66～+0.98／−0.60～+0.92） |

**賣不掉與買不到的換一種算法，和 H2 的差（百分點，沒有算區間）**

| 主要算法 | 賣不掉的不算 | 賣不掉的當成全部賠光 | 買不到的算 0 |
| --- | --- | --- | --- |
| −0.11 | −0.10 | +0.00 | −0.11 |

- 「拿掉誰」是定義減隨機名單的平均，「遞補」是隨機名單的平均減 H2，兩個加起來就是和 H2 的差。
- 每天重抽的標準差小，是因為每天換一批股票、雜訊互相抵消；它的分數不能當成「分得出來比較差」，那要看區間。
- 前半與後半的回撤、換手各用自己的帳戶，從空手開始，抱到該半段最後一份名單到期。買到的席次 99.6%；20 日視窗贏 H2 50.6%，不是贏過大盤或母體，也不是每筆的勝率。

### 第五批歷史初篩的限制

- **只能寫「公告過背書保證的公司」**，不能寫成「替別人承擔風險的公司」：達標公告多半是母公司替自己的子公司作保，主旨看不出被保證的是誰。
- **約 9% 認錯**：抽 100 則有 9 則是子公司作保、補正，或其實是資金貸與的，照原定義沒有修。
- **同一家公司會反覆公告**：前 10 檔股票占拿掉的 16.1%。折扣是近似，不是精確的修正。
- **不利的前例**：買負債最低的 AH1 探索段 t −2.11，方向相反。
- **隨機對照可能對定義偏嚴**：補進來的股票和定義相同，取低的分數、高的門檻與折扣也只會更嚴，可能漏掉真的有用的。
- **區間沒有計入前四批看過的定義**。
- **前半與後半不獨立**：前半最後 60 日買的，賣出落在後半。
- 探索段已經被一百多個假設看過，H2 讀過驗證段。

## 第六批歷史初篩

**初篩，不是策略有效的證據，也沒有登記。** 買進前先從 H2 的名單拿掉總資產年增率最高的 5 檔、由第 21～25 名遞補，扣成本後有沒有比 H2 好（[#2027](https://github.com/YiCheng0608/stock-lab/issues/2027)，#1314 第 178 項）。規則見[歷史初篩](evidence.md#歷史初篩)。讀報酬之前就凍結：[裁決](https://github.com/YiCheng0608/stock-lab/issues/1314#issuecomment-8301480160)、[送審](https://github.com/YiCheng0608/stock-lab/issues/2027#issuecomment-8301777053)、[決定](https://github.com/YiCheng0608/stock-lab/issues/2027#issuecomment-8301818304)、[凍結紀錄](https://github.com/YiCheng0608/stock-lab/issues/2027#issuecomment-8301835338)。

### 第六批歷史初篩的跑法

```bash
python tools/research/asset_growth_screen.py --db <研究 DB> --source <#1985 存證的 out/source> --out <新目錄> --inventory
python tools/research/asset_growth_screen.py --db <研究 DB> --source <#1985 存證的 out/source> --out <新目錄> --freeze <freeze.json>
```

- 選項、拒跑與輸出同[第五批](#第五批歷史初篩的跑法)。實跑時先對帳（H2 整個探索段和 #864 的存證逐格相同），通過才建新名單。
- 名單日數、席次、不足 5 檔的天數、折扣倍數，任一個和核准的不同，有值的席次不到 70%，或有一天補不滿 20 檔，就以 exit 3 停下。
- `definitions_sha256` 涵蓋本批的規則、直接沿用的常數與函式，以及第五批雜湊的全部內容；引擎只追一層，再往下以 `tool_commit` 為準。

### 第六批歷史初篩的定義

- **底名單**：凍結的 H2（前 20 名、持有 60 日），名單日 2014-08-14～2019-10-04，1,262 天、25,240 席。後半從 2017-03-15 起。
- **AG**：名單日之前已公布（當天的不算）的最新一季，總資產 ÷ 去年同季 − 1，20 檔裡最高的 5 檔拿掉。同值照 `instrument_id` 由小到大，實際上沒有一天用到。
- **沒有值就留下**：金融業（季報的業別代碼）24.6%、沒有季報 0.1%；季底離名單日超過 200 天、缺去年同季或缺總資產也算沒有值，實際沒有發生。有值的席次 75.3%。
- **拿掉**：6,308 席、662 檔股票，每天 5 檔；2017-06-29 與 2017-07-04 只有 4 檔有值，各拿掉 4 檔。第 5 檔的年增率中位數是 9.6%。
- **遞補**：第 21 名起依序補滿 20 檔，不看條件，同第一批的 REV。
- **隨機名單、分數與門檻**：同[第五批](#第五批歷史初篩的定義)，四種都要過，取最低的分數，要嚴格超過四種各自第 95 百分位最高的與 **2.25** 兩者較大的。金融股不抽的那兩種，是因為 AG 一檔金融股都不會拿掉。
- **折扣**：兩種範圍都是 1.0，也就是不打折。同一檔一年內被拿掉的名單日數是 5.50，每年重抽是 7.55 與 5.85，AG 沒有比較集中。
- **和別的條件重疊**：界線是 AG 拿掉的席次有 50% 也被同一個條件拿掉，都沒有碰到。

  | 條件 | 占 AG 拿掉的 | 反過來，占那個條件拿掉的 |
  | --- | --- | --- |
  | 股本年增率最高的 5 檔（只數過次數） | 46.9% | 46.9% |
  | 股價淨值比最高的 5 檔（第一批 PB） | 45.7% | 45.7% |
  | 應計項目為正（第三批 ACCR） | 42.3% | 50.8% |
  | 公告過背書保證（第五批 GUAR） | 34.0% | 41.0% |
  | 月營收年增率最低的 5 檔（第一批 REV） | 13.4% | 13.4% |

### 第六批歷史初篩的結論

- **沒有提名，整批停。** 提名要前半、後半都比 H2 高，而且分數高過 2.25，兩件都不符合：後半的點估計比 H2 低，分數是 −3.93。
- **拿掉資產成長最高的 5 檔，和 H2 分不出來。** 每筆平均差 +0.01 個百分點（95% 區間 120 日、60 日區塊都是 −0.42～+0.43）。前半 +0.08（−0.81～+0.98、−0.59～+0.76），後半 −0.07（−0.79～+0.65、−0.73～+0.58），也都分不出來。
- **四種隨機名單都沒過線。** 分數是 −3.93、−1.62、−3.56、−1.38。「拿掉誰」這一塊，全期從 20 檔抽是 −0.20（−0.59～+0.18、−0.56～+0.16），金融股不抽是 −0.19（−0.58～+0.19、−0.52～+0.14），都分不出來。
  - 分段看，只有金融股不抽的後半分得出來：−0.50（−0.98～−0.03、−0.92～−0.09），方向是拿掉它們比較差；前半 +0.12（−0.68～+0.91、−0.43～+0.66）分不出來，從 20 檔抽的後半 −0.40（−1.14～+0.34、−1.02～+0.21）也分不出來。兩種抽樣範圍、前後半共四格裡只有這一格，不能說資產成長高的反而該留。
- **勝率比 H2 高；全期分得出來的是遞補那一塊，拿掉誰那一塊分不出來。** 全期多 1.89 個百分點（120 日區塊 +0.62～+3.15、60 日區塊 +0.89～+2.88）；前半 +1.25（−1.25～+3.75、−0.32～+2.82）分不出來，後半 +2.52（+0.90～+4.14、+1.18～+3.86）。
  - 全期拆開看，遞補占 +1.10（+0.60～+1.60、+0.63～+1.57，從 20 檔抽）或 +2.27（+1.02～+3.52、+1.32～+3.22，金融股不抽）；拿掉誰占 +0.79（−0.21～+1.78、−0.06～+1.63）或 −0.38（−1.14～+0.38、−1.04～+0.28），分不出來。
  - 遞補的前半並沒有穩定分得出來：從 20 檔抽是 +0.70（−0.07～+1.46、+0.06～+1.34），兩種區塊不一致；金融股不抽是 +0.96（−0.54～+2.46、−0.19～+2.12），分不出來。後半都分得出來：+1.50（+0.65～+2.35、+0.73～+2.27）與 +3.57（+2.19～+4.96、+2.41～+4.73）。
  - 換股之後，名單裡的金融股從平均每天 4.92 檔變成 6.32 檔。留下的金融股勝率 66.3%，每筆 1.76%。
  - **不寫「比較穩」**：理由同[第五批](#第五批歷史初篩的結論)。全期最大回撤沒有比較小（−21.16%，H2 −20.99%；後半是 −10.12% 對 −13.03%，沒有算區間），勝率多的部分也不能算在這個條件頭上。
- **分不出來不等於資產成長沒有影響。** 四種都要過線，拿掉的每席大約要差 1.2 個百分點（從 20 檔抽的 1.15、金融股不抽的 1.21，用實跑的標準差算），更小的差別看不出來。
- 到這裡停：不換成長率的算法、檔數、天數、種子、門檻或遞補方式，不和別的條件疊在一起，不反過來用，不只看非金融，不只挑前半或後半。重開條件在 `tools/research/topic_notes.json`。

### 第六批歷史初篩的結果

2027-01-02 在研究 DB 實跑兩次（日線只讀到 2019-12-31），輸出（`timings.json` 除外）逐檔相同；`tool_commit` `c097ae48`，`definitions_sha256` `30e11165`，凍結雜湊 `81bf34ff`。先對帳：H2 探索段 2,901 日和 #864 的存證逐格相同。輸出與 `SHA256SUMS` 在 `stock-lab-data/evidence/2027/`，不進 Git。一次 675 秒、第 2 次 653 秒，峰值 1.86 GB（容器 `--memory 3g`）；加上盤點共 28 分鐘。

**和 H2 比，每筆扣成本後（百分點；括號是 95% 區間，120 日區塊／60 日區塊）**

| 比什麼 | 全期 | 前半 | 後半 |
| --- | --- | --- | --- |
| 每筆報酬 | +0.01（−0.42～+0.43／−0.42～+0.43） | +0.08（−0.81～+0.98／−0.59～+0.76） | −0.07（−0.79～+0.65／−0.73～+0.58） |
| 勝率 | +1.89（+0.62～+3.15／+0.89～+2.88） | +1.25（−1.25～+3.75／−0.32～+2.82） | +2.52（+0.90～+4.14／+1.18～+3.86） |

**各自的每筆、勝率、回撤與換手**

| 名單 | 段 | 筆 | 每筆 | 勝率 | 最大回撤 | 年換手 |
| --- | --- | --- | --- | --- | --- | --- |
| H2 | 全期 | 25,137 | 2.60% | 54.1% | −20.99% | 3.77 |
| H2 | 前半 | 12,580 | 2.52% | 50.8% | −20.99% | 3.76 |
| H2 | 後半 | 12,557 | 2.67% | 57.4% | −13.03% | 3.57 |
| AG | 全期 | 25,160 | 2.60% | 56.0% | −21.16% | 3.82 |
| AG | 前半 | 12,582 | 2.60% | 52.1% | −21.16% | 3.76 |
| AG | 後半 | 12,578 | 2.60% | 59.9% | −10.12% | 3.59 |

**和每種隨機名單比**

| 隨機名單 | 抽法 | 隨機名單比 H2（百分點） | 標準差 | 分數 | 1,000 個隨機名單裡不輸它的 | 自己的第 95 百分位 |
| --- | --- | --- | --- | --- | --- | --- |
| 從 20 檔抽 | 每天重抽 | +0.21 | +0.05 | −3.93 | 100.0% | 1.63 |
| 從 20 檔抽 | 每年重抽 | +0.21 | +0.13 | −1.62 | 94.5% | 1.50 |
| 金融股不抽 | 每天重抽 | +0.20 | +0.05 | −3.56 | 99.9% | 1.68 |
| 金融股不抽 | 每年重抽 | +0.19 | +0.13 | −1.38 | 92.0% | 1.55 |

**分數：折扣前後**

| 隨機名單 | 較低的分數 | 折扣 | 打過折 | 取較低的 | 拿掉的每席要差多少才過線（百分點） |
| --- | --- | --- | --- | --- | --- |
| 從 20 檔抽 | −3.93 | 1.0000 | −3.93 | −3.93 | +1.15 |
| 金融股不抽 | −3.56 | 1.0000 | −3.56 | −3.56 | +1.21 |

**差在拿掉誰，還是遞補的本來就比較好（百分點；括號是 95% 區間，120 日區塊／60 日區塊）**

| 比什麼 | 隨機名單 | 哪一塊 | 全期 | 前半 | 後半 |
| --- | --- | --- | --- | --- | --- |
| 每筆 | 從 20 檔抽 | 拿掉誰 | −0.20（−0.59～+0.18／−0.56～+0.16） | −0.00（−0.70～+0.69／−0.51～+0.50） | −0.40（−1.14～+0.34／−1.02～+0.21） |
| 每筆 | 從 20 檔抽 | 遞補 | +0.21（+0.03～+0.39／+0.03～+0.39） | +0.09（−0.26～+0.43／−0.23～+0.41） | +0.33（+0.07～+0.59／+0.12～+0.54） |
| 每筆 | 金融股不抽 | 拿掉誰 | −0.19（−0.58～+0.19／−0.52～+0.14） | +0.12（−0.68～+0.91／−0.43～+0.66） | −0.50（−0.98～−0.03／−0.92～−0.09） |
| 每筆 | 金融股不抽 | 遞補 | +0.20（−0.07～+0.47／−0.06～+0.46） | −0.03（−0.44～+0.38／−0.39～+0.32） | +0.43（+0.01～+0.85／+0.05～+0.82） |
| 勝率 | 從 20 檔抽 | 拿掉誰 | +0.79（−0.21～+1.78／−0.06～+1.63） | +0.55（−1.32～+2.42／−0.59～+1.70） | +1.02（−0.71～+2.75／−0.45～+2.49） |
| 勝率 | 從 20 檔抽 | 遞補 | +1.10（+0.60～+1.60／+0.63～+1.57） | +0.70（−0.07～+1.46／+0.06～+1.34） | +1.50（+0.65～+2.35／+0.73～+2.27） |
| 勝率 | 金融股不抽 | 拿掉誰 | −0.38（−1.14～+0.38／−1.04～+0.28） | +0.29（−1.03～+1.60／−0.65～+1.22） | −1.05（−2.32～+0.22／−2.12～+0.01） |
| 勝率 | 金融股不抽 | 遞補 | +2.27（+1.02～+3.52／+1.32～+3.22） | +0.96（−0.54～+2.46／−0.19～+2.12） | +3.57（+2.19～+4.96／+2.41～+4.73） |

**拿掉的、遞補的、留下的**

| 哪些 | 筆 | 每筆 | 勝率 | 每筆：前半／後半 | 勝率：前半／後半 |
| --- | --- | --- | --- | --- | --- |
| 拿掉的 | 6,278 | 3.41% | 51.0% | 2.53%／4.29% | 48.6%／53.3% |
| 遞補的 | 6,301 | 3.43% | 58.5% | 2.87%／3.99% | 53.6%／63.4% |
| 留下的 | 18,859 | 2.33% | 55.2% | 2.52%／2.14% | 51.6%／58.8% |
| 留下的非金融 | 12,654 | 2.60% | 49.7% | 3.25%／1.73% | 50.7%／48.3% |
| 留下的金融股 | 6,205 | 1.76% | 66.3% | 0.04%／2.68% | 54.5%／72.7% |

**同一天比，差多少（只算兩邊都有的日子，百分點；括號是 95% 區間，120 日區塊／60 日區塊）**

| 比較 | 全期 | 前半 | 後半 |
| --- | --- | --- | --- |
| 拿掉的 減 留下的 | +1.08（−0.97～+3.14／−0.84～+3.01） | +0.02（−3.68～+3.72／−2.66～+2.69） | +2.16（−1.80～+6.12／−1.14～+5.45） |
| 拿掉的 減 留下的非金融 | +0.80（−1.65～+3.24／−1.32～+2.92） | −0.72（−4.84～+3.41／−3.68～+2.24） | +2.55（−1.44～+6.54／−0.58～+5.68） |

**兩邊都不算金融股（百分點；括號是 95% 區間，120 日區塊／60 日區塊）**

| 段 | AG：筆／每筆 | H2：筆／每筆 | 差 |
| --- | --- | --- | --- |
| 全期 | 17,188／2.95% | 18,932／2.87% | +0.08（−0.57～+0.72／−0.51～+0.67） |
| 前半 | 9,777／3.34% | 10,415／3.04% | +0.30（−0.89～+1.50／−0.58～+1.18） |
| 後半 | 7,411／2.43% | 8,517／2.67% | −0.24（−1.10～+0.62／−1.04～+0.57） |

**賣不掉與買不到的換一種算法，和 H2 的差（百分點，沒有算區間）**

| 主要算法 | 賣不掉的不算 | 賣不掉的當成全部賠光 | 買不到的算 0 |
| --- | --- | --- | --- |
| +0.01 | +0.01 | +0.22 | +0.01 |

- 「拿掉誰」是定義減隨機名單的平均，「遞補」是隨機名單的平均減 H2，兩個加起來就是和 H2 的差。
- 每天重抽的標準差小，是因為每天換一批股票、雜訊互相抵消；它的分數不能當成「分得出來比較差」，那要看區間。
- 前半與後半的回撤、換手各用自己的帳戶，從空手開始，抱到該半段最後一份名單到期。買到的席次 99.7%；20 日視窗贏 H2 50.6%，不是贏過大盤或母體，也不是每筆的勝率。

### 第六批歷史初篩的限制

- **公布日是法定期限，不是實際上傳日**：拿掉的席次有 82.3% 的最新一季比期限早上傳，多半是晚用；另有 11 席（0.2%）到名單日當天或之後才第一次上傳，用到當時還沒公開的數字。
- **更正過的數字會混進來**：總資產是 MOPS 整包重建時的現行版本。拿掉的席次有 7.1% 的最新一季標有更（補）正，連去年同季一起算是 12.6%；標記不說改了哪一欄，實際影響多少量不出來。
- **不是獨立的新訊息**：AG 拿掉的有 42.3% 也被應計拿掉，應計拿掉的有 50.8% 也在 AG 裡，不能寫成和應計無關。和股價淨值比重疊 45.7%，和股本增加重疊 46.9%。
- **不利的前例**：應計與股價淨值比都沒有提名。資產擴張也可能是訂單真的變多，總資產看不出是哪一種。
- **隨機對照可能對定義偏嚴**：補進來的股票和定義相同，取低的分數、高的門檻只會更嚴，可能漏掉真的有用的。

## 第七批歷史初篩

**初篩，不是策略有效的證據。** 初篩當時沒有登記；提名的 REVF 後來在 [#2031](https://github.com/YiCheng0608/stock-lab/issues/2031) 登記成前瞻觀察（初篩提名），沒有跑過驗證段（[REVF 的登記](evidence.md#revf-的登記)）。第一批在 H2 上提名的 REV（拿掉月營收年增率最低的 5 檔），換到選股方式不同的 F2 名單上，扣成本後還有沒有比原本的 20 檔好（[#2029](https://github.com/YiCheng0608/stock-lab/issues/2029)，#1314 第 179 項）。規則見[歷史初篩](evidence.md#歷史初篩)。讀報酬之前就凍結：[裁決](https://github.com/YiCheng0608/stock-lab/issues/1314#issuecomment-8310886797)、[送審](https://github.com/YiCheng0608/stock-lab/issues/2029#issuecomment-8311213391)、[決定](https://github.com/YiCheng0608/stock-lab/issues/2029#issuecomment-8311254132)、[凍結紀錄](https://github.com/YiCheng0608/stock-lab/issues/2029#issuecomment-8311300884)。

### 第七批歷史初篩的跑法

```bash
python tools/research/revenue_f2_screen.py --db <研究 DB> --source <#1985 存證的 out/source> --out <新目錄> --inventory
python tools/research/revenue_f2_screen.py --db <研究 DB> --source <#1985 存證的 out/source> --out <新目錄> --freeze <freeze.json>
```

- 選項、拒跑與輸出同[第五批](#第五批歷史初篩的跑法)。實跑時先對帳：F2 整個探索段和 #944 的存證逐格相同，才建新名單。#944 跑的時候已經有 #922 的漲跌幅修正，所以不用第一批的 ±10% 那一步。
- 名單日數、席次、沒有值的席次或折扣和核准的不同，或有一天拿不滿 5 檔、補不滿 20 檔，就以 exit 3 停下。
- `definitions_sha256` 涵蓋本批的規則、直接沿用的常數與函式（含 F2 的排名與營收年增率），以及第五批雜湊的全部內容；引擎與沿用的工具只追一層，再往下以 `tool_commit` 為準。

### 第七批歷史初篩的定義

- **底名單**：凍結的 F2（`round10_research` 第 1 版，前 20 名、持有 60 日），名單日 2014-08-14～2019-10-04，1,262 天、25,240 席。後半從 2017-03-15 起。#944 只存前 20 名，所以整份重排；前 20 名和存證逐日逐名次相同。
- **REVF**：條件和[第一批](#第一批歷史初篩的定義)的 REV 完全相同，讀名單日前一根日線，20 檔裡月營收年增率最低的 5 檔拿掉。沒有值的留下，占 4.8%（1,223 席）。
- **拿掉**：6,310 席、227 檔股票，每天都是 5 檔；89.6% 的營收真的比去年少。
- **遞補**：F2 第 21～25 名依序補滿，不套條件，每天都補得滿。
- **隨機名單**：同一天從有值的股票裡隨機拿掉 5 檔、換上同樣的遞補者，每天重抽與每年重抽各 1,000 個種子。
- **分數與門檻**：兩種抽法取較低的分數，要嚴格超過兩種第 95 百分位較高的與 **2.25** 兩者較大的，而且前半、後半都比 F2 高。
- **折扣**：1.0，也就是不打折。同一檔一年內被拿掉的名單日數是 17.0，每年重抽是 25.8。

### 第七批歷史初篩的結論

- **提名 REVF，最多到前瞻觀察。** 分數 3.13，門檻 2.25；前半、後半都比 F2 高。只能到前瞻觀察，因為 F2 讀過驗證段。
- **每筆比 F2 多 0.73 個百分點**（95% 區間 120 日區塊 +0.24～+1.22、60 日區塊 +0.30～+1.15）。分段看沒有那麼確定：前半 +0.77（−0.16～+1.69、+0.11～+1.43），後半 +0.69（−0.36～+1.74、+0.01～+1.37），120 日區塊都含 0，60 日區塊都不含。
- **全期分得出來的是營收那一塊**：+0.70（+0.36～+1.05、+0.40～+1.01）。前半 +0.78（+0.24～+1.31、+0.37～+1.18）；後半 +0.63（−0.11～+1.38、+0.09～+1.18），兩種區塊不一致。
- **遞補那一塊分不出來**：全期 +0.02（−0.37～+0.42、−0.34～+0.39），前半 −0.01（−0.53～+0.52、−0.40～+0.38）、後半 +0.06（−0.89～+1.01、−0.66～+0.77）也一樣。
- **和 #2004 並列**：H2 上營收那一塊是 +0.35、遞補是 +0.21。那時的隨機名單從全部 20 檔抽，這裡只從有值的抽，兩邊差多少也沒有算區間，所以不比誰大誰小。
- **勝率多 2.03 個百分點**（+0.74～+3.32、+0.83～+3.23）；前半 +2.28（−0.49～+5.05、+0.13～+4.43）、後半 +1.78（−0.41～+3.97、+0.20～+3.36），兩種區塊都不一致。最大回撤 −22.60%，F2 是 −25.27%，沒有算區間。
- **建材營造檢查沒有擋下登記**：留下不拿掉，前半、後半的平均都還比 F2 高；全期兩種區塊不一致，分段都分不出來。核准時寫死：有提名就把建材營造留下、不拿掉，重算一次，前半或後半只要有一段不再比 F2 高就不登記。全期的差從 +0.73 變成 +0.47，這個變化沒有算區間：

  | 百分點；括號是 95% 區間，120 日區塊／60 日區塊 | 全期 | 前半 | 後半 |
  | --- | --- | --- | --- |
  | 和 F2 的差 | +0.47（−0.05～+1.00／+0.02～+0.93） | +0.59（−0.33～+1.51／−0.06～+1.24） | +0.36（−0.76～+1.48／−0.42～+1.14） |
  | 營收那一塊 | +0.59（+0.24～+0.94／+0.28～+0.90） | +0.72（+0.17～+1.27／+0.31～+1.14） | +0.46（−0.26～+1.18／−0.07～+0.99） |
  | 遞補那一塊 | −0.12（−0.55～+0.32／−0.51～+0.27） | −0.13（−0.65～+0.39／−0.51～+0.25） | −0.10（−1.16～+0.95／−0.89～+0.68） |

  這一次的分數是 2.56。它只用來決定要不要登記，不改提名的判定。
- **不是獨立的第二次證據**：F2 和 H2 的股票幾乎不同（席次重疊 7.9%），但日子相同，大盤的影響也相同。
- 到這裡停：不換檔數、門檻、窗口、遞補方式或底名單，不加條件，不只挑前半或後半。重開條件在 `tools/research/topic_notes.json`。

### 第七批歷史初篩的結果

2027-01-03 在研究 DB 實跑兩次（日線只讀到 2019-12-31），輸出（`timings.json` 除外）逐檔相同；`tool_commit` `bee02468`，`definitions_sha256` `71b68496`，凍結雜湊 `ec62b336`。先對帳：F2 探索段 2,265 日和 #944 的存證逐格相同。輸出與 `SHA256SUMS` 在 `stock-lab-data/evidence/2029/`，不進 Git。一次 590 秒、第 2 次 544 秒，峰值 1.85 GB（容器 `--memory 3g`）；加上盤點共 24 分鐘。

**和 F2 比，每筆扣成本後（百分點；括號是 95% 區間，120 日區塊／60 日區塊）**

| 比什麼 | 全期 | 前半 | 後半 |
| --- | --- | --- | --- |
| 每筆報酬 | +0.73（+0.24～+1.22／+0.30～+1.15） | +0.77（−0.16～+1.69／+0.11～+1.43） | +0.69（−0.36～+1.74／+0.01～+1.37） |
| 勝率 | +2.03（+0.74～+3.32／+0.83～+3.23） | +2.28（−0.49～+5.05／+0.13～+4.43） | +1.78（−0.41～+3.97／+0.20～+3.36） |

**各自的每筆、勝率、回撤與換手**

| 名單 | 段 | 筆 | 每筆 | 勝率 | 最大回撤 | 年換手 |
| --- | --- | --- | --- | --- | --- | --- |
| F2 | 全期 | 25,225 | 2.43% | 51.8% | −25.27% | 3.99 |
| F2 | 前半 | 12,613 | 1.58% | 50.5% | −25.27% | 3.83 |
| F2 | 後半 | 12,612 | 3.27% | 53.1% | −18.93% | 3.81 |
| REVF | 全期 | 25,224 | 3.16% | 53.9% | −22.60% | 3.99 |
| REVF | 前半 | 12,613 | 2.35% | 52.8% | −22.60% | 3.83 |
| REVF | 後半 | 12,611 | 3.96% | 54.9% | −18.55% | 3.81 |

**和每種隨機名單比（折扣 1.0，打折前後相同）**

| 抽法 | 隨機名單比 F2（百分點） | 標準差 | 分數 | 打過折 | 1,000 個隨機名單裡不輸它的 | 自己的第 95 百分位 |
| --- | --- | --- | --- | --- | --- | --- |
| 每天重抽 | +0.02 | +0.04 | 16.97 | 16.97 | 0.0% | 1.66 |
| 每年重抽 | +0.01 | +0.23 | 3.13 | 3.13 | 0.0% | 1.64 |

**差在營收，還是遞補的本來就比較好（百分點；括號是 95% 區間，120 日區塊／60 日區塊）**

| 比什麼 | 哪一塊 | 全期 | 前半 | 後半 |
| --- | --- | --- | --- | --- |
| 每筆 | 營收那一塊 | +0.70（+0.36～+1.05／+0.40～+1.01） | +0.78（+0.24～+1.31／+0.37～+1.18） | +0.63（−0.11～+1.38／+0.09～+1.18） |
| 每筆 | 遞補那一塊 | +0.02（−0.37～+0.42／−0.34～+0.39） | −0.01（−0.53～+0.52／−0.40～+0.38） | +0.06（−0.89～+1.01／−0.66～+0.77） |
| #2004 在 H2 上的每筆 | 營收那一塊 | +0.35 | +0.54 | +0.17 |
| #2004 在 H2 上的每筆 | 遞補那一塊 | +0.21 | +0.09 | +0.33 |
| 勝率 | 營收那一塊 | +1.54（+0.52～+2.56／+0.61～+2.47） | +1.65（−0.46～+3.76／+0.03～+3.27） | +1.43（−0.34～+3.20／+0.12～+2.75） |
| 勝率 | 遞補那一塊 | +0.49（−0.51～+1.49／−0.41～+1.39） | +0.64（−0.80～+2.07／−0.48～+1.76） | +0.35（−1.83～+2.53／−1.29～+1.99） |

**拿掉的、遞補的、留下的**

| 哪些 | 筆 | 每筆 | 勝率 | 每筆：前半／後半 | 勝率：前半／後半 |
| --- | --- | --- | --- | --- | --- |
| 拿掉的 | 6,308 | −0.39% | 45.6% | −1.57%／0.80% | 43.9%／47.3% |
| 遞補的 | 6,307 | 2.53% | 53.7% | 1.50%／3.56% | 53.0%／54.4% |
| 留下的（有值） | 17,696 | 3.50% | 54.1% | 2.69%／4.30% | 52.9%／55.3% |
| 留下的（沒有值） | 1,221 | 1.36% | 51.3% | 1.82%／0.78% | 50.3%／52.5% |

**同一天，拿掉的減留下的（有值）（百分點；括號是 95% 區間，120 日區塊／60 日區塊）**

| 全期 | 前半 | 後半 |
| --- | --- | --- |
| −3.89（−5.73～−2.05／−5.52～−2.25） | −4.26（−7.05～−1.48／−6.42～−2.11） | −3.50（−7.41～+0.41／−6.39～−0.61） |

**賣不掉與買不到的換一種算法，和 F2 的差（百分點，沒有算區間）**

| 主要算法 | 賣不掉的不算 | 賣不掉的當成全部賠光 | 買不到的算 0 |
| --- | --- | --- | --- |
| +0.73 | +0.73 | +0.67 | +0.73 |

- 「營收那一塊」是定義減隨機名單的平均，「遞補那一塊」是隨機名單的平均減 F2，兩個加起來就是和 F2 的差。
- 每天重抽的標準差小，是因為每天換一批股票、雜訊互相抵消，所以提名看較低的那個分數。
- 拿掉的每席大約要差 2.1 個百分點才過線（用每年重抽的標準差算）；讀報酬前估 1.7～2.2。
- 前半與後半的回撤、換手各用自己的帳戶，從空手開始，抱到該半段最後一份名單到期。買到的席次 99.9%；20 日視窗贏 F2 68.7%，不是贏過大盤或母體，也不是每筆的勝率。
- 建材營造那張表的程式與輸出是存證的 `out/check/construction.py`、`construction.out`；同一支程式先重現原本的數字才往下算。

### 第七批歷史初篩的限制

- **提名不是通過。** 探索段已經被一百多個假設看過，F2 本身也是在這一段挑出來的。沒有讀驗證段。
- **日子和第一批相同**：同一段行情裡營收差的股票若普遍比較弱，兩份名單會一起看到，不能當成兩次獨立的重現。
- **建材營造**占拿掉席次的 16.3%，F2 全部席次是 10.2%，遞補的只有 5.0%。這一行的營收認列忽高忽低，不一定是衰退；留下它們之後，全期的差從 +0.73 變成 +0.47，這個變化沒有算區間，不能說已經排除只是避開這一行。
- **月營收的公布日是法定期限**（次月 10 日），不是實際公布日。
- **隨機名單不會集中在同一個產業**，營收差的股票可能會，實際的雜訊可能比隨機對照大。
- **股票檔數少**：拿掉的只有 227 檔，前 10 檔占 24.7%。
- **前半與後半不獨立**：前半最後 60 日買的，賣出落在後半。
- **讀報酬之前預期的是「分不出來」**，結果不同；預期與界線都留在裁決裡，沒有事後改。

## 截尾一致性稽核

**只稽核輸入，不讀報酬。** [每天重建的名單](#每天重建的名單)有沒有用到日期在名單日 T 之後的列：同一個 `rebuild_day`，一次讀整份研究 DB，一次只讀 T 以前的列，兩邊的名單逐層比對（[#1930](https://github.com/YiCheng0608/stock-lab/issues/1930)，#1314 第 145 項）。定義由 [#1 決定 8113355168](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8113355168) 核准，看比對結果之前先[凍結](https://github.com/YiCheng0608/stock-lab/issues/1930#issuecomment-8113581106)。不登記假設、不改正式名單。

### 截尾稽核的跑法

```bash
python tools/research/truncation_audit.py --db <研究 DB> --out <新目錄> --picks <evidence/1604/ac4/picks.csv> [--jobs 1|2|3]
python tools/research/truncation_audit.py --db <研究 DB> --out <新目錄> --time 2019-11-12
```

- 只讀，拒絕的情況與容器參數同[純量化基線](#純量化基線)。日期寫死，沒有換日期、換段或換池的選項。
- **先對帳**：完整側 40 天的名次、代號、來源要和 `picks.csv` 全部相同，不同就以 exit 3 停下，不讀截尾側。
- 某張表截尾後沒有列、暖機不到 241 個交易日、讀到清單以外的表，或超過 `--budget-seconds`（預設 1,800 秒），也停下。
- `--time` 只載入一天，印秒數與各表的最大日期，不印名單。
- 輸出：`result.json`、`summary.md`，不含時間（耗時在 `timings.json`），重跑逐位元相同。

### 截尾稽核的定義

- **40 個名單日**：2015～2019 每季第一個交易日，加每季第二個月 12 日以後的第一個交易日。後面那 20 天才測得到月營收，公告日都在 10～12 日。
- **完整側**：照 [AC-4 的跑法](#ac-4-的跑法研究-db)，從 2014-12-05 前 400 個日曆天一次載入到 DB 最後一天。
- **截尾側**：每個 T 重新載入前 400 個日曆天。每條連線把六張表換成只含 T 以前的列的 TEMP VIEW，還原係數與來源函式的查詢也看不到之後的列。各表的日期欄（≤ T）：

| 資料 | 表 | 日期欄 |
| --- | --- | --- |
| 日線、加權指數 | `market_bars` | `trading_date` |
| 三大法人 | `chip_snapshots` | `trading_date` |
| 除權息 | `corporate_actions` | `action_date` |
| 減資、面額變更 | `trading_halts` | `resume_date` |
| 月營收 | `monthly_revenues` | `announcement_date` |
| 重大訊息 | `events` | `event_date` |

- **比對的層**：過濾後的母體、候選代號、來源、池成員、名次、前 5 名，不設容差。
- **結果怎麼用**：全部相同，保留現有的歷史比較；池成員或前 5 名有一筆不同，那個池暫停引用；只有其他層不同，列原因，由統籌決定。

### 截尾稽核的結論

- **這 40 天，兩個池的池成員與前 5 名，和只留 T 以前資料的重建完全相同；候選池有 4 天在來源或前 5 名以外的名次不同，原因是 T 之後的還原係數改變了最後一位元。**
- 完整側的價格乘了 T 之後除權息、減資的還原係數。比率在數學上不變，只有最後一位元會變；剛好等於門檻或剛好同分時，就由它決定。
- **短線池與候選池的歷史比較、[名次拆解](#名次拆解)都照常引用，不修重建**（[決定 8113832557](https://github.com/YiCheng0608/stock-lab/issues/1930#issuecomment-8113832557)）。看不出這個位元會偏向之後漲或跌的那一檔；要修得動產品的規則函式或凍結的雜湊，再重建名單、重跑比較。
- 其餘約 1,200 個探索段名單日與整個已用段都沒有查，見[限制](#截尾稽核的限制)。重開條件在 `tools/research/topic_notes.json`。

### 截尾稽核的結果

2026-12-27 在研究 DB（日線到 2026-11-13）實跑兩次，`result.json`、`summary.md` 逐位元相同；`tool_commit` `7153cb5b`，`definitions_sha256` `8ad79e43`。完整側和 `evidence/1604/ac4/picks.csv` 全部相同。輸出、每個 T 截尾後的最大日期與 `SHA256SUMS` 在 `stock-lab-data/evidence/1930/`，不進 Git；耗時見[研究工具的耗時](../ops/RESEARCH_DB.md#研究工具的耗時與記憶體)。

| 層 | 短線池相同的天數 | 候選池相同的天數 | 短線池檔次 | 候選池檔次 |
| --- | --- | --- | --- | --- |
| 過濾後的母體 | 40／40 | 40／40 | 4,586 | 16,912 |
| 候選代號 | 40／40 | 37／40 | 1,118 | 5,802 |
| 來源 | 40／40 | 37／40 | 1,118 | 5,802 |
| 池成員 | 40／40 | 40／40 | 1,118 | 1,600 |
| 名次 | 40／40 | 39／40 | 1,118 | 1,600 |
| 前 5 名 | 40／40 | 40／40 | 200 | 200 |

每一筆差異。最後一欄用原始價以分數算，不經浮點：

| 名單日 | 差異 | 精確值 |
| --- | --- | --- |
| 2015-04-01 | 3234 與 5347 的第 39／40 名對調 | 5 日報酬 +33/545 與 −33/545，絕對值相同 |
| 2015-10-01 | 2485 只有截尾側有 `near_high_240` | 36.1 ÷ 38.0 ＝ 19/20，剛好在 −5% 門檻 |
| 2017-04-05 | 1326 只有完整側有 `near_high_240` | 95.0 ÷ 100.0 ＝ 19/20 |
| 2019-04-01 | 9921 只有完整側有 `near_high_240` | 209.0 ÷ 220.0 ＝ 19/20 |

- 規則是「≥ −5%」，照精確值三檔都該有這個來源，所以兩側都不是每次都對。三檔在兩側都沒有進池。
- 候選池 5,802 檔次裡，5,663 檔次的價格基準不同；除了收盤價，其他特徵值最大只差 4.4e-16。
- **受影響的表**：已發表的比較只取入選的股票，所以那三檔的來源進不了任何一張表。會讀第 6 名以後的來源與 5 日報酬的是[名次拆解](#名次拆解)的候選池。2015-04-01 拿掉任何一項後的前 5 名，都沒有這兩檔。

### 截尾稽核的限制

- **只查 40 天**：探索段其餘約 1,200 個名單日沒有查，已用段一天都沒有查。就算把 40 天當成隨機抽樣，0 天不同也只能說每個池不同的日子在 95% 信心下不超過約 7%；而且日子是指定的，不是隨機抽的。剛好同分如果落在第 5／6 名或池的最後一名，前 5 名或池成員就會變，這 40 天沒有遇到。
- **只抓得到日期在 T 之後的列**：之後改寫過的值（例如法人重抓、營收更正）DB 只留最後一版，查不出來。
- **`instruments` 是現在的值**：類型與代號沒有歷史，兩側都一樣。[日線排除清單](../ops/RESEARCH_DB.md#研究工具的日線排除清單)也是事後整理的，兩側共用。
- 月營收找上個月年增率時沒有限制公布日（`candidate_pool.revenue_hits`）。研究 DB 2014-12～2019-12 公布的 102,641 筆裡，沒有一筆的上個月比它晚公布，所以這段資料碰不到。
- **之後靠 CI 擋**：`test_truncation_audit.py` 在 T 之後加六類資料，重建的名單要不變。它不含剛好同分的情形，抓不到上面那種差異。

## 三區預覽

**研究預覽，未經驗證；不推送、不上頁面。** 預覽本身不算報酬，報酬看[向前紀錄](#向前紀錄)與[歷史回測](#歷史回測)。每個名單日把[每天重建的名單](#每天重建的名單)分成短線、趨勢、波段三區。每區最多 5 檔、三區合計最多 15 檔，可以空缺，跨區不重複（[#1707](https://github.com/YiCheng0608/stock-lab/issues/1707)，[#1695](https://github.com/YiCheng0608/stock-lab/issues/1695) 期 3）。依據：
- 使用者決定：#1 [7885324625](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7885324625)；
- 統籌決定：#1 [7893786699](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7893786699)、#1707 [決定 7893891822](https://github.com/YiCheng0608/stock-lab/issues/1707#issuecomment-7893891822)。

格式與去重規則凍結之後，才開始期 4 的[向前紀錄](#向前紀錄)。

### 跑法

```bash
python tools/research/three_zone_preview.py --db <正式 DB 的唯讀副本> --out <目錄> [--min-free-gb <GiB>]
```

- 只讀。拒絕的情況同[純量化基線](#純量化基線)：正式 DB、台北 21:30～23:30、可用記憶體不足。
- 命令列只有這三個旗標。起日、區、K、上限、去重、文字都寫死，沒有旗標可以改。
- 以下任一項和凍結的不同就拒絕（同 `forward_watch` 的做法）。改了就是新版本，要重新凍結，向前紀錄也重新起算。
  - `backtest_baseline.VERSION`、`round60_research.VERSION` 不是 1；
  - `round60_research.definitions_sha256()` 不是 `77b51294…2d54`；
  - 本工具自己的 `definitions_sha256()` 不是 `FROZEN_SHA256`。
- **名單日**：保留段（`backtest_baseline.SEGMENTS` 的 `reserve`，2026-11-14 起）的第一個交易日，到副本最後一個交易日，**含最後一天**。最後一天的名單就是隔天早上的預覽，不需要 T+1。
- **載入**：`portfolio_research.load_market(capital_reduction=True)`，從起日往前 `LOAD_DAYS`（400 個日曆天）。不需要 #779 成員表。

### 三區

三區都 import 現成的定義，不另寫、不新增假設：

| 區 | 持有期 | K | 候選與排序 | 證據狀態（每檔都標） |
| --- | --- | --- | --- | --- |
| 短線 `short` | 1～5 日 | 5 | 短線池照池的名次前 5（`rebuild_day` 的 `short`） | 短線池照池的名次前 5（#1604 基線 S0，不是登記的假設）：探索段對加權指數 t −4.31 |
| 趨勢 `trend` | 5～10 日 | 10 | CC3（`round60_research` 第 1 版）：候選池裡符合 `trend_ids` 的先，其餘照池的名次（`ordered`），前 5 | CC3 趨勢延續，前瞻觀察（未通過驗證） |
| 波段 `swing` | 10～20 日 | 20 | 候選池照池的名次前 5（`rebuild_day` 的 `candidate`） | 候選池照名次前 5（第五十九輪留下的現行做法），驗證段對同池 t 2.15，不是通過驗證的假設 |

- 趨勢區照 CC3 的定義取滿 5 檔（池不到 5 檔時例外）。每檔有 `trend_met` 欄：
  - 「否」的另標「未符合趨勢條件，照池名次排入（CC3 的定義）」；
  - 這是 CC3 自己定義裡的名次，不算湊數（決定 7893891822 第 1 點）。
- **去重**：
  - 同一檔落在多區時，留在持有期較長的一區（波段＞趨勢＞短線），比的是各區去重前的名單；
  - 其他區列一行「也符合（列在 X 區）」，不占名額；保留那一列的 `also_meets` 寫出其他區；
  - 空出的名額**不遞補**，所以每區的名單一定是它登記定義的子集合；
  - 區內順位（`zone_rank`）是去重前的順位，不重排。
- **空缺**：某區當天去重後 0 檔，寫「今天沒有」；1～4 檔照實列。
- **進出場**：照引擎（[進出場、成本與下市](#進出場成本與下市)）。
  - 進場：T+1 開盤買；買進那根一字鎖漲停不買。
  - 出場：第 K 根收盤賣；賣出那根一字鎖跌停、停牌或沒有日線就順延到下一根的開盤。
- **停損與目標**：無，因為引擎不設。`stop`、`target` 欄留空，每區表頭寫一次「停損與目標：無（引擎不設，第 K 根收盤出場）」。
  - `ref_close` 是 T 當天的收盤價（不是還原價），只當參考。
  - 要加停損或目標，就另登記假設、另開研究單、重新凍結。

### 輸出

五個檔，`backend/tests/test_three_zone_preview.py` 在 #1604 的 fixture 上以金樣鎖住：

- `picks.csv`：入選（`pick`）與也符合（`also_meets`）每檔一列。欄位：名單日、區、狀態、區內順位、股票、池與池的名次、候選來源、`trend_met`、進場、出場、停損、目標、`ref_close`、資料日期（T）、證據狀態、`also_meets`、`kept_zone`、`source_kind`（`historical_sim`）。
- `days.csv`：每個名單日一列，內容是：
  - 兩個池的檔數、符合趨勢條件的檔數；
  - 各區去重前、去重後的檔數，是否空缺；
  - 去重前的重疊率。
- `summary.md`：
  - 第一行標「研究預覽，未經驗證」；
  - 命令、`tool_commit`、`definitions_sha256`、副本的最新日線與 alembic；
  - 三區定義與證據狀態；
  - 各區每天平均檔數、空缺天數、不足 5 檔天數，重疊率，耗時與峰值記憶體；
  - 每天三區的表。
- `tables.json`：同 `summary.md` 的數字與每天的計數。
- `definitions.json`：凍結的定義全文，即雜湊的原文。

**重疊率**是 #1695 決策條件第 3 點，在去重前算、取名單日平均：
- 公式是 `round60_research.share(短的區, 長的區)`＝|短 ∩ 長| ÷ |短|；
- 相鄰的兩組是短線對趨勢、趨勢對波段，短線對波段只列出；
- 任一區當天是空的，那一天不算，另列天數。

### 凍結

- `definitions_sha256` `3948584e8672cccbb95c8b9a402b191e394c5cc61331ec6d6086f04a24c0b7dc`（`three_zone_preview` 第 1 版，`FROZEN_SHA256`）。
- 雜湊涵蓋：
  - 三區（名稱、持有期、池、K、定義文字、證據狀態）、順序、每區 5 檔與合計 15 檔；
  - 去重的規則（留長區、比去重前、不遞補）；
  - 各段文字：標示、空缺、停損與目標、趨勢未符合、也符合、進場、出場；
  - 重疊率的組與算法；
  - 五個檔名與 `picks.csv`／`days.csv` 的欄位；
  - 起日 2026-11-14、`LOAD_DAYS`、`capital_reduction`、`LIST_KINDS`、`MAIN_HOLD`；
  - `backtest_baseline.VERSION`，`round60_research` 的版本與 `definitions_sha256`。後者已經涵蓋重建的池與它呼叫的產品程式、`trend_ids`、`ordered`、`share`；
  - 本工具函式的原始碼 sha256。
- 合併後，統籌把凍結的 commit 寫進 #1695（AC-3）。

### 保留段的結果

**只看檔數與重疊，不算報酬。** 在正式 DB 唯讀副本上實跑一次：
- 放行：[#1707 決定 7894056402](https://github.com/YiCheng0608/stock-lab/issues/1707#issuecomment-7894056402)；時間 2026-12-21 04:41～04:42。
- 副本：`copy_db.py`，5.94 GB，444 秒；最新日線 2026-12-18，alembic `0081_perf_rollups`；跑完已刪。
- 命令：`python tools/research/three_zone_preview.py --db /db/stock.db --out /out`。
  - 容器 `research-1707-preview`，`--memory 4g`，副本唯讀掛載；
  - `tool_commit` `82c754eb60c1310c2517371c23be18dacacd4a49`；
  - `definitions_sha256` 同上。
- 名單日 2026-11-16～2026-12-18，共 25 天。
- 耗時 28.7 秒，峰值記憶體 0.22 GB。

| 區 | 每天平均（去重後） | 去重前 | 空缺天數 | 不足 5 檔天數 |
| --- | --- | --- | --- | --- |
| 短線 | 3.80 | 5.00 | 0 | 19 |
| 趨勢 | 2.68 | 5.00 | 2 | 25 |
| 波段 | 5.00 | 5.00 | 0 | 0 |

- 三區合計每天平均 11.48 檔，最多 13 檔。
- 去重前的重疊率（名單日平均）：
  - 短線對趨勢 17.6%；
  - 趨勢對波段 46.4%；
  - 短線對波段 15.2%，只列出。
  - 25 天都算入。
- 全部輸出：[summary.md](https://github.com/YiCheng0608/stock-lab/blob/pr-assets/1707/assets/run-2026-12-21/summary.md)、[tables.json](https://github.com/YiCheng0608/stock-lab/blob/pr-assets/1707/assets/run-2026-12-21/tables.json)、[picks.csv](https://github.com/YiCheng0608/stock-lab/blob/pr-assets/1707/assets/run-2026-12-21/picks.csv)、[days.csv](https://github.com/YiCheng0608/stock-lab/blob/pr-assets/1707/assets/run-2026-12-21/days.csv)、[definitions.json](https://github.com/YiCheng0608/stock-lab/blob/pr-assets/1707/assets/run-2026-12-21/definitions.json)、[run.log](https://github.com/YiCheng0608/stock-lab/blob/pr-assets/1707/assets/run-2026-12-21/run.log)。

### 向前紀錄

**研究預覽，未經驗證；只當紀錄，不推送、不上頁面、不改名單。** 現在只有波段區還在記：每月把它扣成本的結果與空缺寫進 #699 月報，滿 60 個交易日後月報多列 #1695 決策條件的表。三區的去留使用者都已決定，沒有等這 60 天，看的是[歷史回測](#歷史回測)（[#1 決定 8248590933](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8248590933)）：短線區結束，趨勢區併進波段區，波段區留在研究預覽（[#1 決定 8249839906](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8249839906)）。定案：[#1712](https://github.com/YiCheng0608/stock-lab/issues/1712#issuecomment-7894941365)。

- **短線區在 2026-12-28 結束，定案不獨立推薦**（[#1 決定 8133724328](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8133724328)，[#1955](https://github.com/YiCheng0608/stock-lab/issues/1955)）：
  - 向前紀錄停在 2026-12-24，是決定前的最後一個交易日。`forward_watch --watch TZS` 的 cutoff 比它晚就拒絕（exit 2）；沒給 cutoff、副本又比它新時也拒絕。這一天（含）以前照算，數字不變。
  - 每月檢討與 #699 月報不再跑、不再列。`TZS` 那一列、定義與下面的算法都保留，用來重現歷史。
  - 短線區去重前的名單照樣重建：重現趨勢區的歷史時，短線對趨勢的重疊率是它決策條件第 3 點的一部分。
  - 不影響今日名單（含 AI 短線名單與短線池）、08:45 通知，也不停新的短線策略歷史研究。
- **趨勢區在 2026-12-31 併進波段區，不再單獨列**（[#1 決定 8249839906](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8249839906)，[#1995](https://github.com/YiCheng0608/stock-lab/issues/1995)）：
  - 「併進」只是不再單獨列：兩區重複的股票去重時本來就留在波段區；趨勢區多出來的股票不會加進波段區，波段區的名單、名次、檔數、K 與去重都不變。
  - 向前紀錄停在 2026-12-31，是決定當天。`forward_watch --watch TZT` 的拒絕方式同 `TZS`：cutoff 比它晚，或沒給 cutoff 而副本比它新，就 exit 2；這一天（含）以前照算，數字不變。
  - 每月檢討與 #699 月報不再跑、不再列。`TZT` 那一列、定義與下面的算法都保留，用來重現歷史。最後一份紀錄由統籌在 2027-01-05 用每月檢討的同一份副本跑。
  - 趨勢區去重前的名單照樣重建：波段區 `tables.json` 的重疊率與 `CC3` 的對照要用。
  - 選股規則 `CC3` 另有自己的前瞻紀錄，照舊；今日名單與 08:45 通知不變。
- **入口**：[`forward_watch`](evidence.md#前瞻監測與下架) 的來源 `three_zone_preview`，三區各一列：`TZS`（短線）、`TZT`（趨勢）、`TZW`（波段），類別「研究預覽」。`monthly_review` 從 `WATCHES` 讀，加列就跑到，有結束日（`ended`）的列不跑，不另開入口。
- **凍結檢查**：以下任一項和登記的不同就拒絕（exit 2）。要改就是新版本，重新凍結，向前紀錄重新起算。
  - `three_zone_preview.VERSION` 不是 1；
  - `definitions_sha256()` 不是 `3948584e…c0b7dc`；
  - `three_zone_preview.source_problems()` 不是空的，它檢查 `backtest_baseline`、`round60_research` 的版本、`round60_research` 的雜湊與 `FROZEN_SHA256`。
- **起日**：2026-12-21（PR #1708 合併日，凍結 commit `ab89a58c`）。訊號日從起日（含）以後的第一個交易日起，到 cutoff 的前一個交易日；T+1 起有淨值。[保留段的結果](#保留段的結果)那 25 天（2026-11-16～12-18）是凍結前的，不算。暖機讀起日前 `LOAD_DAYS`（400 個日曆日），含減資停止買賣。
- **每區怎麼算**：
  - 名單：每個訊號日用 `three_zone_preview` 自己的函式（`rebuild_one`、`zone_lists`、`dedupe`、`day_rows`）重建三區，取這一區**去重後**的名單；被移到持有期較長的區的不算，不遞補，當天沒有就是現金。
  - 進出場與成本照[進出場、成本與下市](#進出場成本與下市)：T+1 開盤買、第 K 根收盤賣（K 是 5／10／20），來回 68.5 bps，下市、轉出照最後收盤出場。
  - 基準：同池全部（等權、同引擎、同 K）。短線區是短線池，趨勢區、波段區是候選池。
  - 去重前的名單只列出（`summary.md`「數字」表的「對照基準」、`tables.json` 的 `excess.reference`、`zone.before`）：短線區是 S0，趨勢區是 CC3（數字和 `forward_watch` 的 `CC3` 那列相同，測試鎖住）。波段區是持有期最長的一區，去重前與去重後相同，不另算。
- **決策條件表**（每列 `summary.md`「決策條件」段、`tables.json` 的 `decision`）：

  | 點 | 怎麼算 | 判定 |
  | --- | --- | --- |
  | 1 探索段與驗證段都通過 | 不重算，寫死。短線：S0 不是登記的假設，驗證段沒有跑，探索段對加權指數 t −4.31。趨勢：CC3 驗證段對同池 t 1.41 < 3.511（[第六十輪](evidence.md#第六十輪探索段與驗證段結果)）。波段：候選池前 5 名 K＝20 不是登記的假設，驗證段對同池 t 2.15 < 3.504（[第五十九輪](evidence.md#第五十九輪探索段與驗證段結果)） | 三區都不成立 |
  | 2 最大回撤 | 本區淨值的最大回撤減同池全部的（同 K） | 差 ≤ −5 個百分點不成立（剛好深 5 點也不成立，同 #1608） |
  | 3 相鄰區重疊率 | 去重前、名單日平均，`round60_research.share(短的區, 長的區)`，同[輸出](#輸出)的重疊率；短線看短線對趨勢，趨勢看兩組，波段看趨勢對波段；短線對波段只列出 | 任一組 > 50% 不成立（該併區） |
  | 4 向前紀錄 | 向前交易日數（有淨值的日子）；淨期望＝已賣出每筆扣全部成本的報酬平均，期末未賣不算；方向＝向前對同池超額日均的正負和驗證段的比（趨勢 +3.88 bps、波段 +4.15 bps，都是正） | 滿 60 日、淨期望 > 0 且方向一致才成立；短線沒有驗證段，方向寫「無法判定（驗證段沒有跑）」 |

  未滿 60 個交易日時，第 2～4 點寫「樣本不足」，只列數字。`forward_judge` 的判定（對同池全部、M＝60）照常算、照常進變差／變強清單，類別的說明（`KIND_NOTES`）寫明只當紀錄。
- **另列**：對同池全部與加權指數的超額、空缺天數、不足 5 檔天數（去重後、有池的訊號日）、每天平均檔數（去重前、去重後）、三組重疊率。
- **月報**：`monthly_review` 的 `summary.md` 有「三區預覽（研究預覽，未經驗證）」一段，只列波段區一行，不列重疊率（要看的另外兩區都結束了），#699 每月一則（寫法見 [evidence.md 每月流程](evidence.md#前瞻驗證-h1)第 6 步）。波段區滿 60 日時，那段多一張決策條件表，第 3 點（重疊）旁邊寫明趨勢區已併入、只當紀錄；算法與 `tables.json` 不變。
- **試跑**（AC-3）：在正式 DB 唯讀副本上跑一次。
  - 放行：[#1712 決定 7895487868](https://github.com/YiCheng0608/stock-lab/issues/1712#issuecomment-7895487868)；時間 2026-12-21 06:29～06:43。
  - 副本：`copy_db.py` 到 volume `task-1712_copy`，5.94 GB，729 秒；最新日線 2026-12-18，alembic `0081_perf_rollups`；跑完已刪。
  - 命令：`python tools/research/forward_watch.py --db /db/stock.db --watch <TZS｜TZT｜TZW> --out /out`，容器 `research-1712-tz`，`--memory 4g`，副本唯讀掛載；`tool_commit` `41524478`。
  - 結果：副本的最後交易日 2026-12-18 早於起日 2026-12-21，三列都是 0 個名單日、0 日，「樣本不足（累積 0／60 日）」。第一個名單日要等 2026-12-21 晚上的 daily 收完。
  - 耗時：TZS 25.0 秒、TZT 18.2 秒、TZW 12.8 秒。峰值記憶體各 0.19 GB。
  - 輸出：[pr-assets/1712 的 run-2026-12-21](https://github.com/YiCheng0608/stock-lab/tree/pr-assets/1712/run-2026-12-21)。
- **短線區的收尾紀錄**（[#1955](https://github.com/YiCheng0608/stock-lab/issues/1955)）：**樣本不足（累積 3／60 日），只列數字，不是判定。**
  - 正式 DB 唯讀副本，最新日線 2026-12-24，2026-12-28 跑，cutoff 2026-12-24。3 個訊號日（12-21～12-23），3 個有淨值的交易日（12-22～12-24）。
  - 買進 10 筆，都還沒到期，所以沒有每筆淨期望。去重後每天平均 3.33 檔，空缺 0 天，不足 5 檔 3 天。
  - 日均超額：對同池全部 +0.250%（t 1.95），對加權指數 +1.440%（t 0.99）。最大回撤 −0.60%，同池全部 −0.98%。
  - 短線對趨勢的重疊率 26.7%（3 天）。
  - 改動前後的程式各跑一次，`TZS`、`TZT`、`TZW` 的 `tables.json` 扣掉時間、耗時、記憶體、命令與 commit 之後逐欄相同。
  - 輸出：[pr-assets/1955 的 run-2026-12-28](https://github.com/YiCheng0608/stock-lab/tree/pr-assets/1955/run-2026-12-28)。
- **測試**：`backend/tests/test_forward_watch_tz.py`。在 #1604 的 fixture 上：
  - 三列的五個輸出檔以金樣鎖住；
  - 起日以前的名單日不進紀錄；資料尾端多加日子，原有日子的數字不變；
  - 版本或雜湊不符就拒絕；
  - 名單和 `three_zone_preview` 自己跑的相同，趨勢區去重前和 `CC3` 那列相同；
  - 每筆報酬照開盤價、收盤價與成本手算；
  - 決策條件的邊界（剛好 −5 點、剛好 50%）。

  fixture 的候選池最多 4 檔，波段區會拿走短線、趨勢的每一檔，所以凍結定義下這兩區天天是空的（現金）。要驗買進的名單，測試另把波段區截成前 1 名、趨勢區去掉短線區的名字再跑一次。

### 歷史回測

**只列不判：已用段是看過很多次的樣本，不是樣本外證據。** 使用者決定兩區不等 60 個交易日，先用歷史看該併區、留在研究預覽或不做（[#1 決定 8248590933](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8248590933)，[#1993](https://github.com/YiCheng0608/stock-lab/issues/1993)，#1314 第 166 項）。照[研究規則](evidence.md#研究規則)第 9 條做：不登記假設、不計入累計。哪一種結果對應哪一種提案，讀報酬之前寫死在 #1993；提案（#1 [8249286379](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8249286379)）使用者選 A：趨勢區併進波段區、不再單獨列，波段區留在研究預覽（[#1 決定 8249839906](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-8249839906)），做法見[向前紀錄](#向前紀錄)。

```bash
python tools/research/zone_history.py --db <研究 DB> --evidence <evidence> --out <新目錄> --inventory
python tools/research/zone_history.py --db <研究 DB> --evidence <evidence> --out <新目錄> --jobs 3
```

- **規則**全部 import：名單、去重是 `three_zone_preview` 第 1 版，模擬與淨期望是 `forward_watch` 的。凍結的版本或雜湊不符就拒絕（exit 2）。拒絕的其他情況與容器參數同[純量化基線](#純量化基線)。沒有換段、換窗長、換 K 或換區的選項。
- **共同名單日**：當天有候選池，而且兩區都在 2026-11-13 收盤前到期（由抱 20 日的波段區決定）。**主看**是最後 60 個；其他窗從它往前接著切，不足 60 天的不列。名單日不重疊，但相鄰兩窗的持有日會重疊（例如波段區往前第 1 窗抱到 2026-08-14，主看從 2026-07-21 就開始算）。
- **每個窗各自從現金開始**，到最後一筆買進的第 K 根為止，窗與窗不共用部位。空單照算一天，錢留現金，不遞補。那天賣不掉的列在「期末沒賣掉」，不進每筆統計。
- **每筆**：主看的算賣掉的每一筆（`forward_watch.net_expectancy`）；另列「第一筆」，同一檔還抱著時再買的不算（同[持有期網格](#口徑)）。
- **先對帳再看報酬**：兩個池的名單和 `evidence/1842` 相同；波段區整段和 `evidence/1697` 的候選池 K＝20 相同（未四捨五入的值也比）。不符以 exit 3 停下。
- `--inventory` 只重建名單、數檔數與缺的日線，不算報酬。輸出不含時間（耗時在 `timings.json`），重跑逐位元相同。

**照事先寫死的表：趨勢區落在「併區」（併進波段區），波段區落在「留在研究預覽」。**

| | 趨勢區（K＝10） | 波段區（K＝20） |
| --- | --- | --- |
| 去重前重疊率 > 50% 就併區：主看／整段 | 67.3%／77.5% | 同左 |
| 每筆淨期望 ≤ 0 就不做：主看／整段 | −1.39%／−0.66% | +1.81%／+2.65% |
| 最大回撤比同池深 5 點以上就不做：主看／整段 | +6.11／+24.53 | −2.84／−6.46 |
| 落在 | 併區；不看重疊的話是不做 | 留在研究預覽 |

- **波段區兩段不完全一致**：整段的回撤比同池深 6.46 點，超過 5 點；主看的 60 天沒有超過。表上這一條只看主看的 60 天。
- **主看對同池都分不出來**：波段區平均為正，+0.89 點（t 0.25）；趨勢區平均是負的，−11.07 點（t −0.99）。
- **主看的 60 天很短**：波段區約 3 個獨立樣本、趨勢區約 6 個，單看接近丟銅板（[60 日前瞻門檻](evidence.md#60-日前瞻門檻)）。8 個窗裡，主看的每筆淨期望波段區排第 5、趨勢區排第 6；> 0 的窗，波段區 6 個、趨勢區 4 個。
- **趨勢區的回撤較淺，不能當成比較會避險**：去重後每天平均 1.63 檔，60 天有 20 天是空單，沒買的錢是現金。
- **趨勢區的數字不能當成 CC3 本身的結果**：去重前的名單和候選池前 5 名重疊近八成，那部分的 K＝10 在[持有期網格](#持有期網格)列過。這裡買的是剩下的（主看約三成、整段兩成多），當天都不在候選池前 5 名，在這一段是第一次跑。
- 兩區都沒有通過決策條件第 1 點，所以沒有「獨立推薦」這個選項。

**趨勢區每個窗**（「對同池」「對加權指數」是整窗複利報酬相減，單位是百分點；t 用每日差）

| 窗 | 名單日 | 獨立樣本 | 空單天數 | 平均檔數 | 趨勢對波段重疊 | 買進／應買 | 勝率 | 每筆淨期望 | 每筆淨期望（第一筆） | 對同池（t） | 對加權指數（t） | 最大回撤 | 減同池（點） |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **主看** | 2026-07-20～2026-10-14 | 6 | 20 | 1.63 | 67.3% | 97／98 | 36.1% | −1.39% | −2.15% | −11.07（−0.99） | −9.35（−0.74） | −3.67% | +6.11 |
| 整個已用段 | 2024-09-30～2026-10-14 | 49 | 180 | 1.12 | 77.5% | 549／555 | 41.3% | −0.66% | −0.35% | −19.37（−0.77） | −110.63（−2.54） | −12.23% | +24.53 |
| 往前第 1 窗 | 2026-04-22～2026-07-17 | 6 | 43 | 0.38 | 92.3% | 21／23 | 42.9% | 3.33% | 3.78% | +6.83（0.35） | −12.33（−0.71） | −1.43% | +18.10 |
| 往前第 2 窗 | 2026-01-14～2026-04-21 | 6 | 28 | 0.65 | 87.0% | 38／39 | 63.2% | 4.05% | 2.95% | −15.62（−1.02） | −29.91（−1.86） | −4.43% | +7.02 |
| 往前第 3 窗 | 2025-10-17～2026-01-13 | 6 | 15 | 1.20 | 76.0% | 71／72 | 46.5% | 0.37% | 1.91% | −6.41（−0.90） | −17.97（−2.01） | −3.62% | +5.95 |
| 往前第 4 窗 | 2025-07-22～2025-10-16 | 6 | 24 | 0.85 | 83.0% | 50／51 | 36.0% | −0.47% | −0.90% | −11.51（−1.28） | −23.24（−2.74） | −2.60% | +4.01 |
| 往前第 5 窗 | 2025-04-25～2025-07-21 | 6 | 18 | 1.62 | 67.7% | 97／97 | 37.1% | −2.34% | −2.03% | −7.09（−1.41） | −22.23（−2.58） | −6.60% | −2.94 |
| 往前第 6 窗 | 2025-01-17～2025-04-24 | 6 | 16 | 1.32 | 73.7% | 79／79 | 54.4% | 1.66% | 2.25% | +13.62（0.81） | +12.07（0.65） | −4.70% | +24.35 |
| 往前第 7 窗 | 2024-10-23～2025-01-16 | 6 | 12 | 1.32 | 73.7% | 79／79 | 34.2% | −2.70% | −2.53% | +8.43（1.15） | −3.90（−0.51） | −5.09% | +9.91 |

**波段區每個窗**

| 窗 | 名單日 | 獨立樣本 | 空單天數 | 平均檔數 | 趨勢對波段重疊 | 買進／應買 | 勝率 | 每筆淨期望 | 每筆淨期望（第一筆） | 對同池（t） | 對加權指數（t） | 最大回撤 | 減同池（點） |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| **主看** | 2026-07-20～2026-10-14 | 3 | 0 | 5.00 | 67.3% | 289／300 | 47.1% | 1.81% | 3.65% | +0.89（0.25） | +1.17（0.04） | −14.93% | −2.84 |
| 整個已用段 | 2024-09-30～2026-10-14 | 24 | 0 | 5.00 | 77.5% | 2404／2470 | 45.5% | 2.65% | 1.72% | +23.30（1.36） | −39.19（−0.49） | −42.96% | −6.46 |
| 往前第 1 窗 | 2026-04-22～2026-07-17 | 3 | 0 | 5.00 | 92.3% | 284／300 | 41.9% | 1.09% | 2.41% | +4.62（1.33） | −19.92（−1.22） | −25.66% | −0.63 |
| 往前第 2 窗 | 2026-01-14～2026-04-21 | 3 | 0 | 5.00 | 87.0% | 281／300 | 58.7% | 15.55% | 11.20% | +19.71（3.12） | +21.35（0.98） | −10.24% | −0.49 |
| 往前第 3 窗 | 2025-10-17～2026-01-13 | 3 | 0 | 5.00 | 76.0% | 295／300 | 51.9% | 6.42% | 4.16% | +8.43（1.73） | −1.88（−0.12） | −7.87% | −0.82 |
| 往前第 4 窗 | 2025-07-22～2025-10-16 | 3 | 0 | 5.00 | 83.0% | 297／300 | 51.9% | 5.72% | 3.82% | +5.98（1.33） | −1.03（−0.03） | −8.72% | −1.44 |
| 往前第 5 窗 | 2025-04-25～2025-07-21 | 3 | 0 | 5.00 | 67.7% | 299／300 | 46.2% | 2.07% | 0.88% | −2.12（−0.44） | −16.86（−1.66） | −5.44% | −1.90 |
| 往前第 6 窗 | 2025-01-17～2025-04-24 | 3 | 0 | 5.00 | 73.7% | 297／300 | 40.4% | −4.91% | −4.50% | −2.93（−0.45） | −8.54（−0.72） | −32.85% | −2.90 |
| 往前第 7 窗 | 2024-10-23～2025-01-16 | 3 | 0 | 5.00 | 73.7% | 294／300 | 30.3% | −4.60% | −5.70% | −3.16（−0.66） | −13.70（−1.26） | −18.51% | −4.68 |

**缺的日線**：主看的 60 天，兩區自己買的都沒有缺。整段波段區有 10 檔、60 個「檔 × 日」沒有日線，停牌的順延賣出，下市的以最後收盤賣出。同池在主看的 60 天有 6 檔：4 檔減資停止買賣、1 檔財報未如期公告被停止買賣、1 檔下市，都不是漏抓。

2026-12-31 在研究 DB（日線到 2026-11-13）實跑兩次，輸出（`timings.json` 除外）逐檔相同；`tool_commit` `5a7cef45`，`definitions_sha256` `1e7490b7`。輸出與 `SHA256SUMS` 在 `stock-lab-data/evidence/1993/`，不進 Git；耗時見[研究工具的耗時](../ops/RESEARCH_DB.md#研究工具的耗時與記憶體)。

### 手上最多 1 份

**只列不判：探索段與已用段都看過很多次，不是樣本外證據。** 回答一個問題：波段區如果同一檔手上最多 1 份，重複入選的改買下一名，歷史上的回撤有沒有變淺、報酬有沒有變差（[#1997](https://github.com/YiCheng0608/stock-lab/issues/1997)，#1314 第 168 項，[決定 8256210542](https://github.com/YiCheng0608/stock-lab/issues/1314#issuecomment-8256210542)）。照[研究規則](evidence.md#研究規則)第 9 條做：不登記假設、不計入累計。看到什麼就怎麼做，讀報酬之前寫死在 #1997。

```bash
python tools/research/single_unit_cap.py --db <研究 DB> --evidence <evidence> --out <新目錄> --check
python tools/research/single_unit_cap.py --db <研究 DB> --evidence <evidence> --out <新目錄>
```

- **現行**：候選池前 5 名、抱 20 日，就是[持有期網格](#持有期網格)的那一格。
- **限制後**：照名次往下選 5 檔，限制後的名單在前 19 個名單日選過的就跳過；整池都選過才照名次補回。每段從空的開始。「手上有」照名單算，不看有沒有成交。
- **買之前已下市的**：兩份名單都由同一天的下一名遞補（引擎原本的做法）；算「手上有」時仍照晚上寫下的那 5 檔。
- **每段只讀自己的日線**：探索段 2014-12-05～2019-12-31，已用段 2024-09-30～2026-11-13，名單讀 `evidence/1842` 存下的。沒有換段、換池、換 K 或換份數的選項。
- **每日報酬差**＝限制後 − 現行，每日配對、扣成本。判定看 20 日與 60 日區塊的 95% 區間（#1997 寫死的）；[#1905](#名次拆解) 在 K＝20 自己用的 40 日區塊只列出。
- **先對帳再看報酬**：限制後的名單和先算風險時的規則一致、現行和 `evidence/1697` 相同、已用段的窗和 `evidence/1993` 相同，兩段都過才算限制後的報酬；不符以 exit 3 停下。`--check` 對完就停，不寫報酬。
- 引擎、成交、成本與區間全部 import。輸出不含時間（耗時在 `timings.json`），重跑逐位元相同。

#### 手上最多 1 份的結論

**落在第 1 列「不做」：探索段的每日報酬差，兩種區塊的 95% 區間都整段小於 0。** 波段區照舊，不提案。這個限制讓回撤淺了一點、波動小了一截，但報酬也變差：

- **探索段**：每日平均少 0.034 個百分點，超過界線 0.017；整段報酬從 44.34% 變成 −1.98%，對同池從 +40.79 變成 −5.53 點。區間的上緣離 0 很近（約 −0.001），只能說這一段分得出是負的，差多少並不準。
- **已用段**：方向相同（每日 −0.024），但 95% 區間含 0（20 日區塊 −0.087～+0.038、60 日區塊 −0.104～+0.055），單獨看分不出來。
- 兩段的四點都一樣：前三點成立，第四點（報酬）不成立。所以就算不看區間，也到不了提案那一列。
- 換掉的那些買進，每筆平均比遞補進來的高：探索段 1.34% 對 0.04%，已用段 3.01% 對 1.37%。這是事後拆開看的，沒有算區間，不能當成「重複入選要加碼」的證據。

| 要成立的點 | 探索段 | 已用段 |
| --- | --- | --- |
| 限制後的最大回撤不比現行深 | 成立：−34.38% → −31.55%，淺 2.84 點 | 成立：−42.96% → −40.13%，淺 2.83 點 |
| 限制後比同池深不到 5 點 | 成立：同池 −31.12%，深 0.43 點 | 成立：同池 −36.50%，深 3.63 點 |
| 每日報酬的標準差低 5% 以上 | 成立：1.381% → 1.173%，低 15.02% | 成立：2.134% → 1.841%，低 13.71% |
| 每日報酬差的平均 ≥ −0.017 個百分點 | **不成立**：−0.034 | **不成立**：−0.024 |

**每日報酬差**（限制後 − 現行，百分點）：

| 段 | 天數 | 平均 | 95% 區間（20 日區塊） | 95% 區間（60 日區塊） | 40 日區塊（只列出） |
| --- | --- | --- | --- | --- | --- |
| 探索段 | 1,242 | −0.034 | −0.067～−0.001 | −0.066～−0.002 | −0.067～−0.001 |
| 已用段 | 513 | −0.024 | −0.087～+0.038 | −0.104～+0.055 | −0.094～+0.045 |

**兩份名單**：

| 段 | 名單 | 整段報酬 | 對同池（t） | 對加權指數（t） | 每筆淨期望 | 勝率 | 尾損 p05 | 每筆淨期望（第一筆） | 勝率（第一筆） | 買進／應買 | 鎖漲停 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 探索段 | 現行 | 44.34% | +40.79（2.05） | +14.03（0.46） | 0.90% | 45.4% | −21.24% | 0.32% | 45.2% | 6029／6119 | 82 |
| 探索段 | 限制後 | −1.98% | −5.53（−0.52） | −32.29（−0.82） | 0.17% | 44.8% | −18.86% | 0.19% | 44.8% | 6053／6117 | 56 |
| 已用段 | 現行 | 57.33% | +23.30（1.36） | −39.19（−0.49） | 2.65% | 45.5% | −27.17% | 1.72% | 43.5% | 2404／2470 | 64 |
| 已用段 | 限制後 | 43.07% | +9.04（0.93） | −53.45（−1.02） | 1.81% | 43.9% | −25.01% | 1.81% | 43.9% | 2420／2470 | 49 |

已用段限制後買進 2420 筆，有 1 筆到期末還沒賣掉，每筆淨期望、勝率與尾損用賣掉的 2419 筆算。其他沒買到的：停牌或沒有日線，探索段現行 4、限制後 6，已用段 2、1；買前已下市，探索段 4、2，已用段都是 0。沒成交、名單上仍算手上有的，限制後 64 筆與 50 筆。限制後在探索段仍有 2 筆買進時還抱著同一檔，是前一份順延賣出。整池都選過才補回的日子，兩段都是 0。

**換掉與遞補進來的**（每筆扣成本，只列出）：

| 段 | 哪一邊 | 買進／名額 | 每筆平均 | 勝率 |
| --- | --- | --- | --- | --- |
| 探索段 | 換掉的 | 3395／3443 | 1.34% | 45.8% |
| 探索段 | 遞補進來的 | 3419／3443 | 0.04% | 44.7% |
| 已用段 | 換掉的 | 1227／1264 | 3.01% | 46.7% |
| 已用段 | 遞補進來的 | 1243／1264 | 1.37% | 43.6% |

**已用段的 8 個 60 日窗**（只列出，1 是最近的；名單沿用整段的，不在每窗重新從空的開始）：

| 窗 | 名單日 | 整段報酬：現行 | 限制後 | 最大回撤：現行 | 限制後 | 同池 | 每筆淨期望：現行 | 限制後 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 2026-07-20～2026-10-14 | 4.06% | 7.44% | −14.93% | −11.04% | −12.09% | 1.81% | 2.66% |
| 2 | 2026-04-22～2026-07-17 | 1.02% | 0.23% | −25.66% | −22.84% | −25.03% | 1.09% | 1.06% |
| 3 | 2026-01-14～2026-04-21 | 50.69% | 35.24% | −10.24% | −9.98% | −9.75% | 15.55% | 11.00% |
| 4 | 2025-10-17～2026-01-13 | 19.25% | 14.24% | −7.87% | −7.41% | −7.04% | 6.42% | 4.83% |
| 5 | 2025-07-22～2025-10-16 | 18.15% | 12.71% | −8.72% | −7.01% | −7.28% | 5.72% | 4.13% |
| 6 | 2025-04-25～2025-07-21 | 6.34% | 3.95% | −5.44% | −3.67% | −3.54% | 2.07% | 1.27% |
| 7 | 2025-01-17～2025-04-24 | −15.00% | −12.10% | −32.85% | −29.86% | −29.95% | −4.91% | −3.82% |
| 8 | 2024-10-23～2025-01-16 | −12.72% | −14.57% | −18.51% | −17.83% | −13.83% | −4.60% | −5.21% |

2026-12-31 在研究 DB（日線到 2026-11-13）實跑兩次，輸出（`timings.json` 除外）逐檔相同；`tool_commit` `9845f7ee`，`definitions_sha256` `50c7b5d7`。輸出與 `SHA256SUMS` 在 `stock-lab-data/evidence/1997/`，不進 Git；耗時見[研究工具的耗時](../ops/RESEARCH_DB.md#研究工具的耗時與記憶體)。

### 限制

- 重建池的限制全部沿用[輸出與指標](#輸出與指標)的「限制」：
  - 只有層級 5 的市場訊號，沒有題材、新聞、AI、規則名單這些來源；
  - 法人是 23:00 重抓之後的值；
  - 月營收用法定期限。
- 名單只讀到 T，資料尾端多加日子不會改變以前的名單（測試鎖住）。只有特徵讀的還原價在副本最後一天的基準上；比率與均線的比較不受影響。
- CC3 與候選池前 5 名重疊多，趨勢區去重後常不足 5 檔，有時是空的，照實寫。保留段 25 天都不足 5 檔，其中 2 天是空的。期 4「併區或不做」看的就是這件事，結果是併進波段區（[歷史回測](#歷史回測)）。
- 三區都沒有通過 #1695 的決策條件第 1 點，所以期 4 只能提「併區、留在研究預覽或不做」（決定 7893786699 第 4 點）；去留已決定，見[向前紀錄](#向前紀錄)。
