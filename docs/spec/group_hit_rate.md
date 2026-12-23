<!-- owns: 熱門族群命中率（看哪些排名、哪些算當天存下的、命中、對照組、樣本不足）、漏選追蹤的連續天數與占比 -->
# 熱門族群命中率與漏選追蹤（#1833）

回答兩件事：前幾天說「熱門」的族群後來有沒有比較強，以及同期的強勢股為什麼沒選到（[#1833](https://github.com/YiCheng0608/stock-lab/issues/1833)）。口徑在算任何報酬之前寫定（[提問 8003038196](https://github.com/YiCheng0608/stock-lab/issues/1833#issuecomment-8003038196)、[決定 8003165996](https://github.com/YiCheng0608/stock-lab/issues/1833#issuecomment-8003165996)）。只讀、只列不判：不是策略通過的證據，不改族群的算法、候選池或名單。

## 跑法

```bash
python tools/research/group_hit_rate.py --db <copy_db.py 的副本> --out <目錄> [--end <最後一個名單日>] [--min-free-gb <GiB>]
```

- 拒絕的情況同[績效面板](perf_panel.md#跑法)。`--end` 只截名單日，報酬照常讀到副本最後一天。
- [每月檢討](evidence.md#每月檢討)每月跑一次，子入口是 `group_hit_rate`。
- 輸出：
  - `summary.md`：第一行寫能不能下結論，接著是獨立樣本滿 10 的大約日期。
  - `tables.json`、`group_days.csv`（每榜每個 K 每個名單日一列）、`misses.csv`（逐筆，多一欄 `streak`）、`miss_days.csv`（逐日各原因的筆數與占比）。

## 看哪些排名

| 榜 | 排名 | 簡單排名用的欄 |
| --- | --- | --- |
| 產業榜 | [`hot_group_v1`](hot_group.md) 的 `official_industry` | `relative_return_20d`；讀當晚快照的日子用 `rs_20d` |
| 題材榜 | [`theme_heat_v1`](theme_heat.md) | `components_json.excess_20d.raw` |

兩榜各自排名、不合併，都取前 5 名（同選股工作台與早報的「熱門族群」），同名次依族群 id。`hot_group_v1` 的 `theme`、`etf`、`daily_hot_group` 不看。

## 哪些算當天存下的

截止時間是名單日 D 的下一個交易日 09:00（台北），也就是買進之前。只算證明得出在這之前就存在的排名。

**先看當晚的存檔**：`group_rank_snapshots`（[#1848](https://github.com/YiCheng0608/stock-lab/issues/1848)，[當晚名次的存檔](../ops/SCHEDULING.md#當晚名次的存檔)）有那一天那一榜的列就用它，因為截止後改不了，不用再找證據；來源記成 `group_rank_snapshots/<basis>`。沒有列的日子才照下面判斷，規則和回填 `rank-snapshot --backfill` 的相同（測試鎖住兩邊一致）。

`group_daily_scores` 重算時會原地覆寫，列上沒有時間。例如 2026-09-08～12-08 的列都在 12-09 00:46 前重算過（[#1357](https://github.com/YiCheng0608/stock-lab/issues/1357#issuecomment-7524003934)），所以不能直接讀。

- **題材榜**：`theme_heat_runs.computed_at` 早於截止時間，否則是「事後重算」。
- **產業榜**，依序：
  1. 列裡的 `catalyst_inputs.events_through_id`（計算當下事件表的最大 id）小於日期（`event_date`）在 D 之後的第一筆事件的 id，而且那天 daily 的 analyze 在截止時間前成功、之後沒有再跑（失敗或中途被殺的也算再跑，因為名次先寫完才產生訊號）。
     用事件日期、不用 `collected_at`：collect 不收日期晚於目標日的事件，所以日期在 D 之後的都是 D 當晚之後才收進的；`collected_at` 在重讀舊事件時會改寫（TPEx 暫停交易歷史每天整份重讀）。
  2. 否則用 `workbench_flows` 裡 `computed_at` 早於截止時間的最後一份快照。
  3. 否則不算：事件 id 或之後的 analyze 顯示是後來算的，是「事後重算」；沒有證據的是「無法判定」。兩者只計天數。
- 兩個來源都有的日子比對名次，不同就列出。
- 封存表 `group_daily_score_archive` 不用：那些列也重算過，列上沒有證據。

## 命中

- **窗**：D＋1 開盤到第 K 根收盤，K＝5、10、20，還原價、不扣成本（`perf_panel.window_returns`）。第 K 根在副本裡才算成熟。
- **成員**：存檔有當晚的成員清單就用它；沒有的日子（存檔之前的、回填的）用 D 當天有效的 `group_memberships`（`role = member`，`stock`／`ipo`）。族群報酬是有報酬成員的等權平均，至少 3 檔才算。
- **命中**：族群報酬大於同榜所有算得出報酬的族群的中位數，等於不算。每天的命中率是前 5 名裡命中的比例，每個名單日權重相同。
- 前 5 名裡不足 3 檔有報酬的族群不遞補，從分母拿掉並計數；5 個都不足的名單日整天不算，另外計數。
- **另列**：前 5 名平均報酬減中位數；減加權指數（D＋1 開盤到第 K 根收盤；沒有開盤價，或開盤價是用收盤填的 `twse_index` 列，就留空並計數）；贏加權指數的比例。加權指數不含股利，族群報酬用還原價，所以這兩欄對族群略有利。

## 對照組

- **隨機**：從同榜隨機抽相同數量的期望命中率，等於高於中位數的族群所占比例。用公式算，不抽樣。族群數是奇數時低於 50%。
- **只看 20 日漲幅**：同一份存檔、同一批有名次的族群，改依 20 日超額取前 5。超額減的是同一個指數報酬，所以順序和 20 日漲幅相同。它本來就是熱度的一部分，所以另列兩種前 5 名的平均重疊數。
- 只列差幾個百分點，不算 t 或 p。

## 樣本不足

獨立樣本＝成熟名單日 ÷ K，取整數。不到 10 一律標「樣本不足」，不下結論。滿 60、120 個成熟名單日時在表裡標出來。

## 漏選

- 名單是真實推送，短線 K＝1、3、5，持有 K＝5、10、20。同窗報酬前 10 名、原因代碼與順序照[績效面板第 8 點](perf_panel.md#指標)，直接呼叫 `perf_panel.column`。
- **占比**：全期、每月、每個名單日各一份。
- **連續漏選**：同一份名單、同一個 K，同一檔連續幾個成熟名單日都進前 10 名又沒買到。買到或掉出前 10 名就歸零；沒有決策的日子也算漏選。只往回數。相鄰名單日的窗大多重疊，所以天數會偏高。

## 限制

- **沒有存檔的日子，開盤後、第一批日期在 D 之後的事件收進來之前，重算分不出來**。那段時間有 `backtest`、`industry_repair`、`instrument_repair`、`corporate_action_sync`、`corporate_action_reprice` 或 `capital_reduction_factors` 的 run 在跑時（跨過開盤的、沒有結束時間的、原地重跑的都算），列出日期與種類，仍計入。這只是旁證：`corporate-actions rebuild` 與單獨跑的 `worker.cli analyze` 自己不留 run，沒列出不代表沒重算。
- **沒有存檔的日子，當晚的證據會被蓋掉**：`workbench_flows` 不受族群重算影響，但 `workbench-flow --since`（重算上游後的[標準步驟](../ops/SCHEDULING.md#選股工作台族群資金流)）會換掉同版本的列，`theme-heat --since` 也會換掉題材的列。換掉之後那天就不再算「當天存下的」，樣本會變少。
- 沒有成員清單的日子：`group_memberships` 沒有寫入時間，事後補上、生效日填在過去的成員看不出來。題材表就是這樣：成員的生效日都是題材表寫的日期（多為 2026-01-01），日後加進既有題材的成員會被當成一直都在。用 `backend/data/themes/themes_v1.json` 的 git 歷史可以查。成員數和存下的列不同的日子會列出。
- 漏選不看買不買得到：原因取第一個符合的，不在名單裡的股票就算買進那根一字鎖漲停，也不會記成 `limit_up_at_buy`。所以漏選筆數不等於本來賺得到的機會。
- 名單日之後才下市的股票沒有第 K 根收盤，不進族群平均。
