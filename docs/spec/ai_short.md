<!-- owns: ai_short_v1、ai_short_v2、ai_short_v3、ai_short_v4 的短線差異、AI 短線名單的輸入、同題材的記錄、horizon_end -->
# AI 短線名單（ai_short_v1）

AI 短線名單：每個交易日 D 08:21（台北），從[短線池](short_pool.md)挑最多 5 檔、排名次，每檔給判讀方式、理由、進場區、停損、目標與有效期，程式核對後存檔，存了不改。看 1～5 個交易日（D 是第 1 天），第 5 個交易日收盤到期。名單與價位是 **AI 推論，未經驗證**，不是下單指示；「到期」是對答案的時間出場，不是出場指示。

依據：#1 [決定 7384729572](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7384729572) 第 2 點（短線看題材熱度上升、美股與隔夜新聞、技術面轉強、籌碼）；母單 [#1223](https://github.com/YiCheng0608/stock-lab/issues/1223) [決定 7386772231](https://github.com/YiCheng0608/stock-lab/issues/1223#issuecomment-7386772231) 的 Q2、Q3、Q4 附帶的「同題材只記錄」、Q5、Q6、Q7、Q8 A，評估 [1/3](https://github.com/YiCheng0608/stock-lab/issues/1223#issuecomment-7386524606)、[2/3](https://github.com/YiCheng0608/stock-lab/issues/1223#issuecomment-7386527777)；產出與存檔是 [#1231](https://github.com/YiCheng0608/stock-lab/issues/1231)。頁面與 Telegram 的顯示是 [#1232](https://github.com/YiCheng0608/stock-lab/issues/1232)（今日名單頁的「短線」分頁、08:45 的第一則，見 [ai_list 顯示](ai_list.md#顯示)；到期日讀 `checks_json.horizon_end`）。對答案是自己的口徑 `ai_short_score_v1`（[#1233](https://github.com/YiCheng0608/stock-lab/issues/1233)，見[對答案](#對答案)）；持有版的 `ai_list_score_v1` 不對它打分（只讀 `list_kind=hold`）。

本文只寫和[持有版 AI 名單](ai_list.md)不同的地方；呼叫層、重試、整份與每檔的核對、紀錄表、重跑與存法都照 ai_list.md。

