<!-- owns: 績效面板指標口徑（成熟日、樣本、勝率、淨期望、超額、尾損、組合回撤、族群覆蓋、漏選原因） -->
# 績效面板（#1609）

把真實推送、歷史模擬、新模型重跑三種來源的成績放在同一張表上比，各自分欄、不混成一個平均（[#1609](https://github.com/YiCheng0608/stock-lab/issues/1609)，母單 [#1602](https://github.com/YiCheng0608/stock-lab/issues/1602) 第二批 G）。形式是研究報表，不是頁面（[決定 7886326985](https://github.com/YiCheng0608/stock-lab/issues/1609#issuecomment-7886326985) Q1，依據 #1 [決定 7885324625](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7885324625)；第 1、8 點照[更正 7887136927](https://github.com/YiCheng0608/stock-lab/issues/1609#issuecomment-7887136927)）；第一版[選股工作台](workbench.md)不放它（#1 [決定 7894744626](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7894744626)），要有畫面另開單。只讀、只列不判，不改產品、名單或 08:45 通知。

本文是指標口徑的唯一來源：[#1695](https://github.com/YiCheng0608/stock-lab/issues/1695) 期 1 的持有期網格和之後的比較都照這裡；三種來源的定義在 [backtest_data 三種來源](backtest_data.md#三種來源)，本文不重寫。

## 跑法

```bash
python tools/research/perf_panel.py --db <copy_db.py 的副本> --out <目錄> [--baseline <#1604 的 tables.json>] [--min-free-gb <GiB>]
```

- 只讀（`mode=ro`＋`query_only`）；拒絕的情況照 [同池比較](evidence.md#同池比較原-ai純量化量化加-ai-複核1608) 的 `same_pool_compare.refusals`：正式 DB 與資料目錄底下的檔、WAL 模式的檔、台北 21:15～23:30、沒有 `ai_list_readings`／`ai_list_picks`／`candidate_pool_runs` 的 DB（例如研究 DB）、可用記憶體不足（預設同 `backtest_baseline`）。`--baseline` 給了卻不是檔案、不是 JSON 或沒有 `segments` 也在開算前拒絕。
- 一次一個 `research-*` 容器，`--memory 4g`；命令列沒有起日、K 或門檻的旗標，口徑都在程式常數（`perf_panel.DEFINITIONS`）。
- 輸出：
  - `summary.md`、`tables.json`：副本的最新交易日與 alembic、成本（`round_trip_bps`）、口徑、命令、耗時與峰值記憶體。
  - `trades.csv`：每組每個 K 的每筆交易（買賣日、扣成本報酬、`duplicate_hold`）。
  - `misses.csv`：每組每個 K、每個成熟名單日的漏選股（窗內名次、報酬、原因）。

## 欄與名單日

| 欄 | `source_kind` | 每天選什麼 |
| --- | --- | --- |
| 真實推送 | `live_push` | champion 排程那次、08:45 前完成、有快照的判讀（`backtest_baseline.live_push_days`），名次 1～5 |
| 歷史模擬 | `historical_sim` | 存下的晚上那輪池的層級 5，照池的名次取前 5（`same_pool_compare.quant_names`，同 #1608 的純量化組） |
| 新模型重跑 | `model_rerun` | 不跑：模型可能已經知道之後的走勢（#1608 Q3、#1695 修正第 5 點），欄位保留、一律寫「不跑」 |
| 量化加 AI 複核 | `live_push` | `role = quant_review`（[#1686](https://github.com/YiCheng0608/stock-lab/issues/1686)），條件同 #1608；只存檔、沒有推送，另一欄、不算真實推送 |

- 名單日照 `same_pool_compare.list_days`：從第一個存下的池起（不早於保留段 2026-11-14）到副本最後一個交易日的前一天，每個交易日一列；副本最後一個交易日當天的名單日不列入；沒有池或沒有判讀的那天那組沒有決策，依原因計數（`decisions`，`summary.md` 也列），不拿別天、別組或重跑頂替。
- **歷史模擬的長期結果**：帶 `--baseline` 時，把 [#1604 純量化基線](backtest_data.md#純量化基線)（研究 DB）`tables.json` 裡兩個池、每個 K 的前 5 名（`top5`）在探索段與已用段的結果照抄成另一張表，記檔案的 sha256，不重算。它的每筆統計含重複持有（#1604 的口徑），和下面第 4 點不同，表頭寫明。

### 真實推送欄的推送狀態

照 [#1671](https://github.com/YiCheng0608/stock-lab/issues/1671) 逐筆追蹤的推送狀態（`app.ai_list_trace.push_of`）分子計數，不另訂一套：

- **實際推送**：`notify_sends` 有當天（判讀的 `session_date`）、同份別、顯示這份判讀的 `sent` 列。後來的日子以「舊單」送出的不算。
- **無發送紀錄**：`notify_sends` 還沒有任何列，或名單在發送紀錄開始以前、又沒有送出失敗的列。不推測當時有沒有送。
- **未推送**：其餘（送出失敗，或紀錄開始後沒有這份的發送列）。
- 副本沒有 `notify_sends` 表（alembic `0080_notify_sends` 以前）時，每份都是「無發送紀錄」（無資料，不報錯）。
- **補跑**（`done_after_push`，08:45 之後或手動才完成）：不是當天的決策，只計天數（`rerun_not_traded`），不進任何統計。

三個子計數都是 `live_push` 的列，統計照整欄算，不依推送狀態拆開。子計數加起來等於真實推送有決策的名單日；`push_of` 回了這三種以外的狀態（例如 `rerun`，代表兩條 08:45 的規則對不上）也照原名列出、不丟掉。

## 引擎與 K

同 [#1604](backtest_data.md#進出場成本與下市)／[#1608](evidence.md#同池比較原-ai純量化量化加-ai-複核1608)，不另寫：`portfolio_research.simulate`，T+1 開盤買、第 K 根收盤賣，K 份子帳戶，每檔是子帳戶現金的 1／5；漲跌停、停牌順延、下市與轉板照 `exit_quote`、`tradable_picks`；還原價。成本照引擎常數 `SLIPPAGE`、`FEE`、`TAX`，來回 68.5 bps（手續費與稅 58.5、兩邊滑價各 5）。短線 K＝1、3、5（主看 5），持有 K＝5、10、20（主看 20）。

每一欄各自配一條同池：`same_pool_compare.curves(…, groups=(該組,), only_when=(該組,))`，只在那組有決策的名單日進場，同池全部（基準，等權）也只在那些日子進場；沒有決策的日子兩邊都留現金。曲線從**這組第一個有決策的名單日**起算（例如複核從 #1686 上線那天起），之前的日子不算它的現金；之後沒有決策的日子照 #1608「照實際」留現金，漏選原因記 `no_decision`。

## 指標

1. **成熟日**：名單日 T 的第 K 個交易日（D＝T+1 是第 1 根）。成熟日在副本裡（含剛好是副本最後一天）的名單日才算「成熟」；其餘是**未成熟**，只計名單日數、檔數與「最早還差 N 個交易日」（`sessions_to_mature`；副本之後的交易日日期還不知道，不寫日期），不進以下任何統計，曲線也只到最後一個成熟名單日的第 K 根。另列第一個與最後一個成熟日。
2. **樣本量**：有決策的名單日、成熟名單日、成熟檔數、**獨立樣本**＝成熟名單日 ÷ K（取整數，不重疊的持有期數），並列；另列買進筆數與重複持有筆數。
3. **勝率／淨期望／尾損**：每筆扣全部成本（`backtest_baseline.trade_block`）。勝率＝報酬 > 0 的比例；淨期望＝平均；尾損＝5% 分位，另列最差 5% 的平均與最差一筆（`summary.md` 三個都列）。期末還沒賣的不算。
4. **重疊部位不重複計**：同一組裡，同一檔在別的子帳戶還持有中又被買進（判定同 `same_pool_compare.duplicate_holds`：前一筆在這根之後才賣，或在這根收盤才賣），只算第一筆；後面的照買、組合報酬照實際，但不進第 3 點的每筆統計（`perf_panel.duplicate_flags`、`first_only`）。前一筆已經賣掉後再被選的是新樣本。
5. **超額**：組合每日報酬對加權指數（價格指數、不含股利、不扣成本）與對同池全部，列窗內複利超額、每日差的日均與 t（`backtest_baseline.excess_block`）。用組合的每日報酬，所以重疊的部位不當成獨立樣本。
6. **組合回撤**：組合淨值的最大回撤（`portfolio_research.max_drawdown`），另列組合報酬。同池全部的報酬、回撤與對加權指數另列在 `tables.json` 的 `pool`。
7. **族群覆蓋率**（只列不判）：每個成熟名單日，官方產業（`theme_groups.group_type = official_industry`，成員照名單日有效的 `group_memberships`）裡，成員從 D 開盤到第 K 根收盤（還原價、不扣成本，兩根都要可交易）等權報酬最高的前 3 個（至少 3 個成員有報酬才排），名單（名次 1～5）落在幾個裡。列各日比例的平均（`mean_share`）與至少落在一個的天數比例（`any_share`）。題材表在 2026-10-17 以前是回溯（[INDUSTRY_CLASSIFICATION](../INDUSTRY_CLASSIFICATION.md)），不用。
8. **漏選原因**（只列不判）：每個成熟名單日，同窗報酬前 10 名（同第 7 點的報酬，母體是 D 那天有交易的股票）裡這組沒買到的，依序取第一個符合的原因：

   | 代碼 | 原因 |
   | --- | --- |
   | `no_decision` | 那天這組沒有決策 |
   | `limit_up_at_buy` | 在名單裡，買進那根一字鎖漲停 |
   | `not_tradable` | 在名單裡，買進那根卻不能買（停牌、沒有日線）。正常為 0：前 10 名只排 D 那根可交易的股票，名單裡可交易又沒鎖漲停的，引擎一定買；非 0 代表資料或引擎不一致，要查 |
   | `not_liquid` | 不在池的流動母體（`backtest_baseline.liquid_of` 在 T：候選池 20 日均量 ≥ 1,000 張；短線池再加 ≥ 5,000 張，同 `rebuild_day`） |
   | `not_in_pool` | 流動，但不在同池全部裡 |
   | `cut_by_rank` | 在池裡、沒進名單（層級不是 5、名次 5 以外，或 AI 沒選） |

   在名單裡卻沒買到的，原因是買進那根，不是池或母體，所以排在前面（更正 7887136927）。列各原因的筆數與占比；逐筆寫進 `misses.csv`。流動母體用 T 那天有交易的股票，不看現在的狀態（同 `liquid_of`）。
9. **三種來源分欄**：每欄只用自己的決策；複核的名單不會出現在真實推送欄，真實推送的補跑也不會。
10. **`ai_list_scores` 對照**（只列）：真實推送欄主看 K 另列 AI 名單對答案存下的 `open_hold`（短線 `ai_short_score_v1` 的 `t5`、持有 `ai_list_score_v1` 的 `t20`，名次 1～5、成熟名單日、`status = comparable`）的筆數、平均與勝率。它的成本口徑不同（買賣價各 5 bps 滑價，再扣 30 bps 來回成本，共 40 bps），只當對照，不拿來算淨期望。

## 限制

- 真實推送與複核只有上線後的紀錄（持有 2026-11-27 起、短線 2026-12-04 起、複核 #1686 上線起），樣本很少；面板只列，判定照 [#1608 同池比較](evidence.md#同池比較原-ai純量化量化加-ai-複核1608)的門檻與時點，本文不另訂門檻。
- 發送紀錄 `notify_sends` 從 #1603 部署後才有，之前的名單一律「無發送紀錄」。
- 族群覆蓋與漏選的窗內報酬不扣成本，只用來排名；名單日之後才下市的股票沒有第 K 根就不進排名。
