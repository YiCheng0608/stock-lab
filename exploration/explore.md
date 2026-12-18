explore.json 的 sha256：`b0f4d2aec0dfedcdcc32d69caba4044772f3852f449d80819f598b1b69c07221`

# 新策略探索 第 57 輪 探索段（round57_research 第 1 版，#1592）

- 文獻讀到哪裡：Haugen & Baker (1996) 沒取得全文（OpenAlex、Semantic Scholar 標 closed，ScienceDirect 403，Wayback 沒有快照），定義照 Chen & Zimmermann 的程式（讀了全文）與 `SignalDoc.csv`；Lee & Swaminathan (2000)、McLean & Pontiff (2016) 讀了出版版全文；Jacobs & Müller 讀了 2017 年工作論文全文（Online Appendix 沒取得）；Gervais, Kaniel & Mingelgrin (2001)、Hanna & Ready (2005) 只讀摘要；Merton (1987)、Brennan, Chordia & Subrahmanyam (1998) 只核對書目；Hou, Xue & Zhang 只讀 global-q.org 的 testing portfolios 頁；台股的文獻只讀摘要（期刊兩篇、碩士論文一篇）
- 存活者偏差（BW1）：`market_bars` 與 `shares_outstanding_daily` 含之後下市、轉板的公司；上櫃轉上市的公司是兩個標的，各自的日線各算、不接起來（第 12 點）；依年的下市、轉板股缺值檔次在 `BW1/summary.md` 的「依年的下市、轉板股」
- 登記 commit `075e1639`（docs/spec/evidence.md「第五十七輪：BW1」）：https://github.com/YiCheng0608/stock-lab/issues/1586#issuecomment-7684847504
- 定義雜湊 `2e91dbce7bed3408642e3eb6a7061b97fd8dcbb745ee8edc40e2a18692305b6e`
- 比較次數：本輪 1 個、累計 100 個；另列：前瞻 H1：1 組（#691）；#673 出場規則：14 組；#682 組合層級回測：18 組；#689 評分改版：108 組；#619／#643 特徵判定：組數見各自報告
- 門檻：超額日均 > 0 且 t ≥ 2，且絕對報酬日均 > 0；段長下限 500 日；研究 DB 要有段內已下市公司。探索段 t ≥ 2，驗證段 t ≥ 3.481（Bonferroni，累計 100 個：1 − Φ(z)＝0.025 ÷ 100，寫死不重算）
- 引擎：BW1 是 X7 的事件日帳戶（`explore_research.simulate_events`），事件日是每月第一個週一～週五的交易日（`Panel.sessions`）；日數是有淨值的交易日
- BW1 的限制：① 原文沒讀全文：量用股數還是週轉率、Table 1 的內容、原文的解釋，都靠 CZ 的程式與二手轉述（決定第 1 點）。原文沒有自己的理論；② 和 CZ／文獻的差別：週轉率（CZ 是成交股數）、60 個月都要有值（CZ 至少 30）、不 trim（CZ 刪上下 1%）、窗口不含 T 所在月、每月換倉取 20 檔只做多（CZ 是五分位、每年 6 月換、持有 12 個月）；③ 做多那一邊的機制只是作者的解釋：L&S 的動能生命週期沒有被檢定過；L&S 的 ΔV 也不是本輪的斜率；④ 和低週轉、長期輸家、價值股可能重疊：L&S 說低量股多是價值股與被忽略的股票；看第 17 點的集中度與重疊；⑤ 排除的公司：上市未滿 5 年、窗口內有一個月不足 10 天（停牌超過半個月）、轉板後未滿 5 年的，都不在子集，母體仍含它們。停牌多半是困境，排除的方向和本假設相反；⑥ 每月整批換：慢變數每月換，多半換回同幾檔，成本比每年換多；母體也同樣每月換，超額不受影響，絕對報酬受影響；⑦ 量的口徑：成交股數含零股、盤後定價、鉅額；2020-10-26 起有盤中零股，零股的比例很小，不另處理；⑧ 反面與衰退：MP 的平均衰退、Hanna & Ready、Gervais 等的短期反向、HXZ 是否收錄沒核實、台股沒有直接證據（第 18 點）
- `picks.csv`、`trades.csv` 有公司代號，只留在本機的輸出目錄（研究 volume 或 `stock-lab-data/evidence/<單號>/`），不推 `pr-assets`、不貼 Issue／PR；公開的只有 `explore.md`、`explore.json`、`summary.md`、`tables.json`、`equity.csv`、`coverage.md`、`coverage.json`、`ledger-entries.json` 這類只含日期、假設代號與計數的檔，不寫股票代號與公司名稱
- 副本：最新交易日 2026-11-13，alembic `0079_commodity_prices`
- 讀取的資料到 2019-12-31（之後的列不讀）
- 耗時 507 秒，峰值記憶體 1.75 GB
- 重現：`python tools/research/round57_research.py --db /research/stock.db --segment exploration --hypotheses BW1 --out /out/exploration`
- 本次跑的假設：BW1

## 判定

| 代號 | 方向 | 日數 | 對加權指數超額 | t | 對母體超額 | t | 絕對報酬 | 判定 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| BW1 | 交易活動的長期趨勢（不在原本的四個方向裡） | 1737 | -0.035% | -2.18 | 0.003% | 0.21 | -0.006% | 沒有通過（探索段） |

只列出、不判定：

- BW1 對子母體的超額：日均 -0.000%、t -0.01
- BW1 每次調倉的名單檔數：平均 20.0
- BW1 和 Z1 的重疊：平均 9.2%（85 個事件日，不計入 0 個）
- BW1 和 Y2 的重疊：平均 1.3%（85 個事件日，不計入 0 個）
- BW1 和 W1 的重疊：平均 12.1%（85 個事件日，不計入 0 個）
- BW1 和 W2 的重疊：平均 10.2%（85 個事件日，不計入 0 個）
- BW1 和 J4 的重疊：平均 2.4%（85 個事件日，不計入 0 個）
- BW1 和 AN1 的重疊：平均 7.1%（39 個事件日，不計入 46 個）
- BW1 和 X5 的重疊：平均 0.6%（85 個事件日，不計入 0 個）
- BW1 和 AF1 的重疊：平均 3.8%（79 個事件日，不計入 6 個）
- BW1 的 `vt_60` 和 Y2 的 `turnover_cv_240` 的 Spearman：平均 0.08（85 個事件日）
- BW1 的 `vt_60` 和 W1 的 `amihud_60` 的 Spearman：平均 -0.05（85 個事件日）
- BW1 的 `vt_60` 和 W2 的 `reversal_720_240` 的 Spearman：平均 0.37（85 個事件日）
- BW1 的平均投入比例 95.1%、期末未賣的比例 1.3%

各假設的數字、只列出的指標與資料覆蓋見 `<代號>/summary.md`。