**挑戰者** `ai_short_v2`（`role=challenger`，[#1619](https://github.com/YiCheng0608/stock-lab/issues/1619)）：`ai_short_v1` 的輸入加上估值、借券賣出與當沖，同一次 ai-short run 裡接在 `ai_short_v1` 之後跑，核對、到期與同題材記錄同 `ai_short_v1`，不顯示、不送通知；何時跑、取哪一天的資料、`input_gaps` 與不影響現行版本的規則都和持有版的挑戰者同一套，見 [ai_list 挑戰者](ai_list.md#挑戰者ai_hold_v2ai_short_v2)。提示詞 `backend/worker/prompts/ai_short_v2.md`，設定在 `ai_list_reading.PROFILES["ai_short_v2"]`，`ai_short_reading.CHALLENGER_VERSIONS`。

**第二個挑戰者** `ai_short_v3`（`role=challenger`，[#1741](https://github.com/YiCheng0608/stock-lab/issues/1741)）：`ai_short_v2` 的輸入再加季報的單季 ROE 與年初至今現金流量，接在 `ai_short_v2` 之後跑，其餘同 `ai_short_v2`；輸入與規則見 [ai_list 第二個挑戰者](ai_list.md#第二個挑戰者ai_hold_v3ai_short_v3)。短線的 `input_gaps` 本來沒有季報與 ROE 兩條，缺的照樣列。月報的[兩份重疊](#月報)裡，挑戰者只和同版本的比：`ai_short_v2` 對 `ai_hold_v2`、`ai_short_v3` 對 `ai_hold_v3`、`ai_short_v4` 對 `ai_hold_v4`。

**第三個挑戰者** `ai_short_v4`（`role=challenger`，[#1792](https://github.com/YiCheng0608/stock-lab/issues/1792)）：`ai_short_v3` 的輸入再加 ADR 漲跌，在量化加 AI 複核之後跑，其餘同 `ai_short_v3`；短線池裡沒有 ADR 或沒有可用資料時不呼叫。輸入與規則見 [ai_list 第三個挑戰者](ai_list.md#第三個挑戰者ai_hold_v4ai_short_v4)。

程式：job `backend/worker/ai_short.py`、輸入 `backend/worker/ai_short_input.py`、同題材與到期的記錄 `backend/worker/ai_short_reading.py`、提示詞 `backend/worker/prompts/ai_short_v1.md`；版本的 schema、代碼表與核對設定在 `ai_list_reading.PROFILES["ai_short_v1"]`。排程與日誌見 [SCHEDULING](../ops/SCHEDULING.md#scheduler-容器的排程serve) 的 ai-short 一節，看門狗見 [WATCHDOG](../ops/WATCHDOG.md)。

## 輸入

- **市場**：截止 D 08:15 的隔夜新聞與 `market_news`、`overnight_news_stats`、加權指數、美股四檔、台指期一般時段與夜盤，用 `premarket_input` 的同一組函式，和 `premarket_v1`、持有版是同一份（[輸入快照](premarket_ai.md#輸入快照)）。
- **股票**：名單日 T 的短線池（`short_pool_v1`）晚上那輪選入的股票；早上那輪在組輸入時已寫好（`computed_at` 不晚於組輸入的時點）就接在後面（`pool.phase=morning`），否則只有晚上那輪（`evening`）。只讀 `SHORT_POOL_VERSIONS`，同一天候選池的 run 不讀（[共用表的讀取規則](short_pool.md#存放與讀取)）。T 沒有短線池晚上那輪時沒有替代池：`pool.phase=none`、`candidates` 空，job 記 `failed reason=no_short_pool`、不呼叫。
- **每檔**：

| 欄位 | 內容 |
| --- | --- |
| `pool_sources` | 進短線池的來源（`hot_theme`、`theme_rising`、`volume_up`、`breakout20`、`chips_top20`、`morning_news`）與值 |
| `on_today_list` | T 的背景規則名單有沒有它；不給規則價位 |
| `price` | 同 premarket_v1：T 的日 K、`change_pct_1d`、`ret_5d`、`ret_20d`、成交張數、量比 `volume_ratio_20d`、`high_240_gap`；報酬與 240 根高點用 T 基準的還原價（`basis=list_date_raw`，除權息與減資，[#1347](https://github.com/YiCheng0608/stock-lab/issues/1347) 起；面額變更 [#1357](https://github.com/YiCheng0608/stock-lab/issues/1357) 起；之前是 `raw`，見 [premarket_v1 的每檔](premarket_ai.md#輸入快照)） |
| `chips` | 同 premarket_v1 的 5 日法人淨買（張）與 `margin_change_5d`，另加 T 以前最新一列的 `margin_balance`、`short_balance`（融券餘額，#1223 Q6 A）與 `balance_as_of`；單位照 `chip_snapshots` 存的值。沒有籌碼列是 `missing` |
| `groups`、`news` | 產業與題材、個股的隔夜新聞（最多 5 則），同 premarket_v1 |
| `theme_heat` | 所屬題材在 T 的 `theme_heat_v1` 有名次的，每個 `{group_id, rank, heat, prior_rank, rank_gain}`：`prior_rank` 是 T 往前 5 個 TAIEX 交易日那天的名次（同短線池 `theme_rising` 的回看），`rank_gain` 是前進幾名，那天沒有名次時兩者都是 null；依名次排，沒有是空陣列 |
| `level_facts` | `ai_list_facts_v1`（同 `ai_list_v1`）：均線、20／60 日高低點、ATR14、60 日量價密集區、D 的漲跌停與升降單位，見 [價位事實](ai_list.md#輸入) |

快照最上層另有：

- `horizon`：`{sessions: 5, end}`，`end` 是 D 起第 5 個交易日（D 算第 1 個，依存的交易日曆往後數，沒標休市的平日算交易日，同 `valid_until`）。
- `heat_lists`：T 與 5 個交易日前的熱度 run 有沒有（`available`、`no_heat_run`，TAIEX 日線不到 6 天時 `history_short`）。
- `input_gaps`：個股 ADR、借券、當沖（未收集，#1223 Q5 A、Q6 A）一定有（`ai_short_v1` 照舊；借券、當沖由挑戰者讀）；T 沒有熱度 run 時加 `theme_heat`，有但 5 個交易日前沒有時加 `theme_heat_prior`。
- 不給上一份名單，每天獨立判讀；不給持有版的月營收、EPS、名次與 20 日法人。

## 輸出與核對

提示詞 `ai_short_v1`，schema `ai_list_reading.SHORT_OUTPUT_SCHEMA`：和 `ai_list_v1` 的 schema 只差 `picks` 最多 5 檔（`setup` 6 種、`basis` 5 種，代碼表同 `ai_list_v1`）。提示詞的 SHA-256 釘在 `ai_list_reading.PROMPTS`，schema 的釘在 `test_ai_short.py`：改了任一個要換版本。

- **整份**：同 [ai_list 的核對](ai_list.md#核對)。超過 5 檔由 schema 擋（重試 1 次）；不在短線池的代號（候選池有、短線池沒有，或短線池沒選入的）是 `not_in_pool`；空名單要有 `empty_reason`。
- **每檔的價位**：照 `ai_list_v1` 的核對，全部不改（#1223 Q7 A）：引用的價格欄位是 `ai_list_facts_v1` 的（沒有 240 日高低點），ATR 倍數到 ±3，進場、停損與目標都要在 D 的漲跌停之內，順序、RR ≥ 1.0。
- **同題材只記錄**（#1223 決定 7386772231 Q4 附帶 A）：`done` 的名單裡，同一個題材（`groups` 的 `type=theme`，產業不算）超過 2 檔時，記在 `checks_json.theme_over_limit`：每個題材一筆 `{group_id, name, count, symbols}`，檔數多的在前；沒有是空陣列。不判不過，照樣 `done`。短線上線滿 20 個交易日後由月報列出超過的天數（[對答案的月報](#月報)），再決定要不要擋。

## 紀錄

和持有版同一組表：`ai_list_readings`、`ai_list_picks`，`list_kind=short`（版本 `ai_short_v1` 定，[紀錄](ai_list.md#紀錄)）。不同的地方：

- **到期** `horizon_end`：存在判讀那列的 `checks_json.horizon_end`（`YYYY-MM-DD`，和輸入的 `horizon.end` 相同），`failed`／`rejected` 的列也有；不加欄位、不用 migration。每檔的 `valid_sessions`／`valid_until` 照舊是進場區的有效期。
- **日誌的記憶體**：呼叫前與呼叫後各記一次容器的可用記憶體 `free_mb`（[SCHEDULING](../ops/SCHEDULING.md#scheduler-容器的排程serve) 的 ai-short 一節），給上線後的實測（#1223 Q8）。
- **ingestion run 與 raw**：`ingestion_runs.run_type=ai_short`（`metadata_json.reading` 另記 `list_kind`），每次呼叫的提示與回應存 raw `source=ai_short`。
- **重跑**：同一天 `ai_short_v1` 已有 `done` 就不呼叫（`already_done`）；持有版的 `done` 不算，每個挑戰者的 `done` 也只算它自己。
- **量化加 AI 複核**（[#1686](https://github.com/YiCheng0608/stock-lab/issues/1686)）：挑戰者之後，以 `ai_short_v1` 的提示詞、schema 與核對（最多 5 檔）讀一次，候選換成 T 存下的晚上那輪短線池（`short_pool_%`）裡入選、層級 5 的股票照池的名次取前 10 名，存成 `role=quant_review`、`list_kind=short`，`checks_json` 也有 `horizon_end`；不顯示、不推送。規則同持有版的 [量化加 AI 複核](ai_list.md#量化加-ai-複核quant_review)；短線池沒有晚上那輪時記 `failed reason=no_evening_pool`、不呼叫。
- `pool_item_id` 指向短線池的 `candidate_pool_items` 列；`rule_levels_json` 是 null。

## 對答案

口徑 `ai_short_score_v1`：#1223 [決定 7386772231](https://github.com/YiCheng0608/stock-lab/issues/1223#issuecomment-7386772231) 的 Q10 A（評估 [3/3](https://github.com/YiCheng0608/stock-lab/issues/1223#issuecomment-7386528715) 第 6 節），在看任何結果之前寫死；之後要改就是新的 `score_version`，舊列不動。常數在 `app.ai_short_score.RULES`，它與本節全文由 `test_ai_short_score` 的快照釘住。計算是 daily 的步驟 `ai_short_score`（排在 `ai_list_open_check` 之後，`backend/worker/ai_short_score.py`，[SCHEDULING](../ops/SCHEDULING.md#日誌與-run-記錄)）與 `worker.cli ai-short-score`；純計算在 `backend/app/ai_short_score.py`。交易日與休市、報酬（含滑價與成本）、除權息基準、全市場母體、今日不適用與每檔記的欄位，都照持有版的 [`ai_list_score_v1`](ai_list.md#對答案)，呼叫同一組函式、不改它；持有版仍只對 `list_kind=hold` 打分。不能回測，只從上線那天起逐日對答案。

- **對哪些判讀**：每個交易日 D、每個 `prompt_version`＋`role` 的 `done` 短線判讀（`list_kind=short`）各算一套；`failed`／`rejected` 不算分，月報列天數。
- **寫在哪**：和持有版同一張 `ai_list_scores`，`score_version=ai_short_score_v1`；寫入與重跑同[持有版](ai_list.md#寫入與重跑)。D 確認休市時只寫整體的 `no_data`（`no_session`）。
- **大盤**：不另對答案（短線判讀的大盤看法由持有版的大盤列對答案）。

### 每檔

`scope=stock`、`subject` 是代號、`pick_id` 是 `ai_list_picks.id`，`horizon` 是 `t1`、`t3`、`t5`。每檔記的欄位同持有版（沒有 `rule_levels`：短線的 `rule_levels_json` 是 null），以及：

| 結果 | 誰有 | 口徑 |
| --- | --- | --- |
| `open_hold` | 名單每檔、每個 horizon | D 開盤買、T+N 收盤賣，同 `premarket_score_v1`；`excess` 是報酬減全市場母體平均，`excess_universe` 是減 5,000 張母體平均（同一份判讀同一 horizon） |
| `ai_levels` | 價位核對過的每檔，只在 `t5` | `tracking_v2`（`track_path`＋`settle`），最多 5 根：只給 D 起 5 個交易日的日 K，在第 5 根結算。進場、停損與目標同持有版。第 5 根收盤前沒碰目標一也沒碰停損、可比的，`first_trigger=time_exit`（以第 5 根收盤價賣出，不加滑價）。核對不過的是 null，`ai_levels_reason=levels_check_failed` |
| `open_check` | 價位核對過的每檔 | 同持有版的今日不適用 |

### 整體

`scope=overall`、`subject=overall`，`horizon` 是 `t1`、`t3`、`t5`。三個基準都是 D 有日 K、沒停牌的成員 `open_hold` 等權平均，各記成員數、可比數與平均：

- **全市場母體**（`population`）：同 `premarket_score_v1`。
- **5,000 張母體**（`universe`）：短線池的母體，名單日 T 的 active `stock`／`ipo`，T 往前 20 個加權指數交易日每天都有成交量、平均 ≥ 5,000 張（`candidate_pool.liquid_ids`，缺一天不算）。T 往前不到 20 個交易日記 `no_data`（`no_universe`）。
- **短線池**（`short_pool`，規則基準）：判讀輸入的全部候選股（它讀到的短線池），以候選的交易所＋代號對到 instrument（同代號在另一個交易所的不算）。沒有候選記 `no_data`（`no_pool`）。
- `excess`：AI 名單 `open_hold` 平均減各基準平均；任一邊沒有可比的記 `null`（`empty_side`）。
- `t5` 另記 `ai_levels` 的筆數、可比數、成交數、平均、中位數與 `first_trigger` 分布（`target_1_hit`、`invalidated`、`time_exit`）。
- `counts`：每檔數、價位核對不過、今日不適用、名單日到 D 有公司行動；另記 `reading_id`、`pool_phase` 與 `end_date`。

### 月報

`worker.cli ai-list-score-report` 依份別分兩段：短線在前、持有在後，每段每個 `prompt_version`＋`role` 一節，最後列兩份重疊；持有段照[持有版的月報](ai_list.md#月報)。歸月、累積與當月同持有版。短線段：

- 判讀天數；整體 T+1、T+3、T+5 的 AI 名單平均與對三個基準的超額（每日值平均，附天數）；T+5 的每檔裡價位核對不過、今日不適用與有公司行動的筆數。
- **AI 價位**（T+5，最多 5 根）全部一列，與持有版同樣的**依判讀方式分組**：有價位數、成交數與成交率、可比數、勝率、平均、中位數、`first_trigger` 分布與 `time_exit` 比例；`open_hold` T+1、T+3、T+5 對全市場與 5,000 張母體的超額。
- **樣本不足**：門檻同持有版 `MIN_GROUP_COMPARABLE = 20`，遮蔽的欄位同持有版，另加 `time_exit` 比例與 5,000 張母體的超額。
- **同題材超過 2 檔的天數**（#1223 Q4 附帶）：短線 `done` 判讀日（champion）累積滿 20 天後，累積與當月都列 `checks_json.theme_over_limit` 不是空的天數（累積另列各題材的天數）；未滿 20 天只列天數。只記錄，要不要擋另議。
- **兩份重疊**（#1223 Q2 A）：同一天、同一角色、同一檔在兩份名單上的筆數，與兩邊的每檔數；重疊的 `open_hold` T+5 平均（同一筆買賣，兩份相同）、只在短線與只在持有的 `open_hold` T+5 平均、重疊的短線 `ai_levels`（T+5）與持有 `ai_levels`（T+20）平均。可比 < 20 只列筆數。每列依結果月歸屬，持有的 T+20 比短線的 T+5 晚出來，當月那列的持有 `ai_levels` 多半還沒有。

## 限制

- 短線池晚上那輪寫了不改，早上那輪 08:20 才算；08:21 起跑時早上那輪還沒寫好就只讀晚上那輪（`pool_phase=evening`），同持有版。
- 融資、融券餘額照 `chip_snapshots` 存的值；23:00 的法人重抓改寫 T 的籌碼時，輸入是 08:21 當下讀到的值。
- 熱度名次的歷史從 2026-11-24 才有（#1223 評估 1/3），更早的日子 `prior_rank` 是 null 並標 `input_gaps`。
- 重放過去的日子（`--date`）時的限制同 [premarket_v1 的限制](premarket_ai.md#限制)。
