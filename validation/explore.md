explore.json 的 sha256：`3950d8d5eb367fa90a66ddb0be8770a5bafaf3141923ef401d36e9864a35dc9e`

# 新策略探索 第 55 輪 驗證段（round55_research 第 1 版，#1576）

- 文獻讀到哪裡：Hirshleifer, Hsu & Li (2013) 讀了期刊排版全文；Hirshleifer, Hsu & Li (2018) 讀了兩版工作論文全文、RFS 終版沒讀；Hou, Xue & Zhang 讀了 2017 年 NBER 工作論文全文、RFS 終版的數字沒核實；Chen & Zimmermann 讀了程式與 PredictorSummary、論文沒讀；McLean & Pontiff、Basse Mama 只讀摘要；台股的文獻只讀摘要（碩士論文四篇）
- 存活者偏差（BU1）：公報是當期全部核准案；名稱對照含之後下市公司當時的全名（2013 年起的整包），整包讀不出名稱的 9 家（8 家 -KY）永遠沒有 IE；`quarterly_statements` 含之後下市、轉板的公司，缺口同 AQ2 第 13 點；依年的下市、轉板股缺值檔次在 `BU1/summary.md` 的「依年的下市、轉板股」
- 登記 commit `8db60955`（docs/spec/evidence.md「第五十五輪：BU1」）：https://github.com/YiCheng0608/stock-lab/issues/1574#issuecomment-7669364763
- 定義雜湊 `6ef336b9460037a72a285301d88d9db2bbc60d52cb799c65fd7f8f681b0cde0b`
- 比較次數：本輪 1 個、累計 98 個；另列：前瞻 H1：1 組（#691）；#673 出場規則：14 組；#682 組合層級回測：18 組；#689 評分改版：108 組；#619／#643 特徵判定：組數見各自報告
- 門檻：超額日均 > 0 且 t ≥ 3.475，且絕對報酬日均 > 0；段長下限 250 日；研究 DB 要有段內已下市公司。探索段 t ≥ 2，驗證段 t ≥ 3.475（Bonferroni，累計 98 個：1 − Φ(z)＝0.025 ÷ 98，寫死不重算）
- 引擎：BU1 是 X7 的事件日帳戶（`explore_research.simulate_events`），事件日是 `round14_research.quarter_events` 的 3/31 那一個；日數是有淨值的交易日
- BU1 的限制：① 分子是下限：只比對整串相同的全名（同一天兩家都涵蓋的名稱不對，#1572 後 477 列）；只有智慧局核准、有台灣申請人的案，同一家在美國等地的專利、外國申請人（-KY 的境外母公司、境外子公司）單獨申請的案不在表上；-KY 用中文名申請、抬頭是英文名的對不到；金控旗下銀行多半對不到（分母本來就缺值，不影響子集）；② 分母只有一年（第 8 點），不是文獻的五年研發資本；③ 核准落後變了很多：全部台灣申請人的發明，申請日到公告日的中位數 2013 年 1,382 天、2014 年 1,144 天、2015 年 961 天、2016 年 777 天、2017 年 604 天、2018 年起 476～509 天（新型 107～163 天、設計 211～310 天）；窗口固定是公告年，探索段前幾年的分子對到較早申請的案，2018 年起的接近文獻的約 2 年（智慧局消化積案，推論）；④ 探索段只有 4 份名單（923 個交易日）；t 用日超額算，獨立的名單只有 4 份；⑤ 整數件數除以研發：窗口只有 1 件的公司在子集裡每次 33～69 家，名單可能集中在研發少的小公司，看第 11 點的 P_i 分布與 R_i 名次分位；⑥ 反面證據：HXZ 沒複製成功，國際資料呈 U 型，發表後的效果沒有可靠的數字（第 12 點）；⑦ 存活者偏差：公報是當期全部核准案；名稱對照含之後下市公司當時的全名（2013 年起的整包），整包讀不出名稱的 9 家（8 家 -KY）永遠沒有 IE；`quarterly_statements` 含之後下市、轉板的公司，缺口同 AQ2 第 13 點；⑧ 子公司關係用 Q4 持股：3/31 已公開，但一家公司年中才成為子公司的，整年都算它的；⑨ 重產的檔：`patent.xml` 會重產，抓到的不一定是公告當天的內容；⑩ 和文獻的差別：只有台灣核准、只用發明、分母一年、0 件不進子集、每年 3/31 排、整個母體排 IE 等權取 20 只做多（文獻是 6 月底、2×3、市值加權、多空）、沒有被引版。反面或衰退：Hou, Xue & Zhang 的專利版與被引版都列在無法複製；McLean & Pontiff (2016) 樣本外低 26%、發表後低 58%；Basse Mama (2018) 國際資料呈 U 型
- 專利公報不散布（DATA_SOURCES「專利公報」）：工具不讀申請人名稱；`picks.csv`、`trades.csv` 有公司代號，只留在本機的輸出目錄（研究 volume 或 `stock-lab-data/evidence/<單號>/`），不推 `pr-assets`、不貼 Issue／PR；公開的只有 `explore.md`、`explore.json`、`summary.md`、`tables.json`、`equity.csv`、`coverage.md`、`coverage.json`、`ledger-entries.json` 這類只含期別、年度、日期、假設代號與計數的檔，不寫哪些公司 IE 高
- 副本：最新交易日 2026-11-13，alembic `0079_commodity_prices`
- 讀取的資料到 2024-09-27（之後的列不讀）
- 耗時 488 秒，峰值記憶體 2.30 GB
- 重現：`python tools/research/round55_research.py --db /research/stock.db --segment validation --exploration-report /out/exploration/explore.json --exploration-sha256 682f045844fa939caa2ff878ff3fb005cc127cde0bbff2e379fad7a823ab0c71 --exploration-url https://github.com/YiCheng0608/stock-lab/blob/pr-assets/1578/exploration/explore.json --out /out/validation`
- 前瞻觀察：超額 > 0 但 t < 3.475（沒有 t 下限），且絕對報酬 > 0；只當紀錄，不算通過、不進產品
- 探索段報告：https://github.com/YiCheng0608/stock-lab/blob/pr-assets/1578/exploration/explore.json（sha256 `682f045844fa939caa2ff878ff3fb005cc127cde0bbff2e379fad7a823ab0c71`）

## 判定

| 代號 | 方向 | 日數 | 對加權指數超額 | t | 對母體超額 | t | 絕對報酬 | 判定 |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| BU1 | 基本面：研發的產出效率（不在原本的四個方向裡） | 1097 | -0.012% | -0.36 | -0.026% | -1.41 | 0.073% | 驗證段反轉 |

只列出、不判定：

- BU1 對子母體的超額：日均 -0.036%、t -2.11
- BU1 每次調倉的名單檔數：平均 20.0
- BU1 和 AQ2 的重疊：平均 2.0%（5 個事件日，不計入 0 個）
- BU1 和 AG2 的重疊：平均 4.0%（5 個事件日，不計入 0 個）
- BU1 和 AH1 的重疊：平均 3.0%（5 個事件日，不計入 0 個）
- BU1 和 AB1 的重疊：平均 1.0%（5 個事件日，不計入 0 個）
- BU1 和 AJ1 的重疊：平均 2.0%（5 個事件日，不計入 0 個）
- BU1 的 IE 和 `rd_at` 的 Spearman：平均 -0.21（5 個事件日）
- BU1 的平均投入比例 99.1%、期末未賣的比例 21.0%

各假設的數字、只列出的指標與資料覆蓋見 `<代號>/summary.md`。
