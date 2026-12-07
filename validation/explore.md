explore.json 的 sha256：`7e335089f9c74ae5e0e0be5a9a1d5d961eba5abd5928211eeee929bfe9ade5b6`

# 新策略探索 第 37 輪 驗證段（round37_research 第 3 版，#1339）

- 定義照摘要與索引頁，未讀全文
- 存活者偏差（AX1）：小。`trading_halts` 與 `capital_reduction_terms` 含下市股（42 列，現金減資探索段 9 列）；依年的下市檔次見 `AX1/summary.md` 的「依年的現金減資恢復買賣」
- 登記 commit `ca57ab11`（docs/spec/evidence.md「第三十七輪：AX1」）：https://github.com/YiCheng0608/stock-lab/issues/1335#issuecomment-7471137860
- 定義雜湊 `c9a76aa0268158bb8aa27a1efcb995976893e74927b8c5ec601ff6dbd3a2c1d2`
- 比較次數：本輪 1 個、累計 87 個；另列：前瞻 H1：1 組（#691）；#673 出場規則：14 組；#682 組合層級回測：18 組；#689 評分改版：108 組；#619／#643 特徵判定：組數見各自報告
- 門檻：超額日均 > 0 且 t ≥ 3.443，且絕對報酬日均 > 0；段長下限 250 日；研究 DB 要有段內已下市公司。探索段 t ≥ 2，驗證段 t ≥ 3.443（Bonferroni，累計 87 個：1 − Φ(z)＝0.025 ÷ 87，寫死不重算）
- 引擎：AX1 是每日 K 份子帳戶（`portfolio_research.simulate`，N＝10、K＝20）；日數是有淨值的交易日
- AX1 的限制：定義照摘要與索引頁，未讀全文；① 比例在董事會決議的全文就公開（約恢復買賣前半年），研究 DB 要到 `halt_start` 才知道，AX1 量的是完成後的漂移，不是宣告反應；② 有效事件少（2014～2019 年約 165 次現金減資恢復買賣，含 T 不在母體的），t 的檢定力低，長期異常報酬在修正事件之間的相關後多半不顯著（Mitchell & Stafford 2000）；③ 持有中又碰上減資停止買賣時，第 2 版起還原價以官方恢復買賣參考價還原（#1343，見工具段的確認）；第 3 版起面額變更的停止買賣也以官方恢復買賣參考價還原（#1349，同一個參數）；讀不到參考價的列不還原，那幾筆的報酬仍含恢復買賣參考價的跳動，檔次與殘留看第 7 點「持有期間的停止買賣」；④ 比例和之後報酬的關係只有摘要層級的證據（Wei, Yu & Hou 2024），台股的碩士論文只讀到搜尋摘要，不當依據；⑤ 合格又在母體內的只有 10 檔以下時，排序不起作用，AX1 等於近一年完成現金減資的股票全買，量到的是現金減資之後的漂移，不是比例的效果，天數比例看第 7 點；和 AR2、A1 的關係：事件日、窗口、排序量都和 AR2 不同，不算同機制；A1 依股數變化排全母體，AX1 只看現金減資事件；重疊只列出、不判定
- 副本：最新交易日 2026-11-13，alembic `0064_large_trader_positions`
- 讀取的資料到 2024-09-27（之後的列不讀）
- 耗時 882 秒，峰值記憶體 2.17 GB
- 重現：`python tools/research/round37_research.py --db /research/stock.db --segment validation --exploration-report /out/exploration/explore.json --exploration-sha256 d782a5fe5a55597ff36f4298aea213582f690b8145f48177ae23607e5b9f1dcc --exploration-url https://github.com/YiCheng0608/stock-lab/blob/pr-assets/1348/exploration/explore.json --out /out/validation`
- 前瞻觀察：超額 > 0 但 t < 3.443（沒有 t 下限），且絕對報酬 > 0；只當紀錄，不算通過、不進產品
- 探索段報告：https://github.com/YiCheng0608/stock-lab/blob/pr-assets/1348/exploration/explore.json（sha256 `d782a5fe5a55597ff36f4298aea213582f690b8145f48177ae23607e5b9f1dcc`）

## 判定

| 代號 | 方向 | 日數 | 對加權指數超額 | t | 對母體超額 | t | 絕對報酬 | 判定 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| AX1 | 事件：現金減資完成後 | 1153 | -0.030% | -0.94 | -0.001% | -0.03 | 0.032% | 驗證段反轉 |

只列出、不判定：

- AX1 和 A1 的重疊：平均 36.7%（1,153 個訊號日）
- AX1 和 AR2 的重疊：平均 3.9%（666 個訊號日）
- AX1 持有期間碰到 `trading_halts` 88 檔次（順延 32 筆）
- AX1 合格且在母體內只有 10 檔以下的天數比例 71.2%
- AX1 的平均投入比例 74.8%、期末未賣的比例 1.1%

各假設的數字、只列出的指標與資料覆蓋見 `<代號>/summary.md`。
