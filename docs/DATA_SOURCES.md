<!-- owns: 來源選用原則、資料庫政策、官方來源、各來源最早可得、整包的資產負債表與現金流量表、正式 DB 的季報大項與現金流量、標的狀態同步、官方來源限制、新聞來源清單、盤中報價來源、法人口徑、籌碼來源欄位、融資標的清單、成交金額可得狀態、成交量整數規則、官方成交筆數、TAIEX 交易日基準、回補目標與確定休市日、大盤概況欄位、大盤概況 API 契約、指數日 K、台指期、美股指數、美股指數 API 契約、台股 ADR 日線、交易日曆、TPEx 停復牌規則、減資停止買賣、公司行動欄位、股價淨值比與發行股數、外資持股、借券賣出與當沖、借券費率、季報的實際上傳時間、注意股票與處置股票、內部人持股設質與轉讓申報、董監持股不足法定成數、股利與減資的董事會決議、富櫃50 成分股、臺灣50與中型100 成分股調整、投信基金持股、減資條件、面額變更停止買賣、經理人異動、評估過暫不收的來源、評估過沒有免費來源的資料、FinMind 補缺口規則 -->
# 資料來源與限制

本文記錄資料來源、保存規則與已知限制；能力狀態以 [CAPABILITIES](CAPABILITIES.md) 為準。

## 來源選用原則

專案只用免費公開資料。依 [ROADMAP V1 基線](ROADMAP.md#v1-範圍基線2026-10-17-核定)，每日全市場行情、法人、融資與官方事件以官方 TWSE／TPEx 整批下載為主要來源；FinMind 免費方案補歷史回補與缺口（規則見[下節](#finmind-補缺口規則)），官方與 FinMind 都沒有的資料集才另提來源；新聞用免費公開的國內外媒體與官方來源，依 [NEWS_SPEC](NEWS_SPEC.md) 分開保存來源、時間與推論。新增來源前先在 Issue 記錄端點、欄位、授權、用途與限制。

## 資料庫政策

`collect`／`daily`／`backfill` 使用官方來源，SQLite 保存正規化市場資料、衍生研究資料與 raw 參照；缺資料的顯示依 [ROADMAP 顯示原則](ROADMAP.md#v1-範圍基線2026-10-17-核定)。新增媒體、國際或其他來源時，必須分開保存來源、版本、時間與推論，不能覆寫官方事實。DB 路徑、migration 與 readiness 見[環境、啟停與資料庫](ops/SETUP.md)。

## 官方來源

端點常數定義在 [`backend/worker/sources.py`](../backend/worker/sources.py)；下表只列 collector 實際呼叫的端點。

| 資料域 | 端點 | 用途與處理 | 限制 |
| --- | --- | --- | --- |
| TWSE universe | [上市公司 `t187ap03_L`](https://openapi.twse.com.tw/v1/opendata/t187ap03_L)、[ETF `t187ap47_L`](https://openapi.twse.com.tw/v1/opendata/t187ap47_L)、[新上市 `company/newlisting`](https://openapi.twse.com.tw/v1/company/newlisting) | 建立上市普通股與 ETF allowlist；數字代號 ETF 以 `t187ap47_L` 辨識。`company/newlisting` 列出 2011 年起所有上市案，只把 60 天內生效、主檔還沒有的列當新上市（`ipo`）。 | 名單是取得當下狀態，不含歷史上下市版本；用法見[標的狀態同步](#標的狀態同步)。 |
| TPEx universe | [issuer master `mopsfin_t187ap03_O`](https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O)、[ETF allowlist `etfFilter`](https://info.tpex.org.tw/api/etfFilter)（POST） | 建立上櫃普通股與 ETF allowlist。 | 混合行情中的權證、CB、ETN、興櫃不當成股票；興櫃 feed 不用來建 universe。 |
| TPEx 興櫃名冊 | [`mopsfin_t187ap03_R`](https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_R)（興櫃公司基本資料） | 當日 collect 1 個請求，只存代號、簡稱、市場別與資料日期，替新聞 AI 候選標名稱（[興櫃名冊](#興櫃名冊)，#512）。 | 非核心；不建 universe，不進行情、候選、族群或策略。 |
| TWSE 日行情 | 當日 [`STOCK_DAY_ALL`](https://openapi.twse.com.tw/v1/exchangeReport/STOCK_DAY_ALL)；歷史 [`MI_INDEX`](https://www.twse.com.tw/rwd/zh/afterTrading/MI_INDEX)（單日全市場表） | 保留 allowlist、普通股與 ETF 代號（[標的狀態同步](#標的狀態同步)），讀 OHLC、`TradeVolume`（股）、`TradeValue`。歷史以逐日全市場表回補，不逐檔逐月請求。同一份 `MI_INDEX`（`type=ALLBUT0999`，當日 collect 也會抓）另讀大盤統計資訊與漲跌證券數，寫[大盤概況](#大盤概況)；成交金額取「總計(1~15)」（含 ETF、權證等全部證券）。 | 明確 no-data 且無列可略過；錯日、缺日或日期不可驗的 payload fail-closed，不映射到其他交易日。 |
| TWSE 交易日曆 | OpenAPI [`holidaySchedule`](https://openapi.twse.com.tw/v1/holidaySchedule/holidaySchedule)；網站版逐年 [`holidaySchedule?date=YYYY0101`](https://www.twse.com.tw/rwd/zh/holidaySchedule/holidaySchedule?date=20260101&response=json) | OpenAPI 版：多日回補時作正面排除清單，明列休市日不送 `MI_INDEX`。網站版：daily 的 trading_calendar 步驟存成 `trading_calendar_days`，推算訊號的規則最早執行日（見[交易日曆](#交易日曆)）。兩者的休市判定是同一個分類規則。 | 取得失敗不推論休市，回補該日照常請求並 fail-closed；只描述年度最新版本，不是歷史版本；颱風等臨時休市不會列入。 |
| TAIEX | 當日 [`exchangeReport/MI_INDEX`](https://openapi.twse.com.tw/v1/exchangeReport/MI_INDEX)；歷史取自 `MI_INDEX` 全市場表 | 加權指數作 hot-group 超額報酬基準與交易日基準（見 [TAIEX 交易日基準](#taiex-交易日基準)）。collect 先寫收盤列（`twse_index`），再由下一列的月報原地升級成真實日 K（[指數日 K](#指數日-k)）。 | `MI_INDEX` 只有收盤值；收盤列合成的 O／H／L、成交量與成交額不是真實欄位。 |
| 指數日 K（加權、櫃買） | TWSE [`TAIEX/MI_5MINS_HIST`](https://www.twse.com.tw/rwd/zh/TAIEX/MI_5MINS_HIST?date=20261101&response=json)（發行量加權股價指數歷史資料）＋[`afterTrading/FMTQIK`](https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK?date=20261101&response=json)（市場成交資訊）；TPEx [`indexInfo/inx`](https://www.tpex.org.tw/www/zh-tw/indexInfo/inx)（櫃買指數月查詢，POST）＋[`afterTrading/tradingIndex`](https://www.tpex.org.tw/www/zh-tw/afterTrading/tradingIndex)（日成交量值指數，POST） | 每個指數每月 2 個請求，寫真實開高低收與成交量值（[指數日 K](#指數日-k)，#552）；大盤頁的 K 線與指標讀它。 | 網站報表，同 `MI_INDEX`／`dailyQuotes` 的條款與限流；非核心。 |
| 台指期近月 | 期交所 OpenAPI [`DailyMarketReportFut`](https://openapi.taifex.com.tw/v1/DailyMarketReportFut)（期貨每日交易行情；[data.gov.tw 11319](https://data.gov.tw/dataset/11319)） | 當日 collect 1 個請求，存檔內那個交易日的 TX 近月一般時段日 K、合約月份、未平倉量與結算價（[台指期](#台指期)，#552、#586）。 | 只有最新發布的一個交易日，沒有日期參數，換日晚（daily 時通常還是前一個交易日）；回 UTF-8 CSV（2026-11 起）或 JSON；非核心。 |
| 台指期近月歷史 | 期交所網站 `POST https://www.taifex.com.tw/cht/3/futDataDown`（期貨每日交易行情下載，CSV、cp950） | 回補 2023-09-01 起 DB 沒有 TX 列的日子（#563），以及每次快照 collect 後補最近 10 個交易日的缺日（最多 2 個請求，#586）；一個自然月 1 個請求。另讀前一晚的夜盤（`交易時段=盤後`），每個交易日 08:15 1 個請求（#1040）（[台指期](#台指期)）。 | 網站內容依[期交所使用條款](https://www.taifex.com.tw/cht/edu/userTerms)引用或轉載須事前書面同意；使用者接受本機個人研究使用（[#1 6723720803](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6723720803)），**對外公開或分享前要先取得期交所書面同意**，repo 的測試資料只用自編數值。查詢區間超過約一個月回 HTML 錯誤頁。 |
| 美股指數（S&P 500、NASDAQ、道瓊、費半） | FinMind v4 [`USStockPrice`](https://finmind.github.io/tutor/UnitedStatesMarket/Technical/)（`https://api.finmindtrade.com/api/v4/data`），`data_id` `^GSPC`、`^IXIC`、`^DJI`、`^SOX`；匿名、不用 token | 獨立的 `index-bars us-collect`：每檔 1 個請求，scheduler 容器在台北週二至週六 07:30、08:30、09:30 執行（[#681](https://github.com/YiCheng0608/stock-lab/issues/681)、[#568](https://github.com/YiCheng0608/stock-lab/issues/568)），寫開高低收與量的日 K（[美股指數](#美股指數)）；今日名單的「隔夜美股」一行與費半標示讀它（#681；大盤頁 #633 起不顯示）。只顯示，不進策略、候選、族群、追蹤或回測。台股 daily 的 collect 不抓美股（[#571](https://github.com/YiCheng0608/stock-lab/issues/571)）。 | FinMind 是服務提供者，不是官方來源。Free 方案每小時 300 次（註冊會員 600 次）。[條款](https://finmind.github.io/Pricing/)限個人、學術等非商業用途，不得再散布 raw 或架鏡像 API，並須標示「FinMind」（[FinMind 補缺口規則](#finmind-補缺口規則)）。費半沒有量。指數所有者的版權標示照舊保留；**對外公開或分享畫面前，要先確認 FinMind 與指數所有者（S&P Dow Jones Indices、Nasdaq）的授權**。非核心。#547 起原用 FRED，已不採用（[美股指數](#美股指數)）。 |
| 台股 ADR（TSM、UMC、ASX、CHT、IMOS） | 同上的 FinMind `USStockPrice`，`data_id` 是 ADR 代號；匿名、不用 token | `us` job 抓完指數後與 08:11 的 `adr` job（`index-bars adr-collect`），還沒有預期交易日的每檔 1 個請求，寫 `us_adr_daily`（[台股 ADR 日線](#台股-adr-日線)，[#1792](https://github.com/YiCheng0608/stock-lab/issues/1792)）。只給 AI 名單的挑戰者 v4 讀，不顯示，不進策略、候選或回測。 | 同上：FinMind 不是官方來源，限非商業用途，不得再散布。TSM 的收盤價用台積電年報核對過 2022、2024 兩年，其他四檔未核對（同節）。非核心。 |
| TPEx 大盤概況 | [`tpex_mainborad_highlight`](https://www.tpex.org.tw/openapi/v1/tpex_mainborad_highlight)（上櫃股票市場現況；官方路徑拼作 `mainborad`） | 當日 collect 每天 1 個請求，寫[大盤概況](#大盤概況)：`CloseIndex`、`IndexChange`、`DailyTradingValue`（**百萬元**，×1,000,000 存成元，只算上櫃股票）與 `PriceRise`／`PriceDecline`／`PriceFlat`／`LimitUp`／`LimitDown` 各 `…CompanyNumbers`、`UnmatchedCompanyNumbersSuspensionStocksIncluded`；`DailyTradingVolume`（**千股**）、`ListedCompanyNumbers`、`MarketCapitalization` 等不保存。 | 只有最新一天，沒有歷史：`Date` 是民國日期（`1151022`），不等於請求的交易日（例如還沒更新）時不寫並記 warning，不映射到其他日期；漏抓的日子不回補，那天沒有上櫃列。 |
| TPEx 日行情 | 當日 OpenAPI [`tpex_mainboard_daily_close_quotes`](https://www.tpex.org.tw/openapi/v1/tpex_mainboard_daily_close_quotes)；備援與歷史 [`dailyQuotes`](https://www.tpex.org.tw/www/zh-tw/afterTrading/dailyQuotes)（POST） | 保留股票／ETF allowlist、普通股與 ETF 代號（[標的狀態同步](#標的狀態同步)），讀 OHLC、`TradingShares`（股）、`TransactionAmount`（元）。當日 collect 先讀 OpenAPI，不是當日的表才改讀網站；catchup 與回補逐日讀網站（[TPEx 當日 OpenAPI](#tpex-當日-openapi)）。 | 回報日期須等於請求日期（OpenAPI 每列 `Date` 都要是當日）；非空但全部被拒收的表格不算合法空日。 |
| TWSE 籌碼 | 法人 [`T86`](https://www.twse.com.tw/rwd/zh/fund/T86)；融資 [`MI_MARGN`](https://www.twse.com.tw/rwd/zh/marginTrading/MI_MARGN) | 法人依外資及陸資、投信、自營商分類；融資讀餘額與增減，融券讀今日餘額（[籌碼來源](#籌碼來源)）。 | 請求可能被限流、重導或缺可驗證日期。 |
| TPEx 籌碼 | 當日 OpenAPI 法人 [`tpex_3insti_daily_trading`](https://www.tpex.org.tw/openapi/v1/tpex_3insti_daily_trading)、融資 [`tpex_mainboard_margin_balance`](https://www.tpex.org.tw/openapi/v1/tpex_mainboard_margin_balance)；備援、歷史與 23:00 法人重抓用網站 [`insti/dailyTrade`](https://www.tpex.org.tw/www/zh-tw/insti/dailyTrade)、[`margin/balance`](https://www.tpex.org.tw/www/zh-tw/margin/balance) | 同 TWSE 口徑；[三大法人買賣明細](https://www.tpex.org.tw/zh-tw/mainboard/trading/major-institutional/detail/day.html)明列外資及陸資、投信、自營商及合計。OpenAPI 融資表 21:30 時多半還是前一交易日，那天融資讀網站（[TPEx 當日 OpenAPI](#tpex-當日-openapi)）。 | 缺資料時不補 0；官方檔未列的語意見[法人口徑](#法人口徑)。 |
| 估值、借券賣出、當沖（[#1616](https://github.com/YiCheng0608/stock-lab/issues/1616)） | 上市 `GET https://www.twse.com.tw/rwd/zh/afterTrading/BWIBBU_d`、`marginTrading/TWT93U`、`dayTrading/TWTB4U`；上櫃 `POST https://www.tpex.org.tw/www/zh-tw/afterTrading/peQryDate`、`margin/sbl`、`intraday/stat`（參數與欄位見[股價淨值比與發行股數](#股價淨值比與發行股數)、[借券賣出與當沖](#借券賣出與當沖)） | 每次快照 collect commit 之後（`worker.valuation_sbl_collect`）寫 `valuation_daily`、`securities_lending_daily`、`day_trade_daily`，請求、解析與寫入規則沿用研究 DB 的回補，`source` 也相同（`twse_bwibbu_d`、`tpex_pe_qry_date`、`twse_twt93u`、`tpex_sbl`、`twse_twtb4u`、`tpex_intraday_stat`），和研究 DB 回補的列以 raw 所屬 run 的 `run_type` 分：daily 是 `valuation_sbl_collect`，回補是 `valuation_backfill_day`（估值）、`sbl_daytrade_backfill_day`（借券、當沖）（[#1616 決定](https://github.com/YiCheng0608/stock-lab/issues/1616#issuecomment-7834532955)）。四個網站端點算現有官方來源的新端點（[#1085 決定](https://github.com/YiCheng0608/stock-lab/issues/1085#issuecomment-7208519530)、[#1 7208515806](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7208515806)）。估值抓 T（T−1 還沒成功時再補一次）、借券抓 T 與 T−1、當沖抓 T、T−1、T−2；一天 12 個請求、同 host 間隔 3.5 秒，約 20～25 秒（[#1616 AC-3](https://github.com/YiCheng0608/stock-lab/issues/1616#issuecomment-7835041863)）。失敗或無資料記在該 feed、該日的 run，不改 collect 的狀態（[排程](ops/SCHEDULING.md#日誌與-run-記錄)）。 | 估值不用 OpenAPI `BWIBBU_ALL`、`tpex_mainboard_peratio_analysis`：2026-12-17 全表比對，上市 OpenAPI 把 236 檔的殖利率 `0.00` 寫成空白，兩個 OpenAPI 都沒有財報年/季，也不能指定日期（[#1616 AC-2](https://github.com/YiCheng0608/stock-lab/issues/1616#issuecomment-7834423385)）。只從部署後開始收，不回補正式 DB 的歷史。 |
| 公司行動 | daily：TWSE [`TWT48U_ALL`](https://openapi.twse.com.tw/v1/exchangeReport/TWT48U_ALL)；TPEx [`tpex_exright_daily`](https://www.tpex.org.tw/openapi/v1/tpex_exright_daily)；預告 [`tpex_exright_prepost`](https://www.tpex.org.tw/openapi/v1/tpex_exright_prepost)（只存 raw）。回補：TWSE `TWT49U`＋`TWT49UDetail`、TPEx `exDailyQ`（除權除息計算結果表，見[除權息回補](#除權息回補)） | 除權息資料寫入 corporate actions，作價格調整與追蹤比較。 | daily 寫入的兩個來源只有當天的事件，沒收到的那天由回補補上；`TWT48U_ALL` 的未來列與 `tpex_exright_prepost` 是[除權息預告](#除權息預告)，不寫入。欄位規則見[公司行動欄位](#公司行動欄位)。 |
| 停復牌 | TPEx [`tpex_spendi_today`](https://www.tpex.org.tw/openapi/v1/tpex_spendi_today)、[`tpex_spendi_history`](https://www.tpex.org.tw/openapi/v1/tpex_spendi_history) | history 轉為可稽核的停牌區間事件；區間內缺 bar 視為不可比。 | today 同時列暫停與恢復公告，代號存在不等於仍停牌；TWSE 停牌歷史未接入，追蹤可能為不可比。見[停復牌規則](#tpex-停復牌規則)。這裡的「暫停交易」是重大訊息停牌，減資的停止買賣不在這兩份，見下一列。 |
| 減資停止買賣 | TWSE [`rwd/zh/reducation/TWTAUU`](https://www.twse.com.tw/rwd/zh/reducation/TWTAUU?startDate=20261110&endDate=20261130&response=json)（股票減資恢復買賣參考價格）、TPEx [`www/zh-tw/bulletin/revivt`](https://www.tpex.org.tw/www/zh-tw/bulletin/revivt?startDate=2026/11/10&endDate=2026/11/30&response=json)（減資恢復買賣），都依恢復買賣日的區間查詢 | 當日 collect 各 1 個請求（恢復日在 D−10～D+60），寫入 `trading_halts`：停止買賣的區間、減資原因與 raw；coverage、個股頁與行動摘要用它說明行情表沒有該股的日子（[減資停止買賣](#減資停止買賣)，[#582](https://github.com/YiCheng0608/stock-lab/issues/582)）。官方參考價 ÷ 停止買賣前收盤寫成 `corporate_actions` 的減資因子，指標、訊號、追蹤、名單與給 LLM 的價格都照它還原（[#1347](https://github.com/YiCheng0608/stock-lab/issues/1347)）。歷史由 [`trading-halts`](ops/CLI.md#現有-worker-cli) 回補，每個交易所 1 個請求。 | 網站報表，不是 OpenAPI，同 `MI_INDEX`／`dailyQuotes` 的條款與限流；非核心。只涵蓋減資造成的停止買賣；面額變更另有來源，見下一列；合併、分割等其他原因沒有對應來源。 |
| 面額變更停止買賣 | TWSE [`rwd/zh/change/TWTB8U`](https://www.twse.com.tw/rwd/zh/change/TWTB8U?startDate=20190101&endDate=20261231&response=json)（變更股票面額恢復買賣參考價格）、TPEx [`www/zh-tw/bulletin/pvChgRslt`](https://www.tpex.org.tw/www/zh-tw/bulletin/pvChgRslt?startDate=2019/09/09&endDate=2026/12/31&response=json)（變更股票面額恢復買賣參考價），都依恢復買賣日的區間查詢 | 當日 collect 各 1 個請求（恢復日在 D−10～D+60），寫入 `trading_halts`（`reason=par_value_change`，`source=twse_twtb8u`／`tpex_pvchgrslt`）：停止買賣的區間、面額與 raw；coverage、個股頁與行動摘要照減資的路徑說明這些日子（[面額變更停止買賣](#面額變更停止買賣)，[#1349](https://github.com/YiCheng0608/stock-lab/issues/1349)）；產品的因子步驟（#1347）也把它寫成 `par_value_change` 因子（[#1357](https://github.com/YiCheng0608/stock-lab/issues/1357)）。歷史由 [`trading-halts`](ops/CLI.md#現有-worker-cli) 回補，每個交易所 1 個請求。 | 網站報表，不是 OpenAPI，條款與限流同上一列；上市 2019 年、上櫃 2019-09-09 以前沒有。 |
| 重大訊息（依日期） | MOPS [`t05st02`](https://mops.twse.com.tw/mops/#/web/t05st02)（`POST https://mops.twse.com.tw/mops/api/t05st02`，JSON 民國年／月／日） | 事件覆蓋的唯一證據：每個查詢日記已核實、已核實空日或 partial；上市、上櫃重大訊息寫入 events。 | 清單只有主旨，沒有說明全文。規則見[重大訊息日期查詢](#重大訊息日期查詢)。 |
| 重大訊息／基本面 | TWSE [`t187ap04_L`](https://openapi.twse.com.tw/v1/opendata/t187ap04_L)、[`t187ap14_L`](https://openapi.twse.com.tw/v1/opendata/t187ap14_L)；TPEx [`mopsfin_t187ap04_O`](https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap04_O)、[`mopsfin_t187ap14_O`](https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap14_O) | 官方事件與基本面 snapshot。基本面的「出表日期」寫成可得日，同一季只保留第一次看到的最早日期，之後重新出表不覆寫（[季度財報回補](#季度財報回補)）。 | 只是取得當下的 snapshot，不能重建歷史可得時間；基本面不是 v1 策略輸入。同股同日多則不同公告標題相同時，以發言時間區分：最早一則保留原標題，之後各則標題加「（發言時間 HH:MM:SS）」（內容完全相同的重複列只留一則），之後重抓不會改名已存的事件。 |
| 季度財報（回補） | MOPS 彙總報表－綜合損益表 [`t163sb04`](https://mops.twse.com.tw/mops/#/web/t163sb04)（舊站 `POST https://mopsov.twse.com.tw/mops/web/ajax_t163sb04`，HTML） | 手動的 `fundamentals backfill` 回補近 8 季的累計營收與基本 EPS，寫入 `fundamental_snapshots`（`source=mops_t163sb04`）；daily 在申報期限前後的窗口自動補最近 2 季。上市、上櫃每季各 1 個請求。 | 沒有實際公告日，可得日用法定申報期限；不屬於 collect。規則見[季度財報回補](#季度財報回補)。研究 DB 的實際上傳時間另見[季報的實際上傳時間](#季報的實際上傳時間)。 |
| 月營收（快照） | TWSE [`t187ap05_L`](https://openapi.twse.com.tw/v1/opendata/t187ap05_L)、TPEx [`mopsfin_t187ap05_O`](https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap05_O)（每月營業收入彙總表） | 當日 collect 各 1 個請求，寫入 `monthly_revenues`（`source=mops_t187ap05`）：當月營收、去年當月營收、去年同月增減(%)、當月累計營收（千元），可得日用出表日期（[月營收](#月營收)，#530）。 | 非核心；只有最新一個月，整份共用一個出表日期，不是各公司的申報日。 |
| 月營收（回補） | MOPS 營業收入統計表 `t21sc03` 靜態頁（`GET https://mopsov.twse.com.tw/nas/t21/<sii\|otc>/t21sc03_<民國年>_<月>_<0\|1>.html`，Big5 HTML） | 手動的 `revenue backfill` 回補近 24 個月，寫入 `monthly_revenues`（`source=mops_t21sc03`）；daily 在每月 1～20 日自動補最近 2 個月。每個市場月 2 頁：`_0` 國內公司、`_1` 國外公司（`-KY`、`-DR`）。 | 沒有實際申報日，可得日用法定期限次月 10 日；不屬於 collect。規則見[月營收](#月營收)。 |
| 月營收（下市公司，只在研究 DB） | MOPS 單一公司月營收 `ajax_t05st10_ifrs`（`POST https://mopsov.twse.com.tw/mops/web/ajax_t05st10_ifrs`，表單 `co_id`、民國 `year`、兩位數 `month`、`TYPEK=all`，UTF-8 HTML） | 手動的 `revenue company-classify`／`revenue company-backfill`，每家每月 1 個請求，寫入 `monthly_revenues`（`source=mops_t05st10`）；轉板公司另由 `revenue transfers` 從同一家公司的另一個標的複製（`source=mops_t21sc03_transfer`，0 個請求）。 | 只有仍公開發行的公司查得到；可得日同 `t21sc03`。規則見[下市與轉板公司的月營收](#下市與轉板公司的月營收)。 |
| 公司基本資料（候選題材的證據） | MOPS 新站公司基本資料 `t05st03`（`POST https://mops.twse.com.tw/mops/api/t05st03`，body `{"companyId": "<代號>"}`，JSON，取 `result.mainBusiness.value`；給人看的頁是 `https://mops.twse.com.tw/mops/#/web/t05st03?companyId=<代號>`）。[#1750](https://github.com/YiCheng0608/stock-lab/issues/1750) 起不再讀舊站的 `ajax_t05st03` | daily 的 theme_discovery 步驟（[#1018](https://github.com/YiCheng0608/stock-lab/issues/1018)）每晚只抓要送 AI 的群的成員（最多 3 群、每群最多 20 檔），一次一頁、間隔 3 秒，取「主要經營業務」給 AI 摘錄，並以 `check_member` 核對摘錄（[候選題材](INDUSTRY_CLASSIFICATION.md#73-候選題材)）。 | 頁面不另存 raw，也不寫成資料表；只在那次 [LLM CLI](ops/AGENT_PROVIDERS.md) 的 prompt raw 裡留每檔前 600 字。抓到的是當下的頁面，不是分群那天的版本。`code` 不是 200（例如不繼續公開發行的公司回 500）、不是 JSON 或沒有這個欄位都記成抓取錯誤，不退回舊站。新站把欄位裡的換行寫成「、」。 |

**選定、還沒有 collector 呼叫的端點**：發行股數只回補進[研究 DB](ops/RESEARCH_DB.md)，正式 DB 先不收（[#1074 決定](https://github.com/YiCheng0608/stock-lab/issues/1074#issuecomment-7205622705)）：上市發行股數 `MI_QFIIS` 一個網站端點，上櫃發行股數讀已存的 `dailyQuotes`。它算現有官方來源（TWSE）的新端點，不算新來源；欄位、可得時點與限制見[股價淨值比與發行股數](#股價淨值比與發行股數)。（同一節的淨值比 `BWIBBU_d`、`peQryDate`，以及借券賣出與當沖的 `TWT93U`、`TWTB4U`、`margin/sbl`、`intraday/stat`，從 [#1616](https://github.com/YiCheng0608/stock-lab/issues/1616) 起 daily 每天呼叫，見上表「估值、借券賣出、當沖」。）外資持股只回補進研究 DB、正式 DB 先不收（[#1117 決定](https://github.com/YiCheng0608/stock-lab/issues/1117#issuecomment-7230109916)）：上市重讀已存的 `MI_QFIIS` raw，上櫃 `insti/qfii` 一個網站端點，算現有官方來源（TPEx）的新端點；見[外資持股](#外資持股)。季報的實際上傳時間（TWSE 電子書 `doc.twse.com.tw` 的 `t57sb01`）也只回補進研究 DB、正式 DB 先不收，算現有官方來源的新端點（[#1096 決定](https://github.com/YiCheng0608/stock-lab/issues/1096#issuecomment-7212859011)）；見[季報的實際上傳時間](#季報的實際上傳時間)。注意股票與處置股票同樣只回補進研究 DB、正式 DB 先不收（[#1086 決定](https://github.com/YiCheng0608/stock-lab/issues/1086#issuecomment-7208544050)）：上市 `announcement/notice`、`announcement/punish`，上櫃 `bulletin/attention`、`bulletin/disposal` 四個網站端點，也算現有官方來源的新端點（#1 [7208540612](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7208540612)），見[注意股票與處置股票](#注意股票與處置股票)。富櫃50 的每日成分股也只回補進研究 DB、正式 DB 先不收（[#1130 決定](https://github.com/YiCheng0608/stock-lab/issues/1130#issuecomment-7233275054)）：TPEx `indexInfo/r50` 一個網站端點，算現有官方來源（TPEx）的新端點（#1 [7233265682](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7233265682)），見[富櫃50 成分股](#富櫃50-成分股)。臺灣50、臺灣中型100 的成分股調整也只回補進研究 DB、正式 DB 先不收：臺灣指數公司（TIP）網站的「技術通知」清單與公告檔，**算新來源**，使用者同意當研究 DB 來源（#1 [決定 7235997024](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7235997024)），見[臺灣50、臺灣中型100 成分股調整](#臺灣50臺灣中型100-成分股調整)。

每筆 raw 保存 endpoint、SHA-256、擷取時間與 data-as-of；正規化資料可回指 raw payload。raw 檔 `raw/<來源>/<擷取日>/<SHA-256>.json` 以 gzip 壓縮存成 `<SHA-256>.json.gz`，旁邊另有未壓縮的 `<SHA-256>.meta.json`（[#1439](https://github.com/YiCheng0608/stock-lab/issues/1439)）：`raw_payloads.payload_path` 仍記 `<SHA-256>.json`，SHA-256 仍是未壓縮內容的雜湊；讀取一律經 [`app.raw_paths.read_raw_bytes`](../backend/app/raw_paths.py)，未壓縮的舊檔在就讀它，不在就讀 `.json.gz` 解壓。`.zip`（MOPS XBRL 季報包）與 `.meta.json` 不壓；舊檔以 [`tools/ops/raw_compress.py`](../tools/ops/raw_compress.py) 轉換（[CLI](ops/CLI.md#測試與驗證)）。raw 檔先寫同目錄的暫存檔、`fsync` 後換名再同步目錄，DB 才記它的路徑；目標已存在但大小或 SHA-256 不符（例如斷電留下的 0 bytes 檔）時，下一次寫同一個路徑會以同 SHA-256 的內容重寫，內容的 SHA-256 與檔名不同就不寫、拋錯。目錄是擷取日，所以隔天重抓（例如回補 `--force`）會寫進當天的目錄；同一個 run 已有同 endpoint、同 SHA-256 的 `raw_payloads` 列時沿用那一列，它引用的檔不存在、0 bytes 或 SHA-256 不符就以這次的內容寫回原路徑（含 `.meta.json`），DB 不改，寫回失敗則 run 失敗（[#772](https://github.com/YiCheng0608/stock-lab/issues/772) 決定 [6893166947](https://github.com/YiCheng0608/stock-lab/issues/772#issuecomment-6893166947)）。列出 DB 引用、但不存在、0 bytes 或 SHA-256 不符的 raw 檔，用 [`tools/audit/raw_files.py`](../tools/audit/raw_files.py)（[讀 raw 的工具](ops/LOCAL.md#讀-raw-的工具)）。重抓時日線與籌碼列指向哪一次 capture、哪些值會改，見 [重跑與回補的冪等](ops/SCHEDULING.md#重跑與回補)。News／Event 有官方事件投影、來源連結、raw 稽核與時間欄位，但欄位存在不代表每筆來源時間可信，詳見 [NEWS_SPEC](NEWS_SPEC.md)。`ChipSnapshot` 雖定義當沖與借券欄位（`day_trade_ratio`、`borrowed_sell`），現有寫入路徑從沒接來源，正式 DB 與研究 DB 都是 0 列非空；研究 DB 的回補改寫進另外兩張表，這兩欄先不動（[借券賣出與當沖](#借券賣出與當沖)）；融券餘額 2026-11 起收集（[籌碼來源](#籌碼來源)，[#662](https://github.com/YiCheng0608/stock-lab/issues/662)）。券商分點列後版，collector 不接入。

### 核心與非核心來源

collect 的狀態只看核心來源：日行情（`STOCK_DAY_ALL`、`MI_INDEX`、`tpex_mainboard_daily_close_quotes`、`dailyQuotes`）、TAIEX、交易日曆、法人與融資。它們的 warning 讓 collect 變 `partial`，daily 不跑 analyze。重大訊息與基本面（`t187ap04_L`、`t187ap14_L`、`mopsfin_t187ap04_O`、`mopsfin_t187ap14_O`、MOPS `t05st02`）、TPEx 停復牌（`tpex_spendi_today`、`tpex_spendi_history`）、TPEx [除權息預告](#除權息預告)（`tpex_exright_prepost`，warning 以 `TPEx announced ex-rights unavailable` 開頭）、[減資停止買賣](#減資停止買賣)（`TWTAUU`、`revivt`，warning 以 `TWSE trading halts `/`TPEx trading halts ` 開頭；寫減資因子那一步以 `capital reduction factors ` 開頭）、[興櫃名冊](#興櫃名冊)（`mopsfin_t187ap03_R`）、[月營收](#月營收)快照（`t187ap05_L`、`mopsfin_t187ap05_O`）、[指數日 K](#指數日-k) 的月報（`MI_5MINS_HIST`、`FMTQIK`、`inx`、`tradingIndex`，warning 以 `index bars ` 開頭）、[台指期](#台指期)（`DailyMarketReportFut`，`futures bars ` 開頭）及[大盤概況](#大盤概況)（TWSE `MI_INDEX` 的大盤統計與漲跌證券數、TPEx `tpex_mainborad_highlight`；`MI_INDEX` 的日行情與 TAIEX 仍是核心）是非核心：取得失敗記為 `noncore_warnings`，collect 仍為 `success`；被防呆略過的[標的狀態同步](#標的狀態同步)，以及 [TPEx 當日 OpenAPI](#tpex-當日-openapi) 的表沒用上（改讀網站）或缺管理股票（warning 以 `TPEx OpenAPI ` 開頭）也記為 `noncore_warnings`。缺的事件與基本面照「缺資料留空」處理（`mops_events`／`mops_fundamentals` 的資料品質列為 `partial`）。分類依 warning 文字（`pipeline.NONCORE_WARNING_PATTERN`），新增來源的 warning 未列入前一律算核心。[美股指數](#美股指數)不在 collect 裡：由獨立的 `index-bars us-collect` 抓取，自己寫一筆 run（#568）。

### 標的狀態同步

官方清單只描述取得當下有哪些標的（上表的 TWSE、TPEx universe），行情表則會留著已離開清單的公司列。規則如下（[#212](https://github.com/YiCheng0608/stock-lab/issues/212)）：

- **行情與籌碼不以當天清單過濾普通股與 ETF**：
  - 4 位數、非 0 開頭、非 91 開頭的代號（普通股），以及 `00` 開頭、4～6 碼、最後可帶一個大寫字母的代號（ETF，例如 `0050`、`006208`、`00679B`）一律保留；特別股（帶字母）、權證、可轉債、ETN、存託憑證（91 開頭或 6 位數）仍只收 allowlist 內的。
  - ETF 也要保留，是因為清盤中的 ETF 會在最後交易日前就離開 ETF 清單：TPEx 債券 ETF 00793B、00847B 在 9/09 的 `etfFilter` 還在、10/17 已不在，行情卻到 9/17、10/02 才停；舊規則讓 10/17 的回補把它們之後的行情列全部丟掉（#393）。
  - collect 把這些列寫入 DB 中同交易所、同代號的既有標的；DB 沒有的記為 `unmatched_bar`，不建標的、不丟棄；之後標的建立了，collect 以已存的 raw 補寫這些日線（#388；規則見 [重跑與回補](ops/SCHEDULING.md#重跑與回補)）。
- **狀態**：只有抓當日快照的 collect 會同步，歷史回補與 catchup 不做。
  - 現行的股票、`ipo` 或 ETF 若不在所屬交易所當天的清單：另一交易所清單有同代號時標 `transferred`，否則標 `delisted`。
  - 例外：不在清單、但所屬交易所最新一個 TAIEX 交易日的已存行情表（TPEx `dailyQuotes` 或當日 OpenAPI `tpex_mainboard_daily_close_quotes`、TWSE `MI_INDEX`）還有該代號這一列（無成交的 `--` 列也算）的，表示仍在交易，維持原狀態，代號列在 `instrument_status_sync` 的 `quoted_absent_symbols`；之後行情表不再有它才依清單判定（#393）。最新交易日沒有已存、日期核對過的行情表時無法確認，照清單判定，`quote_check` 記 `unverifiable`。
  - 該標的未關的成員列（產業、ETF、題材）一律關閉，不刪列：轉市關到新市場上市日前一天，下市關到清單觀測日前一天，都不早於該列的 `valid_from`。
  - 每次變更寫一列 `data_quality`（`entity_type=instrument_status`），記前後狀態、原因、關閉的成員列與清單 capture 的 endpoint、SHA-256、raw id。
  - **休眠（推定）**：仍在清單內、但最近 60 個交易日的已存行情表（TPEx `dailyQuotes` 或當日 OpenAPI 表、TWSE `MI_INDEX`）完全沒有該代號這一列的現行標的，標 `dormant`。無成交的 `--` 列也算有列，所以停牌一兩個月的正常股票不會被關。
    - 要先有 60 個 TAIEX 交易日，且每一天都有已存、日期核對過的行情表才判定，否則該次不判定。
    - 證據寫在 `instrument_status` 列的 `presumption`：推定敘述、檢查的交易日區間、60 個 raw id 與最後日線日，和依清單判定的 `delisted`／`transferred` 分開。
    - 清單更新不會讓 `dormant` 回到 `active`，只有行情列重新出現才會：下一次同步看到最新行情表又有這一列，或 collect 寫入它晚於休眠判定日（沒有判定紀錄時為最後一根日線）的日線。回補休眠以前的舊日期只補日線，不改狀態。休眠中不投影產業與 ETF 成員列。
  - 標的重新出現在清單時，`delisted`／`transferred` 改回 `active`。
  - `delisted`／`transferred`／`dormant` 標的保留歷史，個股頁仍可查；但不進 `/api/stocks` 清單、首頁標的數、族群成員數與分數、訊號與候選池。
- **防呆**：某交易所一次要改（`delisted`、`transferred`、`dormant` 合計）的標的超過現行標的的 5%（至少 5 檔）時，該交易所整批不改，記 `noncore_warnings` 與 `instrument_status_sync` 為 `skipped`，由看門狗留言（[排程看門狗](ops/WATCHDOG.md)）。
- **轉上市**：
  - `company/newlisting` 的 `Note` 欄寫「櫃轉市」（例如 8908 欣雄 `ApprovedListingDate 1151016`）。新市場的標的在 60 天內和新上市一樣標 `ipo`，舊市場的標的標 `transferred`，兩邊的歷史目前分開存。
  - 之後要合併前後歷史時，以 `Note=櫃轉市`、舊標的 `transferred` 狀態，以及 `instrument_status` 列記的新市場上市日，把同代號的兩個標的接起來。合併延後到 G7 之後（[#1](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6385195520)）。
- **限制**：沒有接終止上市或停牌公告。仍在清單內、停止買賣未滿 60 個交易日的股票維持 `active`；日線停在最後交易日，`/stocks` 列表在最近收盤下方標出它的日期。減資造成的停止買賣有官方區間（[減資停止買賣](#減資停止買賣)），個股頁頁首另標「停止買賣中」。

## 官方來源共同限制

- [TWSE Swagger](https://openapi.twse.com.tw/v1/swagger.json)（`basePath=/v1`）與 [TPEx Swagger](https://www.tpex.org.tw/openapi/swagger.json)（server `https://www.tpex.org.tw/openapi/v1`）是 OpenAPI 端點與欄位的參考。
- OpenAPI 資料集標示免費並採[政府資料開放授權條款第 1 版](https://data.gov.tw/license)；raw 保存與摘要須顯名、保留來源完整性與可追溯性。授權不等於 endpoint SLA。
- 期交所[使用條款](https://www.taifex.com.tw/cht/edu/userTerms)：網站內容引用或轉載須事前書面同意，只有「已授權政府資料開放平臺提供」的資料除外。每日資料只用開放授權的 OpenAPI `DailyMarketReportFut`（使用者 2026-11-08 決定，[#552](https://github.com/YiCheng0608/stock-lab/issues/552#issuecomment-6715831640)）；OpenAPI 開始累積之前的歷史用網站下載 `futDataDown` 回補，使用者 2026-11-09 接受條款風險、限本機個人研究、不散布（[#1 6723720803](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6723720803)），日後要對外公開或分享，要先取得期交所書面同意；畫面依授權條款第三條顯名「資料來源：臺灣期貨交易所（政府資料開放平臺，政府資料開放授權條款第1版）」。2026-12-07 使用者把網站下載的範圍擴到 `futDataDown`／`optDataDown` 全部商品的年度檔與 `dlLargeTraderFutDown`／`dlLargeTraderOptDown`，條件照舊：只寫本機研究 DB、不散布，原檔不進 repo，正式 DB 先不收（#1 [7467691826](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7467691826)，見[期交所期貨、選擇權每日行情與大額交易人](#期交所期貨選擇權每日行情與大額交易人)）。
- [TWSE 使用條款](https://www.twse.com.tw/zh/terms/use.html)限制未經同意的自動下載，collector 只做有上限的批次請求。
- [TPEx 網站使用條款](https://www.tpex.org.tw/zh-tw/gtsm_disclaimer.html?l=zh-tw)：
  - 第七條：引用要標示來源並維持完整性；已授權政府資料開放平臺提供的資料，不受重製等限制。
  - 第五條：禁止「非依櫃檯買賣中心同意之方式」以自動程式下載本網站資料。OpenAPI 是同意的方式（[swagger](https://www.tpex.org.tw/openapi/swagger.json) 寫「歡迎各位介接使用」）。collector 讀的網站端點 `dailyQuotes`、`insti/dailyTrade`、`margin/balance`、`exDailyQ` 不是，`inx`、`tradingIndex`、`info.tpex.org.tw` 的 `etfFilter` 也不是。
  - 查核結論（2026-11-08，[#555](https://github.com/YiCheng0608/stock-lab/issues/555)）：前四個端點的資料集都登錄在 data.gov.tw（[11370](https://data.gov.tw/dataset/11370)、[11856](https://data.gov.tw/dataset/11856)、[11387](https://data.gov.tw/dataset/11387)、[11633](https://data.gov.tw/dataset/11633)，政府資料開放授權條款第1版）。OpenAPI 有內容相同的端點：`tpex_mainboard_daily_close_quotes`、`tpex_3insti_daily_trading`、`tpex_mainboard_margin_balance`、`tpex_exright_daily`。2026-11-06 的日行情、法人、融資，全部列逐欄比對都一致；OpenAPI 的法人檔少了自營商自行買賣與避險明細，collector 沒有讀這些欄。
  - 上櫃淨值比 `peQryDate`（[#1074](https://github.com/YiCheng0608/stock-lab/issues/1074)）也登錄在 data.gov.tw：[11373 上櫃股票個股本益比、殖利率、股價淨值比](https://data.gov.tw/dataset/11373)（`A45020000D-000081`，政府資料開放授權條款第1版、免費；下載網址是舊版 CSV `web/stock/aftertrading/peratio_analysis/pera_result.php?l=zh-tw&o=data`，`resourceRequestParameters` 空白），OpenAPI 對應 `tpex_mainboard_peratio_analysis`。2026-11-27 以 `https://data.gov.tw/api/v2/rest/dataset/11373` 查。
  - 借券與當沖（[#1085](https://github.com/YiCheng0608/stock-lab/issues/1085)，2026-11-27 以 data.gov.tw 的 `POST https://data.gov.tw/api/front/dataset/list` 全文搜尋「上櫃 借券」「上櫃 當沖」查，2 個請求）：上櫃借券 `margin/sbl` 的內容登錄為 [11632 上櫃股票融券借券賣出餘額](https://data.gov.tw/dataset/11632)（政府資料開放授權條款第1版、免費；下載網址是舊版 CSV `web/stock/margin_trading/margin_sbl/margin_sbl_result.php?l=zh-tw&o=data`），OpenAPI 對應 `tpex_margin_sbl`。上櫃當沖 `intraday/stat` 的**逐檔成交量值沒有登錄**：只有全市場統計 [11627](https://data.gov.tw/dataset/11627)（OpenAPI `tpex_intraday_trading_statistics`）與標的名單 [137680](https://data.gov.tw/dataset/137680)（`tpex_securities`），照 #1085 決定仍走網站端點；研究 DB 回補與 daily（#1616）都請求它。
  - 上櫃外資持股 `insti/qfii`（[#1117](https://github.com/YiCheng0608/stock-lab/issues/1117)）登錄在 data.gov.tw：[20214 上櫃僑外資及陸資持股比例排行表](https://data.gov.tw/dataset/20214)（`A45020000D-000370`，政府資料開放授權條款第1版、免費、每日更新；下載網址是舊版 CSV `web/stock/3insti/qfii/qfii_result.php?l=zh-tw&o=data`，`resourceRequestParameters` 空白），OpenAPI 對應 `tpex_3insti_qfii`（沒有日期參數）。2026-11-28 以 `https://data.gov.tw/api/v2/rest/dataset/20214` 查。這個舊版 CSV 加 `d=107/07/02` 回得出 2018-07-02 的全表（和 JSON 同日同列數，1 個請求），是下一點的例外；回補仍用 JSON 端點（有日期可核對），不換端點。
  - 限制：OpenAPI 與 data.gov.tw 的下載都只有最新一天、不能指定日期。所以漏日補抓、回補與除權息回補，沒有開放授權的替代來源。
  - 決定（[#555](https://github.com/YiCheng0608/stock-lab/issues/555#issuecomment-6720477492)，2026-11-08）：當天的日行情、法人、融資改抓 OpenAPI，collector 的切換另開任務，切換前 daily 仍讀網站端點；catchup、`backfill`、`corporate-actions sync` 照舊走網站端點，只在漏日或手動回補時發出。
- MOPS 舊站 `mopsov.twse.com.tw` 有部分伺服器只接受 RSA 金鑰交換，Python 預設的 TLS 設定在握手時就被拒（2026-11-30 起）。所以程式連這個 host 時，在預設 cipher 之外加上 `AES256-GCM-SHA384`、`AES128-GCM-SHA256`，最低 TLS 1.2，憑證與主機名稱照常驗證（`sources.RSA_KEY_EXCHANGE_HOSTS`，[#1188](https://github.com/YiCheng0608/stock-lab/issues/1188)）。
- 各端點的數字 rate limit、精確發布時間、逐筆首次可得時間、修訂／撤回紀錄與停用通知都未公開；一次 HTTP 200、今日的 payload 形狀或名稱含「history」都不能證明歷史可重建。
- TWSE 的 [A05 付費商品](https://eshop.twse.com.tw/zh/product/detail/cfec9a1470e448ec91bfde006db361e8) 不是本專案資料來源。

## 各來源最早可得

2026-11-14 以少量請求實測各端點最早回得出資料的日子（[#692 AC-1](https://github.com/YiCheng0608/stock-lab/issues/692#issuecomment-6873790108)，59 個請求、同 host 間隔 3.5 秒）；淨值比與發行股數 4 列是 2026-11-27 的實測（[#1074 回報](https://github.com/YiCheng0608/stock-lab/issues/1074#issuecomment-7205579479)，45 個請求，同樣的間隔）；借券賣出與當沖 4 列是 2026-11-27 的實測（[#1085 回報](https://github.com/YiCheng0608/stock-lab/issues/1085#issuecomment-7208492301)，62 個請求，同樣的間隔）；季報上傳時間 1 列是 2026-11-27 的實測（[#1096 回報](https://github.com/YiCheng0608/stock-lab/issues/1096#issuecomment-7211851841)與[提問](https://github.com/YiCheng0608/stock-lab/issues/1096#issuecomment-7212826604)，`doc.twse.com.tw` 356 個請求，間隔 3.5～6 秒）；注意與處置 4 列也是 2026-11-27 的實測（[#1086 回報](https://github.com/YiCheng0608/stock-lab/issues/1086#issuecomment-7208497574)，39 個請求，同 host 間隔 3.5 秒）；外資持股 2 列是 2026-11-28 的實測（[#1117 回報](https://github.com/YiCheng0608/stock-lab/issues/1117#issuecomment-7230080923)，上市讀已存的 raw、0 個請求，上櫃 `insti/qfii` 18 個請求，同 host 間隔 3.5 秒）；內部人持股、設質與轉讓申報 3 列是 2026-11-28 的實測（[#1129 回報](https://github.com/YiCheng0608/stock-lab/issues/1129#issuecomment-7233000370)，官方請求 95 個，同 host 間隔 3.5 秒）；富櫃50 成分股 1 列是 2026-11-28 的實測（[#1130 回報](https://github.com/YiCheng0608/stock-lab/issues/1130#issuecomment-7233164427)，請求 103 個，其中 `indexInfo/r50` 8 個，同 host 間隔 3.5 秒）；臺灣50、中型100 成分股調整 1 列是同一次實測（TIP 兩個 host 78 個請求，同 host 間隔 3.5 秒）。投信基金持股 2 列是 2026-12-06 的實測（[#1308 回報](https://github.com/YiCheng0608/stock-lab/issues/1308#issuecomment-7445893982)，`www.sitca.org.tw` 53 個請求，同 host 間隔 3.5 秒）。減資條件 1 列是 2026-12-06 的實測（[#1319 回報](https://github.com/YiCheng0608/stock-lab/issues/1319#issuecomment-7452957149)，`TWTAVUDetail` 11 個請求，同 host 間隔 3.6 秒）。借券費率 2 列與董監持股不足 2 列是 2026-12-06 的實測（[#1326 回報](https://github.com/YiCheng0608/stock-lab/issues/1326#issuecomment-7460007447)，全部 88 個請求，其中 `t13sa710`／`TWTBCU` 11 個、`siis` 8 個，同 host 間隔 3.6 秒）。面額變更停止買賣 2 列是 2026-12-07 的實測（[#1346 回報](https://github.com/YiCheng0608/stock-lab/issues/1346#issuecomment-7477458428)，全部 40 個請求，同 host 間隔 3.6 秒）。期交所期貨、選擇權每日行情與大額交易人 5 列是 2026-12-06 的實測（[#1315 回報](https://github.com/YiCheng0608/stock-lab/issues/1315#issuecomment-7452046481)，`www.taifex.com.tw` 53 個請求，同 host 間隔 3.5 秒）。融資成數 2 列與證商／證金借券餘額 1 列是 2026-12-08 的實測（[#1369 回報](https://github.com/YiCheng0608/stock-lab/issues/1369#issuecomment-7505675776)，全部 56 個請求，其中 `BFIB9U` 14 個（含 1 個 504）、`TWT72U` 20 個，同 host 間隔 3.6 秒；上櫃讀研究 DB 已存的備註，0 個請求）。鉅額、權證、零股、盤後定價、興櫃 7 列是 2026-12-10 的實測（[#1428 回報](https://github.com/YiCheng0608/stock-lab/issues/1428#issuecomment-7572003319)，全部 141 個請求，其中 `www.twse.com.tw` 94 個、FinMind 13 個，同 host 間隔 3.6 秒；上櫃權證讀研究 DB 已存的 raw，0 個請求）。公司治理評鑑、董監酬金、員工酬勞、員工福利、ESG、XBRL 薪酬 6 列是 2026-12-10 的實測（[#1430 回報](https://github.com/YiCheng0608/stock-lab/issues/1430#issuecomment-7572752599)，全部 80 個請求，其中 `mopsov.twse.com.tw` 49 個、`cgc.twse.com.tw` 19 個，同 host 間隔 3.6 秒；XBRL 讀研究 volume 已存的整包，0 個請求）。產業關聯表、專利公報 2 列是 2026-12-10 的實測（[#1450 回報](https://github.com/YiCheng0608/stock-lab/issues/1450#issuecomment-7580317417)，全部 59 個請求，其中 `ftp.tipo.gov.tw` 19 個（含 3 個連線失敗或只讀憑證）、`www.stat.gov.tw` 與 `ws.dgbas.gov.tw` 10 個，同 host 間隔 3.6 秒）。季報的轉投資、赴大陸投資與文字段，外銷訂單與工業生產，財政部進出口 3 列是 2026-12-10 的實測（[#1458 回報 7591263387](https://github.com/YiCheng0608/stock-lab/issues/1458#issuecomment-7591263387)，全部 39 個請求，其中 `data.gov.tw` 9 個、`service.moea.gov.tw` 5 個、`web02.mof.gov.tw` 3 個，同 host 間隔 3.6 秒；XBRL 讀研究 volume 已存的整包，0 個請求）。職類別薪資調查 1 列是 2026-12-11 的實測（[#1483 回報 7605214152](https://github.com/YiCheng0608/stock-lab/issues/1483#issuecomment-7605214152)，全部 43 個請求，其中 `statdb.mol.gov.tw` 20 個（10 個是不存在的檔回 403）、`pswst.mol.gov.tw` 6 個，同 host 間隔 3.6 秒）；同一列 102～105、109～114 年的端點是 2026-12-11 回補單的實測（[#1487 回報 7606368510](https://github.com/YiCheng0608/stock-lab/issues/1487#issuecomment-7606368510)，含試跑全部 206 個請求，`statdb.mol.gov.tw` 間隔 3.7 秒）。商標註冊案公報 1 列是 2026-12-12 的實測（[#1549 回報 7644961006](https://github.com/YiCheng0608/stock-lab/issues/1549#issuecomment-7644961006)，全部 22 個請求，其中 `cloud.tipo.gov.tw` 16 個、`ftp.tipo.gov.tw` 0 個，同 host 間隔 3.6 秒）。原物料與能源價格 2 列是 2026-12-12 的實測（[#1555 回報 7646316061](https://github.com/YiCheng0608/stock-lab/issues/1555#issuecomment-7646316061)，資料來源全部 42 個請求，其中 `www.eia.gov` 6 個、`ws.dgbas.gov.tw` 4 個，同 host 間隔 3.6 秒）。美國核准專利 1 列是 2026-12-18 的實測（[#1641 回報 7838978514](https://github.com/YiCheng0608/stock-lab/issues/1641#issuecomment-7838978514)，全部 18 個請求，其中 `zenodo.org` 8 個（3 個是只取開頭 20～40 MB 的 Range），同 host 間隔 ≥ 3.6 秒）。正式 DB 的個股歷史從 2024-09-30 起；更早的歷史只補進獨立的[研究 DB](ops/RESEARCH_DB.md)（#692 決定）。

| 資料 | 端點 | 最早可得 | 更早時的回應 | 回補路徑怎麼處理更早的日子 |
| --- | --- | --- | --- | --- |
| 上市日行情、TAIEX 收盤 | `MI_INDEX` | 2004-02-11 | `stat`「查詢日期小於93年2月11日」 | `backfill --start-date` 早於這天就拒絕、不發請求（`sources.TWSE_QUOTES_FIRST_DATE`）。2008-12-31 以前的 `MI_INDEX` 只有「大盤統計資訊」與「每日收盤行情」，沒有「價格指數」表（2009-01-05 起才有，`TWSE_MI_INDEX_TAIEX_FIRST_DATE`）：那些日子的 TAIEX 收盤改取 `MI_5MINS_HIST` 月報（每月 1 個請求），寫成同樣的收盤列（`twse_index`），raw 指向月報，交易日基準照[TAIEX 交易日基準](#taiex-交易日基準)核實。價格指數表的加權指數列名以「發行量加權股價指數」為主，2019-04-29 是「加權股價指數」；兩個名稱都接受，完全比對（`sources.TWSE_INDEX_NAMES`，#764） |
| 上市三大法人 | `T86` | 2012-05-02 | `stat`「查詢日期小於101年05月02日」 | 不請求，籌碼列只有融資組；run metadata 的 `feed_sources.TWSE.not_published.institutional` 記日期，不記 warning。較舊的版面沒有外資自營商欄（2012-05-02 實測如此，2014-11-28 已是現行版面，改版日沒有實測），外資取「外資買賣超股數」（當時的外資口徑，含後來分出的外資自營商）；parser 依欄名判斷版面，現行版面不改讀這欄 |
| 上市融資融券 | `MI_MARGN` | 不晚於 2004-02-11 | — | 照常請求 |
| 上市除權息 | `TWT49U`（含權的列另查 `TWT49UDetail`） | 2003-05-05；`TWT49UDetail` 2005-01-25 起 | `stat`「查詢開始日期小於92年5月5日」；明細 `stat`「無相關資料」 | `corporate-actions sync` 的起日夾到這天。早於 2005-01-25 的含權列沒有明細，照樣寫入，欄位留空、以參考價還原（`sources.TWSE_ACTION_DETAIL_FIRST_DATE`，見[除權息回補](#除權息回補)，#821） |
| 上市減資停止買賣 | `TWTAUU` | 2011-01-01 | `stat`「查詢開始日期小於100年1月1日」 | `trading-halts` 的起日夾到這天，輸出 `not_published_before` |
| 加權指數日 K | `MI_5MINS_HIST`＋`FMTQIK` | 不晚於 2004-02 | — | `index-bars backfill`，研究 DB 以 `STOCK_INDEX_HISTORY_START` 放寬下限 |
| 上櫃日行情 | `dailyQuotes` | 2007-04-23 | `stat ok` 但「上櫃家數: 0家」的空表（2006-12-29、2007-01-02） | 不請求，也不記成休市（空表在這天以前不是 no-data 證據）；`feed_sources.TPEx.not_published.quotes`。2007-04-23～2011-11-11 的舊版面在沒有一般交易時，開、收、高、低四個價格欄填 `0.00`，不是 `---`；這種列算[官方無成交日](#官方無成交日)，不是收盤價 0 的日線（#819） |
| 上櫃三大法人 | `insti/dailyTrade` | 2014-12-01 | 空表（2014-11-28、07-01，2010～2014 各年 1 月） | 不請求，籌碼列只有融資組；`feed_sources.TPEx.not_published.institutional`。起始時的版面是 16 欄（外資及陸資淨買、投信淨買、自營淨買、三大法人買賣超，沒有外資自營商欄），而且 2014～2015 的回應第一張表是空的、明細在第二張「三大法人買賣明細資訊」；parser 依欄名認這個版面（`TPEX_INSTITUTIONAL_LEGACY_FIELDS`），欄名不同就不讀 |
| 上櫃三大法人，2014-12-01 以前（非官方） | FinMind `TaiwanStockInstitutionalInvestorsBuySell`（一次一檔） | 上櫃 2005-01-03（抽 4 檔）；只收 2007-04-23～2014-11-28 | 沒有列 | 只進研究 DB 的另一張表，不補官方欄位，見[上櫃三大法人早年](#上櫃三大法人早年finmind) |
| 上櫃融資融券 | `margin/balance` | 不晚於 2007-01-02 | — | 照常請求 |
| 上市調整成數（融資成數） | `BFIB9U` | 2011 年起有起訖日（頁面寫「自民國103年4月18日起開始提供」；2011 年 366 筆中 353 筆有日期，最早起日 2010-12-23） | 2009、2010 年 `stat OK`，列只有代號與原因、日期與成數全空白；2005 年整年回 HTTP 504 | 已回補研究 DB（[#1374](https://github.com/YiCheng0608/stock-lab/issues/1374)，`margin_ratio_adjustments`，`source=twse_bfib9u`），一季 1 個請求；2026-12-08 回補 2011Q1～2026Q4 共 64 季、5,626 列（[讀回 7522447415](https://github.com/YiCheng0608/stock-lab/issues/1374#issuecomment-7522447415)，[融資成數](#融資成數)、[RESEARCH_DB](ops/RESEARCH_DB.md#各股融資成數調整1374)） |
| 上櫃調整成數（融資表備註） | 已存的 `margin/balance` raw（研究 DB `margin_lists.members_json`） | 2007-06-01 起有調整註記（`$`，不知幾成）；2011-01-14 起有融資降幾成；2014-04-18 起融資、融券兩位數 | 2007-04-23～05-31 備註全是 `0` | 已回補研究 DB（[#1374](https://github.com/YiCheng0608/stock-lab/issues/1374)，`margin_ratio_adjustments`，`source=tpex_margin_note`），0 個請求；2026-12-08 回補清單 2007-06-04～2026-11-13、10,235 段（[讀回 7522447415](https://github.com/YiCheng0608/stock-lab/issues/1374#issuecomment-7522447415)）；OpenAPI 與網站 `margin/adjust` 忽略日期，不能回溯（[融資成數](#融資成數)、[RESEARCH_DB](ops/RESEARCH_DB.md#各股融資成數調整1374)） |
| 證商／證金營業處所借券餘額 | `TWT72U`（`selectType=NLB`） | 2008-05-02（22 檔；頁面寫的 2004-11-22 是證交所借券系統） | 「很抱歉，沒有符合條件的資料!」（2008-04-01、2008-01-02、2006-01-03、2004-11-22） | 不收（[評估過暫不收的來源](#評估過暫不收的來源)） |
| 上市鉅額交易（單一證券） | `BFIAUU`（`selectType=S`） | 2005-04-04（頁面「本資訊自民國94年04月04日起開始提供」；當天 0 列） | `stat`「查詢日期小於094年04月04日」（2005-04-01） | 已收（研究 DB `block_trades`，[鉅額交易](#鉅額交易)、[#1436](https://github.com/YiCheng0608/stock-lab/issues/1436)）；正式 DB 只有空表 |
| 上櫃權證的逐檔成交與標的 | 已存的 `dailyQuotes` raw 的權證列 | 同上櫃日行情 2007-04-23；名稱含標的 2016-07 起（2016-07-15 10%、2017-01 起 90%～97% 對得到） | 2016-06 以前名稱沒有標的 | 已收（研究 DB `warrants`、`warrant_underlying_daily`，[權證](#權證)、[#1443](https://github.com/YiCheng0608/stock-lab/issues/1443)），0 個行情請求；正式 DB 只有空表 |
| 上市權證的逐檔成交 | `MI_INDEX`（`type=ALL`／`0999*`） | 不晚於 2004-02-11 | — | 不收：舊頁名稱是今天的，認不出標的（[評估過暫不收的來源](#評估過暫不收的來源)） |
| 上市盤後零股 | `TWT53U` | 2004-12-24；筆數、金額、最後揭示買賣價 2005-12-20 起 | `stat`「查詢日期小於93年12月24日」（2004-12-23） | 不收（[評估過暫不收的來源](#評估過暫不收的來源)） |
| 上市盤中零股 | `TWTC7U` | 2020-10-26（盤中零股開始日） | `stat`「查詢日期小於109年10月26日」（2020-10-23） | 不收（同上） |
| 上市盤後定價 | `BFT41U` | 2004-12-24 | `stat`「查詢日期小於93年12月24日」（2004-12-23） | 不收（同上） |
| 興櫃股日價 | FinMind `TaiwanStockPrice`（一次一檔） | 約 2007-01（3118 2007-01-02 起有；2006-09、2003-01 轉上櫃的 3128、6223 轉上櫃前 0 天） | 0 列 | 不收（同上）；2024-04 以前撤銷的查不到代號（倖存者） |
| 上櫃除權息 | `exDailyQ` | 2007-12（2004-02～04、2006-04、2007-04、07、10、11 實測都是空表，#821） | 空表 | 照常逐月請求；空月份不寫。上櫃日線 2007-04-23～2007-11-30 因此沒有除權息事件（研究 DB 的限制） |
| 上櫃減資停止買賣 | `revivt` | 2013 年 | 2012 年整年空表 | `trading-halts` 的起日夾到 2013-01-01 |
| 上市面額變更停止買賣 | `TWTB8U` | 2019 年（頁面的日期選單從 2019 起，第一列是 2020-08-17 恢復的 8070） | 2010-01-01～2018-12-31 回 `stat=OK`、0 列 | 收進 `trading_halts`（`twse_twtb8u`，[#1349](https://github.com/YiCheng0608/stock-lab/issues/1349)），[面額變更停止買賣](#面額變更停止買賣) |
| 上櫃面額變更停止買賣 | `pvChgRslt` | 2019-09-09（頁面的 `data-start`，就是 6548 第一次的恢復日） | 2010-01-01～2019-09-08 空表 | 收進 `trading_halts`（`tpex_pvchgrslt`，#1349），同上 |
| 上市減資條件（每仟股換發新股、每股退還） | `TWTAVUDetail`（參數取 `TWTAUU` 的「詳細資料」） | 同 `TWTAUU`：2011-01（抽 2011、2016、2023 年 10 列，含 4 檔下市股，都查得到） | — | 只回補研究 DB 的 `capital_reduction_terms`（`reduction-terms backfill`，[減資條件](#減資條件)）；上櫃的換發股數與每股退還已在 `revivt` 的「詳細資料」裡，0 個請求 |
| 櫃買指數日 K | `inx`＋`tradingIndex` | 不晚於 2007-01 | — | 同加權指數 |
| TPEx 停復牌 | OpenAPI `tpex_spendi_history` | 只有今年（2026-11-14 查到 365 列，暫停日 1150109～1151113） | — | 不能回補 |
| 休市表 | 網站 `holidaySchedule` | 2021 年 | `total 0`（2020） | 2020 年以前的申報期限只順延週末 |
| 重大訊息清單 | MOPS `t05st02` | 不晚於 2004-02-11 | — | 研究 DB 先不補（#692 決定） |
| 月營收 | MOPS `t21sc03` | 2013-01（民國 102）起與現行格式相同 | 2012 年以前的頁面標題沒有市場別、沒有國內／國外合計，`monthly_revenue` 整頁拒收；口徑是個別營收，2013 年起是 IFRS 合併營收 | 不補 2012 年以前（#692 決定） |
| 季度財報 | MOPS `t163sb04` | 2013Q1（IFRS） | 2012Q4 回沒有表格的頁面 | 不補 2012 年以前（#692 決定） |
| 季度 EPS（下市股） | MOPS 季度 XBRL 整包 `tifrs-<年>Q<季>.zip` | 2013Q1 | MOPS 提供：2013Q1～2024Q3 都有（2019Q1 起是 inline `.html`），2024Q4、2025Q2 也有（2026-11-27 探測，[#1078](https://github.com/YiCheng0608/stock-lab/issues/1078)） | 研究 DB 收到 2024Q3，只補下市、轉板標的（[#781](https://github.com/YiCheng0608/stock-lab/issues/781)） |
| 季度資產負債表、現金流量表 | 同上 | 2013Q1 | MOPS 提供：同上 | 研究 DB 還沒收（[整包的資產負債表與現金流量表](#整包的資產負債表與現金流量表)） |
| 季報的應付所得稅、應付帳款、應付票據、應收票據 | 同上（研究 volume 已存的整包） | 2013Q1 | — | 已加欄（0066，[#1381](https://github.com/YiCheng0608/stock-lab/issues/1381)），研究 DB 已重讀（2026-12-09，[讀回 7525154198](https://github.com/YiCheng0608/stock-lab/issues/1381#issuecomment-7525154198)），0 個請求（[整包的資產負債表與現金流量表](#整包的資產負債表與現金流量表)的「營運資金逐科」） |
| 季報的合約負債（流動、非流動）與預收款項 | 同上（研究 volume 已存的整包） | 預收款項 2013Q1（一般、證券、其他格式 2018Q1 起改報 `CurrentAdvances`）；合約負債 2018Q1 | — | 已加欄（0073，[#1456](https://github.com/YiCheng0608/stock-lab/issues/1456)），研究 DB 已補（2026-12-11，run 89493），0 個請求（[合約負債與預收款項](#整包的資產負債表與現金流量表)） |
| 季報的不動產、廠房及設備與投資性不動產（合計） | 同上（研究 volume 已存的整包） | 2013Q1，每季都有 | — | 已加欄（0074，[#1463](https://github.com/YiCheng0608/stock-lab/issues/1463)），研究 DB 已補（2026-12-11，和 #1456 同一次重讀 run 89493；讀回見 #1463），0 個請求（[不動產持有](#整包的資產負債表與現金流量表)） |
| 季報的轉投資事業表、赴大陸投資表、13 個文字段（含下市股） | 同上（研究 volume 已存的整包） | 2013Q1，每季都有；文字段的關係人交易 2014Q4、其他事項段 2016Q4 起才普遍 | — | 已建表（0075，[#1466](https://github.com/YiCheng0608/stock-lab/issues/1466)），研究 DB 已回補 2013Q4～2025Q4 的第四季（2026-12-12；研究候選清單 [#1314](https://github.com/YiCheng0608/stock-lab/issues/1314) 第 49 項，[#1458 決定 7591638840](https://github.com/YiCheng0608/stock-lab/issues/1458#issuecomment-7591638840)），0 個請求（[轉投資、赴大陸投資與文字段](#整包的資產負債表與現金流量表)） |
| 上市股價淨值比 | `BWIBBU_d` | 2005-09-02 | `stat`「查詢日期小於94年9月2日，請重新查詢!」（2004-02-11、2005-09-01） | [#1075](https://github.com/YiCheng0608/stock-lab/issues/1075) 已回補到研究 DB；早於這天不請求。研究 DB 的上市日線 2004-02-11～2005-09-01 沒有淨值比（[股價淨值比與發行股數](#股價淨值比與發行股數)） |
| 上市發行股數 | `MI_QFIIS` | 不晚於 2004-02-11 | — | #1075 已回補到研究 DB：研究 DB 第一個上市交易日 2004-02-11 起每天都有回應 |
| 上市外資持股 | `MI_QFIIS` | 2004-02-11（說明頁：「本資訊自民國93年2月11日起提供」） | — | [#1121](https://github.com/YiCheng0608/stock-lab/issues/1121) 已回補到研究 DB（[實測](ops/RESEARCH_DB.md#外資持股1121)）；0 個請求，重讀 #1075 已存的 raw，5,602 天全部 `success`。2009-04-30 以前是「外資」舊版面（[外資持股](#外資持股)） |
| 上櫃外資持股 | `insti/qfii` | 2007-05-10 | `stat ok`、`totalCount 0` 的空表（2007-05-09、04-30、04-23，2004-02-11） | #1121 已回補到研究 DB（[實測](ops/RESEARCH_DB.md#外資持股1121)），4,796 天全部 `success`；早於這天不請求。上櫃日線 2007-04-23～05-09 的 12 個交易日沒有外資持股 |
| 上櫃股價淨值比 | `peQryDate` | 2007-01-02 | `totalCount 0` 的空表（2006-12-29、12-22、12-15、12-01、10-02、07-03、01-02，2005、2004、2003、2000 各 1 天） | #1075 已回補到研究 DB；上櫃日線 2007-04-23 起，只抓這段 |
| 上櫃發行股數 | `dailyQuotes` 的「發行股數」欄（OpenAPI `Capitals`） | 同上櫃日行情：2007-04-23 | — | 0 個請求，從已存的 raw 重讀（#1075 已回補） |
| 官方成交筆數 | 日行情的「成交筆數」欄（`MI_INDEX`、`dailyQuotes`；OpenAPI `Transaction`、`TransactionNumber`） | 同日行情：上市 2004-02-11、上櫃 2007-04-23 | — | 0 個請求，研究 DB 以 `trade-count reread` 從已存的 raw 重讀（[官方成交筆數](#官方成交筆數)、[#1094](https://github.com/YiCheng0608/stock-lab/issues/1094)） |
| 上市借券賣出 | `TWT93U` | 2005-07-01 | `stat`「查詢日期小於94年7月1日，請重新查詢!」（2004-02-11、2005-06-30） | [#1089](https://github.com/YiCheng0608/stock-lab/issues/1089) 已回補到研究 DB（2026-11-29）：到 2026-11-13，4,806,065 列，跑法見 [RESEARCH_DB](ops/RESEARCH_DB.md#借券賣出與當沖1089)；早於這天不請求。2012-03-16 以前是舊版面（[借券賣出與當沖](#借券賣出與當沖)） |
| 上櫃借券賣出 | `margin/sbl` | 2012-10-02 | `stat ok`、`data` 空表（2012-10-01、07-02、01-02，2011-07-01、2010-07-01、2008-07-01、2007-04-23） | #1089 已回補到研究 DB：2,436,319 列；早於這天不請求 |
| 上市當沖 | `TWTB4U` | 2014-01-06（現股當沖開放日） | `stat`「查詢日期小於103年1月6日，請重新查詢!」（2014-01-03） | #1089 已回補到研究 DB：2,731,987 列；更早沒有現股當沖，是制度本身 |
| 上櫃當沖 | `intraday/stat` | 2014-01-06 | `stat ok`、兩張表都是空的（2014-01-03） | #1089 已回補到研究 DB：1,792,973 列；同上 |
| 借券成交明細與費率（證交所借券系統，含上櫃股） | `t13sa710` | 2004-11-22（頁面：「本資訊自民國93年11月22日起提供」；2004-11-22～12-31 一次回 182 列） | 沒有往更早查 | [#1328](https://github.com/YiCheng0608/stock-lab/issues/1328) 的回補命令只寫研究 DB（`securities_lending_trades`），研究 DB 已回補（2026-12-07）：2004-11～2026-11，1,616,390 列，跑法與實跑見 [RESEARCH_DB](ops/RESEARCH_DB.md#借券成交明細與費率1328)（[借券費率](#借券費率)） |
| 議借費率異動 | `TWTBCU` | 成交日 2016-09-30（頁面寫「自103年06月30日起提供」，但 #1328 實跑 2014-06～2016-08 都是 `stat OK`、0 列） | 2014-05：`stat OK`、0 列（2026-12-07 實測） | 同上（`securities_lending_fee_changes`，472,773 列）；`t13sa710` 的 `**` 也從 2016-09-30 起，標 `**` 的列都有異動 |
| 季報的上傳時間（含下市股） | TWSE 電子書 `t57sb01` | 不晚於 2001（2330 民國 90 年有表；更早沒有實測） | — | [#1100](https://github.com/YiCheng0608/stock-lab/issues/1100) 已回補到研究 DB（2026-11-30），[#1175](https://github.com/YiCheng0608/stock-lab/issues/1175) 補寫（2026-12-03）：period_end 2013-03-31～2026-09-30，153,357 列，跑法見 [RESEARCH_DB](ops/RESEARCH_DB.md#季報的實際上傳時間1100)；只收 2013 年起，2012 年以前是舊版面（「母公司財報」、`.doc`），不收（[季報的實際上傳時間](#季報的實際上傳時間)） |
| 上市注意股票 | `announcement/notice` | 2001-01-02 | `stat OK`、0 列（查 2000 全年） | [#1090](https://github.com/YiCheng0608/stock-lab/issues/1090) 已回補到研究 DB（2026-11-30）：2001-01～2026-10，55,413 列，每月 1 個請求（[注意股票與處置股票](#注意股票與處置股票)） |
| 上市處置股票 | `announcement/punish` | 2001-01-02（公布日） | `stat OK`、0 列（查 1999～2000） | #1090 已回補到研究 DB：公布日 2001-01-02～2026-10-29，3,631 列 |
| 上櫃注意股票 | `bulletin/attention` | 2002-02-01 | `stat ok`、0 列（查 2000-01～2002-01） | #1090 已回補到研究 DB：2002-02～2026-10，50,688 列 |
| 上櫃處置股票 | `bulletin/disposal` | 2003-09-01（「本日無處置資料」佔位列的起點；第一則處置 2003-09-04 公布） | `stat ok`、0 列、沒有佔位列（查 1999-01～2003-08） | #1090 已回補到研究 DB：公布日 2003-09-04～2026-10-30，4,462 列 |
| 內部人持股與增減（月） | `siis` 靜態月報 `IRB110` | 2003-08（資料年月 9208；上市、上櫃都是） | HTTP 404（上市 2003-07、2003-01、2002-06、2001-01，上櫃 2003-07） | #1133 已回補到研究 DB：資料年月 2003-08～2026-10，558 份全部讀得懂、0 個 404；有日線的 2004-02 起寫入 398,011 列（含 [#1191](https://github.com/YiCheng0608/stock-lab/issues/1191) 補的 6741 66 列；[內部人持股、設質與轉讓申報](#內部人持股設質與轉讓申報)） |
| 內部人設質（月） | `siis` 靜態月報 `IRB130` | 2003-08 | HTTP 404（上市 2003-07） | 同上，398,011 列 |
| 董監持股不足法定成數（月） | `siis` 靜態月報 `IRB100` | 2003-08（上市資料年月 9208，資料日期 92/09/26；上櫃 9208 也有，資料日期 92/09/30） | HTTP 404（上市 2003-07） | #1330 已回補到研究 DB `director_shortfall_monthly`（2026-12-08）：資料年月 2003-08～2026-10；#1330 讀不懂的 7 份（`IRB100` 6、`IRB210` 1）已由 #1364 以 `--reapply`（0 個請求）補進，之後 `IRB100` 上市 6,002／上櫃 8,610 列、`IRB210` 上市 4,073／上櫃 6,095 列，見 [RESEARCH_DB](ops/RESEARCH_DB.md#董監持股不足法定成數1330)（[董監持股不足法定成數](#董監持股不足法定成數)） |
| 董監持股不足連續 3 個月以上（月） | `siis` 靜態月報 `IRB210` | 2008-10（上市、上櫃資料年月 9710 都有；#1330 實跑確認 2003-08～2008-09 兩市都 404） | HTTP 404 | 同上（`IRB210` 10,136 列） |
| 內部人轉讓事前申報 | MOPS `ajax_t56sb21` | 2002-08-01（上市、上櫃都是）；股數欄 2003-05 起才有值 | 「無持股轉讓之情形」（查 2001 全年） | #1133 已回補到研究 DB：2002-01～2026-12 每市場每月 1 個請求（[#1176](https://github.com/YiCheng0608/stock-lab/issues/1176)），申報日 2004-02-02～2026-11-30 寫入 60,483 列。2002-08～2003-04 的佔位 0 存 NULL |
| 富櫃50 每日成分股 | `indexInfo/r50`（`type=cnst`） | 2010-04-30（頁面：「本資訊自民國99年4月30日起開始提供」） | `stat ok`、`totalCount 0` 的空表（2010-04-29） | 回補單還沒做；早於這天不請求。指數基期 2008-12-31，2009-01～2010-04-29 的名單拿不到（[富櫃50 成分股](#富櫃50-成分股)） |
| 臺灣50、臺灣中型100 成分股調整 | TIP「技術通知」中文清單＋每份公告 `/tw` 檔 | 臺灣50：2003-01-09（第一次定審；指數 2002-10-29 發布，清單最早一則是 2002-11-07 的候補名單）；中型100：2005-01-13（第一份標題改成「臺灣指數系列」的定審，2005 年以前沒有逐份打開看） | 2002 年清單只有 4 則「其他」（候補名單、金控股份轉換），沒有定審 | `valuation backfill --feed tip-notices` 從 2002 年的清單起請求；沒有中型100 段的舊公告只寫臺灣50（[臺灣50、臺灣中型100 成分股調整](#臺灣50臺灣中型100-成分股調整)） |
| 投信基金持股（季，占淨資產 1% 以上） | SITCA `IN2630` | 2021-12（2026-12-06 下拉最舊的一季；只留約 5 年，每加一季就刪最舊一季，最舊的一期會往後移） | 下拉以外的期別回 404（伺服器錯誤導向） | 只回補下拉裡還有的期別；已刪的期別拿不到（[投信基金持股](#投信基金持股)） |
| 投信基金持股（月，前十大） | SITCA `IN2629` | 2021-10（2026-12-06 下拉最舊的一個月；同上，滾動刪除） | 下拉以外的月份（試 2016-10）回 404 | 同上 |
| 股利與減資的董事會決議公告（含下市股） | 已存的 MOPS `t05st02` raw | 研究 volume 已存 2004-02-01 起；主旨從 2013 年起統一成「董事會決議股利分派」，之前是自由格式 | — | 0 個請求，重讀已存的 raw；研究 DB 已回補到 2026-11-13（[股利與減資的董事會決議](#股利與減資的董事會決議)） |
| 期貨每日行情（全部商品） | 期交所網站 `futDataDown` 年度檔（`down_type=2`） | 1998-07-21（年度下拉 1998～2025；1998 年只有 TX） | 下拉沒有更早的年度 | #1333 回補研究 DB（`taifex-daily backfill`，[RESEARCH_DB](ops/RESEARCH_DB.md#期交所期貨選擇權每日行情1333)），實跑待部署；正式 DB 不收 |
| 股票期貨（逐檔） | 同上 | 2010-01-25（股票期貨上市日） | — | 同上；2010 年只有 39 檔股票 |
| 臺指選擇權、P/C 比 | `optDataDown` 年度檔（P/C 比另有 `dlPcRatioDown`，一次一個月） | 2001-12-24（臺指選擇權上市日） | 年度下拉 2001～2025 | 同上；P/C 比從每日行情的 TXO 列自己加總，不另抓 `dlPcRatioDown` |
| 個股選擇權 | `optDataDown` 年度檔 | 2003-01-20 | — | 同上；2003-01～2004-06 是舊代號（`AAO`…），只有同前兩碼的名稱在大額交易人檔（2004-07 起）出現、契約也交易到那時才對得到，其餘留空並列出 |
| 大額交易人未沖銷部位（期貨、選擇權） | `dlLargeTraderFutDown`／`dlLargeTraderOptDown`（一次最多 3 個月） | 2004-07-01；逐檔股票期貨 2010-01-25 起 | 「查無資料」（期貨 1999-01、2004-01～06；選擇權 2002-01、2003-01～03、2004-04～06） | #1333 存 raw、讀商品名稱（契約對標的）；部位由 #1336 從已存的 raw 讀進研究 DB `large_trader_positions`（`taifex-daily large-traders`，0 個請求，[RESEARCH_DB](ops/RESEARCH_DB.md#期交所大額交易人未沖銷部位1336)），實跑待部署；正式 DB 不收 |
| 公司治理評鑑結果（年，含下市股） | 證交所公司治理中心 `cgc.twse.com.tw` 歷屆結果 PDF | 2014 受評年（第 1 屆，2015-04-30 公布，只公布前 20%）；七個級距全部從 2016 受評年（第 3 屆，2017-04-14）起 | 屆別下拉沒有更早的（2014 年起辦理） | **已選定**（#1 [7573363626](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7573363626)）；只回補研究 DB（[#1447](https://github.com/YiCheng0608/stock-lab/issues/1447)，[公司治理評鑑](#公司治理評鑑)） |
| 產業關聯表（年表 63 部門；基本表 100 年 166、105 年 164、110 年 163 部門與各 52／63 部門） | 主計總處 `www.stat.gov.tw` 統計表的年表（ods）；基本表用主計總處的 XML 網址索引，檔案都在 `ws.dgbas.gov.tw` | 年表 2006（民國 95 年）；基本表 2011、2016、2021 | 年表沒有 95 年以前（延長表 98 年起停編）；105、110 年沒有年表（只連 robots.txt 擋的 `Create=1` 頁），用同年基本表的 63 部門表 | **已選定**（#1 [7582403216](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7582403216)）；只回補研究 DB（[產業關聯表](#產業關聯表)，#1453） |
| 專利公告公報（核准案與申請人，含下市公司） | 智慧局 `ftps://ftp.tipo.gov.tw/` 每期 `patent.xml`（`index.xml` 缺公告日、申請日、種類與引證，不用） | 2013-01（卷 40 第 1 期） | 2012 以前只有回溯文字檔，一案一檔 | **已選定**（使用者同意 #1 [7582403216](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7582403216)）；只回補研究 DB，命令與規則見 [RESEARCH_DB](ops/RESEARCH_DB.md#專利公報1522)（[#1522](https://github.com/YiCheng0608/stock-lab/issues/1522)）；TWCA 根憑證 2036-10-31 到期（[專利公報](#專利公報)） |
| 商標註冊案公報（核准註冊案與商標權人，含下市公司） | 智慧局 `ftps://ftp.tipo.gov.tw/` 每期 `RegContent.xml`（期別清單 `cloud.tipo.gov.tw` 的 `bulletin/detail`） | 2011-09（卷 38 第 17 期） | 期別清單沒有更早的；2011-09～2014-07 是 2014-08 事後一次上架 | **已選定**（使用者同意 #1 [7941424857](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7941424857) 第 3 點）；只回補研究 DB，命令與規則見 [RESEARCH_DB](ops/RESEARCH_DB.md#商標公報1748)（[#1748](https://github.com/YiCheng0608/stock-lab/issues/1748)）（[商標公報](#商標公報)） |
| 美國核准專利（權利人與國別、CPC、美國專利之間的引證，含台灣上市櫃與下市公司） | Zenodo record 15783125（PatentsView 最終版）`zenodo.org/api/records/15783125/files/<檔名>/content` | 1976-01（核准年），**凍結到 2024-12-31** | 2025 年以後的版本在 USPTO ODP，要 MyUSPTO 帳號，不用 | **已選定**（使用者同意 #1 [7941424857](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7941424857) 第 3 點）；只回補研究 DB（[美國專利（PatentsView）](#美國專利patentsview)，#1747） |
| 外銷訂單（總額、11 類貨品、地區、海外生產比）與工業生產指數（236 個行業，月） | 經濟部統計處 `service.moea.gov.tw/EE520/opendata/` 的 CSV | 外銷訂單 1984-01（民國 07301）；工業生產指數 1982-01（07101），各行業起點不同 | — | **已選定**（#1 [7941424857](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7941424857)）；只回補研究 DB（#1776，[外銷訂單與工業生產指數](#外銷訂單與工業生產指數)） |
| 進出口貿易值（主要貨品、HS 21 類，月） | 財政部統計處 `web02.mof.gov.tw/njswww/webMain.aspx`（data.gov.tw 8380 出口、8381 進口、8383） | 2001-01（民國 90 年 1 月） | 1981～2000 是另一個資料集（8379，按國別） | **已選定**（#1 [7941424857](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7941424857)）；只回補研究 DB（#1776，[財政部進出口貿易統計](#財政部進出口貿易統計)） |
| 職類別薪資調查（中行業 × 職類的受僱員工人數與薪資，年） | 勞動部 `statdb.mol.gov.tw` 的一表一檔（99～108、110 年，xls／xlsx）與報告 PDF（109、111～114 年） | 99 年 7 月（2010），可得 2011-06 底（次年 6 月最後一個交易日收盤後） | 97、98、95、92 年 403（不存在）；92～95、97～98 年的動態查詢只有大行業 | **已選定**（#1 [7605412766](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7605412766)、[7606238098](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7606238098)）；只回補研究 DB，研究 DB 已補 99～114 年（2026-12-12，[職類別薪資調查](#職類別薪資調查)，#1487） |
| 原油、天然氣現貨價（Brent、WTI、Henry Hub，日） | EIA `www.eia.gov/dnav/pet/hist_xls/RBRTEd.xls`、`RWTCd.xls`，`www.eia.gov/dnav/ng/hist_xls/RNGWHHDd.xls` | WTI 1986-01-02、Brent 1987-05-20、Henry Hub 1997-01-07 | 檔內沒有更早的；Henry Hub 2005～2007 年每年只有 58～194 日 | **已選定**（#1 [7646562862](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7646562862)）；只回補研究 DB，命令與規則見 [RESEARCH_DB](ops/RESEARCH_DB.md#原物料與能源價格1559)（[#1559](https://github.com/YiCheng0608/stock-lab/issues/1559)）；註明「Source: U.S. Energy Information Administration」（[原物料與能源價格](#原物料與能源價格)） |
| 進口物價指數（HS 類、章，月，美元與新台幣計價） | 主計總處 `ws.dgbas.gov.tw` 的 `pr0301a1m.xml`、`pr0302a1m.xml`（data.gov.tw 8240、8241） | 總指數 1981-01；原油 1991-01；72 鋼鐵 1998-01；各項起點不同 | — | **已選定**（現有機構的新用途，#1 [7646562862](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7646562862)）；同上 |
| 董監酬金（年，第二階段實際數，含下市股） | MOPS `ajax_t119sb04` 轉到的靜態檔 `/nas/t119/...htm` | 2008 年度（民國 97，兩市） | 96、95、94 年度回「目前沒有開放查詢的資料」 | 不收（[評估過暫不收的來源](#評估過暫不收的來源)） |
| 員工酬勞及董監酬勞分派（年） | MOPS `ajax_t119sb07` | 2015 年度（民國 104；103 年度只有 3 家） | 99 年度「查無資料」 | 不收（同上）；倖存者名單 |
| 財報附註的員工福利、薪資與員工人數（年） | MOPS `ajax_t100sb14` | 2018 年度（民國 107） | 104～106 年度「查無資料！」 | 不收（同上）；2020 年度以前是倖存者名單 |
| ESG 資訊揭露彙總（年） | MOPS `ajax_t214sb02`；2023 年度起轉到 `esggenplus.twse.com.tw` | 報告年度 2021（民國 110） | 109 年度「查無符合條件之資料」 | 不收（同上） |
| 主要管理階層薪酬、員工福利費用（季，含下市股） | 研究 volume 已存的 MOPS 季度 XBRL 整包附註 | 2014Q4（2013Q4 沒有薪酬總額；2014Q1～Q3 沒掃） | — | 不收（同上）；0 個請求可行 |

## 新聞來源

`python -m worker.cli news` 讀取下表的 RSS feed（登錄在 [`backend/worker/news_sources.py`](../backend/worker/news_sources.py)），不抓正文，也不收付費或需登入的來源。用途限本機個人非商業研究，顯示時標示來源名稱。

| 來源 | `source_kind`／`category` | endpoint | 使用條件 | 保存欄位 | 頻率 | 延遲 |
| --- | --- | --- | --- | --- | --- | --- |
| 中央社 產經證券 | `media`／`domestic` | [`feeds.feedburner.com/rsscna/finance`](https://feeds.feedburner.com/rsscna/finance) | [RSS 規範](https://www.cna.com.tw/about/rss.aspx)：個人、非營利之非商業用途，標示「中央通訊社」，不得引用全文 | 標題、前言（`summary`）、pubDate、guid、單篇連結 | 每 2 小時；feed 約 20 則 | ttl 15 分＋排程間隔，最多約 2 小時 15 分 |
| 鉅亨網 台股新聞 | `media`／`domestic` | [`news.cnyes.com/rss/v1/news/category/tw_stock`](https://news.cnyes.com/rss/v1/news/category/tw_stock) | 無 RSS 專屬條款；robots.txt 未禁止此路徑 | 標題、description、pubDate、guid（單篇 URL）、單篇連結；`content:encoded` 正文節錄不保存 | 每 2 小時；feed 約 65 則 | 未宣告 ttl；最多約排程間隔 2 小時 |
| 工商時報 證券 | `media`／`domestic` | [`www.ctee.com.tw/rss_web/livenews/stock`](https://www.ctee.com.tw/rss_web/livenews/stock) | 無 RSS 專屬條款；robots.txt 對一般 user-agent 無限制 | 標題、description、pubDate（無時區，依 +08:00）、guid、單篇連結 | 每 2 小時；feed 約 15 則 | ttl 60 分＋排程間隔，最多約 3 小時 |
| Yahoo奇摩股市 台股盤勢 | `media`／`domestic` | [`tw.stock.yahoo.com/rss?category=tw-market`](https://tw.stock.yahoo.com/rss?category=tw-market) | [RSS 說明](https://tw.stock.yahoo.com/rss-help)：個人與非營利、非商業用途，標示「Yahoo股市」，標題中的來源不得修改 | 標題、description、pubDate、單篇連結（guid 為空，以 canonical URL 識別） | 每 2 小時；feed 約 50 則 | ttl 5 分＋排程間隔，最多約 2 小時 5 分 |
| CNBC Top News、Market Insider、Technology | `media`／`international` | `www.cnbc.com/id/{100003114,20409666,19854910}/device/rss/rss.html` | 列於 [CNBC RSS 頁](https://www.cnbc.com/rss-feeds/) 供公開訂閱 | 標題、description、pubDate、guid（數字 ID，三個 feed 共用）、單篇連結；sponsored 項不收 | 每 2 小時；各約 30 則 | ttl 60 分＋排程間隔，最多約 3 小時 |
| MarketWatch Top Stories | `media`／`international` | [`feeds.content.dowjones.io/public/rss/mw_topstories`](https://feeds.content.dowjones.io/public/rss/mw_topstories) | Dow Jones 服務條款：個人、非商業用途 | 標題、description、pubDate、guid、單篇連結（去除 `mod` 參數） | 每 2 小時；feed 約 10 則 | ttl 60 分＋排程間隔，最多約 3 小時 |
| Federal Reserve 新聞稿 | `macro_official`／`international` | [`www.federalreserve.gov/feeds/press_all.xml`](https://www.federalreserve.gov/feeds/press_all.xml) | [公有領域](https://www.federalreserve.gov/disclaimer.htm)，需標示來源 | 標題、description、pubDate、guid（單篇 URL）、單篇連結 | 每 2 小時；feed 約 20 則 | 未宣告 ttl；最多約排程間隔 2 小時 |

延遲指來源發布到本系統可收錄的上限：feed 宣告的 ttl 加上排程間隔，不含來源自身發布到 feed 的時間。

沒跳脫的 `&`：feed 解析失敗時，把 CDATA、註解與處理指令以外、不是 XML 合法參照（`&amp;`、`&lt;`、`&gt;`、`&quot;`、`&apos;`、`&#…;`、`&#x…;`）的 `&` 補成 `&amp;` 再解析一次，補了幾處記在該 run `metadata_json.feeds[]` 的 `escaped_ampersands`（沒補就沒有這一欄）。補完仍不能解析就照舊 `failed`，錯誤訊息用第一次的；DTD 與實體宣告一律拒絕；UTF-16 的 feed 不補。raw 照存來源原文，不存補過的（[#1770](https://github.com/YiCheng0608/stock-lab/issues/1770)）。

未啟用：經濟日報 RSS（[robots.txt](https://money.udn.com/robots.txt) 禁止用於 LLM／AI 與商業用途，和新聞的 LLM 摘要衝突）；Yahoo Finance（沒有總表 feed，個股 headline feed 主機 robots.txt 全站禁止）；MarketWatch Market Pulse（2025 年後停更）；Reuters（無公開 RSS）。

- **請求**：固定 User-Agent `stock-lab-news/0.1 (+https://github.com/YiCheng0608/stock-lab)`，請求間隔 2 秒，逾時 20 秒，不重試；每次執行共 9 個請求。回應以串流讀取，超過 2 MB 即視為失敗；轉址只跟隨同一登錄主機，最多 5 次。
- **raw**：每個 feed 回應以 `persist_raw_payload` 存成 `news_<來源>`，內容為 HTTP 狀態、content type 與 feed 本文；寫入前移除 `content:encoded`，移除筆數記在 `removed_elements`。`naive_time_offset` 記錄無時區時間採用的時差（工商時報為 `+08:00`，其他為 null），同一值也寫在該來源 run 的 `metadata_json`。含 DOCTYPE 或實體宣告的文件一律視為格式錯誤。
- **文字**：標題與描述先解 HTML 實體再移除標籤，只合併半形空白；標題截到 300 字、guid 截到 180 字，超過 800 字的連結不收。
- **時間**：`pubDate` 依其時區轉 UTC，寫 `published_at`（精度 datetime）；沒有時間部分的值（`2026-10-17`、`20261017`）寫 `event_date`（精度 date），不補時分。工商時報的無時區 ISO 時間依 +08:00 解讀；其他來源的無時區時間、RFC 2822 的 `-0000`、不存在的日期都當作未知。來源時間晚於收錄時間 15 分鐘以上時，該則標 `time_consistency=conflict` 並隔離。
- **非股市內容**：中央社產經證券 feed 會混入生活（含彩券開獎）、社會等分類的稿件，CNBC Top News 會混入 CNBC Make It 專欄；這些稿件與標題含彩券、社會案件關鍵字者存為 `status=excluded`，不顯示、不送 LLM，raw 照存。各來源的排除分類與關鍵字見 [NEWS_SPEC §3](NEWS_SPEC.md#3-去重新資訊與事件影響)。
- **限制**：feed 只保留最近 10～65 則，抓取間隔內若超過這個數量會漏稿，漏掉的舊稿不回補。feed 的 `pubDate` 是來源宣稱的發布時間，不是本系統可證明的第一次可得時間。

## 盤中報價

這一節記盤中即時通知用的報價來源。通知是今日名單與我的追蹤的股票觸及頁面上的價位（AI 名單是 AI 價位、我的追蹤是計畫保存的價位，[#1148](https://github.com/YiCheng0608/stock-lab/issues/1148)）時傳 Telegram。查證與實測在 2026-11-15～16 做（[#756](https://github.com/YiCheng0608/stock-lab/issues/756)）。使用者 2026-11-16 選富果行情 API 的免費方案（[#1 6909629060](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6909629060)、[#756 決定 6909643332](https://github.com/YiCheng0608/stock-lab/issues/756#issuecomment-6909643332)）。實作是 [#801](https://github.com/YiCheng0608/stock-lab/issues/801)：scheduler 的 `intraday` 工作（[`backend/worker/intraday.py`](../backend/worker/intraday.py)、adapter [`backend/worker/fugle.py`](../backend/worker/fugle.py)，排程與規則見 [SCHEDULING](ops/SCHEDULING.md#scheduler-容器的排程serve) 的 intraday 一節）；只有它讀盤中報價，collector 與 daily 都不讀，也不寫 DB。

### 採用：富果行情 API 基本用戶

- **端點**：`GET https://api.fugle.tw/marketdata/v1.0/stock/intraday/quote/{symbol}`，標頭 `X-API-KEY`。上市、上櫃都有。
- **帳戶**：要註冊富果會員取得 API key。使用者自己註冊、自己把 key 放進本機設定檔，agent 不註冊也不讀 key。這是[來源選用原則](#來源選用原則)的例外：免費但要帳戶，由使用者決定採用。
- **上限**（[行情方案及價格](https://developer.fugle.tw/docs/pricing)，2026-11-15 查）：
  - 基本用戶的額度：「台股日內行情 API (呼叫次數/分鐘) 60/min」「台股即時行情 WebSocket 5 訂閱數 1 連線數」「台股日內行情快照 ✘ 不支援」。
  - 每檔每分鐘 1 個請求，一分鐘最多約 50 檔，留 10 次餘裕。
  - WebSocket 只有 5 個訂閱，不用。
- **條款**（[使用規範與聲明](https://developer.fugle.tw/docs/data/intro)）：
  - 每人只能有一個帳號，不得用多帳號規避免費行情的限制。
  - 要遵守[臺灣證券交易所交易資訊使用管理辦法](https://www.twse.com.tw/downloads/zh/products/regulation_use.pdf)，不得轉接、出售或轉讓交易資訊，也不得傳送給第三人。
  - 該辦法第三條第六款：「市場交易時間中所傳送之交易資訊為即時資訊，較即時資訊延遲二十分鐘以上之交易資訊為延遲資訊」。
  - 第二十七條：「資訊用戶不得將本公司交易資訊出租、出售或轉讓他人，或以任何方式再轉接他處」。
  - 所以通知只傳給使用者本人，只寫頁面上的價位（AI 名單是 AI 價位、我的追蹤是計畫保存的價位）與觸及時的成交價與時間，不轉傳、不公開。09:00 開盤後檢查的訊息只寫代號、名稱與原因，不寫富果的開盤價；判斷用的開盤價不寫進 DB（頁面的「今日不適用」用當晚的官方日 K，[#1148](https://github.com/YiCheng0608/stock-lab/issues/1148)）。
- **讀的欄位**：
  - `highPrice`／`lowPrice`：開盤以來的最高最低，用來判斷觸及。
  - `lastTrade.price`／`lastTrade.time`：訊息附的成交價與時間。
  - `isTrial`：試撮階段不判斷。
  - `isLimitUpPrice` 等漲跌停旗標。
  - `lastUpdated`：記延遲。
- **錯誤碼與處理**（#801）：401（key 無效）、403（方案不支援）、429（限流）當天停止讀取並通知；逾時（10 秒）、連線失敗與 5xx 這一分鐘這檔跳過、不重試；404（代號）與缺 `highPrice`／`lowPrice`／`lastTrade` 的回應只停那一檔；整輪連續 5 次沒有回應改成每 5 分鐘一輪（[SCHEDULING](ops/SCHEDULING.md#scheduler-容器的排程serve) 的 intraday 一節）。
- **延遲**（2026-11-17 實測，[#808 AC-1 6935599005](https://github.com/YiCheng0608/stock-lab/issues/808#issuecomment-6935599005)）：
  - 做法：交易日 09:00～09:59 在任務容器跑 `worker.cli intraday --dry-run --minutes 60`，每分鐘一輪，每輪 7 檔（今日名單），共 60 輪、420 個請求。數字來自每輪的 `--- poll` 列。
  - 失敗：2／420（0.48%），都是 10 秒逾時（09:00、09:08 各 1 檔），其餘都是 200。60 輪都至少有一檔成功；沒有 401／403／429、404、缺欄位與別天的報價（`--- stale_quote`）。
  - 回應時間（每檔一個請求）：各輪中位數的中位數 158 ms、p90 508 ms；各輪最大值的中位數 595 ms，最大 10,178 ms（逾時）。第一輪 09:00 較慢（中位數 3,466 ms）。MIS 是中位數 1,474 ms、p90 4,009 ms。
  - `lastUpdated` 的落後：`lag` 是這一輪開始的時間減 `lastUpdated`。主機與容器的時鐘當天比標準時間慢約 9～10 秒（`w32tm` 對 time.windows.com 量到 +9.99 秒，富果與 Google 回應的 `Date` 標頭也差 9～10 秒），所以記下的各輪 `lag_median` 是 −10～−4 秒（中位數 −8）。記下的值加約 9.5 秒才是實際落後：`lag_median` 的中位數 −8 秒，校正後約 1.5 秒；各輪 `lag_max` 的中位數 1.5 秒、p90 23 秒、最大 67 秒，校正後約 11 秒、33 秒、77 秒，大的是那一分鐘沒更新的檔。MIS 的報價時間落後中位數 66 秒。
  - 換算成通知：每分鐘輪詢一次時，通知比觸及晚約 1 分鐘以內（輪詢間隔），報價本身的落後是秒級。
- **不公開報價的守門員**（#834，使用者 2026-11-17 決定由 script 把關，[#1 6933304440](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6933304440)）：
  - 貼盤中輸出（`--dry-run` 的輸出、`intraday-*.log`、`intraday-*.jsonl`）到 Issue、PR 或 `pr-assets` 前，先跑 `python tools/ops/quote_guard.py mask <檔> > <遮好的檔>`，貼遮好的檔。成交價、開盤、委買、委賣換成 `<價>`，成交時間換成 `<時間>`，富果回應欄位與 `Quote(...)` 的值換成 `<值>`，每輪 `levels` 紀錄的 `high`、`low`、`last` 換成 `<價>`；`--- poll`、`--- event` 列與規則價位（進場價、停損、目標）照原樣留著。
  - verify 真資料證據（新聞原文與 AI 摘要常寫「開盤」後接數字，同樣會命中）推 `pr-assets` 前由 `tools/verify/page_checks.py --mask-evidence <輸出目錄>` 一次遮好要推送的檔、原檔留在不推送的 `.private/unmasked/`（#943；步驟見 [verify-stock-lab 證據](../.claude/skills/verify-stock-lab/SKILL.md#4-證據)），不必逐檔手動 mask。
  - 守門員是 [`tools/ops/quote_guard.py`](../tools/ops/quote_guard.py)（hook 用的 Node 版是 [`quote_guard.cjs`](../tools/ops/quote_guard.cjs)，規則相同），樣式只寫在 [`quote_patterns.json`](../tools/ops/quote_patterns.json) 一份。它是 stock-lab 的出站內容檢查，由 [`tools/ops/workflow.json`](../tools/ops/workflow.json) 的 `outbound_checks` 鍵掛上（#1465，[流程工具設定「出站內容檢查」](ops/WORKFLOW_CONFIG.md#出站內容檢查)）；設了卻載入失敗、拋例外或回傳不對時下列出口一律擋下。它擋 `comment.sh`、`gh issue`／`gh pr` 的留言、開單、改本文、標題與 review、`gh api` 到 issues、pulls、comments、graphql 的欄位、推 `pr-assets`，以及 CI 的 PR 本文（規則 g）。命中時只印行號與哪一種樣式，不印報價。範圍與擋不到的情況見 [GUARDRAILS](GUARDRAILS.md) 的「沒遮的富果報價不上 GitHub」那一列。
  - 樣式抓的是 `TEMPLATES` 帶富果值的片段（`<時間> 成交 <價>`、`開盤`、`委買`、`委賣` 後面接數字）、上面「讀的欄位」與 `openPrice`、`closePrice`、`lastPrice`、`bids`、`asks` 帶數值（值是 `[…]`／`{…}` 時裡面有任何數字就算），`fugle.Quote(...)` 印出來的 `key=數字`，`--- message` 列，以及每輪 `levels` 紀錄（[#808](https://github.com/YiCheng0608/stock-lab/issues/808) 的 jsonl）各檔帶數字的 `high`、`low`、`last`；各檔自己的規則價位清單放行。日線的開盤價寫成「開盤價 X」、無成交與成交量寫成「無成交 N」「成交 N 股」不會被擋。
  - 源頭遮罩（下一點）是 [#833](https://github.com/YiCheng0608/stock-lab/issues/833)，兩層各自獨立、不共用程式。
- **源頭遮罩**（#833）：`intraday` 印到終端與寫進 `intraday-YYYYMMDD.log` 的內容預設沒有富果的值。
  - 遮哪些：訊息裡從富果來的成交價、開盤、委買、委賣換成 `<價>`，成交時間換成 `<時間>`（`message(masked=True)` 依欄位產生，不是事後比對字串）。`--dry-run` 印的 `--- message` 列就是遮過的全文，例如 `2618 長榮航 觸及規則進場價 47.75（09:01 前後；<時間> 成交 <價>）`。`.log` 本來就不寫訊息全文，也不寫每輪的 `levels`（最高、最低、成交價）。
  - 不遮的：`--- poll` 列（`ok`、`codes`、`ms_*`、`lag_*`）、`--- event`、`--- target`、`--- levels_restored` 列，規則價位（進場、停損、目標）與我們自己的輪詢時間。
  - 原始值在哪：只在本機資料目錄（repo 外）的 `intraday-YYYYMMDD.jsonl`，訊息照送出的全文、每輪 `levels` 照原值，重啟還原照舊讀它。`--dry-run` 不寫 jsonl；要看原始值時加 `--raw-file <路徑>`，同樣的 jsonl 列追加到那個檔、不印到終端。`--raw-file` 只配 `--dry-run`；空值、路徑在任何 git checkout 裡、檔名是 `intraday-*.jsonl`／`intraday-*.log` 或落在 logs 目錄底下都拒絕（後兩種會被排程那次當成自己的紀錄讀回，把 dry-run 的事件當成已送）。
  - Telegram 送到私人對話的訊息照舊帶真實報價，逐字不變（只送私人對話由 `chat_not_private` 擋）。
  - 要貼 jsonl 或 raw 檔的內容時，仍先過上一點的 `quote_guard.py mask`。

### 沒採用的來源

查證日是 2026-11-15，條款原文在 [#756 AC-1](https://github.com/YiCheng0608/stock-lab/issues/756#issuecomment-6888637963) 的留言。

| 來源 | 為什麼不用 |
| --- | --- |
| TWSE 基本市況報導網站（MIS）`getStockInfo.jsp` | 條款禁止自動下載（見下）；非公開端點，沒有文件、上限與 SLA |
| TWSE OpenAPI（`STOCK_DAY_ALL` 等）、TPEx OpenAPI（`tpex_mainboard_quotes`，以及名稱有「盤中」的排行 `tpex_active_*`） | 沒有逐檔盤中價。2026-11-16 10:00～11:00 每 5 或 15 分鐘讀一次，32 次全部回 11/13 的資料，盤中不更新 |
| 永豐 Shioaji | 要永豐金證券帳戶；官方要求盤中用訂閱，反覆輪詢 `snapshots` 會被停權 |
| 富邦 Neo API | 要富邦證券開戶、電子交易憑證，並簽署 API 使用聲明 |
| FinMind `taiwan_stock_tick_snapshot` | 只限 sponsor 會員（付費） |
| Yahoo 股市等第三方網站 | [Yahoo 條款](https://legal.yahoo.com/us/en/yahoo/terms/otos/index.html)禁止以自動化方式收集資料 |

**MIS 的條款與實測**（留作沒採用的紀錄）：

- **條款**：MIS 內嵌「基本市況報導網站使用條款」，第六條與 [TWSE 主站使用條款](https://www.twse.com.tw/zh/terms/use.html)同文：
  - 「非依臺灣證券交易所同意之方式或經臺灣證券交易所同意者，禁止透過包括但不限於自動化裝置、指令碼、自動程式、蜘蛛程式、爬蟲程式或擷取程式等方式下載本網站之軟體或資料。」
  - 頁尾另寫「本網站資料不得作為商業使用」。
  - MIS 的即時報價沒有登錄在政府資料開放平臺。
- **實測**：使用者同意只做一次評估（[#756 6892582754](https://github.com/YiCheng0608/stock-lab/issues/756#issuecomment-6892582754)），結果見 [6906081956](https://github.com/YiCheng0608/stock-lab/issues/756#issuecomment-6906081956)。
  - 2026-11-16 10:02～10:23 每分鐘 1 個請求，一次帶 14 檔，共 22 個請求。
  - 失敗 1／22，是 10 秒逾時，照決定停止、不重試。
  - 回應時間中位數 1,474 ms、p90 4,009 ms。
  - 伺服器快照（`queryTime.sysTime`）約每 1～2 分鐘才換一次。
  - 各檔報價時間（`tlong`）比收到時間落後：中位數 66 秒、p90 125 秒、最大 256 秒。
  - 最近一筆成交距快照時間中位數 109 秒，冷門股更久。
  - 頂層成交價 `z` 有 89% 是 `-`：快照常常只更新五檔、沒有新成交，最近成交要讀 `trade` 子物件。
  - 漲停鎖住時，委買最佳一檔是 `0`、委賣是 `-`。
  - 換算成通知：每分鐘輪詢一次時，通知比成交晚約 1～5 分鐘。

## 欄位規則

### 法人口徑

日常 UI 將官方「外資及陸資」合計欄位簡稱為「外資」，raw、來源與稽核層保留正式統計口徑。「三大法人」只指外資、投信與自營商，不能把廣義券商或分點另併為法人類別。

**官方檔未列**：T86（`selectType=ALL`）與 TPEx `insti/dailyTrade`（當日 OpenAPI `tpex_3insti_daily_trading` 是同一份檔，11/09 兩邊 911 檔逐欄相同，[TPEx 當日 OpenAPI](#tpex-當日-openapi)）是逐證券的買進／賣出／買賣超明細，只列當天有法人成交的證券。T86 `notes` 寫明「含一般、零股、盤後定價、鉅額，不含拍賣、標購」。籌碼列照原樣保存：不在法人檔的股票，籌碼列只有融資值（來源 `twse_margin`／`tpex_margin`，三大法人欄 null），或者沒有籌碼列。只有 [`hot_group_v1`](spec/hot_group.md) 1.1.0 在證據成立時把這種日子記為淨額 0。2026-09-08～10-16 的 52 份官方檔（[#208 核對](https://github.com/YiCheng0608/stock-lab/issues/208#issuecomment-6247696969)）核對結果如下：
- 每份都是 stat OK、日期相符，宣告筆數等於實際列數。
- 買進、賣出欄全為 0 的列有 0 筆；淨額為 0 但有成交的列照樣列出。
- 來源含 `t86`／`3insti` 的籌碼列全部指向當日官方法人端點的 raw，而且沒有任何一列的三大法人欄是 null。

策略與候選的法人輸入仍把缺列視為缺資料；個股頁把這種日子寫成「官方三大法人表未列此股」（`institutional_not_listed`，[UI_COPY_SPEC §6.1](UI_COPY_SPEC.md#61-資料不足的原因句)），不寫成待補。

### 籌碼來源

一筆籌碼列的值來自兩份官方檔：三大法人（`foreign_buy`、`trust_buy`、`dealer_buy`，上市 T86、上櫃 `insti/dailyTrade` 或當日 OpenAPI `tpex_3insti_daily_trading`）與融資（`margin_balance`、`margin_change`、`short_balance`，上市 `MI_MARGN`、上櫃 `margin/balance` 或當日 OpenAPI `tpex_mainboard_margin_balance`）。來源標籤（`tpex_3insti`、`tpex_margin`）不分網站或 OpenAPI，raw 參照指向實際讀的那份。兩份檔公布時間不同（2026-10-19 起 18:30 的 collect 只拿得到法人檔，融資由 21:30 補上），所以每組值各記自己的來源（[#395](https://github.com/YiCheng0608/stock-lab/issues/395)，migration 0021）：

| 欄位 | 法人 | 融資 |
| --- | --- | --- |
| 來源 | `institutional_source`（`twse_t86`／`tpex_3insti`） | `margin_source`（`twse_margin`／`tpex_margin`） |
| raw 參照 | `institutional_raw_payload_id` | `margin_raw_payload_id` |
| 資料日 | `institutional_data_as_of` | `margin_data_as_of` |
| 收集時間 | `institutional_collected_at` | `margin_collected_at` |

- 收集時間是這一組目前的來源寫進這列的本機時間：新列、列原本沒有這一組、法人更正、`force` 時取寫入當下；只補空欄不改。0021 以前的列由 `chips provenance` 回填時，列已有的組沿用列層級 `collected_at`（舊程式寫入時記的就是它）；列原本沒有、回填才建立的組（2026-10-19 起 21:30 補上融資的列的融資組）沒有記寫入時間，以那份融資 capture 的擷取時間代替（寫入發生在同一次 collect 的擷取之後），但不早於列層級原值。所以回填只會讓列層級 `collected_at` 不變或變晚。
- **融券餘額**（[#662](https://github.com/YiCheng0608/stock-lab/issues/662)）：`short_balance` 是融資那份檔的融券今日餘額（張），與 `margin_balance` 同一列、同一份 capture，屬融資組。上市 `MI_MARGN` 的「融資融券彙總 (全部)」表欄名重複（`前日餘額`、`今日餘額` 融資、融券各一次），取位置：融資第 5、6 欄，融券今日餘額第 12 欄（`groups` 第三組「融券」）；上櫃網站表取第 14 欄 `券餘額`（`前券餘額(張)` 也含這幾個字，所以不用字串比對）；OpenAPI 只認 `ShortSaleBalance`（不改讀 `ShortSaleBalancePreviousDay`）。缺欄或值不是數字時留 null，不補 0。已有融資組的列只從它引用的那份融資 capture 補融券：重收或 catchup 讀到另一份 capture 時不補（融資組仍指向原 capture，`chips short-balance` 依原 capture 補），新列、`force` 與還沒有融資組的列照一般規則寫。融券前日餘額不另存。2024-09-30～2026-11-12 的 1,026 份融資 capture（兩市各 513 日）版面相同，證券列的融券格全是整數（[#662 AC-1](https://github.com/YiCheng0608/stock-lab/issues/662#issuecomment-6835637449)）。之前寫入的列由 [`chips short-balance`](ops/CLI.md#現有-worker-cli) 依各列 `margin_raw_payload_id` 那份已存 raw 補寫，不發網路。融券不進策略、評分與候選，融資條件與資料不足原因只看 `margin_balance`／`margin_change`。
- 該列沒有那份檔時，那一組四欄都是 null，值也是 null（只有融資、只有法人的列照樣保存，見[法人口徑](#法人口徑)）。
- 列層級的 `source`、`raw_payload_id`、`data_as_of`、`collected_at` 是兩組的摘要（`app.chip_provenance.summarize`）：`source` 依法人、融資的順序以 `+` 連接兩組來源；`raw_payload_id` 與 `data_as_of` 取法人組，沒有法人組時取融資組；`collected_at` 取兩組中較晚的。
- 寫入規則見 [重跑與回補](ops/SCHEDULING.md#重跑與回補)；0021 以前寫入的列由 [`chips provenance`](ops/CLI.md#現有-worker-cli) 依已存的 raw 補寫。補寫前，讀取端依列層級欄位推出兩組（`app.chip_provenance.legacy_groups`）；這時融資組沒有 raw 參照，10/19 起由 21:30 補上融資的列看不出融資來源。
- API `GET /api/stocks/<exchange>/<symbol>` 的 `chips[]` 帶 `institutional`、`margin`（各含 `source`、`data_as_of`、`collected_at`，沒有該組為 null）；個股頁「籌碼」的表格欄位依各自那一組判斷單位，來源說明分 `法人：`、`融資：` 兩行。

### TPEx 當日 OpenAPI

TPEx 的日行情、法人、融資三份核心資料，當日 collect 先讀開放授權的 OpenAPI 表，降低對網站端點的依賴（[#555 決定 B](https://github.com/YiCheng0608/stock-lab/issues/555#issuecomment-6720477492)、[#579](https://github.com/YiCheng0608/stock-lab/issues/579)）。

- **什麼時候讀 OpenAPI**：只有單日快照的 collect，而且目標日是台北的今天：21:30 的 daily，以及 21:30 的 collect 沒有 `success` 時 23:00 那一輪的重跑（21:30 已 `success` 時，23:00 只重抓網站法人檔，不再 collect）。OpenAPI 沒有日期參數，只有最新一天，所以 catchup、`backfill`、手動補過去的日子都照舊讀網站 `dailyQuotes`、`insti/dailyTrade`、`margin/balance`；23:00 的[法人重抓](ops/SCHEDULING.md#重跑與回補)、`corporate-actions sync` 也照舊讀網站。回補範圍含今天時，今天那一日也讀網站（回補一律用不抓快照的 adapter）。
- **是不是當日的表**：OpenAPI 表每一列的 `Date`（民國，`1151109`）都要等於目標日才用。不是（還沒換日、各列日期不一）或取不到時，那一份改讀網站，不映射到其他日期。日行情、法人改讀網站時記一則非核心 warning（`TPEx OpenAPI <feed> not used for <日期> …; read <網站 endpoint>`），collect 仍以網站的列完成；融資不記 warning，因為 OpenAPI 融資表在 21:30 多半還沒換日（11/09 實測 21:07、21:24 仍是前一交易日，23:41 已換，[#555 P1](https://github.com/YiCheng0608/stock-lab/issues/555#issuecomment-6741174761)、[P2](https://github.com/YiCheng0608/stock-lab/issues/555#issuecomment-6744247606)）。
- **run metadata**：collect run 的 `feed_sources.TPEx` 記每份實際讀的來源：`quotes`、`institutional`、`margin` 各有 `source`（`openapi`／`website`）與 `endpoint`；讀 OpenAPI 時有 `reported_date`，改讀網站時有 `reason`（`openapi_not_current`／`openapi_unavailable`）、`openapi_reported_date` 與 `openapi_payload_sha256` 或 `openapi_error`。不是當日的 collect 記 `session: null`、`reason: not_current_session`。
- **raw**：沒用上的 OpenAPI 表照樣存 raw，`data_as_of` 是請求的日期；讀 raw 的地方（[融資標的清單](#融資標的清單)、[官方無成交日](#官方無成交日)、`chips revise`、`chips provenance`、`instruments repair`、[標的狀態同步](#標的狀態同步)、`tools/audit`）都先核對每列 `Date`，別日的表不算該日的證據（`chips revise` 跳過並列在 `other_session_captures`，不讓結果變 `partial`）。hot_group 的官方檔證據不讀 raw，只看「有沒有籌碼列指向該日的法人檔 capture」：別日的表在 collect 時不會被解析成籌碼列，所以不會成為證據。
- **欄位與值**：寫入的 `market_bars`、籌碼列與網站來源逐欄相同；欄位對照：日行情 `Open`／`High`／`Low`／`Close`／`TradingShares`（股）／`TransactionAmount`（元）；法人取 `Foreign Investors include Mainland Area Investors (Foreign Dealers excluded)-Difference`、`SecuritiesInvestmentTrustCompanies-Difference`、`Dealers-Difference`、`TotalDifference`（網站表第 4、13、22、23 欄），只認這些鍵；融資取 `MarginPurchaseBalancePreviousDay`、`MarginPurchaseBalance`，融券取 `ShortSaleBalance`（網站表第 14 欄，#662），也只認這些鍵（空值留空，不改讀前日餘額）。11/09 的實測：日行情 13,674 列 11 欄 0 不一致、法人 911 檔 17 欄 0 不一致、融資（23:41 換日後）919 檔 18 欄 0 不一致。
- **管理股票（未驗證）**：網站 `dailyQuotes` 另有一張「管理股票」表，2024-09 起正式 DB 保存的 559 份都是空的，MOPS `mopsfin_t187ap03_O` 也沒有產業碼 `80` 的公司，所以 **OpenAPI 表有沒有列管理股票沒有真實資料驗證過**。當日 collect 讀 OpenAPI 日行情時，若 `mopsfin_t187ap03_O` 有產業碼 `80` 的公司不在 OpenAPI 表裡，記一則非核心 warning（`TPEx OpenAPI quotes omit managed stocks …`，列代號），`feed_sources.TPEx.quotes` 記 `managed_stocks` 與 `managed_stocks_missing`；不切換來源、不讓 collect 變 `partial`，出現時再決定（[#579 決定](https://github.com/YiCheng0608/stock-lab/issues/579#issuecomment-6744427500)）。

### 融資標的清單

官方融資融券餘額表列的是當日得信用交易的有價證券，所以它就是當日的融資標的清單（[#392](https://github.com/YiCheng0608/stock-lab/issues/392)）。上市用 `MI_MARGN`（`selectType=ALL`）的「融資融券彙總 (全部)」表，欄位取 `代號`、`註記`；上櫃用 `margin/balance` 的「上櫃股票融資融券餘額」表，欄位取 `代號`、`備註`，代號空白的合計列不算；當日 collect 讀的是 OpenAPI `tpex_mainboard_margin_balance` 時取 `SecuritiesCompanyCode`、`Note`（11/09 兩邊 919 檔代號與備註相同，`endpoint` 記實際那份）。不另抓 endpoint，collect 抓融資時就有。

- **保存**：`margin_lists` 每個交易所每日一列，記 `source`（`twse_margin`／`tpex_margin`）、`endpoint`、`data_as_of`、`raw_payload_id`、`collected_at`、`member_count` 與 `members_json`（代號→註記，去前後空白）。collect 寫入它剛存的融資表（`worker.margin_lists`，失敗只記在 run 的 `margin_lists`、不影響 collect）；歷史由 [`margin-lists`](ops/CLI.md#現有-worker-cli) 從已存 raw 回補。
- **選哪份 capture**：該日最新一份「回報日期相符、而且有證券列」的 capture。18:30 的融資表還沒有個股列，不算；回報日期不符（退回最新日）也不算。代號與註記都相同時不改寫。
- **取不到時**：沒有可用的 capture 就不寫列。這天的清單是未知，融資條件記缺資料，不推成不適用。raw 檔讀不到、不是 JSON 或 SHA-256 不符時，停在該日，回 `failed` 與 `failed_date`。
- **驟減防呆**：清單比該交易所前一個已存清單少超過 5%（`MAX_MEMBER_DROP`）時不寫，記 `suspicious_drop`，這天的融資條件也記缺資料。官方表被截斷時，漏掉的融資標的會被判成不適用、略過融資確認，判定會往放寬的方向錯。2024-09-30～2026-10-30 的實際清單每日最多只少 0.24%。看門狗怎麼回報這種情況，由 [#390](https://github.com/YiCheng0608/stock-lab/issues/390) 處理。
- **註記不參與判定**：`O`（停止融資）、`X`（停止融券）、`!`（停止買賣）等符號描述的是次一營業日的狀況，而且停止融資期間的餘額仍會因償還而變動，所以只保存、不拿來判定。
- **策略怎麼用**：見 [breakout_v2](spec/breakout_pullback.md#breakout_v2pullback_v2)。
- **已知限制：轉市標的**：判定用標的目前的交易所（`instruments.exchange`）去查各日清單。窗口 6 天裡若有轉市前的日子，那幾天查的是另一個交易所的清單，可能把融資標的誤判成不適用。轉市很少，而且只影響轉市後 5 個交易日內的判定，目前不另外處理。

### 融資成數

各股的融資比率（成數）＝基準成數 − 主管機關對該股調降的成數。[#1369](https://github.com/YiCheng0608/stock-lab/issues/1369) 評估後選定、[#1374](https://github.com/YiCheng0608/stock-lab/issues/1374) **已回補進研究 DB** 的 `margin_ratio_adjustments`（命令、表、一列的定義與去重見 [RESEARCH_DB](ops/RESEARCH_DB.md#各股融資成數調整1374)）：上市讀 TWSE `BFIB9U`，上櫃讀研究 DB 已存的融資表備註，**只回補進研究 DB**，migration 兩邊同 schema、正式 DB 只建空表，正式 daily 不抓 `BFIB9U`（[決定 7505776146](https://github.com/YiCheng0608/stock-lab/issues/1369#issuecomment-7505776146)第 1～3 項）。TWSE、TPEx 都是現有來源。實測見 [#1369 回報](https://github.com/YiCheng0608/stock-lab/issues/1369#issuecomment-7505675776)第 1 節，最早可得見[各來源最早可得](#各來源最早可得)。

| 資料 | 端點 | 一次涵蓋 | 欄位 |
| --- | --- | --- | --- |
| 上市調整成數 | `GET https://www.twse.com.tw/rwd/zh/marginTrading/BFIB9U?startDate=YYYYMMDD&endDate=YYYYMMDD&sortType=ALL&stockNo=&selectType=全部&response=json`（網站「調整成數」`/zh/trading/margin/bfib9u.html`） | 查詢期間內**有效過**的全部調整（起日早到 2002 年、仍有效的長期調整也列出）。2016 年整年一次可行（3,391 列、252 KB、13.8 秒），2005 年整年回 HTTP 504，回補用一季一個請求 | 編號（那份回應的序號；一個編號是某個原因開始或恢復時那檔的狀態，調整、恢復各一個編號，#1374）、證券代號、名稱、調整成數原因（股價波動過度劇烈、成交量過度異常、股權過度集中、監視第二次處置、TDR兌回異常、監視業務督導會報決議，一個原因一列）、調整成數起日、恢復日（民國 `YYY.MM.DD`）、降低融資比率、提高融券保證金成數（成），每個編號最後一列是「累計：」 |
| 上櫃調整成數 | 0 個請求：融資表 `margin/balance` 的「備註」欄，研究 DB [`margin_lists`](#融資標的清單) 的 `members_json` 已逐日存（代號→註記） | 一天一檔一個註記 | 備註依序：數字＝合計降低融資比率、提高融券保證金成數（成）；`O` 停止融資、`X` 停止融券、`@` 融資分配、`%` 融券分配、`!` 停止買賣、`*` 融券餘額占融資餘額六成以上；`A` 股價波動過度劇烈、`B` 股權過度集中、`C` 成交量過度異常、`D` 監視第二次處置（說明在櫃買網站融資融券餘額頁） |

- **上市的最早可得**：頁面寫「本資訊自民國103年4月18日起開始提供」，實測 **2011 年起有起訖日**（2011 年 366 筆中 353 筆有日期，最早起日 2010-12-23）；2009、2010 年的回應只有代號與原因，日期與成數全空白。上市 2010 年以前的調整查無來源（[評估過沒有免費來源的資料](#評估過沒有免費來源的資料)）。
- **上櫃備註的三段版面**（研究 DB `margin_lists` 全量掃）：2007-04-23～05-31 備註全是 `0`（沒有資訊）；**2007-06-01～2011-01-13** 只有 `$` 加原因字母（有調整、不知道幾成）；**2011-01-14 起**一位數（融資降幾成）；**2014-04-18 起**兩位數（融資、融券各一位，例如 `11     C`、`62   A  D`）。`$` 段的成數存無資料，不補值；`members_json` 讀不出的組合整列標無資料，不猜。
- **上櫃沒有可回溯的端點**：OpenAPI `tpex_margin_trading_adjust`（data.gov.tw [20208](https://data.gov.tw/dataset/20208)，政府資料開放授權第 1 版）與網站 `POST https://www.tpex.org.tw/www/zh-tw/margin/adjust` 都忽略日期（帶 `date=2016/01/04` 回的是今天的 296 列），只列目前有效與最近約兩個月恢復的調整。
- **調降規則**（`BFIB9U` 頁面說明）：股價波動過度劇烈、成交量過度異常、股權過度集中同時或交錯發生時，以降低融資比率一成、提高融券保證金成數一成為限；監視第二次處置降低融資比率六成、提高融券保證金成數一成；多種事由採累計，融資比率至多降六成。「本表自108年12月16日起含停止買賣證券」。
- **基準成數**：
  - 上市 60%。`BFIB9U` 頁面與 `MI_MARGN` 附註都沒寫基準，也沒查到歷史變動。
  - 上櫃：**2014-10-31 以前 50%，2014-11-03 起 60%**（櫃買融資融券餘額頁的註記區塊以生效日當 id：`note_20110627`、`note_20141031` 寫「最高融資比率 : 50%」，`note_20141103` 寫「最高融資比率 : 60%」）。
  - 上櫃最低融券保證金成數：90%；2015-08-13 起 120%（`note_li_20150813n20151014`）、2016-01-08 起 120%（`note_li_20160107`）、2025-04-07 起 130%（`note_li_20250407`）、2026-11-09 起 130%（`note_li_20261109`）、2026-11-23 起 150%（`note_li_20261123`），照頁面原文。
  - **F3 的限制以這裡為準**：[策略證據](spec/evidence.md)第十輪 F3 的限制寫「上櫃股融資成數 50%」，2014-11-03 起實際是 60%。登記段凍結不改；要用各股成數改寫 F3 的追繳線是新代號，另登記。
- **可得時點**：`BFIB9U` 頁面：「公布日期所顯示之資料，係為次一營業日股票降低融資比率提高融券保證金成數與恢復狀況」；上櫃備註「表明成交日次一營業日股票融資融券狀況」。上架時刻都沒寫、沒實測。研究用保守的 D 日公布的調整 **D 日收盤後**才知道、D+1 生效。
- **下市股**：不是倖存者名單。上市 2011 年 100 檔（之後下市 15、研究 DB 沒有的 TDR 4）、2016 年 211 檔（下市 15）、2023-01 109 檔（下市 3）；上櫃有調整註記的 2010-01 34 檔（下市 4）、2016-01 147 檔（下市 13）、2023-01 172 檔（下市 12）。
- **授權與限流**：`BFIB9U` 是網站端點，條款照[官方來源共同限制](#官方來源共同限制)：只在研究 DB 回補時、以有上限的批次請求，同 host 間隔 3.5 秒、避開 daily 時段；不用登入、沒有驗證碼。全歷史 2011-01～2026-11 每季 1 個約 64 個請求、raw 約 4 MB、約 1 萬筆調整。
- **整戶擔保維持率的沿革**（追繳門檻，[#1646](https://github.com/YiCheng0608/stock-lab/issues/1646) [回報 7840291718](https://github.com/YiCheng0608/stock-lab/issues/1646#issuecomment-7840291718)第 3 節）：**官方沒有一覽表**，下面是從零散的官方文件拼出來的，日子之間有沒有別的改動沒有查到。

  | 起 | 門檻 | 出處 |
  | --- | --- | --- |
  | 1998-06-04 以前 | 140% | 證交所〈60 週年特刊〉第 405 頁（`https://www.twse.com.tw/staticFiles/product/publication/twse60/html/405/`）：87 年 6 月 4 日財政部宣布「證券商及證券金融公司融資融券擔保維持率由 140% 降為 120%」。140% 從哪天開始沒查 |
  | 1998-06-04 | 120% | 同上 |
  | （2005-05-20 公告，**推定沒有實施**） | 140% | 證交所公告台證交字第 0940012761 號（`https://www.twse.com.tw/staticFiles/marketAnnounce/setAnnounce/0940012761.htm`）：修正〈證券商辦理有價證券買賣融資融券業務操作辦法〉第 23 條第 7 項、第 24、25 條，「自『放寬股市漲跌幅』案實施前 1 個月正式實施」。漲跌幅到 2015-06-01 才放寬，2015 年的簡報寫「120%→130%」，所以推定沒有實施（推論，沒找到撤回或暫緩的公告） |
  | 2015-05-04 | 130% | 證交所交易部〈放寬漲跌幅〉簡報（2015-04）第 2、5 頁（`https://www.twse.com.tw/staticFiles/news/event/event_download_201504021124_03.pdf`） |
  | 2026-11-24 | 120% | 證交所、櫃買中心宣布（**新聞轉述**，沒找到官網公告原文） |

  - 研究用的版本寫死在[策略證據](spec/evidence.md)第四十三輪 BD1 第 5 點（2011 年起，和上表一致），以那裡為準；這張表不建成資料表。
  - 全市場的整戶擔保維持率（證交所「台股儀表板」，2026-09-23 起）記在[評估過暫不收的來源](#評估過暫不收的來源)；各帳戶的維持率與實際被追繳的部位記在[評估過沒有免費來源的資料](#評估過沒有免費來源的資料)。

### 官方無成交日

冷門股與債券 ETF 當天沒有一般交易時段成交時，官方每日行情表仍列出這一檔，但開、高、低、收全部空白：上市 `MI_INDEX`（`type=ALLBUT0999`）的「每日收盤行情」表是 `--`，上櫃 `dailyQuotes` 的「上櫃股票行情」表與當日 OpenAPI `tpex_mainboard_daily_close_quotes` 都是 `---`（11/09 兩邊同為 8,549 列）。`dailyQuotes` 2007-04-23～2011-11-11 的舊版面在同樣的列上四個價格都填 `0.00`（同一份回應的附註仍寫「--- : 個股當日無交易時，以此符號表示開市價、最高價、最低價、收盤價、漲跌價」）。例如 2011-11-01 的 5011 久陽：收盤、開盤、最高、最低都是 `0.00`，只有 36 股零股成交、均價 31.89（[#819](https://github.com/YiCheng0608/stock-lab/issues/819)）。成交股數可能是 0，也可能只有零股或盤後的股數（[#454](https://github.com/YiCheng0608/stock-lab/issues/454) AC-1：2026-10 的 201 檔未滿 20 日中，556 個缺日是這種列）。日行情 parser 不收這種列，所以它不是 bar；它是「這天官方確認沒有價格」的證據，不是缺資料，也不補價、不補零。

- **保存**：`no_trade_days` 每個標的每日一列，記 `source`（`twse`／`tpex`）、`endpoint`、`data_as_of`、`raw_payload_id`、`collected_at`。collect 寫入它剛存的行情表（`worker.no_trade_days`，失敗只記在 run 的 `no_trade_days`、不影響 collect）；歷史由 [`no-trade-days`](ops/CLI.md#現有-worker-cli) 從已存 raw 回補。
- **判定**：四個價格欄都存在且都空白（空字串或只有 `-`）才算。上櫃另外也認四個價格欄都存在、而且都正好是 0（`0.00`）的列：舊版面就是這樣表示的（#819）。只缺部分價格的列是格式異常，仍算缺資料；空白和 `0.00` 混在一列的也一樣。只有部分價格是 `0.00` 的列照舊讀成 bar，研究 DB 已存的 2007-04～2011-11 raw 裡，這種列只出現在權證代號。上市 `MI_INDEX` 沒有 `0.00` 的寫法：研究 DB 與正式 DB 的上市四價皆 0 日線都是 0 根，所以上市不認 0。上市取 `parse_twse_all_daily_payload` 用來產生 bar 的同一張表。
- **選哪份 capture**：該交易所該日最新一份「回報日期相符、而且有證券行情表」的 capture（有列但沒有行情表的 capture 跳過，不拿來清掉該日的列），並以它重建該日該交易所的所有列：之後的 capture 改成有價格，舊列就刪掉。休市日官方回「沒有符合條件的資料」或空表時記 `no_data`（不算缺）；沒有任何可用 capture 時記 `missing`。兩者都保留原有的列，coverage 照樣只看已存的列。raw 檔讀不到、不是 JSON 或 SHA-256 不符時，停在該日，回 `failed` 與 `failed_date`。
- **與 bar 的關係**：同一標的同一天已有 bar（例如當日快照有價格）時不寫，coverage 也以 bar 為準。代號在 `instruments` 找不到的股票或 ETF 列只計入 `unmatched`，不寫；同表的權證、債券等代號不計。
- **表上沒有這一列**：不算無成交，仍是缺資料。AC-1 的 88 個這種缺日集中在少數標的、連續數天，多是減資換股期間的停止買賣：落在[減資停止買賣](#減資停止買賣)區間內的，coverage 算涵蓋、原因是 `capital_reduction_halt`（#582）；其餘沒有可對應的來源，不推定。個股頁把其餘的寫成「官方行情表未列此股」（`quote_not_listed`）：那天同交易所已有其他股票的 bar，所以不是收集缺口；整個交易所都沒有 bar 的日子才寫「行情尚未收錄」（`missing_bar_dates`，可回補）。2026-11-04 的副本上 32 檔有前者、0 檔有後者，前者多是減資換股期間連續 5～7 天（[#511](https://github.com/YiCheng0608/stock-lab/issues/511)）。
- **誰讀它**：coverage（`/api/coverage`、回補報表）計入涵蓋。個股頁與行動摘要的覆蓋原因也讀它（`official_no_trade`，[UI_COPY_SPEC §6.1](UI_COPY_SPEC.md#61-資料不足的原因句)），但只用來說明原因：指標、策略、追蹤與「20 日基準還缺幾日」照舊只看 bar，無成交日怎麼處理另議。

### 興櫃名冊

新聞 AI 候選標的常是準備上市櫃的興櫃公司，例如 7808 訊聯智藥、8058 耐特。這些公司不在 `instruments`，以前卡片只能寫「代號未對應到已知標的」。2026-10-29～11-05 正式 DB 的 news_v3 候選裡，對不到名稱的 10 個全是興櫃股（[#512](https://github.com/YiCheng0608/stock-lab/issues/512)）。所以另存 TPEx 的興櫃公司名冊，只拿來替候選標名稱。

- **來源**：TPEx OpenAPI [`mopsfin_t187ap03_R`](https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_R)（興櫃公司基本資料）。格式同上櫃的 `mopsfin_t187ap03_O`，讀 `SecuritiesCompanyCode`（代號）、`CompanyAbbreviation`（簡稱）與民國 `Date`（資料日期）。2026-11-05 那份有 367 家。
- **取得**：當日快照的 collect 每次 1 個請求，存 raw（endpoint、SHA-256、data-as-of）。raw 的 `data_as_of` 是名冊自己的 `Date`（資料日期，與 `emerging_issuers.as_of_date` 相同），不是 collect 日；各列 `Date` 不一致時為空，該份同時被拒收。歷史回補與 catchup 不抓：名冊只有當下的名單。名冊是當下清單、不是交易日報表，所以官方確認無資料的日子也照抓。
- **檢核**：每列的 `Date` 要相同，且不晚於 collect 日；代號不是 4～6 位數字或大寫字母、或沒有簡稱的列略過；同一代號出現兩次，或沒有任何可讀的列，整份拒收。
- **非核心**：取得或解析失敗、或寫入失敗，記 `noncore_warnings` 的 `TPEx emerging issuers unavailable: …`，不寫任何一列，collect 仍為 `success`；run metadata 的 `emerging_issuers` 記 `inserted`／`updated`／`unchanged`／`older` 的列數，失敗時記 `failed`。
- **保存**：`emerging_issuers`（0027）每個代號一列：`symbol`、`name`、`market`（固定 `emerging`）、`as_of_date`（名冊的資料日期）、`raw_payload_id`。新名冊會更新同代號的名稱、資料日期與 raw；資料日期較舊的名冊（重抓舊日）不改。後來不在名冊上的代號保留原列，資料日期停在舊的那天。
- **誰讀它**：只有新聞 API 替 AI 候選標名稱（[NEWS_SPEC §5](NEWS_SPEC.md#5-ai-摘要與推論)），而且只讀資料日期最新那份名冊上的代號，所以已經掛牌上市櫃、或已撤銷興櫃的公司，不會沿用舊名冊標成興櫃。它不是 `instruments`，不建 universe，也不進行情、指標、候選、族群、策略、`/api/stocks` 或規則關聯的名稱比對。沒有興櫃行情；FinMind 有興櫃日價的歷史，[#1428](https://github.com/YiCheng0608/stock-lab/issues/1428) 評估後暫不收（[評估過暫不收的來源](#評估過暫不收的來源)）。

### 成交金額可得狀態

`turnover` 數值欄在來源成交金額缺失或無效時存 `0`，另以 `turnover_status`／`turnover_reason` 保存欄位狀態；consumer 必須讀 status，不能憑數值 `0` 判定來源為零。

| 路徑 | 規則 |
| --- | --- |
| TWSE／TPEx 日行情 | [`parse_twse_daily_rows`／`parse_tpex_daily_rows`](../backend/worker/sources.py) 分別讀 `TradeValue`／`TransactionAmount`：缺失為 `0/unavailable/missing`，無效為 `0/unavailable/invalid`；明確、可解析的非負數（含合法 `0`）為 `available`、reason 為 null。成交額缺失不拒收該筆 bar。 |
| TAIEX | 指數 parser 合成的 `turnover=0` 標 `unavailable/synthetic_index`；升級成真實日 K 的列見[指數日 K](#指數日-k)（量值報表沒有那天時 `unavailable/missing`）。台指期沒有成交金額，`unavailable/not_published`。 |
| 保存 | [`MarketBar`](../backend/app/models.py) 無來源證據時預設 `unknown`；[`_upsert_official_bar`](../backend/worker/pipeline.py) 保存數值、status 與 reason。`unknown` 的 reason 值域另有 `legacy_zero_ambiguous`（數值 0 但無法判定來源為零）與 `legacy_invalid`（負值或 NULL）。 |
| API 與計算 | [`bar_dict`](../backend/app/api.py) 輸出 `turnover_status`（`available`／`unavailable`／`unknown`）與 nullable `turnover_reason`。hot-group 與策略的法人 flow ratio 讀 `MarketBar.volume`（股），只在所需各日成交量皆為有限正值時使用，否則為 unavailable。 |

UI 空白與合法零的顯示規則見 [UI 文案規格](UI_COPY_SPEC.md)。

### 日行情成交量整數規則

成交量以**股**為單位，直接從原值型別判讀，不先轉浮點；有效輸出為 Python `int`，範圍 0～9,223,372,036,854,775,807。缺失或無效成交量拒收該筆 bar，不補零或截整；合法來源零保留。

| 原值或欄位條件 | 規則 |
| --- | --- |
| 別名順序 | TWSE 依 `TradeVolume`→`成交股數`→`成交量`；TPEx 依 `TradingShares`→`成交股數`→`成交量`。只有 `None` 或空白字串改讀下一欄；第一個非空值決定結果，無效主欄不以其他別名補值。 |
| 整數及 Decimal | 接受非 bool 的 `int`，或有限、非負、數學值為整數且未超上限的 `Decimal`。 |
| 字串 | 去除前後空白後須完整匹配 ASCII 十進位數字；可含開頭 `+`、前導零、正確千分逗號，以及小數點後全為零的小數部分，例如 `+1,234.000` 為 1234。 |
| 拒收 | 所有 float（含 `1234.0`）、bool、容器及其他型別；負值、非整數、NaN／Infinity、超上限；字串科學記號、負號、夾字、錯誤分組或內部空白。`1.9`、`12xyz`、`12,34` 都拒收。 |
| TPEx 空結果 | 回報日期檢查通過後，只有沒有表格列的 payload 可列入 `no_data_dates`。 |

### 官方成交筆數

上市、上櫃的盤後日行情表每檔都有「成交筆數」，和收盤價、成交股數在同一份回應的同一列。[#1093](https://github.com/YiCheng0608/stock-lab/issues/1093) 評估後決定存成 `market_bars.trade_count`（可空整數，單位：筆）：來源、資料日期與 raw 就是這根日線自己的 `source`、`data_as_of`、`raw_payload_id`，不另存，也不是新來源（[#1093 決定](https://github.com/YiCheng0608/stock-lab/issues/1093#issuecomment-7210769585)）。正式 DB 從部署那天起由 collect 寫，2024-09-30 起的舊列留 NULL；研究 DB 的歷史從已存的 raw 重讀，不發請求（`worker.cli trade-count reread`，跑法見 [RESEARCH_DB](ops/RESEARCH_DB.md#官方成交筆數的重讀1094)）。migration `0045_market_bar_trade_count`、parser 與寫入由 [#1094](https://github.com/YiCheng0608/stock-lab/issues/1094) 做。名稱寫「官方成交筆數」，和[策略證據](spec/evidence.md)裡回測的「成交筆數」（交易筆數）分開。個股頁現在不顯示。

| 端點 | 表 | 欄名 | 寫法 | 沒有成交時 |
| --- | --- | --- | --- | --- |
| 上市 `MI_INDEX`（`type=ALLBUT0999`） | 「每日收盤行情(全部(不含權證、牛熊證、可展延牛熊證))」 | `成交筆數`（在 `成交股數` 與 `成交金額` 之間） | 整數、千分位逗號 | `0` |
| 上市當日 OpenAPI `STOCK_DAY_ALL` | — | `Transaction` | 整數、無逗號 | 空字串 `""`（和成交股數、成交金額、價格一起空白） |
| 上櫃 `dailyQuotes` | 「上櫃股票行情」「管理股票」 | `成交筆數`（在 `成交金額(元)` 之後） | 整數、千分位逗號 | `0` |
| 上櫃當日 OpenAPI `tpex_mainboard_daily_close_quotes` | — | `TransactionNumber` | 整數、無逗號 | `0` |

- **讀法**：依欄名讀，不靠位置。上市 2004～2026 的抽樣日欄位都相同；上櫃 2020 年前後在「最後買價」「最後賣價」後面多了最後買量、賣量兩欄，`成交筆數` 的位置沒變。空白、`--`、非整數存 NULL，不補零（[`_trade_count_from_row`](../backend/worker/sources.py)：完整的非負整數，可有開頭 `+` 與正確的千分逗號；和[成交量](#日行情成交量整數規則)不同，`12.0` 也是 NULL）。指數、期貨、美股日線不寫。collect 讀哪一份表（當日 OpenAPI 或網站表），就讀那份表同一列的這一欄。抽樣的每一列，成交股數是 0 時筆數也是 0（反之亦然），筆數不大於股數。
- **覆蓋**：研究 DB 上市 2004-02-11～2026-11-13 的 5,602 天、上櫃 2007-04-23 起的 4,808 天，每一根日線指向的 raw 都讀得出這一欄（含之後下市的股票）；2024-09-30 以後的 514 天，raw 在正式 volume（[#1093 回報](https://github.com/YiCheng0608/stock-lab/issues/1093#issuecomment-7210725240)）。2026-11-30 的 `trade-count reread` 補完這些日線：上市、上櫃的 `trade_count` 都沒有 NULL，筆數最小是 1，沒有大於成交股數的；研究 DB 沒有成交股數是 0 的上市櫃日線，所以 `0` 沒有出現。抽 2007-04-23、2014-06-03、2025-06-02 三天和 raw 逐列核對，0 差異（[#1094](https://github.com/YiCheng0608/stock-lab/issues/1094)）。上市 `STOCK_DAY_ALL` 與同一資料日的 `MI_INDEX` 逐檔相同，只差沒有成交的列（`""` 與 `0`）。上櫃 OpenAPI 與 `dailyQuotes` 比的是 2026-11-26：13,832 列逐列相同（[#1094 回報](https://github.com/YiCheng0608/stock-lab/issues/1094#issuecomment-7212393304)）。
- **口徑**：上市表附註「本統計資訊含一般、零股、盤後定價、鉅額交易，不含拍賣、標購」，筆數和成交股數一樣含這些交易。上櫃的表沒有這句附註，但有沒有一般交易（收盤 `---`）而筆數大於 0 的列，所以也含零股等非一般交易。日線 parser 不收沒有收盤價的列，這種列的筆數不進 `market_bars`。成交股數也含這些交易（[#1428 回報](https://github.com/YiCheng0608/stock-lab/issues/1428#issuecomment-7572003319)第 2 節）：成交股數不是千股倍數的股票，上市 2004-02-11 634／673 檔、2023-01-13 941／972 檔，上櫃 2007-04-23 442／520 檔、2023-01-16 735／796 檔；2023-01-13 的 1445 日線 1,556,944 股，其中鉅額 1,500,000 股、盤後零股 943 股、盤中零股 1 股。零股、盤後定價、鉅額的逐檔量要另抓（[鉅額交易](#鉅額交易)、[評估過暫不收的來源](#評估過暫不收的來源)）。
- **限制**：
  - **2020-10-26 起有盤中零股**：零股成交大多變成盤中的小筆數，「平均每筆張數」在這天前後的口徑不同、不能直接比。不拆零股（要另抓零股端點）；用到這欄的假設登記時，自己寫明 2020-10-26 前後怎麼處理。
  - **`STOCK_DAY_ALL` 的 `data_as_of` 是請求日**：daily 18:30 抓時，OpenAPI 常常還是前一個交易日的表（例如 2026-10-30、11-12 存的檔，每列 `Date` 是前一天），collector 那天改讀 `MI_INDEX`。`raw_payloads.data_as_of` 不能拿來對資料日；重讀以日線的 `raw_payload_id` 找 raw。
- **寫入**：和日線其他值同一個規則（[`_upsert_official_bar`](../backend/worker/pipeline.py)）：新列照寫；已有的列值相同不改、NULL 可補（記成 value fill）、值不同保留第一次寫入並記 conflict，`--force` 才改寫；空白的新值不清掉已存的值。collect 補 NULL 時不比成交股數（同日線其他欄位的補值），所以同一根日線的成交股數與筆數可能來自同一天的兩份 raw；補值記在那次 collect run 的 value fill（metadata）。`trade-count reread` 另外要求那份 raw 同一列的成交股數等於日線的 `volume` 才寫。
- **可得時點**：和收盤價同一份盤後回應，T 日收盤後才知道（含盤後定價與零股，最早 14:30 後才定），只能用在 T+1 以後的決策。

### 鉅額交易

上市的逐檔鉅額成交，[#1428](https://github.com/YiCheng0608/stock-lab/issues/1428) 評估後選定（研究候選清單 #1314 第 38 項），**已收進研究 DB** 的 `block_trades`（[#1436](https://github.com/YiCheng0608/stock-lab/issues/1436)，`block-trades backfill`，跑法與覆蓋見 [RESEARCH_DB](ops/RESEARCH_DB.md#上市鉅額交易1436)）：migration 兩邊同 schema、正式 DB 只有 0068 建的空表，正式 daily 不抓（[決定 7572060615](https://github.com/YiCheng0608/stock-lab/issues/1428#issuecomment-7572060615)第 2、3 項）。TWSE 是現有來源。實測見 [#1428 回報](https://github.com/YiCheng0608/stock-lab/issues/1428#issuecomment-7572003319)第 3 節。

- **端點**：`GET https://www.twse.com.tw/rwd/zh/block/BFIAUU?date=YYYYMMDD&selectType=S&response=json`（網站「鉅額交易日成交資訊」`/zh/trading/block/bfiauu.html`，單一證券）。`selectType=M` 是股票組合（序號、股票種數、總股數、總金額；明細要再查），2010-01-15、2023-01-13 0 列、2016-01-15 1 列，不抓。OpenAPI `block/BFIAUU_d`、`_m`、`_y` 只有全市場的量值統計。
- **欄位**：證券代號、名稱、交易別（配對交易／逐筆交易）、交割期別（`T+2日交割`、`T日交割`…）、成交價、成交股數、成交金額，最後一列是「總計」。**沒有買賣方或申報人**。
- **版面**：依欄名讀，認得三種。研究 DB 回補的 `layouts`（[#1436 AC-2](https://github.com/YiCheng0608/stock-lab/issues/1436#issuecomment-7591770470)）：沒有交易別與交割期別（`no_kind`）2005-04-04～2007-05-25；有交易別與交割期別（`kind_settlement`）2007-05-28～2011-12-16；只有交易別（`kind`）2011-12-19 起。全部 5,316 天都是這三種之一。版面沒有的欄存 NULL，不推。
- **表 `block_trades`**：回應一列存一列（兩筆成交可以完全相同，都存；`row_number` 是在回應裡的位置），欄位 `trade_date`、`instrument_id`、`symbol`、`name`、`trade_kind`、`settlement`、`price`、`shares`、`amount`、`source=twse_bfiauu`、`data_as_of`（成交日）、`raw_payload_id`、`collected_at`。「總計」列不存、只核對：股數等於各列加總，金額和各列加總差不超過列數（來源逐列四捨五入：#1428 存的回應有資料的 53 天，7 天差 1～3 元，股數都相符）。代號當天沒有上市日 K 的（受益證券、TDR 等）`instrument_id` 留空、存原代號與名稱。外幣 ETF（代號第六碼 K、M、S、C）的成交價是外幣，成交金額照頁面附註以當日公告匯率換成台幣。
- **0 列與休市**：沒有鉅額成交的交易日回 `stat` OK、0 列，記成已完成 0 列；休市日（例如 2023-01-18～01-27）也回 `stat` OK、0 列，所以只問研究 DB 有上市日 K 的日子。
- **最早可得**：頁面「本資訊自民國94年04月04日起開始提供」；2005-04-04 回 0 列，2005-04-01 回「查詢日期小於094年04月04日」。
- **覆蓋**：一天一個請求、全部標的。研究 DB 2005-04-04～2026-11-13 共 5,316 個交易日、86,218 列，0 列的日子 444 天，集中在 2005～2008；依年的列數、檔數與之後下市的檔數見 [RESEARCH_DB](ops/RESEARCH_DB.md#上市鉅額交易1436)。#1428 的平日整月抽樣是 2010-01 155 列、47 檔（之後下市 6），2016-01 246 列、69 檔（下市 7），2023-01 352 列、72 檔（下市 2）。回補和這三個月逐日相同，只差 2016-01-30 的週六補行交易日（#1428 沒問，8 列）。含下市股，不是倖存者名單。代號也有受益證券、TDR、特別股、舊式權證（研究 DB 沒有的標的）。
- **名稱是現在的**：舊日子的 `證券名稱` 也是來源現在的名稱，例如 2012-08-08 的 `2887` 回「台新新光金」。歷史名稱不能拿它當依據。
- **口徑**：日線的成交股數已含鉅額（[官方成交筆數](#官方成交筆數)）。
- **可得時點**：頁面沒寫；OpenAPI `BFIAUU_d` 2026-12-10 09:24 已有前一天的值。保守 D 日收盤後才知道、**D+1 起可用**：訊號日 T 只能用 `trade_date` < T 的列。
- **上櫃**：只有今年以來、只有名稱的 OpenAPI，查無歷史（[評估過沒有免費來源的資料](#評估過沒有免費來源的資料)）。用它的假設只能是上市單一市場（決定第 1 項：登記時母體寫死成上市，起日用上市有值的最晚起日）。
- **成本**：2005-04-04 起每交易日 1 個，約 5,320 個請求、約 6 小時；每份 0.5～7 KB，raw 約 15 MB，約 6 萬列。

### 權證

上櫃權證的逐檔成交與它對應的標的，[#1428](https://github.com/YiCheng0608/stock-lab/issues/1428) 評估後選定（研究候選清單 #1314 第 39 項），**已收進研究 DB**（[#1443](https://github.com/YiCheng0608/stock-lab/issues/1443)，`warrants backfill`，跑法與覆蓋見 [RESEARCH_DB](ops/RESEARCH_DB.md#上櫃權證與標的1443)）：**0 個行情請求**，重讀已存的上櫃 `dailyQuotes` raw，只寫研究 DB，migration 0069 兩邊同 schema、正式 DB 只有空表（[決定 7572060615](https://github.com/YiCheng0608/stock-lab/issues/1428#issuecomment-7572060615)第 2、3 項）。實測見 [#1428 回報](https://github.com/YiCheng0608/stock-lab/issues/1428#issuecomment-7572003319)第 1 節。

- **表**：`warrants` 一檔權證一列（交易所、代號、名稱、第一天、最後一天、類型 `call`／`put`／`bull`／`bear`、第一天的發行單位、推得的標的 `instrument_id`、推法 `match_method`、規則版本、對不到的原因）；`warrant_underlying_daily` 每個標的每天一列（認購、認售各自的檔數、成交單位、成交金額、新掛牌檔數、發行單位合計，`source=tpex_dailyquotes_warrant`、`data_as_of`）。牛熊證只在 `warrants`。逐檔每日的權證列不存。
- **代號格式**：6 碼、`7` 開頭；最後一碼是數字為認購，`P`、`U` 為認售（`U` 是 `P` 用完之後的認售代號），`C` 牛證、`B` 熊證，`X`／`Y` 是可展延牛／熊證（名稱裡是「展」）。2016-06～2026-11 的 raw 有 3 種欄位版面（17 欄、19 欄的「最後買量(千股)」與「(張數)」），程式依欄名讀。

- **來源**：collector 抓的上櫃 `dailyQuotes`（POST，沒帶 `type`）「上櫃股票行情」表本來就有權證列（代號 `7xxxx`／`7xxxxx`，`P` 結尾是認售），欄位同股票：收盤、開高低、均價、成交股數、金額、筆數、最後買賣價、**發行股數**（權證的發行單位數）、次日參考價與漲跌停。日線 parser 不收這些列。2007-04-23 起每份都有：2007-04-23 181 檔、2016-01-15 3,210 檔、2024-07-15 11,075 檔。
- **對應標的**：已存 raw 的名稱是**當時**的名稱（2024-07-15 和 2026-12-09 `tpex_warrant_issue` 同代號的 8,468 檔，名稱相同 0 檔）。**名稱格式 2016-07 改版**：2016-06 以前名稱沒有標的（「永豐U8」「國泰QP」），2016-07 起改成「標的簡稱＋發行商＋2 碼＋購／售／牛／熊／展＋2 碼」；改版前掛牌的權證到下市都還是舊名稱，不推標的。推法（規則 `tpex_warrants_v2`，[#1480](https://github.com/YiCheng0608/stock-lab/issues/1480)）見 [RESEARCH_DB](ops/RESEARCH_DB.md#上櫃權證與標的1443)：發行商固定是標的簡稱後面那 2 個字（2016-07～2026-11 的新格式權證只有 21 個發行商，都是 2 個字），其餘是標的簡稱；**簡稱會截短**（凌陽創新→「凌陽創」），所以先找當天上櫃證券名稱（當時的）與上市證券名稱裡和它完全相同的，沒有才找以它開頭、而且只有一檔的（「-KY」也比去掉的）。名稱完全對不到時用 `tpex_warrant_issue` 補（1 個請求、存 raw），仍對不到留空並記原因。v1（#1443）取最長前綴，截短的簡稱退到另一檔較短的名稱（凌陽創新的權證對成凌陽），約 691 檔權證對錯，研究 DB 已以 v2 重算（`--reapply`，2026-12-11，[#1480 回報](https://github.com/YiCheng0608/stock-lab/issues/1480#issuecomment-7607878626)）：這 691 檔全部改對，上市標的由 282 檔降為真的對上的 8 檔，`no_name_match` 由 1,374 檔減為 425 檔（多是指數與債券標的，計數見 [RESEARCH_DB](ops/RESEARCH_DB.md#上櫃權證與標的1443)）。v2 在當天名稱有兩檔以上時記 `ambiguous_name`，不用今天的 `tpex_warrant_issue` 挑；`tpex_warrant_issue` 只補當天名稱完全對不到的。上市名稱取自 TWSE 舊頁，回補段落是**今天**的名稱（[RESEARCH_DB「上市舊頁的名稱是今天的名稱」](ops/RESEARCH_DB.md#下市與轉板的標的)），上市標的後來改過名就對不到，碰巧撞到別檔的現名時會對錯；上市、上櫃標的的對上比例要分開看。#1428 以 v1 的最長前綴對當天股票簡稱量的：2016-07-15 10%、2017-01-16 90%、2018～2024 各半年抽一天 92%～97%；對不到的多是簡稱不同（「高端」對「高端疫苗」），可用 OpenAPI `tpex_warrant_issue` 的標的代號與簡稱補。對到的標的 2017-01-16 137 檔（之後下市或轉板 15）、2023-01-16 184 檔（5）、2024-07-15 271 檔（4）。
- **推得出、推不出的**：第一次出現的日子＝掛牌、最後一天＝下市，`發行股數`＝當時的發行單位；**履約價、到期日（下市前）、發行商與投資人的持有沒有歷史**（[評估過沒有免費來源的資料](#評估過沒有免費來源的資料)）。量沒有買賣方向，也分不出新開倉。代號會重複使用，一檔權證以「代號＋第一天」區分。
- **上市權證**：舊頁名稱是今天的，認不出標的，不收（[評估過暫不收的來源](#評估過暫不收的來源)）。用它的假設只能是上櫃單一市場（決定第 1 項）。
- **現行的當日資料**（不回補，只列出）：上市 OpenAPI `opendata/t187ap37_L`（權證基本資料：類型、履約起訖、最後交易日、發行單位、標的簡稱、原始與最新履約價）、`t187ap36_L`（年度發行量概況：發行人、標的代號、申請發行日期，只有最近一年）、`t187ap42_L`（每日成交）；上櫃 `tpex_warrant_issue`（掛牌日、到期日、標的代號、最新履約價與行使比例、累計增發與註銷）、`mopsfin_t187ap37_O`、`mopsfin_t187ap42_O`。都沒有日期參數。
- **可得時點**：同日線，D 日收盤後才知道、D+1 起可用（`warrant_underlying_daily` 的 `data_as_of` 是 D）。
- **量沒有買賣方向**：成交股數與金額是全部成交，分不出買方、賣方，也分不出新開倉；台股權證成交多是造市的發行商對散戶，用它做購售比是代理（[#1428 提問 7572034397](https://github.com/YiCheng0608/stock-lab/issues/1428#issuecomment-7572034397)）。
- **成本**：0 個行情請求、1 個 `tpex_warrant_issue` 請求；2016-06～2026-11-10 研究 DB 有 2,730 份上櫃 `dailyQuotes` raw（含休市日的空表），其中約 550 份（2024-09-30 以後）在正式 volume，用 `--fallback-raw-dir`。逐檔每日約 1,700 萬列，只存每檔權證一列（約 10 萬列）與每個標的每天一列的彙總（約 40 萬列）。

### TAIEX 交易日基準

[`verified_taiex_sessions`](../backend/app/coverage.py) 與 backfill 日期報表的 `taiex_rows` 只計 `exchange=TWSE` 的 TAIEX／TWII index bar；TPEx 同名 index 不增加交易日分母、`taiex_rows` 或普通股票有效 bar 日。交易日校驗要求 active index、日期範圍與 provenance，並可回退到來源與日期相符的 raw `MI_INDEX`；升級成真實日 K 的列以 `MI_5MINS_HIST` 月報核實（[指數日 K](#指數日-k)）。TWSE 基準是兩市場普通股票共用的日期基準，沒有兩市場各自的交易日曆；session 列數不代表欄位可用。

基準從個股歷史的第一天 2024-09-30（`app.coverage.SESSION_BASIS_START`）起算。指數歷史往前到 2023-09-01（[#563](https://github.com/YiCheng0608/stock-lab/issues/563)），這天之前的加權列只是指數資料、不是交易日基準：`MI_5MINS_HIST` 月報只核實這天起的日子；族群分數的催化劑窗口（`pipeline._benchmark_session_dates`）、休眠推定的近 60 個交易日（`pipeline._quote_sessions`）與稽核的加權交易日（`tools/audit`）也都從這天起算。不驗來源的路徑也一樣：`app.coverage.is_index_history`（這天之前、`twse_index_ohlcv` 的加權列）在 `require_provenance=False` 時也不算交易日（有回補 manifest 時 `/api/coverage` 走這條），回補日期報表略過這天之前的指數與台指期列，延伸補抓的已驗證日也不含它們。回測的 score dates 與計畫追蹤的 session（`pipeline.taiwan_bar_dates`）、`industry repair --rescore-days` 重算的日子也都從這天起（PR #565 review），`--start-date` 給得更早也不會多出只有指數的日子。這兩個起點由 [`app.history_settings`](../backend/app/history_settings.py) 決定：沒設定時是上面的 2024-09-30 與 2023-09-01；[研究 DB](ops/RESEARCH_DB.md) 以 `STOCK_SESSION_BASIS_START`、`STOCK_INDEX_HISTORY_START` 把它們提早（只能更早，指數不能晚於個股），`is_index_history` 跟著同一個值（[#692](https://github.com/YiCheng0608/stock-lab/issues/692)）。正式 DB 不設定。

### 回補目標與確定休市日

回補 run 的 `target_met` 有三處：metadata 頂層、`coverage_manifest_summary`、`coverage`。這三處和 `/api/coverage` 的 `summary.target_met` 都用同一條規則（[#479](https://github.com/YiCheng0608/stock-lab/issues/479)）：

- **目標**：`min(65, 窗口請求日數 − 確定休市日)`，已驗證交易日（[TAIEX 交易日基準](#taiex-交易日基準)）達到目標就算達成。
  - 窗口請求日數是平日，加上清單裡的週末交易日（[交易日的判定與週末交易日](#交易日的判定與週末交易日)，#790）。
  - 回補 run 的窗口請求日數含延伸補抓日；短範圍的上限是範圍內的請求日數。
  - run metadata 記 `target_sessions` 與 `confirmed_non_trading_dates`。
  - `/api/coverage` 的 summary 記 `target_ohlcv_taiex_sessions`（扣除後）、`target_ohlcv_taiex_cap`（扣除前）與 `confirmed_non_trading_dates`。
  - `coverage_targets.ohlcv_taiex_sessions` 仍是上限 65；要不要延伸補抓照舊看它，窗口還有空間就往前補。
- **確定休市日**：要同時符合三個條件：
  - 那個週間日沒有成功、含 TAIEX 的 collect；
  - 有官方明確回 no-data 的 collect（status `skipped`）；
  - 這個 no-data 已經確認：回應是在該台北日結束後才取得的（之後的 catchup 或回補），或 daily 對該日記過 `non_trading_day`（23:00 再問一次仍是 no-data）。

  只有當天一次 no-data、沒有確認的日子仍算缺資料。這條規則也決定 catchup 要不要補抓（[重跑與回補](ops/SCHEDULING.md#重跑與回補)），只寫在 `app.coverage.collect_states` 一處。官方休市表（[交易日曆](#交易日曆)）不讀：颱風等臨時休市不在表上（2026-10-23），官方 no-data 兩種都涵蓋。
- **為什麼要扣**：延伸補抓不能早於迄日前 93 日。93 日的窗口約 66～67 個平日，扣掉休市日常湊不到 65 日。例如 run 2266（08/03～11/03）有 67 個平日、5 個確定休市日、驗證到 62 日：舊規則永遠「尚未達成」，新規則的目標是 62，已達成。
- **日期表**：有回補 manifest 或指定了起訖時，`/api/coverage` 把確定休市日列為 `skipped_non_trading`，計入 `skipped_non_trading_dates`；當天有 MOPS 事件列也一樣，不顯示成 `partial`。完全沒有回補 manifest 的快照模式不扣休市日，目標維持 65。

### 交易日的判定與週末交易日

回補與 collect 要送哪些日子給官方來源，規則只有一條：`worker.sources.is_request_date`（[#790](https://github.com/YiCheng0608/stock-lab/issues/790)）。

- **送出的日子**：週一到週五都送。週末只送 `OFFICIAL_WEEKEND_SESSIONS`（`backend/worker/sources.py`）列出的補行交易日，其他週末不送。
- **誰是交易日**：由官方回應決定。平日回 no-data 就是休市，見上節[確定休市日](#回補目標與確定休市日)；週末交易日也一樣，送出後由回應核實。
- **用到這條規則的地方**：
  - backfill 的候選日與延伸補抓日：`calendar_weekday_dates`、`_extension_candidate_dates`。
  - sources 的逐日請求：上市 `MI_INDEX`、上櫃 `dailyQuotes`、`fetch_index_history`。
  - `pipeline.collect`：收到清單裡的週末時，用原日；其他週末照舊推回星期五。
  - 資料稽核 `tools/audit/audit_checks.py`（[#798](https://github.com/YiCheng0608/stock-lab/issues/798)）：從 `worker.sources` 匯入同一份清單，不另抄。
    - `bars_integrity` 的 `weekend_date`：清單上的日子有日線不算違規，其他週末照舊算。
    - `bars_coverage` 的缺口：用 `is_request_date`，清單上的日子沒有日線也列進缺口（2020 年以前休市表是空的，所以記成 `not_in_holiday_table`）；星期日與清單外的星期六照舊不檢查。
- **平日不受影響**：範圍裡、以及迄日前 93 日內都沒有清單日期時，送出的日子、延伸補抓的候選日和 request key，都和 #790 之前一樣。
  - 延伸補抓看的是迄日前 93 日。所以清單日期在範圍外、但在這個窗口內時，會多一個延伸補抓候選日。例如 2016-06-06～08-31 會多出 2016-06-04。
  - 這一天只有要延伸補抓時才會送；範圍內送出的日子不變。
  - 正式 daily 只在週一到週五跑。
  - 清單只到 2018-12，正式 DB 從 2024-09-30 開始，所以正式環境不會用到這份清單。
- **清單從哪裡來**：TWSE `FMTQIK`（每日市場成交資訊）月表，`https://www.twse.com.tw/rwd/zh/afterTrading/FMTQIK?date=<YYYYMM01>&response=json`。
  - 每個月 1 個請求，`data` 每列是一個交易日（民國日期），其中星期六、星期日的列就是週末交易日。
  - 2004-02～2018-12 共 179 個月，2026-11-16 產生。2012-05～2018-12 用研究 DB 已存的 raw，2004-02～2012-04 另發請求；每天出自哪個 raw，列在 #790 的 PR。
  - 休市表（[交易日曆](#交易日曆)）不能用：2020 年以前回 `total 0`。
- **只涵蓋到 2018-12**：2019 年起官方沒有週末交易日。以後若再有，要手動加進清單。
  - **依據**：研究 DB 已存的官方月表。2019-01～2026-11 的 `index-bars backfill`（TWSE `MI_5MINS_HIST`、TPEx `indexInfo/inx` 月表）都沒有週末列：TPEx 指數 2019 年以後的 1,909 列沒有一天是週末，TWSE 也沒有任何週末的 `no_close_row`。
  - 2026-11-16 在 #790 的研究 DB 副本上查，沒有另發請求。
  - 2019 年以後的 FMTQIK 沒有逐月再核對。
- **重產清單**：
  1. 對要涵蓋的每個月抓一次 FMTQIK（研究 DB 有已存 raw 的月份讀 raw）。
  2. 取 `data` 裡日期是週末的列。
  3. 核對上櫃那天也有官方資料（`indexInfo/inx` 月表或 `dailyQuotes`）。
  4. 更新 `OFFICIAL_WEEKEND_SESSIONS`，`backend/tests/test_sources.py` 會檢查每一天都是 2019 年以前的週末。
- **研究 DB 怎麼補**：見 [RESEARCH_DB 的回補表](ops/RESEARCH_DB.md#跑一批)。

### 大盤概況

`market_summaries` 每個交易所每個交易日一列（unique `exchange + trading_date`），回指 raw（`raw_payload_id`），經 `GET /api/dashboard` 的 `market_overview` 提供（契約見 [大盤概況 API 契約](#大盤概況-api-契約)）；只用於顯示，不是策略或候選的輸入（[#275](https://github.com/YiCheng0608/stock-lab/issues/275)）。

| 欄位 | 上市（TWSE `MI_INDEX`） | 上櫃（TPEx `tpex_mainborad_highlight`） |
| --- | --- | --- |
| 指數 | 「價格指數(臺灣證券交易所)」的「發行量加權股價指數」列（2019-04-29 是「加權股價指數」，`sources.TWSE_INDEX_NAMES`，恰好一列）：`收盤指數`；漲跌點數是未帶正負號的 `漲跌點數` 加上 `漲跌(+/-)` 欄的 HTML 標記（`<p style ='color:green'>-</p>`）；漲跌幅是官方 `漲跌百分比(%)`，`change_pct_method=official`。標記為空且點數為 0 是平盤，`X` 或其他標記為 null；標記與百分比正負相反時兩者都存 null | `CloseIndex`、`IndexChange`（帶正負號）；官方沒有漲跌幅，以 `IndexChange ÷ (CloseIndex − IndexChange)`（前一日收市指數）計算，`change_pct_method=derived` |
| 成交金額（元，整數） | 「大盤統計資訊」的「總計(1~15)」，含 ETF、權證等全部證券，`turnover_scope=twse_all_securities`；即一般網站的大盤成交值，等於 OpenAPI `FMTQIK` 的 `TradeValue`（只算股票的「證券合計(1+6+14+15)」不用） | `DailyTradingValue` × 1,000,000，只算上櫃股票，`turnover_scope=tpex_stocks`（10/22 為 225,545 百萬元，等於已收 `dailyQuotes` 四碼普通股成交金額合計） |
| 漲跌家數 | 「漲跌證券數合計」的「股票」欄（不是「整體市場」）：`247(3)` 拆成上漲 247、漲停 3，跌停同理；持平、未成交、無比價（`not_comparable`）；`breadth_scope=twse_stocks` | 上漲、下跌、平盤、漲停、跌停、未成交（含暫停交易）；沒有無比價；`breadth_scope=tpex_stocks` |

- **選表**：依表名（去掉民國日期前綴）、列名與欄名找，不依表格順序或欄位位置；同名的表、列或欄出現兩次就不取。報酬指數表的同名列不用。
- **缺值**：缺表、缺列、缺欄或無法解析的值存 null，不補 0；三張表都沒有才整份拒收。整數只接受數字與正確的千分位。
- **日期**：`MI_INDEX` 的 `date` 與 highlight 的 `Date` 都必須等於請求的交易日，否則整份拒收，不映射到其他日期。
- **寫入**：上市列與 TAIEX bar 由同一次 collect、同一份 `MI_INDEX` raw 寫入（`raw_payload_id` 相同），不另發請求；歷史回補與 catchup 也寫上市列，highlight 只在抓當日快照的 collect 請求。重抓與日行情相同：值相同不改、只補空欄、不同值保留第一次寫入的值（`--force` 才改寫並改指向新的 raw）；寫入筆數記在 collect run 的 `market_summaries`。擷取、解析或寫入失敗記 `noncore_warnings`（`… market summary unavailable for <日期>: …`），collect 狀態與其他步驟不受影響。
- **回補**：`python -m worker.cli market-summary --from --to` 只讀已存的上市 `MI_INDEX` raw（[現有 worker CLI](ops/CLI.md#現有-worker-cli)）；上櫃沒有歷史，上線前的日期沒有上櫃列。

#### 大盤概況 API 契約

`GET /api/dashboard` 的 `market_overview` 只讀 `market_summaries`（來源與欄位規則見 [DATA_SOURCES](#大盤概況)），不新增 route：

```json
"market_overview": {
  "trading_date": "2026-10-22",
  "exchanges": [
    { "exchange": "TWSE", "status": "available",
      "index": { "name": "加權指數", "close": 46041.43, "change": -846.34, "change_pct": -0.0181, "change_pct_method": "official" },
      "turnover": { "value": 933437473560, "scope": "twse_all_securities", "scope_label": "集中市場總計（含 ETF、權證等）" },
      "breadth": { "advancers": 247, "decliners": 756, "unchanged": 74, "limit_up": 3, "limit_down": 5, "unmatched": 7, "not_comparable": 0, "scope": "twse_stocks" },
      "source": { "label": "臺灣證券交易所", "collected_at": "2026-10-22T10:30:05+00:00", "data_as_of": "2026-10-22", "raw_payload_id": 1 } },
    { "exchange": "TPEx", "status": "unavailable", "reason": "row_date_mismatch", "latest_trading_date": "2026-10-21" }
  ]
}
```

- `trading_date` 等於 `dashboard.as_of`；`exchanges` 固定是 TWSE、TPEx 兩項，各自判斷，一邊沒有不影響另一邊。
- 只顯示 `as_of` 當日的列，其他日期的列不代替。`unavailable` 的 `reason`：`no_verified_session`（`as_of` 為 null）、`row_date_mismatch`（該交易所最新一列不是 `as_of`，附 `latest_trading_date`）、`not_collected`（沒有任何列）。
- `change_pct` 是比例（−0.0181 即 −1.81%）；`change_pct_method` 為 `official`（TWSE 官方）或 `derived`（TPEx 依前一日收市指數計算）。`turnover.value` 單位元；`scope` 只有 `twse_all_securities`（`scope_label`「集中市場總計（含 ETF、權證等）」）與 `tpex_stocks`（「上櫃股票」）。上櫃沒有無比價，`not_comparable` 為 null。
- 缺值為 null（`status` 仍為 `available`），不補 0；`source.collected_at` 是該份 raw 的擷取時間（UTC）。

### 指數日 K

加權指數與櫃買指數比照個股，每個交易日一列 `market_bars`（[#552](https://github.com/YiCheng0608/stock-lab/issues/552)；程式 [`worker/index_bars.py`](../backend/worker/index_bars.py)）。

| | 加權（`TWSE`／`TAIEX`，instrument 1391） | 櫃買（`TPEx`／`TPEX`，`index`） |
| --- | --- | --- |
| 開高低收 | `MI_5MINS_HIST?date=YYYYMM01&response=json`：`日期`（民國）、`開盤指數`、`最高指數`、`最低指數`、`收盤指數`（點） | `indexInfo/inx`，form `date=YYYY/MM/01&response=json`：表名「櫃買指數(月查詢)」，`日期`（**西元**）、`開市`、`最高`、`最低`、`收市` |
| 量值 | `FMTQIK`（同參數）：`成交股數`（股）、`成交金額`（元）；hints「單位：元、股」，含大盤、零股、盤後定價及鉅額，不含拍賣、標購（全部證券，同大盤概況的「總計(1~15)」口徑） | `afterTrading/tradingIndex`（同 form）：表名「日成交量值指數」；量欄 2024-12 以前叫 `成交股數（仟股）`、2025-01 起叫 `成交張數`，兩者都是千股，×1,000 存成股；`金額（仟元）` ×1,000 存成元；只算上櫃股票（等價、零股、盤後定價，不含鉅額） |
| `source` | `twse_index_ohlcv` | `tpex_index_ohlcv` |

- **請求**：每個指數每月 2 個請求，一次一個月。collect 抓當日所在月份（每月 1～7 日另抓上個月，讓月底最後幾天在月結束後再讀一次），每天 4～8 個請求；回補用 `worker.cli index-bars backfill`（[CLI](ops/CLI.md#現有-worker-cli)），每個請求間隔 3 秒：2024-09～2026-11 共 27 個月、108 個請求（#552）；往前延到 2023-09-01 是 2023-09～2024-09 共 13 個月、52 個請求（#563）。三家都沒公開精確發布時間；daily 21:30 起跑時當日列已在。
- **驗證**：TWSE `stat` 不是 `OK`、回報的 `date` 不是請求月份、表名不對、欄名找不到或不只一個、某列日期不在請求月份、同一天兩列，整份拒收（記 warning，raw 照存）；TWSE「很抱歉，沒有符合條件的資料」與 TPEx 空表是還沒有交易日。TPEx 量欄名稱不是上面兩種就整月拒收，不猜單位。價格只接受完整的十進位數字；成交量與金額只接受整數。
- **缺值**：沒有收盤的日子沒有列。開高低缺任一個、或高低沒有包住開收時，三個都存 null 並記 `price_reason`（`source_missing_ohlc`、`source_invalid_ohlc`），不用收盤填。量值報表沒有那天（或讀不出）時 `volume` 存 null、`turnover` 0／`unavailable`／`missing`，`volume_raw_payload_id` null；之後的讀取補上時改寫這三欄並記 fill。
- **raw**：`raw_payload_id` 指向開高低收那份月報，`volume_raw_payload_id` 指向量值那份；raw 的 `data_as_of` 是該份月報最後一列的日期（沒有列時是月底）。
- **加權的收盤列**：`MI_INDEX` 寫的收盤列（`twse_index`，交易日基準）原地升級：月報收盤（兩位小數）等於已存收盤才升級，`source`、raw 與開高低量改成月報的值，舊的 `source` 與 raw id 記在 run metadata 的 `upgraded_rows`（舊 `MI_INDEX` raw 不刪）；收盤不同就不升級，記 `close_mismatches` 與 warning；那天留收盤-only，KD 遞迴到第一根，所以加權 KD 從那天起都是 null（`synthetic_index`），直到那天升級。月報有、但沒有已存收盤列的日子不新增（交易日仍只由 `MI_INDEX` 決定），記在 `skipped_dates`；例外是回補 2024-09-30（個股歷史起點）之前的日子：那時沒有 `MI_INDEX` 收盤列可升級，回補直接新增月報的列當指數歷史，這些列不是交易日基準（[TAIEX 交易日基準](#taiex-交易日基準)，#563）。collect 不新增。升級後之後的 `MI_INDEX` 收盤列（含 `--force`）不會把它改回收盤-only，收盤不同時記 conflict。
- **重讀**：同來源已存的列值相同不改、只補空欄、不同值保留第一次的值並記 conflict；`--force` 才改寫（收盤不同的仍記 conflict，標 `forced`）。
- **回補的寫入**：先抓完全部月報再一次寫入、一次 commit（run 狀態同一個交易）。升級後的加權列指向這個 run 的月報，而交易日基準只認 `success`／`partial` 的 run；中途被停的 run 不留任何改過的列，所以加權不會指向一個停在 `running` 的 run（PR #556 review）。
- **交易日基準**：升級後的列指向 `MI_5MINS_HIST` raw，[`_raw_is_date_verified`](../backend/app/coverage.py) 以「同月份、不晚於月報最後一列、不早於 2024-09-30」核實；`index_bar_backfill` run 算官方 run，但不是有界回補 manifest（只有 `run_type=backfill` 才是）。
- **指標**：`technical_indicators`／`technical_features` 照個股算；開高低為 null 的日子讓 KD（遞迴到第一根）為 null、原因 `missing_ohlc`，量為 null 的日子讓窗口內的量均為 null、原因 `missing_volume`（[指標規格](spec/indicators.md)）。回補結束時重建這兩檔的指標列。

### 台指期

臺股期貨（TX）近月，一個 `futures` instrument（`TAIFEX`／`TX`），每個交易日一列（[#552](https://github.com/YiCheng0608/stock-lab/issues/552)；程式 [`worker/futures_bars.py`](../backend/worker/futures_bars.py)）。

- **來源**：期交所 OpenAPI `DailyMarketReportFut`（與 data.gov.tw 11319 的下載同一份），政府資料開放授權條款第 1 版。回傳全部期貨商品最新發布的一個交易日的列（約 2,260 列），沒有日期參數。兩種格式都讀（[#586](https://github.com/YiCheng0608/stock-lab/issues/586)）：
  - CSV（2026-11 起；`Content-Type: application/octet-stream`、UTF-8 帶 BOM、CRLF、約 174 KB）：表頭 19 欄 `日期`（`YYYYMMDD`）、`契約代號`、`到期月份(週別)`、`開盤價`、`最高價`、`最低價`、`最後成交價`、`漲跌價`、`漲跌%`、`合計成交量`（口）、`結算價`、`未沖銷契約數`（口）、`最後最佳買價`、`最後最佳賣價`、`歷史最高價`、`歷史最低價`、`是否因訊息面暫停交易`、`交易時段`（一般／盤後）、`價差對單式委託成交量`；缺值是 `-` 或 `NULL`。欄名對到下面 JSON 的鍵（`futures_bars.CSV_FIELDS`）後照同一套規則讀。
  - JSON（之前的格式）：同樣的列，鍵是 `Date`、`Contract`、`ContractMonth(Week)`、`Open`、`High`、`Low`、`Last`、`Volume`、`SettlementPrice`、`OpenInterest`、`TradingSession` 等。
  - 換日晚：2026-11-09 22:05、23:41 與 11/10 01:39 實測都還是 11/06（週五）的資料，所以 daily（21:30）讀到的通常是前一個交易日。
- **請求**：當日 collect（只在抓當日快照、且不是官方無資料日時）1 個請求（`fetch_json` 的 `text_fallback`：不是 JSON 的 200 回應交回原始 bytes），raw 存在 `taifex` 來源，`data_as_of` 是檔內日期；CSV 的 raw 存成 `{"format": "csv", "encoding": "utf-8", "csv": <全文>}`。
- **近月與換月**：只取 `Contract=TX`、`TradingSession=一般`、`ContractMonth(Week)` 等於近月的那一列；價差單（`202611/202612`）與夜盤不取；日 K 不含夜盤，夜盤只從網站 `futDataDown` 另存（下面的**夜盤**）。session D 的近月是 D 所在月份，D 不早於當月第三個週三（最後交易日；遇休市順延到之後，規則也涵蓋）起改用次一個月份（12 月接下一年 1 月）。換月不做價差還原；每列存 `contract_month`。
- **欄位**：開高低收（`Last`）、`volume`（口）、`settlement_price`、`open_interest`；沒有成交金額，`turnover` 0／`unavailable`／`not_published`。開高低讀不出時存 null、`price_reason=source_missing_ohlc`。
- **存哪一天**（[#586](https://github.com/YiCheng0608/stock-lab/issues/586)）：存**檔內那一天**的近月列，不要求等於 collect 日，也不把檔內資料映射到別的日期。那天要是已驗證交易日（`app.coverage.verified_taiex_sessions`；這次 collect 自己寫入的 TAIEX 日也算），不是就不寫、記 `futures bars skipped TAIFEX TX <日期>: not a verified session`。檔內日期早於 collect 日時另記 `futures bars not yet published for TAIFEX TX <collect 日>: …`：collect 日的列等之後的 collect（隔天 daily 讀到的通常就是它）或補缺補上。collect 的 metadata（`futures_daily_bars`）記 `counts`、`report_dates` 與 `unverified_dates`。
- **讀不到**：回應讀不出（HTML、不是 UTF-8、CSV 少了近月要用的欄或列太短、各列日期不一致）、近月列不只一列、收盤或量讀不出時不寫，記 `futures bars unavailable …`，raw 照存。以上 warning 都是非核心（`futures bars ` 開頭）。
- **重讀**：同一天已存的列值相同不改，不同時保留第一次的值並記 conflict；`--force` 才改寫。另一個來源（下面的網站歷史）已存的列連 `--force` 也不改寫：值相同記 `kept_other_source`（兩份報表同一天，不算 conflict），不同記 conflict。
- **補缺**（[#586](https://github.com/YiCheng0608/stock-lab/issues/586)；`futures_history.fill_recent_gaps`）：每次快照 collect commit 之後（daily 21:30；23:00 重跑只在前一次沒成功時走到這步），檢查 collect 日**之前**最近 10 個已驗證交易日（`GAP_SESSIONS`）有沒有 TX 列。collect 日本身不算：當晚 OpenAPI 還沒換日，隔天的 collect 會存它。都有就不發請求（正常日子 0 個）；有缺就以 `futDataDown` 補缺日中最新的那個月，前一個月也有缺時一起補（最多 2 個月、2 個請求，`GAP_MAX_MONTHS`），更早的缺日留給之後的 collect 或手動 `index-bars futures-history`。網站一直沒有可用近月列的已驗證交易日（`still_missing`），在離開這 10 個交易日的窗口前，每次 daily 都會再發 1～2 個請求，最多約兩週。規則同下面的歷史：只寫 DB 沒有 TX 列的日子、不寫今天。補缺是另一筆 `futures_bar_backfill` run（`trigger=collect`），collect run 的 metadata 只記摘要 `futures_gap_fill`（`missing_dates`、`requests`、`written_dates`、`still_missing`、`run_id`）；失敗只記在那裡，不改 collect 的狀態。以測試資料（fixture）組成的 adapter 不發這個請求。daily 沒寫到時，可手動跑 `worker.cli index-bars futures-collect`（[CLI](ops/CLI.md#現有-worker-cli)）：一次 OpenAPI 讀取加補缺，規則同 collect。
- **歷史**（[#563](https://github.com/YiCheng0608/stock-lab/issues/563)；程式 [`worker/futures_history.py`](../backend/worker/futures_history.py)）：2023-09-01 起 DB 沒有 TX 列的日子，用期交所網站 `futDataDown` 回補，`worker.cli index-bars futures-history`（[CLI](ops/CLI.md#現有-worker-cli)）。條款限制見[官方來源共同限制](#官方來源共同限制)。
  - 請求：`POST https://www.taifex.com.tw/cht/3/futDataDown`，form `down_type=1&commodity_id=TX&queryStartDate=YYYY/MM/DD&queryEndDate=YYYY/MM/DD`，一個自然月一個請求（區間超過約一個月回 HTML「日期時間錯誤」），請求間隔 3 秒（`www.taifex.com.tw` 登記在 `OFFICIAL_HOST_MIN_INTERVAL_SECONDS`）；當月只查到當天。2023-09～2026-11 共 39 個月、39 個請求，一次最多 48 個月。
  - 回應：cp950 CSV，表頭 19 欄 `交易日期`（`YYYY/MM/DD`）、`契約`、`到期月份(週別)`（尾端補空白）、`開盤價`、`最高價`、`最低價`、`收盤價`、`漲跌價`、`漲跌%`、`成交量`（口）、`結算價`、`未沖銷契約數`（口）、`最後最佳買價`、`最後最佳賣價`、`歷史最高價`、`歷史最低價`、`是否因訊息面暫停交易`、`交易時段`（一般／盤後）、`價差對單式委託成交量`；資料列尾端多一個空欄。缺值是 `-`。
  - 近月與欄位：同上面的近月與換月、欄位與缺值規則（只取 `交易時段=一般`、`到期月份(週別)` 去空白後等於近月的列；價差單 `202410/202411` 與盤後不取）。某天有一般時段的列、卻沒有恰好一列可用的近月列，那天不寫，記在 run metadata 的 `unusable_dates` 與 warning。夜盤算下一個交易日，所以那天一般時段開盤前，CSV 已經列出只有盤後列的那一天（2026-11-09 01:15 實測）：記在 `after_hours_only_dates`，不算缺漏、不寫。
  - 拒收：回應不是 cp950、是 HTML 頁、表頭不是那 19 欄、有列少於 19 欄、日期讀不出或不在請求區間、`契約` 不是 TX，整月不寫，記 warning（`futures history unavailable …`），raw 照存。
  - 來源分開：`source=taifex_futdatadown`、raw `source=taifex_web`（raw 的 endpoint 帶查詢區間，`data_as_of` 是當月最後一列）；OpenAPI 的列是 `taifex_daily_futures`／`taifex`。只寫 DB 沒有 TX 列的日子（OpenAPI 已存的那天記 `kept_other_source` 或 conflict，不改寫），所以兩者同一天不重複；寫到昨天為止，今天的 session 留給之後的讀取（PR #565 review）。
  - 寫入：`run_type=futures_bar_backfill`、`source=official` 的 run（不是交易日證據，也不是有界回補 manifest）；先抓完全部月份再一次寫入、一次 commit，中途被停不改任何列；結束時重建 TX 的 `technical_indicators` 與 `technical_features`；重跑冪等。
- **夜盤**（[#1040](https://github.com/YiCheng0608/stock-lab/issues/1040)；`futures_history.collect_night`）：早盤 AI 判讀要用前一晚的夜盤，同一個 `futDataDown` 下載的 `交易時段=盤後` 近月列存進另一張表 `futures_night_bars`，不進 `market_bars`，所以一般時段日 K、指標與回測都不受影響。條款同上面的歷史（使用者同意用 `futDataDown`，#1 [決定 7187492081](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7187492081) 第 6 項；限本機個人研究，Telegram 只送使用者本人，對外公開或分享前要先取得期交所書面同意）。
  - 時點與日期：夜盤是前一個交易日 15:00 到當天 05:00，期交所把它歸在**下一個交易日**，`trading_date` 就是那一天（例：11/23 晚上的夜盤是 `2026/11/24` 的盤後列）。05:00 收盤後才列出（2026-11-24 01:06 實測還沒有當天的盤後列，#1002 [7108563818](https://github.com/YiCheng0608/stock-lab/issues/1002#issuecomment-7108563818)），所以當天一般時段開盤前，CSV 只有那一天的盤後列。保險起見，台北 05:00 前讀到日期是今天的盤後列不寫（`in_progress_dates`）。
  - 請求：每個交易日 08:15 由 serve 的 `night` job 跑 `worker.cli index-bars futures-night`（[排程](ops/SCHEDULING.md#scheduler-容器的排程serve)）：`queryStartDate=queryEndDate=今天`，1 個請求；週末與 DB 交易日曆標休市的日子、或當天夜盤已存時不送請求。手動補抓與整月回補見 [CLI](ops/CLI.md#現有-worker-cli)（`--date`、`--month`，整月也是 1 個請求）。
  - 近月與欄位：近月照上面的規則以 `trading_date` 判定（第三個週三那天起是次月；例：2024-10-16 的夜盤取 202411）；價差單不取；同一天沒有恰好一列可讀的近月盤後列就不寫，記 `unusable_dates`。存 `open`／`high`／`low`／`close`（收盤價）、`change`（漲跌價，**對前一個交易日一般時段的結算價**，不是收盤；`-` 存 null）、`volume`（口）、`contract_month`；夜盤沒有結算價與未沖銷，不存。開高低讀不出時存 null、`price_reason=source_missing_ohlc`；收盤或量讀不出那天不寫。
  - 來源與 raw：`source=taifex_futdatadown`、`data_as_of` 是 `trading_date`，`raw_payload_id` 指向那次下載（raw `source=taifex_web`，endpoint 帶查詢區間，`data_as_of` 是區間最後一天）。拒收規則同上面的歷史（不是 cp950、HTML、表頭不是 19 欄、列太短、日期讀不出或不在區間、`契約` 不是 TX 時整份不寫，run `failed`、錯誤寫在 run 的 `error`，raw 照存；不是 cp950 時 raw 的 `csv` 是空的，連線失敗或非 200 沒有 raw）。
  - run：`run_type=futures_night_collect`、`source=official`，狀態 `success`（那一晚已存，或整月每一晚都可讀）、`already_complete`、`non_trading_day`、`skipped`（job 的 low_memory／git_busy／already_running）、`partial`（還沒列出或沒有可用的近月列，exit 2）、`failed`（exit 1）。metadata 記 `counts`、`nights`、`written_dates`、`unusable_dates`、`in_progress_dates`、`conflicts`、`warnings`。
  - 重讀：同一晚值相同不改（`unchanged`，冪等）；不同時保留已存的值並記 conflict，`--force` 才改寫。

### 期交所期貨、選擇權每日行情與大額交易人

[#1315](https://github.com/YiCheng0608/stock-lab/issues/1315) 評估後選定的兩類期交所網站下載，**只回補進研究 DB**，正式 DB 先不收（[#1315 決定](https://github.com/YiCheng0608/stock-lab/issues/1315#issuecomment-7452077903)）。期交所是現有來源，網站與條款同[台指期](#台指期)；使用者同意把範圍擴到這兩類（#1 [7467691826](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7467691826)）。行情與契約對標的由 [#1333](https://github.com/YiCheng0608/stock-lab/issues/1333) 回補（表名、跑法與讀法見 [RESEARCH_DB](ops/RESEARCH_DB.md#期交所期貨選擇權每日行情1333)：`stock_futures_daily`、`option_daily_summary`、`taifex_contracts`，`taifex-daily backfill`），實跑待部署；大額交易人的 raw 也由它存（只讀商品名稱）；部位由 [#1336](https://github.com/YiCheng0608/stock-lab/issues/1336) 從已存的 raw 讀進 `large_trader_positions`（`taifex-daily large-traders`，0 個請求，[RESEARCH_DB](ops/RESEARCH_DB.md#期交所大額交易人未沖銷部位1336)），實跑待部署。實測見 [#1315 回報](https://github.com/YiCheng0608/stock-lab/issues/1315#issuecomment-7452046481)，最早可得見[各來源最早可得](#各來源最早可得)。

| 資料 | 端點（都是 `POST https://www.taifex.com.tw/cht/3/…`，回 cp950 CSV） | 一次涵蓋 | 欄位 |
| --- | --- | --- | --- |
| 期貨每日行情 | `futDataDown`：年度檔 `down_type=2&his_year=YYYY`（zip）；當年 `down_type=1&commodity_id=all&queryStartDate=…&queryEndDate=…` | 年度檔一整年、全部商品（下拉 1998～2025）；當年一次最多約一個月 | 19 欄同[台指期](#台指期)的歷史（年度檔 1998、2010 是 16 欄，沒有是否因訊息面暫停交易與交易時段；2016 是 17 欄，價差列少最後一格；2017 是 19 欄，反過來只有價差列填最後一格「價差對單式委託成交量」、其他列少這一格；#1333、#1375 實測）；只有契約代號，沒有標的 |
| 選擇權每日行情 | `optDataDown`：同上 | 年度檔一整年（下拉 2001～2025；2023 年分 12 個月檔）；當年同上 | 交易日期、契約、到期月份(週別)、履約價、買賣權、開高低收、成交量、結算價、未沖銷契約數、最後最佳買賣價、歷史最高最低價、是否因訊息面暫停交易；2010 年 16 欄、2016 年 17 欄、2023 年 20 欄（2022-03-04 起加漲跌價、漲跌%，之後加交易時段等；資料列尾端多一格空白，#1333 依 evidence 年度檔實測；2025 年度檔表頭尾端多一個空欄名，2025-12 起再多一欄契約到期日，2025 年起有週五到期的週別 `YYYYMMFn`，#1375 實測） |
| 大額交易人未沖銷部位 | `dlLargeTraderFutDown`、`dlLargeTraderOptDown`（`queryStartDate`、`queryEndDate`） | 最多 3 個月 | 日期、商品(契約)、商品名稱（已下市的標「-已下市」）、買賣權（選擇權）、到期月份（`999999` 全部月份合計、`666666` 週契約）、交易人類別（`0` 全部大額交易人、`1` 特定法人）、前五大與前十大交易人的買方、賣方部位、全市場未沖銷部位數 |

- **用途**（只量了來源與覆蓋，沒有算報酬）：
  - 選股：股票期貨逐檔的基差（期貨對現貨）與未沖銷增減；逐檔的前五／十大交易人多空集中度、特定法人淨部位。
  - 擇時：臺指選擇權的 P/C 比與未沖銷、指數契約的大額交易人部位。[#567](https://github.com/YiCheng0608/stock-lab/issues/567) 對指數條件的結論是不做，擇時類不優先。
- **授權**：期交所[使用條款](https://www.taifex.com.tw/cht/edu/userTerms)第三條，引用或轉載網站內容要先取得期交所書面同意；條款沒有禁止自動化存取的字句，`robots.txt` 是 404，不用登入、沒有驗證碼。所以只在本機研究 DB 用、不散布；**原檔不進 repo**（fixture 用自編數值），Issue、PR 只寫代號、日期與計數；要對外公開或分享前先取得期交所書面同意（[官方來源共同限制](#官方來源共同限制)）。
- **請求**：同 host 間隔 3.5 秒。年度檔約 1～16 MB（zip），解開後期貨 2023 年 36 MB、選擇權 2016 年 138 MB。
- **全歷史的量**（回補前的估計，[#1315 回報](https://github.com/YiCheng0608/stock-lab/issues/1315#issuecomment-7452046481) AC-2）：
  - 行情：期貨年度檔 28＋選擇權 25＋2026 年逐月約 22，合計約 75 個請求、約 10 分鐘，zip 約 350 MB。
  - 大額交易人：每 3 個月 1 個，期貨、選擇權各約 90，合計約 180 個、約 15 分鐘，raw 約 450 MB。
- **存法**（[#1315 決定](https://github.com/YiCheng0608/stock-lab/issues/1315#issuecomment-7452077903)第 3、4 項）：
  - 股票期貨存逐檔逐日（近月開高低收與結算價、全部月份合計成交量與未沖銷），不放 `market_bars`；TX 近月仍照[台指期](#台指期)。
  - 選擇權**不存逐履約價**（每年 100～230 萬列），只存每標的（TXO 與個股）每日的買權、賣權成交量與未沖銷合計；逐履約價留在 raw，要自算波動率指數時再另開單重讀。
  - P/C 比從 TXO 列自己加總：2010-01-04、05、28、29 四天，加總的買賣權成交量與未沖銷和 `dlPcRatioDown` 的四個數字逐日相同。
  - 和 `dlPcRatioDown` 不同的兩處（#1333 以 2010-01、2016-06、2023-06 三個月的年度檔與 P/C 表逐日比對，dev 請求 2 個）：P/C 表的**未沖銷在結算日不含當天到期的契約**（2010-01-20 月選、2016-06 與 2023-06 每個週三的週選或月選；扣掉那個到期月份或週別後相同）；**成交量含盤後時段**（2023-06 的 20 天只加一般時段時沒有一天相同，加上盤後後 16 天相同，其餘 4 天是結算日的未沖銷）。2010-01、2016-06 沒有盤後時段，只差結算日。
  - 大額交易人只存 `999999` 與週契約列，交易人類別 0、1 都存；近月（`YYYYMM`）的列留在 raw。週契約列 2022-11-09 起是 `666666`（全部週契約合計）；之前是當時那一個週別（例如 `201606W2`），沒有週契約的日子是一整列 `-`（#1336 依 evidence 的 2016-06～08 檔實測：TX 64 個交易日裡 51 天有週別列、13 天是 `-`；2004～2010 的檔只有近月與 `999999`）。
- **契約對標的**：每日行情只有契約代號（例如 `CDF`）。現行對照用 OpenAPI `SSFLists`、`SSOLists`（股票期貨與選擇權共用前兩碼，例如 `CA`＝南亞）；已不在現行名單的舊代號，用同期大額交易人檔的商品名稱對研究 DB 的名稱。對不到的留空並列出，不猜（#1315 抽樣：2010 年 `DTF`、2016 年 5 個、2023 年 `SXF`，多半是沒有大額交易人的冷門契約）。
- **可得日**：下載頁註記分兩階段揭示（13:45 收盤的商品未沖銷揭示後、16:15 收盤的商品揭示後），實際上架時間沒有公布、也沒有實測。D 日的資料以 **D+1 開盤起**可用。
- **限制**：
  - **母體小**：有股票期貨的股票只有約 230 檔（2016、2023 年約占研究 DB 上市櫃股票的 13～14%，多是權值與熱門股），**2010 年只有 39 檔**；選股假設的母體只能是這些標的。
  - **個股選擇權太稀疏**：約 40 檔，2023 年一半的標的一年只有 1 天以下有成交，所以**只存摘要**，不建議做逐檔假設。
  - 不是倖存者名單：年度檔與大額交易人檔都留著之後下市的標的（股票期貨 2010、2016、2023 年各有 4、16、2 檔之後下市，例如寶來證、矽品）。
  - 大額交易人：2008-12-17 起最後結算日揭露的未沖銷不含當月到期商品；2022-11-09 起臺股期貨週契約的統計範圍改變。照來源存，不改值。
  - 2003-01～2004-06 的個股選擇權是舊代號（`AAO`、`ABO`…），大額交易人檔 2004-07 才開始，這段的標的要另找對照。
- 正式 DB 之後要收時，改走期交所 OpenAPI（`DailyMarketReportOpt`、`OpenInterestOfLargeTradersFutures`／`Options` 等，開放授權、只有最新一天），每天各 1 個請求，另開單。

### 美股指數

S&P 500、NASDAQ 綜合指數、道瓊工業指數與費城半導體指數的日線，來源 FinMind v4 `USStockPrice`（[#568](https://github.com/YiCheng0608/stock-lab/issues/568)，決定 [6728959423](https://github.com/YiCheng0608/stock-lab/issues/568#issuecomment-6728959423)、[6729020253](https://github.com/YiCheng0608/stock-lab/issues/568#issuecomment-6729020253)；程式 [`worker/us_index_bars.py`](../backend/worker/us_index_bars.py)）。只顯示，不進策略、候選、族群分數、追蹤或回測。用途依 [FinMind 補缺口規則](#finmind-補缺口規則)：Free 方案（匿名，每小時 300 次）、個人非商業、標示「FinMind」、不再散布 raw。

| 代號（`US` 交易所，`index`，`market=US`） | FinMind `data_id` | 指數所有者的版權標示（照抄 FRED 序列頁，#547） |
| --- | --- | --- |
| `SPX` S&P 500 | `^GSPC` | Copyright © 2016, S&P Dow Jones Indices LLC. All rights reserved. |
| `IXIC` NASDAQ 綜合指數 | `^IXIC` | Copyright © 2016, NASDAQ OMX Group, Inc. |
| `DJI` 道瓊工業指數 | `^DJI` | Copyright © 2016, S&P Dow Jones Indices LLC. All rights reserved. |
| `SOX` 費城半導體指數 | `^SOX` | Copyright © 2025, NASDAQ, Inc. |

- **抓取**：獨立指令 `worker.cli index-bars us-collect`（[CLI](ops/CLI.md#現有-worker-cli)），由 serve 的 `us` job 在台北週二至週六 07:30、08:30、09:30 執行（#681：06:30 時 FinMind 都還沒有前一晚，09:30 都有，所以前兩次排在 09:00 開盤前；[scheduler 容器的排程（serve）](ops/SCHEDULING.md#scheduler-容器的排程serve)）；台股 daily（collect）不抓美股（#571）。
- **請求**：`GET https://api.finmindtrade.com/api/v4/data?dataset=USStockPrice&data_id=<代號>&start_date=<起>&end_date=<迄>`，不帶 token，每檔 1 個請求，請求之間至少間隔 2 秒；transport 錯誤、429 或 5xx 隔 5 秒重試 1 次。401／402／403（例如超過上限的 `402 Requests reach the upper limit`）不重試，同一次執行後面的指數也不再請求。
  - 台北日 D 的 `end_date` 是 D 的前一天：美股收盤都在 D 之前。
  - `start_date`：該檔沒有任何列，或已存最早一列晚於 2023-09-01 十天以上時，從 2023-09-01 起，一個請求就抓完歷史；否則從已存最後一列往前 10 天。
  - 四檔都已存到 D 前一個平日時（較早那次已抓到），不發請求，run 記 `already_complete`；`--force` 照樣請求。
  - 先讀完區間並結束讀取交易才發請求，FinMind 慢或卡住時不握著 SQLite 寫鎖。每檔寫入各是一個 savepoint，其中的資料庫錯誤只撤回該檔。
- **回應**：JSON `{"msg": "success", "status": 200, "data": [...]}`，每列 `date, stock_id, Open, High, Low, Close, Adj_Close, Volume`；`date` 是美股交易日（美東日期），價格是指數點數。休市日不回列。
- **休市日**：請求區間內、比回傳的最新一列早、卻沒有列的平日，記為休市，寫進該檔的 `data_quality`（`entity_type=us_index_series`、`entity_key=US:<代號>`、`as_of_date`＝D）的 `checks_json.closed_dates`。最新那一天之後缺的平日不算休市，因為可能只是 FinMind 還沒更新（決定 [6729065016](https://github.com/YiCheng0608/stock-lab/issues/568#issuecomment-6729065016)）。所以美股休市的隔天今日名單的隔夜美股寫「美股尚未更新」；下一個交易日的列進來時，那天同時被記為休市，畫面直接變最新。用這個來源時，最新名單實際上不會出現「美股休市」（#568 review 第 4 點）；看過去日期的名單時，因為只讀預期交易日（含）以前的收盤（[#1626](https://github.com/YiCheng0608/stock-lab/issues/1626)，[美股指數 API 契約](#美股指數-api-契約)），事後記下的休市日會顯示成「美股休市」。2023-09-01～2026-11-06 實測缺的 32 個平日都是 NYSE 休市日。
- **整份拒收**：回應不是 JSON 物件、`status` 不是 200、某列的 `stock_id` 不是該檔、日期讀不出或不在 `start_date`～`end_date`、同一天兩列，或整份沒有任何可用的列時，該檔整份不寫。`warnings` 記 `us index bars unavailable for US <代號> (<data_id>): …`，`data_quality` 記 `failed` 與原因；raw 照存（`source=finmind`），其他檔照常。
- **只退一列**（[#1888](https://github.com/YiCheng0608/stock-lab/issues/1888)）：開高低收讀不出或不是正數（`unreadable_price`）、高低不包住開收（`high_low_outside`）、量不是 0 以上的整數（`unreadable_volume`）時，只有那一天不寫，同一份回應的其他日子照常寫入與更正。
  - 紀錄：run 的 `series.<代號>` 與 `data_quality.checks_json` 的 `rejected_rows`，每筆是 `trading_date`、`reason`、來源的 `open`／`high`／`low`／`close`（量讀不出時另有 `volume`）與 `stored`（那天已有舊值並保留）；同時記 `last_row_date`（回應最後一列的日期，含被退的）。`warnings` 記 `us index bars left out …`。沒有被退的列時這兩欄都不寫。
  - 來源那天有列，所以不算休市日，不進 `closed_dates`。已存的值不被有誤的列蓋掉；來源改正後，下一次收集（回看 10 天內）就補上，並重算那天起的指標。
  - 預期交易日（D 前一個平日）那列被退、也沒有已存的值時，該檔 `status` 是 `row_rejected`，`data_quality` 記 `partial`、缺 `close`；同一天後面的時段會再抓。
  - `data_quality` 一天一列：同一天後來的抓取失敗時，沿用前一次的 `requested`、`rejected_rows` 與 `last_row_date`。
  - **哪天算被退**由讀取端判斷（`app.market_overview.us_rejected`）：那天沒有已存的收盤，而且涵蓋那天的最新一份 `data_quality` 仍列著它。來源補上正確的列，或整列撤掉（當成休市），就自動解除。抓取失敗的紀錄沒有涵蓋範圍，往前找最近一份有涵蓋的。例外：同一天先成功（來源那次已撤掉有誤的列）、之後又抓取失敗時，那天的紀錄被失敗蓋掉，會退回前一天那份、暫時仍算被退，下一次抓取成功就恢復。
- **成交量**：指數本身不交易，指數的量是資料商把成分股的量加總後發布的值，不同指數之間不能比較（決定 [6729139244](https://github.com/YiCheng0608/stock-lab/issues/568#issuecomment-6729139244)）。FinMind 的 0 是「沒有發布」，不是量為 0：
  - 整段回應的量都是 0：該檔存 null，`data_quality` 的 `missing_fields_json` 記 `volume`、`checks_json.volume=not_published`。SOX 目前就是這樣（實測 799 列全是 0），K 線的量欄與成交量均線因此不顯示。
  - 單日為 0、其他日有量：那一天存 null，並記 warning（`us index bars stored no volume for …`）。
  - 判斷依整段回應，不寫死哪一檔：上游開始提供量時就照存。
- **欄位**：開高低收、量照存；`adj_close`＝收盤；`price_reason` null；`turnover` 0／`unavailable`／`not_published`；`source=finmind_us_index`；`raw_payload_id` 指向該次回應（raw 存資料集、`data_id` 與整份回應；`data_as_of` 是回應最後一列的日期，所以一份 raw 涵蓋多個交易日，同 #552 的月報）。
- **重讀與更正**（#568 review 第 1 點，比照台股法人更正）：已存的日子值相同不改。FinMind 自己的列（`finmind_us_index`）遇到擷取時間較晚的新回應、開高低收或量不同時，改成新值（`counts.revised`）；舊值、新值與兩邊的 raw id 記在 run 的 `metadata_json.value_revision_rows`。單日量為 0 存成 null 的列，之後拿到有值的量也照這條補上。比已存列更早的擷取不改，記 conflict。
- **與 FRED 列並存**（決定 [6729023767](https://github.com/YiCheng0608/stock-lab/issues/568#issuecomment-6729023767)）：FinMind 的列寫進同一組 instrument，欄位意義相同，讀取端不分辨來源。既存的 FRED 列（`fred_close`）不覆寫、不刪除；同一天兩邊都有時保留既存列，並記 conflict 與 warning（`us index bars kept …`）。收盤相同也算 conflict，因為來源不同。正式 DB 在 #568 部署前沒有任何美股列。
- **run**：每次執行寫一筆 `run_type=us_index_collect`（`source=finmind`）。`status` 是 `success`（四檔都完成）、`partial`（部分完成，含有 `row_rejected` 的）、`failed`（四檔都 `failed`）、`already_complete`（不發請求）或 `skipped`（job 因 `low_memory`、`git_busy`、`already_running` 跳過，同 daily 記錄跳過的方式）。結束時重建有新增或更正的指數的 `technical_indicators` 與 `technical_features`。重跑冪等，不開維護模式。
- **指標**：開高低齊全，照[指數日 K](#指數日-k) 的一般規則計算，KD 照算；沒有量的指數量均為 null（`missing_volume`）。
- **台股交易日**：美股有些交易日是台股休市日。這些列不是台股交易日，回測的 score dates 只算 `market=TW` 標的的日線（`pipeline.taiwan_bar_dates`）。
- **已不採用：FRED**（#547 到 #568）。`fredgraph.csv` 的 `SP500`、`NASDAQCOM`、`DJIA`、`NASDAQSOX` 只有收盤，而且 S&P 500 晚一天以上才更新（美股 11/05 的收盤到台北 11/07 00:26 才出現）。FinMind 有開高低與量，更新也較早（台北 11/09 07:57 已有 11/06，FRED SP500 還停在 11/05），與 FRED 共有的 798 天收盤逐日相同（[AC-1 查核](https://github.com/YiCheng0608/stock-lab/issues/568#issuecomment-6729001454)）。collect 抓 FRED 的步驟與 `index-bars us-history` 已移除；`fred_close` 的讀取對照（來源名稱、稽核的多日 raw）保留給既有或重建的列。

#### 美股指數 API 契約

`GET /api/candidates` 的 `overnight_us`（#681 起；之前是 `GET /api/dashboard` 的 `market_overview.foreign_indices`，#681 從 dashboard 移除，大盤頁的指數總表也只剩台股三列）：

```json
{ "reference_date": "2026-11-14", "expected_date": "2026-11-13",
  "indexes": [ { "exchange": "US", "symbol": "SPX", "name": "S&P 500", "series_id": "^GSPC", "status": "available",
    "trading_date": "2026-11-13", "expected_date": "2026-11-13", "freshness": "latest",
    "close": 7353.73, "change": -334.89, "change_pct": -0.043557, "change_pct_method": "derived",
    "previous_trading_date": "2026-11-12",
    "source": { "label": "FinMind USStockPrice ^GSPC", "copyright": "Copyright © 2016, S&P Dow Jones Indices LLC. All rights reserved.",
                "collected_at": "2026-11-14T01:30:03+00:00", "data_as_of": "2026-11-13", "raw_payload_id": 812 } }, … ],
  "group_links": { "SOX": ["official-industry-1858340d045a575f", "theme-cowos", "theme-memory", "theme-semiconductor-equipment"] } }
```

每個候選列另有 `overnight_us_links`：該檔的 `groups`（`daily_candidates.groups_json`）有 `group_links` 的族群時列出對應指數（目前只有 `["SOX"]`），否則 `[]`。只顯示，不進分數、排序或名單條件。`indexes` 固定四項，順序同上表，各自判斷：

- `reference_date` 是開盤前看這份名單的台北日：沒帶 `date`（最新名單）時是台北今天；帶 `date` 時是那天的下一個平日（週五的名單是下週一）。名單不存在（`not_computed`）也照樣回。
- `series_id` 是 FinMind 的 `data_id`。`source.label` 依最新一列的來源：FinMind 的列是 `FinMind USStockPrice <data_id>`，FRED 的列（#547）是 `FRED`。
- `expected_date` 是預期的美股交易日：`reference_date` 往前推到最近的平日，週一推到上週五（#547 決定）。
- 每檔只讀日期在 `expected_date`（含）以前的收盤（[#1626](https://github.com/YiCheng0608/stock-lab/issues/1626)）：最新的那一列與它前一列算出 `trading_date`、漲跌與 `freshness`。帶過去的 `date` 時，之後才收盤的列不讀，所以畫面與那天開盤前看到的一樣；`expected_date` 沒有收盤時讀它之前最近一列，照下一條判斷。最新名單的 `expected_date` 是台北昨天以前的平日，不會有更晚的收盤，輸出不受影響。08:45 通知（`worker.notify`）的隔夜美股讀同一個函式，`--dry-run --date` 重播過去的日子也一樣。
- `freshness`：`latest`（`trading_date` 不早於 `expected_date`）、`us_market_closed`（`expected_date` 已記為休市日，而 `trading_date` 是它之前最近一個美股交易日）、`stale`（其他較舊的情況）。休市日讀自該檔最近 5 列 `data_quality` 的 `closed_dates`，不依 `reference_date` 截：休市日要等之後的交易日進來才會被記下（[美股指數](#美股指數)的「休市日」），截掉就永遠判不出「美股休市」。
- `change` 是收盤減去前一筆已存收盤，`change_pct` 是比例，`change_pct_method` 固定 `derived`（來源沒有漲跌欄）。
- **被退的日子**（[#1888](https://github.com/YiCheng0608/stock-lab/issues/1888)，[只退一列](#美股指數)）：只有遇到時才多這兩欄。`rejected_dates` 是被退的日子（`previous_trading_date` 之後、`expected_date` 以前，由舊到新）。其中有一天在 `previous_trading_date` 與 `trading_date` 之間時，漲跌會跨兩個交易日，所以 `change`、`change_pct` 是 null，`change_reason` 是 `base_rejected`。被退的是 `expected_date` 時，照給前一天的收盤與漲跌，`freshness` 仍是 `stale`。早盤判讀與 AI 名單的 `us_indices`（`premarket_input.us_object`）同一規則、同樣的欄位；個股頁見 [indicators 的 API](spec/indicators.md)。
- `unavailable` 的 `reason`：`not_collected`（`expected_date`（含）以前沒有任何列）、`fetch_failed`（`expected_date`（含）以前沒有任何列，且最近一次 `data_quality` 是 `failed`；附 `last_attempt_date`）。
- **費半對應表**（#681 決定 [6869771833](https://github.com/YiCheng0608/stock-lab/issues/681#issuecomment-6869771833)，`app.domain.US_INDEX_GROUP_LINKS`）：`SOX` 對官方產業「半導體」（`official-industry-1858340d045a575f`，即 `canonical_group_id("industry", "Semiconductor")`）與題材「半導體設備」（`theme-semiconductor-equipment`）、「CoWoS 先進封裝」（`theme-cowos`）、「記憶體」（`theme-memory`）。電子零組件、光電、矽光子／光通訊、ABF 載板、AI 伺服器、散熱不對應。其他三檔不對應任何族群。
- 畫面見 [UI_COPY_SPEC §10](UI_COPY_SPEC.md#10-每日候選) 的「隔夜美股」。日 K 走既有的 `GET /api/stocks/US/<代號>/bars`。

### 台股 ADR 日線

5 檔存進正式 DB 的 `us_adr_daily`（[#1792](https://github.com/YiCheng0608/stock-lab/issues/1792)，決定 [7974102230](https://github.com/YiCheng0608/stock-lab/issues/1792#issuecomment-7974102230)，`worker.us_adr_bars`），部署那天開始收，不回補歷史。評估在 [#1610](https://github.com/YiCheng0608/stock-lab/issues/1610)（[提問 7942165310](https://github.com/YiCheng0608/stock-lab/issues/1610#issuecomment-7942165310)、[回報 7973505086](https://github.com/YiCheng0608/stock-lab/issues/1610#issuecomment-7973505086)、[決定 7973648253](https://github.com/YiCheng0608/stock-lab/issues/1610#issuecomment-7973648253)；使用者同意在 #1 [7949893241](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7949893241) 第 2 點）。用途是開盤前兩份 AI 名單的輸入，輸入截止是 08:15；只有挑戰者 `ai_hold_v4`、`ai_short_v4` 讀（[輸入](spec/ai_list.md#第三個挑戰者ai_hold_v4ai_short_v4)），現行版本照舊列為未收集。

- **端點**：FinMind `USStockPrice`，匿名，和[美股指數](#美股指數)同一個資料集。每檔 1 個請求可拿全部歷史，欄位是開高低收、還原收盤與量，沒有盤前盤後；分 K（`USStockPriceMinute`）要付費。使用條件見 [FinMind 補缺口規則](#finmind-補缺口規則)。

  | ADR | 台股 | 最早 |
  | --- | --- | --- |
  | TSM | 2330 | 1997-10-09 |
  | UMC | 2303 | 2000-09-19 |
  | ASX | 3711 | 2000-10-02 |
  | CHT | 2412 | 2003-07-18 |
  | IMOS | 8150 | 2003-07-03 |

- **早上幾點有前一晚的日線**：FinMind 文件寫每天 08:00。2026-12-23 實測有沒有 12-22 那一列，**只量一天，不能當規律**：

  | 台北時間 | TSM | UMC | ASX | CHT | IMOS |
  | --- | --- | --- | --- | --- | --- |
  | 07:12 | 無 | 無 | 無 | 無 | 沒有量 |
  | 07:31 | 有 | 有 | 無 | 無 | 沒有量 |
  | 08:11 | 有 | 有 | 有 | 有 | 有 |
  | 08:31 | 有 | 有 | 有 | 有 | 有 |

  5 檔都在 08:15 前拿得到，但只證明 08:11 已經有，離截止只有 4 分鐘；只靠 07:30 那輪不夠，所以 08:11 另有一個 job。同資料集的四檔指數，2026-11-18～12-22 的 24 個早上有 20 個在 07:30 那輪拿到前一晚的，4 個要到 08:30 那輪。
- **什麼時候抓**：serve 的 `us` job（週二至週六 07:30、08:30、09:30）抓完指數後抓，`adr` job（週一至週五 08:11）再抓一次（[排程](ops/SCHEDULING.md#scheduler-容器的排程serve)）。每檔 1 個請求，間隔與重試同美股指數；已有預期交易日（台北前一個平日）的那檔不請求，所以 5 檔都到齊後不再發請求。08:14 起不再問下一檔。每抓完一檔就寫入。401、402、403 就停，其餘的檔那一輪不請求；指數被拒時那一輪也不抓 ADR。
- **抓多長**：每次往前 30 天，涵蓋春節長假前的收盤。更正舊列與寫入新列在同一個交易，每檔各自成敗，所以同一檔任兩天的還原收盤都來自同一次回應的口徑。
- **`us_adr_daily`**：每（`symbol`、`trading_date`）一列：開高低收、`adj_close`（美元）、`volume`（來源給 0 時留空）、`currency`、`source`（`finmind`）、`raw_payload_id`、`collected_at`、`first_seen_at`。值變了就原地更新並換 `collected_at`、舊值記在 run 的 `adrs.<代號>.revisions`；**`first_seen_at` 是第一次看到那列的時間，永不改寫**。算到達率時只看每次 run 的預期交易日那一列；第一次收集帶進來的舊列不是當天到的。不進 `instruments`、`market_bars`，頁面、策略與早盤判讀都不讀。
- **驗證與拒收**：同美股指數，分成整份拒收與[只退一列](#美股指數)（[#1888](https://github.com/YiCheng0608/stock-lab/issues/1888)）；還原收盤讀不出或不是正數（`unreadable_adj_close`）也只退那一列。已存的值不被有誤的列蓋掉，來源改正後 30 天內的收集會補上；raw 照存。起因：CHT 2026-12-24 的列開盤 52.29 高於最高 52.25，舊規則會讓 CHT 連續 30 天收不到新資料。
- **run 紀錄**：`ingestion_runs.run_type=us_adr_collect`：每檔都有預期交易日是 `success`，有缺是 `partial`，請求的全部失敗是 `failed`，都已有是 `already_complete`，沒有請求是 `skipped`（`skip_reason`）。每檔的 `status` 是 `complete`、`not_there`、`row_rejected`（預期交易日那列被退，也沒有已存的值；整次是 `partial`）、`already_complete` 或 `failed`。有被退的列時，該檔另有 `rejected_rows`（格式同美股指數，還原收盤有誤時另有 `adj_close`）與 `last_row_date`，run 的 `metadata_json` 另有 `warnings`。**`not_there` 不分「還沒到」和「美股休市」**，不維護美股休市日。
- **價格核對**：**TSM 對上**（2026-12-23 核對 2022、2024 兩年）：FinMind 原始收盤價的全年最高、最低、平均，對台積電年報「Closing Price Per ADS」（註明取自 Bloomberg）的同三項，最高、最低都相同（差 0.00 美元），平均差 0.01% 以內。年報沒寫平均怎麼算、有沒有還原股利；對上的是沒有還原的收盤價簡單平均，還原收盤（`adj_close`）與盤中高低都對不上，所以 `adj_close` 沒有核對到。只證明這兩年 TSM 收盤價的口徑，不證明每一天都對。年報只讀來比對，不存檔（[決定 7985443943](https://github.com/YiCheng0608/stock-lab/issues/1792#issuecomment-7985443943)）。
- **限制**：UMC、ASX、CHT、IMOS 四檔的價格仍**未核對**，沒有找到能用的第二個日線來源：Stooq 的 robots 對一般程式全站禁止；Yahoo Finance 的條款禁止自動收集；Alpha Vantage 免費等級要用 email 申請金鑰，條款沒寫能不能存進本機 DB（[#1792 提問 7974388155](https://github.com/YiCheng0608/stock-lab/issues/1792#issuecomment-7974388155)、[決定 7974515772](https://github.com/YiCheng0608/stock-lab/issues/1792#issuecomment-7974515772)）。成交量不當輸入：指數隔天重讀時量幾乎每次都不同，ADR 當天早上的量看起來也是暫時值（推論：12-22 的量不是整百，前兩天都是整百）。

### 交易日曆

TWSE 的年度市場開休市日期，上市與上櫃共用（同 [TAIEX 交易日基準](#taiex-交易日基準)）。實作在 [`worker/trading_calendar.py`](../backend/worker/trading_calendar.py)（抓取與保存）與 [`app/trading_calendar.py`](../backend/app/trading_calendar.py)（分類與推算），[#294](https://github.com/YiCheng0608/stock-lab/issues/294)。

- **端點**：`https://www.twse.com.tw/rwd/zh/holidaySchedule/holidaySchedule?date=<西元年>0101&response=json`，和 `MI_INDEX`、OpenAPI 休市表同屬 TWSE 官方免費網站。回傳 `stat`、`queryYear`、`total`、`fields`（`日期`、`名稱`、`說明`）與 `data`（日期為 ISO）。OpenAPI 版只有當年度，查不到下一年，所以推算用網站版。
- **請求**：daily 的 trading_calendar 步驟（collect 成功後、analyze 之前，結果不影響 run 狀態，[日誌與 run 記錄](ops/SCHEDULING.md#日誌與-run-記錄)）與 `worker.cli trading-calendar`（[現有 worker CLI](ops/CLI.md#現有-worker-cli)），每次抓目標日的年度與下一年度，每天 2 個請求。不屬於 collect，不影響 collect 的核心／非核心狀態。
- **驗證與拒收**：`stat` 不是 `ok`、`queryYear` 不等於請求年度、`fields` 缺這三欄、某列欄數不符、日期無法解析或不在該年度、同一日期出現兩次、名稱為空，整份拒收，該年度不寫入，記在 run 的 `warnings` 與 `years.<年>`。`total=0`、`data` 為空代表該年度尚未公告（2026-10-26 查 2027 年即是如此），不寫入。被拒收或空的回應仍照常存 raw 當證據，只是不寫入日曆表。
- **分類**：名稱含「開始交易」「最後交易」為交易日提示（例：國曆新年開始交易日）；名稱或說明含「放假」「補假」「休市」「無交易」「不交易」為休市（含「市場無交易，僅辦理結算交割作業」與補假日）；兩者都不是記 `unknown` 並警告。2024～2026 年 71 列全部能分類。休市表沒有列出的週間日就是交易日。
- **保存**：`trading_calendar_days` 每個（`exchange`、`calendar_date`）一列：`year`、`kind`（`closed`／`trading`／`unknown`）、`name`、`description`、`source`（`twse_holiday_schedule`）、`collected_at` 與 `raw_payload_id`。raw 照一般規則保存（`run_type=trading_calendar` 的 ingestion run）；回應的 SHA-256 與該端點最近一次已存的 raw 相同時不另存；因為只比最近一份，內容在「有效、空或拒收、有效」之間交替時，同樣的有效內容會再存一份 raw（日曆列內容沒變，仍指向第一份）。內容有差異時整年改寫，該年所有列改指向這份 raw，新增、改分類與移除的日期記在 run 的 `years.<年>`；內容相同時列不動。已有列的年度回應變成空的，保留舊列並警告。
- **推算**：從 T 的隔天往後找第一個不是週末、也不是休市列的日期（最多 31 天）；碰到沒有列的年度（尚未公告或沒抓到）或 `unknown` 列就沒有答案，訊號的日期留空（規則見 [價位、ETF 與生命週期](spec/README.md#價位etf-與生命週期)）。
- **限制**：颱風等臨時休市不在休市表（2024 年 5 天颱風停市與 2026-10-23 都沒有列入），推算不知道，事後也不改寫；確認的臨時休市只記在 daily run 的 `non_trading_day`。官方年中修訂休市表時（例如新增假日），之後算的日期跟著新內容，之前存的訊號不改。

### TPEx 停復牌規則

- `tpex_spendi_today` 的 `Date`、`SecuritiesCompanyCode`、`CompanyName`、`暫停交易`、`恢復交易` 同時容納暫停與恢復公告；collector 保存 raw，非空公告只記一則純文字 notice（collect 結果與 run metadata 的 `notices`），不改 bar 的停牌狀態，也不使 collect 變 `partial`；today／history 取得失敗記非核心 warning（[核心與非核心來源](#核心與非核心來源)），同樣不使 collect 變 `partial`。空列也不證明開市。
- 時間角色分開：row `Date` 是來源資料日；`DateOfSuspendedTrading`／`DateOfResumedTrading` 是事件生效日；collector 的 `data_as_of` 是研究截止；raw `collected_at` 是本系統取得時間。它們都不是官方發布時間。
- `parse_tpex_suspension_history_rows` 的代號欄順序為 `SecuritiesCompanyCode`→`Code`→`證券代號`→`代號`，取第一個非空值後須在 allowlist 內，不改讀其他欄；`Serial` 是編號，不能當代號。
- 同一代號恰有兩列、一列只有可解析的暫停日、另一列只有可解析的恢復日且暫停早於恢復時，合併為一個區間（`resumed_date`、`interval_end`、`resumption_source_row`）；其他形狀逐列處理，`interval_end=null` 的區間會向後無界延長。

### 減資停止買賣

公司減資換發新股時，舊股票在最後交易日之後停止買賣約一週，新股上市（櫃）買賣日恢復。這段期間官方每日行情表（`MI_INDEX`、`dailyQuotes`）沒有該股的列，所以原本看起來像漏抓（[#582](https://github.com/YiCheng0608/stock-lab/issues/582)：3714 富采、4534 慶騰 11/04 最後交易、11/05～11/13 停止買賣、11/16 恢復）。TPEx `tpex_spendi_*` 與 TWSE `TWTAWU` 的「暫停交易」是另一類（重大訊息停牌），不列這種停止買賣。

- **來源**：TWSE `TWTAUU`（股票減資恢復買賣參考價格）與 TPEx `revivt`（減資恢復買賣）都是網站報表，以恢復買賣日的區間查詢（`startDate`／`endDate`）。一個請求回該區間全部的列：2024-09-01～2026-11-30 實測 TWSE 44 列、TPEx 42 列。停止買賣開始前就會列出，例如 11/10 查到的表已有 11/16 恢復的 3714、4534。
- **判定**：停止買賣期間是 `halt_start` 起、到 `resume_date` 前一天為止的交易日（交易日以 TAIEX 為準）。
  - TWSE：「詳細資料」是 `<代號>  ,<YYYYMMDD>`，是那一列公告的日期（[#774 AC-1](https://github.com/YiCheng0608/stock-lab/issues/774)），2015 年以後多數是最後交易日，`halt_start` 取它的下一個日曆日，`last_trade_date` 存這一天。少數列的日期早一個交易日（2025-09 2101 南港、2026-10 4155 訊映：「停止買賣前收盤價格」是下一個交易日的收盤）。所以推出的區間內已存 bar、而且最後一根 bar 的收盤等於「停止買賣前收盤價格」（或該列還沒有價格）時，最後交易日改用那根 bar 的日期，原日期留在 `details_json.stated_last_trade_date`（`last_trade_date_basis = last_bar_before_resumption`；run metadata 記 `moved_past_bars`）。
  - TWSE 同一次停止買賣可能列好幾次，每次公告一列（3536 誠創 2015-03-20 恢復列了 3 次、5906 列了 2 次，#774）。同一 (代號, 恢復日) 的列，除「名稱」「詳細資料」以外的欄有兩種值時（`-`、`--`、空白算還沒給值，跟任何值相容），只略過這一檔。值相容時每列各自照上一點對已存 bar 推區間：推出同一個區間就寫一列（取沒被 bar 移動的那列原列，`details_json.same_resumption_rows` 列出同組各列的「詳細資料」），推不出或推出兩種以上就只略過這一檔，warning 附各列的區間；選出一個區間、但同組有列被 bar 推翻時照寫，被推翻的列另記 warning（`… kept <詳細資料>, rows the bars reject: …`）。因同組列不一致（價格不同或推出 0／≥2 種區間）而略過的那一檔，已存的列不刪不改，記 warning `<交易所> trading halts kept the stored stop of …`，run metadata 記 `kept_on_conflict`（[PR #778 review](https://github.com/YiCheng0608/stock-lab/pull/778#issuecomment-6893689730)）。
  - TWSE「詳細資料」日期**不早於**恢復日的列（[#776](https://github.com/YiCheng0608/stock-lab/issues/776)）：那是公告或更新的日期，不是停止買賣日（2412 中華電 2011-01-25 恢復，詳細資料寫 20110128）。這種列只出現在恢復日 2015-04-16 以前：2011～2014 年 85 列、2015 年 4 列，共 89 列；2015-04-16 以後沒有，正式 DB 目前也沒有。最後交易日改用日線推（`trading_halts._infer_from_bars`）：
    - 取該股恢復日前的最後一根日線 L。L 要符合下面全部條件，才以 L 當 `last_trade_date`，`halt_start` 取 L 的下一個日曆日，到恢復日（不含）為止。`details_json` 保留官方原列（含原「詳細資料」），另記 `last_trade_date_basis = inferred_from_bars`；run metadata 記 `inferred_from_bars`。
    - 不符合就略過這一列，warning `TWSE trading halts rejected: <代號> resuming <恢復日>: …` 寫明原因：
      - 恢復日前沒有任何日線：`no bar before the resumption`。
      - 「停止買賣前收盤價格」是 `-`／`--`／空白：`停止買賣前收盤價格 '--' is not given`。這裡收盤價是唯一的證據，所以跟上一點不同，沒有價格不收。
      - 恢復日 − L 超過 30 個日曆日（`INFER_MAX_DAYS`）：`last bar … is N days before the resumption, over 30`。2017～2024 年 215 列的正常值是 8～21 天；2011～2014 年還沒有 TAIEX 交易日基準，所以用日曆日。
      - L 的收盤不等於「停止買賣前收盤價格」：`last bar … closes X, not 停止買賣前收盤價格 Y`。
      - L 的隔天到恢復日（不含）之間，TWSE 沒有任何其他股票的日線：`no TWSE bars between … and the resumption`。這條擋的是收集缺口：該股沒有日線的那幾天，市場本身要有交易。
    - 校準：不看「詳細資料」，套在 2015-01～2024-09 的 272 列上。267 列跟現行規則推出同一個最後交易日。其餘 5 列：
      - 3149（2016-10-11 恢復）：推出 2016-09-26。「詳細資料」的 09-28 是颱風休市日，停止買賣的交易日相同。
      - 3 列超過上限：3536 的兩列停了 63 天，3312 停了 61 天。
      - 3557：收盤 6.63，不等於價格欄 6.65。
    - 同一 (代號, 恢復日) 也列了日期早於恢復日的列時（2408、2438、3536），推定列當成同組的一列，照上面「同一次停止買賣可能列好幾次」那點選區間。推定列算被 bar 移動過，所以推出同一個區間時：
      - 早列沒被移動，寫早列的原列。
      - 早列也被移動（2408：詳細資料 08-20，日線到 08-25），寫同組第一列，`last_trade_date_basis` 跟著那一列。
    - 正式 collect：恢復日在收集日前 10 天到後 60 天的列，停止買賣開始前推不出來，會記上面的 warning（非核心，collect 仍是 `success`）。開始停止買賣之後，L 就是最後交易日，下一次 collect 就寫得進去。
  - TPEx：「詳細資料」的 HTML 寫明停止買賣日期與恢復買賣日期，`halt_start` 取停止買賣日期；TPEx 沒有最後交易日，`last_trade_date` 留空。同一 (代號, 恢復日) 列了兩種停止買賣日期時只略過這一檔，已存的列同樣保留。
  - 列被略過、記 warning `<交易所> trading halts rejected: …` 的情形：「詳細資料」的代號或恢復日跟該列不一致、讀不到日期，或 TPEx 的停止買賣日期不早於恢復日。TWSE 日期不早於恢復日的列不在此列，改用日線推（上面）。該股在區間內已存 bar、又不是上一點的 TWSE 情形時也一樣（TPEx 明寫停止買賣日期，區間內有 bar 一律略過；官方行情表有價格，以 bar 為準）。
  - 整份不採用的情形：回應的區間跟請求的不同、欄名改變、TPEx `totalCount` 多於列數（回應被截斷），或有列的恢復日在區間外。
- **保存**：`trading_halts` 每個標的、每個來源、每個恢復日一列，記 `exchange`、`halt_start`、`resume_date`、`last_trade_date`、`reason`（`capital_reduction`；面額變更是 `par_value_change`，見[面額變更停止買賣](#面額變更停止買賣)）、`reason_detail`（減資原因，如「退還股款」「彌補虧損」）、`source`（`twse_twtauu`／`tpex_revivt`）、`endpoint`（含查詢區間）、`data_as_of`（查詢那天：collect 的收集日或 CLI 的執行日）、`collected_at`、`raw_payload_id` 與官方原列 `details_json`。
- **重建**：每份可讀的回應對它的區間是完整的。同一來源（`source`）、恢復日落在該區間的已存列都用它重建；減資與面額變更是不同的來源，同一段區間的兩份回應互不刪列（#1349）：
  - 回應不再列出的列刪除（例如恢復日延後，舊列刪掉、新列寫入）。
  - 回應一列都沒有（TWSE「沒有符合條件」、TPEx 空表）而該來源在這個區間已有存列時，不刪任何列，記非核心 warning `<交易所> trading halts empty answer kept N stored rows resuming …`，run metadata 記 `kept_on_empty`：TWSE 的空回應沒有區間與總數可核對，官方誤回一次空表就會刪光區間內的列，若剛好在恢復日後第 10 天就再也查不回來。區間內沒有存列時空回應照常、不記 warning。恢復日不在區間內的已存列不受這次重建影響。
  - 內容改變的列改指向新的 capture；沒變的列保留原 capture。
  - 代號在 `instruments` 找不到的只計入 `outside_universe`，不寫；已下市但主檔還有的標的照寫。
  - run metadata 的 `trading_halts` 依交易所（面額變更依 `source`：`twse_twtb8u`／`tpex_pvchgrslt`）記 `inserted`／`updated`／`unchanged`／`removed`／`outside_universe`／`rejected`／`conflicts`；有用到時另記 `moved_past_bars`、`inferred_from_bars`、`kept_on_conflict`、`kept_on_empty`。被已存 bar 推翻或用日線推不出的列（warning 字首仍是 `… trading halts rejected:`）：整檔沒寫入時算 `conflicts`；同組有別列寫入時只記 warning（`… kept <詳細資料>, rows the bars reject: …`），不算進任何計數（例如 3536 2015-03-20 的晚列）。`rejected` 只數解析時就略過的列。
- **請求**：當日 collect 各 1 個（恢復日在收集日前 10 天到後 60 天）；取得、解析或寫入失敗記非核心 warning（`TWSE trading halts unavailable: …`；面額變更的表是 `TWSE trading halts (par value change) unavailable: …`，兩張表各自失敗、互不影響），collect 仍為 `success`。歷史由 [`worker.cli trading-halts`](ops/CLI.md#現有-worker-cli) 回補，每個交易所、每張表 1 個請求，經同一個官方主機限流。
- **誰讀它**：
  - coverage（`/api/coverage`、回補報表）把期間內沒有 bar 的交易日算進涵蓋，原因是 `capital_reduction_halt`，不列為 `missing_bar_dates`；摘要另計 `halted_to_20`／`halted_to_60`。
  - 個股頁與行動摘要的原因句寫「近 60 個交易日有 N 天減資換發新股停止買賣（… 起，… 恢復）」，取代「官方行情表未列此股」（[UI_COPY_SPEC §6.1](UI_COPY_SPEC.md#61-資料不足的原因句)）；面額變更寫「變更面額換發新股」（`app.trading_halts.HALT_REASON_LABELS`，#1349）。coverage 的原因代號仍是 `capital_reduction_halt`，兩種都算。
  - 個股頁頁首在停止買賣中標「停止買賣中（減資換發新股，預計 YYYY/MM/DD 恢復）」，面額變更是「變更面額換發新股」（個股 API `trading_halt` 的 `reason_label`，[UI_COPY_SPEC §8.2](UI_COPY_SPEC.md#82-個股詳情的第一屏)）；頁面的日子該股有 bar 時不標（TWSE 起日早一個交易日、當天校正的 collect 又失敗時，那天其實有交易）。
  - 跟[官方無成交日](#官方無成交日)一樣，停止買賣的日子只用來說明原因：指標、策略、追蹤與「20／60 日基準還缺幾日」照舊只數 bar（[#582 決定](https://github.com/YiCheng0608/stock-lab/issues/582#issuecomment-6748789255)）。恢復日起照常交易，區間不向後延長，恢復後的缺日照舊判斷。
  - **減資因子**（[#1347](https://github.com/YiCheng0608/stock-lab/issues/1347)）：讀 `reason=capital_reduction` 的列。官方兩個價格（TWSE「停止買賣前收盤價格」「恢復買賣參考價」、TPEx「最後交易日之收盤價格」「減資恢復買賣開始日參考價格」）都讀得到的列，collect 在寫完 `trading_halts` 之後（同一個交易）由 `worker.reduction_factors` 寫一列 `corporate_actions`（`capital_reduction`、恢復日、`price_factor`＝參考價 ÷ 前收，`source=derived:trading_halts`，raw 指向那一列的 capture；[還原因子](spec/indicators.md)）。同一步也讀面額變更的列（`reason=par_value_change`，[#1357](https://github.com/YiCheng0608/stock-lab/issues/1357)），欄名與寫成的 `action_type=par_value_change` 見[面額變更停止買賣](#面額變更停止買賣)。
    - 每次 collect 對全部列重算：讀不到價格的不寫，之後讀到就補；停止買賣列刪除或價格改變時，因子列跟著刪或改；沒變的不寫，重跑寫入 0 列。手動入口是 [`corporate-actions reductions`](ops/CLI.md#現有-worker-cli)。
    - 恢復日到了仍讀不到價格的（collect 窗口內，恢復日在收集日前 10 天內）記非核心 warning `capital reduction factors missing: …`，collect metadata 的 `capital_reduction_factors.resumed_without_reference` 列出全部；寫入失敗記 `capital reduction factors unavailable: …`，collect 仍為 `success`。
    - 有變動時另寫一筆 `run_type=capital_reduction_factors` 的 run（減資與面額變更共用；`affected` 記標的與最早日期），`corporate-actions rebuild --run-id` 照它重算歷史的族群分數等。
    - X4 的 EPS 換算另存 `eps_factor`：TPEx 詳細資料有「每壹仟股換發新股票」時是 1000 ÷ 新股數，否則等於 `price_factor`（[SCHEDULING X4 名單](ops/SCHEDULING.md#x4-名單)）。
    - **只寫正式 DB**：DB 旁有 `research-db.json`（`purpose=research_history`）時拒絕、不寫；研究工具自己讀 `trading_halts`（#1343）。
- **限制**：只涵蓋減資與面額變更（[面額變更停止買賣](#面額變更停止買賣)，#1349）；合併、分割、終止上市等其他原因的停止買賣仍是「官方行情表未列此股」，價格也沒有因子。減資與面額變更的列都接成因子（上面「減資因子」，面額變更自 #1357）。個股頁「資料說明」與市場覆蓋頁的原因標籤依代號 `capital_reduction_halt` 寫在前端，兩種共用「減資或變更面額換發新股停止買賣」，不分是哪一種（[UI_COPY_SPEC §6.1](UI_COPY_SPEC.md#61-資料不足的原因句)）。TWSE 回應裡尚未算出參考價的列（例如 1808 潤隆的價格欄為 `-`）照樣寫區間，因子等價格出來才寫。

### 減資條件

研究 DB 的 `trading_halts` 只有減資停止買賣的期間與原因，沒有減資比例與每股退還金額，減資的大小分不出來（[策略證據](spec/evidence.md)第三十三輪 AR2、第三十五輪 AV1 的限制）。[#1319](https://github.com/YiCheng0608/stock-lab/issues/1319) 評估後選定下面兩個來源，**只回補進研究 DB**；migration 兩邊同一份 schema，正式 DB 只建空表，正式 collect 先不抓明細（[#1319 決定](https://github.com/YiCheng0608/stock-lab/issues/1319#issuecomment-7453054574)第 1、2 項）。都是現有來源，不算新來源。回補寫進 `capital_reduction_terms`（0059），命令 `reduction-terms backfill`（[#1322](https://github.com/YiCheng0608/stock-lab/issues/1322)）的跑法、覆蓋與輸出見 [RESEARCH_DB](ops/RESEARCH_DB.md#減資條件1322)。

- **上市**：`GET https://www.twse.com.tw/rwd/zh/reducation/TWTAVUDetail?STK_NO=<代號>&FILE_DATE=<YYYYMMDD>&response=json`，參數就是 `TWTAUU` 每列的「詳細資料」（`<代號>  ,<YYYYMMDD>`，已存在 `trading_halts.details_json`）。
  - 欄位：股票代號、股票名稱、停止買賣日期、每壹仟股換發新股票、每股退還股款、原股每股配發現金股利、減資並（有償）現金增資股數、每股認購金額、公開承銷／員工認購／原股東認購股數、按股東持股比例每千股認購。
  - 一次停止買賣 1 個請求（約 490 bytes）；全歷史約 400 個請求，同 host 間隔 3.5 秒約 25 分鐘。`TWTAUUDetail` 是 404。
- **上櫃**：`revivt` 的「詳細資料」HTML 已有每壹仟股換發新股票、每股退還股款與現金增資欄，研究 DB 300 列都有值，0 個請求。
- **核對**（[#1319 回報](https://github.com/YiCheng0608/stock-lab/issues/1319#issuecomment-7452957149)）：參考價＝（停止買賣前收盤 − 息值 − 每股退還）× 1000 ÷ 換發股數（`TWTAUU` 的 `formula`），上市抽的 10 列、上櫃 300 列都和官方參考價相差在 0.01 以內。彌補虧損的減資每股退還是 0；上櫃現金減資 89 列中 87 列照面額退還（每股退還＝10 ×（1 − 換發股數／1000））。有除息併辦的列（例如 2016-10 的 2612），所以上市不從兩個價格反推比例，直接抓明細。
- **可得時點**：`TWTAUU`／`revivt` 在停止買賣開始前就列出，比例在董事會決議時決定，但研究 DB 沒有決議全文。研究用保守的 `halt_start`（停止買賣第一天）起才知道比例。
- **存法**（#1322 實作）：`capital_reduction_terms`，一個停止買賣一列，以 `trading_halt_id` 與 `trading_halts` 一對一（停止買賣列被刪時一併刪）；欄位 `new_shares_per_thousand`、`refund_per_share`、`cash_dividend_per_share`（只有上市有）、`capital_increase_shares`、`subscription_price`、`listed`（回應沒有這次停止買賣的列時是 false）、`source`（`twse_twtavudetail`／`tpex_revivt`）、`raw_payload_id`（上市是明細回應，上櫃是該停止買賣自己的 `revivt` raw）、`data_as_of`（上市是詳細資料的日期）、`details_json`（來源欄位原文）。查不到、NA、`-` 或空白的留空，不補零。
- **限制**：同[減資停止買賣](#減資停止買賣)：上市 2011 年、上櫃 2013 年以前沒有。

### 面額變更停止買賣

公司變更股票面額（例如 10 元變 1 元）換發新股時，和減資一樣停止買賣約一週，這段期間官方每日行情表沒有該股的列；恢復後價格依換股率下跳（×2～×20，日線上是 −45%～−95%）。[#1340](https://github.com/YiCheng0608/stock-lab/issues/1340#issuecomment-7472540321) 在研究 DB 查到 2019-08 起 24 次，2019 年以前 0 次。[#1346](https://github.com/YiCheng0608/stock-lab/issues/1346) 評估後確認兩個交易所都有官方表，是現有來源（同一個網站），不算新來源；決定收進 `trading_halts`，正式 DB daily 與歷史、研究 DB 歷史都收（[#1346 決定](https://github.com/YiCheng0608/stock-lab/issues/1346#issuecomment-7477646656)）；由 [#1349](https://github.com/YiCheng0608/stock-lab/issues/1349) 收（下面「收法」）。

- **和減資不是同一個端點**：換參數查不到，是另一組表。證交所在「公告 › 變更股票面額」（`/zh/announcement/change/`），櫃買中心在「公告與法規 › 市場公告 › 上櫃變更股票面額」。兩邊都是一張預告表、一張恢復買賣參考價表。OpenAPI 兩邊都沒有（`t187ap03_L` 只有目前的每股面額，沒有變更日）。
- **上市**：`GET https://www.twse.com.tw/rwd/zh/change/TWTB8U?startDate=<YYYYMMDD>&endDate=<YYYYMMDD>&response=json`，依恢復買賣日的區間查詢。
  - 欄位：恢復買賣日期、股票代號、名稱、停止買賣前收盤價格、恢復買賣參考價、漲停價格、跌停價格、開盤競價基準、詳細資料（`<代號>,<停止買賣日>,<恢復買賣日>`）。兩個價格欄名和 `TWTAUU` 相同。
  - 沒有換股率。換股率在明細 `GET https://www.twse.com.tw/rwd/zh/change/TWTB7UDetail?STK_NO=<代號>&FILE_DATE=<YYYYMMDD>&response=json`（欄位：停止買賣日期、每股換發新股票、變更前面額、變更後面額），但 `FILE_DATE` 是預告的檔案日：多半是最後交易日，有時早一天（6531、7780），歷史上沒有表可以查到它。不用明細時，換股率＝停止買賣前收盤 ÷ 恢復買賣參考價（2019～2026 的 10 列都整除）。
  - 預告表 `TWTB7U`（停止買賣日期、恢復買賣日期、變更股票面額換股率、變更前面額、變更後面額）不吃日期參數，只回現在的預告。`TWTB8UDetail` 回的欄位和 `TWTB8U` 那一列相同。
- **上櫃**：`GET https://www.tpex.org.tw/www/zh-tw/bulletin/pvChgRslt?startDate=<YYYY/MM/DD>&endDate=<YYYY/MM/DD>&response=json`，依恢復買賣日的區間查詢。
  - 欄位：恢復買賣日期、證券代號、證券名稱、最後交易日之收盤價格、恢復買賣開始參考價（欄名和 `revivt` 的「減資恢復買賣開始日參考價格」不同）、漲停價格、跌停價格、開始交易基準價、詳細資料（HTML：停止買賣日期、恢復買賣日期、變更股票面額換股率、變更前股票面額、變更後股票面額）。
  - 預告表 `bulletin/pvChgAnn` 不吃日期參數，只回現在的預告。
- **一次涵蓋**：一個請求回區間全部的列。2019-01-01～2026-12-31 實測上市 10 列（1,485 bytes）、上櫃 14 列（8,025 bytes）。
- **最早可得**：上市 2019 年、上櫃 2019-09-09（[各來源最早可得](#各來源最早可得)）。
- **公式與核對**（[#1346 AC-2](https://github.com/YiCheng0608/stock-lab/issues/1346#issuecomment-7477472555)）：恢復買賣參考價＝停止買賣前收盤 ÷ 換股率，換股率＝變更前面額 ÷ 變更後面額（兩邊 `notes` 的公式），不含息值或退還。#1340 的 24 次 24／24 對到官方列，官方沒有多出的列；參考價和「收盤 ÷ 換股率」差都在 0.01 以內，只有 3093、8937 四捨五入差 0.005。開盤競價基準／開始交易基準價是參考價再取到升降單位，不是因子。
- **公布時點**：換股率在預告表上停止買賣以前就公布（6870 提早 10 天）。上櫃參考價表 `pvChgRslt` 在最後交易日收盤後、停止買賣第一天之前就列，目前只有一例：6870 最後交易日 12-16 的 daily（21:30）抓到的原檔已有這一列，12-15 21:31 的還沒有，停止買賣從 12-17 開始（[#1346 決定](https://github.com/YiCheng0608/stock-lab/issues/1346#issuecomment-7811465042)）。上市 `TWTB8U` 沒實測。研究仍用保守的 `halt_start`（停止買賣第一天）起才知道，同[減資條件](#減資條件)。
- **條款**：網站報表，不是 OpenAPI，和 `TWTAUU`／`revivt` 同一個網站、同一套條款與限流；不用登入、沒有驗證碼。
- **收法**（[#1349](https://github.com/YiCheng0608/stock-lab/issues/1349)，`worker.sources.parse_twse_par_value_payload`／`parse_tpex_par_value_payload`，寫入同[減資停止買賣](#減資停止買賣)的寫入器 `worker.trading_halts`）：
  - `trading_halts` 一次停止買賣一列，`reason=par_value_change`，`source` 上市 `twse_twtb8u`、上櫃 `tpex_pvchgrslt`，`endpoint` 含查詢區間，`details_json` 存官方原列。重建以 `source` 為範圍，不刪減資的列（`uq_trading_halt` 含 `source`，同一檔同一恢復日兩種都有也不衝突）。
  - `halt_start`：上市取「詳細資料」的停止買賣日，上櫃取 HTML 的停止買賣日期。兩邊都寫明第一個停止買賣日，所以區間內已存 bar 就略過這一列（warning `… trading halts (par value change) rejected: …`），不像 `TWTAUU` 依 bar 移動。
  - `last_trade_date`：上櫃留空（同 `revivt`）。上市取該股 `halt_start` 前最後一根已存日線，條件是在 30 個日曆日內（`INFER_MAX_DAYS`）、收盤等於「停止買賣前收盤價格」，`details_json.last_trade_date_basis = last_bar_before_halt`，run metadata 記 `last_trade_from_bars`；不符合時照寫區間、`last_trade_date` 留空，記 warning `TWSE trading halts (par value change) written <代號> resuming <恢復日> without a last trading day, …`。
  - `reason_detail`：上櫃「變更面額 X→Y 元」（例如「變更面額 10→2.5 元」），面額取 HTML 的變更前、變更後股票面額；上市的表沒有面額（在不收的 `TWTB7UDetail`），寫「變更面額」。
  - 上櫃另存 HTML 解析出的值：`details_json` 的 `change_ratio`（變更股票面額換股率）、`par_value_before`、`par_value_after`，讀不到的是 null。
  - 整份不採用（非核心 warning `… trading halts (par value change) unavailable: …`，不寫、不刪）：`stat` 不是 OK（上市 `OK`、上櫃 `ok`）、回應的區間和請求的不同（上市讀 `params`，上櫃讀 `date`）、缺欄、沒有 `data` 陣列、上櫃不是一張表或 `totalCount` 和列數不同、有列的恢復日在區間外。區間內沒有停止買賣時兩邊都回 `stat` OK 與 0 列（2010～2018 實測），這是正常的空區間；它和減資的空回應一樣，已有存列時不刪（`kept_on_empty`）。
  - 略過一列並記 warning：「詳細資料」的代號或恢復日和該列不同、讀不到停止買賣日、停止買賣日不早於恢復日；同一 (代號, 恢復日) 列了兩列、內容不同時略過這一檔，已存的列保留。
  - 請求：collect 每天各 1 個（恢復日 D−10～D+60），在減資的表之後；區間結束在最早可得之前（2019 年以前的歷史 collect）不問。`trading-halts` 回補每個交易所 1 個請求，起日夾到上市 2019-01-01、上櫃 2019-09-09，更早的輸出 `not_published_before`（鍵是 `twse_twtb8u`／`tpex_pvchgrslt`）；`--reason par_value_change` 只問這兩張表、不動減資的列。
  - 預告表（`TWTB7U`／`pvChgAnn`）與 `TWTB7UDetail` 不收：參考價表已有因子，上櫃也已有換股率；代價是要等參考價表列出才知道，上櫃一例是最後交易日收盤後就列（上面「公布時點」），上市沒實測。
  - 正式產品的因子（[#1357](https://github.com/YiCheng0608/stock-lab/issues/1357)，[#1346 決定](https://github.com/YiCheng0608/stock-lab/issues/1346#issuecomment-7477646656)第 5 點）：[減資停止買賣](#減資停止買賣)的因子步驟（`worker.reduction_factors`）也讀 `reason='par_value_change'` 的列，寫成 `action_type=par_value_change` 的 `corporate_actions`（和減資的 `capital_reduction` 分開），`price_factor`＝恢復買賣參考價 ÷ 停止買賣前收盤（TPEx 是「恢復買賣開始參考價」÷「最後交易日之收盤價格」；8070 是 0.1、3093 是 0.250046），`details_json.version` 是 `par_value_change_factors_v1`。X4 的 `eps_factor` 是 1 ÷ 換股率（上櫃 `change_ratio`；上市的表沒有換股率，用 `price_factor`，2019～2026 的上市列兩價都整除，誤差 0）。指標價格基準因此升 `as_of_date_raw_basis/v4`（[還原因子](spec/indicators.md)）。`tools/ops/data_check.py` 與研究工具的 `research_report.load_actions` 都不讀這種列。研究工具以 `portfolio_research.load_market(capital_reduction=True)` 讀它（[策略證據「減資停止買賣的還原」](spec/evidence.md#第-2-步的工具)）。
- **限制**：
  - 含不含下市股無法驗證：24 次的標的到 2026-12-07 都沒有下市。兩張表依日期查、不是依現有清單。
  - 上市的換股率要用兩價相除或 `TWTB7UDetail`；預告表只回現在的，歷史的預告查不到。
  - 同一檔同一恢復日同時有減資與面額變更的停止買賣時（2026-12-08 的正式 DB 沒有這種組合），因子步驟只寫減資那一列，面額變更的不寫：兩張表的參考價相同，各自的因子都已是合併的效果，寫兩列會讓恢復日以前的價格乘兩次。減資的參考價還沒公布時兩列都不寫。這種組合記在輸出的 `overlapping_stops`（代號、恢復日、兩列的因子），恢復日在 collect 窗口內時記非核心 warning `capital reduction factors overlap: …`，兩個因子差超過 0.001 時 warning 寫出兩個值（[#1358 review](https://github.com/YiCheng0608/stock-lab/pull/1358#issuecomment-7491126590)）。
  - 上市 2019 年、上櫃 2019-09-09 以前沒有；#1340 在研究 DB 反查 2019 年以前 0 次，不另找。

### 公司行動欄位

TPEx：

- `stock_dividend_ratio`：只取 `StockDivdendThousandShares` 或 `每仟股無償配股` 第一個非空值，解析後除以 1,000；不得用 `StockDividend`、`權值`、`無償配股率`。
- `reference_price`：只讀 `ClosePriceBeforeExRightsDiviend` 或 `除權息前收盤價`；不得用 `OpeningReferencePrice`／`開始交易基準價`。
- `cash_dividend` 順序：`CashDivdend`→`CashDividend`→`現金股利`→`息值`；只在缺值或空白時看下一欄，第一個非空值只解析一次，非法值不降級。
- 調整因子為 `1/(1+Rf) × (P-C)/P`；沒有可信的現金增資比率與認購價，現金增資不支援。

TWSE：`GET /instruments/{symbol}` 的 `corporate_actions[]` 帶唯讀分類 `source_action_classification`：

| 欄位 | 規則 |
| --- | --- |
| `kind`／`label` | `ex_dividend`／`除息`、`ex_right`／`除權`、`ex_right_and_dividend`／`除權息`、`unknown`／`未知`。 |
| `raw` | `{"field":"Exdividend","value":...}`；原值為字串才保留，否則 null。 |
| `reason` | 依序 `unsupported_source`→`invalid_details`→`missing_official_field`→`alias_conflict`→`identity_mismatch`→`unknown_raw_value`→`trusted_twse_exact_fields`。 |

只有 action source 為 `twse`、標的交易所為 `TWSE`，且 `Code`／`Date`／`Exdividend` 都是非空字串時才分類：`Code` 等於代號、`Date` 是有效 7 碼民國日期且等於除權息日、`Exdividend` 只接受 `息`／`權`／`權息`。別名 `股票代號`／`證券代號`／`除權息日期`／`除權息` 只用於一致性檢查，不補缺值。分類不改 DB、調整因子或 raw。

#### 除權息預告

除權息日之前就公布的表，daily 每次只存 raw，未來的列不寫入 `corporate_actions`（[#1942](https://github.com/YiCheng0608/stock-lab/issues/1942)）。用在 AI 名單的除權息警示，讀法與規則見 [ai_list 除權息預告](spec/ai_list.md#除權息預告)；兩個端點都沒有日期參數，只有當下的預告。

| 交易所 | 端點 | 讀的欄位 | 內容 |
| --- | --- | --- | --- |
| 上市 | `TWT48U_ALL`（和當天事件同一份 raw） | `Code`、`Date`（民國 `1160107`） | 當天與未來的除權息，也含幾天前的列（2026-12-27 抓到 12-22、12-23 的） |
| 上櫃 | `tpex_exright_prepost` | `SecuritiesCompanyCode`、`ExRrightsExDividendDate`（官方拼字；民國 `1160107`） | 約前兩週到後兩週：2026-12-27 那份 68 列，2026-12-15～2027-01-11 |

- **上櫃的其他欄位**（只存在 raw）：`CompanyName`、`ExRrightsExDividend`（`除息`／`除權`）、`StockDividendRatio`、`SubscriptionRatioToNewSharesIssued`、`SubscriptionPricePerShare`、`CashDividend`、`AllocatedForPublicUnderwriting`、`SubscribedByEmployees`、`SubscribedByExistingShareholders`、`SubscribedProRataInThousandShares`。兩張表都含 ETF 與債券 ETF。
- **提早幾天**：上市 2026-11-20～12-25 除權息的 27 檔次普通股，第一次出現在 raw 的日子比除權息日早 10～33 天（中位數 13 天，日曆天）；2026-10-20～12-25 的 42 檔次，前一晚那份列出 41 檔次，漏的是 4155（10-20）。上櫃還沒有逐日的 raw，2026-12-27 那份最遠排到 15 天後。
- **授權**：`tpex_exright_prepost` 登錄在 data.gov.tw [11634 上櫃股票除權除息預告表](https://data.gov.tw/dataset/11634)，政府資料開放授權條款第1版、免費、每日更新；[TPEx OpenAPI](https://www.tpex.org.tw/openapi/swagger.json) 是該中心同意的介接方式（[官方來源共同限制](#官方來源共同限制)）。daily 每天 1 個請求。
- **抓不到、空表、欄位不認得**：collect 記一則非核心 warning，狀態不變；抓得到的內容照樣存 raw。

#### 寫入防呆

每列寫入前（daily 與回補都經 `worker.pipeline._upsert_action`），比較由欄位算出的因子與官方價格比 `減除股利參考價 ／ 除權息前收盤價`（TPEx `DividendDeductedQuote`／`ClosePriceBeforeExRightsDiviend`；TWSE `TWT49U` 的同名欄）。

- **比較方式**：在價格上比，`|欄位因子 × 除權息前收盤價 − 減除股利參考價| > 0.02 元` 判為不符（`ACTION_REFERENCE_TOLERANCE`）。
- **門檻依據**：官方參考價以 0.01 元公布且無條件捨去（TWSE 4912 2026-09-10：97.50 − 0.800477 = 96.6995，公布 96.69），正確的列差距小於 0.01。
- **不比除權息參考價**：用減除股利參考價，不用含現金增資認購的除權息參考價。欄位沒有現增，所以 3691 2026-10-27（現增認股）是 109.00／109.00 ＝ 1，不會被擋；現增由價格還原改用除權息參考價處理（[還原因子](spec/indicators.md)，#394）。
- **不符時**：該列照存 raw 與 `details_json`（加 `factor_check`），但 `cash_dividend`、`stock_dividend_ratio`、`split_ratio` 留空，錯的欄位不進價格還原；有官方除權息價格的列改以官方比還原（[還原因子](spec/indicators.md)）。另寫一列 `data_quality`（`entity_type=corporate_action`、`entity_key=<交易所>:<代號>:<action_type>`、`as_of_date` 為除權息日、`status=factor_mismatch`，`checks_json` 記兩邊的值）。之後同一事件寫入正確值時，這列改為 `complete`。
- **2009 年以前的員工紅利轉增資**（#891）：98-01-01 以前的官方參考價把員工紅利轉增資也算成無償配股（證交所營業細則第 67 條 97 年 1 月修正，配合員工分紅費用化，自 98-01-01 起不列計；[證交所 97 年年報 P24](https://wwwc.twse.com.tw/downloads/zh/about/company/Annual/97/P24.pdf)），欄位只有給股東的配股率，所以有員工紅利股的除權列會差超過 0.02 元。
  - 下面四點都成立時判為通過，`factor_check` 記 `basis: "employee_bonus_before_2009"` 與 `employee_bonus_ratio`，欄位照寫：
    1. 除權息日早於 2009-01-01。
    2. 欄位的配股率大於 0，而且沒有分割比。
    3. `e ＝ (除權息前收盤價 − 現金股利) ／ 減除股利參考價 − 1 − 配股率` 在 0 到 0.06 之間（大於 0、小於等於 0.06），也就是官方比欄位多出的配股率。減除股利參考價不含現增，所以有現增的列也照這個算。
    4. 上市要 `TWT49UDetail` 的 `B. 員工紅利轉增資` 大於 0；上櫃 `exDailyQ` 沒有這一欄，只看前三點。
  - 例子：3514 2008-05-05，每千股 300 股，加上員工紅利 693,450 股；欄位推得 261.54，官方 260.36。
  - 這種列的價格因子固定用官方比（[還原因子](spec/indicators.md)），和欄位留空時相同。
  - 2009 年以後、e 不在範圍內、上市 B ＝ 0、配股率 0 的列照舊擋下。
- **沒有官方價格的列**（daily 的 `TWT48U_ALL`）：不比，照舊寫入；之後的回補會以 `TWT49U` 覆寫並核對。
- **沒有明細的參考價列**（早於 2005-01-25 的上市含權列，`details_json.factor_source` 是 `twt49u_reference`，見[除權息回補](#除權息回補)，#821）：欄位刻意留空，不比、不寫 `factor_mismatch`。因為不比，下一點的「已核對的列不被覆寫」也套用在它身上：同一事件已有通過核對的列時，參考價列整列不寫。
- **已核對的列不被覆寫**：同一事件（標的、日期、`action_type`）已有帶官方價格且通過核對的列時（回補寫入的，或 TPEx daily 寫入的），沒有官方價格的列（daily 的 `TWT48U_ALL` 重抓）整列不寫，因子、`details_json` 與 raw 連結都不變；daily 只新增還沒有的事件。沒有官方價格的既有列照舊由 daily 覆寫。

#### 除權息回補

`worker.cli corporate-actions sync`（[現有 worker CLI](ops/CLI.md#現有-worker-cli)）每個日曆月發一個請求，raw 每份回應只登錄一列，`data_as_of` 寫它涵蓋的區間（例如 `2026-09-01~2026-09-30`）。

| 來源 | URL | 用到的欄位 |
| --- | --- | --- |
| TWSE 除權除息計算結果表 | `https://www.twse.com.tw/rwd/zh/exRight/TWT49U?startDate=YYYYMMDD&endDate=YYYYMMDD&response=json` | `資料日期`、`股票代號`、`股票名稱`、`除權息前收盤價`、`除權息參考價`、`權值+息值`、`權/息`、`減除股利參考價`。區間內沒有事件時只回 `stat`「很抱歉，沒有符合條件的資料!」。 |
| TWSE 計算結果明細 | `https://www.twse.com.tw/rwd/zh/exRight/TWT49UDetail?STK_NO=<代號>&T1=YYYYMMDD&response=json` | `(每股配發現金股利)除息`（`3 元／股`）、`A. 按普通股股東持股比例每千股無償配股`（`100 股`）；其餘現增欄位只保存。只對 `權/息` 含「權」的列請求。 |
| TPEx 除權除息計算結果表 | `https://www.tpex.org.tw/www/zh-tw/bulletin/exDailyQ?startDate=YYYY/MM/DD&endDate=YYYY/MM/DD&response=json` | 21 欄（`除權息日期`、`代號`…`按持股比例仟股認購`）逐一對應 `tpex_exright_daily` 的英文欄名後，以 daily 同一個 parser 解析；回應的 `date` 須等於請求區間。 |

- **TWSE 對應**：`息` 列的現金股利是 `權值+息值`；含「權」的列取明細的每股現金股利，配股率見下一點。明細讀不到時該事件不寫入、記 warning，run 為 `partial`；例外是早於 2005-01-25、明細回 `{"stat": "無相關資料"}`（沒有 `data`），而且這列 `除權息前收盤價`、`除權息參考價` 都是正數（`sources._twse_detail_unpublished`；TWSE 沒有公布這段的明細，2005-01-24 2888 沒有、2005-01-25 2825 有，#821）：事件照寫，`cash_dividend`、`stock_dividend_ratio` 留空，`details_json` 記 `factor_source: "twt49u_reference"`、`detail: null` 與那份空回應的 `detail_sha256`。還原因子由 `除權息參考價／除權息前收盤價` 決定（[還原因子](spec/indicators.md)，欄位空白時就用官方比）。例外：`除權息參考價` 與 `除權息前收盤價` 差在 0.02 元內時，空白欄位的因子 1 已重現參考價，照用因子 1，不是官方比（2004-02-11～2005-01-24 的 370 列裡只有 2343 精業 2004-12-20：10.50／10.49，官方比 0.999048，差不到 0.1%）。寫入防呆與 `corporate-actions check` 都不比這種列，也不寫 `factor_mismatch`；sync 與 check 的輸出另外計 `reference_factor_rows`。transport 失敗、明細回其他 stat 或空表、只有別檔的列、官方價格缺一，或 2005-01-25 起明細讀不到，仍照上面跳過、記 warning。`details_json` 保留 `TWT49U` 全部欄位、`detail` 與 `detail_sha256`，並補 `Code`／`Date`／`Name`／`Exdividend`，讓上面的分類照常運作。
- **TWSE 配股率**（`sources._twse_stock_ratio`）：明細的每千股無償配股只印到小數一位（2442 2026-09-08 印 `71.1 股`，實際 0.07111516），印出值 ÷ 1,000 最多差 0.00005。TWSE 用精確比率算參考價，所以從同一列的價格反推：沒有現增時 `(除權息前收盤價 − 現金股利) ／ (除權息前收盤價 − 權值+息值) − 1`（`權值+息值` 六位小數、未捨去）；明細有現增（`C. (有償) 現金增資` 或 `按股東持股比例每千股認購` 大於 0）時，分母改用不含認購的 `減除股利參考價`。存哪個值：
  - 反推值與印出值相差不到 0.000001：存印出值（`used=printed`）。
  - 相差不超過半個印出單位（0.00005）：存反推值（`used=derived`，精度為 TWSE 計算時用的比率）。
  - 相差更多：存印出值，標 `disagrees=true`，交由寫入防呆判斷（印出值與價格不一致就會被擋）。
  - 沒有印出值、沒有收盤價或現金股利、分母不是正數：存印出值、不反推。
  - `details_json.stock_ratio_source` 記 `printed`、`from`（`權值+息值` 或 `減除股利參考價`）、`derived`、`used` 與 `disagrees`。`disagrees` 的例子：8104 2025-09-16、1529 2026-07-21、2614 2026-10-06（有現增，印出值都通過價格核對）。
- **與 daily 同一列**：`action_type` 與 daily 的規則相同（TWSE 一律 `corporate_action`，TPEx 含「息」為 `ex_dividend`），所以回補覆寫 daily 寫的同一列，不會多出第二列。
- **拒收**：回應區間或列的日期不在請求區間內、欄位缺漏、`stat` 不是成功時，整次 sync 失敗、不寫 DB。

### 重大訊息日期查詢

MOPS `t05st02`（[#464](https://github.com/YiCheng0608/stock-lab/issues/464)）一次 POST 回一個日曆日的全市場重大訊息清單，`t187ap04_L`／`mopsfin_t187ap04_O` 只是最新公告的快照，不能證明某日沒有公告，所以事件覆蓋只看這個來源（`worker.mops_events`）。

- **請求**：body `{"year":"<民國年>","month":"MM","day":"DD"}`，每個查詢日 1 個請求；同一 host 間隔至少 3 秒（`OFFICIAL_HOST_MIN_INTERVAL_SECONDS`）。raw 存在 `mops` 來源，`data_as_of` 是查詢日。
- **回應**：`code=200`、`message=查詢成功`，`result.titles` 依序為 發言日期、發言時間、公司代號、公司名稱、主旨、詳細資料；`result.data` 每列是這六欄，第六欄的 `parameters.marketKind` 是 `sii`（上市）、`otc`（上櫃）、`rotc`（興櫃）、`pub`（公發）。只取 `sii`／`otc`，分別寫成 TWSE／TPEx 的事件。`marketKind` 與公司名稱是**查詢當下**的市場別與名稱，不是發言當時的：已下市公司的舊列標 `pub`（2018-03-15 的 2448 晶電、2013-03-15 的 2311 日月光），名稱也換成今天的（2823 的舊列寫「凱基人壽」）。所以正式 DB 的 `events` 沒有下市股的重大訊息，raw 裡有（研究 DB 由 #1277 補上，見下面「研究 DB 的對標的」）；轉板公司轉板前的列也標新市場（[#1270 回報](https://github.com/YiCheng0608/stock-lab/issues/1270#issuecomment-7430706606)）。
- **時間範圍**：查 D 日的清單含 D 日到查詢當下的公告，加上 D−1 日 17:30 之後的公告。事件日期一律用列上的發言日期，不是查詢日；D 日晚於查詢時間的公告，下一次查 D+1 日時寫入（唯一鍵去重）。覆蓋記錄查詢時間 `fetched_at`，覆蓋只對自己的查詢日（`query_date`）成立，不依 run 的 `data_as_of` 或狀態推定到別天。
- **補查週末與連假**：daily 只在週一到週五跑，週五與連假前一天的晚間公告在沒有人查的週六或假日清單裡。所以 collect 查完目標日後，也補查回看 14 個日曆日內、第一個已核實日之後、目標日之前所有還沒核實（含 partial）的日曆日（`worker.mops_events.gap_dates`），例如週一補查週六、週日，連假後第一天補查整段假日，前幾天查詢失敗的日子也一併重查。補查結果記在 collect run 的 `event_gap_coverage`；回看範圍內沒有任何已核實日時不補查，歷史由 `events backfill` 回補。
- **覆蓋判定**：回應成功且可讀時，有 D 日的 `sii`／`otc` 列就是已核實（`verified_dates`），沒有就是已核實空日（`empty_dates`）。傳輸失敗、`code` 不是 200、沒有表格、欄名改變、列的發言日期不是 D 或 D−1、缺代號或主旨時，D 日記 `partial`，不推定為空，也不寫該次的事件；warning 以 `MOPS event list unavailable` 開頭，是非核心。
- **與快照同一則**：同一標的、同日、同型別，發言時間相同、主旨相同（不計 #204 的「（發言時間 HH:MM:SS）」後綴）就是同一則。快照寫的列有說明全文時，日期清單不覆寫它；標題相同但發言時間不同時另存一列，標題加發言時間。
- **寫入時機**：daily 與 catchup 的 collect、回補（`OfficialMarketDataAdapter`）都查目標日；另可用 `events backfill` 只回補事件（[CLI](ops/CLI.md#現有-worker-cli)）。`mops_events` 資料品質列在已核實時為 `complete`，之後的失敗不把它降回 `partial`；跨 run 讀覆蓋時，同一日以較強的證據為準（已核實／空日 > partial > 快照的 unsupported，同級取較新的 run）。
- **研究 DB 的對標的**（`events reread`，[#1277](https://github.com/YiCheng0608/stock-lab/issues/1277)，跑法見 [RESEARCH_DB](ops/RESEARCH_DB.md#下市與轉板股的重大訊息重讀1277)）：正式 DB 照上面只收 `sii`／`otc`、以「今天的市場別＋代號」找標的。研究 DB 另外重讀已存的清單，**不看 `marketKind`**，以「代號＋發言日期落在標的第一根到最後一根日線之間、不分交易所」對標的：下市股的 `pub` 列對到下市標的，轉板公司轉板前的列對到舊交易所的標的（新交易所標的上已有的那一列保留，同一則公告兩個標的各一列），collect 沒寫的 `sii`／`otc` 列補上。不放寬天數；日線範圍外、`rotc`（研究 DB 沒有興櫃標的）、兩個標的都在範圍內，以及[日線排除清單](ops/RESEARCH_DB.md#研究工具的日線排除清單)的 `code_reuse` 範圍都不寫，只計數。

### 經理人異動

研究 DB 沒有經理人的到任與離職（[策略證據](spec/evidence.md)第三十一輪的「研究 DB 沒有的」）。[#1319](https://github.com/YiCheng0608/stock-lab/issues/1319) 評估後決定**從研究 DB 已存的 `events` 主旨分類**，只寫研究 DB；0 個請求，不是新來源，也不是新端點（[#1319 決定](https://github.com/YiCheng0608/stock-lab/issues/1319#issuecomment-7453054574)第 1、2 項）。正式 DB 的 `events` 已經每天收主旨，不另抓。分類結果寫進研究 DB 的 `management_changes`（[#1324](https://github.com/YiCheng0608/stock-lab/issues/1324)，0060；正式 DB 只有空表），命令、覆蓋與輸出見 [RESEARCH_DB](ops/RESEARCH_DB.md#經理人異動1324)。

- **來源**：[重大訊息日期查詢](#重大訊息日期查詢)的主旨與發言時間（`t05st02`）；#1277 之後研究 DB 的 `events` 含下市股。
- **試算**（[#1319 回報](https://github.com/YiCheng0608/stock-lab/issues/1319#issuecomment-7452957149)，規則不是定稿）：主旨裡職稱（總經理、執行長、財務主管、會計主管、發言人、代理發言人、稽核主管、研發主管、董事長）之後出現異動字詞；「代子公司」不算，「補充、更正、簡歷」另計。本公司的公告 2010 年 1,452 則（705 家，其中之後下市 89 家）、2016 年 1,683 則（753 家，71 家）、2023 年 1,836 則（904 家，19 家）。
- **規則 `management_change_v2`**（[#1355](https://github.com/YiCheng0608/stock-lab/issues/1355) 範圍第 1 點，寫死在 [`worker.management_changes`](../backend/worker/management_changes.py)；要改就換版本號，以 `--reapply` 重寫。v1（[#1324](https://github.com/YiCheng0608/stock-lab/issues/1324)）的規則在該檔的 Git 歷史，和 v2 的差異見 [RESEARCH_DB](ops/RESEARCH_DB.md#經理人異動1324)）：
  - **範圍**：`events` 的 `source=mops_material_information`、`event_type=material_information`，發言日期 2004-02-01 起。主旨用 `events.title` 去掉 #204 的同日後綴（「（發言時間 HH:MM:SS）」與「（#N）」，直接用 collect 的 `pipeline._base_event_title`），再去掉空白。
  - **職稱**：總經理、執行長、財務主管、會計主管、發言人、代理發言人、稽核主管、研發主管、董事長。長的先比：「代理發言人」不另算「發言人」。
    - **不算主職稱**（`NOT_ROLES`）：副總經理、副董事長、副執行長、榮譽董事長、名譽董事長、總經理室、董事長室、董事長特助、董事長特別助理、總經理特助、總經理特別助理。
    - **代理＋主職稱**（代理總經理、代理財務主管…）不算主職稱；同一主旨裡主職稱本身的異動照算（「總經理辭任並由財務主管代理」記總經理）（[決定 7483458407](https://github.com/YiCheng0608/stock-lab/issues/1355#issuecomment-7483458407)）。
    - **合稱記兩列**：「財務及會計主管」「財務暨會計主管」「財務、會計主管」「財務會計主管」「會計／財務主管」等（財務、會計之間是空、及、暨、與、和、、、/、兼、兼任、或、&），以及「財會主管」，都記財務主管、會計主管各一列，照主旨的順序。v2 沒有 `財會主管` 這個職稱值，v1 的 381 列重寫後各變成兩列（[決定 7483459062](https://github.com/YiCheng0608/stock-lab/issues/1355#issuecomment-7483459062)）。
  - **異動字詞**：異動、變動、變更、辭任、辭職、解任、新任、退休、請辭、離職、卸任、更換、任命、委任、聘任、接任、調任、改派。「選任、當選、推選」不收：主旨分不出連任和換人，集中在改選後的董事會（[決定 7483457745](https://github.com/YiCheng0608/stock-lab/issues/1355#issuecomment-7483457745)）。
  - **職稱和字詞的位置**（三條任一條成立就算）：
    - **字詞在職稱後**：職稱之後隔 0～12 字（`WINDOW`）出現異動字詞（v1 的規則）。
    - **字詞在職稱前**：異動字詞結束後隔 0～12 字（`WINDOW_BEFORE`）出現職稱（「新任總經理」「變更本公司發言人」「委任某某先生擔任總經理」）。中間不能有標點（，。；：與括號）、「由」、另一個職稱，或「董事、監察人、續任、連任、續聘、留任、授權、股份、有限公司」（`_NOT_BEFORE`；「新任董事推選董事長」「委任某某續任總經理」「變更…授權董事長購置不動產」「辭任某某股份有限公司之董事長」不算）；緊接在另一個職稱後面的字詞算那個職稱的（「董事長辭任總經理代理」只記董事長）。
    - **列舉**：相鄰兩個職稱之間 12 字內有「、及暨與和/兼並或&」之一、沒有標點、「由」或異動字詞時算同一串列舉，整串共用最後一個職稱之後的異動字詞，也共用第一個職稱之前的（「變更發言人及代理發言人」）。職稱之後緊接連接詞、各項不超過 12 字直到異動字詞時，中間可以夾清單外的職稱（「代理發言人、公司治理主管、資訊安全專責主管異動」記代理發言人）。不再受 v1 12 字窗截斷。
  - **一則多職稱**：一則公告一個職稱一列；同一職稱寫兩次只算一列。
  - **別家公司的經理人**（`SUBSIDIARY`、`PROXY`）：不寫入，只計數（`subsidiary`，輸出依字詞分開列 `subsidiary_by_word`）。
    - 主旨有「子公司」「孫公司」（含曾孫公司）「子行」「母公司」之一。只排字面「代子公司」會把「代重要子公司…」「代本公司之子公司…」當成本公司（2010／2016／2023 年 69／198／195 則），#1319 試算也是以「子公司」排除（[#1324 決定](https://github.com/YiCheng0608/stock-lab/issues/1324#issuecomment-7456701049)）；孫公司、子行、母公司是 v2 加的（[決定 7483846628](https://github.com/YiCheng0608/stock-lab/issues/1355#issuecomment-7483846628)）。「轉投資」不加：會排掉本公司自己的異動（「本公司黃總經理…為專心開發本公司大陸地區轉投資業務…請辭總經理職務」）。
    - **不寫關係的代公告**（v2 加的，[決定 7484002732](https://github.com/YiCheng0608/stock-lab/issues/1355#issuecomment-7484002732)）：主旨（去空白後）符合 `代(?!理|表|為|行|總|董|工)[^，。；：]{2,25}?(?:公告|申報)`，而且「代」是第 1～21 個字（從 0 算的位置不大於 `PROXY_WITHIN` 20），例如「富邦金控代越南富邦人壽保險責任有限公司公告董事長異動」「代國泰期貨公告總經理異動」，計在 `代公告`。主旨已有上面四個字詞的不再算代公告。全期排掉 318 則，其中有「本公司」24 則（v2 會寫進表的才算，`events` 到 2026-11-13，[#1355 AC-2](https://github.com/YiCheng0608/stock-lab/issues/1355#issuecomment-7484581769)）。
    - 代價是「本公司及轉投資子公司…」這種本公司與別家公司一起寫的主旨也排掉；有「本公司」的另計（`subsidiary_with_own`，各字詞也分開列 `with_own`）。
  - **股務、資本事項**（`_CAPITAL`，v2 加的，[決定 7484344774](https://github.com/YiCheng0608/stock-lab/issues/1355#issuecomment-7484344774)）：主旨有 `基準日|減資|增資|股利|除息|除權|配息|配股|轉換公司債|庫藏股|註銷|股票|發行|資金貸與|背書|取得|處分|不動產|額度` 之一的不寫入，只計數（`capital_matter_not_written`）。這類主旨是職稱決議或受權辦事（「本公司董事長決議變更註銷限制員工權利新股減資基準日」「董事長依股東會授權變更每股配股(息)率」），不是職稱異動。
  - **補充、更正、簡歷**：主旨有這三個詞之一的照寫，`amendment` 標 true。
  - **`change_hint`**：主旨有「辭任、辭職、請辭、解任、退休、新任、離職、卸任」的照主旨裡的順序記下（多個以「、」連接），沒有就留空，不猜（離職、卸任是 v2 加的）。「新任」寫在職稱前（「新任總經理」）的公告 v2 才收，所以 v2 的「新任」比 v1 多很多。
- **可得時點**：用發言日期＋發言時間。`management_change_v2` 寫進表的公告（含補充更正）2023 年 2,069 則中 2,041 則在 13:30 以後、25 則在 09:00～13:30、3 則在 09:00 以前；全期 41,814 則依序是 38,377／2,266／1,171 則（[#1355](https://github.com/YiCheng0608/stock-lab/issues/1355) 以研究 DB `events` 唯讀匯出離線重算，資料到 2026-11-13）；照[股利與減資的董事會決議](#股利與減資的董事會決議)的規則，訊號日 T 只用發言日期 < T 的公告。
- **限制**：
  - 主旨沒有新任與舊任者、異動原因、生效日；只有少數主旨寫「辭任」「退休」「新任」。其他限制（字面規則抓不到的代公告、選任類字詞不收等）見 [RESEARCH_DB](ops/RESEARCH_DB.md#經理人異動1324)。
  - 明細要逐則查 MOPS `t05st01`（2004～2026 年約 4 萬個請求），而且不繼續公開發行的公司查不到（[#1270 回報](https://github.com/YiCheng0608/stock-lab/issues/1270#issuecomment-7430706606)），不抓。
  - 沒有找到 MOPS 的經理人異動彙總查詢；內部人月報（`siis IRB110`）只有經理人合計持股、沒有名單。

### 季度財報回補

`t187ap14_L`／`mopsfin_t187ap14_O` 只有最新一季，`fundamental_snapshots` 原本只有 1～2 季。MOPS「彙總報表－綜合損益表」`t163sb04` 一個請求回一個市場、一季的全部公司，`worker.cli fundamentals backfill`（[CLI](ops/CLI.md#現有-worker-cli)）用它回補近 8 季（[#529](https://github.com/YiCheng0608/stock-lab/issues/529)，實作在 [`worker/quarterly_fundamentals.py`](../backend/worker/quarterly_fundamentals.py)）。

- **請求**：新版 MOPS 的 `t163sb04` 頁沒有資料 API，它向 `api/redirectToOld` 要一個加密參數的舊站網址再開新視窗，資料就是舊站的 HTML。所以直接 POST 舊站 `https://mopsov.twse.com.tw/mops/web/ajax_t163sb04`，form 是 `encodeURIComponent=1&step=1&firstin=1&off=1&isQuery=Y&TYPEK=<sii|otc>&year=<民國年>&season=<01～04>`。上市、上櫃每季各 1 個請求，8 季共 16 個；同一 host 間隔至少 3 秒（`OFFICIAL_HOST_MIN_INTERVAL_SECONDS`）。raw 存在 `mops` 來源，內容是 endpoint、form 與 HTML 原文包成的 JSON，`data_as_of` 是季底日。
- **表格**：回應依產業格式分成多張 `table.hasBorder`，第一、二欄是「公司代號」「公司名稱」，最後一欄是基本每股盈餘。頁首註2寫明各季是「該年度截至該季止之累計金額」，單位新台幣仟元，與快照的口徑、單位相同；`--` 是無資料，留空。
- **營收欄**：取快照「營業收入」對應的欄位（2026-06-30 季兩市場 1,983 檔與快照逐檔比對，營收與 EPS 全部相同）。

  | 格式（以表頭判斷） | 營收 | 申報期限（Q1／Q2／Q3） |
  | --- | --- | --- |
  | 一般（有營業收入、營業毛利） | 營業收入 | 5/15、8/14、11/14 |
  | 其他（收入、支出；和泰車、三商等一般公司） | 收入 | 同一般 |
  | 銀行及票券（利息淨收益、利息以外淨損益） | 利息淨收益＋利息以外淨損益 | 5/15、8/31、11/14 |
  | 金控（利息淨收益、利息以外淨收益、淨收益） | 淨收益 | 5/30、8/31、11/29 |
  | 證券（收益、支出及費用） | 收益 | 5/15、8/31、11/14 |
  | 保險，IFRS 17（保險服務結果、財務結果；2026 年起） | 無，留空 | 5/15、8/31、11/14 |
  | 保險，舊格式（營業收入、沒有營業毛利；2025 年以前） | 營業收入 | 同上 |

  年度（Q4）一律隔年 3/31。實收資本額 100 億元以上的上市（櫃）公司，111 會計年度起年報期限是 75 日（特殊適用範圍辦法第 3 條第 4 款）。這裡仍用 3/31，比實際期限晚，偏保守，不會用到當時拿不到的資料，所以不另外處理。表頭不屬於上列任一種、欄位數不符、同一代號出現兩次、頁首的市場或季別與請求不符、或回應是「FOR SECURITY REASONS」之類的阻擋頁時，整個市場季記失敗、不寫入。沒有表格但寫「查無資料」是已回答的空季。
- **外國發行人**（第一上市（櫃）公司，含創新板 `-KY創`；[#1101](https://github.com/YiCheng0608/stock-lab/issues/1101)）：
  - **期限**：2021（110 會計年度）起，Q2 的期限取格式期限與 8/31 中較晚的那個，Q1、Q3、年度和上表相同。依據是[公開發行公司財務報告及營運情形公告申報特殊適用範圍辦法](https://law.moj.gov.tw/LawClass/LawAll.aspx?pcode=G0400152)第 3 條第 3 款：「第一上市（櫃）公司之第二季財務報告……公告申報不得逾會計年度第二季終了後二個月」，110-04-21 金管證審字第 1100361447 號令增訂（[沿革](https://law.moj.gov.tw/LawClass/LawHistory.aspx?pcode=G0400152)）。2020 年以前和一般公司一樣是 8/14。Q1、Q3 與年度的依據是[證券交易法](https://law.moj.gov.tw/LawClass/LawAll.aspx?pcode=G0400001)第 36 條第 1 項，外國發行人經第 165 條之 1 準用。#1096 抽樣的 KY 公司半年報上傳時間：2013、2018 年都在 8/14 以前，2024 年上市 7 家在 8/22～8/29。
  - **怎麼認**（`worker/foreign_issuers.py`）：依序用已存的官方標記，都掛在標的上，所以改名（`F-` 改成 `-KY`）不影響：
    1. `t21sc03` 國外公司頁（`_1`）的月營收列（`data_json.page = 1`），記成 `t21sc03_foreign_page`。
    2. 單一公司月營收頁回「外國發行人免申報本項資訊」（`revenue company-classify`／`company-backfill` run 的 manifest），記成 `t05st10_foreign_exempt`。
    3. 單一公司月營收的雙幣別版面（`data_json` 有 `功能性貨幣`），記成 `t05st10_functional_currency`。

    三種都沒有的，名稱做 NFKC、去掉空白後以 `-KY`、`-KY創` 結尾或以 `F-` 開頭才算，記成 `name_suffix`（[#1101 決定](https://github.com/YiCheng0608/stock-lab/issues/1101#issuecomment-7213332342)）。這種只剩月營收頁都查不到的下市公司。認錯時的方向是保守的：國內公司被誤認，只會晚看到它的 Q2。
  - **`-DR`（存託憑證）**：是第二上市，適用同辦法第 3 條第 2 款，依註冊地國法令申報，沒有季報列，不處理。
  - **記錄**：規則適用的列，`data_json` 多記 `deadline_rule: foreign_issuer_q2_two_months` 與 `foreign_issuer_basis`（上面四種之一）。沒有這兩個鍵的列照格式期限，所以其他公司、其他季的列不受影響。
  - **既有列**：`fundamentals foreign-deadlines --apply` 重算（[CLI](ops/CLI.md#現有-worker-cli)），規則同下一點的法定期限。
- **可得日**：回補的季度沒有實際公告日，`announcement_date` 用該格式的法定申報期限，期限不是交易日時順延到下一個交易日（註1第 6 點「遇例假日以證期局公布者為準」）：有 [`trading_calendar_days`](#交易日曆) 的年度照官方休市表，沒有的年度只順延週末；`data_json` 記 `announcement_basis: statutory_deadline`、`statutory_deadline` 與 `deadline_calendar`（`twse_holiday_schedule`／`weekend_only`）。期限還沒到的季度（例如 11/6 時的第三季，已申報的公司先列出）用抓到那天的台北日期，`announcement_basis: first_seen`，不寫未來日期。可得日的意思是「該日結束後可得」：研究截止日期等於可得日時就列入，對應 T 日晚上收集、分析，T+1 才執行；所以期限日當晚才申報的財報，會被當晚的分析用到。這和日快照的出表日期是同一個口徑，因此不另外順延到下一個交易日。逾期申報的公司會比實際早「可見」，這種公司很少，但不是 0。網站版休市表從 2021 年起有內容，2020 年以前回 `total 0`（2026-11-14 實測，[#692](https://github.com/YiCheng0608/stock-lab/issues/692)；11-06 曾查 2024 年回非 JSON，現在已有 20 列），回補前先跑 `trading-calendar --year <年>`；2020 年以前的期限只順延週末。
- **首見出表日**：快照每次重新出表都會換「出表日期」（2330 第二季曾存成 2026-10-30，實際 8 月就公告）。現在同一季遇到既有列時，可得日取既有與新值中較早的那個；保留舊日期時一併保留它的 `announcement_basis` 等欄位。營收、EPS 照舊以最新一次為準。已知限制：財報重編或更正後，數值換成新的，可得日仍是最早那天，所以截止日在重編之前的回測，會提早看到重編後的數字。例外：既有與新值都是法定期限時，用重新算的期限，休市表之後才補上時，重跑會把期限更正成順延後的日期。
- **與快照並存**：唯一鍵 `(instrument_id, period_end, fiscal_period)` 不變，不會多列。回補遇到快照寫的列，不改數值與來源，只在法定期限較早時把可得日往前調；回補寫的列由回補更新數值。之後日快照涵蓋同一季時，照上一點覆寫數值、保留較早的可得日。快照的列沒有毛利、淨利與 `report_format`，連 `t163sb04` 已寫的也會被覆寫掉（2026Q2 起），研究要這些欄位時改讀 `quarterly_statements`；P2、A1 的前瞻監測怎麼讀，見 [evidence.md 前瞻監測與下架](spec/evidence.md#前瞻監測與下架)「季報欄位的讀法」（[#1986](https://github.com/YiCheng0608/stock-lab/issues/1986)）。
- **冪等**：數值、可得日與 `data_json` 都沒變的列不寫（`raw_payload_id`、`collected_at` 也不動，列指向它的數值來自的那次 capture），重跑時 `changed` 是 0。HTML 含當次產生的 CSV 檔名，每次抓的 SHA-256 都不同，raw 每次都存。
- **實測**（2026-11-06，正式 DB 副本，alembic `0027_emerging_issuers`）：16 個請求約 66 秒；2024Q4～2026Q2 每季 1,930～1,986 檔，2026Q3 當時 283 檔；重跑 `changed 0`。
- **daily 自動回補**（[#536](https://github.com/YiCheng0608/stock-lab/issues/536)）：日快照換季後（2026Q2 在 11-02 換成 Q3）不再更新上一季，所以換季後才上市的公司（2026Q2 的 7867 特力屋，10-30 上市）、晚申報與更正都收不到。daily 的 period_backfill 步驟在每季最早期限前 14 天到最晚期限後 14 天之間（Q3 是 10/31～12/13）每天補該季與前一季，窗口、上限與記錄見 [SCHEDULING](ops/SCHEDULING.md#日誌與-run-記錄)。快照落後的期別不算漏：2026Q3 回補在 11-06 早上比 11-05 的快照多 85 檔，11-06 的上市快照就全部列入了。

### 下市股的季度 EPS（XBRL 整包）

`t163sb04` 是用今天的上市櫃名單產生的，下市、轉板公司的季度一列都沒有（[#781](https://github.com/YiCheng0608/stock-lab/issues/781)）。MOPS 另外每季提供一包 XBRL 檔，收的是當季每家申報公司的 instance，含之後下市的公司。研究 DB 用它補下市、轉板標的的 EPS，實作在 [`worker/quarterly_xbrl.py`](../backend/worker/quarterly_xbrl.py)。

- **請求**：
  - 網址：`GET https://mopsov.twse.com.tw/server-java/FileDownLoad?step=9&fileName=tifrs-<年>Q<季>.zip&filePath=/home/html/nas/ifrs/<年>/`，一季最多 3 個請求（截斷才重抓）。2014Q2 一包 50.7 MB、2,037 個成員、2,004 家；伺服器忽略 `Range`。
  - 範圍：2013Q1～2024Q3 都有。成員 2018Q4 以前是 `.xml`，2019Q1 起是 inline XBRL `.html`。2024Q4、2025Q2 也有：2026-11-27 各發 1 個請求探測，都回 200、`application/x-zip-compressed`、開頭是 zip（[#1078 回報](https://github.com/YiCheng0608/stock-lab/issues/1078#issuecomment-7207007046)）。
- **下載**：`fundamentals xbrl-fetch --start --end --dir` 只寫目錄，不碰 DB。
  - 目錄裡有整包與 `manifest.json`（網址、狀態碼、位元組數、sha256、成員數、抓取時間）；已有而且 sha256 相符的季不重抓。
  - 每個請求間隔 ≥ 5 秒，台北 20:30～23:30 與 08:00～09:00 不發。
  - 伺服器回 HTTP/1.0、沒有 `Content-Length`，偶爾會在中途關掉連線（2026-11-16 十包裡有四包；完整一包約 10 分鐘，[#786](https://github.com/YiCheng0608/stock-lab/issues/786#issuecomment-6906415391)）。所以只有兩種情況重抓：回應 200、檔案開頭是 zip 但不是完整的 zip；或單次超過 30 分鐘（`ATTEMPT_SECONDS`）。從失敗的那次結束起等完間隔，再整包重抓，每季最多 3 個請求（`ATTEMPTS_PER_QUARTER`），不續傳。
  - 其他都不重試：非 200、空回應、不是 zip 的內容（HTML、封鎖頁）、讀取逾時、成員名稱或季別不符，都算該季失敗。重抓 3 次仍失敗也算 1 季失敗；連續 3 季失敗就停。
  - 每次失敗都寫進輸出的 `attempts`（狀態碼、收到的位元組數、秒數、開頭 16 bytes），失敗的檔案搬到目錄下的 `failed/` 保留，不刪；輸出的 `requests` 是總請求數，`manifest.json` 每季記它用了幾個請求。
- **寫入**：`fundamentals xbrl-apply --start --end --dir [--dry-run] [--exclude-file]`，`run_type=fundamental_xbrl_backfill`，一季一個 commit。只在 DB 旁有 `research-db.json`（`purpose=research_history`）的研究 DB 跑，否則拒絕；起跑時持有維護模式（`--dry-run` 除外）。
  - **raw**：`raw_payloads` 一季一列，`source=mops_tifrs`，`payload_path` 直接指向整包 zip，`sha256` 是整包的 sha256。檔案放在 `<RAW_DIR>/mops_tifrs/<抓取日>/<sha256>.zip`，經 `sources.ensure_raw_file` 寫入（`write_raw_file` 收 `.json` 與 `.zip`）。
  - **成員**：一家取一份，順序是 `cr`（合併）、`ir`（個體）、`er`。產業碼對到 `t163sb04` 的格式：`ci` 一般、`basi` 銀行、`bd` 證券、`fh` 金控、`ins` 舊格式保險、`mim` 其他。2014Q2 的 1,517 家一對一，產業碼不在表上的公司略過並計數。
  - **EPS**：取 `BasicEarningsLossPerShare`，比對 local name，所以 `ifrs:` 與 `ifrs-full:` 都認得。context 是當年 1/1 到季底、沒有維度的 YTD 累計，和 `t163sb04` 同口徑。inline XBRL 要處理 `format`、`scale`、`sign`、`xsi:nil`；同一 context 的多個 fact 要相同。
  - **可得日**：照上一節，各格式的法定申報期限；外國發行人 2021 年起的 Q2 也照上一節。
  - **寫給誰**：只寫 `stock`／`ipo` 的 `delisted`、`transferred` 標的，而且要在季底到季底後 670 天內有日線。670 天是研究工具讀到這一季的最晚日子：5 季 × 92 天＋`QUARTER_STALE_DAYS` 200 天＋10 天餘裕。已有的列（任何來源）不動。active 標的一律不寫：它們在 `t163sb04` 上，同一代號的舊公司也不會寫到現在的公司上。
  - **口徑核對**：每季先比兩邊都有的公司。EPS 或格式有一家不同、`t163sb04` 有列卻一家都沒比到，或比不到的（沒有成員、沒有 EPS、讀不了）超過核對家數的 1%（`CHECK_MISSING_LIMIT`；2014Q2 是 1／1,518），那一季就不寫，命令也停下。`source=mops_tifrs_zip`，`data_json` 記成員名稱、成員 sha256、產業碼、格式、context 與可得日的依據。
- **營收**（[#1647](https://github.com/YiCheng0608/stock-lab/issues/1647)）：`fundamentals xbrl-revenue --start --end --dir [--dry-run]`，`run_type=fundamental_xbrl_revenue`，一季一個 commit；研究 DB 限定與維護模式同 `xbrl-apply`。
  - **寫什麼**：只填 `source=mops_tifrs_zip` 而且 `revenue` 是空的列，不新增列，EPS、可得日、`raw_payload_id`、`collected_at` 不動。值是 YTD 千元（元 ÷ 1,000，不四捨五入），和 `t163sb04` 同口徑；`data_json` 加 `revenue_element`（例 `ifrs-full:Revenue`）與 `revenue_context`。成員要是那一列 `data_json` 記的同一份（名稱與 sha256），不同就留空、計 `member_changed`。
  - **element**：context 同 EPS（1/1～季底、沒有維度），比對 taxonomy：inline 的前綴或 `.xml` 的 namespace（`http://www.xbrl.org/tifrs/bsci/ci/<日期>` 是 `tifrs-bsci-ci`；`xbrl.ifrs.org`、`xbrl.iasb.org` 上以 `/ifrs` 或 `/ifrs-full` 結尾的是 `ifrs-full`），`tifrs-notes`、`-ar` 這類其他 taxonomy 的同名元素不取。同一 context 的多個 fact 要相同。

    | 格式 | 2013Q1～2017Q4 | 2018Q1 起 | `t163sb04` 那一欄 |
    | --- | --- | --- | --- |
    | 一般 `ci` | `tifrs-bsci-ci:OperatingRevenue` | `ifrs-full:Revenue` | 營業收入 |
    | 其他 `mim` | `ifrs:Revenue`（IASB 的，視同 `ifrs-full`） | `ifrs-full:Revenue` | 收入 |
    | 證券 `bd` | `tifrs-bsci-bd:TotalRevenue` | `ifrs-full:Revenue` | 收益 |
    | 銀行 `basi` | `tifrs-bsci-basi:NetIncome`（淨收益，不是淨利） | 同左 | 利息淨收益＋利息以外淨損益 |
    | 金控 `fh` | `tifrs-bsci-fh:NetIncomeLoss`（淨收益） | 同左 | 淨收益 |
    | 保險 `ins`（舊格式） | `tifrs-bsci-ins:OperatingRevenue` | 同左；2026Q1 起 IFRS 17 沒有營收，留空、計 `not_applicable` | 營業收入 |

    `SalesRevenue`、`RevenueFromSaleOfGoods` 等是營收的分項，只有部分公司等於營收，不取（[#1645 AC-1 回報](https://github.com/YiCheng0608/stock-lab/issues/1645#issuecomment-7839797989)第 3 節）。
  - **口徑核對**：每季先比 `t163sb04` 有營收的全部公司，差 ≤ 1 千元算相同。一家不同、格式不同、一家都沒比到，或比不到的（沒有成員、沒有營收、讀不了）超過 1%（`CHECK_MISSING_LIMIT`）就停在那一季，不寫；不同的列在輸出的 `differences`。各格式也要各自比到：`t163sb04` 有某格式的公司、卻一家都不相同（`check_unmatched_formats`）也停，因為銀行、金控、保險每季只有 4～13 家，合起來不到 1%，那一格式的 element 錯了不會被 1% 擋下。各格式的家數與相同數在 `check_by_format`。
  - **留空的列**依原因計數，代號列在 `left_empty`：`no_member`（整包沒有這家）、`no_revenue`（成員裡沒有營收這一行）、`not_applicable`、`member_changed`、`unreadable`、`unknown_format`。
  - **實測**（研究 DB 已寫入，2026-12-19 run 90224，結果見 [RESEARCH_DB](ops/RESEARCH_DB.md#季營收與整包補得到的1645)；以下是寫入前的唯讀 `--dry-run`，日線到 2026-11-13，55 包 2013Q1～2026Q3，43 分鐘）：核對相同 90,988、不同 0、比不到 5（3 家不在整包、2 份讀不了的成員）；`mops_tifrs_zip` 4,841 列中會填 4,832，留空的是 6497 的 7 季 `no_revenue` 與 2867 的 2026Q1、Q2 `not_applicable`（[回報 7862055439](https://github.com/YiCheng0608/stock-lab/issues/1647#issuecomment-7862055439)）。2013Q1 有 119 份 instance 的 namespace 日期寫成 `****_**_**`，照樣認。
  - **和 `xbrl-apply` 的關係**：`xbrl-apply` 新寫的列營收是空的，跑完再跑一次 `xbrl-revenue`；`xbrl-apply` 重跑時沿用已填的營收（成員 sha256 相同時），仍是 `unchanged`。
- **外部檔案的防護**：成員只在記憶體內讀，不解壓到路徑。上限：成員數 5,000、單一成員 32 MB、一季解壓總量 8 GB、下載 1 GB，讀取時邊讀邊算。含 `<!DOCTYPE` 或 `<!ENTITY`、NUL 或 UTF-16 BOM 的成員不解析。CRC 錯、不支援的壓縮法、加密或資料流壞掉的成員讓整季失敗；同一家同一種報表（`cr`／`ir`／`er`）有兩份也是。
- **實測**（2026-11-15，研究 DB 唯讀、2014Q2 探測檔、`--dry-run` 等價）：核對相同 1,517、不同 0、缺值 1（6026 不在整包）。下市股都在窗口外，因為當時研究 DB 的日線從 2017-08 起。

### 整包的資產負債表與現金流量表

`t163sb04` 只有綜合損益表。上一節的季度 XBRL 整包同時收了資產負債表、現金流量表與損益表。[#1078](https://github.com/YiCheng0608/stock-lab/issues/1078) 評估後選定下列科目，**只回補進研究 DB**（正式 DB 先不收，[決定 7207067861](https://github.com/YiCheng0608/stock-lab/issues/1078#issuecomment-7207067861)；正式 DB 改用 OpenAPI 與 MOPS 新站，見[正式 DB 的季報大項與現金流量](#正式-db-的季報大項與現金流量)）；表的欄位與寫入規則見本節最後的「`quarterly_statements`」（[#1083](https://github.com/YiCheng0608/stock-lab/issues/1083)）。以下是 2026-11-27 讀研究 raw 已存的 47 包（2013Q1～2024Q3）實測的結果（[回報 7207007046](https://github.com/YiCheng0608/stock-lab/issues/1078#issuecomment-7207007046)）。

- **element**：比對 local name，`ifrs:`、`ifrs-full:`、`tifrs-*:` 前綴都認得。2018Q1 起換成 `ifrs-full` taxonomy，有四科改名（股本合計、資本支出、毛利、營業利益）。成員 2018Q4 以前是 `.xml`，2019Q1 起是 inline XBRL `.html`（2019Q2 有 2 份仍是 `.xml`）。2018 年的 `.xml` 和 2019 年起的 `.html` 用同一組名稱，inline 的讀法（`format`、`scale`、`sign`、`xsi:nil`）同 EPS。XBRL 的數字單位是元（`decimals=-3`），`t163sb04`、`t163sb05` 是千元。

  | 科目 | context | 2013Q1～2017Q4 | 2018Q1 起 | 不適用的格式 |
  | --- | --- | --- | --- | --- |
  | 總資產 | 季底 instant | `Assets` | 同左 | — |
  | 總負債 | 季底 instant | `Liabilities` | 同左 | — |
  | 歸屬母公司權益 | 季底 instant | `EquityAttributableToOwnersOfParent`；個體報表（`ir`、`er`）沒有這科，取 `Equity` | 同左 | — |
  | 權益合計 | 季底 instant | `Equity` | 同左 | — |
  | 流動資產、流動負債 | 季底 instant | `CurrentAssets`、`CurrentLiabilities` | 同左 | 銀行、金控、保險（不分流動） |
  | 現金及約當現金 | 季底 instant | `CashAndCashEquivalents` | 同左 | — |
  | 應收帳款 | 季底 instant | `AccountsReceivableNet`（一般）；`AccountsReceivable`（證券、其他） | 同左 | 銀行、金控、保險 |
  | 存貨 | 季底 instant | `Inventories` | 同左 | 銀行、金控、保險、證券 |
  | 普通股股本 | 季底 instant | `OrdinaryShare`（一般、保險、其他）；`CommonStock`（銀行、證券、金控）。金控另有 `OrdinaryShare`，但在 `tifrs-notes`（附註），不取 | 同左 | — |
  | 股本合計 | 季底 instant | `CapitalStock`（一般、證券）、`Capital`（銀行、金控、其他）、`ShareCapital`（保險） | `IssuedCapital`（全部格式） | — |
  | 營業活動淨現金流量 | 1/1～季底 YTD | `CashFlowsFromUsedInOperatingActivities` | 同左 | —（銀行、金控、保險含存放款與保費的流動，口徑和一般業不同） |
  | 取得不動產廠房及設備 | 1/1～季底 YTD | `AcquisitionOfPropertyPlantAndEquipment`（`tifrs-SCF`） | `PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities` | —；值是負數（流出） |
  | 營業毛利淨額 | 1/1～季底 YTD | `GrossProfitLossFromOperationsNet` | `GrossProfit` | 銀行、金控、保險、證券 |
  | 營業利益 | 1/1～季底 YTD | `NetOperatingIncomeLoss` | `ProfitLossFromOperatingActivities`（保險仍是 `NetOperatingIncomeLoss`） | 銀行、金控 |

- **context**：
  - 資產負債表取季底的 instant。
  - 現金流量表與損益表取當年 1/1 到季底、沒有維度的 YTD（第一季就是 3 個月）；單季要用同一年的前一季相減，第四季是年度減第三季 YTD。
  - 47 季裡，上列科目同一 context 的多個 fact 沒有互相矛盾。附註的 tuple 科目（例如轉投資明細）同一 context 會有很多值，不取。
- **合併或個體**：一家取一份成員，順序同 EPS（`cr`→`ir`→`er`）。個體報表的公司沒有子公司，`Equity` 就是歸屬母公司的權益：彙總頁那一欄是空白，權益合計和它相同。
- **金融業**：不適用的科目是那種格式本來就沒有的行，不是缺值。應計項目、F-score、毛利獲利能力要不要排除金融業（`basi`、`bd`、`fh`、`ins`），在登記假設時寫死。
- **缺值**：47 季，active 78,724 家季、下市 4,038 家季，不適用的格式不算分母。
  - 總資產、總負債、權益、流動資產負債、現金、兩種股本、營業現金流：0 缺。
  - 存貨缺 3.3%（下市 6.5%）、資本支出 1.6%（1.4%）、應收帳款 1.0%（0.5%）。這些是公司沒有這一行，不是 0，所以留空、不補零。
  - 毛利缺 0.4%（0.2%）、營業利益缺 0.3%（0%）。缺的是「其他」格式（收入、支出，例如 2207 和泰車），`t163sb04` 那一欄也是 `--`。
  - 讀不了的成員 47 季共 2 份：2021Q2 的 1519 含 DOCTYPE，被防護拒絕；2023Q3 的 6243 XML 標籤不對。兩家都是 active，`t163sb04` 有它們的損益表。
  - 非曆年制的公司（例如 2014Q2 的 5279，會計年度 10/1 起）成員裡沒有季底的 context，讀不到；EPS 也一樣。
- **口徑核對**：
  - 資產負債表對 `t163sb05`（下一點），2014Q2、2019Q2、2024Q2 兩邊都有的 1,516／1,750／1,961 家：總資產、總負債、權益合計、歸屬母公司權益、流動資產、股本合計全部相同。彙總頁的「股本」是股本合計（含特別股、預收股本、待分配股票股利），和普通股股本有 334／225／295 家不同，所以每股計算用普通股股本。
  - 損益表對研究 DB 已存的 `t163sb04`：47 季 active 的營業毛利淨額 76,680 家季、營業利益 77,007、營業收入 76,915、EPS 78,723 都相同，0 異。整包有、`t163sb04` 是 `--` 的營業利益 454 家季，都是保險、證券格式，`t163sb04` 那幾種表頭沒有這欄。
- **彙總頁 `t163sb05`**（資產負債表）：
  - 請求：`POST https://mopsov.twse.com.tw/mops/web/ajax_t163sb05`，form 同 `t163sb04`（`TYPEK=<sii|otc>&year=<民國年>&season=<01～04>`），一個請求回一個市場、一季的全部公司。2026-11-27 對上市、上櫃 × 103／108／113 年第 2 季發 6 個請求，全部 200。
  - 版面：依產業格式分成多張 `table.hasBorder`，第一欄是「公司代號」。一般業有流動資產、資產總額（或資產總計、資產合計）、股本、歸屬於母公司業主之權益合計、權益總額等；銀行、金控、保險的版面不分流動。欄名用字各年不同（例如「資產總額」與「資產總計」），2024 年多了「權益－具證券性質之虛擬通貨」欄。單位千元。
  - 用途與限制：只列今天的上市櫃公司，沒有下市股（3 季頁上沒有一個代號只對到研究 DB 的 `delisted` 標的），也沒有現金流量。所以只拿來對帳，不當回補來源。
- **整包的版本與重編**：
  - 每包所有成員的 zip 時間戳都是同一天，而且都在最近一兩年（2014Q2 包是 2025-05-10，2024Q2 包是 2026-10-13）。所以整包是定期重建的，收的是重建當時那份季報的現行版本，同一份季報更正過就是更正後的值。實例裡沒有修正旗標或申報日，哪幾家更正過看不出來。
  - 之後幾期的重編不會寫回這一季：2014Q2 包和 2015Q2 包裡 2014-06-30 的比較欄比，總資產 208／1,972 家、權益 213、營業現金流 358、EPS 383 家不同（2015 年追溯適用新版 IFRS、股票股利追溯調整 EPS 等），2014Q2 包裡是 2014Q2 那份報告的數字。
- **可得日與偷看未來**：
  - 三張表是同一份季報一起申報，可得日用 EPS 那一套，各格式的法定申報期限，遇休市順延；外國發行人 2021 年起的 Q2 是 8/31（[季度財報回補](#季度財報回補)「外國發行人」）。
  - 每季讀自己那一包，讀不到後幾期的重編；單季現金流量相減的兩季在本季期限前都已申報。
  - 剩下的偷看是同一份季報的更正，更正後的值會在原期限就被看到。這和 `t163sb04` 的限制相同（[季度財報回補](#季度財報回補)「首見出表日」），比例從整包量不出來。
- **涵蓋**：
  - 整包包含興櫃與公開發行公司：第二、四季約 550 家研究 DB 沒有，第一、三季約 40 家，因為半年報才申報。
  - 轉板公司在整包裡只有一份成員，以代號為鍵，和現在另一交易所的那個標的是同一家公司（每季約 90 檔）。
  - 研究 DB 現有的下市股，2013Q1 有 136 家在季底起 670 天內有日線，2024Q3 剩 17 家。
- **解析耗時與記憶體**（研究 raw 唯讀、單一 python 程序、只取上列科目）：47 季依序共 2,950 秒，最大 RSS 113 MB。
  - 2013～2018 每季 15～35 秒。
  - 2019 年起每季解壓後 1.0～1.5 GB，每季 75～140 秒（例如 2024Q2 2,613 個成員，137 秒）。
- **短期投資、有息負債與淨利**（[#1135](https://github.com/YiCheng0608/stock-lab/issues/1135)）：同一份整包、同一份成員再加選的科目，**只回補進研究 DB**（[決定 7234355063](https://github.com/YiCheng0608/stock-lab/issues/1135#issuecomment-7234355063)）；表的欄位與寫入規則見本節最後的「`quarterly_statements`」（[#1140](https://github.com/YiCheng0608/stock-lab/issues/1140)）。以下是 2026-11-28 讀研究 volume 已存整包的實測（2014Q2、2019Q2、2024Q2 算涵蓋，2013Q2、2017Q4、2018Q2 另看名稱；[回報 7234320089](https://github.com/YiCheng0608/stock-lab/issues/1135#issuecomment-7234320089)）。

  | 科目 | context | 2013Q1～2017Q4 | 2018Q1 起 | 不適用的格式 |
  | --- | --- | --- | --- | --- |
  | 透過損益按公允價值衡量之金融資產－流動 | 季底 instant | `CurrentFinancialAssetsAtFairvalueThroughProfitOrLoss`（一般業，`value` 的 v 小寫）；`CurrentFinancialAssetsAtFairValueThroughProfitOrLoss`（證券） | `CurrentFinancialAssetsAtFairValueThroughProfitOrLoss` | 銀行、金控、保險 |
  | 透過其他綜合損益按公允價值衡量之金融資產－流動 | 季底 instant | （約 25 家申報，幾乎都是 0） | `CurrentFinancialAssetsAtFairValueThroughOtherComprehensiveIncome` | 銀行、金控、保險 |
  | 按攤銷後成本衡量之金融資產－流動 | 季底 instant | （約 20 家申報，幾乎都是 0） | `CurrentFinancialAssetsAtAmortisedCost` | 銀行、金控、保險 |
  | 備供出售金融資產－流動（IAS 39） | 季底 instant | `CurrentAvailableForSaleFinancialAssets`；證券 `AvailableForSaleCurrentFinancialAssets` | 2018 年仍有約 570 家申報（證券是 `CurrentFinancialAssetsAvailableforsale`），值都是 0；2019 起沒有 | 銀行、金控、保險 |
  | 持有至到期日金融資產－流動（IAS 39） | 季底 instant | `CurrentHeldToMaturityFinancialAssets`；證券 `HeldToMaturityCurrentFinancialAssets` | 2018Q2 非 0 的 1 家；2019 起沒有 | 銀行、金控、保險 |
  | 無活絡市場之債務工具投資－流動（IAS 39） | 季底 instant | `CurrentBondInvestmentWithoutActiveMarket` | 2018Q2 非 0 的 4 家；2019 起沒有 | 銀行、金控、保險 |
  | 以成本衡量之金融資產－流動（IAS 39） | 季底 instant | `CurrentFinancialAssetsAtCost` | 2018Q2 非 0 的 2 家；2019 起沒有 | 銀行、金控、保險 |
  | 其他金融資產－流動（參考） | 季底 instant | `OtherCurrentFinancialAssets` | 同左 | 銀行、金控、保險 |
  | 短期借款 | 季底 instant | `ShorttermBorrowings` | 同左 | 銀行、金控、保險 |
  | 應付短期票券 | 季底 instant | `ShorttermNotesAndBillsPayable`；證券 `CommercialPaperPayable` | `CurrentCommercialPapersIssuedAndCurrentPortionOfNoncurrentCommercialPapersIssued` | 銀行、金控、保險 |
  | 一年或一營業週期內到期長期負債 | 季底 instant | `LongtermLiabilitiesCurrentPortion` | 同左 | 銀行、金控、保險 |
  | 應付公司債（非流動） | 季底 instant | `BondsPayable`；證券 `BondsPayableIncludingOverseasBonds` | `NoncurrentPortionOfNoncurrentBondsIssued` | 銀行、金控、保險 |
  | 長期借款（非流動） | 季底 instant | `LongtermBorrowings` | 同左 | 銀行、金控、保險 |
  | 租賃負債－流動 | 季底 instant | `CurrentLeaseObligationsPayable`（融資租賃） | 2018：`CurrentFinanceLeaseLiabilities`；2019 起：`CurrentLeaseLiabilities` | 銀行、金控、保險 |
  | 租賃負債－非流動 | 季底 instant | `NoncurrentLeaseObligationsPayable`（融資租賃） | 2018：`FinanceLeaseLiabilities`；2019 起：`NoncurrentFinanceLeaseLiabilities`（一般業）、`NonCurrentLeaseLiabilities`（證券） | 銀行、金控、保險 |
  | 本期淨利（合併，含非控制權益） | 1/1～季底 YTD | `ProfitLoss` | 同左 | — |
  | 歸屬母公司業主淨利 | 1/1～季底 YTD | `ProfitLossAttributableToOwnersOfParent`；個體報表（`ir`、`er`）沒有這科，取 `ProfitLoss` | 同左 | — |

  - **包含關係**：
    - 持有供交易、指定為 FVTPL 等是 FVTPL 的明細；銀行借款等是借款的明細。這些明細不另取。
    - 帶連字號的同名科目（例如 `ShorttermNotesAndBillsPayable-ShorttermNotesAndBillsPayable`、`BondsPayable-BondsPayable`）也是明細，有它的公司都另有基礎科目。
    - 流動的公司債（`BondsPayableCurrentPortion`、2018 起 `CurrentBondsIssuedAndCurrentPortionOfNoncurrentBondsIssued`）與流動的長期借款（`LongtermBorrowingsCurrentPortion`、`CurrentPortionOfLongtermBorrowings`）都在「一年內到期長期負債」裡。3 季裡子項有、它沒有的公司是 0 家，所以「應付公司債」「長期借款」兩科只有非流動部分。
  - **同一份成員兩個名稱**：上表各科，6 季裡同一家兩個名稱同時有值的只有租賃負債。
    - 2019Q2 有 89 家、2024Q2 有 6 家，同時申報 2018 年的舊名（值是 0）和 2019 年的新名（實數），所以要先取新名。
    - 2019Q2 的 3202 新舊名都是非 0（流動 21,086 對 14,417 千元），是兩行不同的租賃負債，只取新名會低估。這是 3 季裡唯一一家。
  - **口徑的限制**：
    - **一年內到期長期負債**：一般業格式裡它是「其他流動負債」（`OtherCurrentLiabilities`）的子項。個別公司財報頁上常常沒有獨立一行，例如 1301 的 2024Q2 是 21,754,072 千元，併在「其他流動負債」37,347,181 千元裡。
      - 有長期借款或公司債、卻沒有這一項、其他流動負債也沒拆明細的公司：2014Q2 190 家、2019Q2 175 家、2024Q2 59 家（整包全部公司，不含銀行、金控、保險）。
      - 這些公司分不出是「沒有一年內到期」還是「沒拆出來」。照存 NULL，不從其他流動負債推算，因此有息負債可能低估。
    - **IFRS 9（2018）**：三個月以上的定期存款，2013～2017 多半列在「其他金融資產－流動」，2018 起多半列在「按攤銷後成本衡量」。
      - 2017Q4 與 2018Q2 都有的 2,267 家一般業與證券，短期投資 7 科合計占總資產的中位數從 0.11% 變成 0.49%。加上其他金融資產是 1.54% 變成 1.87%。
      - 其他金融資產也含受限制存款等不是投資的項目。研究用不用它，在登記假設時寫死。
    - **IFRS 16（2019）**：2018 年以前只有融資租賃（2014Q2 流動非 0 的 42／1,487 家），2019 起營業租賃也列租賃負債（2019Q2 約 88% 的公司有）。租賃要不要算進有息負債，每個假設登記時寫死。
    - **證券業**：證券業的 FVTPL－流動是營業證券（自營、承銷），不是閒置資金。
    - **銀行、金控、保險**：資產負債表不分流動，只有不分流動的金融資產、`LeaseLiabilities`、金控的 `CommercialPapersIssuedNet`、`BondsPayable`、`OtherBorrowings`。主要負債是存款與保險負債，上表短期投資與負債各科都不取。
  - **缺值**：3 季讀不了的成員 0 份。
    - 缺的幾乎都是成員全文裡沒有那個 element，也就是公司沒有這一行。名稱有出現但本季沒有值的 2 家，都只在前期比較數的 context。
    - 申報 0 的另外算，不是缺：2024Q2 active 的短期借款有 146 家、公司債 121 家。
    - 缺值比例：
      - 2024Q2 active（不含銀行、金控、保險，1,932 家）：短期借款 22.2%、應付短期票券 78.5%、一年內到期 35.8%、公司債 80.4%、長期借款 34.9%、租賃負債 6.9%、FVTPL 43.0%、攤銷後成本 39.5%、FVOCI 85.9%。
      - 下市股比例相近，例如 2014Q2 下市 132 家的短期借款缺 18.2%。
      - 淨利兩科 3 季全部分組 0 缺。
  - **口徑核對**：
    - **淨利對研究 DB 的 `t163sb04`**：本期淨利 5,230 家、歸屬母公司 4,733 家，0 異。`t163sb04` 母公司欄是 `--` 的都是個體報表，取 `ProfitLoss` 和頁面的本期淨利相同。
    - **合併報表的母公司＋非控制權益**：除了 11 家以外都等於本期淨利。那 11 家另有「共同控制下前手權益」（`ProfitLossAttributableToFormerOwnerOfBusinessCombinationUnderCommonControl`），加上它就相等。
    - **內部檢查**（不含銀行、金控、保險）：3 季裡借款、票券、一年內到期、公司債、長期借款、租賃加總超過負債總額的 0 家；短期投資各科加總超過流動資產的 0 家。
    - **個別公司財報頁**：`POST https://mopsov.twse.com.tw/mops/web/ajax_t164sb03`，form 是 `encodeURIComponent=1&step=1&firstin=1&off=1&queryName=co_id&inpuType=co_id&TYPEK=all&isnew=false&co_id=<代號>&year=<民國年>&season=<01～04>`，urlencoded，multipart 會空回應。單位千元。
      - 1301 的 103／108／113 年第 2 季，頁上有的行全部相同。
      - 下市股沒有這一頁：2499 回「該公開發行公司不繼續公開發行」。
      - 短期投資與負債沒有彙總頁，所以下市股只能用內部檢查。
  - **可得日**：和上面的科目同一份季報，可得日同 EPS 的法定期限。
  - **解析耗時**：同時讀上表與原 15 科，2024Q2 是 111～134 秒，只讀原 15 科是 107～110 秒，記憶體 98 MB。
- **研發、營業費用分項、折舊與攤銷**（[#1253](https://github.com/YiCheng0608/stock-lab/issues/1253)）：同一份整包、同一份成員再加選的科目，**只回補進研究 DB**（[決定 7403987858](https://github.com/YiCheng0608/stock-lab/issues/1253#issuecomment-7403987858)）；表的欄位與寫入規則見本節最後的「`quarterly_statements`」（[#1257](https://github.com/YiCheng0608/stock-lab/issues/1257)）。以下是 2026-12-04 讀研究 volume 已存整包的實測（2014Q2、2019Q2、2024Q2 算涵蓋，2013Q2、2017Q4、2018Q2 另看名稱；[回報 7403938852](https://github.com/YiCheng0608/stock-lab/issues/1253#issuecomment-7403938852)）。

  | 科目 | context | 2013Q1～2017Q4 | 2018Q1 起 | 不適用的格式 |
  | --- | --- | --- | --- | --- |
  | 研究發展費用 | 1/1～季底 YTD | `ResearchAndDevelopmentExpenses`（一般業）；「其他」格式 `ResearchDevelopmentExpense` | `ResearchAndDevelopmentExpense` | 銀行、金控、保險、證券 |
  | 推銷費用 | 1/1～季底 YTD | `SellingExpenses` | `SellingExpense` | 銀行、金控、保險、證券 |
  | 管理費用 | 1/1～季底 YTD | `AdministrativeExpense`；「其他」格式 `GeneralAndAdministrativeExpenses` | `AdministrativeExpense`；「其他」格式 `GeneralAndAdministrativeExpense` | 銀行、金控、保險、證券 |
  | 預期信用減損損失（利益），營業費用內 | 1/1～季底 YTD | 沒有這一行（IAS 39 的呆帳費用含在推銷或管理費用裡） | `ImpairmentLossImpairmentGainAndReversalOfImpairmentLossDeterminedInAccordanceWithIFRS9`，**只取 `ifrs-full` 前綴** | 銀行、金控、保險、證券 |
  | 營業費用合計 | 1/1～季底 YTD | `OperatingExpenses`；銀行 `OperatingExpense` | `OperatingExpense`；「其他」格式 `OperatingExpenses`（`tifrs-bsci-mim`） | 證券（沒有這一行） |
  | 折舊費用（現金流量表調整項） | 1/1～季底 YTD | `DepreciationExpense`，**只取 `tifrs-scf`** | `AdjustmentsForDepreciationExpense` | — |
  | 攤銷費用（現金流量表調整項） | 1/1～季底 YTD | `AmortizationExpense`，**只取 `tifrs-scf`** | `AdjustmentsForAmortisationExpense` | — |

  - **同一個 local name、不同的行**：只比 local name 不夠，要看前綴（`.xml` 比 namespace，inline 比 `name` 的前綴）。照只比 local name 的讀法，同一 context 兩個不同值會讓整份成員讀不到，6 季 1～46 家。
    - 預期信用減損：2018Q2 21 家、2019Q2 38 家、2024Q2 46 家一般業另有 `tifrs-bsci-ci` 的同名科目，值不同。用 `ifrs-full` 那一行時，推銷＋管理＋研發＋預期信用減損等於營業費用合計，所以 `tifrs-bsci-ci` 那一行不在營業費用裡。
    - 折舊：2013～2017 銀行格式（例如 5833、5862）損益表也有 `DepreciationExpense`（`tifrs-bsci-basi`），值和現金流量表的不同。
    - 2013～2017 少數公司（30～50 家）另有帶連字號的費用明細（例如 `WagesAndSalaries-AdministrativeExpenses`），不取。
  - **金融業**：銀行、金控、保險、證券的營業費用依性質分（員工福利、折舊及攤銷、其他業務及管理費用），不是依功能分，所以研發、推銷、管理、預期信用減損都不取。零星申報（銀行的研發每季 2～5 家、保險的管理費用約 20 家）也不取。折舊、攤銷全部格式都有。
  - **只報合計的公司**：一般業每季 41～95 家只申報營業費用合計，沒有推銷、管理、研發分項（例如 1102、1419、2009）。它們的研發缺值分不出是「沒有研發」還是「沒拆」；分項照存 NULL，不從合計推算。
  - **口徑的斷點**：
    - **IFRS 9（2018）**：預期信用減損 2018 起才單獨一行，2013～2017 含在推銷或管理費用裡。這一行占營業費用（絕對值）的中位數 2019Q2 0.6%、2024Q2 0.4%，超過 5% 的公司約 10～13%。
    - **IFRS 16（2019）**：使用權資產的折舊含在折舊費用裡，整包沒有另列（無維度的 fact 裡沒有），分不出來。2018Q2 與 2019Q2 都有的一般業，2019 上半年折舊對 2018 上半年的倍數，依使用權資產對 2018 上半年折舊的比分組：0 的 149 家中位數 0.99；小於 1 的 600 家 1.05；1～3 的 574 家 1.23；3～10 的 473 家 1.61；10 以上的 318 家 3.17。所以 EBITDA、折舊比營收這類口徑在 2019 跳一次，和上面租賃負債是同一個斷點。
  - **缺值**：3 季讀不了的成員 0 份；申報 0 的另外算，不是缺。
    - 一般業（含「其他」格式）active：研發缺 20.1～22.5%（其中只報合計的 1.6～4.1 個百分點，其餘是損益表沒有研發一行）、推銷缺 4.7～6.0%、管理缺 2.1～4.8%。
    - 預期信用減損 2019Q2 缺 39.0%、2024Q2 缺 28.1%（公司沒有這一行；另有 14、7 家只有 `tifrs-bsci-ci` 的同名行，算缺）；2014Q2 全缺。
    - 折舊 3 季 active 只缺 1 家（2024Q2 的 7777），攤銷缺 7.8～9.2%（沒有無形資產的公司沒有這一行）。營業費用合計 0 缺。
    - 下市、轉板的比例和 active 相近，例如 2014Q2 下市 130 家的研發缺 16.9%。
  - **口徑核對**：
    - **營業費用合計對研究 DB 的 `t163sb04`「營業費用」**：2014Q2 1,454 家、2019Q2 1,695 家、2024Q2 1,918 家，0 異。
    - **分項加總對合計**（一般業、整包全部公司，含下市）：推銷＋管理＋研發＋預期信用減損等於營業費用合計的，6 季每季 1,670～2,364 家；不等的每季 0～8 家，是另有沒有功能別標籤的費用，例如租賃業（5871、9941）只標預期信用減損，其餘費用沒有分項。
    - **個別公司財報頁**：綜合損益表 `ajax_t164sb04`、現金流量表 `ajax_t164sb05`，form 同上面的 `ajax_t164sb03`。1301 的 103／108／113 年第 2 季，推銷、管理、研發、預期信用減損、營業費用合計（累計欄）與折舊、攤銷全部相同。下市股沒有這一頁，只能用分項加總的內部檢查。
    - **負值**：研發、推銷、管理每季 0～3 家是負數（迴轉或重分類，例如 2024Q2 的 2460 研發），照申報值。折舊、攤銷 0 家負數。
  - **可得日**：和上面的科目同一份季報，可得日同 EPS 的法定期限。
  - **解析耗時**：同時讀上表與原 32 欄，2024Q2 是 84 秒，和只讀原 32 欄相同，記憶體 102 MB。
- **營運資金逐科**（[#1369](https://github.com/YiCheng0608/stock-lab/issues/1369)、[#1381](https://github.com/YiCheng0608/stock-lab/issues/1381)）：Sloan (1996) 資產負債表法的應計＝ΔCA − ΔCash −（ΔCL − ΔSTD − ΔTP）− Dep。`quarterly_statements` 原有流動資產、現金、流動負債、短期有息負債三欄與折舊，缺應付所得稅（ΔTP）；逐科（應收、存貨、應付）另缺應付帳款。**已加欄**（0066，#1381）：同一份整包、同一份成員再加選下列 4 科，0 個請求重讀，只寫研究 DB（[決定 7505776146](https://github.com/YiCheng0608/stock-lab/issues/1369#issuecomment-7505776146)第 1、2 項）；表的欄位與寫入規則見本節最後的「`quarterly_statements`」。#1369 掃研究 volume 已存的 2013Q4、2018Q4、2023Q4 整包，數的是**有出現該 element 的成員檔數**（同一家的合併、個體報表各算一檔，沒有核對季底 context；[回報 7505675776](https://github.com/YiCheng0608/stock-lab/issues/1369#issuecomment-7505675776)第 6 節）：

  | 科目 | element | 2013Q4（2,024 檔） | 2018Q4（2,449 檔） | 2023Q4（2,663 檔） |
  | --- | --- | --- | --- | --- |
  | 流動資產（對照） | `CurrentAssets` | 1,937 | 2,368 | 2,579 |
  | 應付所得稅 | `CurrentTaxLiabilities` | 1,674 | 1,999 | 2,201 |
  | 應付帳款 | 2017Q4 以前 `AccountsPayable`；2018Q1 起一般、其他格式 `ifrs-full:TradeAndOtherCurrentPayablesToTradeSuppliers`，證券、銀行仍是 `AccountsPayable` | 1,917 | `AccountsPayable` 117 | `TradeAndOtherCurrentPayablesToTradeSuppliers` 2,377（`AccountsPayable` 108） |
  | 應付票據 | `NotesPayable` | 1,462 | 1,554 | 1,391 |
  | 應收票據 | `NotesReceivableNet` | 1,475 | 1,663 | 1,611 |

  - **各格式的名稱**（#1381 唯讀掃 2013Q4、2017Q4、2018Q1、2018Q4、2023Q4 已存的整包，每家取寫入用的那一份成員（合併優先），只數季底、無維度 context 有值的；家數依序是這 5 季）：
    - 應付所得稅：全部格式都是 `ifrs-full`／`ifrs` 的 `CurrentTaxLiabilities`。一般、證券、其他 1,571／1,887／1,459／1,896／2,105 家。
    - 應付帳款：一般 `ci`、其他 `mim` 2017Q4 以前 `AccountsPayable`（`tifrs-bsci-*`），**2018Q1 起** `TradeAndOtherCurrentPayablesToTradeSuppliers`（`ifrs-full`）；證券 `bd` 5 季都是 `AccountsPayable`。5 季沒有一家同時有兩個名稱。一般、證券、其他 1,849／2,213／1,653／2,244／2,449 家。
    - 應付票據：`NotesPayable`，各格式同名。1,433／1,556／1,174／1,540／1,381 家。
    - 應收票據：一般業 `NotesReceivableNet`；證券、其他只有 `NotesReceivable`（沒有 Net）。一般業兩個都報的（每季 93～150 家）是提列備抵前後，沒有備抵時兩者相同。1,483／1,680／1,300／1,675／1,623 家。
    - 不取的：關係人那幾行（`AccountsPayableToRelatedParties`、`TradeAndOtherCurrentPayablesToRelatedParties`、`NotesPayableToRelatedParties`、`NotesReceivableDueFromRelatedPartiesNet`）、長期應付票據及帳款；一般業每季 97～158 家另報的 `AccountsPayable-AccountsPayable`、`NotesPayable-NotesPayable`（一定和本行同時出現，2018Q1 的 1321 值和本行不同）。
    - 銀行 `basi`、金控 `fh`、保險 `ins` 不分流動：這 4 科不適用。它們零星申報（例如 2013Q4 銀行 40 家報 `CurrentTaxLiabilities`、保險 25 家報 `AccountsPayable`）也不取。
  - 現金流量表的逐科變動（`tifrs-SCF:IncreaseDecreaseInAccountsPayable` 2023Q4 2,444 檔、`IncreaseDecreaseInNotesPayable` 1,470 檔等）也都在整包裡，沒有收。
  - 可得日同上面的科目（EPS 的法定期限）。
- **合約負債與預收款項**（[#1452](https://github.com/YiCheng0608/stock-lab/issues/1452)、[#1456](https://github.com/YiCheng0608/stock-lab/issues/1456)）：客戶預付類負債。**已加欄**（0073，#1456）：同一份整包、同一份成員再加選下列 3 科，0 個請求重讀，只寫研究 DB（[#1452 決定 7583113940](https://github.com/YiCheng0608/stock-lab/issues/1452#issuecomment-7583113940)第 3、4 項）；表的欄位與寫入規則見本節最後的「`quarterly_statements`」。
  - **各格式的名稱與家數**（#1456 唯讀掃研究 volume 已存的整包，每家取寫入用的那一份成員（合併優先），只數季底、無維度 context 有值的；含研究 DB 沒有的興櫃與公開發行公司）：

    | 欄 | element | 2013Q1 | 2016Q4 | 2017Q4 | 2018Q1 | 2023Q4 | 2026Q3 |
    | --- | --- | --- | --- | --- | --- | --- | --- |
    | 合約負債－流動 | `ifrs-full:CurrentContractLiabilities` | — | — | — | 一般 890、證券 2、其他 2 | 一般 1,792、證券 5、其他 2 | 一般 1,531、其他 2 |
    | 合約負債－非流動 | `ifrs-full:NoncurrentContractLiabilities` | — | — | — | 一般 44 | 一般 170、證券 2、其他 1 | 一般 144、其他 1 |
    | 預收款項（2017Q4 以前；保險之後也是） | `tifrs-bsci-ci:AdvanceReceipts`（`-bd:`、`-ins:`、`-mim:` 同名） | 一般 369、證券 10、保險 8、其他 1 | 一般 679、證券 32、保險 8、其他 1 | 一般 703、證券 30、保險 7、其他 2 | 保險 4 | 保險 3 | — |
    | 預收款項（2018Q1 起） | `ifrs-full:CurrentAdvances` | — | — | — | 一般 496、證券 13、其他 2 | 一般 181、證券 25、其他 2 | 一般 135、證券 9、其他 2 |

    2018Q4 一般 679、證券 29，2020Q4 一般 243、證券 27 報 `CurrentAdvances`。2026Q3 保險已是 IFRS 17 格式，沒有預收款項那一行。
  - **2018Q1 的改變**：IFRS 15 於 2018-01-01 適用。一般、證券、其他格式 2018Q1 起多了合約負債（2130 合約負債－流動，證券 21414x），**預收款項沒有消失**：改報 `ifrs-full:CurrentAdvances`（一般 2310、證券 214150、其他 2320「預收款項」），和合約負債兩行並存、值不同（例如 1102 的 2023Q4：預收款項 33,152 千元、合約負債－流動 672,297 千元）。報 `CurrentAdvances` 的公司 2018 年以後逐年變少（一般格式第 4 季 2018 年 679、2020 年 243、2023 年 181），多數改列合約負債。兩者定義不同（預收款項是收現基礎；合約負債是履約義務基礎，含已到期未收的對價），**分欄存、不接成一條**；怎麼接是用這幾欄的研究輪登記時的設計。保險 2018Q1 起仍報 `AdvanceReceipts`（2023Q4 頁面是 25100 預收款項，不報合約負債）。
    - **兩個名稱是同一欄**：`advance_receipts` 依序讀 `AdvanceReceipts`、`CurrentAdvances`。8 季（2013Q1、2016Q4、2017Q4、2018Q1、2018Q4、2020Q4、2023Q4、2026Q3）沒有成員兩個都報；萬一都報，值相同取前者，值不同整份成員記 `unreadable`（[#1456 決定 7607304563](https://github.com/YiCheng0608/stock-lab/issues/1456#issuecomment-7607304563)）。開 PR #1457 時的掃描只找了 `AdvanceReceipt`，漏了這個名稱，0073 第一版的程式 2018Q1 起只讀到保險。
    - **遞延收入也可能報在這個 element**：2018 年起的科目表，2313 遞延收入在 2310 預收款項底下。公司只有子項、沒有 2310 那一行時，會把子項的值報在父 element。例如 3587 2023Q4 的財報第 2313 行「遞延收入－流動」2,100 千元，申報在 `CurrentAdvances`；2016Q4 的 2313「遞延收入」20,079 千元申報在 `AdvanceReceipts`。`advance_receipts` 照公司的申報值存，不改（[#1456 回報 7613189476](https://github.com/YiCheng0608/stock-lab/issues/1456#issuecomment-7613189476) 的 AC-3 抽樣）。
  - **`OtherCurrentContractLiabilities`**（其他合約負債，會計項目 2139）**不加**：它是合約負債－流動（2130）的一部分。2018Q1 一般 18 家、2023Q4 一般 15 家與證券 2 家報它，每一家同時報 `CurrentContractLiabilities`；值相同的 13 家、15 家（只有這一個子項），較小的 5 家、2 家（例如 2023Q4 的 1442：流動 634,476 千元、其中其他 3,693 千元），沒有一家大於流動合約負債。相加會重複計算；只報它、沒報流動合約負債的公司 0 家（[#1452 決定 7583113940](https://github.com/YiCheng0608/stock-lab/issues/1452#issuecomment-7583113940)第 3 項）。
  - **不取的**（2013Q1、2016Q4、2018Q1、2023Q4、2026Q3 再掃一次，local name 含 `Advance`、`Receipt`、`ContractLiabilit`、`Unearned`、`DeferredRevenue` 的全部 element，逐名稱的家數與歸屬見 [PR #1494](https://github.com/YiCheng0608/stock-lab/pull/1494) 本文）：
    - **某一科的子項**，相加會重複：
      - 2017Q4 以前在預收款項底下：`AdvanceSalesReceipts`（預收貨款）、`AdvanceRealEstateReceipts`（預收房地款）、`UnearnedRevenue`（預收收入）、`OtherAdvanceReceipts`（其他預收款）。每一家都同時報 `AdvanceReceipts`，值相同或較小。
      - 2018Q1 起在合約負債－流動（2130）底下：2131 `AdvanceSalesReceipts`、2132 `AdvanceRealEstateReceipts`、2133 `UnearnedRevenue`、2139 `OtherCurrentContractLiabilities`。每一家都同時報 `CurrentContractLiabilities`，沒有一家較大。
      - 2018Q1 起在預收款項（2310）底下：2313 `DeferredRevenue`、2315 `OtherAdvanceReceipts`。
      - `AdvanceWagesAndSalaries`（一般業 2～4 家）：和預收款項相同或較小的 5 家，沒報預收款項的 3 家（2013Q1 2103 是 0、2436 3,555 千元，2018Q1 8480 28,774 千元），當子項不讀。
      - 保險預收款項底下的 `IncomesCollectedInAdvance`（預收收入）、`PremiumsReceivedInAdvance`（預收保費），都較小。
    - **別的科目**：預收股款（`AdvanceReceiptsForShareCapital`、`AdvanceReceiptsForOrdinaryShare`、`AdvanceReceiptsForOrdinaryShare-AdvanceReceipts`、`EquivalentIssueSharesOfAdvanceReceipts…`）；代收款項（`ReceiptsUnderCustody…`）；`LongtermDeferredRevenue`（長期遞延收入，非流動）；預付貨款（`CurrentAdvancesToSuppliers`，資產）；融資租賃的未賺得融資收益；保險的未滿期保費準備；現金流量表的變動與收現。
  - **銀行 `basi`、金控 `fh` 不適用**：它們的 `UnearnedRevenue`、`DeferredRevenue`、`OtherAdvanceReceipts` 意思不同，3 科都存 NULL、列在 `not_applicable`。保險 `ins`、證券 `bd`、其他 `mim` 照取。
  - **沒申報留 NULL**：沒有這一行不一定是 0（可能併在其他流動負債），存 NULL，不補零；申報 0 存 0。
  - 掃過的季這 4 個 element 都沒有同一 context 兩個不同值的成員，所以新加的名稱不會讓原本讀得到的成員變成 `unreadable`（2014Q1、2018Q1、2021Q2、2023Q3、2023Q4 用本程式逐份解析，`unreadable` 只有原本的 3 份）。現金流量表的變動（`IncreaseDecreaseInContractLiabilities`、`IncreaseDecreaseInReceiptsInAdvance`）也在整包裡，沒有收。
  - 可得日同上面的科目（EPS 的法定期限）。
- **不動產持有**（[#1459](https://github.com/YiCheng0608/stock-lab/issues/1459)）：不動產、廠房及設備（PPE）與投資性不動產的合計。**已加欄**（0074，[#1463](https://github.com/YiCheng0608/stock-lab/issues/1463)；研究候選清單 [#1314](https://github.com/YiCheng0608/stock-lab/issues/1314) 第 48 項）：同一份整包、同一份成員再加選下列 2 科，0 個請求重讀；兩邊 schema 相同，正式 DB 照加欄、不回補（[決定 7587052223](https://github.com/YiCheng0608/stock-lab/issues/1459#issuecomment-7587052223)第 2、4 項）。
  - **名稱與家數**：#1459 唯讀掃研究 volume 已存的 2013Q1、2013Q4、2016Q4、2019Q2、2023Q2、2023Q4 整包。每家取寫入用的那一份成員，只數季底、無維度 context 有值的，含研究 DB 沒有的興櫃與公開發行公司（[回報 7586980891](https://github.com/YiCheng0608/stock-lab/issues/1459#issuecomment-7586980891)第 1-2 節）。

    | 欄 | element | 一般 2013Q4 | 一般 2016Q4 | 一般 2023Q4 | 其他格式 2023Q4 |
    | --- | --- | --- | --- | --- | --- |
    | `ppe` | `PropertyPlantAndEquipment`（2013～2017 年 `ifrs:`，2019 起 `ifrs-full:`）；證券 2013～2017 年是 `tifrs-bsci-bd:PropertyAndEquipment`（2013Q4 95／97 家），排在後面當後備名稱 | 1,798／1,801 | 2,185／2,188 | 2,457／2,460 | 證券 75、銀行 45、金控 15、保險 24、其他 4 |
    | `investment_property` | `InvestmentProperty`（同上兩種前綴） | 649 | 745 | 906 | 證券 29、銀行 30、金控 15、保險 23、其他 4 |

    - Q1、Q2 的家數和 Q4 接近（2023Q2 一般 PPE 2,344、IP 886），兩科是資產負債表本身的行，每季都有。
    - 對到研究 DB：PPE 2013Q4 1,637 檔（之後下市或轉板 135）、2023Q4 1,998 檔（40）；IP 652 檔（47）、862 檔（20）。
  - **名稱的取法**（#1463 唯讀再掃 2013Q4、2016Q4、2017Q4、2018Q4、2019Q2、2023Q4 整包，同上的數法）：
    - `ppe` 依序讀 `PropertyPlantAndEquipment`、`PropertyAndEquipment`。後者只有證券 `tifrs-bsci-bd` 報：2013Q4 95 家、2016Q4 89 家、2017Q4 83 家；2018Q4 起 0 家，改報 `ifrs-full:PropertyPlantAndEquipment`（2018Q4 82 家）。6 季沒有成員兩個名稱都報；都報時取前者。
    - `PropertyPlantAndEquipment`、`InvestmentProperty` **只讀 IASB taxonomy**（`ifrs`／`ifrs-full`）的 fact。銀行 `tifrs-bsci-basi:InvestmentProperty`（2016Q4 另有金控 2884 的 `tifrs-bsci-fh:`）是投資性不動產的**成本**那一行，旁邊另有累計折舊、公允價值變動，和 IASB 那一行的淨額合計是不同的數。例：2801 的 2023Q4 合計 13,872,697 千元、成本 711,791 千元。
      - 6 季銀行各有 3～7 家值不同（2016Q4 另加金控 2884），2018Q4、2019Q2 另有 1、2 家相同；只報 tifrs、沒報 IASB 名稱的 0 家。
      - 不限 taxonomy 的話，同一 element 同一 context 兩個值，整家會變 `unreadable`。
    - 分項不讀：`InvestmentPropertyLand…`、`InvestmentPropertyBuildings…`、`InvestmentPropertyUnderConstructionOrDevelopment`、證券的 `PropertyAndEquipmentOthers…`。
    - 6 種格式都有這兩科，沒有不適用的格式，所以不列 `not_applicable`。
  - **沒申報留 NULL**：沒有投資性不動產這一行，多半是沒有持有，但 XBRL 分不出 0 和沒報。存 NULL、不補零；比率怎麼處理 NULL 由用它的研究輪登記時寫死。
  - **不收的**：
    - 資產負債表上單列的土地、建物（`Land`、`Buildings`、`tifrs-bsci-ci:LandCost`）：一般業 `Land` 86～156 家、`Buildings` 96～180 家，而且逐年變少（2013Q1 `Land` 156 家、2023Q4 90 家），樣本偏。
    - 附註的 PPE 分類（土地、房屋及建築、機器設備）：6 季都**沒有**帶維度的 PPE 或投資性不動產事實（帶維度的 context 只有權益變動表的 `ComponentsOfEquityAxis`），分類只在附註文字區塊 `tifrs-notes:PropertyPlantAndEquipment`（2023Q4 一般 2,404 家）的 HTML 表格裡，各家版面不同。
    - 投資性不動產的公允價值：成本模式公司依 IAS 40 揭露的公允價值只在附註文字區塊 `tifrs-notes:InvestmentProperty` 裡，沒有數字 element；有數字的只有公允價值模式的少數公司（`AccumulatedChangesInFairValueInvestmentProperty*` 2～4 家）。
    - 重估增值（`RevaluationSurplus`、`LandRevaluationIncrementDecrement`）：是 IFRS 轉換前的土地重估，只有 11～31 家。
  - 可得日同上面的科目（EPS 的法定期限）。
- **轉投資、赴大陸投資與文字段**（[#1458](https://github.com/YiCheng0608/stock-lab/issues/1458)）：區域曝險（Huang 2015）與財報文字的期間變化（Cohen, Malloy & Nguyen 2020）的輸入。**已建表（0075，[#1466](https://github.com/YiCheng0608/stock-lab/issues/1466)），研究 DB 已回補 2013Q4～2025Q4**（2026-12-12，實數見下面「研究 DB 實跑」；研究候選清單 [#1314](https://github.com/YiCheng0608/stock-lab/issues/1314) 第 49 項，[決定 7591638840](https://github.com/YiCheng0608/stock-lab/issues/1458#issuecomment-7591638840)第 1、5 項）：同一份整包、同一份成員，0 個請求；只做 Q4（2013Q4～2025Q4 共 13 季），正式 DB 只建空表。表與欄位見下面的「`xbrl_investees`、`xbrl_mainland_investees`、`xbrl_text_blocks`」。整包是以前抓的 raw，回補只讀已存的檔，不再請求 `mopsov.twse.com.tw`（它的 robots.txt 全站禁止，見[評估過暫不收的來源](#評估過暫不收的來源)）。實測見 [#1458 回報 7591263387](https://github.com/YiCheng0608/stock-lab/issues/1458#issuecomment-7591263387)第 ①、② 節。
  - **轉投資事業表**（每季都有，2013Q1 起）：一般業 `ci`、證券 `bd`、保險 `ins`、其他 `mim`（銀行 `basi` 也有少數）用 `NamesLocationsAndRelatedInformationOfInvesteesOverWhichTheCompanyExercisesSignificantInfluence`，銀行 `basi`、金控 `fh` 用 `InformationOnInvesteeCompanies`（只有持股比例 `PercentageOfOwnershipAtTheEndingOfThePeriod`、帳面 `BookValueOfInvestment`、認列損益，沒有原始投資金額與被投資公司損益）；底下一家被投資公司一組：`CompanyNameOfTheInvestee`、`Location`（文字）與 `LocationCode`（數字代碼，例 0 台灣、230 中國大陸、92 香港、211 美國、104 日本、217 越南、178 新加坡）、主要營業項目、原始投資金額、持股比例、`NetIncomeLossesOfTheInvestee`（被投資公司本期損益）、認列投資損益。
  - **赴大陸投資**（每季都有，2013Q1 起，六種格式都有）：三組各在自己的 tuple，彼此對不起來（#1466 [提問 7596035709](https://github.com/YiCheng0608/stock-lab/issues/1466#issuecomment-7596035709)、[決定 7596071899](https://github.com/YiCheng0608/stock-lab/issues/1466#issuecomment-7596071899)；#1458 普查時按名稱把後兩組歸在赴大陸投資底下）：
    - `InformationOfInvestmentInMainlandChina`：一家大陸被投資公司一組，`CompanyNameOfTheInvesteeInMainlandChina`、實收資本、投資方式、期初與期末累積匯出、本期匯出 `Outflow` 與匯回 `Inflow`、被投資公司損益、持股比例、`InvestmentIncomeLossesRecognized2`、期末帳面、累積匯回投資收益；
    - `LimitOnInvestmentInMainlandChina`：**一家台灣投資公司**（申報公司本身或其台灣子公司，`NameOfTheCompany`）一組，`AccumulatedInvestmentInMainlandChinaAtTheEndOfThePeriod`、投審會核准金額、`UpperLimitOnInvestmentInMainlandChinaImposedByTheInvestmentCommissionOfMOEA`；
    - `EndorsementGuaranteeProvidedToOthers`（背書保證表，**一筆保證**一組）的 `EndorsementsGuaranteesProvidedToCompanyInMainlandChina` 是 Y／N 旗標，被保證公司在 `Counterparty2/NameOfTheCompany`。
  - **家數**：「全部公司」是全部格式；`ci` 到「有大陸被投資公司」都只算一般業 `ci` 格式，括號是其中之後下市的家數；轉投資列、大陸列是全部格式合計：

    | 季 | 全部公司（之後下市） | `ci`（之後下市） | 有轉投資表 | 有海外被投資公司（之後下市） | 有非租稅天堂的海外地點 | 有大陸被投資公司（之後下市） | 轉投資列 | 大陸列 |
    | --- | --- | --- | ---: | --- | ---: | --- | ---: | ---: |
    | 2013Q4 | 1,990（151） | 1,801（138） | 1,607 | 1,471（118） | 1,217 | 1,326（104） | 17,147 | 6,029 |
    | 2016Q4 | 2,374（140） | 2,188（127） | 1,845 | 1,643（113） | 1,304 | 1,476（100） | 19,130 | 6,822 |
    | 2023Q4 | 2,635（42） | 2,460（32） | 2,081 | 1,749（28） | 1,443 | 1,511（24） | 22,509 | 6,656 |

  - **文字段**（13 個 text block）：會計師查核報告 `AccountantsReportBody`、重大會計判斷與估計不確定性、新準則適用、收入認列 `RevenueRecognition`、所得稅、公司沿革、`Description`、合併原則、金融工具、關係人交易 `OtherTransactionWithRelatedParties`（2014Q4 起）、其他事項段 `DescriptionOtherItemBody`（2016Q4 起才普遍）、強調事項段、大陸投資附註。查核報告、估計不確定性、收入認列、所得稅和同一家上一年 Q4 的同一段配得上的比例約 92%～97%，大陸投資附註較低（2013Q4→2014Q4 694／939）（2022Q4→2023Q4：查核報告 2,545／2,635、估計不確定性 2,445／2,547、收入認列 2,326／2,447）。Q4 每季 13 段共 1,530 萬～2,340 萬字；回補只存 sha256、字數與「有沒有這一段」，全文留在整包、不寫進 DB（約 1 GB）。只量了抽得到、配得上，沒有算相似度。**沒有風險事項**：風險事項只在年報（`doc.twse.com.tw`，暫不收）。
  - **限制**：
    - **投資地點不是營收地點**：沒有營收的地區別（見[評估過沒有免費來源的資料](#評估過沒有免費來源的資料)）。
    - **租稅天堂控股**：薩摩亞（219）、英屬維京群島（226）、開曼（32）等控股公司很多（2023Q4 三者合計 1,843 列），遮住真正的營運地；回補單給這些代碼加旗標。
    - **2013～2018 是 XML，2019 起是 inline XBRL**，兩種都要讀；損益是金額，換成占比要用母公司的損益當分母。
  - **區域市場報酬**：用現有 FinMind `USStockPrice` 的美股國家 ETF，EWY（2000-05-12 起）、FXI（2004-10-08）、EWJ 與 EWH（1996-03-18）、SPY（1993-01-29），含還原價；使用者同意（#1 [7941424857](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7941424857)），只寫研究 DB 的 `country_etf_daily`（[#1776](https://github.com/YiCheng0608/stock-lab/issues/1776)）。
  - 可得日：#1096 的實際上傳時間（[季報的實際上傳時間](#季報的實際上傳時間)），沒有的用法定期限。
- **`xbrl_investees`、`xbrl_mainland_investees`、`xbrl_text_blocks`**（[#1466](https://github.com/YiCheng0608/stock-lab/issues/1466)，0075，實作在 [`worker/xbrl_notes.py`](../backend/worker/xbrl_notes.py)，命令 `fundamentals xbrl-notes-apply`，見 [CLI](ops/CLI.md) 與 [RESEARCH_DB](ops/RESEARCH_DB.md)）：上一點的三類資料，只在研究 DB 寫，正式 DB 是空表、沒有 daily 步驟。
  - **寫給誰、讀哪一份**：同 `quarterly_statements`（#1083）：`t163sb04`（或快照）同季列的 EPS 和整包相同的標的，以及日線在窗口內的 `delisted`／`transferred` 標的（含之後下市、轉板）；一家一份，合併 `cr` 優先，其次個體 `ir`、`er`（`quarterly_xbrl.best_members`）。命令只讀第四季：範圍裡有 Q1～Q3 而沒加 `--only-q4` 時拒絕（`failed`），因為 Q1～Q3 還要外國發行人 Q2 的期限（#1101），這裡沒做。讀不了的成員（`parse_instance` 拒絕、同一列同一 element 兩個不同值、inline 用 `tupleRef` 把事實或 tuple 指進這裡讀的表、或指到不存在的 tuple）整家不寫、計 `unreadable`。金控（`fh`）與 1409、1718 的逾期放款表用 `tupleRef` 排 tuple，不在讀的表裡，照讀。
  - **三張表共有的欄**：`instrument_id`、`period_end`、`fiscal_period`（`Q4`）、`announcement_date`、`announcement_basis`、`report_kind`（`cr`／`ir`／`er`）、`industry_code`（`ci`、`bd`、`basi`、`fh`、`ins`、`mim`）、`source`（`mops_tifrs_zip`）、`raw_payload_id`（整包 zip）、`data_as_of`（季底）、`collected_at`。
  - **可得日** `announcement_date`：那一季中文財報（合併、個別、個體；英文版與重編不算，`report_filings.filing_date`）**上傳那一天之後的第一個交易日**（`announcement_basis` `filing_upload`）；`financial_report_filings` 沒有那一季的，用法定期限 3/31 之後的第一個交易日（`statutory_deadline`）。交易日照已存的 TWSE 休市表，表沒涵蓋的年份只跳週末。
  - **金額與比例**：金額千元（XBRL 的元 ÷ 1,000，同 #1083）；持股比例存申報的比值（1.0 是 100%；inline 頁面寫 `100.00` 帶 `scale="-2"`，讀成 1.0）；股數照申報。文字欄去掉前後空白、連續空白（含全形空白、換行）併成一個空格（XML 的 CDATA 後面常補空白）。沒申報的格留 NULL，申報 0 存 0。
  - **XML 與 inline**：2013～2018 是 `.xml`，tuple 是巢狀的 element（沒有 `contextRef` 的那層）；2019 起是 inline `.html`，tuple 是巢狀的 `ix:tuple`，事實是 `ix:nonNumeric`／`ix:nonFraction`（數字照 `format`、`scale`、`sign` 讀，同 #1083）。巢狀 tuple（`OriginalInvestmentAmount`、`InvestmentsAtTheEndOfThePeriod`、`InvestmentFlowsForThePeriod`、`Counterparty2`）的事實算在最外層那一組；2013 年有些公司沒有中間那層，讀法相同。
  - **`xbrl_investees`**：一家被投資公司一列，唯一鍵 `(instrument_id, period_end, fiscal_period, table_kind, row_order)`，`row_order` 是該表在 instance 裡的順序（從 1 起；被投資公司沒有穩定代號，名稱也會重複）。`table_kind` `general`（`NamesLocations…`）或 `bank`（`InformationOnInvesteeCompanies`）。欄：`investor_name`、`investee_name`、`location_code`、`location_name`（申報的文字）、`location_tax_haven`、`main_business`、`original_investment_end`（`EndingBalance3`）、`original_investment_begin`（`BeginningBalance`，去年年底）、`shares`（`NumberOfShares1`）、`ownership`（`PercentageOfOwnership1`；`bank` 是 `PercentageOfOwnershipAtTheEndingOfThePeriod`）、`book_value`（`BookValue1`／`BookValueOfInvestment`）、`investee_net_income`（`NetIncomeLossesOfTheInvestee`）、`investment_income`（`InvestmentIncomeLossesRecognized1`）。`bank` 沒有的欄是 NULL；組裡沒有 `CompanyNameOfTheInvestee` 的不寫、計 `tuples_without_name`。
  - **`xbrl_mainland_investees`**：唯一鍵 `(instrument_id, period_end, fiscal_period, row_kind, row_order)`，`row_order` 在同一種 `row_kind` 裡從 1 起。三種列（[決定 7596071899](https://github.com/YiCheng0608/stock-lab/issues/1466#issuecomment-7596071899)），別種列的欄是 NULL：
    - `investee`：一家大陸被投資公司。`name`、`main_business`、`paid_in_capital`（`TotalAmountOfPaid-inCapital`）、`investment_method`（`MethodOfInvestment`，申報的代號或文字）、`outflow_begin`、`outflow`、`inflow`、`outflow_end`（期初、本期匯出、本期匯回、期末累積匯出）、`investee_net_income`、`ownership`（`PercentageOfOwnershipThroughDirectAndIndirectInvestmentByTheCompany`）、`investment_income`（`InvestmentIncomeLossesRecognized2`）、`book_value`（`BookValueAtTheEndOfThePeriod`）、`repatriated_end`（`AccumulatedInwardRemittanceOfEarningsAsOfTheEndOfThePeriod`）。
    - `limit`：一家台灣投資公司。`name`（`NameOfTheCompany`）、`limit_accumulated`（期末累計赴大陸投資）、`limit_authorized`（投審會核准）、`limit_upper`（投審會規定上限）。
    - `guarantee`：背書保證表裡 `EndorsementsGuaranteesProvidedToCompanyInMainlandChina` 是 `Y` 的一筆。`investor_name`（背書保證者）、`name`（被保證公司）、`guarantee_balance`（`EndingBalance2`，期末保證餘額）、`guarantee_used`（`ActualAmountProvided`，實際動支）。`N`、空白或其他值不寫，各值的筆數記在每季的 `guarantee_flags`，不猜。
    - 研究的主體是 `WHERE row_kind = 'investee'`；「大陸列數」只數這種。
  - **`xbrl_text_blocks`**：唯一鍵 `(instrument_id, period_end, fiscal_period, element)`。讀到的公司 13 段每段一列：`present`、`sha256`、`chars`、`pieces`。**「讀過、沒有這段」是 `present = 0`（`sha256`、`chars` 為 NULL）；「這家沒讀到」是這一季沒有它的列**（讀不了、不在 DB、窗口外或 EPS 不同）。例外：重跑時這一季這次沒寫到的公司（例如這次讀不了、或 `t163sb04` 的 EPS 改了），上次寫的列不刪，三張表都是（同 `quarterly_statements`，#1083）；要確認某家這次有沒有讀到，看該 run `coverage_manifest` 的計數與 `errors`。
    - **只接中文**（#1466 [review 7601315673](https://github.com/YiCheng0608/stock-lab/pull/1473#issuecomment-7601315673)）：同一段常附英文版（查核報告最多，另有強調事項段、其他事項段），英文版不接，否則「文字沒改」會因今年有附、明年沒附英文版而判成改了。inline（2019 起）看事實自己的 `xml:lang`：`en` 或 `en-*` 不接，`zh` 或沒有的照接（2022Q4、2023Q4 每個 `ix:nonNumeric` 都標在自己身上，沒有標在上層的）。XML（2013～2018）沒有語言屬性：**事實裡沒有中日文字（CJK）且拉丁字母至少 4 個**的是英文、不接。這條門檻的依據是 2013Q4、2014Q4：沒有 CJK 的事實不是最多 3 個字母（`N`、`Y`、`(a)` 這類占位）就是至少 11 個（英文查核報告、`Emphasis of Matter`），中間 0 個；占位字照接（inline 沒標英文的 `N` 也照接）。只要有一個 CJK 字就是中文（例 `ALLOY TOOL STEEL. INC於1974年…`）。兩段都是中文的（2014Q4 1339、6446、6155）兩段都接。排除的英文事實數依段列在每季的 `archive_english_facts`（整包層級，同 `archive_text_present`），不另存欄；13 季的數見下面「研究 DB 實跑」。門檻沒查過的 2015～2018 XML 季，實跑排除的查核報告 69、68、73、75 件，和 2013Q4、2014Q4（70、68）同水準。
    - 一段的文字：接的每個事實去掉前後空白、連續空白併成一個空格，空的不算；同一段有好幾個事實（`Description` 一項一個；查核報告少數分兩段，多數多的那個是英文版、不接）照 instance 裡的順序以換行接起來，`sha256` 是接起來的 UTF-8，`chars` 是各段字數的和（不含換行），`pieces` 是接了幾個。全文不存，要比對時從整包重讀。2330 2023Q4 的查核報告是 2,877 字（另有英文版 1 個，不接）。
    - 讀 tuple 外面的那一個事實；`Description` 例外：只讀 `Others` tuple 裡的（其他重大會計政策的說明，一項一個），`TheConsolidatedEntities`、`SubsidiariesNotConsolidatedInTheFinancialStatements` 裡的 `Description` 是子公司業務說明，不讀。
    - 查核報告 `AccountantsReportBody` 的 context 是查核報告日（`AsOf<日期>`），其他段是當年度；都不看 context。
    - **各格式有這段的家數**（整包裡讀得到的公司，`2013Q4／2023Q4`；欄名括號是該格式的家數）：查核報告每家都有；關係人交易 `OtherTransactionWithRelatedParties` 2014Q4 起才有、只在一般業與 `mim`；其他事項段 2013Q4 幾乎沒有；銀行、金控、證券、保險的合併原則、收入認列較少。

      | 段 | `ci`（1,801／2,460） | `bd`（97／87） | `basi`（46／45） | `fh`（16／15） | `ins`（25／24） | `mim`（5／4） |
      | --- | ---: | ---: | ---: | ---: | ---: | ---: |
      | `AccountantsReportBody` | 1,801／2,460 | 97／87 | 46／45 | 16／15 | 25／24 | 5／4 |
      | `SourcesOfUncertainty…（估計不確定性）` | 1,773／2,406 | 62／59 | 41／42 | 15／14 | 22／23 | 5／4 |
      | `ApplicationOfNewly…（新準則適用）` | 1,780／2,417 | 65／61 | 41／43 | 15／14 | 22／23 | 5／4 |
      | `RevenueRecognition` | 1,751／2,332 | 53／53 | 36／34 | 14／12 | 16／12 | 5／4 |
      | `IncomeTax` | 1,752／2,405 | 63／58 | 41／42 | 15／14 | 22／22 | 5／4 |
      | `HistoryAndOrganization` | 1,797／2,422 | 94／73 | 44／44 | 16／15 | 25／24 | 5／4 |
      | `Description` | 1,193／1,687 | 32／35 | 36／40 | 14／13 | 22／22 | 3／3 |
      | `PrinciplesOfConsolidation` | 1,590／2,071 | 34／28 | 31／24 | 16／15 | 6／7 | 5／4 |
      | `FinancialInstruments` | 1,276／1,727 | 46／45 | 33／35 | 12／10 | 17／18 | 4／3 |
      | `OtherTransactionWithRelatedParties` | 0／1,639 | 0／0 | 0／0 | 0／0 | 0／0 | 0／2 |
      | `DescriptionOtherItemBody` | 0／548 | 0／8 | 0／7 | 0／2 | 1／4 | 0／2 |
      | `DescriptionEmphasizeItemBody` | 80／101 | 5／6 | 1／4 | 2／3 | 1／1 | 0／1 |
      | `Note-InformationOfInvestmentInMainlandChina` | 769／1,127 | 2／4 | 7／16 | 5／12 | 4／4 | 2／4 |

  - **地點代碼對照** [`worker/xbrl_location_codes.json`](../backend/worker/xbrl_location_codes.json)：出處是整包 instance 裡同一組的 `Location` 文字（申報者填寫）取多數決，**taxonomy 代碼表未取得**（0 個請求，[決定 7596072698](https://github.com/YiCheng0608/stock-lab/issues/1466#issuecomment-7596072698)）。每個代碼記多數決名稱、列數、占比、異寫數與各種寫法；用 2013Q4、2014Q4、2022Q4、2023Q4 四季產生，128 個代碼每個只有一種寫法（占比 1.0）。租稅天堂旗標是 Issue 列的 9 個：219 薩摩亞、226 英屬維京群島、32 開曼群島、176 塞席爾、129 馬紹爾群島、132 模里西斯、158 巴拿馬、229 安奎拉、194 史瓦濟蘭。對照檔沒有的代碼 `location_tax_haven` 留 NULL，每季列在 `unknown_location_codes`（代碼：列數），不猜。`unknown_location_codes` 與 `tax_haven_rows` 數的是**寫進 DB 的列**（同一代號寫給兩個標的算兩次），不含整包裡沒寫的公司（不在 DB、窗口外等）；整包層級的列數是 `archive_investee_rows`。
  - **研究 DB 實跑**（2026-12-12，run 89495，2013Q4～2025Q4 的第四季，[回報 7634422407](https://github.com/YiCheng0608/stock-lab/issues/1466#issuecomment-7634422407)；冪等重跑 run 89496 `changed 0`）：「公司數」是寫進的公司，括號是其中之後下市（`instruments.status = 'delisted'`）的家數；「文字段」是列數（`present = 1` 的列數）；「英文」是排除的英文事實數，依序是查核報告、其他事項段、強調事項段。

    | 季 | 整包家數 | 公司數（下市） | `xbrl_investees`（公司數） | 大陸 `investee`／`limit`／`guarantee` | 文字段（present） | 英文 |
    | --- | ---: | ---: | ---: | ---: | ---: | ---: |
    | 2013Q4 | 1,990 | 1,671（140） | 15,971（1,519） | 5,706／1,638／1,348 | 21,723（14,568） | 70／0／5 |
    | 2014Q4 | 2,091 | 1,737（136） | 16,312（1,576） | 5,957／1,684／1,398 | 22,581（15,939） | 68／0／4 |
    | 2015Q4 | 2,363 | 1,811（133） | 16,868（1,635） | 6,228／1,739／1,367 | 23,543（16,720） | 69／0／13 |
    | 2016Q4 | 2,374 | 1,825（118） | 17,428（1,660） | 6,339／1,695／1,319 | 23,725（17,199） | 68／22／2 |
    | 2017Q4 | 2,395 | 1,847（105） | 18,096（1,675） | 6,370／1,698／1,261 | 24,011（17,428） | 73／22／0 |
    | 2018Q4 | 2,422 | 1,867（86） | 18,511（1,684） | 6,461／1,726／1,274 | 24,271（17,691） | 75／29／11 |
    | 2019Q4 | 2,424 | 1,883（73） | 18,925（1,705） | 6,481／1,738／1,294 | 24,479（18,158） | 116／37／20 |
    | 2020Q4 | 2,450 | 1,899（56） | 19,038（1,726） | 6,365／1,715／1,281 | 24,687（18,285） | 121／33／18 |
    | 2021Q4 | 2,517 | 1,941（46） | 19,286（1,764） | 6,244／1,714／1,143 | 25,233（18,715） | 132／34／13 |
    | 2022Q4 | 2,577 | 1,978（32） | 19,844（1,787） | 6,208／1,718／1,071 | 25,714（19,187） | 145／39／11 |
    | 2023Q4 | 2,635 | 1,998（22） | 20,360（1,807） | 6,147／1,697／1,039 | 25,974（19,498） | 154／38／14 |
    | 2024Q4 | 2,694 | 2,002（15） | 20,829（1,821） | 6,013／1,676／1,030 | 26,026（19,603） | 166／36／10 |
    | 2025Q4 | 2,717 | 1,994（8） | 21,678（1,827） | 5,970／1,660／982 | 25,922（19,583） | 162／28／9 |

    - 2017Q4 另有 1 件英文事實在 `Note-InformationOfInvestmentInMainlandChina`。
    - 因 inline 事實被拆開或剪掉（`continuedAt`、`ix:continuation`、`ix:exclude`）而整家拒讀的：13 季都是 0 家。
    - **限制**：
      - **2248 的 2024Q4、2025Q4 整家沒有**（三張表都沒寫）：申報值寫成 `US,D 8,520`，不是數字，整家拒讀、不猜值（計 `unreadable`，[決定 7634585770](https://github.com/YiCheng0608/stock-lab/issues/1466#issuecomment-7634585770)第 1 點）。用這三張表登記假設時，登記段寫明這兩季沒有 2248。
      - **未知地點代碼 2 列**：2024Q4 的 `151`、2025Q4 的 `203` 各 1 列，對照檔沒有，`location_tax_haven` 是 NULL。對照檔不用 13 季重產（同決定第 2 點）；區域曝險把 NULL 當「未知」，不當「不是租稅天堂」。
- **`quarterly_statements`**（[#1083](https://github.com/YiCheng0608/stock-lab/issues/1083)，實作在 [`worker/quarterly_statements.py`](../backend/worker/quarterly_statements.py)）：
  - **欄位**：唯一鍵 `(instrument_id, period_end, fiscal_period)`。上表 15 科一科一欄：季底的 `total_assets`、`total_liabilities`、`equity_parent`、`equity_total`、`current_assets`、`current_liabilities`、`cash`、`receivables`、`inventories`、`share_capital_common`（普通股）、`share_capital_total`（股本合計），以及 1/1 起累計的 `cfo_ytd`、`capex_ytd`、`gross_profit_ytd`、`operating_income_ytd`。單位千元（XBRL 的元除以 1,000），YTD 照申報值存（資本支出是負數），單季由研究工具相減。營收、EPS 不在這張表，留在 `fundamental_snapshots`。
  - **短期投資、有息負債與淨利的 17 欄**（0050，[#1140](https://github.com/YiCheng0608/stock-lab/issues/1140)；科目、名稱與限制見上面「短期投資、有息負債與淨利」那一點）：
    - 季底：短期投資一科一欄，IFRS 9 的 `st_inv_fvtpl`、`st_inv_fvoci`、`st_inv_amortised`，IAS 39 的 `st_inv_afs`（備供出售）、`st_inv_htm`（持有至到期）、`st_inv_no_active_market`（無活絡市場之債務工具）、`st_inv_at_cost`（以成本衡量）；參考欄 `other_current_financial_assets`；有息負債 `short_term_borrowings`、`short_term_bills_payable`、`long_term_current_portion`、`bonds_payable_noncurrent`、`long_term_borrowings`；租賃 `lease_liabilities_current`、`lease_liabilities_noncurrent`。1/1 起累計：`net_income_ytd`（含非控制權益）、`net_income_parent_ytd`。
    - 合計（短期投資合計、有息負債合計）不存，由研究工具相加。IAS 39 四欄 2019 起是 NULL，2018 的口徑跳動照實留在資料裡。
    - **用這 17 欄的研究輪，登記假設時要寫死的**：缺的欄怎麼算（NULL 當 0 或整列缺值）；租賃 2 欄算不算有息負債；`other_current_financial_assets` 用不用（它含受限制存款等不是投資的項目；2013～2017 的三個月以上定存多半列在這裡，2018 起多半在 `st_inv_amortised`，見上面「IFRS 9（2018）」）。資料層三件事都不決定。
    - 每欄取候選名稱裡第一個有值的（0 也算有值），順序同上表（2013～2017 名稱在前、證券別名其次、2018 起名稱最後）。租賃例外：2019 年的新名（`CurrentLeaseLiabilities`；`NoncurrentFinanceLeaseLiabilities`、`NonCurrentLeaseLiabilities`）排在 2018 與 2013～2017 的舊名前面，舊名申報 0 的公司才會取到新名的實數。2019Q2 的 3202 新舊名都非 0，只取新名、低估，不另寫加總。
    - 個體報表（`ir`、`er`）沒有 `ProfitLossAttributableToOwnersOfParent`，`net_income_parent_ytd` 取同一 YTD context 的 `ProfitLoss`，`elements` 記 `ProfitLoss`；和 `equity_parent` 退回 `Equity` 同一條規則（程式的 `FALLBACKS`）。合併報表沒有這一科就是 NULL。
    - 銀行 `basi`、金控 `fh`、保險 `ins` 的 15 欄季底科目（短期投資、其他金融資產、借款、票券、一年內到期、公司債、租賃）存 NULL、列在 `not_applicable`；證券 `bd` 照取（FVTPL 是營業證券）；淨利全部格式都取。
    - 一年內到期長期負債分不出的公司照存 NULL，不從其他流動負債推算。
    - 0050 之前寫入的列，這 17 欄是 NULL，要用 `statements-apply` 重讀整包才有值（[RESEARCH_DB](ops/RESEARCH_DB.md#跑一批)）。
    - **研究 DB 實測**（run 61961，2026-12-03，2013Q1～2026Q3 共 55 季的整包，image `v1.2.94`；[AC-2、AC-3 讀回 7376561353](https://github.com/YiCheng0608/stock-lab/issues/1140#issuecomment-7376561353)）：
      - 99,325 列全部 `updated`，原 15 欄、`announcement_date` 與 `data_json` 其他鍵逐列 0 異；`not_applicable` 多出新欄名的是銀行、金控、保險的 1,764 列。
      - 淨利對 `t163sb04`：有數字的 91,094 列，同 91,087、不同 0、比不到 7（其中 3 列是讀不了的成員）、母公司淨利標成前手權益而不比 3（見下面「寫入前的核對」）。
      - 缺值：2014Q2、2019Q2、2024Q2 三季各組的缺值家數與分母，和上面 #1135 的實測逐格相同。`net_income_ytd` 0 缺；`net_income_parent_ytd` 只缺那 3 列（2014Q3 的 3531、2016Q4 的 3530、2017Q1 的 9925）。
      - 內部檢查（不含銀行、金控、保險，NULL 當 0）：每季借款、票券、一年內到期、公司債、長期借款、租賃加總超過負債總額的 0 家，短期投資 7 欄加總超過流動資產的 0 家（各 97,561 列）。
  - **研發、營業費用分項、折舊與攤銷的 7 欄**（0056，[#1257](https://github.com/YiCheng0608/stock-lab/issues/1257)；科目、名稱、口徑的斷點與實測見上面「研發、營業費用分項、折舊與攤銷」那一點）：
    - 1/1 起累計：`rd_expense_ytd`（研究發展費用）、`selling_expense_ytd`（推銷費用）、`admin_expense_ytd`（管理費用）、`ecl_operating_ytd`（營業費用內的預期信用減損損失（利益））、`operating_expense_ytd`（營業費用合計）、`depreciation_ytd`、`amortisation_ytd`（現金流量表的折舊、攤銷調整項）。
    - 每欄取候選名稱裡第一個有值的（0 也算有值），2013～2017 名稱在前、2018 起名稱其次、「其他」格式的別名最後；#1253 抽的 6 季沒有一份成員同一欄兩個名稱都有。
    - **前綴條件**（程式的 `TAXONOMIES`）：預期信用減損的 element 只收 `ifrs-full` 的 fact，2013～2017 的 `DepreciationExpense`、`AmortizationExpense` 只收 `tifrs-scf` 的（條件不分年份：2018 起證券、銀行損益表依性質列的 `ifrs-full:DepreciationExpense` 也不讀，折舊取 `AdjustmentsForDepreciationExpense`）；其他 taxonomy 的同名 fact 不讀，也就不會和它衝突、讓整份成員讀不到。`.xml` 看 namespace（`xbrl.ifrs.org`、`xbrl.iasb.org` 是 `ifrs-full`，路徑含 `/tifrs/scf/` 是 `tifrs-scf`），inline 看 `name` 的前綴（`ifrs-full`、`ifrs`；`tifrs-SCF`、`tifrs-SCF-*`，不分大小寫）。其他欄不設條件。
    - 銀行 `basi`、金控 `fh`、保險 `ins`、證券 `bd` 的研發、推銷、管理、預期信用減損存 NULL、列在 `not_applicable`；營業費用合計只有證券列在 `not_applicable`；折舊、攤銷全部格式都取。
    - 只報營業費用合計的公司，分項照存 NULL，不從合計推算；預期信用減損 2013～2017 是 NULL（IAS 39 沒有這一行）；折舊照申報值，2019 起含使用權資產，不拆。分項加總不等於合計不擋寫入。
    - 0056 之前寫入的列，這 7 欄是 NULL，要用 `statements-apply` 重讀整包才有值（[RESEARCH_DB](ops/RESEARCH_DB.md#跑一批)）。
    - **研究 DB 實測**（run 61962，2026-12-04，2013Q1～2026Q3 共 55 季的整包，image `v1.2.99`；[AC-2、AC-3 讀回 7410205766](https://github.com/YiCheng0608/stock-lab/issues/1257#issuecomment-7410205766)）：
      - 99,325 列全部 `updated`，原 32 欄、`announcement_date` 與 `data_json` 其他鍵逐列 0 異；`not_applicable` 多出新欄名的 2,356 列。`unreadable` 3 份，和 run 61961 同 3 季。
      - 營業費用合計對 `t163sb04`「營業費用」：寫入時 55 季 `income_different` 都是 0；從 DB 讀回再比，同 90,341、不同 0、DB 是 NULL 的 0（頁面空白 746 列不比）。
      - 缺值：2014Q2、2019Q2、2024Q2 三季 active、下市、轉板各組 7 欄的缺值家數與分母，和上面 #1253 的實測逐格相同；折舊 active 缺 0、0、1 家，營業費用合計 55 季都 0 缺。
      - 分項加總對合計（一般業，整包全部公司）：相等／只報合計／不等 2014Q2 1,743／71／0、2019Q2 2,120／60／7、2024Q2 2,364／41／7，和 #1253 相同。
  - **營運資金逐科的 4 欄**（0066，[#1381](https://github.com/YiCheng0608/stock-lab/issues/1381)；名稱與各格式見上面「營運資金逐科」那一點）：
    - 季底：`current_tax_liabilities`（本期所得稅負債）、`accounts_payable`（應付帳款，不含關係人）、`notes_payable`（應付票據，不含關係人）、`notes_receivable`（應收票據淨額，不含關係人）。
    - 每欄取候選名稱裡第一個有值的（0 也算有值）：應付帳款 `AccountsPayable` 在前、`TradeAndOtherCurrentPayablesToTradeSuppliers` 其次（掃過的 5 季沒有一家兩個都有；萬一都有，取前者）；應收票據 `NotesReceivableNet` 在前、`NotesReceivable` 其次。
    - 銀行 `basi`、金控 `fh`、保險 `ins` 存 NULL、列在 `not_applicable`；證券 `bd`、其他 `mim` 照取。
    - 0066 之前寫入的列，這 4 欄是 NULL，要用 `statements-apply` 重讀整包才有值（[RESEARCH_DB](ops/RESEARCH_DB.md#跑一批)）。重讀時有任一科或是銀行、金控、保險的列是 `updated`（`elements` 或 `not_applicable` 變了）；4 科都沒申報的一般、證券、其他格式的列 `data_json` 不變，是 `unchanged`。
    - **研究 DB 實測**（run 81337，2026-12-09，2013Q1～2026Q3 的整包，image `t1374-backend:9005eb4a`；[AC-1、AC-3 讀回 7525154198](https://github.com/YiCheng0608/stock-lab/issues/1381#issuecomment-7525154198)、[AC-2 7527042468](https://github.com/YiCheng0608/stock-lab/issues/1381#issuecomment-7527042468)；跑法與耗時見 [RESEARCH_DB](ops/RESEARCH_DB.md#跑一批)）：
      - `updated 99,015`、`unchanged 310`，原 45 欄逐列比對 99,325 列 0 異；冪等重跑（run 81338）`changed 0`。
      - 各年非空比例（占「適用」列，不含銀行、金控、保險；2013～2026Q3）：所得稅 83.5%～87.8%、應付帳款 97.8%～98.3%、應付票據 54.8%～78.0%、應收票據 66.0%～82.7%。銀行、金控、保險有值的列 0。
      - 應付帳款的 element：一般、其他 2017 年以前是 `AccountsPayable`、2018 起是 `TradeAndOtherCurrentPayablesToTradeSuppliers`（一般業 2017Q4 舊名 1,761 家、2018Q1 新名 1,637 家）；證券 2013～2026 都是 `AccountsPayable`。一般業沒有應付帳款那一行的每年 104～145 列，留空。
      - 對頁面（AC-3，30 家抽樣：active 對 MOPS `t164sb03`、下市對財報 PDF，千元、容差 1）：120 格 109 相符（含兩邊都空），數值不符 0；另 11 格是頁面沒有分開列那一科、DB 有值。其他格式（`mim`）的 `t164sb03` 頁只列彙總科目（「應付款項」），DB 的值是 XBRL 明細（`AccountsPayable`、`NotesReceivable` 等）；要核對得讀財報附註，沒做。
  - **合約負債與預收款項的 3 欄**（0073，[#1456](https://github.com/YiCheng0608/stock-lab/issues/1456)；名稱與各格式見上面「合約負債與預收款項」那一點，斷層見其下「2018Q1 的改變」）：
    - 季底：`contract_liabilities_current`（合約負債－流動，`CurrentContractLiabilities`，不加 `OtherCurrentContractLiabilities`）、`contract_liabilities_noncurrent`（合約負債－非流動，`NoncurrentContractLiabilities`）、`advance_receipts`（預收款項，2017Q4 以前與保險是 `AdvanceReceipts`、2018Q1 起一般、證券、其他格式是 `CurrentAdvances`，不含預收股款）。
    - 銀行 `basi`、金控 `fh` 存 NULL、列在 `not_applicable`；保險 `ins`、證券 `bd`、其他 `mim` 照取。
    - 0073 之前寫入的列，這 3 欄是 NULL，要用 `statements-apply` 重讀整包才有值（[RESEARCH_DB](ops/RESEARCH_DB.md#跑一批)）。重讀時有任一科或是銀行、金控的列是 `updated`（`elements` 或 `not_applicable` 變了）；3 科都沒申報的一般、證券、保險、其他格式的列 `data_json` 不變，是 `unchanged`。
    - **研究 DB 實測**（run 89493，2026-12-11，2013Q1～2026Q3 的整包，image 從 master `e349ae4c` build，和 0074 的 2 欄同一次重讀；[回報 7613189476](https://github.com/YiCheng0608/stock-lab/issues/1456#issuecomment-7613189476)；跑法與耗時見 [RESEARCH_DB](ops/RESEARCH_DB.md#跑一批)）：
      - `updated 99,313`、`unchanged 12`，原有欄位逐列比對 99,325 列 0 異；冪等重跑（run 89494）`changed 0`。`advance_receipts` 兩個名稱都報、值不同的成員 0 份。
      - 2017Q4 以前合約負債兩欄有值的列 0；`advance_receipts` 2017Q4 以前沒有 `CurrentAdvances`，2018Q1 起報 `AdvanceReceipts` 的只有保險 2832（2018Q1～2019Q4 共 8 列）。銀行、金控 1,389 列 3 欄都不適用、沒有值。
      - 一般格式非空列：2018Q1 合約負債－流動 898、非流動 46、預收款項 500；2023Q4 依序 1,426、136、132。2018Q1 起每季 `advance_receipts` 非空 131～539 列（2018Q4 539、2020Q4 184、2023Q4 139、2026Q3 135）。
      - 整包申報家數和寫入 DB 的家數差在沒有上市櫃股票的公開發行公司（`not_in_db`）、下市股的申報季在 bar 窗外（`outside_window`）與最新一季還沒有 EPS 列（`no_identity_row`）；DB 有值、整包沒申報的 0。
      - 對頁面（AC-3，17 格：active 對 MOPS `t164sb03`、下市與預收款項對財報 PDF，千元、容差 1）：數值不符 0；頁面沒有分開列那一科、DB 有值 2 格。`t164sb03` 不列「預收款項」那一行，要讀財報 PDF。
  - **不動產持有的 2 欄**（0074，[#1463](https://github.com/YiCheng0608/stock-lab/issues/1463)；名稱與取法見上面「不動產持有」那一點）：
    - 季底：`ppe`（不動產、廠房及設備合計，`PropertyPlantAndEquipment`；證券 2013～2017 年是 `PropertyAndEquipment`）、`investment_property`（投資性不動產合計，`InvestmentProperty`）。
    - 6 種格式都照取，不列 `not_applicable`。沒申報存 NULL、不補零；申報 0 存 0。
    - 0074 之前寫入的列，這 2 欄是 NULL，要用 `statements-apply` 重讀整包才有值（[RESEARCH_DB](ops/RESEARCH_DB.md#跑一批)）。重讀時有任一科的列是 `updated`（`elements` 多了新鍵），兩科都沒申報的列 `data_json` 不變，是 `unchanged`。
    - **研究 DB 實測**（和 0073 的 3 欄同一次重讀：run 89493，2026-12-11，2013Q1～2026Q3 的整包，image 從 master `e349ae4c` build；計數、逐列比對 99,325 列 0 異與冪等 run 89494 `changed 0` 見上面 0073 那一點；[#1463 讀回 7613734239](https://github.com/YiCheng0608/stock-lab/issues/1463#issuecomment-7613734239)）：
      - `ppe` 非空 99,302 列（99.98%，每季 99.9%～100.0%）、`investment_property` 41,594 列（41.9%）。試跑的 4 季（2013Q4、2016Q4、2019Q2、2023Q4）和試跑相同。`ppe` 空的 23 列分屬 8 家，那份成員都沒報 PPE。逐季列數見[統籌核對 7613812198](https://github.com/YiCheng0608/stock-lab/issues/1463#issuecomment-7613812198)。
      - 下市 4,106 列、轉板 737 列，`ppe` 都 100% 非空。
      - element：證券 2013～2017 是 `PropertyAndEquipment`（241 列），其餘格式與年份都是 `PropertyPlantAndEquipment`。有值沒有 element（或反過來）兩欄都 0。
      - 對頁面（AC-4，3 家 6 格：active 對 MOPS `t164sb03`、下市對財報 PDF，千元、容差 1）：數值不符 0。
  - **來源與可得日**：整張表只有 `source=mops_tifrs_zip`。`raw_payload_id` 指向該季整包那列 `raw_payloads`（`mops_tifrs`，和 `xbrl-apply` 共用），`data_as_of` 是季底日。`announcement_date` 照 EPS 的法定期限（產業碼對到格式，遇休市順延；期限還沒到時用抓取日）。
  - **`data_json`**：成員名稱與 sha256、整包 sha256、產業碼、`cr`／`ir`／`er`、格式、整包的 EPS、`target_rule`（`t163sb04_eps`、`snapshot_eps` 或 `bar_window`）、每欄用的 element 與 context id（`elements`）、`not_applicable` 的欄、可得日依據（`announcement_basis`、`statutory_deadline`、`deadline_calendar`；外國發行人 2021 年起的 Q2 另記 `deadline_rule`、`foreign_issuer_basis`，其他列不記）。
  - **缺值**：沒申報的科目與格式本來就沒有的科目都存 NULL，不補零；後者列在 `not_applicable`（上表最後一欄，依產業碼：銀行 `basi`、金控 `fh`、保險 `ins`、證券 `bd`）。附註 taxonomy（命名空間或 inline 前綴含 `notes`）的 fact 不取。每個 element 只讀它那一欄用的 context（資產負債表是季底時點、其餘是 YTD）。另一種 context 的 fact 不解析：2013Q1 有 117 家把現金政策的附註文字標成 YTD 的 `CashAndCashEquivalents`。成員裡沒有季底 context（非曆年制）的公司不寫。金融業在資料層不排除。
  - **寫給誰**（`stock`／`ipo` 標的）：
    - 同季有 `t163sb04` 列（`target_rule=t163sb04_eps`）或 daily 的 OpenAPI 快照列 `mops_fundamental`（`snapshot_eps`；2026Q2 起研究 DB 的 active 是這種列，`fundamentals backfill` 不會把它換成 `t163sb04`）的標的，整包 EPS 要和它相同；不同的不寫，計 `eps_different`，代號被新公司重用時舊公司的數字不會寫到新公司上。表的值仍然只取自整包（[#1083 決定](https://github.com/YiCheng0608/stock-lab/issues/1083#issuecomment-7207679098)）。
    - 沒有上述列的 `delisted`、`transferred` 標的（含轉板前的舊標的），照 `xbrl-apply` 的窗口：季底起 670 天內有日線（`target_rule=bar_window`）。
    - 其他不寫：沒有上述列的 active（例如存託憑證、研究 DB 副本之後才申報的公司），計 `no_identity_row`；研究 DB 沒有的興櫃、公開發行公司計 `not_in_db`。
  - **寫入前的核對**：每季兩項，任一項有一家不同、一家都沒比到，或比不到的（沒有成員、讀不了、沒有 EPS）超過核對家數的 1%，那一季就不寫，命令停下（`failed`）。容差 1 千元。整包 EPS 和下面那些列不同的（`eps_different`）超過核對家數的 1% 也停：代號重用一季只有零星幾家，多了表示來源出錯。
    - 損益表：上一點那些列，整包 EPS 相同的公司。`t163sb04` 列核對 `gross_profit_ytd`、`operating_income_ytd` 對 `data_json` 的「營業毛利（毛損）淨額」「營業利益（損失）」，`net_income_ytd` 對「本期淨利（淨損）」（沒有數字時依序取「本期稅後淨利（淨損）」「繼續營業單位本期純益（純損）」），`net_income_parent_ytd` 對「淨利（淨損）歸屬於母公司業主」或「淨利（損）歸屬於母公司業主」（#1140），`operating_expense_ytd` 對「營業費用」（#1257；證券、「其他」與 2026 起保險 IFRS 17 格式的頁面沒有這欄，不比）；快照列沒有毛利與淨利，只核對營業利益對「營業利益」，格式沒有營業利益的（銀行、金控）不比。那欄空白、`--` 或沒有這欄的不比；有值而整包沒有算不同。例外是母公司淨利：`t163sb04` 只有個體報表那一欄是 `--`，所以合併報表（`cr`）的成員遇到那欄空白或 `--` 算不同（沒有這欄的頁面仍然不比）。計數依來源分開記在 `income_by_source`。
      - **母公司淨利標成前手權益**（[決定 7370861043](https://github.com/YiCheng0608/stock-lab/issues/1140#issuecomment-7370861043)）：合併報表的成員沒有 `ProfitLossAttributableToOwnersOfParent`、頁面母公司欄是空白或 `--`、頁面「淨利（淨損）歸屬於共同控制下前手權益」（或「淨利（損）…」）有數字，三個都成立時，母公司淨利不比，計 `income_parent_former_owner`，`parent_former_owner_rows` 逐列記代號與頁面的本期淨利、母公司、前手權益三格（每季最多 200 列）。`net_income_parent_ytd` 存 NULL，不拿前手權益頂替：別家的前手權益是真的另一份（上面「合併報表的母公司＋非控制權益」那 11 家）。例子是 3531 的 2014Q3：整包把母公司那一份 29,368 千元標成 `ProfitLossAttributableToFormerOwnerOfBusinessCombinationUnderCommonControl`，頁面跟著放在前手權益那欄；2013Q1～2026Q3 只有這家與 2016Q4 的 3530、2017Q1 的 9925 三列。任一條件不成立照上一點比。
    - 資產負債表：該季一個市場的 `t163sb05`（上市、上櫃逐季輪流：`(年×4＋季)` 為偶數是上市），頁上每家的 `total_assets`、`equity_total` 對「資產總額／總計／合計」「權益總額／總計／合計」。
  - **命令**（[CLI](ops/CLI.md#現有-worker-cli)）：
    - `fundamentals statements-check-fetch --start --end --dir` 把每季那一頁存到 `<dir>/t163sb05/<季>-<市場>.html`，`<dir>/t163sb05/manifest.json` 記 form、sha256、家數與抓取時間；不碰 DB。請求規則同 `xbrl-fetch`：一季 1 個請求、間隔 ≥ 5 秒、台北 20:30～23:30 與 08:00～09:00 不發、已有而且 sha256 相符的不重抓、連續 3 季失敗就停。不重試：非 200、連線錯誤、版面認不得、封鎖頁、市場或季別不對都算該季失敗，不存檔；輸出的 `requests` 就是送出的 HTTP 請求數。
    - `fundamentals statements-apply --start --end --dir [--dry-run] [--exclude-file]` 讀 `xbrl-fetch` 的整包目錄與上面的頁，`run_type=quarterly_statements_backfill`，一季一個 commit，`coverage_manifest` 每季記核對計數、各組（`active`／`delisted`／`transferred`）的列數、各 `target_rule` 的列數與各欄缺值數（分母不含 `not_applicable`）。只在研究 DB 跑，持有維護模式（`--dry-run` 除外）；重跑 `changed 0`。成員的讀法與防護同上一節。

### 正式 DB 的季報大項與現金流量

正式 DB 的 `quarterly_statements`（0042）原本只建空表，AI 持有名單的輸入因此每天列「季報的資產負債與現金流：正式資料庫無資料」與「季度 ROE：候選池各檔都無資料」（[#1603](https://github.com/YiCheng0608/stock-lab/issues/1603#issuecomment-7812574155)）。[#1617](https://github.com/YiCheng0608/stock-lab/issues/1617) 比較了三種做法，選定 **A＋B，不用 C**（[決定 7838517134](https://github.com/YiCheng0608/stock-lab/issues/1617#issuecomment-7838517134)）。A、B 都算現有官方來源的新端點，比照 [#1 7205627029](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7205627029)。正式 DB 怎麼收、排程與看門狗，見 [#1643](https://github.com/YiCheng0608/stock-lab/issues/1643)。比較與實測見 [#1617 回報 7837924888](https://github.com/YiCheng0608/stock-lab/issues/1617#issuecomment-7837924888)：2026-12-18 送出 17 個官方請求，MOPS 舊站 0 個。

| 做法 | 端點 | 欄位 | 期別 | 請求量與耗時 | 限制 |
| --- | --- | --- | --- | --- | --- |
| **A：每天收大項**（選定） | TWSE OpenAPI `t187ap07_L_<格式>`（資產負債）、`t187ap06_L_<格式>`（綜合損益）；TPEx `mopsfin_t187ap07_O_<格式>`、`mopsfin_t187ap06_O_<格式>`。格式有 `ci`、`basi`、`bd`、`fh`、`ins`、`mim` 六種 | 資產負債只有大項：流動／非流動資產、資產總計、流動／非流動負債、負債總計、股本、歸屬母公司權益、權益總計等。綜合損益從營收到 EPS，含本期淨利與歸屬母公司淨利 | 只有最新一季，沒有年季參數；每天重新出表 | 全市場每天 24 個（6 格式 × 2 表 × 2 市場）；`ci` 每個約 1 MB，其他格式 10～30 KB | 沒有現金流量表，也沒有現金、應收、存貨、借款等明細；換季後沒有上一季，晚申報與更正收不到（同系列 `t187ap14_L` 是這樣，見[季度財報回補](#季度財報回補)「daily 自動回補」，本系列的換季日還沒實測） |
| **B：每季收現金流量**（選定） | MOPS 新站 `POST https://mops.twse.com.tw/mops/api/t164sb05`，JSON `{"companyId","dataType":"2","year":<民國年>,"season","subsidiaryCompanyId":""}` | 現金流量表全表，有本期 YTD 與去年同期兩欄；`reportType` 標合併或個體 | 可指定年季（113 年第 2 季也查得到） | 一家一季 1 個，全市場每季約 1,950 個；3.5 秒間隔約 2 小時 | 新站沒有 robots.txt（[官方來源共同限制](#官方來源共同限制)）；新站的 `api/t163sb05` 回 302，彙總頁仍只在舊站 |
| C：XBRL 整包（不用） | 研究 DB 現行的 `tifrs-<年>Q<季>.zip`（[下市股的季度 EPS](#下市股的季度-epsxbrl-整包)） | `quarterly_statements` 全部欄位 | 可指定季，含之後下市的公司 | 一季 1 個；近 8 季每包 79～132 MB，下載 7～25 分鐘，常在中途斷線 | MOPS 舊站，robots.txt 全站禁止，新用途不加（[MOPS 舊站與電子書的搬移](#mops-舊站與電子書的搬移)）。當季的包會重建：2026-11-20～28 抓的近 4 季，成員時間戳就是抓取前後幾天 |

- **核對**（0 個請求，對研究 DB 的 2026Q3）：
  - A：上市 `ci` 995 家、上櫃 `ci` 838 家、上市 `basi` 9 家，歸屬母公司權益與歸屬母公司淨利全部相同。個體報表的公司（上市 62、上櫃 102、`basi` 3）這兩欄空白，改取「權益總計」「本期淨利（淨損）」就相同。這和整包的 `FALLBACKS` 是同一條規則。
  - B：2330（2024Q2、2026Q3）與 1240（2026Q3）的「營業活動之淨現金流入（流出）」「取得不動產、廠房及設備」，和研究 DB 的 `cfo_ytd`、`capex_ytd` 相同，單位都是千元。
- **選定的做法**：
  - 寫進 `quarterly_statements`，不加 migration。A 填資產負債、損益大項與兩種權益、淨利；B 填 `cfo_ytd`、`capex_ytd`、`depreciation_ytd`、`amortisation_ytd`。其餘明細欄留 NULL，`data_json` 記來源與沒讀的欄。
  - 可得日用首見出表日，和 `fundamental_snapshots` 同一個口徑；研究 DB 的這張表用法定期限，兩邊不同。
  - 換季後漏收的晚申報公司，由每季 job 改問新站單一公司的資產負債、綜合損益頁補上。
  - 2026Q2 一季的歷史也用這兩頁補，讓單季 ROE 從 2026Q3 起算得出來。兩頁在 2026-12-18 實測可用（[提問 7839188952](https://github.com/YiCheng0608/stock-lab/issues/1643#issuecomment-7839188952)：10 個請求，值與研究 DB 相同），決定只補資產負債與損益、不補現金流量（[決定 7839459258](https://github.com/YiCheng0608/stock-lab/issues/1643#issuecomment-7839459258) 第 3 點），命令見下面的「2026Q2 的歷史」。
- **季度 ROE**：不存，讀的時候算。
  - 分子是單季歸屬母公司淨利：Q1 用 YTD，其餘用本季 YTD 減同年前一季 YTD，Q4 用年度減 Q3 YTD。前一季缺時留空，不用年化補。
  - 分母是本季底與上季底歸屬母公司權益的平均。個體報表退回本期淨利與權益合計。
  - 任一季底的權益缺值或 ≤ 0 時，ROE 留空，不補 0。
  - `fundamental_snapshots.roe` 來源沒有這欄，維持空白。
  - 研究 DB 最近 8 季（2024Q4～2026Q3），算得出的公司是母體的 1,858／1,860～1,990／1,991。算不出的幾乎都是缺上一季 YTD 的新上市公司：它們上市前只申報半年報與年報。
- **時點**：
  - 依研究 DB 的實際上傳日（[季報的實際上傳時間](#季報的實際上傳時間)），2025Q1～2026Q2 各季：
    - 一般業期限（5/15、8/14、11/14、3/31）前已申報 92.3%～99.1%，Q2 較低，因為銀行、證券、保險與外國發行人的期限是 8/31；
    - 最後期限（金控 5/30、8/31、11/29）前 98.8%～99.9%；
    - 最早的 10% 在期限前 8～9 天。
  - A 在申報後下一次交易日的 daily 寫入；申報到 OpenAPI 出表的延遲還沒實測，由 [#1643](https://github.com/YiCheng0608/stock-lab/issues/1643) 記下。AI 名單讀可得日 ≤ T 的最新一季。
- **正式 DB 的收法**（[#1643](https://github.com/YiCheng0608/stock-lab/issues/1643)，[決定 7839459258](https://github.com/YiCheng0608/stock-lab/issues/1643#issuecomment-7839459258)）：
  - **A**：每天 collect 的 `quarterly_statements` 步驟（[`quarterly_statements_collect.py`](../backend/worker/quarterly_statements_collect.py)），快照 collect 才跑，回補日期不跑。12 份來源（6 格式 × 2 市場）各問資產負債與綜合損益兩表，上市、上櫃輪流，同 host 間隔 3.5 秒，共 24 個請求。每份來源每天一筆 `ingestion_runs`（`run_type=quarterly_statements_collect`，`source` 是 `twse-ci` 這類來源名），23:00 重跑只問當天沒成功的來源；一個 host 失敗後，這次 run 不再問它。失敗不讓 collect 失敗，只記在 collect run 的 `metadata_json.quarterly_statements`。
    - 列的 `source` 是 `twse_t187ap06_07`／`tpex_t187ap06_07`，`raw_payload_id` 指資產負債表那份，綜合損益那份在 `data_json.income_raw_payload_id`。
    - 金額是千元，`"-"`、`"--"`、空白存 NULL，0 照存 0。讀不懂的格子、少了必要科目（資產總計、權益總計、本期淨利）、同一家兩列，整份來源不寫。市場沒有該格式的公司時，官方回的不是 `[]`，而是一列除 `出表日期`／`Date` 外每一欄都是空字串的佔位列（2026-12-19 上櫃 basi、fh、ins、mim 都是這樣）：佔位列跳過不寫，來源照記 `success`，metadata 記 `placeholder_rows`；只有代號、年度、季別空、其他欄有值的列不算佔位列，整份照樣不寫（[決定 7858279755](https://github.com/YiCheng0608/stock-lab/issues/1643#issuecomment-7858279755)）。
    - 個體報表兩個母公司科目空白，照 `FALLBACKS` 退回權益總計與本期淨利，記在 `data_json.fallbacks`。
    - 只出現在一張表的公司不寫，記 `unpaired`。主檔沒有的代號記 `unmatched_symbols`。
    - 出表日期每天都換（2026-12-18 四份全是 1151218），所以 `announcement_date` 取第一次看到的出表日期，之後只會改早、不改晚，`data_json.announcement_basis` 記 `first_seen_release_date`。值沒變的列不寫；值變了就原地改，改動記 `revisions`，`data_json` 裡 B 寫的 `cash_flow` 保留。
  - **B**：serve 的 `statements` job，每天台北 09:10 跑 `worker.cli quarterly-statements season`（[`quarterly_statements_season.py`](../backend/worker/quarterly_statements_season.py)，讀頁在 [`quarterly_statements_pages.py`](../backend/worker/quarterly_statements_pages.py)）。
    - 只在最後期限隔天起 30 天內動作：Q1 6/1、Q2 9/1、Q3 12/1、Q4（年報）隔年 4/1。窗口外記 `skipped`（`outside_window`），0 個請求。
    - 對象是上市櫃普通股（`stock`、`ipo`，active）。已有該季列、還沒有 `data_json.cash_flow` 的，問 `t164sb05`。
    - 晚申報要等 A 換季：該季有列的公司不到 90% 時，沒有列的公司一頁都不問，只記 `deferred` 家數；只剩這種公司時也寫一筆 `status=deferred`、0 個請求的 run。到 90% 以上才算晚申報，問 `t164sb03`、`t164sb04` 寫新列，再問 `t164sb05`。`t164sb03` 回 406「查無相符資料」就不問另兩頁，隔天再問。
    - 一次一個請求，間隔 3.6 秒。20:30～23:30、08:00～09:00 與偶數整點的 :58～:10 不發請求，等過去再發。連續 3 個請求失敗就停；150 分鐘停（job 上限 160 分鐘）。沒做完的隔天 09:10 接著做：這一季之前的 run 失敗過的公司（`metadata_json.errors` 的 `symbol`）排到最後，先問其他公司與晚申報，每天都讀不懂的頁不會一開跑就連續失敗停掉（run 記 `retried_last` 家數）。上一筆停在 `running` 的 run（主機睡眠、容器重建）由下一輪記 `abandoned`，不擋。
    - 每個回應存一筆 raw（`source=mops`，endpoint 帶 `companyId`、`year`、`season`），每家寫完就 commit。一天一筆 `ingestion_runs`（`run_type=quarterly_statements_season`），記請求數、`deferred`、`no_data`、`failed`、`late_written` 與各結果家數。
    - 現金流量寫 `cfo_ytd`、`capex_ytd`、`depreciation_ytd`、`amortisation_ytd`，`data_json.cash_flow` 記 `source=mops_t164sb05`、raw id 與合併／個別，列的其他欄不動。
    - 晚申報的列 `source=mops_t164sb03_04`，`announcement_date` 是第一次讀到的台北日期（`first_seen_fetch_date`）。
    - 三頁的科目名：資產總額／資產總計、負債總額／負債總計、流動資產合計、流動負債合計、股本合計／股本、歸屬於母公司業主之權益合計；歸屬母公司淨利取損益歸屬段第一個「母公司業主」列（後面那個是綜合損益的）；季底欄與 YTD 欄由欄名（`115年09月30日`、`115年01月01日至115年09月30日`）找。Q4（年報）的損益表與現金流量表 YTD 欄名是 `114年度`（2025Q4），只在第 4 季、只收該季那一年的「年度」欄；年報的母公司業主列寫成 `母公司業主（淨利∕損）`（U+2215），和全形 `／` 都認（[決定 7860465794](https://github.com/YiCheng0608/stock-lab/issues/1643#issuecomment-7860465794)）。部分半年報（2026Q2 的 6825、7869）損益表的 YTD 欄名是 `115年上半年度`，只在第 2 季、只收該季那一年的「上半年度」欄；同季的現金流量表仍是日期欄名（6825 的 2026Q2 `t164sb05`，2026-12-19 實測），不認上半年度（[#1659](https://github.com/YiCheng0608/stock-lab/issues/1659)）。認不得的回應（別家、別季、缺欄）記失敗。
  - **2026Q2 的歷史**：`quarterly-statements pages --quarter 2026Q2 --pages balance,income` 同一套程式，問該季還沒有列的公司的兩頁，不補現金流量（決定第 3 點），沒有窗口與 90% 的限制；2026-12-19 副本上是 4,002 個請求，以 AC-3 實測每個 4.17 秒算約 4.6 小時。
  - **看門狗**：`invariant_quarterly_statements_coverage`（[WATCHDOG](ops/WATCHDOG.md)）。
  - **讀這張表時注意**（[#1986](https://github.com/YiCheng0608/stock-lab/issues/1986)）：`mops_t164sb03_04` 的列沒有 `data_json.report_format`（2026Q2 全部 1,990 列、2026Q3 1 列），A 的列存的是代碼（`ci`、`basi`…），不是 `t163sb04` 的名稱。`data_json.fallbacks` 有 `net_income_parent_ytd` 時，歸屬母公司淨利是用本期淨利補的，`t163sb04` 在同一格是空的。
  - **和 `t163sb04` 的核對**（[決定 8234885804](https://github.com/YiCheng0608/stock-lab/issues/1986#issuecomment-8234885804)，正式 DB 對 2026-12-11 的 `t163sb04` 原始檔）：一般格式 2026Q2 1,944 家、2026Q3 1,946 家，毛利、營業利益、本期淨利與歸屬母公司淨利都相同，只有 2067 的 2026Q3 淨利不同（2026-12-14 重編，新表是重編後的值）。

### 月營收

個股頁財務分頁的「月營收」表讀 `monthly_revenues`，每家公司每月一列（唯一鍵 `(instrument_id, revenue_month)`，`revenue_month` 存該月 1 日）；不納入訊號策略與評分，X4 名單讀它（[#1016](https://github.com/YiCheng0608/stock-lab/issues/1016)）（[#530](https://github.com/YiCheng0608/stock-lab/issues/530)，實作在 [`worker/monthly_revenue.py`](../backend/worker/monthly_revenue.py)）。

- **欄位與單位**：`revenue`（當月營收）、`prior_year_revenue`（去年當月營收）、`cumulative_revenue`（當月累計營收）是千元；`yoy` 是來源的「去年同月增減(%)」，不自己重算：快照是全精度，MOPS 頁截斷到小數 2 位（2330 115/09 為 54.6486 → `54.64`）。上月營收、上月比較、去年累計、前期比較、備註存 `data_json`。來源是空白（上月或去年同月為 0）時存 NULL，不補 0。
- **每日快照**：collect 抓 `t187ap05_L`、`mopsfin_t187ap05_O`，各 1 個請求。兩份都只有一個月（`資料年月`），整份共用一個 `出表日期`；例如 2026-11-06 抓到的仍是 10/17 出表的 9 月表，10 月要等申報期限 11/10 之後才換。可得日用出表日期，`data_json.announcement_basis = release_date`。列的 `資料年月` 不一致、同一代號兩次、出表日期讀不到或不在該月之後時整份不寫；出表日期晚於收集日的列略過（回補舊日期時不讀今天的表）。取得、解析或寫入失敗是非核心 warning（`TWSE monthly revenue unavailable`／`TPEx …`），collect 仍為 `success`，各交易所分開寫，一邊失敗不影響另一邊。
- **回補**：`worker.cli revenue backfill`（[CLI](ops/CLI.md#現有-worker-cli)）抓 MOPS 營業收入統計表靜態頁，預設上個月往回 24 個月，每個市場月 2 頁，共 2 × 2 × 24 = 96 個請求，同一 host 間隔至少 3 秒。`_0` 只有國內公司；國外公司（`-KY`、`-DR`）在 `_1`，兩頁不重疊（115/09 上市 997＋94、上櫃 867＋30 檔，合起來涵蓋快照的全部公司）。頁面是 Big5（cp950），raw 存 `mops` 來源，內容是 URL 與解碼後的 HTML，`data_as_of` 是月底日。少數頁有 cp950 沒有對應的 Big5 造字（2013-02 上市 `_0` 在 2539 櫻花建的備註有 `c8 ba`、`c8 bb` 兩個字，[#774](https://github.com/YiCheng0608/stock-lab/issues/774)）：每個造字（lead byte 加 trail byte 兩個位元組）讀成 1 個 U+FFFD，不用 `errors="replace"`（它只吞 lead byte，會把後面的字讀錯）；一頁最多 8 個，而且只能落在「公司名稱」或「備註」，落在數值欄、代號、表頭、合計列或頁尾，或超過 8 個，該頁失敗。有造字的頁 raw 另存原始位元組（`content_base64`）與各字的位置（`undecodable`：`offset`、`bytes`），超過上限的頁只存這兩項、不存 HTML，先存 raw 再記失敗；讀進來的頁記 warning `<月>:<市場>:<頁>: N undecodable cp950 characters replaced with U+FFFD at bytes …: <代號> <欄> ×<數>`（run 為 `partial`）。能完整解碼的頁 raw 跟以前相同。頁首的「出表日期」是當天產生頁面的日期，不是申報日，不使用。MOPS 偶發 `502 Unreachable Server`（探路時等 10 秒重試就成功），傳輸錯誤、429 與 5xx 依序等 5、10、20 秒各重試一次；仍失敗記該頁失敗，連續 3 頁失敗停跑，重跑可補。`_0` 與 `_1` 若出現同一代號，留先讀到的那頁、後一頁的列不寫，記 warning（run 為 `partial`）。
- **頁面格式**：每個產業一張表，欄位依序是公司代號、公司名稱、當月營收、上月營收、去年當月營收、上月比較增減(%)、去年同月增減(%)、當月累計營收、去年累計營收、前期比較增減(%)、備註，與快照同口徑；每表最後的「合計」列與頁尾的「全部國內／國外上市（上櫃）公司合計」不是公司。標題不是請求的市場與月份、頁尾總計不是請求的國內／國外頁、表頭改變、公司列不是 11 格、同一代號兩次，或回應是阻擋頁時，整頁記失敗、不寫入。還沒有公司申報的月份，頁面照樣存在（200，不是 404），只有標題與「查無資料」、沒有表與頁尾總計（[#539](https://github.com/YiCheng0608/stock-lab/issues/539)，2026-11-06 實測尚未結束的 115/11）：該月期限（遇休市順延）以前記 `empty`、不算失敗，過了期限仍是這樣才記失敗。
- **可得日**：回補的月份沒有申報時間，`announcement_date` 用法定期限次月 10 日（證券交易法第 36 條），遇休市順延到下一個交易日，順延規則同[季度財報回補](#季度財報回補)（有 `trading_calendar_days` 的年度照官方休市表，沒有的只順延週末）；`data_json` 記 `announcement_basis: statutory_deadline`、`statutory_deadline`、`deadline_calendar`。回補前要先有對應年度的休市表（`trading-calendar --year <年>`），缺的話會退回只順延週末（`deadline_calendar: weekend_only`），例如 2025-10-10 國慶會記成當天而不是 10/13；網站版休市表從 2021 年起有內容（2020 年以前回 `total 0`，[#692](https://github.com/YiCheng0608/stock-lab/issues/692) 實測），所以研究 DB 回補的 2013～2020 年月份只順延週末。期限還沒到的月份（例如 11/6 跑時的 10 月，已申報的公司先列出）用抓到那天的台北日期，`announcement_basis: first_seen`。可得日的意思同季報：該日結束後可得，研究截止日期等於可得日時列入。逾期申報的公司會比實際早「可見」。
- **兩個來源同一個月**：可得日照季度回補的規則，保留較早的那個與它的依據（9 月快照的 10/17 調成 10/12，10/10 是週六）。數值先比對：當月營收、去年當月營收、當月累計營收相等，年增率相差不到 0.01（MOPS 頁截斷到小數 2 位）算同值。
  - **同值**：回補遇到快照寫的列，不改數值與來源，只調可得日；回補寫的列被快照涵蓋時，數值與來源換成快照的（年增率是全精度）。
  - **不同值是公司更正**（[#543](https://github.com/YiCheng0608/stock-lab/issues/543)）：快照出表後公司更正的數字，MOPS 頁會更新、快照不會（115/09 有 7 檔不同，例如 4426 利勤 118,949 → 121,157 千元），同月以 MOPS 頁為準：數值改成 MOPS 的，`source` 改為 `mops_t21sc03`，`raw_payload_id` 指向該 MOPS 頁；原快照的數值、`source`、`raw_payload_id` 與出表日期（`release_date`）存在 `data_json.superseded_snapshot`，個股 API 帶 `corrected: true` 與原值，財務分頁標「已更正」（[UI_COPY_SPEC §8.2](UI_COPY_SPEC.md#82-個股詳情的第一屏)）。回補先寫、快照後到時也一樣：MOPS 值不動，第一次不同的快照記進 `superseded_snapshot`。回補計 `corrected`，算在 `changed` 裡。
  - **更正之後的快照**：快照再發布同一個舊值（只換出表日期）不改回；快照帶來與 MOPS 不同的新值（公司再次更正）也不寫入數值，`superseded_snapshot` 保留第一次被取代的值，以下一次回補讀到的 MOPS 頁為準；快照改成和 MOPS 相同時仍是已更正。之後的 MOPS 頁若回到原快照值，回補寫回該值並拿掉 `superseded_snapshot`。
- **冪等**：數值、來源、可得日與它的依據都沒變的列不寫（`data_json`、`raw_payload_id`、`collected_at` 也不動），重跑 `changed` 是 0；快照換了出表日期但數字相同時也不寫。
- **daily 自動回補**（[#536](https://github.com/YiCheng0608/stock-lab/issues/536)）：月快照出表後到下個月換表前不再更新，例如 9 月表 10-17 出表、到 11 月 10 月表出來前都是那一份。2026-11-06 比對時，10-20～10-30 上市的 7 檔新股（2249、6825、6898、6938、6467、7710、7867）的 9 月營收只在 MOPS 頁上有；期限前已申報的下個月（11-06 時 10 月有 289 檔）也要等換表才進快照。daily 的 period_backfill 步驟在每月 1～20 日每天補上個月與上上個月，窗口、上限與記錄見 [SCHEDULING](ops/SCHEDULING.md#日誌與-run-記錄)。出表後更正的數字依「兩個來源同一個月」以 MOPS 頁為準，自動回補會把快照寫的舊值改成 MOPS 頁的值，之後每天的 collect 不會改回。

#### 下市與轉板公司的月營收

`t21sc03` 頁與快照都只列今天的公司，下市股沒有任何一個月（[#781 AC-1](https://github.com/YiCheng0608/stock-lab/issues/781#issuecomment-6894356247)）。研究 DB 用下面兩種方式補一部分（[#782](https://github.com/YiCheng0608/stock-lab/issues/782)，實作在 [`worker/monthly_revenue_company.py`](../backend/worker/monthly_revenue_company.py)）。三個命令都只在研究 DB 跑：DB 旁沒有 `research-db.json`（`purpose` 是 `research_history`）就印 `refused`、exit 2。

- **月份範圍**：標的第一根日線那個月往前 13 個月，到最後一根日線那個月，從 2013-01 起。13 是 `tools/research` 用月營收的特徵裡回看最長的 `revenue_high_12` 要的 12 個月，加上公告延遲的 1 個月：第一根日線在 M 月、早於 M−1 月的期限時，已公告的是 M−13～M−2（[review 6895006123](https://github.com/YiCheng0608/stock-lab/pull/784#issuecomment-6895006123)）。現存的股票本來就有上市前的月營收，所以下市股也補到上市前，兩邊口徑一致（[決定 6894566253](https://github.com/YiCheng0608/stock-lab/issues/782#issuecomment-6894566253)）。
- **可以問的最後一個月**：期限（次月 10 日，遇休市順延）在今天（台北）之前的最新月份。月份結束了、期限還沒到時，公司可能還沒申報，MOPS 回「查無資料」，那個答覆又會被存下來沿用，所以不問。範圍的上限與分類用的月份都不晚於它。
- **同一家公司的名稱比對**：兩邊都做 NFKC、去掉所有空白，再去掉結尾的 `*`、`-KY` 與開頭的 `F-`。
- **轉板**（`revenue transfers`，0 個請求）：轉板公司是兩個標的，今天的上市頁把它上櫃那幾年的月份列在上市標的上。對每個 `transferred` 標的，找另一交易所同代號的標的，兩個條件都成立才算同一家公司：正規化後名稱相同，以及新標的第一根日線在舊標的最後一根之後 7 天內。不成立就略過並列出。舊標的範圍內的月份從新標的**複製**一列：數值、可得日、`raw_payload_id` 照原列，`source=mops_t21sc03_transfer`，`data_json.copied_from` 記原標的的 id、交易所與 `source`。新標的的列不動，轉上市後的頭 12 個月才有完整的回看。重跑時，原列更正過的月份會同步過來；舊標的那個月已有其他來源的列就不動（`kept`）。不加 `--apply` 只印對應與月數。新標的是 `delisted`（轉板後又下市）的列在 `twin_delisted`：它的月份要等 `company-backfill` 補完，再跑一次 `transfers` 才複製得到。
- **下市股分類**（`revenue company-classify`）：對象是 `delisted` 的 `stock`／`ipo`，要有日線，分類月在 2013-01 以後。每檔問 1 次單一公司頁，用最後一個有日線的月份，晚於「可以問的最後一個月」時改用它：
  - 頁上是「該 <代號> 公開發行公司不繼續公開發行！」：`not_public`。破產（2475 華映）、合併消滅（2888 新光金）是這樣，這些公司的月營收補不到。
  - 有營收表、通過檢查：`found`。這個月同時寫入。
  - 頁上是「該 <代號> 上市公司已下市！」：`delisted_notice`。這一頁對已下市的上市公司不給月份（[#854](https://github.com/YiCheng0608/stock-lab/issues/854)：run 8795 的 TWSE 3598 奕力、3682 亞太電）。
  - 頁上是「外國發行人免申報本項資訊」：`foreign_exempt`。外國發行人（KY、F- 公司）免申報這一頁，頁上不印代號（run 8795 有 11 檔，例如 TPEx 1258 其祥-KY、TWSE 3697 F-晨星）。
  - 頁上是「查無資料」或「資料庫中查無需求資料。」：`no_data`，列出來，等統籌決定。後者是 run 8795 對 TPEx 5371 中光電 2026-08 的回答：月份已過期限，頁面和其他固定頁一樣只有一句、沒有表，意思同樣是那個月查不到申報，所以歸同一類。
  - 上面四種沒有表的頁面都是已回答：不算失敗、連續失敗的計數歸零，回應存下來，重跑時重讀、不再問。
  - 頁首的公司名稱和標的名稱（正規化後）互不包含：`name_mismatch`，不寫入、列出來。代號被後來的公司重用時，`co_id` 可能查到現在那家。
- **補「查得到」的**（`revenue company-backfill`）：分類為 `found` 的標的，範圍內還沒有列的月份每月 1 個請求。每一頁都重新核對公司名稱。`not_public`、`delisted_notice`、`foreign_exempt`、`no_data`、`name_mismatch` 都不補，`--plan` 的 `classes` 列出各類的檔數；backfill 中途某個月回了固定頁面，那個月記成該類（`write`），不寫入、不算失敗。
- **頁面檢查**：隱藏欄位 `Q1V`、`Q2V` 要是請求的代號與民國年月，頁面印的「民國YYY年MM月」也要相同，單位要是「新台幣仟元」；表頭是「項目／營業收入淨額」，接著 8 列依序是本月、去年同期、增減金額、增減百分比、本年累計、去年累計、增減金額、增減百分比，再來是備註。不合就記失敗、不寫入。KY 公司另有一種雙幣別版面（TWSE 1592 英瑞-KY 2021-06，#854）：表頭是「項目／合併營業收入淨額」，下一列分「新台幣」與「功能性貨幣(美元)」兩欄，8 列之後多兩列換算匯率，最後是「備註」；頁上沒有 `Q1V`、`Q2V`，所以只核對印出的年月，公司由名稱比對（`name_mismatch`）把關。只讀「新台幣」那一欄，寫進和一般版面相同的欄位，`data_json` 另記 `幣別`、`功能性貨幣`與兩個匯率；找不到「新台幣」欄就記失敗，不拿另一欄。本月 → `revenue`、去年同期 → `prior_year_revenue`、第一個增減百分比 → `yoy`、本年累計 → `cumulative_revenue`（千元）；8 列的文字、備註、`co_id`、頁首名稱與公司類別（例如「公開發行公司」）存 `data_json`。
- **可得日**：同 `t21sc03`，法定期限次月 10 日，遇休市順延（`announcement_basis=statutory_deadline`）。
- **raw 與續跑**：每個回應存一列 `raw_payloads`（`source=mops`），`endpoint` 是 `…/ajax_t05st10_ifrs?co_id=<代號>&year=<民國年>&month=<月>`，內容是表單與 HTML。發請求前先找同一個鍵的已存回應：檔案的 sha256 要和 `raw_payloads` 那列相同、內容要通過檢查，有就重讀、不重抓；分類結果也是從已存的回應重讀，所以沒有另外的表。中斷後重跑就接著做，失敗的那一個下次再問。
- **請求規則**：同一 host 每個請求間隔至少 5 秒；台北 20:30～23:30 與 08:00～09:00 不發，下一個請求（等完間隔之後）會落在這兩段時就停，run 標 `partial`，之後重跑接續；不重試；封鎖頁（`查詢過於頻繁` 等）、非 200、空回應、傳輸錯誤或認不得的頁面連續 3 次就停。`--max-requests N` 限制這次最多發幾個（已存的不算）；`--plan` 只印對象與請求數，不發請求、不寫入；`company-classify --plan` 另印已有存檔回應、不再問的檔數與各自的類別（`answered`）。
- **run**：`run_type` 是 `revenue_transfer_copy`／`revenue_company_classify`／`revenue_company_backfill`，metadata 有每家（每月）的結果、raw id 與中止原因；每個請求之後 commit，跑到一半也讀得到。例外時 run 記 `failed` 與已完成的部分，再把例外拋出。

### MOPS 舊站與電子書的搬移

`mopsov.twse.com.tw`（MOPS 舊站）與 `doc.twse.com.tw`（TWSE 電子書）的 robots.txt 對所有 UA 全站禁止（[評估過暫不收的來源](#評估過暫不收的來源)「robots.txt」）。使用者 2026-12-22 決定（[#1 7941424857](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7941424857) 第 2 點）：

- **現有的 collect 與回補暫時照舊**，搬完前不中斷每天的資料；
- **逐步搬走**，一項一張單，搬完就停止存取；搬不了的回來問使用者；
- **新用途不加**：`stapap1`、年報文字與之後的新回補都不抓這兩個 host。

替代來源由 [#1746](https://github.com/YiCheng0608/stock-lab/issues/1746) 在 2026-12-22 實測（95 個請求，這兩個 host 0 個）。MOPS 新站的頁分兩種：單一公司頁由新站自己的 `api/<頁>` 回 JSON；彙總頁（`t163sb04`、`t163sb05`、`t21sc04_ifrs`、`t56sb21_q3`、`t203sb02`）只向 `api/redirectToOld` 要舊站網址，仍算舊站，不能當替代。

| 現在的端點 | 誰用 | 替代 | 比對與限制 |
| --- | --- | --- | --- |
| `ajax_t05st03`（公司基本資料）**已搬**（[#1750](https://github.com/YiCheng0608/stock-lab/issues/1750)） | daily 的 theme_discovery；手動 `themes verify` | 新站 `POST https://mops.twse.com.tw/mops/api/t05st03`，`{"companyId"}`，取 `result.mainBusiness.value` | 題材表的 67 個引文在 2026-12-23 全部用新站重核、全過：17 個原樣相符，50 個只差新站把換行寫成「、」，核對時頁面與引文兩邊都去掉「、」再比。不繼續公開發行的公司回 `code` 500 |
| `ajax_t163sb04`（季報彙總） | daily 的 period_backfill；手動 `fundamentals backfill` | 最新一季用每天已收的 OpenAPI `t187ap14`；換季後的缺漏用新站 `api/t164sb04`；歷史用 `mopsfin` 的 `compare/data`（下面） | 2026Q3 上市 1,088、上櫃 900 家，營收與 EPS 差異 0。申報尖峰時 OpenAPI 比舊站晚 1 個交易日，先不接受：等 `t51sb10` 實測後，和月營收用同一套做法（下面的「順序」） |
| `t21sc03`（月營收彙總） | daily 的 period_backfill（每月 1～20 日）；手動 `revenue backfill` | 期限後用每天已收的 OpenAPI `t187ap05`；新掛牌、更正與歷史用新站 `api/t05st10_ifrs`（`{"companyId","dataType":"2","year","month","subsidiaryCompanyId":""}`） | 2026-11 上市 1,090、上櫃 900 家差異 0，舊站多 6 家新掛牌的。**期限前**沒有彙總來源：11 月的 OpenAPI 上櫃 12/11、上市 12/14 的 daily 才換月，舊站 12/2 起逐日就有。候選是新站 `api/home_page/t51sb10` 的當日申報清單加單一公司頁，實測當時清單是空的，要在月初申報期再驗 |
| `ajax_t05st10_ifrs`（單一公司月營收） | 研究 DB 手動 | 新站同名 API（同上） | 2330 從 2014-01 起有值；抽的 4 家在 2013 年只有空的回應。舊站查不到的下市公司與外國發行人查得到（抽 6 家都有） |
| `ajax_t163sb05`（資產負債彙總） | 研究 DB 每季核對 1 頁 | OpenAPI `t187ap07`（最新一季），歷史用新站 `api/t164sb03` 或 `mopsfin` 的 `compare/report` | 最新一季與單一公司頁的比對見[正式 DB 的季報大項與現金流量](#正式-db-的季報大項與現金流量)；`compare/report` 只比過下市的 2475 2016Q2，資產、負債、母公司權益和研究 DB 相同 |
| `tifrs` XBRL 整包 | 研究 DB 每季手動 | 只有一部分：季營收與 EPS、三大報表、轉投資與大陸投資表用 `mopsfin` | 整包本身、會計附註與文字段（`xbrl_text_blocks`）沒有找到替代，**不再抓新的**，已存的留用 |
| `t57sb01`（季報上傳時間） | 研究 DB 手動 | 沒有找到可回補的 | 新站 `api/t57sb01_q1` 只回 `doc.twse.com.tw` 的網址，`api/t163sb01` 沒有上傳日。往後只能每天收 `t51sb10`。**不再抓新的**，已存的留用 |
| `ajax_t56sb21`（內部人轉讓申報） | 研究 DB 手動 | 往後每天收 OpenAPI `t187ap12_L`、`mopsfin_t187ap12_O` | 只有最新一天，也少了異動情形、申報日期、是否申報持股未完成轉讓三欄；歷史沒有找到替代，**不再抓新的**，已存的留用 |

- **順序**（[#1746 決定 7943424952](https://github.com/YiCheng0608/stock-lab/issues/1746#issuecomment-7943424952)），每項一張單：
  1. `t05st03`：已搬（[#1750](https://github.com/YiCheng0608/stock-lab/issues/1750)）。
  2. 實測 `t51sb10`：2026-12-31～2027-01-12 每天（含週末）問當日申報清單，和舊站的當日新增比，標準見下面的「`t51sb10` 實測的判定」。
  3. `t163sb04` 與 `t21sc03`：期限前用「當天申報名單＋一家一頁」，不讓 EPS 與月營收變晚。實測沒過時，EPS 晚 1 個交易日要不要接受再談，月營收再問使用者；在那之前舊站照抓。
  4. 研究 DB 的 `ajax_t05st10_ifrs`、`ajax_t163sb05`。
  5. 研究 DB 的 `tifrs` 整包中，`mopsfin` 有的部分。
- **`t51sb10` 實測的判定**（[#1882 決定 8044238822](https://github.com/YiCheng0608/stock-lab/issues/1882#issuecomment-8044238822)）：工具是 [`tools/audit/filing_list.py`](../tools/audit/filing_list.py)，命令見 [CLI](ops/CLI.md#測試與驗證)，下面的數字就是程式的常數，由測試固定，要改就兩邊一起改。結果只回答**月營收**：1 月上旬不是季報申報期，季報只記看到的主旨，沿不沿用另外決定。
  - **問的時點**：每天台北 15:30、21:05、23:32、23:47，各問上市、上櫃、不分市場 3 個請求，間隔至少 5 秒，不重試；第一次被擋、或連續 6 次失敗就停。23:30 之後的任一次成功就涵蓋當天。清單只有今天，23:47 之後的申報問不到，算進「缺」。
  - **切時間**：某公司第一次出現在舊站第 N 晚的頁，就找清單上「第 N−1 晚到第 N 晚的收取時間」之間的列，跨週末就含六、日；舊站是靜態頁，下界往前放寬 30 分鐘。第一晚沒有前一晚，下界固定是次月 1 日 00:00，不放寬，更早的列不讀。清單比舊站更早有的不算缺，更晚才有的算缺。三份清單取聯集。
  - **有涵蓋的晚**：那一晚與前一晚的舊站 4 頁都在且 sha256 相符，兩晚之間（含兩端）每一天的上市、上櫃都有 23:30 之後的成功回應。第一晚改看次月 1 日到那一晚的每一天，不要求前一晚。
  - **不算缺的**：同一晚也新出現在前一個月頁上的，是新掛牌或轉板，另列；更正（數字改過）只列出來。
  - **主旨**：含「營收」「營業收入」是月營收；含「財務報」「財報」「季報」「年報」是季報；其他是認不得。寫了別的月份的不算這個月。看到真的主旨後只能改主旨的讀法，不改數字；改前與改後兩份判定都附上。
    - 真的主旨：月營收是 `11512-營業收入資訊`（2027-01-01 起），開頭是 3 位民國年加 2 位月份；財報是 `11502-IFRSs資產負債表`（2026-12-31 起），那兩碼是季別，不是月份。
    - 不加選項時，`11512-` 這種開頭讀不到月份，讀不到的算這個月，所以只更正 11 月（`11511-…`）的公司會被當成已申報 12 月。`--compact-month`（[#2021](https://github.com/YiCheng0608/stock-lab/issues/2021)）只對月營收的列讀這個開頭；月份不在 01～12 照樣當讀不到，「115年12月」的寫法優先。
    - `--subject-rules` 換分類的字。現在的字認不得 `IFRSs` 的財報，要在季報加這個字。
    - 2027-01-13 的比對兩個選項都要給，改後那份判定同時套用兩個。
  - **判定**，照順序看，先成立的就是結果，輸出印出是哪一條與數字：
    1. **不行**：有涵蓋的晚上，確定缺的公司合計超過 10 家，或任一晚超過 3 家。
    2. **判不了**：舊站的頁還沒收到申報期限之後；有涵蓋的少於 5 晚；新增最多的那一晚沒有涵蓋；比到的公司少於 1,500 家；加上「有列但認不得」的公司才超過第 1 條的上限；或清單有、舊站到最後都沒有的公司超過 10 家。
    3. **可以取代**：以上都沒有。
- **搬不了的 3 項**（整包的會計附註與文字段、`t57sb01`、`ajax_t56sb21` 的歷史）不再向舊站抓新的，已存的歷史留用（使用者 2026-12-22 決定 [#1 7949893241](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7949893241)）。之後的新一季沒有附註與實際上傳時間，研究只能用法定期限；有研究真的要用時，再決定要不要每天收替代資料。
- **`mopsfin` 財務比較**：`POST https://mopsfin.twse.com.tw/compare/data`，表單 `compareItem=<Revenue|EPS|…>&quarter=<true 單季|false 累計>&qnumber=<累計的季別 1～4>&ylabel=&ys=0&revenue=true&bcodeAvg=false&companyAvg=false`，`companyId` 可重複。
  - 一個請求回多家（實測 22 家）2013Q1 起的全部年度，**含之後下市的公司**；營收是千元，各格式取的科目和 `t163sb04` 同口徑。
  - 22 家（下市 6、金融 3、KY 3）Q3 與 Q4 的累計營收、EPS 共 894 個值，和研究 DB 全部相同。
  - 完整報表是 `compare/report`（`compareItem=BalanceSheet|IncomeStatement|CashflowStatement`，`ys=<西元年><季>`，HTML）；轉投資與大陸投資是 `compare/xb`（`SubsidiaryInfo`、`InvestmentInMainlandChinaInfo`）。
  - 每日更新一次，官網寫和 MOPS 有一日時間差；興櫃與公開發行公司只有第 2、4 季。
- **`siis.twse.com.tw`**（內部人月報的靜態檔）的 robots.txt 也是 `User-agent: *` → `Disallow: /`（2026-12-22 查）。比照 MOPS 舊站（使用者 2026-12-22 決定 [#1 7949893241](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7949893241)）：現有的抓取照舊（內部人持股月報每月最多 8 個請求）、找替代，新用途不加。

### 股價淨值比與發行股數

研究 DB 沒有淨值比與市值的歷史，價值、規模兩類特徵登記不了假設（[策略證據第十、二十輪](spec/evidence.md)）。[#1074](https://github.com/YiCheng0608/stock-lab/issues/1074) 評估後選定下列端點回補進研究 DB。正式 DB 從 [#1616](https://github.com/YiCheng0608/stock-lab/issues/1616) 起由 daily 每天收兩個淨值比端點（同端點、同解析，見[官方來源](#官方來源)的「估值、借券賣出、當沖」列；沒改用 OpenAPI 的理由也在那一列）；發行股數正式 DB 仍不收，要收時上櫃可讀 `tpex_mainboard_daily_close_quotes` 的 `Capitals`。[#1075](https://github.com/YiCheng0608/stock-lab/issues/1075) 已回補到研究 DB 日線的截止日（2026-11-13），跑法、耗時、覆蓋與回補時才發現的版面差異寫在 [RESEARCH_DB](ops/RESEARCH_DB.md#股價淨值比與發行股數1075)。最早可得見[各來源最早可得](#各來源最早可得)。

| 資料 | 端點 | 一次涵蓋 | 欄位 |
| --- | --- | --- | --- |
| 上市股價淨值比 | `GET https://www.twse.com.tw/rwd/zh/afterTrading/BWIBBU_d?date=YYYYMMDD&selectType=ALL&response=json`（個股日本益比、殖利率及股價淨值比，依日期查詢） | 一天的全部上市股票 | 現行：證券代號、證券名稱、收盤價、殖利率(%)、股利年度、本益比、股價淨值比、財報年/季。2017-04-12 以前只有代號、名稱、本益比、殖利率(%)、股價淨值比（官方說明：「股利年度及財報年/季資訊自民國106年4月12日起提供」） |
| 上市發行股數 | `GET https://www.twse.com.tw/rwd/zh/fund/MI_QFIIS?date=YYYYMMDD&selectType=ALLBUT0999&response=json`（外資及陸資投資持股統計） | 一天的全部上市證券 | 證券代號、證券名稱、國際證券編碼、**發行股數**（股）、外資尚可投資股數、全體外資持有股數、比率與上限、與前日異動原因、最近一次申報日期。2009-04-30 以前標題與欄名是「外資」，沒有「及陸資」與陸資上限欄，2009-05-04 起是「外資及陸資」（[外資持股](#外資持股)，#1117 以已存 raw 逐日確認） |
| 上櫃股價淨值比 | `POST https://www.tpex.org.tw/www/zh-tw/afterTrading/peQryDate`，form `date=YYYY/MM/DD&response=json`（data.gov.tw [11373](https://data.gov.tw/dataset/11373)） | 一天的全部上櫃股票 | 股票代號、公司名稱、本益比、每股股利、股利年度、殖利率(%)、股價淨值比；現行另有財報年/季（2024-05-16 的回應還沒有，改版日沒有實測） |
| 上櫃發行股數 | 日行情 `dailyQuotes` 的「發行股數」欄；OpenAPI 是 `Capitals` | 同日行情 | 不用新端點：抽樣的 2007-04-23、2008、2013、2018 的 raw 都有這一欄，回補從已存的 raw 重讀。`dailyQuotes` 另有一張「管理股票」表（全額交割股，沒有自己的日期），欄位相同、也有發行股數，這些股票的日線也來自它（2008-07-01 有 9 檔，多數之後下市），所以兩張表都讀（#1075） |

- **用途**：淨值比、本益比、殖利率存在同一列（本益比、殖利率只存、不用，要用一樣先登記假設）；發行股數每天存一列。市值由研究工具以當天收盤×當天發行股數算，不另存。每列有 `source` 與資料日期，上市、上櫃不混；`N/A`、`-`、空白存成空值，不補零。上櫃 2021-07-26 起有一列把本益比、淨值比寫成文字 `null`（6840 東研信超），也存成空值（#1075）。
- **授權與限流**：三個都是網站端點，條款照[官方來源共同限制](#官方來源共同限制)：研究 DB 回補時以有上限的批次請求，daily 每天兩個淨值比端點各 1～2 個（#1616），同 host 間隔 3.5 秒；限流未公開。OpenAPI 的同類資料集只有最新一天。
- **下市股覆蓋**：兩個淨值比端點與 `MI_QFIIS` 都依當天的掛牌名單產生，含之後下市的公司，不像 MOPS 舊彙總頁。2008-07-01、2013-07-01、2018-07-02 對照研究 DB 當天有日線的普通股：上市之後下市的 67／64／44 檔全部有淨值比與發行股數；上櫃之後下市的 70／61／50 檔，2008 年 5 檔淨值比是 `N/A`、2013 年 1 檔（1566）沒有列，發行股數全部有（[#1074 回報](https://github.com/YiCheng0608/stock-lab/issues/1074#issuecomment-7205579479)）。
- **可得時點**：用 T 日的值、T 日晚上分析、T+1 執行，不會偷看未來。
  - 上市：官方說明寫每股參考淨值「採用公開資訊觀測站公告之最近一季每股參考淨值」，資料是「計算當時公開資訊觀測站已公告申報格式化之資料……且不作回溯計算」。2013-05 中旬以前，分母是「最近一季淨值除以除權變動之採樣股數」。實測 2018Q1（期限 5/15）：「財報年/季」在 05-14 有 277 檔還是 106/4，05-16 剩 14 檔，換期跟著各公司公告。
  - 上櫃：頁註只寫「股價淨值比＝收盤價／每股淨值」，沒寫用哪一期、會不會回溯。實測的換期在期限當時或更晚。
  - 發行股數是當天的股數：`MI_QFIIS` 在股本變動申報時更新（異動原因 `2`），`dailyQuotes` 是當天的行情表。
- **限制**：
  - 上市 2004-02-11～2005-09-01 沒有淨值比；研究工具從 2005-09-02 起才用淨值比。
  - 上櫃舊年份的分母會落後：2010 年半年報（期限 8/31）在 09-01 以後才換進去，09-15 之後到 11-02 也沒有換成 Q3。
  - 財報重編不回溯：舊日子的值是當時的數字，和研究 DB 季報存「最新數值」的口徑相反。
  - 存託憑證（91 開頭）沒有淨值比。
  - 研究 DB 的季報（`fundamental_snapshots`）只有營收、EPS、ROE，沒有股本或權益，不能自己算每股淨值。XBRL 整包有 `OrdinaryShare` 與 `EquityAttributableToOwnersOfParent`，但只有 2013 年起、每季一個值，還要假設面額，只拿來抽樣核對。

### 外資持股

研究 DB 沒有外資持股比率，「外資持股的水準與變化」這類假設登記不了（[策略證據](spec/evidence.md)第十七輪起的「研究 DB 沒有的」）。[#1117](https://github.com/YiCheng0608/stock-lab/issues/1117) 評估後選定下列做法，**只回補進研究 DB**，寫進另一張表 `foreign_holdings_daily`，不加欄到 `shares_outstanding_daily`；正式 DB 先不收（[#1117 決定](https://github.com/YiCheng0608/stock-lab/issues/1117#issuecomment-7230109916)）。上櫃端點算現有官方來源（TPEx）的新端點，不算新來源。回補是 `valuation backfill` 的 `twse-foreign`、`tpex-foreign` 兩個 feed（[#1121](https://github.com/YiCheng0608/stock-lab/issues/1121)），跑法、覆蓋與限制寫在 [RESEARCH_DB](ops/RESEARCH_DB.md#外資持股1121)。最早可得見[各來源最早可得](#各來源最早可得)。

| 資料 | 端點 | 一次涵蓋 | 欄位 |
| --- | --- | --- | --- |
| 上市外資持股 | 不再請求：#1075 已存的 `MI_QFIIS` 回應（`GET https://www.twse.com.tw/rwd/zh/fund/MI_QFIIS?date=YYYYMMDD&selectType=ALLBUT0999&response=json`，[股價淨值比與發行股數](#股價淨值比與發行股數)），研究 volume 有 2004-02-11 起每個上市交易日的 raw | 一天的全部上市證券 | 發行股數、外資（及陸資）尚可投資股數、全體外資（及陸資）持有股數、尚可投資比率、持股比率、法令投資上限比率、陸資法令投資上限比率（新版才有）、與前日異動原因(註)、最近一次上市公司申報異動日期。`hints`「單位:股」 |
| 上櫃外資持股 | `POST https://www.tpex.org.tw/www/zh-tw/insti/qfii`，form `date=YYYY/MM/DD&response=json`（櫃檯買賣股票僑外資及陸資持股比例排行表，data.gov.tw [20214](https://data.gov.tw/dataset/20214)） | 一天的全部上櫃證券，依持股比率排行 | 排行、代號、名稱、發行股數(A)、僑外資及陸資尚可投資股數B=A*F-C、僑外資及陸資持有股數(C)、尚可投資比率(D=B/A)、持股比率(E=C/A)、法令投資上限比率(F)、備註（「已達上限」「禁止投資」或空白）。2007-05-10～2026-11-13 抽的 14 天欄名相同 |

- **兩版（上市）**：2004-02-11～2009-04-30 標題是「外資投資持股統計」、11 欄（「全體外資持有股數」「法令投資上限比率」…）；2009-05-04 起是「外資及陸資投資持股統計」、12 欄（「全體外資及陸資持有股數」「外資及陸資共用法令投資上限比率」，多「陸資法令投資上限比率」）。前 4 欄不變；舊版沒有陸資是因為當時陸資還不能投資，持有股數的口徑連得起來。兩版都要認，其他版面整天失敗。
- **格式與口徑**：
  - 股數是千分位字串，股。持股比率是 %，兩市都**截到小數 2 位、不四捨五入**；上市是 JSON 數字，上櫃是帶 `%` 的字串。尚可投資股數＝上限×發行股數－持有，可由其他欄算，不存尚可投資比率。
  - 上市「與前日異動原因」：空白＝集中市場交易；`2`＝股本變動、除權或股東會、固定基準日申報、更正、海外有價證券、合併、公開收購；`3`＝存託憑證預扣等；`4`＝存託憑證流通餘額更新；`5`＝海外有價證券轉換；有 `2 4`、`45` 這種組合。`2` 從 2004-02-13 起包在 MOPS `t98sb02` 的 `<a>` 連結裡，存的時候去掉 HTML。
  - 上市「最近一次申報日期」是民國日期（`92/09/16`，2011 年起 `100/05/22`），沒有申報時是數字 `0`，存 NULL。
  - 上市的持有股數含集中市場以外的異動（借券、存託憑證、可轉債轉換、增減資、除權申報、ETF 申購買回、變更國籍等，TWSE 說明頁）；上櫃 notes 寫 C 是「市場買賣之持有股數」。兩市口徑可能不完全相同，所以上市、上櫃各自一個 `source`，不混。
- **用途**：每列存發行股數（這張表的分母）、持有股數、持股比率、尚可投資股數、兩個上限、異動原因、最近申報日期與上櫃備註，加上 `source`（`twse_mi_qfiis`、`tpex_insti_qfii`）與資料日期。持有 0 股存 0；空白、`-` 存 NULL，不補零。表內的發行股數只當分母，不取代[股價淨值比與發行股數](#股價淨值比與發行股數)的股數：上櫃的 A 和 `dailyQuotes` 的發行股數在 2008-07-01、2013-07-01、2018-07-02 各有 29／530、15／617、19／725 檔不同。
- **下市股覆蓋**：兩個表都依當天的掛牌名單產生，含之後下市的公司。2008-07-01、2013-07-01、2018-07-02 對照研究 DB 當天有日線的普通股：上市 699／810／907 檔、上櫃 530／617／725 檔**全部有列**，含之後下市的上市 67／64／44 檔、上櫃 70／61／50 檔。外資持有 0 股的是回應裡的 `0`（上櫃 2008 年 52 檔），不是沒有列（[#1117 回報](https://github.com/YiCheng0608/stock-lab/issues/1117#issuecomment-7230080923)）。
- **授權與限流**：上市不送請求。上櫃是網站端點，條款照[官方來源共同限制](#官方來源共同限制)（data.gov.tw 登錄見同一節）：只在研究 DB 回補時、以有上限的批次請求，同 host 間隔 3.5 秒；限流未公開。
- **為什麼正式 DB 先不收**：沒有產品需求；上市逐檔外資持股沒有 OpenAPI（只有 `MI_QFIIS_cat`、`MI_QFIIS_sort_20` 彙總）。要進規則時再開正式 DB 的任務，上櫃那時可改用 OpenAPI `tpex_3insti_qfii`。
- **可得時點**：外資持股是收盤後的統計。研究工具只在 T 晚上 22:00 以後（或 T+1 開盤前）用 T 那一列、T+1 執行，登記假設時要寫明這一點；不能拿 T 的列在 T 盤中進場。
  - 上市：公布時刻未公開（說明頁只寫「本資訊自民國93年2月11日起提供」）。
  - 上櫃：notes「本表資料每日於18:00及22:00更新」；回補抓到的是 22:00 的定版。
  - 異動原因 `2` 的持股數在申報當天才更新，和發行股數一樣是當天的值。
- **限制**：
  - **上市 2004-02-11～07-23**：每列的「法令投資上限比率」都是 `0.00`，和同列的尚可投資比對不上（1101 在 2004-02-11 持股 16.67%、尚可 33.32%，上限實際約 50%），存 NULL；「與前日異動原因」都是官方說明裡沒有的 `1`，照存。持有股數與持股比率正常。要用上限或尚可投資比率的研究從 2004-07-26 起。
  - 上市「陸資法令投資上限比率」2009-05～12 每列都是 `0.00`，2010 年起約 1 成的列是 `0.00`，官方沒寫意義。
  - 上櫃 2007-05-10 以前沒有資料；研究 DB 的上櫃日線 2007-04-23～05-09 的 12 個交易日沒有外資持股。

### 上櫃三大法人早年（FinMind）

官方的上櫃三大法人從 2014-12-01 開始。2007-04-23（研究 DB 第一根上櫃日線）～2014-11-28 改用 FinMind 的 `TaiwanStockInstitutionalInvestorsBuySell`，**只進研究 DB 的 `finmind_institutional_daily`**，不寫 `chip_snapshots`，現有的頁面、名單與已登記的研究都讀不到（[#1755](https://github.com/YiCheng0608/stock-lab/issues/1755)，[決定 7968712030](https://github.com/YiCheng0608/stock-lab/issues/1755#issuecomment-7968712030)）。使用者同意在 #1 [7949893241](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7949893241) 第 2 點。跑法見 [RESEARCH_DB](ops/RESEARCH_DB.md#上櫃三大法人早年1755)。

- **端點**：`GET https://api.finmindtrade.com/api/v4/data?dataset=TaiwanStockInstitutionalInvestorsBuySell&data_id=<代號>&start_date=2007-04-23&end_date=2014-11-28`，匿名，一檔一個請求。一列是一天的一類法人，`buy`、`sell` 是股數。
- **口徑**：存買進減賣出的淨股數，單位和 `chip_snapshots` 相同。外資是 `Foreign_Investor`（有 `Foreign_Dealer_Self` 就加上）。這段的自營商只有合計（`Dealer`），沒有自行買賣和避險之分。
- **沒有列就是不知道**：FinMind 沒有列的日子不建列，可能是沒有買賣，也可能是 FinMind 缺資料，兩者分不出來，不能當 0。2008-02-29、2012-02-29 上櫃股票全都沒有列，2008-07-17 只有 137／519 檔有列；789 檔裡有 21 檔整段沒有列（例如上櫃 1807），它們每一天都有成交量。
- **投信、自營商未經官方核對**，只當探索用。
- **使用條件**：限個人非商業用途、標示「FinMind」、不散布 raw（[FinMind 補缺口規則](#finmind-補缺口規則)）。
- **可得日**：`available_date` 是交易日當天，收盤後才能用，同官方的上櫃三大法人。這是照現在的公布時間定的，早年當時幾點公布沒有查證。

**外資的核對**（2026-12-23，30 檔、固定亂數種子、依現存／之後下市／轉板與持股變動多寡分層）：逐日比 FinMind 外資淨買和官方外資持股的日變動，2007-05-10～2014-11-28，分母是任一邊不是 0 的天數，股本變動的日子另列。

- **原門檻 95% 沒過**：13,911／14,757 天相同，94.27%。現存 94.62%、之後下市 94.55%、轉板 93.13%。逐年是 2007～2012 年 95.1～98.5%、2013 年 92.3%、2014 年 88.0%（[提問 7968047445](https://github.com/YiCheng0608/stock-lab/issues/1755#issuecomment-7968047445)）。
- **為什麼還是收**：官方自己的外資淨買用同一套規則去比（2014-12-02～2016-12-31，230 檔），也只有 85.5% 相同，所以差異多半出在驗法。再依日子分類對照，規則先寫死，三類都沒有超過容許的差距（[決定 7968100302](https://github.com/YiCheng0608/stock-lab/issues/1755#issuecomment-7968100302)、[回報 7968134949](https://github.com/YiCheng0608/stock-lab/issues/1755#issuecomment-7968134949)）：

  | 日子 | FinMind 2012-10-02～2014-11-28 | 官方對官方 | 差距（百分點） | 容許 |
  | --- | ---: | ---: | ---: | ---: |
  | 官方持股是 0 | 10／10 | 43.0% | +57.0 | ≥ -5 |
  | 當天有借券賣出或還券 | 58.7% | 50.7% | +8.0 | ≥ -5 |
  | 其餘 | 96.5% | 96.9% | -0.3 | ≥ -2 |

- **剩下的疑點**：846 天不同裡，271 天查不出原因，69 天是 FinMind 沒有列而官方持股有變動。「官方持股是 0」那一類 FinMind 只有 10 天，證明力很弱；有借券的日子兩邊都只有五成多相同，看不出單一天的值對不對。
- **其他檢查**：同 30 檔 2014-12 的三類淨買和官方 771／771 相同；買進或賣出超過官方成交量的 0／52,899。

### 借券賣出與當沖

`chip_snapshots` 的 `borrowed_sell`、`day_trade_ratio` 從基線 schema 就有，但從沒接來源，正式 DB 與研究 DB 都是 0 列非空，`feature_evidence.py` 的 `borrowed_sell_surge`、`day_trade_ratio` 因此永遠缺值（[策略證據](spec/evidence.md)第九輪起的「研究 DB 沒有的」）。[#1085](https://github.com/YiCheng0608/stock-lab/issues/1085) 評估後選定下列端點，寫進另外兩張表（`securities_lending_daily`、`day_trade_daily`），`chip_snapshots` 的兩欄先不動（[#1085 決定](https://github.com/YiCheng0608/stock-lab/issues/1085#issuecomment-7208519530)）。研究 DB 由回補寫；正式 DB 從 [#1616](https://github.com/YiCheng0608/stock-lab/issues/1616) 起由 daily 每天寫（見[官方來源](#官方來源)的「估值、借券賣出、當沖」列）。[#1089](https://github.com/YiCheng0608/stock-lab/issues/1089) 已回補，跑法與覆蓋寫在 [RESEARCH_DB](ops/RESEARCH_DB.md#借券賣出與當沖1089)。最早可得見[各來源最早可得](#各來源最早可得)。

| 資料 | 端點 | 一次涵蓋 | 欄位 |
| --- | --- | --- | --- |
| 上市借券賣出 | `GET https://www.twse.com.tw/rwd/zh/marginTrading/TWT93U?date=YYYYMMDD&response=json`（信用額度總量管制餘額表） | 一天的全部信用交易標的（含 ETF） | 代號、名稱；融券六欄（前日餘額、賣出、買進、現券、今日餘額、次一營業日限額）；借券賣出六欄：前日餘額、**當日賣出**、當日還券、當日調整、**當日餘額**、次一營業日可限額；備註符號（X 停券、Y、V、%、Z 暫停借券賣出、! 停止買賣）。單位：股 |
| 上櫃借券賣出 | `POST https://www.tpex.org.tw/www/zh-tw/margin/sbl`，form `date=YYYY/MM/DD&response=json`（data.gov.tw [11632](https://data.gov.tw/dataset/11632)） | 一天的全部上櫃信用交易標的 | 同上市（欄名「當日調整數額」「次一營業日可借券賣出限額」）。單位：股 |
| 上市當沖 | `GET https://www.twse.com.tw/rwd/zh/dayTrading/TWTB4U?date=YYYYMMDD&selectType=All&response=json`（當日沖銷交易標的及成交量值） | `tables[0]` 全市場統計 1 列；`tables[1]` 當天的當沖標的逐檔 | 逐檔：證券代號、證券名稱、暫停現股賣出後現款買進當沖註記、**當日沖銷交易成交股數**、買進成交金額、賣出成交金額。單位：股、元 |
| 上櫃當沖 | `POST https://www.tpex.org.tw/www/zh-tw/intraday/stat`，form `date=YYYY/MM/DD&type=Daily&response=json`（少了 `type` 回 `stat`「參數輸入錯誤」） | 同上市 | 同上市；2014 年的版面沒有「暫停…註記」欄（改版日沒有實測） |

- **用途**：借券賣出存當日賣出、當日還券、當日餘額與備註；當沖存成交股數與買進、賣出金額與註記。當沖比不存成欄位，由研究工具以「當日沖銷交易成交股數 ÷ 當天的 `market_bars.volume`」算（同一市場、同一天；分母 0 或缺值時是缺值）。抽樣的 2014、2017、2020 年逐檔算，最大 0.83，沒有超過 1 的。官方只有全市場比重，分母是含盤後定價、零股、鉅額的整體成交股數，和日線口徑不同，不拿來核對逐檔比率。每列有 `source` 與資料日期，上市、上櫃不混。
- **「回應沒有這檔」存無資料**：不建列、不補 0。借券表只列信用交易標的，2008～2020 的抽樣日，沒有列的股票當天都沒有融資列；當沖表只列當天的當沖標的（官方：「遇調整為非當日沖銷交易之證券，本報表停止揭露」）。有列、值是 0，才是當天沒有借券賣出或沒有當沖。空白、`-` 存 NULL。
- **下市股覆蓋**：四個端點都依當天的名單產生，含之後下市的公司。之後下市的公司沒有列的比例比全體高，是因為當天不在信用交易或當沖標的名單上，不是回應漏掉（[#1085 回報](https://github.com/YiCheng0608/stock-lab/issues/1085#issuecomment-7208492301)）。
- **授權與限流**：四個都是網站端點，條款照[官方來源共同限制](#官方來源共同限制)：研究 DB 回補時以有上限的批次請求，daily 每天借券各 2 個、當沖各 3 個（#1616），同 host 間隔 3.5 秒；限流未公開。上市的兩個端點和其他上市請求同一個 host，不同時送。
- **為什麼不用 OpenAPI**：上市逐檔借券賣出、逐檔當沖量都沒有 OpenAPI（TWSE swagger 只有 `SBL/TWT96U` 當日可借券賣出股數、`exchangeReport/TWTB4U` 只有標的名單）；上櫃借券有 `tpex_margin_sbl`（股；`tpex_short_sell` 的 `SBLVolume` 是**張**），當沖也只有全市場的 `tpex_intraday_trading_statistics` 與名單 `tpex_securities`。所以 daily 也讀這四個網站端點。
- **daily 的重抓**（#1616）：借券在 21:30 的 daily 只拿得到 20:30 的第一次更新，22:30 的第二次（多了隔天轉上市的個股）由下一個交易日的 daily 以 T−1 重抓收進來；21:30 已成功時 23:00 那一輪不跑 collect，所以不在 23:00 重抓。當沖照官方 T+2 定版，每天抓 T 並重抓 T−1、T−2。重抓逐列比（同三大法人重抓的規則）：值不同的列原地更新（不建第二列）、改指新的 capture，每個改了的值記在該 feed、該日 run 的 `value_revision_rows`（表上新出現、消失的代號也列，記 `added`／`removed`；`value_revisions` 只數改了值的）；值相同的列不動，`raw_payload_id` 與 `collected_at` 仍是第一次看到它的 capture。
- **可得時點**：
  - 借券：`TWT93U` 附註「每日晚間執行二次更新作業，更新時間分別約為20時30分及22時30分」，第二次才納入隔天轉上市的個股。上櫃頁面沒寫。
  - 當沖：官方附註「T日、T+1日及T+2日…更新…，**最終正確數額以T+2日更新之資料為準**，而T日及T+1日提供之資料為輔助參考資料」（上市、上櫃同文）。#1089 實測 3 個交易日（2026-11-27、11-30、12-01），兩市在 T 日 20:20 之後、T+1 與 T+2 晚上各抓一次，回應逐位元組相同、逐檔逐欄 0 列修正（[AC-4 回報](https://github.com/YiCheng0608/stock-lab/issues/1089#issuecomment-7386628206)）；回補抓到的定版值和 T 日晚上看得到的相同。只量了 3 天，T 日 20:20 以前有沒有先出過不同的值沒有量。
- **限制**：
  - **上市借券 2012-03-16 以前是舊版面**：14 欄，借券賣出只有前日餘額、賣出、庫存異動（＝履約＋還券，可正可負）、今日餘額、可使用額度；2012-03-19 起是現行 15 欄。「賣出」與「當日賣出」同一個位置，舊版面沒有還券（存 NULL）。
  - **上市借券餘額 2012-03-19 換公式**：官方附註「自101年3月19日起借券賣出餘額採用新公式計算及資訊揭露」，實測餘額在這天接不起來（2317：03-16 今日餘額 50,673,137，03-19 前日餘額 50,466,000），餘額不跨這天比。
  - 借券賣出股數含鉅額交易股數（上市附註）；餘額不一定是千股的倍數。
  - **早年稀疏**：2014-01-06 到 2016 上半年的當沖標的只有試辦的上市 150 檔、上櫃 50 檔（2016-01-04 是 250／127，2016-07-01 是 853／531，擴大的日子沒有實測）；有借券賣出的檔數 2008-07-01 上市只有 15 檔、2013-07-01 上櫃 27 檔，2020-07-01 才到 489／126 檔。研究的起點等登記假設時再定。
  - 上櫃借券 2012-10-02 以前、兩市當沖 2014-01-06 以前沒有資料；後者是制度本身（現股當沖這天開放）。

### 借券費率

[借券賣出與當沖](#借券賣出與當沖)只有借券賣出的量，沒有借券的成本。[#1326](https://github.com/YiCheng0608/stock-lab/issues/1326) 評估後選定下面兩個 TWSE 端點，**只回補進研究 DB**，逐筆存；migration 兩邊同一份 schema，正式 DB 只建空表，正式 daily 不抓（[#1326 決定](https://github.com/YiCheng0608/stock-lab/issues/1326#issuecomment-7460105996)第 1～3 項）。TWSE 是現有來源，不算新來源。回補命令是 [#1328](https://github.com/YiCheng0608/stock-lab/issues/1328) 的 `securities-lending trades-backfill`，寫 `securities_lending_trades`（一筆成交一列）與 `securities_lending_fee_changes`（一次異動一列），跑法、冪等、可得時點與查詢見 [RESEARCH_DB](ops/RESEARCH_DB.md#借券成交明細與費率1328)（研究候選清單 [#1314](https://github.com/YiCheng0608/stock-lab/issues/1314) 第 11 項）。

| 資料 | 端點 | 一次涵蓋 | 欄位 |
| --- | --- | --- | --- |
| 借券成交明細 | `GET https://www.twse.com.tw/rwd/zh/lending/t13sa710?startDate=YYYYMMDD&endDate=YYYYMMDD&tradeType=&stockNo=&response=json`（網站「借券 > 資訊揭露 > 歷史借券成交明細查詢」；`tradeType` 空白＝全部，`F` 定價、`C` 競價、`N` 議借） | 一個日期區間的全部成交；實測一次一整個月，沒有看到筆數上限 | 成交日期、證券代號名稱、交易方式（定價／競價／議借）、成交數量（交易單位）、成交費率（%）、成交日收盤價、約定還券日期、約定借券天數、費率異動（`**`＝成交後有異動） |
| 議借費率異動 | `GET https://www.twse.com.tw/rwd/zh/lending/TWTBCU?startDate=YYYYMMDD&endDate=YYYYMMDD&stockNo=&response=json&paging=-1`（議借費率異動申報明細；頁面在伺服器端分頁，不帶 `paging=-1` 只回前 10 列，`total` 是全部的列數） | 一個成交日期區間的全部異動（篩的是成交日，異動日可以在區間之後） | 成交日期、異動日期、標的代號名稱、異動後費率、異動前費率 |

- **抽樣**（[#1326 回報](https://github.com/YiCheng0608/stock-lab/issues/1326#issuecomment-7460007447)）：2010-01 1,557 筆（議借 959、競價 598，144 KB）、2016-01 8,093 筆（議借 5,338、競價 2,755，747 KB）、2023-01 4,861 筆（競價 777、議借 4,084，其中 349 筆標 `**`；定價 0）、2026-12-04 一天 538 筆。最早的幾筆（2004 年）還券日空白、天數 0。`TWTBCU` 2023-01 有 1,640 列（118 KB；#1326 記的 10 列是不帶 `paging=-1` 的第一頁，[#1328 回報](https://github.com/YiCheng0608/stock-lab/issues/1328#issuecomment-7461214948)），有完全相同的兩列；2014-06 0 列。
- **含下市股與上櫃股**：抽的三個月，有成交的代號全部對得到研究 DB 的 `instruments`；之後下市的 2010-01 31 檔、2016-01 43 檔、2023-01 5 檔，另有上櫃股、轉板股與 ETF。
- **費率是查詢當下的值**：議借成交之後可以申報改費率，`t13sa710` 顯示改過後的費率並標 `**`。研究要用 `TWTBCU` 還原：T 日看得到的費率只取「異動日 < T」的異動，否則有前視。`TWTBCU` 實際從成交日 2016-09-30 起才有列（2014-06～2016-08 回 0 列），`t13sa710` 的 `**` 也從 2016-09-30 起，所以標 `**` 的列都有異動（[#1328 實跑](ops/RESEARCH_DB.md#借券成交明細與費率1328)）。
- **可得時點**：頁面沒寫公布時間（`mis` 另有盤中即時的成交頁）。研究用保守的 D 日成交 D+1 起才知道。
- **授權與限流**：網站端點，條款照[官方來源共同限制](#官方來源共同限制)：只在研究 DB 回補時、以有上限的批次請求，同 host 間隔 3.5 秒、避開 daily 時段；限流未公開。2023-01 實測時依交易方式分兩次送；回應有筆數上限的跡象（例如兩個月份列數相同、剛好是整數）時改依交易方式分送。
- **全歷史的量**（[#1328 實跑](ops/RESEARCH_DB.md#借券成交明細與費率1328)）：`t13sa710` 2004-11～2026-11 265 個月、274 個請求（3 個月分送），1,616,390 列、raw 149.8 MB；`TWTBCU` 2014-06～2026-11 150 個請求，472,773 列、raw 33.9 MB。
- **限制**：
  - **只有證交所借券系統**（定價、競價、議借）的成交，不含券商、證金的借券。研究 DB 同月有借券賣出的股票比它多（2023-01 上市 824＋之後下市 4 檔有借券賣出，`t13sa710` 有成交的上市股 478＋3 檔）。
  - 成交數量的單位是「交易單位」，存原值，不換成股。

### 季報的實際上傳時間

`fundamental_snapshots.announcement_date` 在回補的季度是法定申報期限，不是各公司實際申報的日子（[季度財報回補](#季度財報回補)）；重大訊息的「董事會通過」公告只有現存公司（`t05st02` 只列今天的公司），而且常比申報早好幾天。[#1096](https://github.com/YiCheng0608/stock-lab/issues/1096) 評估後選定 TWSE 電子書的上傳時間，**只回補進研究 DB**，寫進另一張表 `financial_report_filings`，`announcement_date` 的口徑不動；正式 DB 先不收（[#1096 決定](https://github.com/YiCheng0608/stock-lab/issues/1096#issuecomment-7212859011)）。它算現有官方來源（TWSE）的新端點，比照 [#1 7205627029](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7205627029)。研究 DB 由 [#1100](https://github.com/YiCheng0608/stock-lab/issues/1100) 回補（結果見下面的「回補結果」），跑法寫在 [RESEARCH_DB](ops/RESEARCH_DB.md#季報的實際上傳時間1100)。最早可得見[各來源最早可得](#各來源最早可得)。

| 資料 | 端點 | 一次涵蓋 | 欄位 |
| --- | --- | --- | --- |
| 季報的上傳時間 | `POST https://doc.twse.com.tw/server-java/t57sb01`，form `step=1&colorchg=1&co_id=<代號>&year=<民國年>&mtype=A&check2858=Y`（電子資料查詢作業；MOPS「財務報告書」`t57sb01_q1` 與 `t163sb01` 的「電子書查詢」連到這裡；Big5 HTML） | 一家公司、一年的全部季報 | 頁首「公司名稱」；每個檔一列：證券代號、資料年度（`113 年 第二季`）、資料類型、結案類型、性質、資料細節說明（`IFRSs合併財報`、`IFRSs個體財報`、`IFRSs英文版-…`）、備註、電子檔案名（`202402_2330_AI1.pdf`）、檔案大小、**上傳日期**（民國年/月/日 時:分:秒，台北時間）、財務報告更(補)正 |

- **用途**：一個檔一列（合併、個體、英文版、更(補)正後重傳各一列），存上傳時間、檔名、檔案大小、報表種類（檔名代碼與說明）與更(補)正欄。研究工具要的「實際申報日」是**該季中文 `IFRSs合併財報`、`IFRSs個別財報`、`IFRSs個體財報` 中最早的上傳時間**，規則寫在 `worker.report_filings.filing_date`；研究工具改不改讀它，等登記用到它的假設時再定。
  - 英文版、重編版（`(重編)`、`(第二次重編)`）與附屬報表（`關係企業合併報表`、`外國企業實際營運地之個體財報`，以及 #1175 加的 `英文版-關係企業合併報表`、`母子公司合併報表重編`、`國際金融業務分行財報`，[#1175 決定](https://github.com/YiCheng0608/stock-lab/issues/1175#issuecomment-7362964586)）照寫進表，但不算實際申報日：它代表「這一季的財報數字第一次公開」，附屬報表比財報早上傳時取最早會提前，研究工具會用到當時還沒公開的數字（[#1100 決定](https://github.com/YiCheng0608/stock-lab/issues/1100#issuecomment-7214693152)）。`個別財報` 是沒有子公司的公司的主報表，要算；只有重編版的季留空（[決定](https://github.com/YiCheng0608/stock-lab/issues/1100#issuecomment-7214724744)）。
  - `correction` 存頁上的「財務報告更(補)正」：`無`，或「詳細資料」連到 `t56sb31_q1` 的網址。附屬報表的這一格空白時留空（`''`；#1100 的頁裡只有 5876 上海商銀 113Q4、114Q4 的 `國際金融業務分行財報` 兩列），主報表空白仍整頁不寫。每列有 `source` 與資料日期；查不到的季留空，不用法定期限補、不混來源。
- **`check2858=Y` 一律帶**：金控（2888 新光金）不帶時回子公司選單、沒有表；帶了就是母公司自己的表，一般公司帶不帶都一樣。
- **轉板公司**：研究 DB 的新標的從 2013 年起每季都有季報，轉板前的季和舊標的（`transferred`）重疊。兩個標的都有這一季季報、頁首名稱都對得上時，同一批列寫給兩個標的：同一家公司、同一份上傳，申報日一樣（[#1175 決定](https://github.com/YiCheng0608/stock-lab/issues/1175#issuecomment-7362964141)）。所以這些季在兩個 `instrument_id` 下各有一份同樣的列，以代號或公司彙總的讀者要自己去重（例如以 `file_name` 去重）。名稱對不上的那個標的不寫，它的季也不轉給另一個；只有一個標的有這一季時只寫給它；兩個都沒有時不猜，記 `unassigned`。
- **下市股覆蓋**：不像 MOPS 舊彙總頁只列現存公司，下市、合併消滅、轉板的公司都查得到（2475 華映、3682 亞太電、2448 晶電、2888 新光金都有表）。2013Q3、2018Q2、2024Q2 各抽研究 DB 當季有季報的 active 60、下市 40（2024Q2 只有 19）、轉板 10（2024Q2 只有 4）家，共 303 家年，**全部查得到**（[#1096 回報](https://github.com/YiCheng0608/stock-lab/issues/1096#issuecomment-7211851841)、[提問](https://github.com/YiCheng0608/stock-lab/issues/1096#issuecomment-7212826604)）。
- **可得時點**：用「上傳日當天結束後可得」，對應 T 日晚上分析、T+1 執行，不會偷看未來。
  - 抽樣的 302 家年有 28% 在 13:30 以前上傳、72% 在收盤後；時間照存，研究工具先只用日期。
  - 和上市 `BWIBBU_d` 的「財報年/季」換季日比（2024Q2 上市 42 家）：同一天 26 家，換季晚 1 天 7 家（都是收盤後上傳），換季早 1～3 天 7 家，晚 5 天 2 家。換季早的表示格式化資料可以比電子書早上傳，所以用電子書的上傳日偏保守。
  - 重大訊息的「董事會通過」發言日通常比上傳早，同一天到 19 天都有。
- **回補結果**（研究 DB，2026-11-30；頁在 2026-11-27～11-30 抓）：
  - 26,443 個請求（第一次 26,386，重問失敗的 57），失敗都是 HTTP 502 與沒有回應（55＋2），重問後全部抓到；沒有「查詢過量」、403／429。
  - `financial_report_filings` 151,111 列、2,148 個標的；表裡有實際申報日的（標的, 季）97,981 個（含 `fundamental_snapshots` 沒有的季）。
  - 頁首名稱對不上的 10 個代號都是下市公司改名或用簡稱（例如中壽／凱基人壽、萬泰銀／凱基銀行），人工核過、放行寫入（[#1100 回報](https://github.com/YiCheng0608/stock-lab/issues/1100#issuecomment-7269932764)）；沒有代號重用。
  - 全量對照（0 個請求）：上市 `BWIBBU_d` 的換季日（2017Q1 起 37,792 季）和實際申報日同一天 62.0%、±1 天 82.8%、換季晚 1 天 14.2%；實際申報日比「董事會通過」重大訊息（33,018 季）晚 0～7 天 83.9%、早的 0.2%；「董事會召開日期」預告多在申報前一週以上（49.8%）。
- **補寫結果**（[#1175](https://github.com/YiCheng0608/stock-lab/issues/1175)，研究 DB，2026-12-03；0 個請求的 `filings write` 加補抓 21 個請求，[AC-2 回報](https://github.com/YiCheng0608/stock-lab/issues/1175#issuecomment-7373488791)）：
  - 新增 2,246 列：轉板公司轉板前的季 2,040 列（1,020 個檔名在兩個標的下各一列）、原本整頁不寫的 10 頁 100 列、補抓的 20 個代號 × 年 106 列。`financial_report_filings` 共 153,357 列、2,185 個標的。
  - 以 `fundamental_snapshots` 的季為準（`filings coverage` 的口徑，和上面「回補結果」的 97,981 不同）：99,333 季裡有實際申報日的 99,272 季，補寫前 97,712。依年 × 狀態：active 99.8%（2013）～100%，下市 99.5%～100%，轉板 99.0%（2013）～100%（補寫前 0%）。
  - 頁首名稱多了 2867：研究 DB 的「三商壽」日線到 2026-08-19；2026-12-03 抓的 114、115 年頁的頁首是「玉山人壽」（11-28 抓的 112、113 年頁是「三商壽」），代號相同、檔名 `_2867_` 各季接續，人工核過、放行寫入。36 個轉板代號人工核過，沒有代號重用：舊標的最後一個交易日隔天就接上新標的，頁首名稱一致或只差 `F-`、`-KY`、`控股` 這類字。
- **授權與限流**：證交所的主機，免費、不用帳戶，沒有 data.gov.tw 的開放授權登錄；條款照[官方來源共同限制](#官方來源共同限制)的 TWSE 使用條款，只在研究 DB 回補時、以有上限的批次請求。
  - **同 host 間隔 ≥ 6 秒**，比其他 TWSE 網站端點的 3.5 秒嚴：大約每分鐘 12～13 個請求以後就回「查詢過量，請稍後再查詢!」（HTTP 200、不到 3 KB 的頁面），2026-11-27 平均 5 秒間隔的 303 個裡有 41 個被擋，6 秒重送 0 個被擋。這種頁面不是「查無資料」，不能寫成空的季，也不存成頁；何時停跑見 [RESEARCH_DB](ops/RESEARCH_DB.md#季報的實際上傳時間1100)，不加長間隔續跑。
  - 時段：避開台北 21:30～23:30 與偶數整點前後 10 分鐘；它是 MOPS 連過去的頁，也避開 MOPS 的 08:00～09:00 與 20:30～23:30。
- **限制**：
  - **2012 年以前是舊版面**：資料細節說明是「母公司財報」「母子公司合併報表」，檔名代碼 `A01`／`A02`，多是 `.doc`；2330 民國 90 年（2001）、95 年仍有表。研究 DB 的季報從 2013Q1（IFRS）起，回補只收 2013 年起。2013 年以後的頁也有少數舊種類的列（1752 南光 102Q4 只有 `母公司財報`、3545 敦泰 107Q1～Q3 另有 `英文版-母子公司合併報表`、6441 廣錠 102Q2 只有 `舊會計年制--母公司財報`）：舊種類的列一律不寫、計數，該季因此沒有中文 IFRSs 列時，那一季記 `old_layout`、整季不寫；資料細節說明不在已知種類裡的，整頁不寫。
  - **還沒寫的季**（#1175 補寫後）：
    - 「查無所需資料」12 頁、只剩舊種類報表的季 57 個（#1100 的 56 個加 6441 廣錠 102Q2），來源本身沒有中文 IFRSs 列。
    - 轉板代號兩個標的都沒有季報的季 2 個（`unassigned`：5284 jpp-KY 2014Q1、6446 藥華藥 2015Q3），不猜歸屬。
  - **1472 三洋實業 2022Q1～Q3 的申報日偏晚**：頁上的 `IFRSs合併財報` 是 2023-02-15 重傳的時間（隔天另傳 `母子公司合併報表重編`），原本的上傳不在頁上，所以實際申報日是 2023-02-15，比真正第一次公開晚，不會用到當時還沒公開的數字。
  - 上傳時間是電子書 PDF 的上傳，不一定是格式化資料的申報時間；少數公司晚 1～3 天（見上面的換季對照）。
  - 頁上只有「該公司最近一次」的更(補)正資訊；歷次更(補)正要查 MOPS「財務報告更(補)正查詢作業」`t56sb31_q1`，沒有實測。
  - 代號被後來的公司重用時，`co_id` 會查到現在那家；要以頁首的「公司名稱」核對標的名稱，對不上的不寫、列出。頁首是該公司最後的簡稱，不一定是 DB 存的那個：去掉 `F-`、`-KY`、`-創`、`*` 與空白後相同，或一方是另一方的開頭（瑞傳／瑞傳科技、F-聯德／聯德控股-KY），就算對上；任一方去完後短於 2 個字不算。改名的（南璋／福格創新）要人工核過、列進 `--accept-names` 才寫（[#1100 決定](https://github.com/YiCheng0608/stock-lab/issues/1100#issuecomment-7214693152)）。
- **月營收沒有對應的來源**：MOPS 單一公司月營收（`t05st10_ifrs`）、彙總表（`t21sc03`、`t21sc04_ifrs`）都沒有申報日；「最新財務／營收報表」`t51sb10`（`POST https://mops.twse.com.tw/mops/api/home_page/t51sb10`，JSON `{count, marketKind}`）有每筆的時分，但只有今天、沒有日期參數，不能回補。月營收的可得日維持法定期限次月 10 日（[月營收](#月營收)）；要上線收實際時間時，再評估每天收 `t51sb10`，季報也適用。

### 注意股票與處置股票

#1090 之前研究 DB 沒有注意股票與處置股票的歷史，融資融券名單的 `O`、`!` 註記也分不出成因（[融資標的清單](#融資標的清單)）。[#1086](https://github.com/YiCheng0608/stock-lab/issues/1086) 評估後選定下列四個端點，**只回補進研究 DB**；正式 DB 先不收。之後要每天抓時，上櫃讀 OpenAPI `tpex_trading_warning_information`、`tpex_disposal_information`（2026-11-27 實測 18:15 已有當天的列），上市處置讀 OpenAPI `announcement/punish`；上市注意股改讀網站 `rwd/zh/announcement/notice`，因為 2026-11-27 實測 OpenAPI `announcement/notice` 從 10:46 到 19:15 都只有一列佔位列，網站同時已有當天的 12 列。這三個 OpenAPI 都只有最新的資料、沒有日期參數。研究 DB 由 [#1090](https://github.com/YiCheng0608/stock-lab/issues/1090) 回補（結果見下面的「回補結果」），跑法寫在 [RESEARCH_DB](ops/RESEARCH_DB.md#注意股票與處置股票1090)。最早可得見[各來源最早可得](#各來源最早可得)。

| 資料 | 端點 | 一次涵蓋 | 欄位 |
| --- | --- | --- | --- |
| 上市注意股票 | `GET https://www.twse.com.tw/rwd/zh/announcement/notice?querytype=1&stockNo=&selectType=&startDate=YYYYMMDD&endDate=YYYYMMDD&sortKind=STKNO&response=json`（公布注意有價證券資訊） | 一段期間（依注意的日期）的全部上市有價證券 | 編號、證券代號、證券名稱、累計次數、注意交易資訊（內文帶「﹝第X款﹞」）、日期（民國 `109.11.16`）、收盤價、本益比 |
| 上市處置股票 | `GET https://www.twse.com.tw/rwd/zh/announcement/punish?startDate=YYYYMMDD&endDate=YYYYMMDD&response=json`（公布處置有價證券資訊） | 處置期間和查詢期間重疊的全部上市有價證券 | 編號、公布日期、證券代號、證券名稱、累計、處置條件、處置起迄時間（`109/11/11～109/11/24`）、處置措施（第一次處置、第二次處置、人工管制撮合、督導會報決議；舊制如「收足五成款券」）、處置內容（原因、期間、撮合間隔、預收款券、信用交易的全文）、備註 |
| 上櫃注意股票 | `POST https://www.tpex.org.tw/www/zh-tw/bulletin/attention`，form `startDate=YYYY/MM/DD&endDate=YYYY/MM/DD&response=json`（data.gov.tw [11395](https://data.gov.tw/dataset/11395)） | 一段期間（依公告日期）的全部上櫃有價證券 | 編號、證券代號、證券名稱、累計、注意交易資訊（內文帶「(第X款)」）、公告日期、收盤價、本益比、link |
| 上櫃處置股票 | `POST https://www.tpex.org.tw/www/zh-tw/bulletin/disposal`，form 同上（data.gov.tw [11396](https://data.gov.tw/dataset/11396)） | 處置期間和查詢期間重疊的全部上櫃有價證券 | 編號、公布日期、證券代號、證券名稱、累計、處置起訖時間（`109/11/27~109/12/10`）、處置原因、處置措施（第一次處置、再次處置、監視業務督導會報）、處置內容（全文）、收盤價、本益比、連結 |

- **用途**：注意一則一列、處置一段期間一列；每列有 `source`、公告日（處置另有起訖日）、資料日期與 raw 參照。回應的每一列都存，權證、ETF 也存；對不上研究 DB 標的的 `instrument_id` 留空、`symbol` 照存，研究工具自己篩普通股（[#1086 決定](https://github.com/YiCheng0608/stock-lab/issues/1086#issuecomment-7208544050) D3）。款次、撮合間隔、預收款券從內文讀，讀不到留空、不補零；上市、上櫃不混。「注意累計次數可能達處置標準」的預告（TWSE `announcement/notetrans`、TPEx `tpex_trading_warning_note`）不收（D4）。
- **授權與限流**：四個都是網站端點，條款照[官方來源共同限制](#官方來源共同限制)：只在研究 DB 回補時、以有上限的批次請求，同 host 間隔 3.5 秒；限流未公開。上櫃兩個資料集登錄在 data.gov.tw（11395 `A45020000D-000103`、11396 `A45020000D-000104`，政府資料開放授權條款第1版、免費；11395 的下載網址就是 `bulletin/attention?response=data`，11396 是舊版 `web/bulletin/disposal_information/disposal_information_result.php?l=zh-tw&o=data`；2026-11-27 以 `https://data.gov.tw/api/v2/rest/dataset/<id>` 查）。
- **查詢期間**：一年一個請求也回得完（2020 年上市注意 4,262 列、941 KB），沒有看到筆數上限；回補用一個月一個請求，全歷史約 1,199 個請求。兩個處置端點篩的是**處置期間和查詢期間重疊**，不是公布日：月查詢會漏掉月底公布、下個月才生效的處置（2020-11 的月查詢漏了 11/30 公布、12/01 起的 2 則）；下個月的查詢會收到，所以全歷史逐月查、去重後不缺，只有最後一個月要多查到下個月。相鄰月份也會重複，要以「交易所＋代號＋公布日＋處置起日」去重。
- **「累計」**：上市兩個端點的「累計次數」「累計」是**查詢期間內的次數**，隨查詢期間變（同一列月查詢是 1、年查詢是 6），不存成事實；第幾次處置看「處置措施」。上櫃的「累計」和查詢期間無關（2020-11 的月查詢與年查詢逐列相同）。
- **空日**：上櫃兩個端點的舊版回應有佔位列：代號空白，注意交易資訊是「本日無公布注意交易資訊」或「本日無公佈注意資訊」，處置內容是「本日無處置資料」。佔位列不寫成資料列，可當該日已核實沒有的證據；上市沒有佔位列，沒有列就是沒有。
- **下市股覆蓋**：四個端點依當時的掛牌名單產生，含之後下市與轉板的公司。2008、2014、2020 三年的普通股代號對照研究 DB 的標的，對不上的 0 檔；名稱是當時的名稱（上市也是，和舊 `MI_INDEX` 印今天的名稱相反），可以拿來稽核代號重用（[#1086 回報](https://github.com/YiCheng0608/stock-lab/issues/1086#issuecomment-7208497574)）。回補後拿 2008、2016、2025 三年的列對照，四位數普通股代號只有 9157 陽光能源-DR 對不上（TDR，研究 DB 沒有這個標的）；對上的含之後下市與轉板的標的，例如 2008 年上市注意 220 檔裡有 25 檔下市、2 檔轉板。
- **可得時點**：注意是 D 日盤後公布，日期就是統計的那個交易日；處置是 D 日公布、下一個交易日起生效（三年抽樣 1,134 則，起日都在公布日之後，遇休市順延）。回補後核對 2024 年的 513 則（上市 175、上櫃 338），起日是公布日下一個交易日的有 510 則。例外 3 則都是上櫃，而且起日都落在颱風停市日：8089、99061（2024-07-23 公布，起日 07-24）與 8044（2024-10-30 公布，起日 10-31），表上沒有順延。用起日判斷處置期間時，要把停市日當成沒有交易。用 D 日的值、D 日晚上分析、D+1 起用，不會偷看未來。
- **回補結果**（研究 DB，2026-11-30 台北 10:05～10:51，到 2026-10）：
  - 1,195 個請求（上市注意、上市處置各 310，上櫃注意 297，上櫃處置 278），0 個失敗、沒有重試。
  - 寫入的列：

    | 表 | 上市 | 上櫃 |
    | --- | --- | --- |
    | `trading_attentions` | 55,413 | 50,688 |
    | `trading_disposals` | 3,631 | 4,462 |

  - `instrument_id` 留空的列（上市／上櫃）：注意 6,284／4,694，處置 778／1,008。
    - 多數不是四位數普通股代號：上市 `00` 開頭的 ETF、ETN，以及五、六位數的權證、可轉債。
    - 四位數代號留空的有兩類：研究 DB 日線開始前就下市的公司（上市 2004-02-11 前、上櫃 2007-04-23 前，例如上櫃 5534、上市 1221），以及 TDR（9157、9188、9106 等）。
  - 上櫃已核實沒有公告的日子：注意 119 天，處置 3,077 天。佔位列和資料列同一天出現的 3 天，記在 `placeholder_with_rows`：注意 2004-06-07、2005-04-06，處置 2010-08-25。
  - 各年列數與讀回 SQL 見 [#1090 回報](https://github.com/YiCheng0608/stock-lab/issues/1090)。
- **限制**：
  - 處置內容寫「開休市日變動則調整處置迄日」：歷史查詢看到的是最後的版本，迄日事後調整過時，和公布當天的迄日可能不同。
  - 舊版面的內文較少（評估只看了 2008 年，回補後的實際範圍比評估大）：
    - 上櫃注意 2011-02-22 以前的內文都沒有款次，從 2011-02-23 起每列都有。
    - 上市處置 2011-02-23 以前的處置內容都空白，只有處置措施，讀不到撮合間隔與預收；從 2011-03-01 起每列都有。
    - 上櫃處置 2011-02-15 以前的處置措施欄都空白，從 2011-02-23 起才有（之後只有 2017 年 1 列空白）。
  - 撮合間隔讀不到的：有內文的處置裡，上櫃 50 列、上市 8 列。
    - 內文寫到撮合的有上櫃 28 列、上市 4 列，多半同時寫了兩種間隔（例如 5 分鐘與 20 分鐘），照規則留空。
    - 其餘（上櫃 22 列、上市 4 列）的內文沒有寫分盤撮合。
  - **預收讀錯的 24 列已修正**（上櫃，[#1167](https://github.com/YiCheng0608/stock-lab/issues/1167)，[#1090 提問](https://github.com/YiCheng0608/stock-lab/issues/1090#issuecomment-7267439076)）：研究 DB 在 2026-12-01 以 `trading-notices backfill --reapply --end-month 2026-10` 重讀已存的 raw（0 個請求），`changed` 24，全是上櫃處置的 `updated`，其他三個 feed 0：
    - 19 列寫「應預先收足買進之價金或賣出之證券」（2009～2012），舊 parser 存成 False，現在讀成 True。
    - 5 列是只取消原本處置的公告，舊 parser 存成 True（其中 2 列還存了撮合間隔），現在預收與撮合間隔都留 NULL：取消之後適用什麼，內文沒寫。取消舊的、同時改列新處置的公告（例如 8068 2012-05-03），預收照新處置讀；撮合間隔在取消句與新處置句都寫了時是兩個值，照規則留 NULL（例如 4907／5301 2013-04-02 的 60 與 30 分鐘）。
  - 融資融券名單的註記替代不了處置：2020 年普通股處置期間有 `O` 的，上市只有 74／187 則、上櫃 83／338 則，`O` 的股日有 97% 不在處置期間。重大訊息 `events` 只有公司自己發的回應，2020 年只涵蓋 22% 的注意股日，標題沒有款次，也沒有處置期間。

### 內部人持股、設質與轉讓申報

研究 DB 沒有董事、監察人、經理人與持股 10% 以上大股東的持股、設質與轉讓申報，「內部人賣股」「董監持股設質比率高」這類假設登記不了（[策略證據](spec/evidence.md)第九輪起的「研究 DB 沒有的」）。[#1129](https://github.com/YiCheng0608/stock-lab/issues/1129) 評估後選定下列三個端點，**只回補進研究 DB**，寫進三張表：`insider_holdings_monthly`（IRB110）、`insider_pledges_monthly`（IRB130）、`insider_transfer_declarations`（`t56sb21`）。正式 DB 先不收，migration 兩邊同一份 schema、正式 DB 只建空表（[#1129 決定](https://github.com/YiCheng0608/stock-lab/issues/1129#issuecomment-7233121423)）。三個端點算現有官方來源（TWSE 經營的公開資訊觀測站）的新端點，不算新來源（[#1 決定 7233116987](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7233116987)）。#1133 已回補到研究 DB，跑法、實測與覆蓋寫在 [RESEARCH_DB](ops/RESEARCH_DB.md#內部人持股設質與轉讓申報1133)。最早可得見[各來源最早可得](#各來源最早可得)。

| 資料 | 端點 | 一次涵蓋 | 欄位 |
| --- | --- | --- | --- |
| 持股與增減（月） | `GET https://siis.twse.com.tw/publish/<sii\|otc>/<民國年>IRB110_<MM>.HTM`（「董事、監察人、經理人及百分之十以上大股東股權異動彙總表」；民國年不補零，例 `97IRB110_07.HTM`） | 一個市場、一個月的全部公司 | 公司名稱（代號接截斷的全名，例 `1101臺灣水泥股份有限`）、實際發行股票總額；董監本月增加股數、減少股數、實際持有股數、佔股份總額 %；經理人實際持有股數；百分之十以上大股東實際持有股數。單位：股 |
| 設質（月） | `GET https://siis.twse.com.tw/publish/<sii\|otc>/<民國年>IRB130_<MM>.HTM`（「…質權設定彙總表」） | 同上 | 董監實際持有股數、本月設定股數、解除股數、累計設定股數、佔持股比例 %；經理人實際持有、大股東實際持有、經理人及大股東已設定股數、佔持股比例 %。單位：股 |
| 轉讓事前申報（逐筆） | `POST https://mopsov.twse.com.tw/mops/web/ajax_t56sb21`，form `step=1&TYPEK=<sii\|otc>&year=<民國年>&smonth=MM&emonth=MM&sstep=1&firstin=true`（「內部人持股轉讓事前申報彙總表—持股轉讓日報表」`t56sb21_q3`；表單頁的 `ajax_t56sb21_q3` 只是轉送這組 form） | 一個市場、同一年內的月份區間，表尾有「總計：N筆」。整年一次在上市的大年份回「資料筆數過多，請縮小查詢範圍」、沒有表尾的半截表或逾時（#1133 [回報 7273538199](https://github.com/YiCheng0608/stock-lab/issues/1133#issuecomment-7273538199)），所以回補一次問一個月（[#1176](https://github.com/YiCheng0608/stock-lab/issues/1176)） | 異動情形、申報日期、公司代號、名稱、申報人身分（原文，例「法人董事代表人配偶」「董事本人 及由受託人持有者」）、姓名、預定轉讓方式（可多種並列，股數欄以空白分開）、每日盤中最大得轉讓股數、受讓人、目前持有／預定轉讓／預定轉讓後股數（各分自有與保留運用決定權信託）、有效轉讓期間、是否申報持股未完成轉讓。單位：股 |

- **`siis` 是新 host**：MOPS 查詢頁 `POST https://mopsov.twse.com.tw/mops/web/ajax_IRB110`（`ajax_IRB130` 同）只回一段 `window.open`，轉到上表的靜態檔；內容就是 MOPS 同一份報表。回補直接請求靜態檔。MOPS 查詢頁對 `year=97` 這種兩位數年回「參數不可空白」，靜態檔沒有這個問題。
- **編碼**：靜態檔多數是 Big5（`charset=x-x-big5`），**2013-07 上櫃兩份是 UTF-16LE 帶 BOM**（meta 仍寫 big5），要看 BOM 判斷；Big5 檔的名稱欄有少數罕用字解不出來，代號不受影響。`ajax_t56sb21` 回 UTF-8。
- **壞版面**：#1133 回補的 1,116 份月報有 77 份是官方檔本身的毛病：名稱截斷剩半個 Big5 字、把 `</TD>` 的 `<` 寫成 `?`（`?/TD>`，61 份）；Word 匯出的版面、「資 料 年 月」被 `<span>` 切開（7 份）；表頭整段是數字字元參照（6 份）；表格屬性帶引號、有 `<tbody>`（4 份）。讀法見 [RESEARCH_DB](ops/RESEARCH_DB.md#內部人持股設質與轉讓申報1133)（[#1176](https://github.com/YiCheng0608/stock-lab/issues/1176)）。
- **用途**：
  - 月報一份一張表，每列一份 raw，記 `source`（`siis_irb110`、`siis_irb130`）、資料年月與 `data_as_of`（表頭「資料日期」，民國轉西元）。兩份報表同月的公司集合相同，董監持有股數在兩張表各存一次（抽樣都相同）。0 是回應裡的 0，照存；空白存 NULL。
  - 月報只有「董監合計、經理人、大股東」三組，身分就是欄，沒有逐人、也分不出配偶與法人代表人。轉讓申報是逐人的：身分原文照存，另拆內部人類別、關係（本人、配偶、未成年子女、法人代表人、利用他人名義）與「及由受託人持有者」三欄，拆不出來的留 NULL、不猜；不建「內部人」實體表（只有姓名，同名與法人改名分不清）。**姓名只存研究 DB**，不進 Git、不上畫面、不寫進 Issue、PR 與 `pr-assets`；要舉例時寫代號與身分。
  - 代號兩市一起對（轉板當月的公司列在新市場）；研究 DB 當月（或申報日）沒有日線的代號只計 `unmatched`。名稱以數字開頭的公司，月報代號格會讀成 6 位數（6741 讀成 `674191`），符合四個條件才改用前 4 位、計入 `code_split_rows`，條件見 [RESEARCH_DB](ops/RESEARCH_DB.md#內部人持股設質與轉讓申報1133)（[#1191](https://github.com/YiCheng0608/stock-lab/issues/1191)）。轉讓申報沒有天然主鍵，以「raw＋列序」為鍵，重抓同一個月整月替換；變更申報（異動情形「本單為變更 107/06/28之申報」）是另一列，舊列還在。
- **下市股覆蓋**：兩種都依當時的名單產生，不是倖存者名單。
  - 月報每份印「資料日期」，是當時產生的日子，舊檔仍印當年的日期，不是今天重產。2008-07、2013-07、2018-07 對照研究 DB 當月有日線的普通股，上市 710／812／918 檔、上櫃 541／642／759 檔，沒有列的只有 0／1／1 與 4／1／0 檔，**全部是當月下市或轉板**（月報在次月 20 日前後產生，那時已不在該市場的名單）；之後下市的上市 68／64／47 檔、上櫃 73／65／52 檔幾乎都有列。上市 TDR 不在表裡（[#1129 回報](https://github.com/YiCheng0608/stock-lab/issues/1129#issuecomment-7233000370)）。
  - 轉讓申報：抽樣月的申報公司都有之後下市的（2008-07 上市 82 家裡 10 家、2018 上市全年 282 家裡 19 家），轉板公司列在申報當時的市場。事件表沒有「應該有列」的母體，只能看下市股有沒有出現，不能算缺漏比例。
- **可得時點**：
  - 月報：[證券交易法第 25 條](https://law.moj.gov.tw/LawClass/LawAll.aspx?pcode=G0400001)第 2 項，內部人每月 5 日前向公司申報上月的持股變動，公司每月 15 日前彙總申報。表頭「資料日期」是產生日，2026-11-28 實測 15 份都在次月 18～30 日（例 9707 是 97/08/21、11510 是 115/11/19）。**訊號日 T 只用 `data_as_of < T` 的月份**（資料日期沒有時刻）。產生日之後才補申報或更正的不在檔裡。設質的申報也在同條第 4 項（質權設定後 5 日內），但逐筆公告不用（見下），所以設質和持股一樣只有月資料、照月報的規則。
  - 轉讓申報：同法[第 22-2 條](https://law.moj.gov.tw/LawClass/LawAll.aspx?pcode=G0400001)第 1 項第 2 款，一般交易在申報日起 3 日後才能在市場轉讓；實測一般交易的有效轉讓期間從申報日＋3 天開始，贈與、信託從申報當天開始。網站只有申報日、沒有時刻，**訊號日 T 只用 `filed_date < T` 的列**。
  - 研究工具在 T 開盤前決定、T 執行；登記假設時寫明上面兩條。
- **授權與限流**：免費、不用帳戶；歷史只在 MOPS 網站與 `siis` 靜態檔，條款照[官方來源共同限制](#官方來源共同限制)的 TWSE 使用條款，和已在用的 MOPS `t21sc03`、`t163sb04`、`ajax_t05st10_ifrs` 同一類：只在研究 DB 回補時、以有上限的批次請求，同 host 間隔 3.5 秒；限流未公開，收到「查詢過於頻繁」一類訊息就停。同一批內容的**最新一期**登錄在 data.gov.tw：[22811](https://data.gov.tw/dataset/22811)／[22812](https://data.gov.tw/dataset/22812) 上市／上櫃董監事持股餘額明細、[43532](https://data.gov.tw/dataset/43532)／[43533](https://data.gov.tw/dataset/43533) 董監質權設定占實際持有股數彙總表、[22813](https://data.gov.tw/dataset/22813)／[22814](https://data.gov.tw/dataset/22814) 每日內部人持股轉讓事前申報表-持股轉讓日報表（金管會證期局，政府資料開放授權條款第1版、免費；22813 的下載網址是 `https://mopsfin.twse.com.tw/opendata/t187ap12_L.csv`，對應 OpenAPI `t187ap12_L`／`mopsfin_t187ap12_O`，都沒有日期參數）。2026-11-28 以 data.gov.tw 的 `POST https://data.gov.tw/api/front/dataset/list` 全文搜尋與 `https://data.gov.tw/api/v2/rest/dataset/22813` 查。
- **全歷史的量**：月報 2003-08～2026-10 是 279 個月 × 2 市場 × 2 份＝1,116 個請求、約 85 分鐘（含偶數整點的等待），raw 399 MB，研究 DB 約增加 183 MB；轉讓申報每市場每月 1 個，2002-01～2026-12 是 600 個月單位、實際 646 個請求，raw 約 110 MB（#1133、#1176 實測，[RESEARCH_DB](ops/RESEARCH_DB.md#內部人持股設質與轉讓申報1133)）。之後每月 6 個請求。開跑前 `df -h /` 至少 5 GiB 可用，不到就停在請求之前。
- **為什麼正式 DB 先不收**：沒有產品需求，只為研究登記假設。要進規則時再開正式 DB 的任務，那時可改讀 OpenAPI 的當日檔。
- **不用的端點**：
  - 逐筆設質解質公告 `GET https://siis.twse.com.tw/server-java/STAMAK03?colorchg=1&step=1&order=1&TYPEK=<sii|otc>&year=<民國年>&smonth=MM&emonth=MM&`（MOPS「內部人設質解質彙總公告」`STAMAK03_q1`，要帶 `step=0`）：**倖存者名單**。7 份回應（2008 上市整年 300 家、三個抽樣月兩市）的公司全部是現存的，之後下市的 0 家；同期 IRB130 的 2008-07 上市就有 7 家之後下市的公司董監當月有設定或解除（例 2315、3009、2888），在 `STAMAK03` 2008 整年都查不到。
  - 逐人的事後申報 `ajax_query6_1`（與只有董監的 `ajax_stapap1`、`ajax_stapap1_all`）：一家公司、一個月一個請求，全歷史約 45 萬個請求（3.5 秒間隔約 18 天）；不繼續公開發行的下市公司回「該 2475 公開發行公司不繼續公開發行！」，查不到（同[月營收](#下市與轉板公司的月營收)的單一公司查詢）。
  - `IRB180`（董監設質比率分級名單）、`IRB140`／`IRB150`／`IRB190`／`IRB200`（轉讓、取得、設質、解質達 100 萬股以上）：由 IRB110／130 算得出來，或是它們的子集。`t56sb12_q1`～`q7` 是單日的轉讓日報表，和 `t56sb21` 同一天的列相同（2008-07-15 上市 4 筆）。
- **限制**：
  - **下市或轉板當月沒有月報列**；轉板公司那個月列在新市場。
  - 月報標「不含金控子公司」；董監持股不含法人代表人的分戶集保股數，「實際持有股數」都不含保留運用決定權信託股數（表尾註）。
  - 月報只有董監的本月增減；經理人與大股東只有持有股數，增減要前後月相減。
  - **轉讓申報 2002-08～2003-04 的股數是佔位的 0**（2002 年全部、2003 年 1～3 月全部、4 月 122／125 筆），2003-05 起正常。判準寫死：申報日早於 2003-05-01，而且該列所有股數格（轉讓股數、每日盤中最大、六個持股欄）都是 0 或空白，股數存 NULL（[#1133 決定 7235256756](https://github.com/YiCheng0608/stock-lab/issues/1133#issuecomment-7235256756)）。研究 DB 日線從 2004-02 起，研究工具實際用不到這段。
  - 轉讓申報的「預定轉讓總股數」是有效期間內**可**轉讓的股數，不是實際轉讓；實際轉讓要看事後申報（不收），月報只有董監合計的增減。刪除的申報看不出來。
  - 設質只有月資料，比逐筆公告晚約 3～7 週可得。

### 董監持股不足法定成數

[#1326](https://github.com/YiCheng0608/stock-lab/issues/1326) 評估後選定 `siis` 的兩份月報，**只回補進研究 DB**；migration 兩邊同一份 schema，正式 DB 只建空表，正式 daily 不抓（[#1326 決定](https://github.com/YiCheng0608/stock-lab/issues/1326#issuecomment-7460105996)第 1、2 項）。和 IRB110／IRB130 同一族、同一個 host，不算新來源。回補是 [#1330](https://github.com/YiCheng0608/stock-lab/issues/1330)（[#1314](https://github.com/YiCheng0608/stock-lab/issues/1314) 第 12 項）：`insider backfill --feed irb100 --feed irb210` 寫研究 DB 的 `director_shortfall_monthly`，表的欄位、狀態、讀檔規則與跑法見 [RESEARCH_DB「董監持股不足法定成數」](ops/RESEARCH_DB.md#董監持股不足法定成數1330)。

| 資料 | 端點 | 一次涵蓋 | 欄位 |
| --- | --- | --- | --- |
| 持股不足 | `GET https://siis.twse.com.tw/publish/<sii\|otc>/<民國年>IRB100_<MM>.HTM`（「董事、監察人持股不足法定成數彙總表（不含金控子公司）」） | 一個市場、一個月的全部不足公司 | 公司代號名稱、已發行股份總額；全體董事（不含獨立董事）與全體監察人各自的應持有股數、本人實際持有股數、法人代表人分戶集保股數、保留運用決定權信託股數、不足股數；持股不足已通知其董監（`O.K`／`未通知`）。表頭有資料年月與資料日期。單位：股 |
| 連續 3 個月以上不足 | 同上，`IRB210` | 同上 | 公司代號名稱，依連續不足的月數分欄（達 3～12 個月各一欄、逾1年以上一欄，欄頭印期間如 `105/04-06`）；沒有股數。表頭有資料年月與資料日期（#1330 實測，2008-10～2026-10 抽 9 份） |

- MOPS 查詢頁 `POST https://mopsov.twse.com.tw/mops/web/ajax_IRB100`（`TYPEK`、`year`、`month`）只回一段 `window.open`，轉到上表的靜態檔，和 [IRB110](#內部人持股設質與轉讓申報) 一樣；回補直接請求靜態檔。上市是一般 HTML（cp950），抽的上櫃 2016-06 是 Word 轉出的 HTML（154 KB），讀檔沿用 #1133 的做法。#1330 另抽的上櫃 `IRB100` 2003-08、2010-06（Word）、2026-10 與 `IRB210` 2008-10（Word，空欄寫「無」）、2016-06，抽到的都是 cp950。
- **抽樣**（[#1326 回報](https://github.com/YiCheng0608/stock-lab/issues/1326#issuecomment-7460007447)）：上市 6 月 2006 11 家（之後下市 2）、2010 26 家（之後下市 5）、2016 25 家（之後下市 3）、2023 11 家；上櫃 2016-06 48 家（之後下市 11）。**含下市股。**
- **可得時點**：表頭的資料日期（資料年月 9506 → 95/07/26、9906 → 99/07/31、10506 → 105/07/21、11206 → 112/07/24），研究用「資料日期之後」才知道 m 月的名單。
- **法定成數**：「公開發行公司董事監察人股權成數及查核實施規則」（全國法規資料庫 pcode `G0400051`，現行版 97-05-20；沿革 91-11-15、95-04-14、96-10-16、97-05-20）第 2 條依實收資本額分 8 級：3 億以下董事全體 15%、監察人全體 1.5%；3～10 億 10%／1%；10～20 億 7.5%／0.75%；20～40 億 5%／0.5%；40～100 億 4%／0.4%；100～500 億 3%／0.3%；500～1000 億 2%／0.2%；1000 億以上 1%／0.1%。獨立董事不計；選任獨立董事 2 人以上時，獨立董事以外的成數降為 80%；設審計委員會的不適用監察人成數。月報的「應持有股數」已依當期規則算好，研究不必自己套表。這是法規，不是資料來源。
- **補足期限沒有明文**：第 5 條只寫每月查核、不足時通知董監補足，沒有期限；`IRB210` 列的是連續 3 個月以上不足的公司。
- **授權與限流**：同 [IRB110](#內部人持股設質與轉讓申報)：只在研究 DB 回補時、以有上限的批次請求，同 host 間隔 3.5 秒；限流未公開。
- **全歷史的量**（[#1330 實跑](ops/RESEARCH_DB.md#董監持股不足法定成數1330)）：2003-08～2026-10 是 279 個月 × 2 市場 × 2 份＝1,116 個請求、5,114 秒；`IRB100` 14,459 列、`IRB210` 10,136 列。讀不懂的 7 份由 [#1364](https://github.com/YiCheng0608/stock-lab/issues/1364) `--reapply` 補進後是 `IRB100` 14,612 列、`IRB210` 10,168 列。
- **限制**：每月只有 10～50 家，樣本小；`IRB210` 從 2008-10 起（見[各來源最早可得](#各來源最早可得)），更早的連續不足要從 `IRB100` 逐月串；董監改選的日期不在這裡（見[評估過暫不收的來源](#評估過暫不收的來源)）。

### 股利與減資的董事會決議

研究 DB 只有除權息日（`corporate_actions.action_date`），沒有股利與減資的董事會決議日，「股利宣告」這類假設登記不了（[策略證據](spec/evidence.md)第十輪起的「研究 DB 沒有的」）。[#1270](https://github.com/YiCheng0608/stock-lab/issues/1270) 評估後選定**重讀已存的 MOPS `t05st02` raw**，因為它是唯一有下市股的來源。決議公告**只回補進研究 DB**，寫進 `corporate_decisions`（一則公告一列，0057）；`corporate_actions`、`events` 的口徑都不動。正式 DB 先不收，migration 兩邊用同一份 schema，正式 DB 只建空表（[#1270 決定](https://github.com/YiCheng0608/stock-lab/issues/1270#issuecomment-7430745258)）。這是現有來源的現有端點（[重大訊息日期查詢](#重大訊息日期查詢)），不算新來源，也不算新端點。回補命令 `decisions backfill`（[#1273](https://github.com/YiCheng0608/stock-lab/issues/1273)）的跑法、覆蓋與缺口見 [RESEARCH_DB](ops/RESEARCH_DB.md#股利與減資的董事會決議1273)。

- **欄位**：每列取 `t05st02` 的發言日期、發言時間、公司代號、主旨與詳細資料的 `serialNumber`。依主旨分成以下幾類：
  - 決議分派股利
  - 決議不分派
  - 減資：現金減資、彌補虧損、其他
  - 庫藏股註銷減資
  - 限制員工權利新股註銷減資
  - 更正、調整、取消

  清單沒有說明全文，所以沒有每股金額與股利所屬期間。
- **分類規則**（`rule_version` `board_decision_v1`，[`worker.board_decisions.classify`](../backend/worker/board_decisions.py)；由 #1270 的 `classify.py` 整理，決議分派、不分派兩類的判定與它相同）：主旨先去掉所有空白，再依序判斷，第一個成立的就是結果。
  1. 沒有「董事會」，或沒有「決議」「通過」「擬議」其中之一：不收。
  2. 有「減資」：
     - 含其他事項的字（基準日、變更登記、債權人、完成、子公司、換發、停止過戶、說明、澄清、媒體、報導、代、金管會、申報生效、核准、股東會）：不收。
     - 含更正類的字（更正、補充、取消、撤銷、調整、修正、變更、延後、暫停）：`amendment`。先去掉「調整股本結構」「調整資本結構」「資本結構調整」「股本結構調整」再找：這是減資的目的，不是更正（1524 2020-03-17、8033 2020-05-12）。
     - 其餘依序：「限制員工」或「員工權利」是 `rsa_cancel`；「庫藏」是 `treasury_cancel`；「彌補」或「虧損」是 `capital_reduction_loss`；「現金」或「退還」是 `capital_reduction_cash`；都沒有是 `capital_reduction_other`。
  3. 沒有股利類的字（股利、盈餘分配、盈餘分派、配息、配股、分派股息、分配股息）：不收。
  4. 含其他事項的字（基準日、酬勞、子公司、特別股、員工、債、受益、息票、停止過戶、發放日、除權、除息、配息率、配股率、說明、澄清、媒體、報導、代）：不收。
  5. 含更正類的字（同第 2 點，同樣先去掉那四個詞）：`amendment`。
  6. 含不分派類的字（不分派、不發放、不分配、不配發、不配息、無盈餘可分配、不擬分派）：`no_dividend`；否則 `dividend`。

  2013 年以前的自由格式主旨照同一套規則；沒寫董事會與決議的（例如「公告本公司九十四年度股利發放情形」）不收、不猜。更正類另存一列，不覆寫被更正的那列，也不判斷它更正的是哪一類。規則改了就換 `rule_version`，以 `decisions backfill --reapply` 重寫全部列。
- **代號對標的**：`marketKind` 與名稱是查詢當下的（見[重大訊息日期查詢](#重大訊息日期查詢)），所以不能拿來判斷當時的市場。對法是代號加上發言日期，落在哪個標的的日線範圍就對到哪個：
  - 轉板公司照日期對到舊交易所的標的。
  - 代號重用的段落照[日線排除清單](ops/RESEARCH_DB.md#研究工具的日線排除清單)排除。
  - 對不到的列照存，`instrument_id` 留空。
- **公告日就是決議日**：10 家、13 次決議的發言日期，和 `t05st01` 明細的「董事會決議（擬議）日期」、`t05st09_2` 的「董事會決議（擬議）股利分派日」都相差 0 天（2026-12-05 實測，[#1270 回報](https://github.com/YiCheng0608/stock-lab/issues/1270#issuecomment-7430706606)）。
- **可得時點**：用發言日期＋發言時間，不用明細的「事實發生日」。
  - 2004～2024 年的決議分派公告 28,911 則，09:00 以前 528 則、盤中 789 則、13:30 以後 27,594 則。
  - 研究工具預設「公告日收盤後才知道」，**訊號日 T 只用發言日期 < T 的公告**。這對全部公告都成立，只是對盤前與盤中那約 5% 偏保守。
- **覆蓋**：抽樣年份中，有除權息列的公司在除權息前有決議公告的比率（同一代號、上一次除權息之後、最多 400 天）：

  | 年 | 現存股 | 下市股 |
  | --- | --- | --- |
  | 2013 | 900／970 次 | 72／83 次 |
  | 2018 | 1,174／1,232 次 | 55／60 次 |
  | 2024 | 1,399／1,571 次 | 13／16 次 |

  恢復日在 2011～2024 年的減資停止買賣（`trading_halts`），對到決議公告的有現存股 550／591 次、下市股 40／42 次。決議公告到除權息日的中位數約 120 天，到減資停止買賣約 183 天。

  上表是 #1270 的評估數字。回補後改讀 `corporate_decisions`、用同一套配對規則重算（2026-12-05，[#1273 回報](https://github.com/YiCheng0608/stock-lab/issues/1273#issuecomment-7435638507)）：
  - **2013 年**：現存股 899／970 次。決議集合和 #1270 重讀同一份 raw 的結果逐組相同，900 是 #1270 當時沒留存的中間檔算出的數字，現在重現不出來；以 899 為可重現的基準（[#1273 決定](https://github.com/YiCheng0608/stock-lab/issues/1273#issuecomment-7435653572)）。
  - **2018 年**：現存股 1,175 次。
  - **2024 年**：現存股 1,410 次。比 #1270 多的 11 次是第四季除息的決議，原本落在 2024-09-28 以後的缺口裡。
  - **下市股與 2011～2024 年的減資**：都和 #1270 相同。
  - **恢復日在 2025～2026 年的減資**：對到 67／69 次。#1270 時這段因為缺口只對到 3 次。
- **授權與限流**：條款照[官方來源共同限制](#官方來源共同限制)的 TWSE 使用條款。回補只讀已存的 raw，不發請求。
- **限制**：
  - **研究 DB 只回補到 2026-11-13**：
    - 2024-09-28～2026-08-02 的 raw 原本不在研究 volume，由 [#1276](https://github.com/YiCheng0608/stock-lab/issues/1276) 補齊，和其他段落同一次回補。
    - 2026-08-03～11-13 的 raw 檔只在正式 volume，回補時用 `--fallback-raw-dir` 唯讀讀取。
    - 研究 DB 的 `raw_payloads` 只到 2026-11-13，之後的 raw 沒有列、讀不到，仍是缺口（[#1273 決定](https://github.com/YiCheng0608/stock-lab/issues/1273#issuecomment-7431132150)）。
    - 跑法與補跑方式見 [RESEARCH_DB](ops/RESEARCH_DB.md#股利與減資的董事會決議1273)。
  - **週末的公告**：研究 DB 的 `t05st02` 從 2012 年 5 月起只在交易日查，週六與週日白天的公告原本不在已存的 raw 裡（2013 年以後每年約 1～16 則）。由 [#1365](https://github.com/YiCheng0608/stock-lab/issues/1365) 以 `events backfill --only-missing` 補查這些日子（2026-12-08 量到 1,318 個日曆日）並重跑分類；跑法與補完的實數見 [RESEARCH_DB](ops/RESEARCH_DB.md#週末與-2026-11-14-以後的重大訊息1365)。MOPS 對沒有公告的日子回 406「查無相符資料」，本表當空清單。
  - **一年多次配息不能只靠日期配對**：2018 年公司法修正後可以每季或半年配息，2024 年有 122 家一年除權息 2 次以上。季配息的決議常在除息前約 4 個月，「上一次除權息之後最近一次決議」會錯開一期（2330 在 2024-03-18 的除息，對應的是 2023-11-14 的決議）。一對一配對要用股利所屬期間與每股金額，清單沒有；下市股更是只有主旨與日期。等登記到會用到季配息的假設時，再評估下面的 `t05st09_2`。
  - 沒有對到的除權息列，多半是：減資或現增造成的除權列、先決議不分派再改發資本公積、主旨含「更正」、TDR。
- **不用的端點**（2026-12-05 實測，[#1270 回報](https://github.com/YiCheng0608/stock-lab/issues/1270#issuecomment-7430706606)）：
  - `t05st09_2`（公司股利分派情形，`POST https://mopsov.twse.com.tw/mops/web/ajax_t05st09_2`，帶 `co_id`、`date1`～`date2`、`qryType`）：一家公司、一段年度一個請求。有決議日、股東會日期、股利所屬期間與每股金額，但有兩個問題：
    - **倖存者名單**：不繼續公開發行的公司回「該 2311 公開發行公司不繼續公開發行！」。
    - 決議日欄要到 107 年度（2019 年的決議）起才有值。
    - 只有在季配息配對需要時才考慮用它：2019 年以後的現存公司約 2,000 個請求，約 3 小時。
  - `t05st01`（依公司查重大訊息與明細，`ajax_t05st01`）：明細有「董事會決議日期」與每股金額，但同樣是倖存者名單，而且每則公告要 1 個請求。
  - 新站 `t05st02_detail` 對下市股也回「不繼續公開發行」。
  - `t108sb27`（股利分派公告彙總表）：倖存者名單（見[除權息回補](#除權息回補)），只有基準日公告的公告日期，沒有決議日。
  - `t108sb19`／`t108sb22`（決定分配股息之基準日公告）：只有基準日公告的日期；下市股回「公司代號輸入錯誤」。
  - TWSE 網站 `TWT48U`：日期參數無效，只回當下的預告。它和 `TWT49U`、TPEx `exDailyQ`、減資的 `TWTAUU`、`revivt` 一樣，都沒有決議日。

### 富櫃50 成分股

研究 DB 沒有指數成分股的歷史，「成分股納入、剔除前後」這類假設登記不了（[策略證據](spec/evidence.md)第十八輪起的「研究 DB 沒有的」）。[#1130](https://github.com/YiCheng0608/stock-lab/issues/1130) 評估後選定富櫃50 的每日成分股，**只回補進研究 DB**，寫進 `index_constituents_daily`；正式 DB 先不收（[#1130 決定](https://github.com/YiCheng0608/stock-lab/issues/1130#issuecomment-7233275054)）。端點算現有官方來源（TPEx）的新端點，不算新來源（#1 [7233265682](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7233265682)）。回補由另一張任務單做，跑法與覆蓋寫在 [RESEARCH_DB](ops/RESEARCH_DB.md)。最早可得見[各來源最早可得](#各來源最早可得)。

| 資料 | 端點 | 一次涵蓋 | 欄位 |
| --- | --- | --- | --- |
| 富櫃50 每日成分股 | `POST https://www.tpex.org.tw/www/zh-tw/indexInfo/r50`，form `type=cnst&date=YYYY/MM/DD&response=json`（頁面「富櫃50指數成分股資訊」`zh-tw/indices/stock-index/thematic/IX0060/consti.html`） | 一天的完整名單（不是異動） | 回應 `date`（`20130628`）、`tables[0].date`（民國 `102/06/28`）、`totalCount`；`data` 每列 8 欄 `序號`／`股票代號名稱` 交錯，一格是 `代號&nbsp;名稱`（`1565&nbsp;精華`），4 組一列、13 列 |

- **用途**：每天每檔一列，存代號、名稱原文、`source`（`tpex_indexinfo_r50`）與資料日期；研究 DB 當天沒有這個代號時只計 `unmatched`，不建標的。納入與剔除由研究工具用相鄰兩個交易日的名單相減，不另存。2021-04-16 → 04-19 相減得納入 3078、3691、6244、6411，刪除 3131、4167、6643、8044，和當時報導的生效日與檔數一致。
- **整天失敗的條件**：`totalCount` 和實際列數不符、空表（最早可得以後）、`date` 與表內民國日期不符、讀不懂的格。檔數不是 50 照寫，回補時逐日列出，不當失敗。
- **下市股覆蓋**：名單照當天產生。2010-04-30、2013-06-28、2018-06-29 的 50 檔在研究 DB 都有標的、當天都有上櫃日線，含現在下市的 4／8／3 檔、轉板的 2／2／3 檔（[#1130 回報](https://github.com/YiCheng0608/stock-lab/issues/1130#issuecomment-7233164427)）。
- **可得時點**：櫃買中心沒有公布調整公告（新聞稿 2017-10-31 起以「富櫃50」「成分股」搜尋，沒有定審結果），最早的官方證據是生效那天的名單。研究工具只用 T 以前（含 T）的名單、T+1 執行，**不能研究公告後、生效前那段**；登記假設時要寫明。
- **授權與限流**：網站端點，條款照[官方來源共同限制](#官方來源共同限制)的 TPEx 第五條，和 `insti/qfii`、`peQryDate` 同一類；data.gov.tw 沒有查。頁面寫「凡使用前揭指數者，應經本中心書面同意」，指的是以指數發行商品的授權，不是讀名單。只在研究 DB 回補時、以有上限的批次請求，同 host 間隔 3.5 秒；限流未公開，2026-11-28 的 8 個請求每個 0.08～0.49 秒。
- **全歷史的量**：研究 DB 2010-04-30 起有上櫃日線的交易日 4,055 天（日線到 2026-11-13），一天 1 個請求，約 4 小時（加上台北 21:15～23:30 的等待）；每天約 1.4 KB，raw 約 6 MB；約 20 萬列。開跑前 `df -h /` 至少 5 GiB 可用，不到就停在請求之前。
- **回補後才知道的**（2026-12-03，[RESEARCH_DB 實測](ops/RESEARCH_DB.md#富櫃50-每日成分股1134)）：
  - 2010-04-30～2026-11-13 每天都是 50 檔，沒有檔數不是 50 的日子。
  - 2010-07-06、2012-04-24 是上櫃交易日，官方卻回空表（`totalCount 0`），重問一樣，這兩天沒有名單。前後一個交易日的名單相同。
  - 名稱原文偶有官方自己的亂碼：8349 2016-04-25 前後各一個 U+FFFD、中間是「矬」，照原文存；研究用 `symbol`，不用名稱。
  - 名單上的代號，研究 DB 都有它的上櫃標的；當天沒有日線（停牌）的 159 列 `instrument_id` 是 NULL。
- **為什麼正式 DB 先不收**：沒有產品需求，只為研究登記假設。migration 兩邊同一份 schema，正式 DB 只建空表；要進規則時再開正式 DB 的任務，那時可改讀 OpenAPI `tpex50_constituents`。
- **限制**：
  - 沒有公告日、沒有異動原因（定期審核或臨時剔除分不出來）。
  - 指數基期 2008-12-31，2009-01～2010-04-29 的名單拿不到。
  - OpenAPI `tpex50_constituents` 只有當天（2026-11-28 回 50 列，`Date` `1151127`），沒有歷史。
  - 臺灣50、臺灣中型100：官方免費來源沒有歷史完整名單（TWSE OpenAPI 只有指數值 `TAI50I`，臺灣指數公司的指數頁也沒有名單）；FTSE Russell 與 MSCI 的成分股檔受使用條款限制或要付費，不用。兩者的調整（不是名單）見下節。

### 臺灣50、臺灣中型100 成分股調整

臺灣50、臺灣中型100 沒有免費的歷史完整名單（見上節限制），只有每次調整的公告。[#1130](https://github.com/YiCheng0608/stock-lab/issues/1130) 評估後選定臺灣指數公司（TIP）網站的「技術通知」，**只回補進研究 DB**，寫進 `index_constituent_changes`；正式 DB 先不收（[#1130 決定](https://github.com/YiCheng0608/stock-lab/issues/1130#issuecomment-7233275054)）。TIP 不是 TWSE／TPEx 本身，**算新來源**，使用者同意當研究 DB 來源（#1 [決定 7235997024](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7235997024)）。回補跑法與覆蓋寫在 [RESEARCH_DB](ops/RESEARCH_DB.md#臺灣50中型100-成分股調整1149)，最早可得見[各來源最早可得](#各來源最早可得)。

| 資料 | 端點 | 一次涵蓋 | 欄位 |
| --- | --- | --- | --- |
| 技術通知清單 | `GET https://taiwanindex.com.tw/downloads/technical_notice?page=1&year=<年>&count=500`（伺服器端產生的中文頁） | 一年的全部技術通知（含 TIP 自編指數、規則修正、定審期程表） | 桌面版表格 `檔案日期`（`2018/06/01`）、`檔案名稱`、`檔案類別`（定審結果／其他／指數定審期程表）、`連結` |
| 技術通知公告 | `GET https://backend.taiwanindex.com.tw/api/downloadFile/TechnicalNotices/<id>/tw` | 一份公告＝一次定審或一則臨時調整；定審含臺灣50、中型100、資訊科技、發達、高股息各指數 | 文內公告日、生效日（`亦即自…起生效`）、各指數的納入（代號、名稱、公眾流通量）、刪除（代號、名稱）、候補名單（代號、名稱、公眾流通量）；Word `.doc`（2002～2017）、`.docx`（2016 年 2 份）或 PDF（2017 年起） |

- **用途**：公告上臺灣50（`TW50`）、中型100（`TWMC100`）的每一筆納入、刪除與候補一列（`action` add／delete／reserve），存代號、名稱原文、`review_kind`（periodic 定審／ad_hoc 臨時）、公告日、網站檔案日期、生效日、公眾流通量、`source`（`tip_technical_notice`）、`source_doc_id`（`TechnicalNotices` id）與 raw。研究 DB 公告日（休市時取之前最後一個交易日）沒有這個代號的上市日線時 `instrument_id` 留空、計 `unmatched`，不建標的。同一份公告的資訊科技、發達、高股息三個指數與「公眾流通量調整」不收；TIP 自編的指數不收。
- **挑公告**：依**標題**，不依類別：2017-12-02、2018-03-02 兩則定審被分在「其他」類。標題有「臺灣指數系列」「臺灣50指數」或「臺灣中型100指數」且有「審核」、沒有「規則」「期程」「日程」「時間」的是定審（2003-01～2026-09 共 95 則）；其餘這個系列、分在「其他」、標題沒有「規則」的是臨時公告（2002～2026 共 169 則，多數是股數、流通量係數變動）。
- **解析**：`.doc` 用 `olefile` 讀 `WordDocument` 流、自己解 piece table（[MS-DOC] 的 CLX）；`.docx` 只用標準函式庫 `zipfile` 讀 `word/document.xml`（一段一行、表格每格的段落各一行，和 `.doc` 一樣；實際讀到超過 8 MB、不是 UTF-8 或有 DOCTYPE 的整份失敗）；PDF 用 `pypdf` 的 `extraction_mode="layout"`（預設模式欄序會亂）。兩種日期（民國「97 年 7月 10 日」、西元「2018年6月1日」）、兩種順序（「代號 名稱」、「名稱 代號」）、兩種流通量（「公眾流通量係數為75%」、「公眾流通量為100.000000000000%」）、「無」「無。」都讀。
- **其他版面**（[#1177](https://github.com/YiCheng0608/stock-lab/issues/1177)，每一種都看得出版面才放行）：2003～2004 定審只有臺灣50，納入、刪除、候補直接寫、沒有段落標題，公告沒提到中型100 時這些部分算臺灣50 段；「排名34」「排名135-136間（…）」欄不存；「納入理由：」「刪除理由：」「納入及刪除理由：」行與候補名單前「若有指數成分股…候補名單…生效。」那句略過；候補標題可寫成「臺灣證券交易所臺灣50指數成分股候補名單」，點名的指數要是所在的段；「公眾流通量係數變動」是另一段、不收。2005～2007 定審第一段只寫「臺灣指數系列」時，臺灣50、中型100 兩段都要有。一行寫完的段（「臺灣資訊科技指數：指數成分股並無變動。」）算那一段、納入刪除都是無。PDF 的頁碼（只有下一頁頁碼的一行）略過；PDF 表格拆成欄時（一串名稱、同樣多的代號、再同樣多的流通量或沒有，各占一行）依序配對，數目對不上整份失敗。定審沒有「亦即」時，生效日讀「變動將自…起生效」（候補名單的「自…起生效」不算）。
- **整份失敗、留給人工判讀的條件**（不寫半份）：定審第一段點名的臺灣50／中型100（只寫「臺灣指數系列」時是兩個）有一個找不到段落、某段沒有納入或刪除、納入檔數不等於刪除檔數、段落裡有一行讀不懂（流通量不是「公眾流通量（係數）為 N%」的寫法也算；全形數字與符號先轉半形）、同一段同一代號兩次、日期讀不懂、沒有生效日、文內公告日和網站檔案日期差超過 7 天。臨時公告有「指數／變動／生效日」表格時照表格的列讀（#1177）：`.doc` 是三格各一行、每列依序是指數、變動句、生效日各行（指數名前的「臺灣證券交易所」不算、「台灣」同「臺灣」）；PDF 是表頭一行、每列第一行是指數＋變動開頭＋生效日、變動接在下面幾行，「臺灣…指數」開頭的行一律是新的一列；遇到「註」「附註」「*」開頭的行表格結束。表格沒有任何一列、列名提到臺灣50／中型100 卻不是這兩個指數的正名（「臺灣50指數及臺灣中型100指數」、折成兩行的「臺灣中型100」）、`.doc` 該是日期的地方出現下一列的指數名，都整份失敗。臺灣50、中型100 那列的每一句（以「。」分）有「納入、加入、刪除、剔除、遞補」的，要是「名稱（股票代號：代號）」接納入（「將（被）納入／加入（為／作為）指數成分股」）或刪除（「（將）自指數（成分股）中刪除」），名稱沒寫代號時要在同一張表別句寫過同名稱、只有一個代號，名稱含數字、「指數」或年月日的不算名稱；其他句要寫明是「維持、股數、流通量、權重、不變」之一才不算列（只寫「如上」「同上」的不算，可能是上一列的異動），認不出的整份失敗，所以只有股數或流通量變動的寫 0 列。表格外（標題之後的前言、表後與註）和其他指數那列，有一句同時提到臺灣50／中型100（或 `TW50`）與納入、刪除等字的，整份失敗；讀完沒有任何納入或刪除、全文又提到這兩個指數與「合併、消滅、存續」的合併案，也整份失敗（被合併的公司可能就此刪除，不寫成 0 列）。生效日是那列的日期，兩個指數要同一天，文內另寫的生效日要相同；同一指數分兩列時合併；其他指數那列的日期讀不懂（「2026年6月25、26日」）時那列照樣是自己的一列、不接到上一列，也不檢查它的日期。沒有代號、句型讀不懂、納入與刪除檔數不等（沒有「延期」時）都整份失敗。沒有表格的臨時公告有這兩個指數的段落時照段落寫（有「延期」時不比檔數、`effective_date` 留空，等後續公告再寫一列）；段落標題底下沒有納入、刪除、候補任何一部分的整份失敗；沒提到這兩個指數的寫 0 列（股數、流通量、其他指數），但提到這兩個指數的合併案整份失敗；提到這兩個指數又有納入、刪除、遞補，但不是段落或表格版面的，整份失敗、留給人工判讀。
- **可得時點**：官方沒寫公告時刻（兩則中央社報導 2019-06-06 21:35、2026-03-06 17:27，都在收盤後）；網站檔案日期 7 份抽樣有 3 份比文內日期晚一天。`announced_date` 存文內日期、`site_file_date` 另存，**研究工具只用「兩者較晚的一天 < T」的公告**，也就是最早在公告後的下一個交易日當訊號日、再下一天執行（[#1130 決定](https://github.com/YiCheng0608/stock-lab/issues/1130#issuecomment-7233275054)第 4 項）。生效日照公告存，遇休市（2018-06-18）不改，研究工具自己取下一個交易日。公告日到生效日抽樣是 5、6、10 個交易日。
- **授權與限流**：TIP 網站「聲明」只有免責，沒有開放授權條款，也沒有寫禁止或同意自動下載；技術通知頁註明以 FTSE 公布的英文版為準、中文摘要僅供參考。使用者同意的範圍：免費、不用帳戶；只在研究 DB 回補時請求，之後每季幾次；資料只放本機研究 DB、不散布；正式 DB 不收、不上畫面；**公告原檔不進 repo**（repo 是公開的，fixture 也不放；測試的 `.doc`、`.docx`、PDF 由測試自己產生），Issue、PR 與 `pr-assets` 只寫代號、日期與計數。限流未公開，2026-11-28 的 78 個請求以同 host 3.5 秒間隔都正常，每個 0.1～0.4 秒。
- **英文清單不用**：後端 API `api/downloads/technical_notices` 回 JSON，但只有英文版，2019 年起的臺灣指數系列定審一則也沒有（英文 1,028 列、中文 1,310 列）；`/en` 檔是英文 PDF，2008 年那份只有一句話和 FTSE 網站的連結。
- **全歷史的量**：清單 25 頁（2002～2026，每頁 0.26～0.58 MB）＋定審 95 份＋臨時 169 份，約 290 個請求、約 20 分鐘（加上台北 21:15～23:30 與偶數整點前後 10 分鐘的等待）；raw 約 25～35 MB（回應原文約 20～25 MB，存成 JSON 包著的 base64 再多約三分之一）；約 3,000 列。開跑前 `df -h /` 至少 5 GiB 可用，不到就停在請求之前。這是回補前的估計，實測見 [RESEARCH_DB](ops/RESEARCH_DB.md#臺灣50中型100-成分股調整1149)。
- **為什麼正式 DB 先不收**：沒有產品需求，只為研究登記事件假設。migration 兩邊同一份 schema，正式 DB 只建空表。
- **限制**：
  - 只有異動，沒有完整名單，也沒有發布當時的初始名單；「上一次名單＋納入－刪除」重建不出來。
  - 定審不是每次都有臺灣50 的事件（2008-07 只有候補）。
  - 2003～2004 的定審只有臺灣50（#1177 逐份看過）；之後公告第一段沒點名中型100、也不是只寫「臺灣指數系列」的只寫臺灣50。
  - 臨時公告多數是表格裡的散文；2024 年起的 PDF 多半只寫名稱、不寫代號，整份留給人工判讀（不從名稱猜代號）；先公告刪除、替補另一則公告的，前一則納入與刪除檔數不等，也整份留給人工判讀。結果記在 [RESEARCH_DB](ops/RESEARCH_DB.md#臺灣50中型100-成分股調整1149)。
  - 「延期」是整份公告判斷：臨時公告任一處有「延期」，這份公告所有段落都不比檔數、`effective_date` 都留空；同一份裡沒有延期的另一個指數的異動也一樣，研究時要回頭看後續公告。

### 投信基金持股

研究 DB 只有三大法人每日買賣超（流量），沒有基金持股（存量）（[策略證據](spec/evidence.md)第十六輪起的「研究 DB 沒有的」）。[#1308](https://github.com/YiCheng0608/stock-lab/issues/1308) 評估後選定投信投顧公會（SITCA）網站的「基金投資明細」，**研究 DB 與正式 DB 都收**：研究 DB 回補網站上還有的期別；正式 DB 建表，排程每月抓新的一期，畫面不顯示（[#1308 決定](https://github.com/YiCheng0608/stock-lab/issues/1308#issuecomment-7446142440)）。SITCA 不是 TWSE／TPEx，**算新來源**，使用者同意（#1 [決定 7451426614](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7451426614)）。表與抓法見下面的「表」與「怎麼抓」（[#1312](https://github.com/YiCheng0608/stock-lab/issues/1312)），命令見 [CLI](ops/CLI.md#現有-worker-cli)，研究 DB 的跑法與覆蓋見 [RESEARCH_DB](ops/RESEARCH_DB.md#投信基金持股1312)，正式 DB 的排程見 [SCHEDULING](ops/SCHEDULING.md#投信基金持股)，最早可得見[各來源最早可得](#各來源最早可得)。

網站位置：統計資料 > 境內基金各項資料 > [明細資料](https://www.sitca.org.tw/ROC/Industry/IN2002.aspx?PGMID=IN0202) > 基金投資明細。

| 資料 | 端點 | 一次涵蓋 | 欄位 |
| --- | --- | --- | --- |
| 季占淨資產 1% 以上（主要） | `POST https://www.sitca.org.tw/ROC/Industry/IN2630.aspx?pid=IN22601_05`（ASP.NET 表單：`ddlQ_YM`＝`YYYYMM`（3、6、9、12 月）、`rdo1`＝`rbClass`、`ddlQ_Class`＝基金類型代號，例如 `AA1`） | 一季 × 一個基金類型的全部基金 | 基金名稱、標的種類（國內上市、國內上櫃、投信ETF、國外股票、各種債券等）、標的代號（台股是代號，國外是 Bloomberg 或 ISIN）、標的名稱、金額（元，市值）、擔保機構、次順位債券、受益權單位數、占基金淨資產價值之比例(%) |
| 月前十大 | `POST https://www.sitca.org.tw/ROC/Industry/IN2629.aspx?pid=IN22601_04`（同樣的表單，`ddlQ_YM` 是每個月） | 一個月 × 一個基金類型的全部基金 | 同上，另有名次（1～10）；每檔基金另有一列「合計」（占淨值合計） |

- **用途**：還原「某月底投信基金合計持有某檔股票多少」。持有台股的類型是 AA1（國內股票型）、AA2（跨國股票型）、AB1、AB2（國內、跨國平衡型）、AH11（國內 ETF 股票型）、AH13（國內 ETF 槓桿型／反向型：2026-09 季表、2026-10 月表各 3 檔，1 檔持有國內上市 1 列，[#1312 提問](https://github.com/YiCheng0608/stock-lab/issues/1312#issuecomment-7451575092)）、AI1（國內指數型）、AJ1（國內多重資產型）、AL11（國內主動式 ETF 股票型，2025 年起）。2026-09 的 AE1、AF、AH15 沒有台股。
- **代表性**（#1308 實測）：
  - 季表揭露的台股金額占公會「類型別」統計的類型規模：AA1 88.3%（2023-12）、91.5%（2026-09）；AH11 88.9%、85.7%；AL11 88.7%（2026-09）。
  - 漏掉的是各基金不到 1% 的部位，對小型股的影響最大。
  - 月前十大約是同月季表台股金額的 63%（2026-09 的 AA1）。
- **表單的坑**：
  - 換年月後的第一個 POST，伺服器當成換年月的事件，回的是預設公司（兆豐）的全部類型，不是所選的類型；同一年月要再送一次。
  - 所以回應要核對年月、類型與基金家數，對不上就 fail-closed。
  - 「匯出」鈕回的是同一頁 HTML，不是檔案。
- **可得日**：
  - 資料沒有公布日，網站不印上架日期。
  - 依[公會受理投信會員公司公告境內基金相關資訊作業辦法](https://www.selaw.com.tw/Chinese/LawDetail/LawArticleReference?lawDataid=14018222)第 2 條，投信在每月第 5 個營業日前報上月的基金持股明細，公會每月揭露前十大、每季揭露占淨值 1% 以上；網站的上架日沒有規定。
  - 所以 M 月的資料（季表是季末月）以「**M+1 月最後一個交易日收盤後**」為可得日，另記每一期第一次看到的時間（[#1308 決定](https://github.com/YiCheng0608/stock-lab/issues/1308#issuecomment-7446142440)第 4 項）。
  - 2026-12-06（12 月第 4 個營業日之後）月表最新是 2026-10、季表最新是 2026-09。
- **授權與限流**：
  - [網站條款](https://www.sitca.org.tw/ROC/WEB/WE1002.aspx)只有著作權聲明：「…未經著作財產權人同意，請勿為其他任何之利用。」沒有禁止自動化存取，不用登入、沒有驗證碼，也沒有 robots.txt。
  - 使用者同意的範圍（比照 TIP，#1 [7235997024](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7235997024)）：只在本機研究與排程內部用，不散布；畫面不顯示。
  - **原檔不進 repo**（repo 是公開的，fixture 用自編數值）；Issue、PR 與 `pr-assets` 只寫代號、期別與計數。
  - 限流未公開。2026-12-06 的 53 個請求以同 host 3.5 秒間隔都正常；POST 平均 7.5 秒，大的類型較慢（AA2 季表 5.4 MB、51 秒）。
- **全歷史的量**（回補前的估計）：每期 9 類（AH13 先查有沒有台股）加換年月的重送：季表 20 季約 200 個請求、約 40 分鐘；月表 61 個月約 610 個請求、約 1 小時 50 分。raw 約 400～470 MB（HTML）；台股列約 37 萬列。之後每月約 20 個請求，另每天 1 個看有沒有新期。
- **限制**：
  - **只有約 5 年，而且滾動刪除**：每加一期就刪最舊一期（2026-12-06 月表 2021-10～2026-10、季表 2021-12～2026-09）。已刪的期別拿不到，免費公開來源也沒有更早的；不持續抓，那期就永遠拿不到。研究要從 2022 年起切段。
  - 窗口內不是倖存者名單：舊期保存的是當時的基金名單與名稱（2021-12 還有之後改名、合併或已不存在的基金），持有標的含之後下市的股票（2021-12 有 9 檔）。
  - **沒有股數**（只有市值），要股數得除以月底收盤價，是估計；**沒有基金代號**，只有基金名稱，改名後接不起來；**沒有公布日**（可得日規則見上）。
  - 特別股（例如 `2881B`）不在標的主檔，對不到。
  - 存量和投信買賣超（`chip_snapshots.trust_buy`）方向多半相同，但不能互相換算：#1308 抽 10 檔，2023-12～2026-09 的持股變化和淨買超同方向 8 檔，權值股的持股增量是淨買超的 2.6～3.7 倍。

**表**：`fund_holdings`（0058，[`app.models.FundHolding`](../backend/app/models.py)），季表與月表同一張，一個持有標的一列，研究 DB 與正式 DB 都寫。

| 欄位 | 說明 |
| --- | --- |
| `period` | 資料年月 `YYYY-MM`，是月底（季表是季末月底）的資料 |
| `disclosure` | `top10_monthly`（IN2629）／`over1pct_quarterly`（IN2630） |
| `fund_type` | 類型代號，例如 `AA1` |
| `fund_name` | 來源字串去掉所有空白（名稱後 `<br>` 接的配息說明照接），例如「凱基台灣TOP 50 ETF基金」存成「凱基台灣TOP50ETF基金」：名稱是唯一鍵的一部分，各期空白寫法不同的同一檔基金這樣才會一致；沒有基金代號，不做跨期接續 |
| `line_no` | 該列在這檔基金底下的順序（1 起） |
| `rank` | 月表的名次；季表留空 |
| `asset_kind`、`security_code`、`security_name` | 照來源 |
| `instrument_id` | `asset_kind` 是國內上市、國內上櫃、國內興櫃的代號，對到日線涵蓋該期月底的標的（`stock`、`ipo`、`etf`，不分交易所，所以轉板前對到舊交易所；都不涵蓋時取前後 7 天內最近的；落在[日線排除清單](ops/RESEARCH_DB.md#研究工具的日線排除清單) `code_reuse` 範圍的不對）。對不到（特別股、國外代號、DB 沒有的標的）留空並計數。正式 DB 的日線從 2024-09-30 起，所以正式 DB 裡 2021-10～2024-08 的台股列都留空，見 [RESEARCH_DB 實跑](ops/RESEARCH_DB.md#投信基金持股1312) |
| `amount` | 元（市值），照來源 |
| `nav_pct` | 占基金淨資產價值 %，照來源 |
| `available_date`、`available_rule` | 可得日與規則版本 `next_month_last_session_v1`（下面） |
| `first_seen_at` | 第一次在網站下拉看到這一期的時間（UTC，下面） |
| `collected_at`、`raw_payload_id`、`source` | 抓到的時間、raw、`sitca_fund_holdings` |

- **唯一鍵**：(`period`, `disclosure`, `fund_type`, `fund_name`, `line_no`)。#1308 的草案鍵是 (…, `fund_name`, `rank`, `security_code`, `asset_kind`)，改成 `line_no` 有兩個原因：季表的 `rank` 是 NULL，SQLite 的唯一鍵不擋 NULL；同一檔基金可以有兩列同代號、同種類（2026-09 AA2 季表有 3 處）。
- 合計列、擔保機構、次順位債券與受益權單位數不存（raw 裡有）。股數不存：來源沒有，要股數由研究工具用收盤價自己算並寫明是估計。缺值留空，不補零；非台股的列照存。

**怎麼抓**（[`worker.fund_holdings`](../backend/worker/fund_holdings.py)）：

- **類型**：每期查 AA1、AA2、AB1、AB2、AH11、AH13、AI1、AJ1、AL11 九類。各期的類型下拉不同（2021-12 有 32 項、沒有 AL11；2026-09 有 42 項），送下拉沒有的值會回 404，所以只查該期下拉有的類型，沒有的記 `not_offered`、不送請求。
- **換年月**：頁面的年月和要查的不同時，先送一個只換年月的 POST（`switch`，回應不寫入），再逐類查。
- **回應核對（fail-closed）**：每個回應都核對頁面回顯的年月、單選（`rbClass`）與類型；換年月的錯誤回應回顯 `rbComid` 與預設類型 AA1，會被擋下（#1312 實測：送 2021-12＋AI1 的第一個 POST 回同一家公司的 16 檔）。表的核對：每檔基金的列數等於它的跨列數（`rowspan`）、每檔都有合計列、各列占比加總和合計差在每列 0.01 以內、同一個名稱不出現兩次、AA1 至少 100 檔（換年月的錯誤回應只有一家公司的十幾檔；AC-2 的 120 檔是對結果的檢查）。對不上的那一類記 `failed`、不寫任何列，raw 照存；下一次跑只重查失敗的類型。
- **raw**：每個 POST 的回應（含 `switch`）以 JSON 包起來存（`raw_payloads.source=sitca`，`format=sitca_form_v1`：頁面原文 `html`，加上類型、年月、送出的欄位（不含 hidden）、抓取時間與該期的 `first_seen_at`）。公會會刪舊期，raw 是之後重建的唯一來源；`fund-holdings reread` 只讀 raw 寫入（0 個請求），也能把另一個 volume 的 raw 複製進來，所以兩份 DB 互為備份。只看下拉的 GET 不存。2026-12-06 實測月表 2026-09 一期 11 個請求、56 秒、raw 5.1 MB。
- **請求**：同 host 間隔 3.5 秒；`backfill` 與手動的 `collect` 另避開台北 21:15～23:30 與偶數整點前後 10 分鐘（在這些時段就等），daily 的步驟不等（它就是 daily）。連續 3 個請求失敗就停。

**可得日與第一次看到的時間**：

- `available_date`：M 月的資料以 M+1 月最後一個交易日收盤後為可得日（`next_month_last_session_v1`）。DB 有 M+1 月以後的日線時，取 M+1 月最後一根日線的日期；否則照官方休市表（[交易日曆](#交易日曆)）取 M+1 月最後一個不休市的週一到週五；兩者都判斷不了（該年休市表還沒公布、或有 `unknown` 列）時留空，之後的 `collect` 補上。研究工具用 `available_date` < T。
- `first_seen_at`：每一期第一次在網站下拉看到的時間，記在該期的 manifest 與每一列，之後只會往前、不會往後。daily 每個交易日看一次下拉，所以正式 DB 的新期記到的是實際上架後的第一個交易日晚上（精度到交易日）；`backfill` 抓的歷史期記的是回補當天，只當證據，不是上架時間。累積幾期後再決定可得日能不能縮短（[#1308 決定](https://github.com/YiCheng0608/stock-lab/issues/1308#issuecomment-7446142440)第 4 項）。

#### 基金規模與申購買回

**狀態**：**已收，只收研究 DB**（[#1422](https://github.com/YiCheng0608/stock-lab/issues/1422)）。評估在 [#1387](https://github.com/YiCheng0608/stock-lab/issues/1387)（[實測](https://github.com/YiCheng0608/stock-lab/issues/1387#issuecomment-7511352443)、[決定](https://github.com/YiCheng0608/stock-lab/issues/1387#issuecomment-7511405697)）；使用者同意 SITCA 擴及 `IN2201` 與 `IN2104`、只收研究 DB，使用條件同上面的「基金投資明細」（#1 [7547569984](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7547569984)）。研究 DB 的跑法與覆蓋見 [RESEARCH_DB](ops/RESEARCH_DB.md#基金規模申購買回與基金事件1422)。

- **用途**：每檔基金每月的資金流量（申購、買回），讓 BA3（基金被迫賣出之後的反轉，[策略證據](spec/evidence.md)第四十輪的「BA3 不登記」）登記得了。`fund_holdings` 只能用 `amount ÷ nav_pct` 估淨值，分不開流量與基金自己的報酬。
- **範圍**：研究 DB 收 AA1、2021-09～最新（`fund_holdings` 有持股的期間加前一月；更早的流量沒有持股可配，只能擇時，[#567](https://github.com/YiCheng0608/stock-lab/issues/567) 的結論是不做），加 `IN2104` 2021 年起的事件；換年月的回應不存；**正式 DB 不收**（只有 0067 建的空表；網站不刪舊期，沒有 `fund_holdings` 那種要每天抓的壓力，產品也沒有用到），沒有 daily 步驟。要更早的期別時用同一個命令補。

| 資料 | 端點 | 欄位 |
| --- | --- | --- |
| 基金資料彙總表-明細（月） | `POST https://www.sitca.org.tw/ROC/Industry/IN2201.aspx?pid=IN2221_01`（`ddlQ_YM`＝`YYYYMM`、`ddlQ_COLUMN`＝`1`、`rdo1`＝`rbType`、`ddlQ_CLASS`＝類型代號） | 每列一個級別：類型代號、基金統編（帶級別尾碼）、基金名稱、計價幣別、基金規模、市場占有率、單位淨值、受益權單位數、自然人／法人／總受益人數、本月申購總金額、本月買回總金額（元） |
| 基金成立、更名、合併、消滅、追加發行 | `POST https://www.sitca.org.tw/ROC/Industry/IN2104.aspx?pid=IN2213_01`（`ddlQ_Comid` 空白、`txtQ_SDate`／`txtQ_EDate`＝`YYYYMMDD`、`ddlQ_Type` 空白或 `1`～`11`；不用先換年月） | 基金統編、公司名稱、基金目前名稱、基準日、事件（成立、更名、改型、合併、被併、分割、被分、追加發行、移轉、清算、基金級別消滅）、說明 |

- **表單的坑**：同上面的基金投資明細，`IN2201` 換年月後的第一個 POST 回「所有公司、所有類型」（回顯 `rbComid`、類型 `0`），同年月再送一次才是所選類型；下拉沒有的類型回 404。
- **欄數隨年代增加**：2010-06 13 欄（只有台幣）；2018-06、2021-10 17 欄（加規模、淨值、申購、買回的原幣欄，頁尾註記民國 102 年 12 月起才有）；2022-08 起 18 欄（加級別說明；#1422 實跑逐期確認，2022-07 仍是 17 欄，[回報 7556787210](https://github.com/YiCheng0608/stock-lab/issues/1422#issuecomment-7556787210)）。成立、清算日不在 `IN2201`，在 `IN2104`；配息不在這兩頁，在 `IN2213`（[#1646](https://github.com/YiCheng0608/stock-lab/issues/1646) 已評估、暫不收，見[評估過暫不收的來源](#評估過暫不收的來源)）。
- **最早可得**：`IN2201` 下拉 2000-07～最新，**沒有滾動刪除**（2026-12-08 仍是 316 個年月）。`AA1` 從 2007-01 起；之前是數字碼，2007-01 的 AA1 179 個級別正好是 2006-12 的 `1`＋`2`＋`3`（1＋176＋2）。`IN2104` 最早一則 2000-01-15。
- **覆蓋**（AA1，級別數／基金數）：2010-06 175／174、2018-06 146／139、2021-10 175／134、2025-06 208／138、2026-10 257／138。**不是倖存者名單**：2010-06 的 174 檔有 56 檔之後不在 2026-10 的 AA1。規模與單位數都是 0 的空級別是來源寫的 0，不是缺值。
- **和 `fund_holdings` 對照**：基金統編去掉尾端英文字母就是基金層級，基金數和同期月表 AA1 相同（2021-10 134、2025-06 138、2026-10 138）。名稱依序用三步對：去空白後相同；`fund_holdings` 的名稱是級別名稱的前綴；去掉 `fund_holdings` 名稱後的配息說明括號再比前綴。三期都 **100% 一對一**（只用第一步是 57%～81%）。對上之後可以用統編把 `fund_holdings` 跨期接起來（它沒有基金代號）。
- **流量**：直接用申購−買回。2026-09→2026-10 規模 1 億元以上的台幣級別 179 個，和「受益權單位數變化 × 兩期淨值平均」的差占規模 p50 0.10%、p95 1.22%，93% 在 1% 內；Coval & Stafford 的「規模變化扣掉淨值報酬」算法差 p50 0.17%、p95 2.05%（沒含配息）。每期「總計」列等於各列加總；規模≒單位數 × 淨值（2026-10 全部在 0.5% 內）。
- **可得日**：頁面寫「資料更新：每月第10個營業日」，網站不印上架日（2026-12-08，12 月第 6 個營業日，最新是 2026-10）。照 `fund_holdings` 的 `next_month_last_session_v1`，M 月以 M+1 月最後一個交易日收盤後為可得日。
- **授權與限流**：條款同上面的「授權與限流」（只有著作權聲明，沒有禁止自動化存取，不用登入、沒有驗證碼）；2026-12-08 的 25 個請求以同 host 3.5 秒間隔都正常，POST 平均 2.2 秒、換年月的最長 11.6 秒。原檔不進 repo，Issue、PR 只寫代號、期別與計數。
- **量**：AA1 2021-09～2026-11 約 126 個請求（換年月＋AA1 各一）、15～20 分鐘，只存 AA1 回應約 40 MB、約 1.4 萬列；`IN2104` 一年 1 個請求、約 0.5 MB。之後每月約 3 個請求。

**表**（0067，研究 DB 寫入，正式 DB 是空表）：

`fund_flows_monthly`（[`app.models.FundFlowMonthly`](../backend/app/models.py)），`IN2201` 一個級別一列，唯一鍵（`period`, `fund_id`）。

| 欄位 | 說明 |
| --- | --- |
| `period` | 資料年月 `YYYY-MM`（月底的資料） |
| `fund_type` | 類型代號（本單只收 `AA1`） |
| `fund_id`、`fund_base_id` | 基金統編照來源（帶級別尾碼，例如 `…A`）；去掉尾端英文字母的基金層級統編。基金層級的流量＝同一個 `fund_base_id` 各級別（申購−買回）的合計 |
| `fund_name` | 級別名稱，去掉所有空白，`<br>` 後的配息說明照接（同 `fund_holdings` 的寫法） |
| `share_class_note` | 「類型」欄（級別說明，例如「其他級別/月配」），2022-08 起才有，之前留空 |
| `currency` | 計價幣別 |
| `aum_twd`、`aum_orig` | 基金規模（淨資產，元）：台幣、原幣 |
| `nav_twd`、`nav_orig` | 單位淨值：台幣、原幣 |
| `units` | 受益權單位數 |
| `holders_natural`、`holders_legal`、`holders_total` | 自然人、法人、總受益人數 |
| `subscription_twd`、`subscription_orig`、`redemption_twd`、`redemption_orig` | 本月申購、買回總金額（元）：台幣、原幣 |
| `available_date`、`available_rule` | 可得日與規則 `next_month_last_session_v1`（同 `fund_holdings`，下一個月最後一個交易日收盤後；判斷不了時留空，下次 `backfill`／`reread` 補） |
| `first_seen_at` | 這次（或更早一次）`backfill` 看到下拉有這一期的時間（UTC），只是證據，不是上架時間 |
| `collected_at`、`raw_payload_id`、`source` | 抓到的時間、raw、`sitca_in2201` |

- **值照來源**：來源寫 0 的照存 0（空級別，規模與單位數都是 0；台幣級別的原幣欄來源也寫 0），空白才留空；不補零、不用 `fund_holdings` 的值補。原幣欄 2013-11 以前沒有（13 欄的版面），留空。市場占有率不存（raw 裡有）。
- 欄依表頭名稱讀，只認 13、17、18 欄三種版面，其他表頭整期不寫。

`fund_events`（[`app.models.FundEvent`](../backend/app/models.py)），`IN2104` 一則事件一列，唯一鍵（`source`, `entry_key`）。

| 欄位 | 說明 |
| --- | --- |
| `fund_id`、`fund_base_id` | 基金統編（帶級別尾碼）與去尾碼的基金層級統編 |
| `company_name`、`fund_name` | 公司名稱、基金目前名稱（查詢當時的名稱，不是事件當時的） |
| `event_date` | 基準日 |
| `event` | 事件，照來源去空白：`基金成立`、`基金更名`、`基金改型`、`基金合併`、`基金被併`、`基金分割`、`基金被分`、`基金追加發行`、`基金移轉`、`基金清算`、`基金級別消滅`（不在這份清單的照存並列在輸出的 `unknown_events`）。`基金級別消滅` 是來源的寫法（2021～2024 共 21 筆），程式的清單已照它寫（[#1744](https://github.com/YiCheng0608/stock-lab/issues/1744)） |
| `description` | 說明（更名前後的名稱、併入哪一檔寫在這裡） |
| `entry_key` | 統編、基準日、事件、說明的 SHA-256；同一則在同一個回應出現兩次只存一列（計 `duplicates`） |
| `collected_at`、`raw_payload_id`、`source` | 抓到的時間、raw、`sitca_in2104` |

**怎麼抓**（[`worker.fund_flows`](../backend/worker/fund_flows.py)，命令見 [CLI](ops/CLI.md#現有-worker-cli) 的 `fund-flows`）：

- **IN2201**：先 GET 一次看下拉；每期頁面的年月和要查的不同時先送一個換年月的 POST（回應不存、不寫），再送 AA1 的查詢，回應先存 raw 再讀。
- **回應核對（fail-closed）**：回顯的年月、單選 `rbType`、類型與欄位「標準」要是所查的；每列的類型代號是 AA1；每家公司的「小計」列與最後的「總計」列等於上面各列的加總（規模、申購、買回、受益人數到元／人，單位數每列容許 0.01）；統編不重複；AA1 至少 100 個級別。對不上那一期記 `failed`、不寫任何列，raw 照存；下次 `backfill` 重查。
- **IN2104**：一年一個 POST（所有公司、全部事件，`txtQ_SDate`／`txtQ_EDate` 是那年的 1 月 1 日與 12 月 31 日），核對回顯的起訖日、公司與事件下拉都是所送的；表頭要是那六欄、基準日要在那年之內。一年的列以那次回應為準（新增、更新、刪掉回應裡沒有的）。**一年要在隔年 2 月 1 日（台北）以後抓過才算完成**，之前抓的下次 `backfill` 會再抓：投信在基準日之後才登錄，12 月下旬的事件可能 1 月才出現，只看「年底後抓過」會永遠漏掉它們（PR #1424 review）。查無事件的回應（沒有表、頁面寫「查無」）記 0 則、不算失敗；沒有表也沒有這兩個字的回應仍是失敗。
- **raw**：`raw_payloads.source=sitca`，`format=sitca_in2201_v1`／`sitca_in2104_v1`：頁面原文 `html`，加上期別或年、送出的欄位（不含 hidden）、抓取時間與 `first_seen_at`。`fund-flows reread` 只讀 raw 寫入（0 個請求）。
- **請求**：照 `fund_holdings`：同 host 間隔 3.5 秒，台北 21:15～23:30 與偶數整點前後 10 分鐘等待，連續 3 個請求失敗就停。
- **manifest**：每期、每年各一列 `ingestion_runs`（`run_type=fund_flows`，`request_key` `fund_flows:in2201:AA1:<YYYY-MM>`、`fund_flows:in2104:<YYYY>`），記狀態、raw 與它的 SHA-256、級別數、基金數、規模合計與總計列的規模。

**限制**：

- 只收 AA1，2021-09 起；其他類型、更早的期別沒收（網站不刪舊期，要用時再補）。
- 申購、買回是當月合計，沒有日期；配息不在這兩頁（`IN2213` 只回得到 2022-06 起，暫不收，見[評估過暫不收的來源](#評估過暫不收的來源)）。
- 可得日是保守規則，不是實際上架日：頁面只寫「每月第10個營業日」更新。
- 和 `fund_holdings` 的接法（統編去尾碼＋名稱三步比對）不存成欄，由研究工具做。

### 公司治理評鑑

證交所、櫃買中心每年合辦（證基會執行）的公司治理評鑑結果，[#1430](https://github.com/YiCheng0608/stock-lab/issues/1430) 評估後**已選定**（使用者同意新來源：#1 [7573363626](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7573363626)；研究候選清單 #1314 第 40 項）。只回補進研究 DB 的 `governance_evaluations`（[#1447](https://github.com/YiCheng0608/stock-lab/issues/1447)，命令與實跑見 [RESEARCH_DB](ops/RESEARCH_DB.md#公司治理評鑑1447)）；migration 兩邊同 schema、正式 DB 只建空表，正式 daily 與 scheduler 不抓（[決定 7572806451](https://github.com/YiCheng0608/stock-lab/issues/1430#issuecomment-7572806451)第 1、3 項）。實測見 [#1430 回報](https://github.com/YiCheng0608/stock-lab/issues/1430#issuecomment-7572752599)第 1 節與 #1447 的開發抽樣。

- **使用條件**（#1 7573363626，比照期交所）：只寫本機研究 DB；不散布、畫面不顯示；原 PDF 與頁面不進 repo，測試用自編文字；正式 DB 只建空表、不進排程；Issue、PR 只寫屆別、代號與計數，不貼公司名單。請求：全歷史 17～24 個、同 host 間隔 3.5 秒；之後每年 1～2 個。
- **來源**：`cgc.twse.com.tw`（臺灣證券交易所公司治理中心）是**新 host**，機構是現有的 TWSE。沒有 robots.txt（回首頁 HTML）。評鑑結果沒有登錄在 data.gov.tw 或 OpenAPI；TPEx OpenAPI 的 `tpcgi_constituents`、`tpcgi_reward_index` 只是櫃買公司治理指數的當日成分股與收盤指數。
- **端點**：
  - 歷屆頁：`POST https://cgc.twse.com.tw/evaluationCorp/listCh`，`tab=form1&year=<西元受評年>&_action_listCh=搜尋`，`year` 可選 2014～2023（第 1～10 屆），回該屆與最新兩屆的檔案；不帶參數（POST 或 GET）只列最新兩屆（目前第 11、12 屆），GET 的查詢參數會被忽略。每屆是一個 `<h1>第 N 屆(YYY年)公司治理評鑑</h1>` 加一張表。
  - 表裡「評鑑結果暨評鑑程序說明」那列連到結果 PDF：`GET https://cgc.twse.com.tw/static/<YYYYMMDD>/<id>_<檔名>.pdf`（檔名含中文，要 URL 編碼）。一屆一份，0.3～1.8 MB。
- **欄位**（PDF 的文字層，pypdf `extract_text()` 的一般模式）：從「陸、評鑑結果公布名單」起，上市、上櫃各級距的代號＋簡稱，以代號排序、級距內不分名次；「不列入受評」名單（新掛牌資料不足，以及期間內變更交易方法、停止買賣、終止上市櫃等）；第 5 屆起「柒、…依產業別」另有跨上市櫃的產業與市值分組（金融保險、市值 100 億元以上電子、市值 100 億元以上非金融電子，第 7 屆起加 50～100 億元，第 10 屆起加未達 50 億元），各組自己的級距（前 10%、11～20%、21～40%、41～60%、61～100%；50～100 億元多 6～10%，未達 50 億元是前 1%、2～10%…）。**沒有分數**。
  - 版面兩種：第 1、2 屆級距寫中文（「前百分之六至前百分之二十」），一個標題下分上市、上櫃兩段，家數寫在「以下名單計上市公司 N 家、上櫃公司 M 家」；第 3 屆起一個市場一個級距一個標題，家數在標題裡（「評鑑結果列為 6%至 20%，計 142 家上市公司」，分組寫 `11%~20%` 或 `61~100%`）。
  - 換行只切名稱（`-KY`、`-創` 落到下一行開頭），代號不切；接到前一家名稱後，各屆、各市場、各級距讀出的家數都等於標題（#1447 開發抽樣，12 屆 0 項不符）。#1430 讀少 0～6 家是逐行比對時漏了被切的列。
- **各屆的公布範圍與讀出的家數**（#1447 開發抽樣 2026-12-10，12 份 PDF；之後下市的家數見 RESEARCH_DB 實跑）：

  | 屆（受評年） | PDF 封面 | 路徑日 | 公布範圍 | 受評（上市＋上櫃） | 不列入受評 | 分組列 |
  | --- | --- | --- | --- | --- | --- | ---: |
  | 第 1 屆（2014） | 2015-04-30 | 2015-04-30 | 前 5%、6～20% | 160＋119 | 57＋89 | — |
  | 第 2 屆（2015） | 2016-04-08 | 2016-04-26 | 前 5% 到 36～50% | 412＋312 | 55＋91 | — |
  | 第 3 屆（2016） | 2017-04-14 | 2017-04-14 | 七個級距（前 5%、6～20%、21～35%、36～50%、51～65%、66～80%、81～100%） | 843＋653 | 56＋91 | — |
  | 第 4 屆（2017） | 2018-04-30 | 2018-05-02 | 同上 | 864＋675 | 49＋77 | — |
  | 第 5 屆（2018） | 2019-04-30 | 2019-05-03 | 七級距＋3 組 | 868＋686 | 72＋87 | 364 |
  | 第 6 屆（2019） | 2020-04-30 | 2020-04-30 | 同上 | 901＋699 | 46＋83 | 416 |
  | 第 7 屆（2020） | 2021-04-29 | 2021-05-04 | 七級距＋4 組 | 905＋712 | 52＋79 | 739 |
  | 第 8 屆（2021） | 2022-04-28 | 2022-04-28 | 同上 | 913＋726 | 56＋64 | 814 |
  | 第 9 屆（2022） | 2023-04-27 | 2023-04-27 | 同上 | 928＋734 | 54＋78 | 766 |
  | 第 10 屆（2023） | 2024-04-30 | 2024-04-30 | 七級距＋5 組 | 952＋754 | 48＋67 | 1,706 |
  | 第 11 屆（2024） | 2025-05-07 | 2025-05-07 | 同上 | 976＋773 | 57＋72 | 1,749 |
  | 第 12 屆（2025） | 2026-04-30 | 2026-04-30 | 同上 | 1,009＋801 | 56＋79 | 1,810 |

  第 1、2 屆公布範圍以下的公司**沒有列**，表上以 `published_to_pct`（20、50）標出，不補成最後一級。2026 年起改名「ESG 評鑑」（第 1 屆受評年 2026，結果 2027 年公布），版面可能不同。
- **不是倖存者名單**：每屆是當年的名單，之後下市的公司都在（例 2311、2325、2888）。
- **可得時點**：每年 4 月底到 5 月初公布，查不到當天幾點；PDF 封面日期與 `/static/<日期>/` 路徑日期可能不同（第 2 屆差 18 天、第 7 屆差 5 天）。可得日取兩者較晚的那天**之後**的第一個交易日（研究 DB 的上市日 K，決定第 4 項）。研究 DB `events` 主旨含「治理評鑑」只有 2 則，不能當公布日。
- **授權**：公司治理中心[網站使用條款](https://cgc.twse.com.tw/front/terms1)第七條：網站上所有內容「任何人不得逕自使用、修改、重製、公開播送、改作、散布…若您欲引用或轉載…必須依法先取得…事前書面同意」。沒有直接寫禁止自動化存取，但比 [TWSE 使用條款](#官方來源共同限制)嚴格；使用者同意的條件見上面「使用條件」。
- **限流**：未公開；#1430 的 19 個請求與 #1447 抽樣的 23 個請求（間隔 ≥ 4 秒）都是 200，沒有被擋。
- **成本**：首次 23 個請求（最新頁 1、年份頁 10、PDF 12），約 2 分鐘；raw 約 17 MB（PDF 以 base64 包在 JSON 裡）；約 2.7 萬列。之後每次 1 個請求（最新頁），有新一屆時多 1 個 PDF。

### 產業關聯表

行政院主計總處的產業關聯表（投入產出表），[#1450](https://github.com/YiCheng0608/stock-lab/issues/1450) 評估、使用者同意新來源（#1 [7582403216](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7582403216)）後**已選定**，由 [#1453](https://github.com/YiCheng0608/stock-lab/issues/1453) 回補進研究 DB（研究候選清單 #1314 第 42 項，之後的假設 CS2：上下游產業的報酬領先本產業，Menzly & Ozbas 2010）。migration 兩邊同 schema、正式 DB 只建空表，正式 daily 不抓（[決定 7580581816](https://github.com/YiCheng0608/stock-lab/issues/1450#issuecomment-7580581816)第 1、5 項）。命令、可得日、核對與對照表見 [RESEARCH_DB「產業關聯表」](ops/RESEARCH_DB.md#產業關聯表1453)。

- **使用條件**（#1 7582403216）：只寫本機研究 DB；不散布、畫面不顯示；原檔不進 repo，測試用自編的小表；Issue、PR 只寫年度、表別、部門代碼與計數。
- **授權**（2026-12-10 讀）：`www.stat.gov.tw` 頁尾的[政府網站資料開放宣告](https://www.stat.gov.tw/cp.aspx?n=3164)：網站上的資料與素材採[政府資料開放授權條款－第 1 版](https://data.gov.tw/license)，無償、非專屬、不可撤回，得重製、改作、編輯、公開傳輸或其他利用，無須另行授權；**使用時應註明出處**（行政院主計總處）。不及於專利、商標與機關標誌；須尊重著作人格權、不得惡意變更。條款允許存進資料庫與自動下載。
- **robots.txt**：`www.stat.gov.tw` 對所有 UA 擋 `*Create=1*` 與 `*state=1327FD6AD8DCDA52*`；`ws.dgbas.gov.tw` 沒有 robots.txt。基本表頁、105 與 110 年報告的附錄一、二、年表頁的 105 與 110 年都只連到 `Create=1` 網址，**不請求**（[決定 7583091510](https://github.com/YiCheng0608/stock-lab/issues/1453#issuecomment-7583091510)：本專案照 robots.txt 決定能不能自動抓）。
- **來源**：主計總處是**新機構**。
  - 年表：[統計表—年表](https://www.stat.gov.tw/News_Content.aspx?n=2781&s=232821)，每個表有 xls／xlsx 與 ODF（`.ods`）兩種，回補讀 ods（標準函式庫讀得到，不加依賴）。95～104 年是「購買者交易表」（52 個產品 × 63 個產業）；106～109、111～113 年是「供給表」與「購買者價格使用表」（63 × 63）。105、110 年是基本表年，年表頁只連 `Create=1` 頁，沒有年表檔。延長表 98 年起停編。
  - 基本表：`Create=1` 頁拿不到，改用主計總處的 [XML 網址索引](https://ws.dgbas.gov.tw/001/Upload/461/relfile/11525/230202/iotablesxmlurl.csv)（data.gov.tw 資料集 [44213](https://data.gov.tw/dataset/44213)「產業關聯統計XML網址連結」，各表也各有資料集，例如 173569）。XML 檔在 `ws.dgbas.gov.tw`，一格一個 `<OBS>`（`INPUT_IO` 是列、`OUTPUT_IO` 是欄，各為 `<代碼>_<名稱>`，`ItemValue` 是值），沒有寫單位。回補收 14 個（固定清單在 [`io_tables.py`](../backend/worker/io_tables.py) 的 `BASIC_FILES`）：100 年 52 與 166 部門、105 年 63 與 164 部門、110 年 63 與 163 部門的購買者價格交易表（產品對產品），以及 105、110 年 63 部門與細部門的供給表、購買者價格使用表（產品對產業）。100 年沒有產品對產業的表。細部門數照原表：100 年 166、105 年 164、110 年 163。
  - 編製報告：[編製報告列表](https://www.stat.gov.tw/News.aspx?n=3104&sms=11078)，封面「中華民國 104 年 1 月」（100 年）、「109 年 1 月」（105 年）、「114 年 1 月」（110 年）。
- **部門**：年表的產業是 63 個（代碼 `AA`～`SC`），電子只有「電子零組件製造業」（`CR`）與「電腦、電子產品及光學製品製造業」（`CS`）兩個；細部門的基本表分得開印刷電路板、液晶面板等，但每 5 年一版、落後約 3 年。
- **對研究 DB 的產業分類**（[INDUSTRY_CLASSIFICATION](INDUSTRY_CLASSIFICATION.md)）是多對多，人工對照表放研究設定 [`tools/research/io_sector_map.json`](../tools/research/io_sector_map.json)，規則見 RESEARCH_DB。電子產業碼 24～31 在 63 部門裡只落在 `CR`、`CS`（29 電子通路在批發 `GA`、30 資訊服務在 `JC`），訊號可能和[策略證據](spec/evidence.md)第三輪 M1 的本產業強弱分不太開，登記時要寫明。
- **可得時點**（決定第 6 項）：基本表取報告封面月份的次月第一個交易日（95 年基本表報告封面「中華民國 99 年 1 月編印」，只用來限它的年表）。年表在主計總處的發布行事曆查不到，檔案的 `Last-Modified`（只有部分檔有）不晚於「年度＋2 年的 12-31」時當發布日，否則用該保守日並標 `conservative`。`Last-Modified` 較晚的**推定**是重新上架、不是首次發布：95～99 年 5 個 ods 都是 2015-04-20 同一小時內，106、107 年供給表是同一個 2021-01-12 08:53:22；但分不出來，所以不當發布日，manifest 照記 `file_date`，研究登記時可拿它當較嚴的敏感度檢查。不論哪種，年表的日期都不早於它所依據的基本表報告封面月份月底（`base_report_cover`，PR #1455 review）。
- **成本**：年表 24 個 ods＋基本表 14 個 XML＋年表頁 1 頁，約 39 個請求；之後每年 2～3 個。

### 專利公報

經濟部智慧財產局（TIPO）的專利公告公報開放資料，[#1450](https://github.com/YiCheng0608/stock-lab/issues/1450) 評估後**已選定**（使用者同意 #1 [7582403216](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7582403216)），由 [#1522](https://github.com/YiCheng0608/stock-lab/issues/1522) 回補進研究 DB 的 `patent_grants`（命令、名稱對照與限制見 [RESEARCH_DB「專利公報」](ops/RESEARCH_DB.md#專利公報1522)；研究候選清單 #1314 第 43 項，之後的假設 PT1：創新效率，Hirshleifer, Hsu & Li 2013）。只回補進研究 DB，migration 兩邊同 schema、正式 DB 只建空表，正式 daily 不抓（[決定 7580581816](https://github.com/YiCheng0608/stock-lab/issues/1450#issuecomment-7580581816)第 1、5 項）。實測見 [#1450 回報](https://github.com/YiCheng0608/stock-lab/issues/1450#issuecomment-7580317417)第 1 節。

- **來源**：智慧局是**新機構**。
  - 最新一期：`GET https://cloud.tipo.gov.tw/S220/opdata/api/gazettes/P01`（data.gov.tw [15972](https://data.gov.tw/dataset/15972)），沒有卷期參數。
  - 歷史：`ftps://ftp.tipo.gov.tw/`（隱式 TLS、port 990，匿名、不用帳密；[下載軟體操作說明](https://cloud.tipo.gov.tw/S220/opdata/api/information/file/ftp-download-instruction)第 14 頁）。2013～2017（卷 40～44）在 `/ftp/PatentIsuRegSpecXMLB_<卷期>/`，2018 起在 `/PatentIsuRegSpecXMLB/<民國年>/PatentIsuRegSpecXMLB_<卷期>/`；每期有 `patent.xml`、`index.xml`、`index_all.xml`、`patent.dtd`。2012 以前只有回溯資料 `/gtxt/<卷期>/`，一案一個文字檔（2010 第 37 卷第 1 期 1,267 檔），回補不用。
  - API（`cloud.tipo.gov.tw/S220/opdata/detail/API02` 等）要申請驗證碼，不用。`PatentRightsI/D/M`（專利權狀態）是一案一檔、內容是現在的狀態（檔案到 2026 年還在重寫），不是當時的；`PatentApplI` 沒有申請人名稱。
- **欄位**（`patent.xml`，DTD `A103.1.0`）：卷、期、種類（`B` 發明、`U` 新型、`S` 設計）、證書號、公告日、申請號與申請日、IPC 主分類與副分類、申請人中英文名稱與國別、發明人、代理人、摘要、申請專利範圍。**沒有統一編號**。引證：`refs/ref`（被引專利的國別與號碼，**沒有被引專利的 IPC**）與 `orefs/oref`（非專利文獻）；不是每案都有這兩個元素（2016-06-01 期 2,552 件裡 1,778 件有 `refs`、109 件有 `orefs`）。
  - **`index.xml` 不夠用**（#1522 [回報 7631754471](https://github.com/YiCheng0608/stock-lab/issues/1522#issuecomment-7631754471)，2026-12-12 抓 2016-06-01 期 1 個請求）：件數同 `patent.xml`，有卷期、證書號、申請號、IPC、申請人中英文名與國別，但**沒有公告日、申請日、種類代碼與引證**，大小也只少約三分之一（21.4 MB 對 32.5 MB），所以抓 `patent.xml`（[決定 7631951729](https://github.com/YiCheng0608/stock-lab/issues/1522#issuecomment-7631951729)）。
- **對到上市櫃公司**：只能用名稱。子公司名義（立錡對聯發科、中光電智能機器人對中光電）、改名（神基科技）、下市公司（研究 DB 只有簡稱）都要人工名稱對照表；子公司另欄標、不併入母公司。2016-06-01 期 2,552 件、台灣申請人 1,548 件、對到今天的上市櫃全名 445 件／134 家；2026-12-01 期 2,017 件、423 件／140 家。
- **不是倖存者名單**：公報是當期的全部核准案；下市公司以簡稱前綴試配 2016-06-01 期有 18 檔（含誤配），回補單要補當時的全名。
- **可得時點**：每月 1、11、21 日公告（一年 36 期）；檔案時間是公告日次日（2016-06-01 期 2016-06-02），查不到幾點；`patent.xml` 會重產（2023-06-01 期是 2026-06-09）。可得日取公告日之後第 2 個交易日（決定第 6 項）。
- **授權**：政府資料開放授權條款第1版、免費（data.gov.tw 15972），FTP 沒有另外的條款；使用者同意的條件建議同[產業關聯表](#產業關聯表)。智慧局另有付費的原始資料訂購，不用。
- **TLS**（決定第 3 項）：FTPS 的憑證鏈到「TWCA CYBER Root CA G3」，不在 OpenSSL 與 macOS 系統的信任清單。另帶這張根憑證、只給 `ftp.tipo.gov.tw` 用（[`backend/worker/certs/twca_cyber_root_ca_g3.pem`](../backend/worker/certs/twca_cyber_root_ca_g3.pem)，`worker.sources.HOST_CA_FILES`），其他 host 照原本的信任清單，不關掉驗證。取得網址 `https://sslserver.twca.com.tw/cacert/cyber_rootg3_2026.crt`，SHA-256 `6E:63:06:8C:8A:6B:42:2E:FF:A1:59:E9:83:A1:A6:82:44:38:48:EF:83:86:FE:E4:50:4A:AC:56:08:99:82:41`（憑證檔頭與 `test_patent_gazette` 都核對）。
  - **有效期限 2026-10-31～2036-10-31（UTC）**，到期前要換新的檔、改檔頭與測試的 SHA-256。
  - 這張 G3 是舊的「TWCA CYBER Root CA」交叉簽發的，不是自簽：只給這個 host 的 context 開 `VERIFY_X509_PARTIAL_CHAIN`，把它當信任錨（憑證鏈與主機名稱照樣驗）。
- **完整性**（#1522 [決定 7631951729](https://github.com/YiCheng0608/stock-lab/issues/1522#issuecomment-7631951729)）：伺服器傳完一個完整的檔有時回 `426`（2026-12-12 實測），所以收到的位元組數等於 `SIZE` 回的大小才算完整，回應碼照記、不當依據；大小不符算失敗，不存 raw、不解析，下次重跑再抓。
- **限流與成本**：未公開；FTPS 實測約 240 KB/s，一期 23～33 MB、約 2 分鐘。2013 起約 500 期，約 17 小時、raw 約 14 GB，gzip 存研究 volume（估 1.5～2 GB）；每批開始前量主機可用空間，低於 5 GiB 就停下回報、不刪別的東西（決定第 4 項）。存法：新表 `patent_grants`（一期、一件、一位申請人一列，只存申請人有台灣的案）。

### 商標公報

經濟部智慧財產局（TIPO）的商標註冊案公報開放資料，[#1549](https://github.com/YiCheng0608/stock-lab/issues/1549) 評估後**已選定**：智慧局已是來源（[專利公報](#專利公報)），商標是同機構的新用途，使用者 2026-12-22 同意（#1 [7941424857](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7941424857) 第 3 點）。只回補研究 DB（[#1748](https://github.com/YiCheng0608/stock-lab/issues/1748)，命令、欄位與限制見 [RESEARCH_DB](ops/RESEARCH_DB.md#商標公報1748)），migration 兩邊同 schema、正式 DB 只建空表、不進排程（[決定 7645027679](https://github.com/YiCheng0608/stock-lab/issues/1549#issuecomment-7645027679) 第 1、5 項）。實測見 [#1549 回報 7644961006](https://github.com/YiCheng0608/stock-lab/issues/1549#issuecomment-7644961006)；FTP 抽樣見[回報 7664938125](https://github.com/YiCheng0608/stock-lab/issues/1549#issuecomment-7664938125)（2026-12-13，`ftp.tipo.gov.tw` 同一個連線 15 個命令，間隔 3.6 秒）。

- **使用條件**（使用者的同意）：只寫本機研究 DB；不散布、畫面不顯示；原檔不進 repo；個人權利人只計數、不寫列；Issue、PR 只寫期別、年度與計數。
- **來源**：只用商標註冊案公報（1 卷期 1 XML，`TrademarkRegXMLB`），每期只抓 `RegContent.xml`，不抓圖檔與聲音（每期目錄 30～800 MB 幾乎都是圖）。
  - 期別清單：`GET https://cloud.tipo.gov.tw/S220/opdata/api/opendata/bulletin/detail?openDataSetDirName=TrademarkRegXMLB`，1 個請求列出全部期的卷期、FTP 路徑、目錄大小與更新日；不用排期數、不用 `NLST`。
  - 歷史：`ftps://ftp.tipo.gov.tw/`（同專利：隱式 TLS、port 990、匿名）。2011～2017（卷 38～44）在 `/ftp/TrademarkRegXMLB_<卷期>/`，2018 起在 `/TrademarkRegXMLB/<民國年>/TrademarkRegXMLB_<卷期>/`；卷期是 6 位數（前 3 位卷、後 3 位期，例 `053023`）。
  - 最新一期：`GET https://cloud.tipo.gov.tw/S220/opdata/api/gazettes/T02`（data.gov.tw [15975](https://data.gov.tw/dataset/15975)），回 `RegContent.xml`，沒有卷期參數。漏一期就補不回，回補與續抓走 FTP。
  - 不用的：1 案 1 XML（`TrademarkRegXMLA`，內容同上）；異動公報（`TrademarkModXMLB`，延展、移轉、授權、質權、撤銷／廢止等 29 種，沒有異議、評定；決定第 6 項，之後有假設要用再開）；`TmarkRights`、`TmarkAppl` 是一案一檔的**現在狀態**快照，不是當時的，申請案查不到何時公開；Web API（`cloud.tipo.gov.tw/S220/opdataapi/api/<名稱>?tk=`）要申請 `tk`，不用（data.gov.tw 30117、41664 下載網址裡的 `tk` 是別人申請的，也不用）。
- **欄位**（`RegContent.xml`，[DTD 說明](https://cloud.tipo.gov.tw/S220/opdata/api/file/dtd/DTD_Trademark)）：申請案號、註冊號、商標名稱、圖樣描述、申請日、審查人員、優先權日、權利期間起訖（`SDate`＝註冊公告日）、商標種類、是否服務標章、代理人、尼斯類別與商品名稱（可多類）、商標權人中英文名稱與地址（台灣只到縣市、外國只到國別）。**沒有統一編號、沒有國別代碼**：台灣與否看地址是不是台灣的縣市（偶爾只寫縣轄市，例「彰化市」；三期抽樣有 4～21 位權利人地址空白，不當台灣）。檔內沒有卷期欄，卷期從目錄名取；根元素的 `total-count` 是件數。
- **個人權利人**（決定第 3 項）：權利人有不少是自然人。名稱不以公司字尾結尾的只計數、不寫列（註冊號也不存），字尾規則見 [RESEARCH_DB](ops/RESEARCH_DB.md#商標公報1748)。raw 是原檔，含全部名稱，只在研究 volume。
- **對到上市櫃公司**：只能用名稱，和專利共用 `name_map.json`（內容與比對規則見 [RESEARCH_DB「專利公報」](ops/RESEARCH_DB.md#專利公報1522)），商標才有的手動項目加進同一份手動檔（決定第 4 項）。2026-12-01 期（卷 53 第 23 期）3,282 件、台灣權利人 2,504 件，對到今天的上市櫃全名 182 件／38 家，另 15 件只對到子公司（9 家母公司）；件數集中（1 家占 79 件）。2014-06-01 期（卷 41 第 11 期）3,157 件、台灣權利人 2,226 件，對到 127 件／37 家，另 66 件只對到子公司（20 家母公司）；2018-06-01 期（卷 45 第 11 期）2,906 件、台灣權利人 2,106 件，對到 129 件／44 家，另 43 件只對到子公司（18 家母公司）；兩期件數最多的是同一家（24／127、42／129）。只對今天的全名，改名與下市的公司不算，早年的數字是下限。拿下市代號的舊簡稱比權利人全名的開頭會撞名（2014 期 4 家有 1 家、2018 期 1 家就是），舊公司只用 `name_map.json` 的全名對。
- **不是倖存者名單**：公報是當期全部核准註冊案，之後撤銷、廢止或移轉的照樣在當期的檔裡。下市公司要用當時的全名，XBRL 整包 2013Q1 起才有，2011-09～2012 的期之後下市的公司對不到，研究從 2013 年起用。
- **可得時點**：公報每月 1、16 日出刊（一年 24 期）；開放資料「每月 2 日、18 日更新」。2015 年起 287 期的目錄日期減公告日：1～2 天 251 期，其餘多是後來重產（卷 49、50 有 15 期的目錄日期在 2023-07～09）；目錄日期是最後一次重產的日子，抓到的是伺服器當時的版本；`RegContent.xml` 的 `MDTM` 也是如此，2014-06-01 期是 2014-08-08 10:40（事後上架），2018-06-01 期是 2018-06-01 17:15（沒標時區，可能是 UTC）。2011-09～2014-07 的期是 2014-08-08／09 一次上架，2014-08-17 起逐期上架。查不到幾點。可得日取**公告日之後第 2 個交易日**（同專利）。
- **授權**：data.gov.tw 15975（註冊公報）、15979（異動公報）都是政府資料開放授權條款第1版、免費；FTP 沒有另外的條款（同專利）。robots.txt：`cloud.tipo.gov.tw` 沒有（404）。
- **TLS 與完整性**：同一個 FTP host，沿用專利的 TWCA 根憑證（`worker.sources.HOST_CA_FILES`）與「收到的位元組數等於 `SIZE` 才算完整」（`426` 不當依據）；2026-12-13 抽樣兩期驗證通過，`RETR` 都回 226、收到的位元組數等於 `SIZE`。
- **限流與成本**：未公開。全歷史 2011-09 起約 367 期，每期 `SIZE`、`MDTM`、`RETR` 3 個請求，加連線約 1,150 個；`RegContent.xml` 2014、2018、2026 三期 5.51～6.55 MB（DTD 相同），實測 235～240 KB/s、一期傳輸約 24 秒，加間隔一期約 35 秒，全歷史約 3.6 小時、raw 約 2.2 GB，gzip 約 300 MB。之後每月 2 期。存在 `trademark_registrations`（一期、一件、一位公司權利人一列，只存權利人有台灣地址的案）。
- **全國件數**（只拿來核對）：data.gov.tw [6436](https://data.gov.tw/dataset/6436)「商標案件數量統計」`https://tiponet.tipo.gov.tw/datagov/tm/003-102-001.csv`（cp950，2008-01 起每月公告註冊件數，本國人／外國人）；本國人每期約 1,500（2011）～2,500（2024）件。

### 美國專利（PatentsView）

美國專利商標局（USPTO）PatentsView 的核准專利整批表，[#1641](https://github.com/YiCheng0608/stock-lab/issues/1641) 評估後**已選定**（使用者同意 #1 [7941424857](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7941424857) 第 3 點），由 [#1747](https://github.com/YiCheng0608/stock-lab/issues/1747) 回補進研究 DB 的 `us_patents` 等四張表（命令、可得日與限制見 [RESEARCH_DB「美國專利」](ops/RESEARCH_DB.md#美國專利1747)）。只回補研究 DB（研究候選清單 #1314 第 94 項；之後的假設：專利原創性，Hirshleifer, Hsu & Li 2018，與第 95 項技術連結動能），migration 兩邊同 schema、正式 DB 只建空表、不進排程（[決定 7839132690](https://github.com/YiCheng0608/stock-lab/issues/1641#issuecomment-7839132690)第 1、6 項）。實測見 [#1641 回報 7838978514](https://github.com/YiCheng0608/stock-lab/issues/1641#issuecomment-7838978514)（2026-12-18，curl 18 個請求、下載 160.5 MB，`zenodo.org` 間隔 ≥ 3.6 秒）。

- **使用條件**（#1 7941424857，比照[專利公報](#專利公報)）：只寫本機研究 DB；不散布、畫面不顯示；原檔不進 repo；Issue、PR 只寫年度與計數。
- **來源**：只用 Zenodo [record 15783125](https://zenodo.org/records/15783125)（DOI 10.5281/zenodo.15783125，「Final release of PatentsView metadata, pre-grant and granted (12/31/2024)」，2025-07-01 上架）：`GET https://zenodo.org/api/records/15783125/files/<檔名>/content`，免帳號，支援 Range。`creators` 寫 USPTO，但上架者是 Zenodo 使用者，不是 USPTO 官方帳號；內容是官方最終版。只有這一版，**凍結到 2024-12-31**，舊的季版沒有公開保存。
  - 不用的（2026-12-18 實測）：
    - **USPTO Open Data Portal（ODP）**：PatentsView 2026-03-20 起併入 `data.uspto.gov/bulkdata/datasets/pvgpatdis` 等資料集，USPTO 頁面寫明要 **MyUSPTO 帳號**；API `api.uspto.gov/api/v1/datasets/products/<id>` 不帶金鑰回 `403`。帳號現在不申請，等有假設通過、要前瞻監測時再問（決定第 2 項）。
    - 已停用：舊下載頁 `patentsview.org/download/…` 轉到 ODP；舊檔 `s3.amazonaws.com/data.patentsview.org` 回 `403`；`bulkdata.uspto.gov` 沒有 DNS；USPTO PTMT 統計頁（`www.uspto.gov/web/offices/ac/ido/oeip/taf/…`）`404`。
    - 要帳號的：Google Patents Public Data（BigQuery）、Lens.org、EPO OPS。
- **要用的表**（zip，皆 TSV）：`g_patent`（223,192,856 bytes：核准日、類型、週檔名）、`g_assignee_disambiguated`（346,950,350 bytes：消歧後的權利人 ID（UUID）、名稱、類型、`location_id`）、`g_location_disambiguated`（2,602,985 bytes：國別 `disambig_country`）、`g_us_patent_citation`（2,156,504,596 bytes：美國專利之間的引證，145,878,465 列，依 `patent_id` 排序）、`g_cpc_current`（485,195,636 bytes）、`g_cpc_at_issue`（321,099,326 bytes，只用來量重新分類的比例；收下的專利裡 2013 年核准的才開始有，2015 年起才完整）。類別用 CPC 小類；`g_uspc_at_issue` 不用：2015 年起不給發明專利，撐不起 2013～2024 一致的口徑（決定第 3 項）。合計 3,535,545,749 bytes（約 3.5 GB）、7 個請求（檔案清單 `GET /api/records/15783125/files` 1 個，取大小與 MD5；檔案 6 個），2026-12-22～23 實抓下載共約 2.2 小時（大檔約 350～520 KB/s），另加避開時段的等待；大小與 MD5 都等於 record。
- **對到上市櫃公司**：沒有統一編號，研究 DB 也沒有公司英文名欄。用 `patent_grants` 已對到上市櫃（本身或子公司）的智慧局**英文申請人名**當橋，正規化（大寫、去標點與空白、去尾端 CO／LTD／CORP／INC 等）後整串相同才算對到，另產 `us_name_map.json`（以 `name_map.json` 與 `patent_grants` 為輸入，手動項目放同一份手動檔的另一段；決定第 5 項）。2026-12-18 以 `g_assignee_disambiguated` 開頭約 12% 的隨機樣本量：2008、2015、2019、2022 核准年國別 TW 的權利人列 64～73% 對到上市櫃本身，推估每年約 140～210 家（下限）；隨機抽 25 個對到的名稱 25 個都對。**限制**：2013 年以前下市的公司沒有英文名（也沒有 XBRL 的當時全名），研究從 2013 年起用；只在美國申請、英文名和智慧局寫法不同的對不到。
- **不是倖存者名單**：PatentsView 是全部核准案，下市公司的專利也在；倖存者偏差只來自名稱對照。
- **可得時點**：USPTO 每週二公告（`g_patent.filename` 是當週的 `ipgYYMMDD.xml`），美東週二是台北週二晚上；可得日取**核准日之後第 2 個交易日**（同專利公報）。核准日、本案引用了誰、`*_at_issue` 是核准時就固定的值；消歧後的權利人 ID 與名稱、國別、`g_cpc_current` 是 2024-12 那版的**現在的值**。被引次數可還原到 T：只數引用方核准日 ≤ T 的引證。
- **智慧局引證對 USPTO**：[專利公報](#專利公報)的 `refs/ref` 裡美國核准專利的號碼去掉前導 0 就是 PatentsView 的 `patent_id`（三期抽樣，1976 年以後的發明專利 516／519 件對到）；但台灣專利的引證只有約一成是美國核准專利，多數是 TW、CN、JP，對不回技術類別，所以原創性要用公司在**美國**的專利算。
- **授權**：record 的 `license` 是 CC BY 4.0（PatentsView 原本的標示也是，引用寫「U.S. Patent and Trademark Office. "Data Download Tables." PatentsView.」）。robots.txt：`zenodo.org` 允許 `/api/records/*/files`、擋 `/api` 其他路徑，`Crawl-delay: 10`；`patentsview.org` 是 `Content-Signal: search=yes,ai-train=no,use=reference`、`Allow: /`。
- **存法**（決定第 4 項）：不留 zip，manifest 記 DOI、record id、檔名、大小、SHA-256 與下載時間（record 是固定 DOI，可重下）。串流讀 zip、不解壓到磁碟（引證表解壓約 11 GB），只留國別 TW 或名稱對到上市櫃的專利（235,239 件）、它們的 backward 引證與被引專利的類別、引用它們的 forward 引證；四張表共 4,452,562 列。缺值留空、不補零，不和 `patent_grants` 的智慧局引證混在一起。

### 外銷訂單與工業生產指數

經濟部統計處的外銷訂單與工業生產指數開放資料，[#1458](https://github.com/YiCheng0608/stock-lab/issues/1458) 評估後**已選定**（使用者同意 #1 [7941424857](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7941424857) 第 3 點），由 [#1776](https://github.com/YiCheng0608/stock-lab/issues/1776) 回補進研究 DB 的 `industry_macro_monthly`（命令、可得日與限制見 [RESEARCH_DB「產業月數列與國家 ETF」](ops/RESEARCH_DB.md#產業月數列與國家-etf1776)；研究候選清單 #1314 第 50 項，之後的假設：產業訂單或出口的意外變動慢慢反映到產業股價，機制同 Hong, Torous & Valkanov 2007，沒有找到外銷訂單預測產業報酬的實證文獻，和[產業關聯表](#產業關聯表)的 CS2 同屬「產業資訊擴散慢」）。只回補進研究 DB，migration 兩邊同 schema、正式 DB 只建空表，正式 daily 不抓（[決定 7591638840](https://github.com/YiCheng0608/stock-lab/issues/1458#issuecomment-7591638840)第 1、2 項）。實測見 [#1458 回報 7591263387](https://github.com/YiCheng0608/stock-lab/issues/1458#issuecomment-7591263387)第 ④ 節。

- **來源**：經濟部統計處是**新機構**（經濟部的其他署另見[評估過暫不收的來源](#評估過暫不收的來源)）。CSV 都在 `https://service.moea.gov.tw/EE520/opendata/`，一個檔就是全部歷史，沒有日期參數：
  - 外銷訂單總額 `b.csv`（data.gov.tw [6845](https://data.gov.tw/dataset/6845)）：美元與新臺幣兩欄，1984-01～最新月。
  - 11 類貨品各一個檔（`經濟部統計處_外銷訂單_<貨品>.csv`；檔名以 data.gov.tw 登記的為準，運輸工具是 `統計處外銷訂單_運輸工具.csv`）：資訊與通信產品（[16361](https://data.gov.tw/dataset/16361)）、電子（[16362](https://data.gov.tw/dataset/16362)）、光學器材（88817）、基本金屬（88815）、塑橡膠（62443）、化學品（62442）、機械（88816）、電機（162492）、紡織（124177）、運輸工具（173802）、礦產品（101461）。
  - 按地區（[101580](https://data.gov.tw/dataset/101580)）：美國、日本、中國大陸及香港、東協、歐洲、其他；海外生產比（62445，按貨品 11 類加總計與其他，1999-01 起）。
  - 工業生產指數 `d.csv`（[6607](https://data.gov.tw/dataset/6607)，8.5 MB）：236 個行業代碼，細到 4 碼（例 2611 積體電路、2630 印刷電路板），基期 110 年＝100，1982-01（07101）起，各行業起點不同；鍊鋁業（2421）來源沒有 1983～1985 年的列。
  - 欄位：統計項目、貨品別或行業代碼、資料期（民國年月 `YYYMM`）、統計值、計量單位。
- **授權**：各資料集頁的「政府資料開放授權條款－第 1 版」（[條款](https://data.gov.tw/license)）：免費，可重製、改作、公開傳輸，要註明出處。`service.moea.gov.tw` 沒有 robots.txt（404）；`www.moea.gov.tw` 的 robots.txt 只擋 `/MNS_OLD/`。使用條件：只寫本機研究 DB、不散布、畫面不顯示、原檔不進 repo。統計處的查詢網頁（`EE520/investigate/`）與 `www.moea.gov.tw` 的新聞稿頁擋自動請求（2026-12-23 都回 Cloudflare 403），不抓。
- **可得日**（決定第 4 項）：統計處的[外銷訂單調查說明](https://www.moea.gov.tw/Mns/dos/content/Content.aspx?menu_id=6805)寫「資料月次月 20～23 日」發布，2015 年的新聞稿是 16:00；發布日曆要 JS，沒有查到每月的日子。遇週末會延到下一個工作日，遇農曆年假會延到假後。所以外銷訂單、海外生產比與工業生產指數用「那一天之後的第一個交易日」，當天不算（[決定 7968711194](https://github.com/YiCheng0608/stock-lab/issues/1776#issuecomment-7968711194)）：資料月 2～11 月是**次月最後一天**，1 月是 **3 月 10 日**，12 月是 **2 月 10 日**。

  2026-12-23 用新聞的日期抽查（日期取自搜尋結果的摘要、標題與網址，沒有打開原文）。原本訂的「1 月以外都是次月最後一天」在 2022-12 不成立，所以 12 月另訂：

  | 資料月 | 外銷訂單公布 | 工業生產公布 | 規則的那一天 |
  | --- | --- | --- | --- |
  | 2007-01 | 沒有查到 | 沒有查到 | 2007-03-10 |
  | 2010-01 | [2010-02-25](https://www.chinatimes.com/newspapers/20100226000476-260102)（隔天見報，推得） | 同左 | 2010-03-10 |
  | 2015-01 | [2015-03-03](https://www.ctee.com.tw/news/20150304700001-439901) | 沒有查到 | 2015-03-10 |
  | 2018-01 | [2018-03-01](https://cdnfinance.technews.tw/2018/03/01/taiwan-january-export-order/) | [2018-03-05](https://www.chinatimes.com/realtimenews/20180305002745-260410) | 2018-03-10 |
  | 2011-12 | 沒有查到 | 沒有查到 | 2012-02-10 |
  | 2016-12 | [2017-01-20](https://www.chinatimes.com/realtimenews/20170120004534-260511) | 沒有查到 | 2017-02-10 |
  | 2019-12 | [2020-01-20](https://news.pts.org.tw/article/463636) | 沒有查到 | 2020-02-10 |
  | 2022-12 | [2023-01-31](https://www.ctee.com.tw/news/20230131700688-430104) | [2023-02-01](https://www.ctee.com.tw/news/20230201700642-430104) | 2023-02-10 |

  2007-01 與 2011-12 這兩個月沒有查到公布日。
- **只有最新版**：CSV 是修正後的值，沒有當時公布的版本。方向見 RESEARCH_DB 的限制；登記用到這些數列的研究輪要列為限制，並寫明對結果可能偏向哪一邊。每月重抓、存版本要等研究有結果再加。
- **對到產業**：11 類貨品經 [`export_order_sector_map.json`](../tools/research/export_order_sector_map.json) 與 #1453 的 [`io_sector_map.json`](../tools/research/io_sector_map.json) 對到 TWSE 產業代碼：完全對到 13 個（03、05、06、10、11、12、21、24～28、31），部分對到 3 個（04、22、23）。完全對到的產業成分股 2013-12-31 936 檔（之後下市 95）、2016-12-30 985（77）、2023-12-29 1,061（17）；產業成分表從 2013-01 起。
- **成本**：外銷訂單約 14 個檔（< 3 MB）、工業生產 1 個（約 8.5 MB）；之後每月同樣的數量。

### 財政部進出口貿易統計

財政部統計處的進出口貿易值，評估、狀態與使用條件同[外銷訂單與工業生產指數](#外銷訂單與工業生產指數)：**已選定**（#1 [7941424857](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7941424857) 第 3 點，#1314 第 50 項），同一張回補單。

- **來源**：財政部統計處是**新機構**。統計資料庫查詢 `GET https://web02.mof.gov.tw/njswww/webMain.aspx?sys=220&ym=9000&kind=21&type=4&funid=<表>&cycle=41&outmode=12&compmode=00&outkind=1&fld0=1&codlst0=<欄位選擇字串>&utf=1`，`outmode=12` 回 CSV，`ym` 是起始年月（民國）：
  - 出口值按主要貨品（`funid=i8121`，data.gov.tw [8380](https://data.gov.tw/dataset/8380)）：24 欄，含電子零組件、機械、資通與視聽產品、塑膠、基本金屬，2001-01～2026-11（12-10 已有 11 月）。這個資料集**只有出口**，登記的欄位沒有礦產品、化學品與運輸工具，要用 HS 類補。
  - 進口值按主要貨品（`funid=i8122`，[8381](https://data.gov.tw/dataset/8381)）：20 欄，起訖相同。
  - 按 HS 21 類（`funid=i8141`，[8383](https://data.gov.tw/dataset/8383)）：登記的字串（`codlst0=11&codspc1=0`）只回總計；改成 `codlst0=11&codlst1=<130 個 1>`，一次回出口與進口各 119 欄（總計、21 類、96 章與其他），單位千美元。研究 DB 只收總計與 21 類，章留在 raw。
  - 另有 HS × 主要國別（[28573](https://data.gov.tw/dataset/28573)）、按國別（[15392](https://data.gov.tw/dataset/15392)）、對各國出口按主要貨品（28536～28541），不抓。
  - 表裡另有年合計列（「90年」）與當年累計列（「115年 (1~11月)」），不是月份，不收；`－` 是沒有數值，存空值。
- **授權**：同上，data.gov.tw 資料集頁的政府資料開放授權條款第 1 版。`web02.mof.gov.tw` 沒有 robots.txt（回錯誤頁）。
- **可得日**（決定第 4 項）：確切發布時刻沒有查，用**資料月次月 15 日之後的第一個交易日**；1 月資料改用 **2 月最後一天**之後的第一個交易日（[決定 7968711194](https://github.com/YiCheng0608/stock-lab/issues/1776#issuecomment-7968711194)；2016-01 依新聞摘要是 2 月 15 日公布，原規則沒有餘裕）。只有最新版，限制同上一節。
- **成本**：2～4 個請求，< 1 MB；之後每月同樣的數量。

### 職類別薪資調查

勞動部的職類別薪資調查（中行業 × 職類的受僱員工人數與薪資），[#1483](https://github.com/YiCheng0608/stock-lab/issues/1483) 評估、使用者同意新來源（#1 [7605412766](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7605412766)，統籌代寫的決定 [7606238098](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7606238098)）後**已選定**，由 [#1487](https://github.com/YiCheng0608/stock-lab/issues/1487) 回補進研究 DB（研究候選清單 #1314 第 57 項，之後的假設 OC1：產業的勞動流動性，Donangelo 2014）。migration 兩邊同 schema、正式 DB 只建空表、不進排程（[決定 7605420726](https://github.com/YiCheng0608/stock-lab/issues/1483#issuecomment-7605420726)第 1～3 項）。命令、核對、斷點、可得日與對照表見 [RESEARCH_DB「職類別薪資調查」](ops/RESEARCH_DB.md#職類別薪資調查1487)。

- **使用條件**（#1 7606238098，比照產業關聯表）：只寫本機研究 DB；不散布、畫面不顯示；原檔不進 repo，測試用自編的小表；Issue、PR 只寫年度、表別、行業與職類代碼與計數。
- **來源**：勞動部統計處是**新機構**。每年 7 月為資料時期，對象是工業及服務業的事業單位，受僱人數是抽樣推估值。回補只請求 `statdb.mol.gov.tw`：
  - **一表一檔**（99～108、110 年）：`GET https://statdb.mol.gov.tw/html/svy<YY>/<YY><調查號><表號三碼>.xls`，108 年是 `.xlsx`。調查號 99、100 年是 50，101 年 39，102 年起 35（例 `svy99/9950005.xls`、`svy01/0139005.xls`、`svy06/0635005.xls`、`svy08/0835005.xlsx`、`svy10/1035005.xls`）。回補收表 1「各業受僱員工人數－按職類分」（中行業 × 7 大職類）與表 4～20「各業受僱員工人數、平均每人月薪資－按職類別分」（一個大行業一表：欄是該大行業的總計與各中行業，列是總計、大職類與細職類）。102～105 年的索引頁回 403，檔照同一規則都在（[#1487 回報 7606368510](https://github.com/YiCheng0608/stock-lab/issues/1487#issuecomment-7606368510)）。
  - **報告 PDF**（109、111～114 年，沒有分表檔）：`…/html/svy09/0935all.pdf`、`…/html/svy11/1135all.pdf`、`…/html/s3/svy<YY>/<YY>35all.pdf`（112～114 年）。同一組表在「統計表」那頁之後；112～114 年的 xls／xlsx 照同一規則都是 403。113、114 年的報告每頁放兩份、各裁一半，有些表一字一段；抽字依位置與裁切範圍，見 RESEARCH_DB。
  - **動態查詢** `pswst.mol.gov.tw` 只到大行業、**Open API**（`apiservice.mol.gov.tw`）只有最新一年：回補不用。
- **授權**：勞動部「政府網站資料開放宣告」採政府資料開放授權條款第 1 版，免費、可重製改作，要註明出處；data.gov.tw 的資料集也是 `license: 1`。沒有禁止自動化存取的文字。
- **robots.txt**：`www.mol.gov.tw` 擋 `/bin/*`、`/App_Data/*`、`/App_Plugins/*`、`/Umbraco/*`；網站「以前年度調查」的連結走 `/umbraco/` 轉址，**不請求、不跟轉址**。`statdb.mol.gov.tw` 沒有 robots.txt（回錯誤頁）。`statdb` 不存在的檔回 403，不是被擋；連續 3 個請求失敗回補就停。
- **最早可得**：中行業 × 職類 **99 年 7 月（2010）起**。97、98、95、92 年照同一個檔名規則都是 403；92～95、97～98 年的動態查詢只有大行業。
- **斷點**：

| 資料年 | 行業標準分類 | 職業標準分類 | 其他 |
| --- | --- | --- | --- |
| 99 年 | 第 8 次 | 第 5 次 | |
| 100～101 年 | 第 8 次 | 第 6 次 | 細職類名稱和 99 年不同 |
| 102～106 年 | 第 9 次 | 第 6 次 | |
| 107～110 年 | 第 10 次 | 第 6 次 | 107 年報告寫明改用第 10 次 |
| 111 年 | 第 10 次 | 第 6 次 | **起只算全時受僱員工**；薪資改為經常性薪資與 110-08～111-07 的總薪資（萬元）；表 4～20 沒有總計列 |
| 112～114 年 | 第 11 次 | 第 6 次 | 人數依新基準校正，報告寫「與歷年發布資料不宜進行比較」；全年薪資改為前一曆年的薪資所得（萬元） |

- **缺值**：99～108 年 `…` 是數字不詳、`—` 是無數字；109～111 年只有一個符號 `-`（`—`），圖例寫「無數值或數值無統計」，111 年另註「樣本過少者不陳示數值」，分不出是哪一種；112～114 年 `---` 是數字不詳、`-` 是無數字。都存空值加狀態，不補零。
- **可得日**：新聞稿在資料時期的次年 5 月底（109 年資料 2021-05-31、112 年 2024-05-30、114 年 2026-05-29），XLS 建立時間最晚是次年 6 月 5 日（101 年），查不到幾點。一律用**資料年 Y 的次年 6 月最後一個交易日收盤後**。
- **用途與限制**：給 OC1（產業的勞動流動性）。只有中行業層級，同一個中行業的公司值相同。產業碼對中行業的對照表放研究設定 [`tools/research/occupation_industry_map.json`](../tools/research/occupation_industry_map.json)，規則見 RESEARCH_DB。
- **成本**：一表一檔的年 18 個請求（表 1、表 4～20），PDF 的年 1 個；全歷史 203 個請求。

### 原物料與能源價格

EIA 的原油、天然氣現貨價與主計總處的進口物價指數，[#1555](https://github.com/YiCheng0608/stock-lab/issues/1555) 評估後**已選定**：EIA 是新來源，主計總處是現有機構（[產業關聯表](#產業關聯表)）的新用途，使用者同意（#1 [7646562862](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7646562862)，回覆[待使用者 7646466347](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7646466347)；[#1555 決定 7646474781](https://github.com/YiCheng0608/stock-lab/issues/1555#issuecomment-7646474781)第 1～5 項）。只回補研究 DB 的 `commodity_prices`（[#1559](https://github.com/YiCheng0608/stock-lab/issues/1559)，研究候選清單 #1314 第 77 項；命令、可得日、版本與對照表見 [RESEARCH_DB](ops/RESEARCH_DB.md#原物料與能源價格1559)），migration 兩邊同 schema、正式 DB 只建空表、不進排程。用途：以產業關聯表的直接投入係數把原物料價格的變化換成各產業的成本變化。實測見 [#1555 回報 7646316061](https://github.com/YiCheng0608/stock-lab/issues/1555#issuecomment-7646316061)與[提問 7646412808](https://github.com/YiCheng0608/stock-lab/issues/1555#issuecomment-7646412808)第 0 節；腳本與輸出在 `evidence/1555/`。

- **使用條件**（#1 [7646562862](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7646562862)，比照產業關聯表）：只寫本機研究 DB；不散布、畫面不顯示；原檔不進 repo；正式 DB 只建空表、不進排程；EIA 的資料註明出處「Source: U.S. Energy Information Administration」（加上抓取日，例如研究報告或 Issue 引用 EIA 的序列時寫「Source: U.S. Energy Information Administration（2026-12-12）」）。Issue、PR 只寫序列代碼、期間與計數。
- **來源**：
  - **EIA**（美國能源資訊管理局，新機構）：歷史檔直接下載，一個檔就是一個序列的全部歷史，沒有日期參數；不用要申請金鑰的 API v2。
    - `GET https://www.eia.gov/dnav/pet/hist_xls/RBRTEd.xls`（Europe Brent Spot Price FOB，美元／桶）、`…/pet/hist_xls/RWTCd.xls`（Cushing, OK WTI Spot Price FOB，美元／桶）、`https://www.eia.gov/dnav/ng/hist_xls/RNGWHHDd.xls`（Henry Hub Natural Gas Spot Price，美元／MMBtu）。
    - BIFF8 的 xls，兩個工作表：目錄頁有 Release Date、Next Release Date；`Data 1` 是 Excel 日期序號與值。
  - **主計總處進口物價指數**（按 HS）：`GET https://ws.dgbas.gov.tw/001/Upload/461/relfile/11525/230547/pr0301a1m.xml`（美元計價，data.gov.tw [8240](https://data.gov.tw/dataset/8240)）、`…/230548/pr0302a1m.xml`（新台幣計價，8241）；網址索引 `…/230202/pricestatisticsxmlurl.csv`（44211）。一個檔就是全部歷史（13.6 MB），每格一個 `<Obs>`（`Item`、`TIME_PERIOD`（`YYYYMmm`）、`FREQ`、`TYPE`（原始值／年增率）、`Item_VALUE`）。66 項：總指數、16 類、47 章、1 節（原油），基期 110 年＝100，例如 27 能源礦產品、29 有機化學產品、39 塑膠、72 鋼鐵、74 銅、76 鋁。
- **授權**：
  - EIA「Copyrights and Reuse」：美國政府出版品屬公有領域，可使用與散布，要註明「Source: U.S. Energy Information Administration（日期）」；同頁另寫網站上第三方提供或授權的內容可能受著作權保護（這三個序列的頁面沒有標示受限）。robots.txt 擋 `/archive/`、`/reports/` 等，`/dnav/` 可抓。
  - 主計總處：data.gov.tw 8240、8241 是政府資料開放授權條款第 1 版、免費，要註明出處；`ws.dgbas.gov.tw` 沒有 robots.txt。
- **最早可得與缺值**（2026-12-12）：
  - WTI 1986-01-02、Brent 1987-05-20、Henry Hub 1997-01-07，到 2026-12-08。2005 年起 Henry Hub 2005、2006、2007 年只有 65、58、194 日（之後每年 ≥ 238 日），2018-01-05 空白；WTI 2020-04-20 是 −36.98（負價照存）。
  - 進口物價總指數 1981-01，原油 1991-01，72 鋼鐵、28 無機化學、38 雜項化學 1998-01，68 石料水泥 2013-01、96 雜項製品 2017-12；到 2026-11，66 項裡 61 項 2005 年起沒有缺月。
  - 缺值存空值加狀態，不補零；EIA 與主計總處各自一個 `source`，同一個商品不合併（不混來源）。
- **可得時點**：
  - EIA：每週三（美東上午，台北週三深夜）發布到前一個營業日（樣本 Release Date 2026-12-09、資料到 12-08、下次 12-16）。D 日的值用 **D 之後第一個週三發布、台北的下一個交易日收盤後**。
  - 進口物價：回應沒有 `Last-Modified`，發布日沒查到；用**資料月次月 10 日之後的第一個交易日**（保守，「10 日之後」不含 10 日；#1559 沒有查到主計總處的發布行事曆，規則不改。要改早只能改一次、在登記那一輪跑之前定）。
- **只有最新版**：兩個來源都是修正後的值，查不到當時公布的版本（不是 point-in-time）。`commodity_prices` 的 `vintage` 是抓取日：回補當天的版本涵蓋全部歷史，回補日以前**不是 point-in-time**；之後重抓、值改了才以抓取日為版本新增一列，從回補日起才有 point-in-time。本單不進排程，之後要累積版本時另開單；登記用到的研究輪要列為限制。
- **對到產業**（研究的做法，回補單與登記單再定）：價格對產業關聯表的原物料產品列（2006～2015 年表 `05` 礦產、`15` 石油及煤製品、`16` 化學材料、`22` 鋼鐵、`23` 其他金屬；2017 年起 `05`、`14`、`15`、`21`），權重是該列在各產業欄的直接投入係數，用可得日已到的最新一年；部門對產業碼用 [`io_sector_map.json`](../tools/research/io_sector_map.json)。限制：年表的可得日落後 2～3 年，一版結構用約 3 年；2017 年起的表把鋼鐵與其他金屬合成 `21`；電子產業碼只落在 `CR`、`CS`；係數低的部門沒有訊號（不補 0）。原物料產品列對價格序列的對照表是 [`commodity_io_map.json`](../tools/research/commodity_io_map.json)（#1559，由統籌 review，規則見 [RESEARCH_DB](ops/RESEARCH_DB.md#原物料與能源價格1559)）。
- **成本**：全歷史 5 個請求（EIA 3、主計總處 2）、1 分鐘內，raw 約 29 MB；之後 EIA 每週 3 個、主計總處每月 2 個。存法：`commodity_prices`（一個來源、序列、期間、版本一列，#1559）。

### 評估過暫不收的來源

[#1319](https://github.com/YiCheng0608/stock-lab/issues/1319) 實測過、決定暫不收的來源（[回報](https://github.com/YiCheng0608/stock-lab/issues/1319#issuecomment-7452957149)、[決定](https://github.com/YiCheng0608/stock-lab/issues/1319#issuecomment-7453054574)第 1、3、4 項）。要用時另開單，不用重查來源。

| 資料 | 端點 | 最早可得 | 成本 | 為什麼暫不收 |
| --- | --- | --- | --- | --- |
| ETF 規模與申贖（月） | SITCA「基金資料彙總表-明細（月）」`POST https://www.sitca.org.tw/ROC/Industry/IN2201.aspx?pid=IN2221_01`（`ddlQ_YM`＝`YYYYMM`、`rdo1`＝`rbType`、`ddlQ_CLASS`＝`0` 全部類型） | 下拉 2000-07 起；ETF 最早一筆 2003-07（0050）。含已清算的 ETF | 2003-06～最新約 563 個請求、約 1 小時；HTML 約 1 GB | 多半只能擇時（[#567](https://github.com/YiCheng0608/stock-lab/issues/567) 的指數條件結論是不做）；逐檔股票的需求要成分權重，沒有歷史。同一頁的 AA1 已收（[基金規模與申購買回](#基金規模與申購買回)，#1387、#1422），ETF 仍不收；使用條件同那一節 |
| ETF 已發行單位數與每日差異（日） | TWSE `GET https://mis.twse.com.tw/stock/data/all_etf.txt` | **只有當天**，沒有日期參數、沒有歷史；要有就得每天存 | 每天 1 個請求（上市櫃 372 檔，D 日 17:10 前更新完） | 要動正式 daily，現在也沒有用到它的假設；月資料（上一列）可回到 2003-07 |
| 上市股的歷史產業分類 | TWSE 公告查詢 `GET https://www.twse.com.tw/rwd/zh/announcement/announcement?startDate=&endDate=&keyword=產業類別&response=json`、明細 `announcement_detail?id=`、附件 PDF（列原產業別） | 查詢下限 2016 年；年度調整公告 2017-05 起（約 97 家次） | 約 24 個請求 | 2016 年以前查無，家次少；上市股仍用[官方產業的逐月成員表](ops/RESEARCH_DB.md#官方產業的逐月成員表)的回溯分類 |
| 2024-10 以後的產業分類 | 同[官方產業的逐月成員表](ops/RESEARCH_DB.md#官方產業的逐月成員表)（`MI_INDEX?type=`、TPEx 舊版分產業行情） | 現在（2026-11-27 的 `type=01` 仍有列） | 2024-10～2026-11 約 1,700 個請求、約 75 分鐘 | 等下一個要用產業分類的研究單一起做 |

- SITCA 表單的坑同[投信基金持股](#投信基金持股)：換類型後第一個 POST 回全部類型，要再送一次。類型代號會變（2003 年是數字、2010～2016 年 `AH1`／`AH2`、之後 `AH11`～`AH26`、主動式 `AL*`），要用基金統編加名稱認 ETF；申購、買回是金額不是單位數。可得日照 #1308 的保守規則，M 月以 M+1 月最後一個交易日收盤後為準。
- SITCA「基金淨值（日）」`IN2106` 只有淨值、沒有單位數，只能查近五年；TWSE ETF e添富的淨值與折溢價只給近 3 年、月規模只給 12 個月。

[#1326](https://github.com/YiCheng0608/stock-lab/issues/1326) 實測過、決定暫不收的（[回報](https://github.com/YiCheng0608/stock-lab/issues/1326#issuecomment-7460007447)、[決定](https://github.com/YiCheng0608/stock-lab/issues/1326#issuecomment-7460105996)第 1、5 項）：

| 資料 | 端點 | 最早可得 | 成本 | 為什麼暫不收 |
| --- | --- | --- | --- | --- |
| 董監改選日期 | 研究 DB 已存的 `events` 主旨（MOPS `t05st02`）；OpenAPI `t187ap34_L`／`mopsfin_t187ap34_O`（選任董監事及當選資料彙總表，data.gov.tw [46759](https://data.gov.tw/dataset/46759)）只有當年度，MOPS 選單沒有它的歷史頁 | 主旨 2004-02，含下市股 | 0 個請求；「全面改選」主旨 6,079 則（2010 120 家、2016 287 家、2023 381 家） | 主旨多半是股東會後的當選公告，事前知道改選年度要另訂規則；等[董監持股不足法定成數](#董監持股不足法定成數)回補驗收、有要用的假設時，照[經理人異動](#經理人異動)的做法用 `rule_version` 分類 |
| 公開收購 | MOPS `POST https://mopsov.twse.com.tw/mops/web/ajax_t162sb02`（公開收購統計彙總表，`TYPEK=all`、`year`＝收購開始年度）、明細 `POST .../ajax_t162sb01`（`co_id`、`year`） | 收購開始年度 2012（`year` < 101 回「須大於等於101年」）；含下市股（2012 5 案中 3 家之後下市、2016 9 案中 5 家） | 2012～2026 約 15＋150 個請求 | 結構化欄位只有收購人、被收購公司、申報主旨與時間（到秒）；價格、數量、條件與結果只在 PDF。研究 DB 主旨已有 1,605 則含「公開收購」（[#1295](https://github.com/YiCheng0608/stock-lab/issues/1295) 抽樣 50／50 正確） |
| 法說會一覽表 | MOPS `POST .../ajax_t100sb02_1`（`TYPEK`、`year`，`month` 空白＝全年） | 2004（93 年上市 24 列）；2001 查無 | 2004～2026 兩市約 46 個請求、約 60 MB | **倖存者名單**：上市 2010、2016、2023 與上櫃 2010、2023 之後下市的公司都是 0 家。研究 DB `events` 主旨含「法人說明會／法說會」33,525 則、含下市股（2010 257 家中 26 家之後下市），一覽表只多時間、地點與簡報檔名 |
| 可轉債轉換變動（月） | MOPS `POST .../ajax_t98sb05`（`TYPEK`、`year`、`month`） | 2006-01 有（上市 225 家）；2001-01 查無 | 2006～2026 兩市約 500 個請求 | **以倖存者為主**：之後下市的 2006-01 4 家、2010-01 2 家、2016-01 與 2023-01 0 家，研究 DB 同年主旨提到轉換公司債的公司之後下市的有 41、28 家；只有每期的月變動張數與餘額，沒有轉換價格 |
| 可轉債、普通公司債基本資料 | MOPS `ajax_t47sb07`（轉換公司債）、`t47sb06`（一般公司債）；TPEx OpenAPI `bond_ISSBD5_data`（data.gov.tw 11406）、`bond_ISSBD4_data` | 只有流通中的期別（`bond_ISSBD5_data` 425 列、發行日都在 2020 以後） | — | 沒有歷史；`t47sb07` 的發行及轉換辦法只在 PDF |

- **法定成數表**記在[董監持股不足法定成數](#董監持股不足法定成數)（規則 pcode `G0400051`；補足期限沒有明文）。

[#1315](https://github.com/YiCheng0608/stock-lab/issues/1315) 實測過、決定暫不收的（[回報](https://github.com/YiCheng0608/stock-lab/issues/1315#issuecomment-7452046481)、[決定](https://github.com/YiCheng0608/stock-lab/issues/1315#issuecomment-7452077903)第 1、6 項）。兩者都只能擇時（[#567](https://github.com/YiCheng0608/stock-lab/issues/567) 的指數條件結論是不做），等[期交所期貨、選擇權每日行情與大額交易人](#期交所期貨選擇權每日行情與大額交易人)有結果、或有寫死的擇時假設再開單：

| 資料 | 端點 | 最早可得 | 成本 | 為什麼暫不收 |
| --- | --- | --- | --- | --- |
| 三大法人期貨、選擇權部位 | FinMind `TaiwanFuturesInstitutionalInvestors`（`data_id=TX` 等）、`TaiwanOptionInstitutionalInvestors`（`TXO` 等），匿名免費；期交所網站 `POST https://www.taifex.com.tw/cht/3/futContractsDateDown`、`callsAndPutsDateDown`（查詢頁 `futContractsDate`、`totalTableDate`） | FinMind 2018-06-05；期交所網站只給近 3 年（2026-12-06 查是 2023-12-06 起，更早回「無法查詢2023/12/06日以前資料」，要申購） | FinMind 每個 `data_id` 1 個請求就回全部（TX 6,213 列），指數類約 7 個；期交所窗口約 3 個；約 6 萬列 | 只能擇時：股票期貨只有「股票期貨」合計一列，沒有逐檔；2018-06 以前沒有免費來源。「一次拿某天的全部契約」與夜盤法人是 FinMind 付費功能 |
| TWSE 每 5 秒委託成交統計、每 5 秒指數 | `GET https://www.twse.com.tw/rwd/zh/afterTrading/MI_5MINS?date=YYYYMMDD&response=json`、`rwd/zh/TAIEX/MI_5MINS_INDEX`（data.gov.tw [11671](https://data.gov.tw/dataset/11671) 與 OpenAPI 只有當天） | 2004-10-15（更早回「查詢日期小於93年10月15日」）；頻率 2004-10～2010 每 1 分鐘（271 列／日）、2011-07～2014-01 每 15 秒、2014 下半年每 10 秒、2015-01-05 起每 5 秒（3,241 列），切換日沒有逐日找 | 每交易日各 1 個，約 5,450 個、約 6 小時；委託成交 raw 約 1.2 GB，指數約 4 GB | 市場層級、只能擇時，請求多；收盤後才有整天的檔，盤中要用得接即時來源 |

[#1369](https://github.com/YiCheng0608/stock-lab/issues/1369) 實測過、決定暫不收的（[回報 7505675776](https://github.com/YiCheng0608/stock-lab/issues/1369#issuecomment-7505675776)第 2、4、5 節，[決定 7505776146](https://github.com/YiCheng0608/stock-lab/issues/1369#issuecomment-7505776146)第 1 項）：

| 資料 | 端點 | 最早可得 | 成本 | 為什麼暫不收 |
| --- | --- | --- | --- | --- |
| 證商／證金營業處所的逐檔借券餘額（日） | TWSE `GET https://www.twse.com.tw/rwd/zh/lending/TWT72U?date=YYYYMMDD&selectType=NLB&response=json`（網站「借券餘額表」`/zh/products/sbl/disclosures/twt72u.html`）。欄位：代號、名稱、前日借券餘額、本日異動借券、本日異動還券、本日借券餘額（股）、收盤價、市值、市場別（含上櫃、另有「整體市場」合計列）；借、還「不計入證券借貸專戶與證交所借券系統、補正專戶、融資融券專戶間之借券」，餘額「包含已於市場借券賣出但尚未返還之數量」。同端點另有 `SLBNLB`（證交所系統＋證商/證金合計）、`SLB`、`LON`、`TWTBBU`（各證商/證金的借入、出借餘額，2016-05-26 起，不是逐檔） | 2008-05-02（22 檔）；含下市股：2010-01 336 檔（之後下市 43）、2016-01 1,115 檔（下市 83）、2023-01 1,702 檔（下市 22），同月證交所借券系統有成交的上市股 481 檔 | 每交易日 1 個，約 4,600 個請求、6～8 小時；raw 約 400 MB，約 400 萬列 | **沒有費率**；能做的假設是借券餘額，和 B1／AF4「放空少的」與[策略證據](spec/evidence.md)第三十八輪 AY1～AY4 同一族，第三十八輪因做多那一邊沒有自己的文獻都不登記（#1359 [決定 7493283344](https://github.com/YiCheng0608/stock-lab/issues/1359#issuecomment-7493283344)）。有登記得了的假設要用時再開單，要不要連 `SLB` 一起存也留到那時。可得時點頁面沒寫，保守 D+1 開盤起 |
| 各股的融資限額 | 研究 volume 已存的 `MI_MARGN`「次一營業日限額」（融資、融券各一欄）、`margin/balance`「資限額」「券限額」 | 上市 2004-02-11、上櫃 2007-04-23，每年每列都有值 | 0 個請求（重讀約 1 萬份 raw） | 限額 ≈ 發行股數 × 25%（`MI_MARGN` 附註：「融資餘額達該種股票上市股份25%時，暫停融資買進。融券餘額達該種股票上市股份25%時，暫停融券賣出」；實測限額 ÷ `shares_outstanding_daily` 兩市各年中位數都是 0.25），融資、融券限額每列相同；2018 年起（2017-01-03 與 2018-01-02 之間）註記有 `O` 的股票限額改成 0。研究 DB 由發行股數與[融資標的清單](#融資標的清單)的註記推得出來 |
| 台指期 2023-09-01 以前的日 K | #1333 存的期交所 `futDataDown` 年度檔（`down_type=2`）的 TX 列 | 1998-07-21 | 0 個請求（等 #1333 實跑存好年度檔）；約 6,200 個交易日 | 只能擇時，指數條件不進策略（#1 [6755611551](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-6755611551)）。口徑與現有[台指期](#台指期)歷史相同：#1315 的 2010、2016、2023 年度檔每天都有恰好一列近月一般時段的 TX 列，2023-09-01～12-29 83 天和研究 DB 的開高低收、量、結算價、未沖銷、契約月份 8 欄逐日相同；年度檔 1998、2010 是 16 欄、2016 是 17 欄（沒有交易時段欄）、2023 是 19 欄，2017～2022 沒抽。**1998-07-21～08-18 的 23 個交易日沒有當月契約**（只掛 199809 起），現行近月規則取不到。有寫死的擇時假設要用時再開 |

[#1428](https://github.com/YiCheng0608/stock-lab/issues/1428) 實測過、決定暫不收的（[回報 7572003319](https://github.com/YiCheng0608/stock-lab/issues/1428#issuecomment-7572003319)第 1～4 節、[提問 7572034397](https://github.com/YiCheng0608/stock-lab/issues/1428#issuecomment-7572034397)範圍第 4 項，[決定 7572060615](https://github.com/YiCheng0608/stock-lab/issues/1428#issuecomment-7572060615)第 2 項）。都是現有機構；可得時點頁面都沒寫，保守 D 日收盤後、D+1 起可用：

| 資料 | 端點 | 最早可得 | 成本 | 為什麼暫不收 |
| --- | --- | --- | --- | --- |
| 上市零股（盤後、盤中）的逐檔成交 | TWSE 盤後零股 `GET https://www.twse.com.tw/rwd/zh/afterTrading/TWT53U?date=YYYYMMDD&selectType=ALL&response=json`（代號、名稱、成交股數、筆數、金額、成交價、最後揭示買價／量、賣價／量；附註「成交筆數、成交金額、最後揭示買價、最後揭示賣價，於94.12.20起提供」，之前是 `--`）；盤中零股 `.../afterTrading/TWTC7U?...`（另有當日第一次、最後一次成交價、最高、最低）。OpenAPI `exchangeReport/TWT53U` 只有當日 | 盤後 2004-12-24（12-23 回「查詢日期小於93年12月24日」）；盤中 2020-10-26（10-23 回「小於109年10月26日」）。含下市股：有成交的股票 2004-12-24 543 檔（之後下市 116）、2010-01-15 728（71）、2016-01-15 755（60）、2023-01-13 盤後 790、盤中 932（11） | 盤後約 5,380＋盤中約 1,470 個請求、約 7～8 小時；每份 46～118 KB，raw 約 550 MB | 沒有買賣方向；拿零股占比當散戶交易占比，和[策略證據](spec/evidence.md)第三十輪 AN1 同機制（同引 Han & Kumar 2013，AN1 用當沖量代理）；要方向的文獻（Barber, Odean & Zhu 2009）做不了，同第二十四輪對「平均每筆成交股數」的不用理由。2020-10-26 前後口徑不同。只有上市，上櫃沒有歷史（[評估過沒有免費來源的資料](#評估過沒有免費來源的資料)）。研究 DB 的日線已含零股、拆不出來（[官方成交筆數](#官方成交筆數)） |
| 上市盤後定價的逐檔成交 | TWSE `GET https://www.twse.com.tw/rwd/zh/afterTrading/BFT41U?date=YYYYMMDD&selectType=ALL&response=json`（代號、名稱、成交數量（張）、筆數、金額、成交價、最後揭示買量、賣量；`selectType=ALLBUT0999` 不含權證）。OpenAPI `exchangeReport/BFT41U` 只有當日 | 2004-12-24（12-23 回「查詢日期小於93年12月24日」）；有成交的股票 2004-12-24 322 檔（之後下市 115）、2010 572（71）、2016 375（59）、2023 419（11） | 約 5,380 個請求、約 6 小時；每份 43～630 KB（不含權證約 300 MB） | 沒有找到以盤後定價量預測報酬的研究；沒有買賣方；只有上市。日線已含 |
| 興櫃股的日價 | FinMind `TaiwanStockPrice&data_id=<代號>`（一檔一個請求涵蓋整段期間）；官方只有當日的 TPEx OpenAPI `tpex_esb_latest_statistics`（`Time` 16:30:04） | 約 2007-01（3118 從 2007-01-02 起有；3128、6223 在 2006-09、2003-01 轉上櫃前 0 天）。**倖存者**：一次只能查一檔，2024-04 以前撤銷興櫃（沒轉上市櫃）的公司不在任何一份名單，查不到代號；`TaiwanStockInfo` 的 `emerging` 576 檔日期都在 2024-04 以後 | 現在的興櫃 380＋2007 年後上市櫃的約 1,040＋2024 後撤銷的約 30，約 1,450 個請求、約 1.5 小時 | 欄位口徑：2026-12-09 的 1260 逐欄對官方，FinMind `open`＝官方「前日均價」、`close`＝最後成交價，興櫃是議價、沒有開盤與收盤競價。能做的假設（Cornelli, Goldreich & Ljungqvist 2006 灰色市場價高的上市後反轉；上市年數）做多那一邊沒有研究，同[策略證據](spec/evidence.md)第十四輪「上市年數」的不列理由；興櫃股不在母體。興櫃登錄日只有現在的興櫃有（`mopsfin_t187ap03_R` 的 `DateOfListing`），上市櫃日是 `instruments.listing_date` |
| 上市權證的逐檔成交 | TWSE `MI_INDEX?date=YYYYMMDD&type=ALL`（或 `0999`、`0999P`、`0999C`、`0999B`、`0999X`、`0999Y`、`0999GA` 等權證類型） | 不晚於 2004-02-11（4 碼＋`P` 的舊代號；2010 年 5 碼、之後 6 碼） | 約 5,400 個請求、約 6～7 小時；每份 0.6～3.2 MB，約 10 GB | 認不出是哪一檔、標的是誰：舊頁的權證名稱是今天同代號權證的名稱（[評估過沒有免費來源的資料](#評估過沒有免費來源的資料)）。往前累積標的對應要每天抓 `t187ap37_L`，現在不做（決定第 3 項）。上櫃用已存 raw（[權證](#權證)） |

[#1430](https://github.com/YiCheng0608/stock-lab/issues/1430) 實測過、決定暫不收的（[回報 7572752599](https://github.com/YiCheng0608/stock-lab/issues/1430#issuecomment-7572752599)第 0、2、3 節、[提問 7572772145](https://github.com/YiCheng0608/stock-lab/issues/1430#issuecomment-7572772145)第 1 節，[決定 7572806451](https://github.com/YiCheng0608/stock-lab/issues/1430#issuecomment-7572806451)第 1 項）。MOPS 的歷史照 [TWSE 使用條款](#官方來源共同限制)，和已在用的 MOPS 同一類；`mopsov` 49 個請求 0.1～0.4 秒，沒有被擋。之後有登記得了的做多假設再開單；董監酬金與 XBRL 的回補草案在提問第 5 節。

| 資料 | 端點 | 最早可得 | 成本 | 為什麼暫不收 |
| --- | --- | --- | --- | --- |
| 董監酬金（年，第二階段實際數） | MOPS `POST https://mopsov.twse.com.tw/mops/web/ajax_t119sb04`（`step=1&firstin=1&off=1&TYPEK=<sii\|otc>&year=<民國年>&rid=<1 公司\|2 合併報表>&wid=<A 董事\|B 監察人>&sid=<排序>`）回一段 `window.open`，轉到靜態檔 `GET https://mopsov.twse.com.tw/nas/t119/2<年>1A<產生時間 YYYYMMDDhhmmss>_<sii\|otc>2.htm`（Big5）。欄位：產業、代號、名稱；董事酬金與加計兼任員工酬金（各分當年支付、次年支付、合計，欄名的年度每年不同）、兩種酬金占稅後損益 %、平均每位董事酬金、領取來自子公司以外轉投資事業酬金、稅後損益、EPS、ROE、實收資本額、「稅後損益與董監酬金變動之關聯性與合理性說明」（文字）。最新一期另有 OpenAPI `t187ap29_A_L`～`_D_L`、`mopsfin_t187ap29_A_O`～`_D_O`（data.gov.tw [24272](https://data.gov.tw/dataset/24272)、24274、24276、24278，政府資料開放授權） | 2008 年度（兩市）。**含下市股**：上市 2010 年度 773 家（之後下市 54）、2016 年度上市 839（37）與上櫃 712（45）、2023 年度上市 945（6）。可得時點：只有第二階段（實際數），靜態檔產生時間是 t+2 年 1 月底以後（2008 年度 2010-01-25、2023 年度 2025-01-20），檔案會重產（2009 年度上市的檔是 2013-10-30 產生），只能當「不早於」；可得日取產生日之後第一個交易日。第一階段（擬議數，t+1 年 4 月）沒有歷史，用它的日子配第二階段的值就是偷看 | 2008～2024 年度兩市、只抓「公司、董事」68 個請求（ajax＋靜態檔），加監察人 136 個，約 4～8 分鐘；raw 20～35 MB；約 2.8 萬列 | 文獻方向是「酬金相對獲利高的之後跑輸」（Core, Holthausen & Larcker 1999），要放空；酬金低的那一邊沒有找到自己的研究（同[策略證據](spec/evidence.md)第三十七輪 AX3、第三十八輪的寫法） |
| 員工酬勞及董監酬勞分派（年） | MOPS `POST .../ajax_t119sb07`（`step=1&firstin=1&off=1&TYPEK&year=<民國年>`，直接回表）。欄位：代號、名稱、董事會通過日期、員工酬勞（現金、股票金額、股數、合計）、董監酬勞現金、和財報估列的差異與原因 | 2015 年度（103 年度只有 3 家、99 年度「查無資料」）。**倖存者名單**：2016 年度上市 905 家之後下市 2 家（同年董監酬金是 37 家）、2023 年度上市 993 家 0 家 | 2015～2025 年度兩市約 22 個請求 | 倖存者；方向是配股稀釋之後跑輸（Liu, Chen & Wang 2016），要放空。研究 DB `events` 有董事會決議的主旨（「員工酬勞」4,252 則，2016 年起每年約 400 則），沒有金額 |
| 財報附註的員工福利、薪資與員工人數（年） | MOPS `POST .../ajax_t100sb14`（`TYPEK&RYEAR=<民國年>&code=`）：員工福利費用、薪資費用、員工人數、平均員工福利、平均薪資、EPS、同業平均；同類的 `ajax_t100sb15`（非主管全時員工薪資平均數、中位數）沒有實測 | 2018 年度（104～106 年度「查無資料！」）。頁面註明「109年度（含）以前資料係持續以公司最新資料…揭示，110年度（含）以後資料則不再於揭示後變動」：2018 年度上市 863 家之後下市 1 家（**倖存者**），2023 年度 931 家（7） | 每年兩市 2 個請求 | 2020 年度以前倖存者；員工待遇的文獻（Edmans 2011）量的是員工滿意度，不是薪資水準 |
| ESG 資訊揭露（年） | 最新一年：OpenAPI `opendata/t187ap46_L_1`～`_21`、TPEx `t187ap46_O_*`（溫室氣體、能源、水、廢棄物、人力發展、董事會等，沒有年度參數）。歷史：MOPS `POST .../ajax_t214sb02`（`step=2&MAR_KIND=<sii\|otc>&BCODE=&ISSUE=<1～21>&EYEAR=<民國年>`），2023 年度起轉到 `esggenplus.twse.com.tw/inquiry/info/summary?...&year=`（單頁應用，主程式裡沒找到資料 API）。永續報告書清單 MOPS `ajax_t100sb11`（2023 年度起也轉到 `esggenplus`），自願揭露的溫室氣體名單 `ajax_t152sb01` | 報告年度 2021（會計年度終了 6 個月內申報，t+1 年 7 月起才可用）；永續報告書 2010 年度起有自願的（2 家），2014 年度上市 249 家（強制門檻是股本與產業）；溫室氣體名單 2012 年度 45 家。**疑似倖存者**：2021、2022 年度上市 957、973 家，之後下市 0 家 | 2021、2022 年度每年每議題每市場 1 個請求；2023 年度起沒有 API | 歷史太短、疑似倖存者；ESG 的方向事先定不出來（Khan, Serafeim & Yoon 2016 是重大性表現好的之後較高，要 SASB 重大性對照；Bolton & Kacperczyk 2021 是碳排高的之後較高）；永續報告書只有「有沒有出」 |
| 主要管理階層薪酬、員工福利費用（季） | 研究 volume 已存的季度 XBRL 整包附註：`tifrs-notes:TotalKeyManagementPersonnelCompensation`（主要管理階層薪酬總額，含董事與經理人）、`ShortTermEmployeeBenefits`、`EmployeeBenefits`（員工福利費用，context 未確認）。沒有員工酬勞、董監酬勞的分項（`EmployeeBonusPayable` 只有 56～65 份），沒有員工人數 | 2014Q4（2013Q4 沒有薪酬總額；2014Q1～Q3 沒掃）。**含下市股**：有薪酬總額的 2014Q4 1,870 份（之後下市 138）、2016Q4 2,051（123）、2023Q4 2,400（31） | 0 個請求，`fundamentals statements-apply` 重讀約 70 分鐘；`quarterly_statements` 加 2～3 欄 | 同董監酬金（方向要放空）；員工福利費用沒有人數，只能除以營收，對不上 Edmans 的滿意度 |

[#1450](https://github.com/YiCheng0608/stock-lab/issues/1450) 實測過、決定暫不收的（[#1450 回報](https://github.com/YiCheng0608/stock-lab/issues/1450#issuecomment-7580317417)第 2 節，[決定 7580581816](https://github.com/YiCheng0608/stock-lab/issues/1450#issuecomment-7580581816)第 7 項）：

| 資料 | 端點 | 最早可得 | 成本 | 為什麼暫不收 |
| --- | --- | --- | --- | --- |
| 政府採購決標（GPA 案件，半月） | 工程會政府電子採購網資料集 `GET https://web.pcc.gov.tw/tps/tp/OpenData/showList`、`downloadFile?fileName=award_<YYYYMM>01.xml`／`…02.xml`（1～15 日、16～月底）。欄位：機關、案號、標案名稱、招標與決標方式、採購性質、決標日、決標公告日、決標金額、得標與未得標廠商名稱。每日前 5 大另有 `openDataApi/atmTop5`（data.gov.tw [6155](https://data.gov.tw/dataset/6155)），只有當天 | 2015-04-01；**只有適用 WTO 政府採購協定的案件**（[政府電子採購網資訊取得及使用要點](https://www.rootlaw.com.tw/LawArticle.aspx?LawID=A040340001022800-1080923)第三點第一款第 3 目）。2016-03-01～15 128 案、上市櫃得標 9 案／7 家；2023-06-01～15 168 案、12 案／11 家。決標公告日比決標日晚中位數 3～6 天；資料集約晚 40 天上架 | 278 份＋列表，約 17 分鐘、約 40 MB | 只有 GPA 案件；**沒有得標廠商統一編號**，只能比名稱；每半月只有 5～11 家上市櫃；得標之後的價格沒有找到做多的文獻。網站查詢不自動化：[安全保護聲明](https://web.pcc.gov.tw/pis/prac/declarationClient/security)的智慧財產權聲明「非經行政院公共工程委員會或各權利人之同意，使用者不得以任何形式利用政府電子採購網上之內容，使其存在於任何出版物、網站、檢索系統或相類似之場所」。研究 DB `events` 已有公司自己發的「得標」主旨 480 則／122 檔（沒有金額） |

[#1452](https://github.com/YiCheng0608/stock-lab/issues/1452) 實測過、決定暫不收的（[#1452 回報 7582910036](https://github.com/YiCheng0608/stock-lab/issues/1452#issuecomment-7582910036)第 2～4 節、[提問 7582946500](https://github.com/YiCheng0608/stock-lab/issues/1452#issuecomment-7582946500)第 1、2 節，[決定 7583113940](https://github.com/YiCheng0608/stock-lab/issues/1452#issuecomment-7583113940)第 1、5 項）。MOPS 的歷史照 [TWSE 使用條款](#官方來源共同限制)，和已在用的 MOPS 同一類；2026-12-10 `mopsov` 72 個、`doc.twse.com.tw` 6 個請求 0.1～0.8 秒，沒有被擋。同一單評估的**合約負債與預收款項**（季度 XBRL 整包，0 個請求）已加欄（0073，[#1456](https://github.com/YiCheng0608/stock-lab/issues/1456)；研究候選清單 [#1314](https://github.com/YiCheng0608/stock-lab/issues/1314) 第 45 項），研究 DB 已補（2026-12-11，run 89493），element 與規則見[整包的資產負債表與現金流量表](#整包的資產負債表與現金流量表)的「合約負債與預收款項」。

| 資料 | 端點 | 最早可得 | 成本 | 為什麼暫不收 |
| --- | --- | --- | --- | --- |
| 母公司與最終控制者（季） | 研究 volume 已存的季度 XBRL 整包附註 `tifrs-notes:NameOfParentEntityOrUltimateParentOfGroup`（文字欄）；關係企業三書表專區 MOPS `t57sb01_q10` 轉 `https://doc.twse.com.tw/server-java/t57sb01?step=1&colorchg=1&co_id=<代號>&year=<民國年>&mtype=K&isnew=false`（PDF） | XBRL：2019Q1 起有內容（2013～2018 的 XML 版有 tag、全是空值）；2019Q4 有 tag 801 份、寫了名稱的上限 615 份，2023Q4 819／628 份，沒有 tag 的一般格式 1,449～1,644 份。三書表：2024 年度起（2330 的 112、105、99 年度與 4303 的 112 年度查無） | XBRL 0 個請求（讀 2019Q1～2026Q3 共 31 季）；三書表一家一年 1 個請求＋PDF | 自由文字、**沒有統編**，對上市櫃要比名稱；沒有 tag 不代表沒有母公司；研究段的探索段（～2019-12-31）只剩 2019 一年。同集團報酬領先（Cohen & Lou 2012 的機制）沒有找到台灣的跨期證據。沒有官方或免費的集團名單（見[評估過沒有免費來源的資料](#評估過沒有免費來源的資料)） |
| 自結損益（月、季） | MOPS 彙總表 `POST https://mopsov.twse.com.tw/mops/web/ajax_t138sb01`（`step=1&firstin=true&off=1&CK1=<1 上市\|2 上櫃\|3 興櫃\|4 公開發行>&CK2=<1 月申報\|3 季申報>&YM1=<民國年月>`，季申報用 `YM3=<民國年＋季>`）；一家一年 `ajax_t138sb02`（`step=1&CK2&BK1=2&TYPEK&YEAR&COMP`）。欄位（仟元）：個別／合併、本月（季）與本年累計的營業損益、稅前損益、差異原因說明；金融業營業損益寫「不適用」。**沒有 EPS、沒有公告日** | 2009-01（98/01 上市 51 家；97/12 1 家；更早查無）。月＋季、上市＋上櫃：2010 年 6 月／Q2 159 家次、2016 年 123、2023 年 120；列出之後下市的（2010 上市 3 家），不是倖存者。研究 DB `events` 的自結損益主旨 2004 起（2009 年以前只有主旨） | 2009-01～2026-11 約 574 個請求、約 35 分鐘、約 12 MB | 自結數公告後的漂移就是盈餘公告後漂移，`evidence.md` 把 SUE、月營收 PEAD 列為 X4 的變形、不重提；每期只有 100～160 家，多是金融與傳產。公告時間要依公司＋期間對回 `events` 的發言時間 |
| 自願財務預測 | MOPS `POST .../ajax_t163sb10`（IFRS 後，`step=1&firstin=1&off=1&queryName=co_id&inpuType=co_id&TYPEK=all&isnew=false&co_id&year`）；IFRS 前的年度轉 `ajax_t56sb02n_1`（`step=0a&co_id&year&isnew=false&firstin=true&TYPEK`）；明細 `step=3&sstep&SEQ_NO&year&DURS`。一家一年一頁，沒有跨公司彙總（`t163sb13b` 要公司代號）。清單：完整式／簡式、第 X 次、季別、公告日期；明細：編製原因（自願公開或主管機關來函）、公告日、董事會決議日、營收、毛利、營業利益、稅前損益、EPS（各季查核數、自結數、預測區間）與基本假設 | 2004（6175 93 年度完整式）。研究 DB `events` 有「財務預測」主旨的公司：2004 631 家、2005 229、2006 30，**2007 起每年 5～16 家**（2023 5 家） | 公司年約 1,060 個清單＋每份預測 1 個明細，估 3,000～4,000 個請求、約 4 小時 | 2007 起家數湊不出 20 檔；管理層預測後的漂移（Ng, Tuna & Verdi 2013）和 X7、X4 同屬公告後漂移 |
| 員工認股權憑證的發行（年） | MOPS `POST .../ajax_t158sb06`（員工認股權憑證實際發行資料及已(未)執行認股情形彙總表，`step=1&firstin=true&off=1&TYPEK=<sii\|otc>&startYear&endYear`，年度是發行日的年度）。欄位：核准日、發行日、單位數、股數、原始認股價、最新認股價、占已發行股份比率、認股起訖日，以及最新一個年度的已執行、未執行、失效股數 | 2001（90 年上市 14 筆；89 年查無）。上市＋上櫃：2010 104 筆、2016 111、2023 97；列出之後下市的（2002 的 2446、2016 的 3682），不是倖存者 | 2001～2026 兩市約 52 個請求、約 4 MB | 做多那一邊沒有股價報酬的文獻：Hochberg & Lindsey (2010) 講的是營運績效，股價那邊是稀釋沒被定價、之後負超額報酬（方向要放空）；認股權執行是增發，和第十七輪 A1（`net_issue`）同一機制。最新認股價與執行情形是**查詢當下**的值，不是時點資料 |
| 限制員工權利新股的核准與辦法 | MOPS 公司清單 `POST .../ajax_t160sb04`（`TYPEK`）；一家 `ajax_t160sb01`（`step=1&firstin=true&co_id`）列歷次主管機關核准日，明細 `step=2&co_id&ALLOW_DATE=<民國年月日7碼>`：核准日、有償／無償、預定發行總數、費用化與 EPS 稀釋估計、發行辦法全文（發行價格、既得條件、員工資格）。**沒有實際發行日與股數** | 2012（制度起點；`events` 2012 年起）。清單上市 217、上櫃 180 家，**近乎倖存者**（之後下市的只有 2 檔，`events` 裡是 28 檔）；個別公司頁查得到下市股（3698 隆達、4944 兆遠） | 公司約 520 家＋每次核准 1 個明細，估 2,000 個請求、約 2 小時、約 20 MB | 同上一列：做多沒有文獻（台灣只找到碩士論文說既得日有負異常報酬），發行是增發、和 A1 同一機制。研究 DB `events` 已有主旨：發行／增資 2,222 則、註銷／收回 5,428 則（第三十三輪 AR5 不登記的是註銷） |

[#1459](https://github.com/YiCheng0608/stock-lab/issues/1459) 實測過、決定暫不收的（[回報 7586980891](https://github.com/YiCheng0608/stock-lab/issues/1459#issuecomment-7586980891)第 1-3、2、3-2 節，[提問 7587002893](https://github.com/YiCheng0608/stock-lab/issues/1459#issuecomment-7587002893)，[決定 7587052223](https://github.com/YiCheng0608/stock-lab/issues/1459#issuecomment-7587052223)第 1、3、5 項）。

- **來源**：獎項名單都是 data.gov.tw 的開放檔，授權是「政府資料開放授權條款-第1版」，免費，robots.txt 沒有限制；一個檔就是全部歷史，4 個合計約 700 KB。2026-12-10 共送 29 個請求，沒有被擋。
- **新機構**：經濟部產業發展署（`www.ida.gov.tw`）、國際貿易署（`www.trade.gov.tw`）、中小及新創企業署（`www.sme.gov.tw`）是新機構，要收得先請使用者決定（[AGENTS](../AGENTS.md)「角色」）。
- **都沒有公布日或頒獎日欄**：公布日要人工查新聞。
- **名稱對照**：用今天的上市櫃主檔（`t187ap03_L`、`mopsfin_t187ap03_O`）對，有統編的用統編，沒有的用全名。下市公司不在今天的主檔裡，要另補統編（研究 DB 不在市的約 375 檔）或人工對照。MOPS 新站 `t05st03` 對下市股不給資料（[#1653](https://github.com/YiCheng0608/stock-lab/issues/1653) 實測 25／25 回「已下市」或「不繼續公開發行」）；統編可以改由商工登記依全名＋狀態碼查（[評估過暫不收的來源](#評估過暫不收的來源)的 #1653 列，只記做法、不收）。
- **共同的不收理由**：換來的假設現在都登記不了。
  - 有做多文獻的只有國家品質獎（Hendricks & Singhal 2001），樣本太少。
  - 樣本夠的台灣精品獎是產品獎，做多那一邊沒有找到文獻。

| 資料 | 端點 | 最早可得 | 成本 | 為什麼暫不收 |
| --- | --- | --- | --- | --- |
| 台灣精品獎得獎產品（年） | data.gov.tw [16520](https://data.gov.tw/dataset/16520)（經濟部國際貿易署）`GET https://www.trade.gov.tw/OpenData/getOpenData.aspx?oid=AA2D4B06C27690E6`（CSV、UTF-8）。欄位：年度（標章年度，民國）、**統一編號**、公司名稱、獎項類別（精品／入圍／金質獎／銀質獎）、產品名稱、產品型號 | 102 年（2013）。獎項從 1993 年起，開放檔只有 2013 起；2026-06-01 那份到 115 年、6,110 列。**不是倖存者名單**：下市公司照列，例如 102 年的合勤 2391、鴻友 2361 | 1 個請求、616 KB | 每年 155～252 家，用統編對到今天上市櫃的 71～98 家；金銀質獎每年 17～30 家，對到 10～23 家。做多那一邊沒有找到文獻。**公布時點**：標章年度 Y 在 Y−1 年公布（2027 年：官網新聞 2026-10-30 揭曉，金銀質獎在 2026 年 12 月），只查得到新聞的日期；開放檔晚好幾個月才更新。官網 `taiwanexcellence.org` 的[使用條款](https://www.taiwanexcellence.org/tw/terms)禁止「系統性擷取本網站之任何內容」，名單只用開放檔、公布日只人工查 |
| 國家品質獎歷屆得獎名單 | data.gov.tw [8288](https://data.gov.tw/dataset/8288)（經濟部產業發展署）`GET https://www.ida.gov.tw/opendata/03/8288.csv`。欄位：序號、年度（民國）、屆數、名單類別（企業獎、中小企業獎、機關團體獎、個人獎與 107 年起的各類典範獎）、公司名稱（**沒有統編**） | 第 1 屆（79 年＝1990）；2025-06-30 那份到第 27 屆（113 年）、226 列。107 年起三年一屆 | 1 個請求、16 KB | 組織得獎 166 列，用全名對到今天上市櫃的 49 列。2013 年後的第 23～27 屆，每屆只有 1～10 家上市櫃，研究 DB 期間合計約 20 家次，達不到探索段的事件數。改名、異體字（例：9917 中興保全改名、2453「凌羣」對「凌群」）要人工對照。公布日沒有找到 |
| 中堅企業獲獎名單 | data.gov.tw [29790](https://data.gov.tw/dataset/29790)（經濟部產業發展署）`GET https://www.ida.gov.tw/opendata/03/KSD29790.csv`。欄位：項次、名稱、**統一編號**、屆別、獲選類型（潛力／入圍）、備註（卓越） | 第 1 屆（資料集標的期間從 2013-01 起）；2024-11-20 那份到第 6 屆、469 列。**沒有年份欄**，只有屆別 | 1 個請求、29 KB | 463 個統編對到今天上市櫃的 246 個，但不少是得獎後才上市。沒有找到報酬面的研究 |
| 國家磐石獎 | data.gov.tw [5973](https://data.gov.tw/dataset/5973)（經濟部中小及新創企業署）`GET https://www.sme.gov.tw/files/4537/976200EE-81C2-49FC-829E-0E1B2E54E65C`。欄位：屆別、公司名稱（「(股)公司」簡寫）、網址、地址、電話 | 第 1 屆；2023-10-19 那份到第 34 屆、352 列。**沒有年份欄**，屆別和年份的對應要人工查 | 1 個請求、39 KB | 得獎的是中小企業，得獎時多半還沒上市（全名對到今天上市櫃 148 列）。沒有找到報酬面的研究 |
| 公告土地現值 | data.gov.tw 搜「公告土地現值」996 個資料集，由各縣市地政單位分開發布（例：臺北市主計處 137725、新北市地政局按年各一份、臺中市地政局按年各一份），按年、按地段地號列 | 各縣市不同 | 沒有估 | **地號對不到公司**，財報也不揭露地號。公司持有的不動產改用季報 XBRL 的合計（[不動產持有](#整包的資產負債表與現金流量表)） |

[#1458](https://github.com/YiCheng0608/stock-lab/issues/1458) 實測過、決定暫不收的（[回報 7591263387](https://github.com/YiCheng0608/stock-lab/issues/1458#issuecomment-7591263387)第 ①、③、④ 節，[決定 7591295921](https://github.com/YiCheng0608/stock-lab/issues/1458#issuecomment-7591295921)、[決定 7591638840](https://github.com/YiCheng0608/stock-lab/issues/1458#issuecomment-7591638840)第 3 項）：

| 資料 | 端點 | 最早可得 | 成本 | 為什麼暫不收 |
| --- | --- | --- | --- | --- |
| 海關進出口 HS 11 碼逐月明細 | 關務署關港貿單一窗口 `portal.sw.nat.gov.tw` 的 GA30 查詢頁；GA29 只有當年各月表與 2019～2025 年表 zip；data.gov.tw 6053 只有總額 | 沒有查（查詢頁要驗證碼） | — | **有驗證碼**，不自動抓；頁尾「未經允許請勿任意轉載、複製或做商業用途」，原始資料要付費訂購。GA32 寫逐月發布，有初值與終值，每年 2 月、9 月修正。產品別改用[財政部進出口貿易統計](#財政部進出口貿易統計)（HS 21 類與主要貨品） |
| 公司董監事名單（商工登記） | 經濟部商業發展署 `GET https://data.gcis.nat.gov.tw/od/data/api/4E5F7653-1B91-4DDC-99D5-468530FAE396?$format=json&$filter=Business_Accounting_NO eq <統編>`：職稱、姓名、所代表的法人、持股 | **只有現況**，沒有日期與歷史 | 一家 1 個請求 | 回測用不上；[規範頁](https://data.gcis.nat.gov.tw/od/rule)寫系統介接要填告知書、登記 IP 白名單，而且有每日上限。姓名沒有遮蔽，也沒有身分證號 |
| 上市櫃公司赴中國大陸投資事業名錄 | data.gov.tw 7077 | 年度快照，沒有歷史版本 | 1 個檔 | 季報的[赴大陸投資表](#整包的資產負債表與現金流量表)每季都有、含下市股，0 個請求 |
| 董監事持股餘額明細（月，含法人代表人） | MOPS `POST https://mopsov.twse.com.tw/mops/web/ajax_stapap1`（`co_id`、民國 `year`、`month`）；開放資料 `t187ap11_L/O/P/R.csv`（data.gov.tw 22811、22812、104212、107015）只有最新月 | 2010-12 有（2330，只送過 1 個請求）；更早沒有查 | 每年 12 月一份 × 約 1,900 檔 × 22 年 ≈ 4.2 萬個請求、約 41 小時、raw 約 1 GB | **robots.txt 全站禁止**（見下方），新用途不抓（使用者 2026-12-22 決定，見[MOPS 舊站與電子書的搬移](#mops-舊站與電子書的搬移)）。一列一個「職稱＋身分」（董事本人、董事之法人代表人、獨立董事本人…），欄位是姓名、選任時持股、目前持股、設質、配偶未成年子女與關係人持股。研究 DB 的[內部人轉讓申報](#內部人持股設質與轉讓申報)只有申報轉讓的人，單一年內同一姓名在 2 檔以上的只有 10～15 個，算不出董事網路中心度 |
| 年報全文（風險事項、董事資料、主要商品之銷售地區） | TWSE 電子書 `POST https://doc.twse.com.tw/server-java/t57sb01`（`mtype=F`）；一家一年一份加密 PDF | 沒有查 | 一家一年約 3 個請求 × 約 1,800 檔 × 17 年 ≈ 9 萬個請求；一份約 4～5 MB（#1450 實測），約 3 萬份合計 100 GB 以上 | **robots.txt 全站禁止**（見下方），而且全量 PDF 超過主機磁碟。財報的文字段改用 XBRL（[轉投資、赴大陸投資與文字段](#整包的資產負債表與現金流量表)），但沒有風險事項 |

- **robots.txt**：`mopsov.twse.com.tw`（Last-Modified 2014-04-01）對 `User-Agent: *` 是 `Disallow: /`，只放行 bingbot 的 `/mops/web`；`doc.twse.com.tw`（2010-05-03）對 `User-agent: *` 是 `Disallow: /`；新站 `mops.twse.com.tw` 與 `mopsfin.twse.com.tw` 沒有 robots.txt（404）。現有 collect 與回補暫時照舊、逐步搬走，新用途不加（使用者 2026-12-22 決定，見[MOPS 舊站與電子書的搬移](#mops-舊站與電子書的搬移)）。

[#1479](https://github.com/YiCheng0608/stock-lab/issues/1479) 實測過、決定暫不收的（[回報 7604046377](https://github.com/YiCheng0608/stock-lab/issues/1479#issuecomment-7604046377)第 1、3-1 節，[決定 7604089316](https://github.com/YiCheng0608/stock-lab/issues/1479#issuecomment-7604089316)第 1、4 項）：

| 資料 | 端點 | 最早可得 | 成本 | 為什麼暫不收 |
| --- | --- | --- | --- | --- |
| 營利事業政治獻金（擬參選人、政黨收到的逐筆捐贈） | 監察院在 data.gov.tw 上架的「XX 年 XX 選舉政治獻金會計報告書（首次申報）」「XX 年度政黨政治獻金會計報告書」（例：[128923](https://data.gov.tw/dataset/128923) 107 年直轄市議員、[160190](https://data.gov.tw/dataset/160190) 111 年縣（市）長、[168061](https://data.gov.tw/dataset/168061) 第 11 屆立委、[175227](https://data.gov.tw/dataset/175227) 113 年度政黨）；metadata `GET https://data.gov.tw/api/v2/rest/dataset/<id>`，下載網址指回平台 `GET https://ardata.cy.gov.tw/api/v1/Search/download?ElectionName=<選舉名稱>&ElectionArea=<縣市>&AccountNumber=&YearOrSerial=<1 首次申報；政黨是民國年度>&Version=&SearchType=<2 擬參選人、4 政黨>&DownloadType=3`，一個縣市一個 ZIP | 2018 年地方選舉（捐贈交易日 2018-04-28 起）。修法前 93～107 年的報告書，平台首頁說只有「收支結算表」（每人一列合計、沒有捐贈者），逐筆明細要向監察院申請查閱。2020 年（109 年）立委與總統的首次申報不在 data.gov.tw，111 年直轄市長也沒找到 | 只收直轄市長與議員、縣（市）長與議員、立委、總統的首次申報與政黨年度，約 120～150 個 ZIP、約 9 分鐘、50～80 MB；營利事業的列約 4～6 萬 | **段長下限**：照現行[分段](spec/evidence.md#分段)規則，探索段到 2019-12-31、少於 500 日就無法判定。保守可得日是投票日＋9 個月（見下），2018 那屆是 2019-08-26，到 2019-12-31 只剩 92 個平日，任何假設都一定無法判定。這是現行分段規則造成的：分段規則改了，或要只做前瞻紀錄時，拿 #1479 的評估開單，不用重查來源。另外：捐贈資格限制會和獲利類假設重疊、一屆只有一個名單、檔案是最新更正後的版本、平台須知和開放授權不一致（見下） |

- **欄位**：ZIP 內 `incomes.csv`（收入明細，UTF-8 BOM）有交易日期（民國 `YYYMMDD`）、收支科目（`營利事業捐贈收入`、`個人捐贈收入` 等）、捐贈者名稱、**身分證／統一編號**、收入金額、捐贈方式、存入專戶日期、返還／繳庫、更正註記、資料更正日期；地址遮到區。營利事業的列都有完整 8 碼統編（2026-12-11 抽 25,662 列，只有 1 列不是），個人身分證號是遮罩的。收支結算表一位擬參選人一列，有申報日期與更正日期。
- **對到上市櫃**：統編對今天的 `t187ap03_L`／`mopsfin_t187ap03_O`。抽樣：2018 直轄市議員 164 家、2022 縣市長＋直轄市議員 184 家、2024 立委 91 家、2024 政黨年度 8 家。申報書不是倖存者名單，但已下市公司不在今天的主檔，要另補當時的統編；子公司名義的捐贈也要另做對照。
- **資格限制**：政治獻金法第 7 條第 1 項第 1、3、7 款與第 2 項（政府持股達 20%、前一年度財報有累積虧損未彌補、外國人占股東權 30% 以上的營利事業不得捐贈）；原文在 #1479 回報第 1-1 節。所以「有捐」的公司前一年度一定沒有累積虧損，和獲利類的假設重疊。
- **可得日**：第 21 條，擬參選人投票日後 3 個月內申報、政黨年度結束後 5 個月內申報，監察院在申報截止後 6 個月內公開。查不到每位擬參選人實際公開的日子（data.gov.tw 的上架日比申報期限還早、檔案持續重產），所以保守取**投票日＋3 個月＋6 個月之後第一個交易日**，政黨是次年 11-30 之後第一個交易日。收支結算表有更正日期到 2026 年的，檔案不是當時公開的版本。
- **授權不一致**：data.gov.tw 各資料集寫「政府資料開放授權條款－第 1 版」、免費；平台 `ardata.cy.gov.tw` 首頁的「使用須知」對話框寫「於本平臺所查閱之資料，不得作為提供營利、徵信或其他不正當目的之使用」「基於個人的使用目的限度內，得瀏覽本平臺、使用列印或下載方式複製擷取內容…」，進站要照抄 4 碼驗證碼按「同意」。平台沒有 robots.txt。照 [#548](https://github.com/YiCheng0608/stock-lab/issues/548) 的前例，平台的查詢 API 沒有送請求，只抓 data.gov.tw 列出的下載網址（2026-12-11 共 53 個 ZIP，都是 200）。監察院是新機構，之後要開單時先由統籌轉問使用者。

[#1483](https://github.com/YiCheng0608/stock-lab/issues/1483) 實測過、決定暫不收的（[回報 7605214152](https://github.com/YiCheng0608/stock-lab/issues/1483#issuecomment-7605214152)第 1、3-1 節，[決定 7605420726](https://github.com/YiCheng0608/stock-lab/issues/1483#issuecomment-7605420726)第 1、6 項）：

| 資料 | 端點 | 最早可得 | 成本 | 為什麼暫不收 |
| --- | --- | --- | --- | --- |
| 台灣國際品牌價值排名（年，Interbrand 鑑價） | 經濟部產業發展署「台灣品牌耀飛計畫」（台灣經濟研究院執行）`GET https://keid.nat.gov.tw/branding-taiwan/BrandValue/?id=<年度 id>`；年度 id 是 32 碼，從同頁的年份下拉選單取，不寫死。舊網址 `www.branding-taiwan.tw` 已是停放網域。欄位：排名、品牌、產業類別（用語每幾年換一次）、品牌價值（億美元）；表頭的「公司名稱」欄沒有值。只有主榜，2020 年起的「潛力之星」只在新聞 | 官方 2013 年（下拉 2013～2025）；更早只有新聞（2003 首屆前 10、2010～2012 前 20，2006～2009 沒找到） | 全部 14 個請求（13 頁＋取 id 的首頁）、< 1 MB；之後每年 1～2 個 | **名單幾乎不換**：每份上市櫃 17～24 家，相鄰兩份共同 14～20 家（2013、2016、2022、2025 四份聯集 32 家、四份都在 12 家），等於一個少換股的大型股籃子。**新上榜事件太少**（2013→2016 三年 4 家）。**沒有官方公布日**：新聞的公布日在名單年度 Y 的 10 月～Y+1 年 1 月 5 日，2013、2014、2020 查不到日，要用保守的 Y+1 年 1 月最後一個交易日。**條款只到合理範圍內引用**（見下） |

- **條款**：`keid.nat.gov.tw/branding-taiwan/statement/` 的「政府網站資料開放宣告」不是開放授權條款，寫網站內容受著作權法保護，「報導、評論、教學、研究或其他正當目的，在合理範圍內，得重製、公開播送或公開傳輸…引用時，請註明出處」。沒有 robots.txt（回首頁）。2026-12-11 送 8 個請求，都是 200。
- **對到上市櫃**：品牌名要人工對公司（例：合勤科技是 3704 合勤控、中國信託是 2891、克麗緹娜是 4137）；趨勢科技、旺旺只在海外上市，2013 年另有康師傅 TDR。抽到的四份沒有之後下市的公司。
- 經濟部產業發展署是新機構（同上面 #1459 那一段）；之後要開單時先由統籌轉問使用者。

[#1555](https://github.com/YiCheng0608/stock-lab/issues/1555) 實測過、決定暫不收的（[回報 7646316061](https://github.com/YiCheng0608/stock-lab/issues/1555#issuecomment-7646316061)第 1 節、[提問 7646412808](https://github.com/YiCheng0608/stock-lab/issues/1555#issuecomment-7646412808)第 0、2 節，[決定 7646474781](https://github.com/YiCheng0608/stock-lab/issues/1555#issuecomment-7646474781)第 3、6 項）：

| 資料 | 端點 | 最早可得 | 成本 | 為什麼暫不收 |
| --- | --- | --- | --- | --- |
| World Bank 原物料價格（Pink Sheet，月） | 先 `GET https://www.worldbank.org/en/research/commodity-markets` 取連結，再 `GET https://thedocs.worldbank.org/en/doc/<雜湊>/related/CMO-Historical-Data-Monthly.xlsx`（雜湊每次發布會換）；`Monthly Prices` 71 個序列（原油、煤、天然氣、農產、木材、橡膠、肥料、金屬、貴金屬，名目美元），另有 `Description`（規格與報價來源）、`Mismatch Details`（本版和上一版逐格不同處） | 1960-01（WTI 1982、日本 LNG 1977）；71 個序列裡 66 個 2005 年起沒有缺月 | 2 個請求、0.6 MB；之後每月 2 個 | 月資料，不合原物料假設的期間（文獻是 2～6 週）；`Description` 的報價來源多是 Bloomberg、S&P Global 等第三方，資料集條款（未標示者 CC BY 4.0）另有「第三方資料可能不得轉散布」的例外，適用到哪些序列沒查到（資料目錄 `datacatalogapi.worldbank.org` 回 `429`，停手）；油價已有 EIA。只有最新版，規格會換（澳洲煤 2022-02 改期貨、歐洲天然氣 2015-04 改 TTF）。World Bank 是新機構 |
| 能源署國際原油價格（日） | `GET https://www2.moeaea.gov.tw/oil111/csv/GlobalOilOpenData.csv`（data.gov.tw [6029](https://data.gov.tw/dataset/6029)）：西德州、杜拜、布蘭特 | 2000-01-03；2005 年起 WTI 69 天、杜拜 30 天、布蘭特 34 天是 `N/A` | 1 個請求、0.2 MB | 和 EIA 重複，原始報價來源沒寫；`Last-Modified` 在週日，推定每週更新。能源署是經濟部的單位，經濟部的新來源還在等使用者（#1 [7591627401](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7591627401)） |
| 主計總處生產者物價基本分類指數（月） | `GET https://ws.dgbas.gov.tw/001/Upload/461/relfile/11525/230534/pr0701a1m.xml`（data.gov.tw [148439](https://data.gov.tw/dataset/148439)）：101 項，含石油及天然氣、鋼鐵、鋁、銅 | **2021-01**（開放資料只有新編的 PPI） | 1 個請求、2.6 MB | 太短，探索段沒有資料 |
| FRED／ALFRED（原物料序列） | `https://fred.stlouisfed.org/graph/fredgraph.csv?id=<序列>`；ALFRED 有歷次版本 | 沒量到 | — | 2026-12-12 robots.txt 的請求兩個 host 都被伺服器重置（HTTP/2 `INTERNAL_ERROR`），照規則停手；公有領域的油價序列就是 EIA 的數，用 EIA 原檔 |
| 台灣就業通職缺清單（事業單位的職缺） | 勞動力發展署 `GET https://free.taiwanjobs.gov.tw/webservice_taipei/Webservice.ashx?count=<n>`（data.gov.tw [44062](https://data.gov.tw/dataset/44062)；參數只有縣市、郵遞區號、職業、筆數、格式，每次最多 1,000 筆）：職務、雇用人數、應徵截止日、公司名稱、職缺更新日期 | **只有刊登中的職缺**，沒有日期參數、沒有歷史；資料集 2017-03 上架 | 每天約全台職缺數 ÷ 1,000 個請求 | 查不到 2017 年底以前的歷史，已下市公司當年的職缺也查不到；**沒有統一編號、刊登日與產業別**，要用公司名稱對。從某天起每天存，探索段（到 2019-12-31）永遠不夠 500 日。勞動力發展署是勞動部的單位（勞動部已有[職類別薪資調查](#職類別薪資調查)），是同部會的新用途 |
| 各業廠商職缺數、職缺率 | 主計總處 `GET https://ws.dgbas.gov.tw/001/Upload/461/relfile/11525/230513/mp05005.xml`（data.gov.tw [9857](https://data.gov.tw/dataset/9857)；職缺率 9858） | 1997-02 起每年 2、8 月兩次，2023-11 起每季 | 1 個請求、0.1 MB | **只到大行業**（19 個），不是事業單位，量不到公司的招募率 |
| 國內原物料的現行牌價 | 中油 `GET https://vipmbr.cpc.com.tw/opendata/sixtypeoillistprice`（data.gov.tw 166537）、石化特定用途參考牌價（36512：乙烯、丙烯、丁二烯、苯）；工程會大宗資材 `GET https://pcic.pcc.gov.tw/pwc-web/api/service/opendata-file/document/鋼筋.csv`（6820；H 型鋼 6577、鋼板 6578，Big5）；能源署公用天然氣售價（25548） | **只有現行**；工程會的檔 2026-12-12 還是 2026-04 一個月 | 各 1 個請求 | 沒有歷史（中油只有液化石油氣有歷史檔，2020-12 起不再調）；中油網站的歷史油價頁 `historyprice.aspx?n=2890` 回 404 |

[#1556](https://github.com/YiCheng0608/stock-lab/issues/1556) 實測過、決定暫不收的藥品與醫療器材許可證、臨床試驗與健保收載（[回報 7646592706](https://github.com/YiCheng0608/stock-lab/issues/1556#issuecomment-7646592706)、[補充 7646811936](https://github.com/YiCheng0608/stock-lab/issues/1556#issuecomment-7646811936)，[決定 7646781175](https://github.com/YiCheng0608/stock-lab/issues/1556#issuecomment-7646781175)；2026-12-12 共 23 個請求）。腳本與只含計數的輸出在 `evidence/1556/`（原檔不存：含持有人名稱，1 個請求可重抓）：

| 資料 | 端點 | 最早可得 | 成本 | 為什麼暫不收 |
| --- | --- | --- | --- | --- |
| 食藥署 藥品許可證、醫療器材許可證 | data.gov.tw [9122](https://data.gov.tw/dataset/9122)、[9576](https://data.gov.tw/dataset/9576)：`GET https://data.fda.gov.tw/data/opendata/export/36/csv`（藥品）、`…/export/68/csv`（醫材），各 1 個請求回全量 zip。欄位：許可證字號、註銷狀態／日期／理由、發證日期、有效日期、許可證種類、醫材級數、品名、成分、**申請商名稱與統一編號**（96% 有）。開放授權第 1 版；robots.txt 404 | 藥品發證日 1963 起（66,580 張）；醫材（去重後的張數）2000～2004 每年 254～636 張，**2005、2006 年 8,044、7,044 張**，2007 年 2,517 張（「壹字」字號 2005 年才出現，1 級醫材一批發證，法規依據沒查到；這兩年的證約七成後來註銷；醫材最早 5 張寫 1911～1920 年，疑為日期鍵錯）。已註銷、已廢止的證都在（不是倖存者名單） | 2 個請求（zip 10.1 MB、16.5 MB）；每週同步、沒有上架時間 | **方向**：核准公告的正報酬在公告當天（Sharma & Lacey 2004；Hwang 2013 正面事件隔天部分回吐），Hamill 等 2018 指 FDA 核准後的報酬是事件日定錯；沒有找到公告後漂移，引擎吃不到。水準型「近 12 個月新證件數」和商標 TM1（[商標公報](#商標公報)）同是「新產品被低估」的機制，先用 TM1；**使用者不同意商標公報時，這個理由就不在，由統籌在 #1314 加一列重評**。**只有今天的快照**：持有人是現在的、移轉後的承接查不到；發證日部分被改寫（比字號前後晚一年以上：藥品 `衛署藥輸字` 6.7%、`衛署藥製字` 3.2%，醫材 `衛署醫器輸字` 0.8%、`衛署醫器製字` 1.7%，`衛部` 字號 0.2～0.6%）。沒有新藥、學名藥的欄。對到今天的上市櫃（統編）：探索段 2014～2019 約 172 家、驗證段約 190 家（上限）。個人持有的證只計數（醫材 26 張、藥品 41 張） |
| 健保署 健保用藥品項（含歷次支付價） | data.gov.tw [23715](https://data.gov.tw/dataset/23715)：`GET https://info.nhi.gov.tw/api/iode0000s01/Dataset?rId=A21030000I-E41001-001`（CSV 96.6 MB）。欄位：藥品代號、名稱、成分、**支付價、有效起訖日**（每次價格一列）、藥商（只有名稱）、ATC。開放授權第 1 版；robots.txt 404 | 1995-03（健保開辦）；已取消給付的代號留著（最後一列支付價 0），不是倖存者名單 | 1 個請求 | 新收載（代號第一次生效）對到上市櫃 2016～2026 每年 9～15 家、20～35 個公司日，名單 20 檔不夠，多是學名藥；方向同上一列。2014～2015 有 10 個一天 ≥ 300 個代號的集中日（共 7,788 個，例 2014-08-01 1,365 個、2015-02-01 1,517 個），疑似重新編碼、原因沒查證，要用時以代號裡的許可證號判同一品項。藥商名以食藥署的「名稱→統編」對（875 個名稱查得到 831 個）。歷次藥價調整本單沒排用途 |
| FDA 藥品核准（Drugs@FDA）、醫材 510(k)／PMA（openFDA） | `https://download.open.fda.gov/drug/drugsfda/drug-drugsfda-0001-of-0001.json.zip`（9.4 MB；清單 `https://api.fda.gov/download.json`）；`GET https://api.fda.gov/device/510k.json?search=country_code:TW+AND+decision_date:[…]&count=applicant.exact`（bulk 238 MB 太大）。不要金鑰：每 IP 每分鐘 240、每天 1,000 個請求。資料 CC0（[open.fda.gov/license](https://open.fda.gov/license)），服務條款全文沒讀到，沒有找到禁止自動化存取的條款 | Drugs@FDA 1939 起；台灣的 510(k) 1984 起，2002 起每年 33～83 件 | 約 5 個請求 | 台灣上市櫃（含子公司）每年藥品原始核准 0～6 件、510(k) 約 6～10 家（估計），樣本不夠；sponsor／applicant 是現在的英文名，要人工對照；方向同第一列。**PMA 沒有國別欄**（只有地址文字；510(k) 有 `country_code`），`search=applicant:TAIWAN` 回 404（台灣公司英文名多不含 Taiwan，這個查法本來就漏），要找台灣的 PMA 得抓 bulk（21.4 MB）依地址判斷，沒做 |
| 臨床試驗：食藥署「台灣藥品臨床試驗現況」、國內執行臨床試驗名單 | data.gov.tw [177198](https://data.gov.tw/dataset/177198)（`…/export/205/csv`，zip 45 MB，食藥署提供、開放授權第 1 版、每月更新、2026-02 上架）；[9831](https://data.gov.tw/dataset/9831)（`…/export/103/csv`） | 177198：預計起日 2004 起（5,763 件），舊試驗留在檔裡，但沒有狀態欄、沒有總數可比，完整不完整不知道；9831：1998～2021，330 列 | 2 個請求 | **沒有事件日**：177198 只有申請者、期別、**預計**起訖，沒有核准日、結果日，只有現況一份；對到上市櫃每年 5～12 家（申請者多是 CRO、外商）。9831 停在 2021。醫藥品查驗中心「臨床試驗資訊網」（`www.cde.org.tw`）沒查內容與條款 |
| ClinicalTrials.gov API v2 | `https://clinicaltrials.gov/api/v2/studies` | 網站 2000 年上線（沒有實測） | — | **robots.txt `Disallow: /api/`**（只放行網站自己用的 `/api/int/`、`/api/seo/`），照 #1453 決定不請求；使用條款頁是 SPA，沒讀到。它是這幾個來源裡**唯一有結果張貼日與版本歷史**（某天看得到的內容）的，之後要重評臨床試驗時先看它的 robots.txt 與條款 |

[#1646](https://github.com/YiCheng0608/stock-lab/issues/1646) 實測過、決定暫不收的（[回報 7840291718](https://github.com/YiCheng0608/stock-lab/issues/1646#issuecomment-7840291718)、[決定 7840350486](https://github.com/YiCheng0608/stock-lab/issues/1646#issuecomment-7840350486)；2026-12-18 公開端點 31 個請求、3.3 MB，XBRL 讀研究 raw 已存的整包、0 個請求）。四類的最早可得都在 2017 年底以後或沒有公司層級的來源，照[策略證據](spec/evidence.md)「分段」探索段一定無法判定；不登記的主要理由也不是資料（全市場時點、做多沒有截面文獻、和第五十四輪 BS1／BS2、F3／BD1、第五十一輪同機制，見回報 AC-2）。腳本、輸出與抽樣原始檔在 `evidence/1646/`：

| 資料 | 端點 | 最早可得 | 成本 | 為什麼暫不收 |
| --- | --- | --- | --- | --- |
| SITCA 基金配息資料（月，依除息日） | `POST https://www.sitca.org.tw/ROC/Industry/IN2213.aspx?pid=IN2222_03`（ASP.NET 表單：`ddlQ_YM`＝`YYYYMM`、`rdo1`＝`rbType`、`ddlQ_CLASS`＝類型代號；換年月後第一個 POST 回全部類型，同[基金規模與申購買回](#基金規模與申購買回)）。欄位：基金類型、基金統編（帶級別尾碼，就是 `fund_flows_monthly.fund_id`，AA1 2022-06、2026-10 都 100% 對到）、名稱、配息幣別、配息基準日、除息日、收益分配發放日、每單位分派金額；沒有配息率與總額 | **2022-06**：下拉只有最近 54 個月，**滾動刪除**（`IN2201` 不刪）。2026-10 全部類型 1,605 列、AA1 19 列、AH11 23 列；2022-06 AA1 5 列 | 一個年月 2 個 POST（全部類型約 1.5 MB） | 探索段 0 期，回不去；文獻是全市場時點（Hartzmark & Solomon 2025, *AER* 115(9)）或沒有個股價格效果（Harris, Hartzmark & Solomon 2015, *JFE* 116(3)），做多沒有截面文獻。使用條件同[投信基金持股](#投信基金持股) |
| 台電歷年售電量與平均單價（年） | data.gov.tw [6064](https://data.gov.tw/dataset/6064)：`GET https://service.taipower.com.tw/data/opendata/apply/file/d003001/001.csv`（政府資料開放授權條款第 1 版、免費、每年更新）。欄位：電燈、電力售電量與用戶數、電燈、電力與合計平均單價（元／度） | **1951～2025** | 1 個請求、9.6 KB | 年平均，沒有費率與生效日，年內的調整分不出；台電是新機構。歷次調整的費率與生效日沒有官方一覽（[評估過沒有免費來源的資料](#評估過沒有免費來源的資料)）。同機構的「電價調整近況」（17081，`…/d007010/001.odt`）只有最近一次、「各類電價表」（17060，`…/d007008/001.json`）只有現行、「電價及單位成本結構比較」（30242）只有 3 年。`service.taipower.com.tw/robots.txt` 404；`www.taipower.com.tw/robots.txt` 回 202、0 位元組（判斷不了），沒有請求那個 host |
| 全市場整戶擔保維持率（日） | 證交所「台股儀表板」（2026-09-23 上線，新聞轉述：全市場擔保維持率、追繳處分戶數與金額，每日更新；網址沒查、沒有請求） | 2026-09 起（歷史深度沒查） | — | 太新；之前官方沒有每日公布，民間的「大盤融資維持率」是以總量推估、口徑不同。門檻沿革見[融資成數](#融資成數) |
| 使用權資產（季底） | 研究 raw 已存的季度 XBRL 整包（[下市股的季度 EPS](#下市股的季度-epsxbrl-整包)），合計元素 `RightofuseAssets`（小寫 `of`；分項 `RightOfUseAssets…Net` 等只有 2～6% 的公司有標，銀行另有 `RightOfUseAssets`） | **2019Q1**（IFRS 16）；2018Q4 以前 0 家。一般業 2019Q1 1,558／1,674、2021Q4 2,231／2,339、2024Q4 2,420／2,519 家；證券、銀行、金控、其他格式都有；**保險業三季都沒有這個元素**（只有 `LeaseLiabilities`）。含之後下市的公司 | 0 個請求；加欄是 `statements-apply` 的小改 | 探索段只有 3 個事件日（2019-05-15～2019-11-14）；[策略證據](spec/evidence.md)第五十一輪的主要理由（Tuzel 等權不顯著、反面證據）不是資料。租賃負債已在 `quarterly_statements`（上面的 0050 17 欄） |

[#1653](https://github.com/YiCheng0608/stock-lab/issues/1653) 實測過、決定暫不收的公司所在地（[回報 7849427337](https://github.com/YiCheng0608/stock-lab/issues/1653#issuecomment-7849427337)、[提問 7849441426](https://github.com/YiCheng0608/stock-lab/issues/1653#issuecomment-7849441426)、[決定 7849460138](https://github.com/YiCheng0608/stock-lab/issues/1653#issuecomment-7849460138)；2026-12-19 公開端點 85 個請求、約 1.3 MB，`t187ap03_L`、XBRL 整包與 `events` 讀研究 raw 與研究 DB、0 個請求）。資料能做到在市公司的縣市，但做不到時點：沒有地址的變更歷史，下市股大多查不到。不收的主要理由不是資料：
- Parsons, Sabbatucci & Titman (2020), "Geographic Lead-Lag Effects", *Review of Financial Studies* 33(10), 4721–4770（同城、不同產業的報酬領先落後）是長短組合，做多那一邊沒有核到；台股與其他亞洲市場沒有找到複製。
- 排序鍵（同縣市其他產業的上月報酬）每天只有約 13 個值，台北＋新北占成員約一半；新竹市半導體占 46～49%、新竹縣 39～42%、桃園電子零組件約三分之一，地理和產業重疊。
- Hong, Kubik & Stein (2008) 講的是評價水準，Pirinsky & Wang (2006) 講的是同期共動，都不是報酬預測。

腳本、輸出與抽樣原始檔在 `evidence/1653/`：

| 資料 | 端點 | 最早可得 | 成本 | 為什麼暫不收 |
| --- | --- | --- | --- | --- |
| 公司所在地（今天的地址） | 上市 `t187ap03_L` 的 `住址`（研究 raw 已存）；上櫃的 OpenAPI `mopsfin_t187ap03_O` 的 `Address` **只有英文**，中文讀 MOPS 開放資料 `GET https://mopsfin.twse.com.tw/opendata/t187ap03_O.csv`（欄位同 `_L`，557 KB，`mopsfin` 的 robots.txt 404）。兩邊都有統編（`營利事業統一編號`）與 `外國企業註冊地國` | 只有抓取當天的現況，只有在市公司。研究 raw 現存 5～7 份快照（`出表日期` 1151113～1151119），沒有一家改過地址 | 0～1 個請求 | 本國公司 1,865 家：縣市 99.0% 能解析，例外是開頭郵遞區號、異體字「巿」、園區前綴、只寫區名；只寫「新竹科學園區」分不出市縣的 17 家，「北市」2 家。鄉鎮市區：上市 82.8%、上櫃 89.5%。`住址` 不一定是登記地（1301 台塑寫台北，登記地在高雄）。-KY 131 家中 49 家是國外地址（開曼註冊處或海外營運地）。縣市改制的舊名（台北縣、桃園縣等）一對一對到今天的縣市 |
| 商工登記公司基本資料（登記地址） | 經濟部商業發展署 `GET https://data.gcis.nat.gov.tw/od/data/api/5F64D864-61CB-4D0D-8AD9-492047CC1EA6?$format=json&$filter=Business_Accounting_NO eq <統編>`（應用一）；依名稱 `…/6BBA2268-1367-4B42-9CCA-BC17499EBE8C?$filter=Company_Name like <全名> and Company_Status eq <狀態碼>`（**狀態碼必填**，01 核准設立、04 解散、07 合併解散等 33 種，名稱用「臺」）。欄位：`Company_Location`（能分出新竹市、縣）、`Company_Status_Desc`、`Company_Setup_Date`、`Change_Of_Approval_Data`（最後一次變更登記日，不分是不是地址） | **只有現況**：存續的下市公司給今天的登記地址，不是下市當時的；**合併解散的地址是空的**（2822 中國農民銀行、2343 精業）。下市股抽 13 檔，查到 10 檔 | 一家 1 個請求，下市股要猜狀態碼 | 時點問題解不了；在市公司的縣市用 `t187ap03` 已夠。[規範頁](https://data.gcis.nat.gov.tw/od/rule)寫系統介接要填告知書、登記 IP 白名單，而且有每日最大介接次數與同時連線數（本次沒有申請，小量請求都回 200）；用在研究 DB 是新用途。robots.txt 404 |
| XBRL 公司沿革的註冊地址（季） | 研究 raw 已存的季度 XBRL 整包（[下市股的季度 EPS](#下市股的季度-epsxbrl-整包)），附註 `tifrs-notes:HistoryAndOrganization` 的文字（例「註冊地址為新北市中和區…」）；沒有地址的 element（`tifrs-notes:Location` 是被投資公司的所在地區） | **2013Q1**，含之後下市的公司；可得日同季報的法定期限。地址帶縣市的報表：2014Q4 501／2,123、2018Q4 539／2,449、2024Q4 759／2,722（約 23～28%） | 0 個請求 | 只有約四分之一的公司寫。同一定義兩季都有寫的公司，縣市不同：2014Q4→2018Q4 2.5%、2018Q4→2024Q4 3.4%、2014Q4→2024Q4 5.2%（約每年 0.5%）。少數寫了變更年月（2103 台橡「民國一○五年六月變更為高雄市…」）。有能登記的假設時再開 0 個請求的解析單 |

[#1655](https://github.com/YiCheng0608/stock-lab/issues/1655) 實測過、決定暫不收的人口年齡結構與各年齡層的消費（[回報 7850656507](https://github.com/YiCheng0608/stock-lab/issues/1655#issuecomment-7850656507)、[提問 7850659216](https://github.com/YiCheng0608/stock-lab/issues/1655#issuecomment-7850659216)、[決定 7850692324](https://github.com/YiCheng0608/stock-lab/issues/1655#issuecomment-7850692324)；2026-12-19 公開端點 73 個請求、約 11.2 MB，[產業關聯表](#產業關聯表)與官方產業的成員表讀研究 DB 與研究 volume、0 個請求）。資料、時點與段長都夠，不收的理由在假設本身（DellaVigna & Pollet 2007 的做法：當年的單齡人口乘存活率推 5～10 年後各年齡組的戶數，再乘各年齡組的每戶消費，得各消費類的需求成長）：
- **名次幾乎不動**：照上面的做法試算 2010～2025 年，只用每年年初可得的資料，第 1、2 名每年都是醫療保健與住宅；名次只在換一份家庭收支或生命表時才動。各類的年化成長差距只有 0.6～1.1 個百分點。
- **類別太粗**：家庭收支只有 7 個戶長年齡組、11～13 個消費大類，對得到的官方產業約 10 個。所以訊號實際上是固定押 22 生技醫療、14 建材營造（＋23 油電燃氣）一個產業籃子，同[策略證據](spec/evidence.md)第五十四輪 BS1 的「部門太少」，而且更嚴重。住宅類約四成是自用住宅設算租金，對不到公司。
- **對到產業關聯表**：用 2023 年表的「民間消費 ÷ 總需要」與 [`io_sector_map.json`](../tools/research/io_sector_map.json) 算各產業碼的占比。30 個產業碼裡 ≥ 50% 的 2 個、30～50% 的 3 個，那 5 個產業碼的成員 2013-12 有 114 家、2024-09 有 197 家，約占成員的 8～10%。63 部門的使用表最早 2020-02-03 才可得，探索段拿不到。照使用條件只記計數。
- **文獻**：DellaVigna & Pollet (2007), "Demographics and Industry Returns", *American Economic Review* 97(5), 1667–1702（doi:10.1257/aer.97.5.1667）。作者版全文對做多那一邊只有一句 "depends more heavily on the long portfolio than on the short portfolio (results not shown)"，沒有數字；台股與其他亞洲市場沒有找到複製。

腳本、輸出與抽樣原始檔在 `evidence/1655/`；產業關聯表的逐部門值只在 `out/q3_io_members.private.*`，只存本機：

| 資料 | 端點 | 最早可得 | 成本 | 為什麼暫不收 |
| --- | --- | --- | --- | --- |
| 單一年齡人口（內政部戶政司、統計處） | 內政部公務統計 `GET https://statis.moi.gov.tw/micst/webMain.aspx?sys=220&kind=21&type=1&funid=c0110203&cycle=41&outmode=12&utf=1&compmode=0&outkind=3&fldspc=0,103,&codspc0=0,2,3,2,6,1,9,1,12,1,15,16,&codlst1=111&ym=<民國年月>&ymt=<民國年月>`（data.gov.tw [14226](https://data.gov.tw/dataset/14226) 備註的網址），回 CSV。一次最多 3 年，3 年約 1.45 MB。欄位：`人口數`（年／區域／性別）、`總計`、`0歲`～`99歲`、`100歲以上`、`不詳`。`license` 1；`statis.moi.gov.tw` 的 robots.txt 404 | **1992 年**（81 年）底起，2001 年起逐月；年資料就是年底數（2009～2025 年的年列都和 12 月列相同）。月底後 **10 日**公布，預告發布表寫沒有修正 | 全歷史約 12 個請求、約 17 MB | 上面的理由。內政部是新機構。之後有能登記的假設再補，不用先寫進研究 volume |
| 簡易生命表（內政部統計處） | [歷年簡易生命表—臺灣地區單一年齡](https://www.moi.gov.tw/cl.aspx?n=2982)，每年一個 `https://ws.moi.gov.tw/Download.ashx?u=…`：2009 年以前是 Big5 的 htm，2010～2016 年是 ods，2017 年起有 xlsx、ods、pdf。欄位：年齡、`qx`、`lx`、`dx`、`Lx`、`Tx`、`ex`，依兩性、男、女分。`www.moi.gov.tw`、`ws.moi.gov.tw` 的 robots.txt 都 404；內政部網站的資料開放宣告沒有讀 | 1951～1969、1981 年起；**單齡只到 84 歲，85 歲以上是開放組**。資料年後約 **9 個月**公布，預告發布表寫沒有修正 | 一年 1 個請求 | 只是推算人口的輔助，理由同上一列 |
| 人口推估（國發會，最新一版） | data.gov.tw [6101](https://data.gov.tw/dataset/6101)：`GET https://pop-proj.ndc.gov.tw/Common/Custom/Custom_GetOpenDatas.ashx/464/CsvClick/1AF8BC963E1CB6F5?sYear=<年>&eYear=<年>`（另有 `JsonClick`）。欄位：`推估情境`（高、中、低）、`西元年`、`民國年`、`性別`、`總計(人)`、`0歲`～。`license` 1。`pop-proj.ndc.gov.tw/robots.txt` 回 **403**（Cloudflare 挑戰頁），讀不到；之後沒有再請求這個 host | **只有最新一版**，沒有版本欄（2026-12-19 取得 2025～2070 年）。每 2 年在 8 月發布一版，新版取代舊版 | 1 個請求、289 KB | 做不到當時那一版（見[評估過沒有免費來源的資料](#評估過沒有免費來源的資料)的 #1655 點）。DellaVigna & Pollet 的做法用當年的單齡人口加存活率自己推，不需要它；用家庭收支的戶長年齡組時，戶長 ≥ 20 歲，10 年內也不需要出生率 |
| 家庭收支按經濟戶長年齡組別分（主計總處，未刊印結果表附表 3） | [未刊印報告之結果表—平均每戶](https://www.stat.gov.tw/News.aspx?n=3911&sms=11531)，每年一頁 `News_Content.aspx?n=3911&s=<id>`，檔案 `https://ws.dgbas.gov.tw/001/Upload/463/relfile/11531/<id>/159-164.ods`（也有 xls）。7 個戶長年齡組（未滿 30、30～34、35～39、40～44、45～54、55～64、65 歲以上），列是家庭戶數、所得、非消費支出與各消費大類的每戶金額（元）。政府資料開放授權條款第 1 版；`www.stat.gov.tw` 的 robots.txt 只擋 `*Create=1*`、`*state=1327FD6AD8DCDA52*` | **2006 年**（95 年）起可機讀，更早的「個人所得分配調查報告」只有 PDF 或掃描檔（沒有測）。新聞稿在調查年的**隔年 8 月中**（2011～2025 年的調查都在 8 月 12～20 日）；完整報告封面較晚（114 年報告寫 115 年 10 月） | 一年 1～2 個請求，一檔 16～37 KB | 上面的理由。**分類有斷點**：2006 年是舊的 12 類（外食在食品費裡）；2012～2021 年是 12 類（另有餐廳及旅館、教育）；2025 年是 13 類（改「資通訊」、分出「保險及金融服務」），兩次換分類的年分別在 2007～2011、2022～2025 年之間（沒有逐年核對）。統計表與未刊印結果表頁都附註「115 年 2 月 13 日更新相關統計表金額（影響科目為兼業薪資、本業薪資，其餘數據未受影響）重新上載」，現有的檔是修正後的版本。data.gov.tw [108265](https://data.gov.tw/dataset/108265) 只有最新一年的**消費總額**（依五等分位 × 年齡組），沒有消費大類，不能用。主計總處是現有機構，這是新用途 |

[#1720](https://github.com/YiCheng0608/stock-lab/issues/1720) 實測過、決定暫不收的創辦人經營（[回報 7899432719](https://github.com/YiCheng0608/stock-lab/issues/1720#issuecomment-7899432719)、[提問 7899433903](https://github.com/YiCheng0608/stock-lab/issues/1720#issuecomment-7899433903)、[決定 7899590874](https://github.com/YiCheng0608/stock-lab/issues/1720#issuecomment-7899590874)；2026-12-21 公開端點 36 個請求：Wikimedia 4 個、約 0.49 MB，文獻核對 32 個；XBRL 整包、`management_changes`、`events`、`insider_transfer_declarations` 讀研究 raw 與研究 DB、0 個請求）。要的是「創辦人是誰」與「每個時點創辦人是否仍任董事長或總經理」，兩關都過不了：創辦人名單沒有免費來源，當時的經營者只有今天的現任者，下市股兩樣都沒有（見[評估過沒有免費來源的資料](#評估過沒有免費來源的資料)的 #1720 點）。資料最早可得不到 2017 年底，照[策略證據](spec/evidence.md)「分段」一定無法判定。文獻：
- Fahlenbrach (2009), "Founder-CEOs, Investment Decisions, and Stock Market Performance", *Journal of Financial and Quantitative Analysis* 44(2), 439–466（doi:10.1017/S0022109009090139）：做多創辦人任 CEO 的公司，美國 1993～2002 年等權組合有異常報酬，管道是研發與資本支出較多。做多那一邊有文獻，但只有這一篇、10 年樣本；發表後 Gao & Jain (2011), *Journal of Banking & Finance* 35(7), 1669–1682 只有弱證據（只有高科技 IPO 顯著）。
- Adams, Almeida & Ferreira (2009, *Journal of Empirical Finance* 16(1))、Anderson & Reeb (2003, *Journal of Finance* 58(3)) 講的是績效，不是之後的報酬；Claessens, Djankov, Fan & Lang (2002, *Journal of Finance* 57(6)) 是東亞控制權偏離的評價折價（反面）。
- 台灣與其他亞洲市場沒有找到以創辦人經營預測報酬的研究，只有績效研究。

腳本、輸出與抽樣原始檔在 `evidence/1720/`（含姓名的中間檔只存本機，不搬）：

| 資料 | 端點 | 最早可得 | 成本 | 為什麼暫不收 |
| --- | --- | --- | --- | --- |
| Wikidata 的創辦人（P112）、執行長（P169）、董事長（P488）（Wikimedia，新機構） | SPARQL `https://query.wikidata.org/sparql`；API `https://www.wikidata.org/w/api.php`（`wbgetentities`）；`/wiki/Special:EntityData/<QID>.json`；條目頁 `/wiki/<QID>`（HTML） | 量不了 | 能用的只有一頁一個請求的條目頁，列舉 QID 要靠被擋的路徑；全量 JSON dump 是百 GB 等級 | **robots.txt 擋了所有能批次取資料的路徑**（2026-12-21）：`query.wikidata.org` 對所有 user-agent `Disallow: /sparql`、`/bigdata`；`www.wikidata.org` `Disallow: /w/`（只允許 `action=mobileview`）、`/api/`、`/wiki/Special:`。所以上市櫃有條目的家數、P112 的比例、P169／P488 帶起訖時間的比例、下市股都沒有量。樣本只有台積電 1 頁：P414 帶代號與上市起日、創辦人 2 位，執行長、董事長各只有現任 1 筆（有起日、沒有前任），不是 point-in-time。授權：結構化資料 CC0（`Wikidata:Licensing`），其他命名空間的文字 CC BY-SA 4.0 |
| XBRL 公司沿革的創辦人（季） | 研究 raw 已存的季度 XBRL 整包（[下市股的季度 EPS](#下市股的季度-epsxbrl-整包)），附註 `tifrs-notes:HistoryAndOrganization` 的文字 | **2013Q1**，含之後下市的公司；可得日同季報的法定期限 | 0 個請求 | 2013～2025 每年 Q4 都掃過：沒有一份寫「創辦人」「創始人」；「創立」幾乎都是「創立於民國 X 年」的日期。寫出「某自然人創立、設立」的每年只有 3～4 家（約 0.15%），研究 DB 有日線的只有 2 家，都是 1940～50 年代創立、都還在市。另有每年 95～116 份（4～5%）寫母公司分割或投資設立（法人創辦），只能排除、不能判定自然人創辦人 |
| XBRL 關係人附註的董事長、總經理（季） | 同上，附註 `tifrs-notes:NameOfRelatedParty`＋`RelatedPartyRelationship`（2018 年起才有；之前在 `OtherTransactionWithRelatedParties` 等的表格與文字裡） | 2013Q1（關係欄 element 2018 起） | 0 個請求 | 只有和公司有交易（替公司借款作保、租房給公司）的董事長、總經理才列，是選樣、不是覆蓋：關係欄寫「本公司董事長」本人的公司 2018Q4 28 家、2024Q4 310 家（約 12%），總經理、執行長本人 4、41 家；2014Q4 的表格規則對不上。有姓名，對人有同名問題；沒有創辦人 |
| 現任董事長、總經理＋經理人異動回推 | 上市 `t187ap03_L` 的「董事長」「總經理」、上櫃 `mopsfin_t187ap03_O` 的 `Chairman`、`GeneralManager`（正式 raw 每天一份）；研究 DB `management_changes`（[經理人異動](#經理人異動)） | 現任者只有 2026-09-08 起的快照、只有在市公司；異動公告 2004-02 起 | 0 個請求 | 2026-12-18 那份兩欄 100% 有填，董事長與總經理同名的 TWSE 213、TPEx 231 家，法人董事長 23、19 家；沒有創辦人欄。`management_changes` 沒有人名，而且不收選任、當選、推選：「董事會選任董事長」這類主旨 2013～2025 每年 365～575 則，分不出連任和換人。以今天的現任者加「之後沒有異動公告」往回推，2013 年底的日線母體能推回董事長的，當成都是連任是 52%、當成都可能換人只剩 8%（2023 年底 82%／19%）；總經理 20%（2023 年底 62%）。下市股沒有現任者，回推不適用；回推本身是用今天的人名決定過去，不是 point-in-time |

[#1862](https://github.com/YiCheng0608/stock-lab/issues/1862) 評估過、不當選股訊號的公司匯率曝險（[回報 8015162020](https://github.com/YiCheng0608/stock-lab/issues/1862#issuecomment-8015162020)；2026-12-24 唯讀掃研究 raw 已存的 55 包，0 個市場資料請求，沒有讀報酬）。覆蓋沒過事先寫死的門檻（探索段每季母體至少 50% 有值），分幣別部位與名次結構沒有查。腳本與輸出在 `evidence/1862/`：

| 資料 | 端點 | 最早可得 | 成本 | 為什麼不收 |
| --- | --- | --- | --- | --- |
| 財報的兌換損益（季，累計） | 研究 raw 已存的季度 XBRL 整包（[下市股的季度 EPS](#下市股的季度-epsxbrl-整包)）：現金流量表的未實現兌換損益調整 `UnrealizedForeignExchangeLossGain`（2017Q4 以前）、`AdjustmentsForUnrealisedForeignExchangeLossesGains`（2018Q1 起，同一科換名稱）；附註的淨兌換損益 `ForeignExchangeGainsLosses_n` | 現金流量表那一科 2013Q1；附註那一科 **2018Q1** | 0 個請求；掃 55 包約 35 分鐘 | 母體是法定期限當天均量 ≥ 1,000 張的 `stock`／`ipo`。三個元素任一有值的，2013Q1～2017Q4 每季只有 30.5～39.6%，加上損益表的兌換利益、損失科目也只有 43.8～52.1%；2018Q1 起 92.2～96.0%，但從那時起算，探索段（到 2019-12-31）只有 403 個交易日，不到 500。它是已發生的損益，不是分國家或分幣別的曝險；文獻（Bae, Da & Zurita 2024, *Management Science* 70(3), 1943–1969）用的是各國營收占比 × 各國貨幣報酬。**重開條件**：有公司層級、分國家或分幣別的營收或外幣部位，而且探索段每季母體至少 50% 有值 |

[#1610](https://github.com/YiCheng0608/stock-lab/issues/1610) 評估過、決定不收的 FinMind 近年籌碼、財報、產業鏈與 Alpha Vantage（[回報 7941599138](https://github.com/YiCheng0608/stock-lab/issues/1610#issuecomment-7941599138)、[回報 7941599885](https://github.com/YiCheng0608/stock-lab/issues/1610#issuecomment-7941599885)、[提問 7942165310](https://github.com/YiCheng0608/stock-lab/issues/1610#issuecomment-7942165310)、[決定 7942229341](https://github.com/YiCheng0608/stock-lab/issues/1610#issuecomment-7942229341)；2026-12-22～23 公開端點 146 個請求，官方值讀正式 DB）。FinMind 都是匿名、一次一檔，每小時 300 個請求，一次拿全市場要付費。同單另外兩項使用者已同意收：ADR 日線見[台股 ADR 日線](#台股-adr-日線)；上櫃三大法人早年（官方 2014-12-01 以前）是有條件地收、只進研究 DB，抽樣核對與回補見 [#1755](https://github.com/YiCheng0608/stock-lab/issues/1755)。腳本與輸出在 `evidence/1610/`：

| 資料 | 端點 | 最早可得 | 成本 | 為什麼不收 |
| --- | --- | --- | --- | --- |
| 近年籌碼與估值 | FinMind `TaiwanStockInstitutionalInvestorsBuySell`（三大法人）、`TaiwanStockMarginPurchaseShortSale`（融資券）、`TaiwanStockShareholding`（外資持股）、`TaiwanDailyShortSaleBalances`（借券賣出）、`TaiwanStockSecuritiesLending`（借券成交）、`TaiwanStockDayTrading`（當沖）、`TaiwanStockPER`（本益比、淨值比、殖利率） | 上市法人 2012-05-02、融資券 2001-01-02、外資持股 2004-02-12、借券賣出 2005-07-01、借券成交 2003-11-11、當沖 2014-01-06、估值 2005-09-02（都是 2330）；已下市的也有 | 全市場一天約 2,000 個請求，超過配額 | **和官方重疊，沒有新增**。抽上市、上櫃、已下市共 6 檔（借券賣出 3 檔、當沖 2 檔、估值 4 檔）：法人 72／72、融資券 72／72、借券賣出 27／27、當沖 18／18、估值 36／36 相同；外資持股 34／36，2 筆尚可投資比率差 0.01 個百分點。借券成交沒有比對。傍晚的到達時間見下表 |
| 上櫃外資持股早年 | FinMind `TaiwanStockShareholding` | 2004-08-04（抽 5483 一檔）；官方端點 2007-05-10 | 一檔 1 個請求 | 多出來的 2004-08～2007-05 幾乎沒有上櫃日線可配（2007-04-23 起，[各來源最早可得](#各來源最早可得)） |
| 財報與月營收 | FinMind `TaiwanStockFinancialStatements`、`TaiwanStockBalanceSheet`、`TaiwanStockCashFlowsStatement`、`TaiwanStockMonthRevenue` | 損益 1990-03-31（2311）、資產負債 2012-03-31、現金流量 2008-03-31、月營收 2002-01（2330） | 一檔 1 個請求 | 2013 年起和官方重疊，更早的**口徑不同，不能接在同一欄**：EPS 存單季值、股數變動後不追溯，逐季相加和官方累計只有 49／71 相同（差 0.01～0.12）；毛利沒扣未實現銷貨損益（8299）；金融業科目名不同，也缺股本合計與資本支出（2881）。月營收 194／194、累計營收 71／71 相同，但 `date` 是營收月的下個月 1 日，**不是公告日**；下市的 2311 月營收只到 2012-12（2018-04-30 下市） |
| 產業鏈分類、產業鏈資金流向 | FinMind `TaiwanStockIndustryChain`、`TaiwanStockIndustryChainMoneyFlow` | 分類沒寫；資金流向文件寫 1992-01-04 起（文件所載，沒有送請求） | **付費**：分類每月 NT$699（Backer）、資金流向每月 NT$999（Sponsor） | 專案不用付費來源；資金流向是用現在的分類回推，不是當時的分類 |
| Alpha Vantage 免費等級 | [`TIME_SERIES_DAILY`](https://www.alphavantage.co/documentation/)（文件所載，未實測） | 最近 100 筆；全部歷史與還原日線要付費。文件沒有點名 ADR | 免費，每天 25 個請求；金鑰要填 email 申請（沒有申請） | 和 FinMind 的 ADR 日線重疊、歷史更短。[條款](https://www.alphavantage.co/terms_of_service/)限個人非商業，現職於金融業者算商業用途；**能不能存進本機 DB 沒有寫** |
| Alpha Vantage 付費等級 | `TIME_SERIES_INTRADAY`，含美東 04:00～20:00 與隔夜時段（文件所載，未實測） | 沒有查 | **付費**，[每月 49.99 美元起](https://www.alphavantage.co/premium/)（每分鐘 75 次） | 專案不用付費來源；條款同上一列 |

FinMind 台股資料當天傍晚的到達時間，2026-12-22 實測有沒有當天那一列。**只量一天，只抽 2330、6488 兩檔（本益比只抽 2330），不能當規律**；文件寫的更新時間是法人 20:00、本益比 18:00、融資券與外資持股 21:00：

| 資料 | 17:30 | 18:15 | 20:12 | 21:12 |
| --- | --- | --- | --- | --- |
| 三大法人 | 有 | 有 | 有 | 沒有量 |
| 本益比、淨值比 | 有 | 有 | 沒有量 | 沒有量 |
| 融資融券 | 沒有量 | 沒有量 | 無 | 有 |
| 外資持股 | 沒有量 | 沒有量 | 無 | 有 |

### 評估過沒有免費來源的資料

[#1319](https://github.com/YiCheng0608/stock-lab/issues/1319) 查過、沒有免費可自動取得歷史的資料（[回報](https://github.com/YiCheng0608/stock-lab/issues/1319#issuecomment-7452957149)），之後不用重查：

- **細產業（上中下游）**：TPEx「產業價值鏈資訊平台」是 TPEx 網站，條款第五條禁止非同意方式的自動下載（[官方來源共同限制](#官方來源共同限制)），沒有送請求、也沒查證有沒有歷史；data.gov.tw 搜「產業價值鏈」0 筆；TWSE、TPEx OpenAPI 沒有；FinMind `TaiwanStockInfo` 只有官方產業別的現行一份，產業鏈分類要付費（[評估過暫不收的來源](#評估過暫不收的來源)的 #1610 表）；Goodinfo 擋自動存取，CMoney 付費。
- **費用分項（廣告費、資本化的開發支出）**：MOPS 季度 XBRL 整包（含下市股）掃元素名稱，2013Q4、2018Q4、2023Q4 的報表檔各 2,024／2,449／2,663 份，廣告費只有 43／41／23 份有標記，資本化的開發支出沒有專門元素（`IntangibleAssetsUnderDevelopment` 14／15／3 份）。附註全文只在財報 PDF，不是結構化資料。
- **ETF 成分權重與申購買回清單（PCF）的歷史**：TWSE 文件說 PCF 在基金資訊觀測站與各發行投信網站；TWSE、TPEx、SITCA、data.gov.tw 都沒有歷史，基金資訊觀測站（`announce.fundclear.com.tw`）2026-12-06 DNS 查無主機，各發行投信（約 20 家，網站與條款各自不同）沒有實測。
- **經理人異動的明細**（新舊任者、原因、生效日）：見[經理人異動](#經理人異動)。

[#1326](https://github.com/YiCheng0608/stock-lab/issues/1326) 查過、沒有免費可自動取得歷史的資料（[回報](https://github.com/YiCheng0608/stock-lab/issues/1326#issuecomment-7460007447)），之後不用重查：

- **散戶與法人分開的逐檔成交量**：TWSE 只公布三大法人逐檔買賣超（現有）與全市場的投資人類別成交比重（自然人、本國法人、外資）；統計月報（`rwd/zh/statistics/download?type=02|03|04`）沒有逐檔的投資人類別。
- **信用交易暫停原因的歷史**：TWSE `BFI84U`（OpenAPI `exchangeReport/BFI84U` 與網站 `rwd/zh/marginTrading/BFI84U`，有停券起迄日與原因）日期參數被忽略，只有當天；TPEx OpenAPI `tpex_margin_trading_term` 也只有當天、原因欄多半空白。TWSE 公告查詢 `keyword=融資融券` 有 603 則、最早 2016-12，內容是每股淨值、累積虧損、終止上市等長期停止或恢復，不是股東會、除權息的短期停券。研究 DB 的[融資標的清單](#融資標的清單)只有註記符號。TWSE 選單另有「停券歷史查詢」`/zh/trading/margin/bfi84u-history.html`，沒有實測（#1369 只看到選單）。
- **含下市股的股利決議當時每股金額與所屬期間**：MOPS `t05st09_2`／`t05st01` 是倖存者（見[股利與減資的董事會決議](#股利與減資的董事會決議)）；OpenAPI `t187ap45_L` 只有當年度（114～115 年）；TPEx `mopsfin_t187ap39_O` 是 110-08 的舊快照；FinMind `TaiwanStockDividend` 對下市的 2311 回 0 列，`AnnouncementDate` 也不是董事會日。除權息時的實際金額已在研究 DB，只是時點晚於決議。
- **可轉債轉換價格的歷史**：MOPS `t98sb05`、`t47sb07` 與 TPEx `bond_ISSBD5_data` 都沒有轉換價格歷史（見[評估過暫不收的來源](#評估過暫不收的來源)）；FinMind `TaiwanStockConvertibleBondInfo` 要付費等級（免費帳號回 400「Your level is free」）。研究 DB 主旨有「轉換價格」4,190 則，數值要逐則查 `t05st01`。
- **重大訊息說明內文的全量**：`t05st01` 一則一個請求，下市股查不到（倖存者）；研究 DB `events` 約 123 萬則，全量約 123 萬個請求、3.5 秒間隔約 50 天。要用時只抓特定類別主旨的明細，且只有現存股。

[#1315](https://github.com/YiCheng0608/stock-lab/issues/1315) 查過、沒有免費可自動取得歷史的資料（[回報](https://github.com/YiCheng0608/stock-lab/issues/1315#issuecomment-7452046481)），之後不用重查：

- **分析師預估（共識 EPS、目標價、評等）**：TWSE、TPEx OpenAPI 與 FinMind 都沒有；MOPS 只有公司自己的財務預測與法說會資料。鉅亨網「鉅亨速報 - Factset 最新調查」快訊的標題有共識 EPS 與目標價，但它是共識變動時才發的新聞，不是可逐日、逐檔查的表，最早看到 2023 年；數字是 FactSet 的授權內容，[鉅亨使用者條款](https://www.cnyes.com/cnyes_about/cnyes_sos05.html)第七條禁止未經書面授權重製。Goodinfo 擋自動存取（Cloudflare 與 JS 驗證頁），玩股網條款禁止重製、目標價是會員功能，CMoney、TEJ、FactSet 付費。
- **個股分時與逐筆**：TWSE 的歷史逐筆是付費商品（A05，見[官方來源共同限制](#官方來源共同限制)）；FinMind `TaiwanStockKBar`（分 K）只限 sponsor、`TaiwanStockPriceTick`（逐筆）只限 backer、sponsor；盤中報價（[盤中報價](#盤中報價)、`mis.twse`）只有當下。
- **TPEx 盤中統計**：OpenAPI 只有盤中排行（當下）與各指數收盤值；data.gov.tw 搜「每5秒」「委託成交統計」只有 TWSE 那份。TPEx 網站條款第五條禁止非同意方式自動下載（[官方來源共同限制](#官方來源共同限制)），沒有送請求找網站端點。
- **期交所波動率指數（VIX）的歷史**：網站 `file/taifex/Dailydownload/vix/log2data/YYYYMMnew.txt` 只留近 3 個月，更早回 404；FinMind 的 VIX 要付費、而且只從 2026-03 起。要用時從選擇權逐履約價的 raw 自算（[期交所期貨、選擇權每日行情與大額交易人](#期交所期貨選擇權每日行情與大額交易人)），另開單。

[#1369](https://github.com/YiCheng0608/stock-lab/issues/1369) 查過、沒有免費可自動取得歷史的資料（[回報 7505675776](https://github.com/YiCheng0608/stock-lab/issues/1369#issuecomment-7505675776)第 1、3、4 節），之後不用重查：

- **投信、自營商與其他法人的逐檔持股存量**：官方只有買賣流量（`T86`、`TWT43U` 自營商買賣超、TPEx `tpex_3insti_dealer_trading`）。TWSE 網站選單的持股只有外資（`MI_QFIIS` 等）；TWSE、TPEx OpenAPI 摘要含「持股」的端點只有外資、董監、持股逾 10% 大股東、內部人轉讓與 ESG；data.gov.tw 搜「自營商」19 筆都是買賣超、期貨三大法人或市場統計（t19、t20，不更新），「股權分散」只有集保 11452（依持股級距、只有最新一週），「股權結構」「自營商 持股」「投資人類別 持股」0 筆。MOPS 年報的股權結構表（政府、金融機構、其他法人、個人、外國）是年度、只在年報 PDF，沒有查。投信基金持股見[投信基金持股](#投信基金持股)。研究 DB 的 `dealer_buy` 累加只是變動、不是水準，而且自營商含權證避險。
- **券商、證金借券的費率**：證交所只公布自己借券系統的費率（[借券費率](#借券費率)）；`TWT72U` 的證商／證金分類只有量（[評估過暫不收的來源](#評估過暫不收的來源)），`TWTBBU` 只有各家的借入、出借餘額。證金公司網站 `www.tsfc.com.tw` 2026-12-08 DNS 查無主機，沒有再找；data.gov.tw 搜「借券餘額」只有金管會 t14-1 市場統計與上櫃 11632，「轉融通」0 筆。
- **上市 2010 年以前的調整成數**：`BFIB9U` 2009、2010 年的列日期與成數全空白，2005 年整年回 HTTP 504（沒有重試）；`MI_MARGN` 的註記沒有調整成數。上櫃的 OpenAPI `tpex_margin_trading_adjust` 與網站 `margin/adjust` 忽略日期（[融資成數](#融資成數)）。

[#1428](https://github.com/YiCheng0608/stock-lab/issues/1428) 查過、沒有免費可自動取得歷史的資料（[回報 7572003319](https://github.com/YiCheng0608/stock-lab/issues/1428#issuecomment-7572003319)第 1～4 節），之後不用重查：

- **上市權證對應哪一檔標的（歷史）**：舊日的 `MI_INDEX` 權證列，名稱是**今天**同代號權證的名稱（同 [RESEARCH_DB](ops/RESEARCH_DB.md#下市與轉板的標的)「上市舊頁的名稱是今天的名稱」），權證代號又會重複使用：2016-01-15 的 10,560 檔權證列中 7,774 檔和 2026-12-09 OpenAPI `t187ap37_L` 同代號的名稱完全相同，例如 030071「信邦凱基64購01」最後交易日 2026-04-01。2010 年以前的名稱（「元大CY」）本來就沒有標的。OpenAPI `opendata/t187ap37_L`（標的簡稱）與 `t187ap36_L`（年度發行量概況，有標的代號；2026-01-06 出表只有 114 年）都只有流通中或最近一年；TWSE 選單「認購(售)權證」頁只轉到個股即時查詢；FinMind `TaiwanStockInfoWithWarrant` 沒有標的。上櫃有替代（[權證](#權證)）。
- **權證的流通在外（發行商持有、投資人持有）與履約價歷史**：TDCC 認購售權證月分析表（data.gov.tw [11463](https://data.gov.tw/dataset/11463)，`opendata.tdcc.com.tw/getOD.ashx?id=2-9`：本月底保管數、發行單位數、集保戶數）只有最新一個月，而且不分發行商與投資人；本單只送了 1 個請求，之後不送、不收。TPEx `tpex_warrant_issue` 的累計增發、累計註銷與最新履約價只有流通中的權證。data.gov.tw 搜「權證」42 筆沒有發行商持有的表。
- **鉅額交易的買賣方或申報人**：TWSE `BFIAUU` 只有成交價、股數、金額、交易別（股票組合的 `buyNo` 是明細查詢鍵，沒有核對是不是券商代號）；盤後定價 `BFT41U` 也沒有。
- **上櫃零股、鉅額、盤後定價、興櫃行情的歷史**：只查了 OpenAPI 與 data.gov.tw，都只有當日（`tpex_odd_stock`、`tpex_off_market`、`tpex_esb_latest_statistics`；鉅額 `tpex_daily_trading_block`／`tpex_daily_trade_block_day` 是今年以來、只有名稱沒有代號），data.gov.tw [11737](https://data.gov.tw/dataset/11737)、[11738](https://data.gov.tw/dataset/11738)、[17263](https://data.gov.tw/dataset/17263)、[11747](https://data.gov.tw/dataset/11747) 的下載是沒有日期參數的舊版 CSV。網站端點受 TPEx 條款第五條限制（[官方來源共同限制](#官方來源共同限制)），**沒有查**；舊版 CSV 加 `d=` 也沒試（#1428 [決定 7572060615](https://github.com/YiCheng0608/stock-lab/issues/1428#issuecomment-7572060615)第 5 項）。之後要用另開單、照條款處理。
- **零股的買賣方向**：`TWT53U`、`TWTC7U` 只有成交量與最後揭示買賣價量（[評估過暫不收的來源](#評估過暫不收的來源)）。

[#1430](https://github.com/YiCheng0608/stock-lab/issues/1430) 查過、沒有免費可自動取得歷史的資料（[回報 7572752599](https://github.com/YiCheng0608/stock-lab/issues/1430#issuecomment-7572752599)第 0～3 節），之後不用重查：

- **公司治理評鑑的分數**：歷屆結果只公布級距與名單（[公司治理評鑑](#公司治理評鑑)），沒有分數；第 1、2 屆只公布到前 20%、前 50%。
- **員工人數的長歷史**：季度 XBRL 整包沒有員工人數的 element（掃 `NumberOf*` 只有股數）；MOPS `t100sb14` 2018 年度起，2020 年度以前是倖存者（[評估過暫不收的來源](#評估過暫不收的來源)）；年報的員工人數只在 PDF。
- **員工滿意度**：沒有找到台股公開、逐家的調查；「臺灣高薪100指數」「臺灣就業99指數」是指數商品，不是滿意度。
- **員工酬勞、董監酬勞分派的下市股歷史**：MOPS `t119sb07` 是倖存者；研究 DB `events` 只有主旨、沒有金額，下市股的明細 `t05st01` 查不到（[重大訊息說明內文的全量](#評估過沒有免費來源的資料)那一點）；XBRL 沒有分項 element。
- **2023 年度起的 ESG 數值歷史**：MOPS 轉到 ESG 數位平台 `esggenplus.twse.com.tw`，是單頁應用，主程式裡沒有找到資料 API，沒有再送請求；OpenAPI `t187ap46_*` 只有最新一年。

[#1450](https://github.com/YiCheng0608/stock-lab/issues/1450) 查過、沒有免費可自動取得歷史的資料（[#1450 回報](https://github.com/YiCheng0608/stock-lab/issues/1450#issuecomment-7580317417)第 0、2～4 節），之後不用重查：

- **具名的主要客戶與供應商**：年報「最近二年度主要進銷貨客戶名單」（`doc.twse.com.tw` `t57sb01`，`mtype=F`）多用代號，格式規定允許「因契約約定不得揭露…得以代號為之」：2474 可成 111 年度客戶「T、C、Q」、供應商「E、G」，2382 廣達 105 年度客戶與供應商都是「A」。季度 XBRL 整包（2014Q4、2016Q4、2023Q4）沒有對應的 element。年報一家一年一份 4～5 MB 的加密 PDF。
- **信用評等的歷史**：中華信評 [Legal Disclaimer](https://www.taiwanratings.com/portal/front/disclaimer) 禁止內容「stored in a database or retrieval system, without the prior written permission of TRC」，網站清單只有現在的評等（公司類 113 筆），完整資料是付費的 Ratings Export；惠譽、穆迪沒有送請求（穆迪條款禁止以自動化工具擷取）。研究 DB `events` 的「信用評等」主旨 41 則／24 檔，2016～2024 年 0 則。櫃買公司債資料的信評欄受 TPEx 條款第五條限制（[官方來源共同限制](#官方來源共同限制)），沒有查。
- **全部政府採購決標的歷史**：免費的只有 GPA 案件（[評估過暫不收的來源](#評估過暫不收的來源)）；全部決標要依要點第三點第三款有償申請，第四點限大專院校、學術研究機構與主管機關審核同意者。

[#1452](https://github.com/YiCheng0608/stock-lab/issues/1452) 查過、沒有免費可自動取得歷史的資料（[#1452 回報 7582910036](https://github.com/YiCheng0608/stock-lab/issues/1452#issuecomment-7582910036)第 1、2 節），之後不用重查：

- **未完成訂單（backlog）金額**：季度 XBRL 整包（2016Q4、2018Q1、2023Q4）沒有 `Backlog`／`Unfilled` 類的 element；含「尚未履行之履約義務」的檔（2023Q4 387 份）抽樣都是收入認列的政策句，「未完成訂單」「在手訂單」0 份。年報沒有規定揭露 backlog 金額。研究 DB `events` 的「訂單」主旨 479 則、「接單」163 則，只有主旨。合約負債只是已收款的部分，不是訂單總額。
- **企業集團的歸屬名單**：MOPS 選單沒有集團名單；已知的集團歸屬資料庫（TEJ、中華徵信所《台灣地區集團企業研究》）付費。逐家的母公司與最終控制者只有 XBRL 附註的自由文字，2019Q1 起（[評估過暫不收的來源](#評估過暫不收的來源)）。研究 DB `events` 的「集團」主旨 4,881 則，不是歸屬名單。

[#1459](https://github.com/YiCheng0608/stock-lab/issues/1459) 查過、沒有免費可自動取得歷史的資料（[回報 7586980891](https://github.com/YiCheng0608/stock-lab/issues/1459#issuecomment-7586980891)第 1-2、2-1 節），之後不用重查：

- **公共工程金質獎的得獎廠商**：data.gov.tw [7267](https://data.gov.tw/dataset/7267)（工程會）的開放檔只有最新一屆（2026-12-10 是第 25 屆，87 列）。欄位只有類別、機關別、級別、工程名稱、主辦機關，**沒有承攬廠商**，對不到公司。歷屆名單在 `pcic.pcc.gov.tw/pwc-web/`，是單頁應用，沒有拆它的 API。

[#1458](https://github.com/YiCheng0608/stock-lab/issues/1458) 查過、沒有免費可自動取得歷史的資料（[回報 7591263387](https://github.com/YiCheng0608/stock-lab/issues/1458#issuecomment-7591263387)第 ① 節），之後不用重查：

- **營收的地區別**：季度 XBRL 整包（2013Q1、2016Q4、2019Q4、2023Q4 結構普查）沒有 IFRS 8 的營運部門或地區別 element 與維度，帶維度的 context 只有權益變動表的 `ComponentsOfEquityAxis` 和少數金融附註。營收地區只在年報的「主要商品之銷售地區」（`doc.twse.com.tw`，robots.txt 全站禁止，見[評估過暫不收的來源](#評估過暫不收的來源)）。替代是轉投資地點與赴大陸投資（[轉投資、赴大陸投資與文字段](#整包的資產負債表與現金流量表)），那是投資地點、不是營收地點。

[#1479](https://github.com/YiCheng0608/stock-lab/issues/1479) 查過、沒有免費可自動取得歷史的資料（[回報 7604046377](https://github.com/YiCheng0608/stock-lab/issues/1479#issuecomment-7604046377)第 2 節），之後不用重查：

- **企業工會（有沒有、成立日、會員數）**：工會法第 11 條第 2 項規定工會向會址所在地的直轄市或縣（市）主管機關登記，所以沒有中央的逐會名冊；勞動部只有全國、縣市、產業的彙總統計。2026-12-11 查過的縣市：
  - 臺北市勞動局 data.gov.tw [135159](https://data.gov.tw/dataset/135159)（每 3 個月更新）：工會屬性、名稱、理事長、地址、電話，**沒有成立日與會員數、只有現況**；企業工會 207 個，以名稱對到今天的上市櫃 30 家。
  - 宜蘭縣 [42317](https://data.gov.tw/dataset/42317)：有成立日期、只有現況；企業工會 12 個、對到 7 家，成立日多在 1950～1990 年代。
  - 彰化縣 [56922](https://data.gov.tw/dataset/56922) 有成立（登記）日期，但檔案所在的 `email.chcg.gov.tw` robots.txt 是 `Disallow: /`，沒有請求。
  - 桃園市 [152457](https://data.gov.tw/dataset/152457) 只有各類工會的會員數彙總；臺中市只有勞工局網站的 PDF 名冊；新竹縣、金門、澎湖只有名稱、負責人、地址；新北、高雄、臺南與科學園區沒有找到逐會名冊。
  - 名冊都是現況，解散的工會不在（倖存者），也看不出成立消息何時公開，成立日不能當事件日。

[#1555](https://github.com/YiCheng0608/stock-lab/issues/1555) 查過、沒有免費可自動取得歷史的資料（[回報 7646316061](https://github.com/YiCheng0608/stock-lab/issues/1555#issuecomment-7646316061)第 1.2、1.3 節，[提問 7646412808](https://github.com/YiCheng0608/stock-lab/issues/1555#issuecomment-7646412808)第 0 節），之後不用重查：
- **國內鋼價與塑化原料的歷史序列**：data.gov.tw 目錄以「鋼」「塑化」「石化」「原物料」找，只有中油的現行參考牌價與工程會的單月訪價（[評估過暫不收的來源](#評估過暫不收的來源)），以及經濟部「重要原物料國內外市場情勢分析」的成果報告（報告，不是序列）。中鋼盤價只在新聞稿，沒有送請求。進口的原物料價格用主計總處進口物價指數的 HS 章（[原物料與能源價格](#原物料與能源價格)）。
- **事業單位層級的職缺歷史**：政府的只有台灣就業通的當天快照與大行業統計（[評估過暫不收的來源](#評估過暫不收的來源)）；data.gov.tw「職缺」「求才」「徵才」「就業通」60 筆都是機關自己的徵才或地區統計。民間人力銀行與員工評價網站只讀了條款（2026-12-12，沒有送資料請求）：518 熊班[服務條款](https://www.518.com.tw/help-helpser.html?p=sev)第二十七條第 2 項「除非經518明確授權，任何人不得使用網路爬蟲、網路蜘蛛、網路機器人等或其他自動下載程式」；yes123 求職規約沒有爬蟲條款，首頁頁尾「未經同意請勿任意轉載本網站內容」；GoodJob 使用者條款沒有自動化存取的條款；104 人力銀行與 Glassdoor 首頁回 403、1111 人力銀行首頁找不到條款連結，都沒讀到。都沒有公開的 API 或歷史資料集。

[#1556](https://github.com/YiCheng0608/stock-lab/issues/1556) 查過、沒有免費可自動取得歷史的資料（[回報 7646592706](https://github.com/YiCheng0608/stock-lab/issues/1556#issuecomment-7646592706)第 1 節），之後不用重查：

- **健保特材的收載歷史**：健保署「健保特材收載品項」（data.gov.tw [9386](https://data.gov.tw/dataset/9386)，`https://info.nhi.gov.tw/api/iode0000s01/Dataset?rId=A21030000I-E40001-004`）每個代碼只有現在一列（迄日 9991231），生效日是目前價格的生效日；查不到第一次收載日與歷次支付點數。

[#1646](https://github.com/YiCheng0608/stock-lab/issues/1646) 查過、沒有免費可自動取得歷史的資料（[回報 7840291718](https://github.com/YiCheng0608/stock-lab/issues/1646#issuecomment-7840291718)第 2、3 節），之後不用重查：

- **歷次產業電價調整的費率與生效日**：台電開放資料（data.gov.tw 搜「電價」7 筆都是台電）只有最近一次調整的說明與現行費率表，歷年只有年平均單價（[評估過暫不收的來源](#評估過暫不收的來源)）；經濟部電價費率審議會的決議散在新聞稿，2016 年以前的調整只有新聞轉述。經濟部、能源署網站沒有送請求。
- **公司層級的能源成本占比**：季度 XBRL 整包（2017Q4、2018Q4、2019Q1、2021Q4、2024Q4 掃全部元素名稱）沒有能源、電力、燃料成本的科目，只有 `UtilitiesExpense`（水電費，在管理、推銷費用裡，每季 17～22 份有標）與存貨的 `CurrentFuel`（2～6 份）；ESG 的能源使用量 2021 年度起（[評估過暫不收的來源](#評估過暫不收的來源)的 #1430 列）。產業層級有[產業關聯表](#產業關聯表)的電力列，那是部門、不是公司。
- **各帳戶的融資擔保維持率與實際被追繳的部位**：券商後台的個人資料，不公開。全市場的值見[評估過暫不收的來源](#評估過暫不收的來源)；data.gov.tw 搜「維持率」1 筆（無關）、「融資融券」17 筆都是餘額、標借、調整成數與券商別月均餘額。

[#1653](https://github.com/YiCheng0608/stock-lab/issues/1653) 查過、沒有免費可自動取得歷史的資料（[回報 7849427337](https://github.com/YiCheng0608/stock-lab/issues/1653#issuecomment-7849427337)AC-1 第 2、3 節），之後不用重查：

- **公司地址的變更歷史（舊地址與遷址日）**：
  - 查過的地方都沒有：
    - 商工登記（規範頁列的 60 個 API）只有現況與最後一次變更登記日；
    - MOPS 新站 `t05st03` 只有 `changeApprovedDate`；
    - `t187ap03` 每天只有現況；
    - XBRL 公司沿革只有約四分之一的公司寫註冊地址（[評估過暫不收的來源](#評估過暫不收的來源)的 #1653 列）。
  - 研究 DB `events` 有遷址的重大訊息主旨，只能當遷址日：
    - 公司本身遷址、同公司同主旨去重後 812 則、589 家；同一家 12 個月內併成一次是 753 次，2010 年起每年約 1.5～2.9% 的公司發過；
    - 主旨看得出跨縣市的只有 5～6 次，其餘讀不出舊、新縣市。

[#1655](https://github.com/YiCheng0608/stock-lab/issues/1655) 查過、沒有免費可自動取得歷史的資料（[回報 7850656507](https://github.com/YiCheng0608/stock-lab/issues/1655#issuecomment-7850656507)AC-1 第 3 節），之後不用重查：

- **國發會人口推估的歷次版本（當時那一版的單齡推估）**：
  - 查過的地方都沒有可機讀的舊版：
    - data.gov.tw 6101 只有最新一版，沒有版本欄；
    - 舊版只有報告，例如 2014 年 8 月發布的「中華民國人口推計（103 至 150 年）」，從新聞報導查到；
    - 網頁搜尋沒有找到舊版的單齡資料檔；
    - `pop-proj.ndc.gov.tw` 的 robots.txt 回 403（Cloudflare 挑戰頁），網站頁沒有請求。
  - 要當時可得的推估，改用當年的單齡人口加簡易生命表自己推（[評估過暫不收的來源](#評估過暫不收的來源)的 #1655 列）。

[#1720](https://github.com/YiCheng0608/stock-lab/issues/1720) 查過、沒有免費可自動取得歷史的資料（[回報 7899432719](https://github.com/YiCheng0608/stock-lab/issues/1720#issuecomment-7899432719)AC-1），之後不用重查：

- **創辦人身分與歷任董事長、總經理（含下市股）**：
  - 查過的地方都沒有：
    - XBRL 公司沿革（2013～2025 每年 Q4）只有每年 3～4 家寫出自然人創立者；
    - XBRL 關係人附註只列和公司有交易的董事長、總經理；
    - `t187ap03` 只有現任、只有在市公司；MOPS 新站 `t05st03` 對下市股不給資料（#1653）；
    - 研究 DB `management_changes` 只有異動日、沒有人名，選任類主旨不收；
    - 研究 DB `insider_transfer_declarations` 的申報人身分原文（59 種）沒有「董事長」「總經理」「執行長」，只到「董事本人」「經理人本人」「法人董事代表人本人」；
    - Wikidata 的 SPARQL、API、`Special:EntityData` 都被 robots.txt 擋（[評估過暫不收的來源](#評估過暫不收的來源)的 #1720 列）。
  - 沒有請求的：年報（`doc.twse.com.tw`，創辦人與歷任經營者最可能寫在這裡）與 MOPS 舊站，新用途不抓（[MOPS 舊站與電子書的搬移](#mops-舊站與電子書的搬移)）；商工登記只有現任董監（同上段 #1653 列的暫不收）。
  - 只有姓名時的限制：同名、自然人與法人改名、母公司分割或投資設立的子公司（創辦人是法人）、多位創辦人、法人董事長（代表人才是自然人），都沒有統一的人物代碼可以對。

## FinMind 補缺口規則

- FinMind（`https://api.finmindtrade.com/api/v4/data`）只用免費方案：台股只補官方來源沒有的歷史與缺日（collector 未接）；正式 DB 目前只接上美股四檔指數的日線（`USStockPrice`，[美股指數](#美股指數)，#568）；研究 DB 另有國家 ETF（#1776）與[上櫃三大法人早年](#上櫃三大法人早年finmind)（#1755），都在自己的表。
- 用途限本機個人非商用盤後研究；署名，不鏡像、不再散布 raw。
- FinMind 回 401／402／403 或要求付費、登入即停止，不在同一次取得內重試。
- FinMind 是服務提供者，不是官方直接來源：每筆保存來源 `finmind`、資料集名稱與擷取時間；不覆寫已存在的官方值，同一欄位不混用兩個來源；單位與 scale 依資料集文件判讀並在該資料集規則中寫明。
- 付費資料集不使用。
