# 今日名單 `/`（含大盤 `/market`）

入口：主導航「今日名單」（`MAIN_NAV` 第一項，#493 前叫「今日」），`TodayPage`（`frontend/src/App.tsx`）；`MAIN_NAV` 在 `frontend/src/components/Navbar.tsx`。

大盤頁 `/market`（主導航「大盤」，`MAIN_NAV` 第二項，`MarketPage`，`frontend/src/market/MarketPage.tsx`）也歸這個檔（#549）：它是從今日名單頁拆出的大盤概況，讀 `/api/home/summary` 的 `market_overview`（#1723 起；與首頁共用，之前讀 `/api/dashboard` 的同一欄）（#564 起含指數總表的 `indexes`；美股指數 #547 起在 `foreign_indices`，#681 起移到 `/api/candidates` 的 `overnight_us`，由今日名單頁的「隔夜美股」一行顯示），今日名單頁只留一行摘要連過去，兩頁一起驗。#564 起大盤頁只有一張共用的日 K（總表選中的指數，網址 `?index=`），所以另拍 `?index=tpex`、`?index=tx` 兩張 1280 截圖驗另外兩檔台股的圖與網址選擇。

「加入比較」入口（`compare/AddToCompare.tsx`，[#1670](https://github.com/YiCheng0608/stock-lab/issues/1670)）：AI 短線、持有名單每檔在「加入追蹤」那行之後自成一行（名次那行仍以判讀方式、「也在…」與「短線到期」結尾，T30 照舊），三份前 20 名單每列在第二行；連到 `/compare?stocks=…`，加進瀏覽器記住的最近一次比較（[#1725](https://github.com/YiCheng0608/stock-lab/issues/1725)）。比較頁本身歸 [stocks.md](stocks.md)，`page_checks.py` 不數這個連結，由前端測試（`today/today.test.tsx`、`compare/compare.test.tsx`）涵蓋。

「AI 推薦逐筆追蹤」入口（`aiTrace/AiTraceLink.tsx`，[#1671](https://github.com/YiCheng0608/stock-lab/issues/1671)）：AI 短線、持有名單區塊最後一行（每筆風險額度那行之後），連到 `/ai-picks?kind=…`；名次與價位那幾行不變，T30 照舊。逐筆頁本身（[AI 推薦逐筆](../../../../docs/spec/ai_list_trace.md)）不在五個導覽裡，`page_checks.py` 不數這個連結、不驗那頁，由前端測試（`aiTrace/aiTrace.test.tsx`）與後端測試（`test_ai_list_trace.py`）涵蓋。

「選股工作台 →」入口（`workbench/WorkbenchLink.tsx`，[#1711](https://github.com/YiCheng0608/stock-lab/issues/1711)）：熱門族群標題列「完整排行 →」之後，帶目前分頁（題材時 `?board=theme`）。工作台本身歸 [themes.md](themes.md)，`page_checks.py` 不數這個連結，由前端測試（`workbench/workbench.test.tsx`）涵蓋。

## API

| 檔名 | URL（前綴 `<API>/api`，`<API>` 為 API 的 origin） |
| --- | --- |
| `dashboard.json` | `/dashboard`（#1665 起首頁改讀 `/home/summary`（頁首資料列、大盤摘要列）與 `/home/holdings`（持倉風險提示列），大盤頁仍讀這支；兩支新端點的同名欄位與這支同值（後端契約測試 `test_home_endpoints.py`），所以下面的檢查照舊讀它，不另抓） |
| `dashboard-groups.json` | `/dashboard?include=groups`（首頁不讀 `groups`，預設不帶，#601；只供 T5 的旁證） |
| `data-date.json` | `/data-date`（導覽列的資料日期，#601；CI 假資料庫核對它等於 `D`） |
| `today-board.json` | `/themes?board=industry&limit=5` |
| `candidates.json` | `/candidates` |
| `mainstream.json` | `/mainstream`（今日名單頁的第二份名單「主流族群前 20」，`?list=mainstream`，#769；計算與回應形狀見 #768） |
| `h2.json` | `/strategy-lists/h2`（今日名單頁的第三份名單「接近年高前 20」，`?list=h2`，#882；計算與回應形狀見 #881；#1021 起頁面讀這支，是 `/h2` 加上 `recent_picks`） |
| `x4.json` | `/strategy-lists/x4`（今日名單頁的第四份名單「盈餘殖利率前 20」，`?list=x4`，#1019；計算與回應形狀見 #1016） |
| `ai-list.json` | `/ai-list?kind=short`（「今日名單」分頁最上面的 AI 名單，#1146；#1232 起分短線與持有兩份，頁面預設短線；回應形狀見 [AI 名單顯示](../../../../docs/spec/ai_list.md#顯示)；早盤 AI 判讀 `/premarket-ai` 自 #1146 起只記錄、頁面不讀） |
| `ai-list-hold.json` | `/ai-list?kind=hold`（AI 名單的「持有」分頁，`/?list=hold`，#1232） |
| `taiex-bars.json` | `/stocks/TWSE/TAIEX/bars?interval=day&limit=250`（大盤頁預設的加權指數日線） |
| `tpex-bars.json` | `/stocks/TPEx/TPEX/bars?interval=day&limit=250`（`/market?index=tpex` 的櫃買指數日線，#552、#564） |
| `tx-bars.json` | `/stocks/TAIFEX/TX/bars?interval=day&limit=250`（`/market?index=tx` 的台指期近月日線，#552、#564） |

## 驗證範圍

改到下列前端檔或 API route 時，CI 驗這一頁；規則見 [README 驗證範圍](README.md#驗證範圍)。

| 種類 | 對象 |
| --- | --- |
| 前端檔 | `frontend/src/candidates/CandidateViews.tsx` |
| 前端檔 | `frontend/src/today/TodayViews.tsx` |
| 前端檔 | `frontend/src/today/CandidateChart.tsx` |
| 前端檔 | `frontend/src/today/AiListSection.tsx` |
| 前端檔 | `frontend/src/today/aiList.ts` |
| 前端檔 | `frontend/src/aiTrace/AiTracePage.tsx` |
| 前端檔 | `frontend/src/aiTrace/AiTraceLink.tsx` |
| 前端檔 | `frontend/src/aiTrace/aiTrace.ts` |
| 前端檔 | `frontend/src/candidates/MainstreamViews.tsx` |
| 前端檔 | `frontend/src/candidates/MainstreamChart.tsx` |
| 前端檔 | `frontend/src/candidates/H2Views.tsx` |
| 前端檔 | `frontend/src/candidates/X4Views.tsx` |
| 前端檔 | `frontend/src/candidates/RecentPicksViews.tsx` |
| 前端檔 | `frontend/src/market/MarketPage.tsx` |
| 前端檔 | `frontend/src/market/MarketViews.tsx` |
| 前端檔 | `frontend/src/market/marketOverview.ts` |
| 前端檔 | `frontend/src/stock/StockBarsChart.tsx` |
| 前端檔 | `frontend/src/news/NewsViews.tsx` |
| 前端檔 | `frontend/src/themes/ThemeViews.tsx` |
| 前端檔 | `frontend/src/workbench/WorkbenchLink.tsx` |
| 前端檔 | `frontend/src/workbench/workbenchPath.ts` |
| 前端檔 | `frontend/src/tracking/TrackingViews.tsx` |
| 前端檔 | `frontend/src/actions/actionTiers.ts` |
| 前端檔 | `frontend/src/stock/strategyBoard.ts` |
| API route | `GET /dashboard` |
| API route | `GET /home/summary` |
| API route | `GET /ai-list/trace` |
| API route | `GET /home/holdings` |
| API route | `GET /data-date` |
| API route | `GET /themes` |
| API route | `GET /candidates` |
| API route | `GET /mainstream` |
| API route | `GET /h2` |
| API route | `GET /strategy-lists/{strategy}` |
| API route | `GET /ai-list` |
| API route | `GET /stocks/{exchange}/{symbol}/bars` |
| 前端檔 | `frontend/src/compare/AddToCompare.tsx` |
| 前端檔 | `frontend/src/compare/compare.ts` |

## 截圖

`--url <WEB>/ --name today`（AI 名單預設「短線」分頁）、`--url <WEB>/?list=hold --name today-ai-hold`（AI 名單的「持有」分頁，#1232）、`--url <WEB>/?list=mainstream --name today-mainstream`（第二份名單，#769）、`--url <WEB>/?list=h2 --name today-h2`（第三份名單，#882）、`--url <WEB>/?list=x4 --name today-x4`（第四份名單，#1019）、`--url <WEB>/?list=h2&view=recent --name today-h2-recent`、`--url <WEB>/?list=x4&view=recent --name today-x4-recent`（兩份的「近 60 日入選過」，#1021）、`--url <WEB>/market --name market`（各 1280 與 390）；`--url <WEB>/market?index=tpex --name market-tpex`、`--url <WEB>/market?index=tx --name market-tx`（只 1280，#564）；`--url <WEB>/ --name today-chart --widths 390 --click '.candidate-row[data-candidate-rank="1"] .candidate-chart-toggle'`（只 390，點開第 1 列的 K 線卡，#665）。

## 預期資料與標記

| 區塊 | 資料來源 | 必須顯示的來源與資料日期 | 「推論」位置 | 空資料文案 |
| --- | --- | --- | --- | --- |
| 導覽列 | `/api/data-date` 的 `as_of`（與 `dashboard.as_of` 同一個 helper，#601） | `資料 <D/>`（右上 badge；#661 起是每頁唯一的頁面日期，不收進手機選單，390 寬也在） | — | `資料日期未提供`；`/api/data-date` 失敗時 `資料日期暫時無法載入`（#465） |
| 頁首資料列 | `home/summary` 的 `as_of`、`market.source_label`、`mode`（#1665；與 `dashboard` 同值） | 一行 `<來源> · <模式>`（#661：與頁面日期 `D` 同一天，不再寫 `資料截至 <D/> · `）；「資料說明」內掃描範圍與標的、日行情與紅綠慣例（#1665 起不寫行動摘要筆數）（成交金額範圍在大盤頁；#747 起不寫櫃買漲跌幅算法） | — | 模式 `尚無官方快照` |
| 大盤摘要列 | `home/summary` 的 `market_overview`（#1665；與 `dashboard.market_overview` 同值） | 一行 `加權 <收盤> <±漲跌幅%>`、`櫃買 …`、`資料 <market_overview.trading_date>`（與 `D` 同一天時沒有，#661）、`看大盤 →`（#549） | — | `加權 未取得`／`櫃買 未取得` |
| 持倉風險提示列 | `home/holdings` 的 `holding_actions`（#1665；與 `dashboard.holding_actions` 同值）的持倉風險 | — | — | 沒有持倉風險時不出現；`/home/holdings` 還沒回時是 `持倉風險待確認：資料載入中…` 與 `查看我的追蹤 →`；失敗時是 `持倉風險待確認：資料暫時無法載入，可能有未列出的風險`、`重試` 與 `查看我的追蹤 →`（#1663：今日名單、熱門族群不等持倉風險與頁首，各自載入；#1665 起頁首與大盤摘要列等 `/home/summary`，持倉風險提示列等 `/home/holdings`，首頁不請求 `/dashboard`；各自失敗時區塊內 `資料暫時無法載入` 下有自己的 `重試`，AI 名單是 `AI 名單暫時無法載入 重試`） |
| 今日名單 | `candidates.json` | 標題下 `資料 <C/>`（與 `D` 同一天時沒有，#661）與 `<n> 檔`；標題列下一行 `隔夜美股 …`（`overnight_us`，美股資料日寫在行內，#681）；有名單時再下一行 `開盤前檢查 …`（`preopen_check`，檢查時點寫在行內，#755）；每列 `#<名次>`；有隔夜新聞的列在名次列的下一行 `隔夜新聞 <n>`（`preopen_news`，#755）；每列進場句下一條近 30 個交易日收盤的走勢線（`recent_closes`，SVG 帶 `aria-label`、沒有頁面文字，#653）；每列明細 `資料日期 <C/>`（與 `D` 同一天時沒有）、`來源：…`（事實，不帶推論字樣）；每列明細一行 `加入追蹤`（按鈕）或 `已在追蹤`（連到我的追蹤的計畫） | 新聞情緒分項後的 `推論`；理由文字自帶的 `（推論）`（不另加 badge，#661）；每列 AI 入口 `AI 推論 ▸`（有 `llm_note`）或 `AI 說明 ▸`；明細的 AI 進出點說明區標題列一個 `AI 推論`；隔夜新聞每則有 AI 方向時在同一行接 `（AI 推論）`（行內文字，不是 badge，不計入上面的 `AI 推論` 行，#755） | `當日零候選`／`尚無候選清單` |
| 主流族群前 20（`?list=mainstream`，#769） | `mainstream.json` | 清單上方四個分頁「今日名單」「主流族群前 20」「接近年高前 20」「盈餘殖利率前 20」（#882、#1019；分頁籤只有名稱）；標題 `主流族群前 20` 下一行 `資料 <M/>`（與 `D` 同一天時沒有）、`<n> 檔`，再下一行定義句（W、G 與族群名都讀 API，族群依名次）；每列 `#<名次> <代號> <名稱> <上市／上櫃> · <族群…（頓號分隔）>`、`近 <W> 日 ±x.xx%（較加權 ±y.yy%）`，當天也在今日名單時再一行 `今日名單 #<n>`（`M` 與 `C` 不同天時是不連結的 `<M/> 今日名單 #<n>`）；右側收盤與漲跌；沒有進場句、價位尺、RR、總分；右側 K 線卡沒有規則價位線 | — | `missing`：`尚無主流族群名單`；`zero`：`當日沒有主流族群` |
| 接近年高前 20（`?list=h2`，#882） | `h2.json` | 標題 `接近年高前 20` 下一行 `資料 <H/>`（與 `D` 同一天時沒有）、`<n> 檔`，再下一行定義句（W 與母體檔數讀 API，1,000 張與 60 個交易日是前端常數）；每列 `#<名次> <代號> <名稱> <上市／上櫃>`（沒有族群段）、`距一年高點 ±x.xx%`（null 時 `距一年高點 —`），當天也在今日名單時再一行 `今日名單 #<n>`（`H` 與 `C` 不同天時是不連結的 `<H/> 今日名單 #<n>`）；右側收盤與漲跌、走勢線；沒有進場句、價位尺、RR、總分、研究狀態與 t；右側 K 線卡沒有規則價位線 | — | `missing`：`尚無接近年高名單`；`zero`：`當日沒有股票進入母體` |
| 盈餘殖利率前 20（`?list=x4`，#1019） | `x4.json` | 標題 `盈餘殖利率前 20` 下一行 `資料 <X/>`（與 `D` 同一天時沒有）、`<n> 檔`（實際檔數，不足 20 檔不補）、`前瞻觀察（未通過驗證）`（warning badge，只在這個分頁的標題列），再下一行定義句（母體檔數與 20 讀 API，1,000 張與 60 個交易日是前端常數）；每列 `#<名次> <代號> <名稱> <上市／上櫃>`（沒有族群段）、`盈餘殖利率 x.xx% · 營收年增（<M> 月）±y.yy% · <YYYY>Q<n> EPS <元>（去年同季 <元>）`，當天也在今日名單時再一行 `今日名單 #<n>`（`X` 與 `C` 不同天時是不連結的 `<X/> 今日名單 #<n>`）；右側收盤與漲跌、走勢線；沒有進場句、價位尺、RR、總分、研究代號、研究數字與 t；右側 K 線卡沒有規則價位線 | — | `missing`：`尚無盈餘殖利率名單`；`zero`：母體空 `當日沒有股票進入母體`、沒有一檔通過兩個條件 `當日沒有月營收年增與 EPS 年增都為正的股票`；標題列的 `前瞻觀察（未通過驗證）` 照樣在 |
| 近 60 日入選過（`?list=h2&view=recent`、`?list=x4&view=recent`，#1021） | `h2.json`、`x4.json` 的 `recent_picks` | 兩份名單的定義句（空狀態時標題列）下一行膠囊 `當天`、`近 60 日入選過`，選中的寫檔數（`當天 <items 數> 檔`、`近 60 日入選過 <recent_picks.items 數> 檔`）；預設 `當天`，就是上面兩列的名單。`view=recent` 時：一行 `近 60 個交易日`（`days` < 60 時 `近 <days> 個交易日（名單從 <since 的 MM/DD> 起）`），再每檔兩行 `<代號> <名稱> <上市／上櫃>`（沒有名次）、`入選 <count> 次 · 首次 <first_date 的 MM/DD> · 最近 <last_date 的 MM/DD>`，`today_rank` 是 null 時再一行 `今日未入選`；依 `count` 多者先、`last_date` 晚者先、代號排；沒有收盤、走勢線、K 線卡，也沒有 `持有`、`買進`、`賣出`、`該賣`、`權重`、`部位` | 假資料庫：兩份各 3 天名單（T 與 `fixture_data.EARLIER_LIST_DAYS`），所以是 `近 3 個交易日（名單從 <MM/DD> 起）`；`h2` 的 9206、`x4` 的 9102 標 `今日未入選` | `recent_picks` 是 null 或 `days` 0 時沒有膠囊 |
| 大盤頁：大盤概況 | `home/summary` 的 `market_overview`（#1723） | 標題 `大盤概況` 下一行 `資料 <market_overview.trading_date>`（與 `D` 同一天時沒有，#661）；加權指數、櫃買指數、成交金額（億元）、漲跌家數；資料日同 `D`；「資料說明」內來源（`來源：上市為臺灣證券交易所；上櫃為證券櫃檯買賣中心`，#732 起不帶內部代碼）與 `成交金額範圍：…`；四格之下一條 `加權指數與季線（MA60）`（`market_overview.taiex_ma60`，#561）：`加權指數 <收盤>（<D/>）<在季線之上／在季線之下／與季線持平>（季線 <MA60>）` 與近 250 個交易日內最近 3 段在季線之上的區段（頁面檢查未涵蓋這條，靠前端測試與後端 API 測試） | — | `上市大盤資料未取得`／`上櫃大盤資料未取得`；`季線資料不足：…`／`季線無資料：…` |
| 大盤頁：指數總表 | `home/summary` 的 `market_overview.indexes` 的台股三列（頁面 #633、API #681 起都沒有美股） | 在 `大盤概況` 與 K 線卡之間，標題 `指數總表`（日期 badge 規則同大盤概況）；三列依序加權指數、櫃買指數、台指期近月，沒有分組標題；每列一行：名稱（台指期接 ` 合約 YYYY/MM`）、收盤（點，指數兩位小數、台指期整數）、漲跌、漲跌幅（換月日兩格都是 `換月`）、相對季線（`之上／之下／持平 季線 <ma60>`、`資料不足（n／60 日）`、`無資料：…`）、來源；#661 起沒有資料日欄，與 `D` 不同天或 `stale` 的列在名稱下一行寫 `資料 YYYY/MM/DD`（`stale` 接 ` 非最新`），所以該列是兩行：名稱、`資料 …<TAB>收盤<TAB>…`；來源句 `來源：加權指數 …` 只此一處，#666 起是該表「資料說明」的第一行（表頭之前，截圖展開）；「資料說明」內臺灣期貨交易所的顯名（#564）、`「非最新」：…` 與紅綠色說明（#732 起不寫漲跌與季線的算法） | — | 該列 `無資料：尚未收集`／`無資料：尚無已驗證的資料日`／`無資料：最近一次擷取失敗（<日期>）`，數值格 `—` |
| 大盤頁：共用 K 線圖 | `taiex-bars.json`（`market`）、`tpex-bars.json`（`market-tpex`）、`tx-bars.json`（`market-tx`） | 指數總表之後一張個股頁的 K 線卡（`StockBarsChart`），卡標題是選中列的 `<名稱>日線`（預設 `加權指數日線`），標題下一行 `資料 <data_as_of>`（與 `D` 同一天時沒有，#661）；工具列有區間按鈕（同個股頁；均線勾選仍在工具列，#656 只把個股頁的移到圖下） `1M`～`全部`（預設 `6M`，#600，見 [stocks.md 陷阱](stocks.md#陷阱)）；`最近 <count> 根日線`（#729 起不接「缺日不補、停牌不畫 K 線」）；資料表最新一根（單位「點」，指數兩位小數、台指期整數）；台指期卡最後有開放資料顯名（#564；美股四檔 #633 起不能選） | — | `無資料`＋`來源未提供日線` |
| 熱門族群 | `today-board.json` | 榜別分頁下一行 `資料 <B/>`（與 `D` 同一天時沒有，#661）；每列 `資料 <B/> · 相對加權指數` | — | `meta.empty_message` 或 `此榜目前沒有族群` |

`D` = `dashboard.as_of` 前 10 字；`B` = `today-board.json` 的 `meta.trading_date`；`C` = `candidates.json` 的 `trading_date`；`M` = `mainstream.json` 的 `trading_date`；`H` = `h2.json` 的 `trading_date`；`X` = `x4.json` 的 `trading_date`。

## 檢查

| 編號 | 類型 | 檢查 | 怎麼判 |
| --- | --- | --- | --- |
| T1 | CI | 頁面可用 | `today`、`today-mainstream`（#769）、`today-h2`（#882）、`today-x4`（#1019）、`market` 五張截圖兩個寬度與 `market-tpex`、`market-tx` 的 1280 都 `ready` true、`httpErrors` 與 `consoleErrors` 空、`overflow` false |
| T2 | CI | 導覽列資料日 | `today-1280.txt` 有整行 `資料 <D/>`，且 `D` 等於 `facts.json` 的 `market_latest_trading_date`。`D` 缺少時：`market_latest_trading_date` 非 null 判失敗（DB 有行情、頁面沒有資料日），兩邊都沒有才查整行 `資料日期未提供`。#661：`today-390.txt` 的第一個 `資料 ` 行也是 `資料 <D/>`（導覽列不收進手機選單），`today` 390 截圖 `overflow` false、`scrollWidth` 等於 `clientWidth`。`D` 的上游 |
| T3 | CI | 頁首資料列 | 沒有以 `資料截至 <D/>` 開頭的行（#661：導覽列已標 `D`）；整行 `今日`（頁首隱藏標題）的下一行以 ` · ` 分出來源與模式兩段且都非空；來源等於 `market.source_label`（null 時只要求非空）。`D` 的上游 |
| T4 | CI | 熱門族群日期 | `B` 不等於 `D` 時，整行 `熱門族群` 之後第一個 `資料 ` 開頭的行是 `資料 <B/>`；等於 `D` 時之後沒有 `資料 ` 開頭的行（#661）；`B` 等於 `facts.json` 的 `group_scores_latest_trading_date`。`B` 缺少時：`group_scores_latest_trading_date` 非 null 判失敗，兩邊都沒有才查整行 `資料日期未提供`。`B` 的上游 |
| T5 | CI | 熱門族群列 | 整行 `資料 <B/> · 相對加權指數` 的行數 = `min(5, items 數)`（今日頁各榜前 5）；`items[0].display_name` 為整行出現。`items` 空時：`facts.json` 的 `group_scores_latest_trading_date` 非 null 且等於該榜 `meta.trading_date`（或後者為 null），或 `dashboard-groups.json` 的 `groups` 有該日 `rank` 非 null 的族群，判失敗；都沒有才查空資料文案。`T` 的上游；`B` 用 T4 |
| T7 | CI | 今日名單日期、名次列與來源 | `status` 不是 `not_computed` 且 `items` 非空時：標題 `規則名單`（#1146 起背景的規則名單收合在 AI 名單下面，標題是最後一個整行 `規則名單`；截圖展開所有 `<details>` 後才在頁面文字裡）的下一行是 `資料 <C/>`、再下一行 `<candidate_count> 檔`（#661：與頁面日期 `D` 同一天時這一行不能是 `資料 ` badge，不同天才要求這個 badge；`D` 讀不到時一律要求）；同天時下一行就是 `<candidate_count> 檔`；標題與 `熱門族群` 之間以 `#<n> <代號> ` 開頭的名次列（表格股票欄的第一行，#493；熱門族群列的 `#<n>` 自成一行，不算）依序等於 `items[].rank`（收合的其餘幾檔在截圖展開 `<details>` 後也列出）；`^來源：` 行數 = `items` 數，且 `C` 等於 `facts.json` 的 `candidate_run_latest_trading_date`。`items` 空時整行 `當日零候選`，`not_computed` 時整行 `尚無候選清單`；但 `facts.json` 的 `candidate_count_latest` > 0 且 `candidate_run_latest_trading_date` 等於 `candidates.json` 的 `trading_date`（或後者為 null）時判失敗 |
| T8 | CI | 今日名單推論標記 | 在 T7 之後（T7 沒通過時 T8 的失敗記「無法判定（上游 T7）」）。第 i 個 `^來源：` 行對應 `items[i]`（卡片依名次排列）；來源行都不含 `推論`（來源是事實，#661）；整行 `AI 推論` 的行數 = `items` 數（不數 AI 名單段：從整行 `AI 短線名單`（或 `AI 持有名單`，#1232）的標題行到 `規則名單（背景計算，對答案用的基準）` 開頭的行，那段的 badge 由 T30 驗，#1146）（每個 AI 進出點說明區塊一個，#661）；沒有以 `（推論）` 結尾的行緊接一行 `推論`（推論理由不重複標，#661）；免責句 `由 AI 依上方規則數值、理由與關聯新聞撰寫的推論，不是買賣建議；價位以規則數值為準。` 的行數 = `items` 數；AI 入口 `AI 推論 ▸` 的個數 = `llm_note` 不為 null 的檔數，`AI 說明 ▸` 的個數 = 其餘檔數 |
| T9 | CI | 首頁只有一份名單 | 沒有整行 `關注標的`、`查看個股詳情 →`、`查看行動中心 →`、`明日候選`（#493：關注標的移到我的追蹤，持倉風險提示列連到 `查看我的追蹤 →`） |
| T10 | 人工 | 候選進出點說明 | 樣本：`candidates.json` 依名次前 3 檔（`manual/T10.json`）。每檔 `llm_note` 寫到的價位（進場、突破、拉回區間、停損、目標）都等於 `levels` 的對應值，進場方式與 `levels.entry_type` 一致，沒有 `levels` 以外的價位、保證或買賣指示；`llm_note` 未完成的那檔記無法判定。一檔不符即失敗，證據寫代號、說明原句與 `levels` 值 |
| T11 | CI | 大盤頁的大盤概況 | 讀 `market-1280.txt`（#549 起大盤概況在大盤頁）。整行 `大盤概況` 的下一行是 `資料 <market_overview.trading_date 換成 YYYY/MM/DD>`（日期為 null 時 `資料日期未提供`）（#661：與頁面日期 `D` 同一天時這一行不能是 `資料 ` badge，不同天才要求這個 badge；`D` 讀不到時一律要求）。`dashboard.market_overview` 每個交易所：`available` 時，`facts.json` 的 `market_summary_latest` 該交易所列的 `trading_date` 等於 `market_overview.trading_date`，且指數收盤、漲跌、成交金額、上漲與下跌家數與 API 相同；頁面有整行指數收盤（兩位小數、千分位；四捨五入同前端 `toFixed`，剛好 .5 時遠離零）、`<±漲跌>（<±漲跌幅>%）`、`<上市／上櫃> <成交金額÷1 億，兩位小數> <短範圍>`（`twse_all_securities` 為 `集中市場總計`、`tpex_stocks` 為 `上櫃股票`，其他值為 `scope_label`）、`<上市／上櫃> 上漲 n · 下跌 n · 平盤 n（漲停／跌停）`；「資料說明」有整行 `成交金額範圍：上市為<scope_label>；上櫃為<scope_label>`（只列 available 的交易所）。`unavailable` 時頁面有整行 `上市大盤資料未取得`／`上櫃大盤資料未取得`，但 `market_summary_latest` 該交易所列的日期等於 `market_overview.trading_date` 時判失敗 |
| T12 | CI | 區塊順序 | 標題 `規則名單`（同 T7 的定位）與整行 `熱門族群` 都在，且 `規則名單` 在前；沒有整行 `重點新聞`（首頁的新聞卡已移除，#625；PRODUCT_SPEC §2） |
| T13 | CI | 加入追蹤 | 在 T7 之後。截圖展開每列明細；不數 AI 名單段（從整行 `AI 短線名單`（或 `AI 持有名單`，#1232）的標題行到 `規則名單（背景計算，對答案用的基準）` 開頭的行，那段的按鈕由 T30 驗，#1148）；`items` 非空時，整行 `加入追蹤` 與整行 `已在追蹤` 的行數合計 = `items` 數，`已在追蹤` 的行數 = `items[].open_plan_id` 非 null 的筆數；`items` 空時兩種行都不出現 |
| T14 | CI | 今日名單的大盤摘要列 | `today-1280.txt` 有相連的四行：`加權 <收盤，兩位小數> <±漲跌幅，兩位小數>%`（`change_pct` 為 null 時 `—`；`unavailable` 或收盤為 null 時整行 `加權 未取得`）、同格式的 `櫃買 …`、`資料 <market_overview.trading_date 換成 YYYY/MM/DD>`（null 時 `資料日期未提供`；與 `D` 同一天時沒有這一行，三行相連，#661）、`看大盤 →`；這幾行在標題 `今日名單`（同 T7 的定位）之前；頁面沒有整行 `漲跌家數（股票）`、`括號為漲停／跌停`（四格大盤概況已移到大盤頁） |
| T15 | CI | 大盤頁的共用日 K | 依序讀 `market-1280.txt`＋`taiex-bars.json`（預設）、`market-tpex-1280.txt`＋`tpex-bars.json`、`market-tx-1280.txt`＋`tx-bars.json`（`?index=` 選的列，#564）。每張截圖：有整行該列的圖標題（`加權指數日線`、`櫃買指數日線`、`台指期近月日線`），其他 6 檔的 `<名稱>日線` 都不出現（只有一張圖、網址選擇有效），標題在整行 `指數總表` 之後；台指期標題之後有整行 `資料來源：臺灣期貨交易所（政府資料開放平臺，政府資料開放授權條款第1版）`。API `bars` 非空時至少一根可畫（同前端 `isDrawableBar`：未停牌、開高低收都是正數且高、低包住開收；收盤-only 的列開＝高＝低＝收也算），標題的下一行是 `資料 <data_as_of 換成 YYYY/MM/DD>`（#661：與頁面日期 `D` 同一天時這一行不能是 `資料 ` badge，不同天才要求這個 badge；`D` 讀不到時一律要求），其後有整行 `最近 <count> 根日線`（#729 前接「；缺日不補、停牌不畫 K 線」），資料表（截圖展開）有一行以 `<最新一根可畫的日期 YYYY/MM/DD>`、tab、開、高、低、收（指數兩位小數、台指期整數，以 tab 分隔）開頭；`bars` 空時其後有整行 `來源未提供日線`。CI 假資料庫有三者的日線（台指期只有最後 10 個交易日、整數點，`fixture_data.TX_SESSIONS`） |
| T16 | CI | 大盤頁的指數總表 | 讀 `market-1280.txt` 與 `dashboard.json` 的 `market_overview.indexes` 中 `key` 為 `taiex`、`tpex`、`tx` 的三列（要依這個順序都在；#681 起 API 只回這三列）。整行 `指數總表` 在整行 `大盤概況` 之後、`加權指數日線` 之前。三列依序（儲存格以 tab 分隔；#661 起沒有資料日欄）：與 `D` 同一天且不是 `stale` 的列是一整行 `名稱<TAB>收盤…`，其餘的列在名稱格多一行，共三行：名稱、整行 `資料 YYYY/MM/DD`（`stale` 接 ` 非最新`）、`<TAB>收盤…`（那一行是名稱格最後的 `<div class="market-index-asof">`，innerText 在它和下一格的 tab 之間換行；#861，#858 的 `market-1280.txt` 第 45～46 行，CI fixture 的台指期近月停在 T 前一個交易日，走這條）。名稱（台指期有 `contract_month` 時接 ` 合約 YYYY/MM`）、收盤（千分位，指數兩位小數、台指期整數）、漲跌（同位數、正數帶 `+`）、漲跌幅（兩位小數加 `%`、正數帶 `+`；`change_status=contract_roll` 時這兩格都是 `換月`；null 寫 `—`）、相對季線（`ma60.status=available` 時 `<之上／之下／持平> 季線 <ma60，同收盤位數>`；`insufficient` 時 `資料不足（<close_count>／<required_closes> 日）`；`unavailable` 時 `無資料：日線未收集`／`無資料：日線最新為 <日期>`／`無資料：季線尚未計算`，其他 `無資料`）、`source.label`；`unavailable` 的列同樣是三行 `<名稱>`、`<原因>`、`\t—\t—\t—\t—\t<來源>`（原因在同一個 `<div>`），原因 `無資料：尚未收集`、`no_verified_session` 為 `無資料：尚無已驗證的資料日`、`fetch_failed` 為 `無資料：最近一次擷取失敗（<last_attempt_date>）`。表頭沒有 `資料日`；整行來源句 `來源：加權指數 臺灣證券交易所；櫃買指數 證券櫃檯買賣中心；台指期近月 臺灣期貨交易所` 恰一行（#661），且在 `指數總表` 之後、表頭 `指數<TAB>…` 之前（#666 起在該表的「資料說明」裡，不在表下）。`指數總表` 之後有整行臺灣期貨交易所顯名（資料說明，截圖展開）。頁面沒有美股的內容（#633）：沒有整行 `美股`、`美股（前一交易日）`、`資料來源：FinMind（個人非商業使用）`，也沒有以 `S&P 500`、`NASDAQ 綜合指數`、`道瓊工業指數`、`費城半導體指數` 開頭的表格列 |
| T17 | CI | 手機候選列數字區 | 讀 `today-390` 截圖 JSON 的 `candidateRows`（`screenshot.cjs` 在展開所有 `<details>` 後量每個顯示中的 `.candidate-row`，含其餘幾檔；#608）。量到的名次依序等於 `items[].rank`（`not_computed` 或 `items` 空時沒有列）；每列 `.candidate-row-nums` 的 `scrollWidth ≤ clientWidth`、`covered` 空（收盤、RR、總分的 `dt`／`dd` 都不與 `.candidate-ai-toggle` 重疊）、`clipped` 空（沒有 `dt`／`dd` 超出列的左右邊；外框 `overflow: hidden` 會靜默切掉，頁面不會橫向捲動，T1 抓不到） |
| T18 | CI | 今日名單走勢線的收盤 | 讀 `candidates.json`（#653）。`not_computed` 或 `items` 空時沒有列。每個 item 都有 `recent_closes`；`dates` 與 `closes` 等長、不超過 30 個交易日、日期由舊到新不重複、最後一日不晚於 `trading_date`；`closes` 每個值是正數或 null（缺日留空，不補值）；最後一日等於 `trading_date` 時，該日收盤等於 `market.close`（同一筆已存日線，與個股頁 K 線同來源）。線本身（漲紅跌綠、`aria-label`、不帶文字、不到 2 個收盤不畫）由前端測試鎖住，頁面文字看不到 SVG，所以這裡只驗它畫的資料 |
| T19 | CI | 分數橫條與漲跌文字（#654、#675） | 讀 `today-1280` 截圖 JSON 的 `graphics`（`screenshot.cjs` 展開所有 `<details>` 後量每個 `.score-bar`、`.strength-chip`）。分數橫條依序是每檔候選（`candidates.json` 的 `items`）的技術、籌碼、新聞情緒、族群四條：`aria-label` 為 `<分項> <round(score×100)>（0–100）`、`data-score` 同值，填色寬度÷底軌寬度與 `score` 差不超過 0.02；`score` 為 null 時 `aria-label` 為 `<分項> 無資料`、沒有填色。漲跌文字依序是 `today-board.json` 前 5 名各三個（1／5／20 日）：`aria-label` `<N> 日相對加權指數 <±N.NN%>`、文字與 `data-strength`（`up`／`down`／`flat`／`none`）由 `relative_returns` 算出；每個 `.strength-chip` 的 `::before` 底色都要是透明（alpha 0）或不透明度 0，有底色就失敗（#675 拿掉 #654 的色塊；文字顏色由前端測試鎖住） |
| T20 | CI | 窄版點列開圖（#665） | 讀 `candidates.json`；`not_computed` 或 `items` 空時沒有可開的卡（通過）。`today-390.txt`（初次載入，截圖展開所有 `<details>` 也一樣）沒有任何候選的整行 `<代號> <名稱>`（K 線卡標題）與 `規則價位線：` 開頭的行。`today-chart` 截圖（390，`--click '.candidate-row[data-candidate-rank="1"] .candidate-chart-toggle'`）：點擊有找到元素（`missingClicks` 空；#665 前名次是 `aria-pressed` 的選圖按鈕，沒有這個 class，所以改前失敗）、不橫向捲動、沒有 `consoleErrors`；第一個候選列行以 `#<rank> <代號> <名稱> ` 開頭，整行 `<代號> <名稱>` 恰一行且在這一列與下一列（只有一列時是 `熱門族群`）之間，其後、下一列之前有 `規則價位線：` 開頭的行（含規則價位線）；其他候選的 `<代號> <名稱>` 都不出現（一次一檔）。初次載入不掛載卡、不發 `/bars`、不在寬度 0 的容器初始化 ECharts 由前端測試（`candidates.test.tsx` 的 Issue 665 段）鎖住，頁面文字看不到 |
| T21 | CI | 寬版明細不並排擠壓（#668） | 讀 `today-1280` 與 `today-wide`（1440，只有這一張）截圖 JSON 的 `candidateDetails`（`screenshot.cjs` 展開所有 `<details>` 後量每個顯示中的列的 `.candidate-detail[open]`）。量到的名次依序等於 `items[].rank`（`not_computed` 或 `items` 空時沒有列）；每個明細「AI 進出點說明」內文（第一段的 `dd`，未完成時是那一句說明）的寬度 ÷ 字級 ≥ `NOTE_MIN_CHARS`（20 字）；`AI 推論` badge 存在，且與明細內其他葉元素（不含 badge 自己的文字）的框不相交（`badgeOverlaps` 空）。量測是 `null`（量測丟例外，#609）或沒有這個欄位時無法判定。#668 前 1280 與 1440 的說明內文只有 24px（約 1.5 字），badge 疊在「目標一／二」上，所以改前失敗；innerText 不隨欄寬改變，T7 等文字檢查看不到 |
| T22 | CI | 隔夜美股與費半（#681） | 讀 `candidates.json` 的 `overnight_us` 與 `today-1280.txt`。`overnight_us.indexes` 依序是 `SPX`、`IXIC`、`DJI`、`SOX`（沒有 `overnight_us` 就失敗：#681 前的 API 沒有這欄，所以改前失敗）。以 `隔夜美股` 開頭的行恰一行，在標題 `今日名單`（同 T7 的定位）之後、`熱門族群` 之前（有名單、零候選、尚無清單都有），內容照前端 `overnightUsView`：`隔夜美股`，四檔都不是 `latest`／`us_market_closed`（含都沒有收盤）時接 ` 美股尚未更新`，有新資料而全是 `us_market_closed` 時接 ` 美股休市`；有收盤的幾檔同一天時接 ` 資料 <YYYY/MM/DD>`；再接四段以 ` · ` 分隔的 `<S&P 500／NASDAQ／道瓊／費半> <漲跌幅>`（`change_pct`×100 兩位小數、正數帶 `+`，null 為 `—`，沒有收盤為 `未取得`；日期不同時每段接 `（YYYY/MM/DD）`；不是「美股尚未更新」時 `stale` 的那段接 ` 非最新`；有 `rejected_dates` 的那段最後接 `（<MM/DD>、… 資料有誤）`，#1888），都沒有收盤時只有前兩段。每個 item 都有 `overnight_us_links`；有連結且該檔有收盤時，以 `#<rank> <代號> ` 開頭的名次列以 `#<rank> <代號> <名稱> 費半 <漲跌幅> ` 開頭（不是 `latest`／`us_market_closed` 時漲跌幅後再接 ` 非最新`，有 `rejected_dates` 時再接 `（<MM/DD> 資料有誤）`；在市場與族群之前，行尾省略號截不到它），沒有連結的列不出現美股。對應族群（`app.domain.US_INDEX_GROUP_LINKS`）與漲跌顏色由後端與前端測試鎖住 |
| T23 | CI | 不出現已拿掉的說明文字（#729，取代 #693 的標示檢查） | 讀 `today-1280.txt` 與 `today-390.txt`。`page_checks.REMOVED_COPY`（前端 `frontend/src/removedCopy.fixtures.ts` 的 `REMOVED_COPY` 鏡像，#729 的 32 句、#732 的 38 句與 #747 的 1 句共 71 句：研究狀態「現行規則尚無證據」「研究結論」、頁首「才可研究進場」「評分只用於排序」、內部版本名 `indicators/v1`「提示版本」「LLM 判讀」`hot_group_v1`、K 線卡的怎麼讀、頁尾「T 日收盤訊號」「詳細來源見」，以及 #732 其他頁的說明句，例如新聞「核對規則」、我的追蹤「計畫價位來自建立當日」、大盤「點一列」等，以及 #747 頁首資料說明的「依前一日收市指數計算」）任何一句出現在任一行就失敗（比對前先剔掉 `candidates.json` 各檔 `llm_note` 的 `selection`／`levels`／`risks` 文字行：那是模型寫的，可能照抄提示的「越高越好」或新聞句子，PR #743 review 6884343680），列出句子與所在行。#729 前頁首有「現行規則尚無證據…」與 T+1 句、來源行有版本名，#747 前 fixture 的櫃買漲跌幅是 `derived`，資料說明有「櫃買指數漲跌幅依前一日收市指數計算」，所以改前失敗。原文全文留在 [#729](https://github.com/YiCheng0608/stock-lab/issues/729) 的 AC-1 清單；策略說明頁是靜態頁，由前端測試（`navigation.test.tsx`）鎖住 |
| T24 | CI | 大盤頁不出現已拿掉的說明文字（#732） | 讀 `market-1280.txt`、`market-390.txt`、`market-tpex-1280.txt`、`market-tx-1280.txt`。`REMOVED_COPY`（同 T23）任何一句出現就失敗，列出截圖、句子與所在行。#732 前有頁首「說明」的「…三檔指數的總表；點一列看它的日 K。」、表下「點一列，下方圖表切換為該指數的日 K」、指數總表資料說明的漲跌算法「…換月日不計漲跌」與季線算法「季線：各指數最近 60 個交易日收盤的平均（indicators/v1）…」「季線位置只是背景資訊…」、台指期圖的「近月合約：每月第三個週三…換月不做價差調整」，所以改前失敗。原文全文在 [#732](https://github.com/YiCheng0608/stock-lab/issues/732) 的 AC-1 補充盤點與 #729 的 AC-1 清單 |
| T25 | CI | 開盤前檢查的隔夜新聞（#755） | 讀 `candidates.json` 的 `preopen_check`、各 item 的 `preopen_news` 與 `today-1280.txt`。`not_computed` 或 `items` 空時不能有 `開盤前檢查` 開頭的行。有名單時 `preopen_check` 要在、`definition` 是 `名單產生之後才收到的新聞`（沒有就失敗：#755 前的 API 沒有這欄，所以改前失敗）。以 `開盤前檢查` 開頭的行恰一行、在 `隔夜美股` 那一行之後，內容照前端 `preopenCheckLine`：`checked` 時 `開盤前檢查 <checked_at 的台北 YYYY/MM/DD HH:mm> · 隔夜新聞 <instruments_with_news> 檔`，否則 `開盤前檢查 尚未檢查（每個交易日 08:20）`。名次列（`#<rank> <代號> ` 開頭）本身不能帶 ` 隔夜新聞 `（#755 review 6889365957：在名次列上會被行尾省略號截掉，innerText 看不出來）；`preopen_news.count` 大於 0 的列，名次列的下一行整行是 `隔夜新聞 <count>`，`negative` 大於 0 時緊接 `（可能負向 <negative>）`；0 則或未檢查的列下一行不是 `隔夜新聞 <數字>` 開頭。`隔夜美股` 那一行要在（沒有就失敗）。1280 寬第一檔（右側選中的個股）的隔夜新聞標題整行在：有新聞 `隔夜新聞（開盤前檢查 <時間>）`、沒有 `隔夜新聞 無（開盤前檢查 <時間>）`、未檢查 `隔夜新聞 尚未檢查`，下一行是定義 `名單產生之後才收到的新聞`（#755 決定 6888598143）。每則的時間、來源連結、AI 方向與 `（AI 推論）`／`尚未判讀` 由前端測試（`candidates.test.tsx` 的 Issue 755 段）鎖住；時間窗、對應規則與重跑由後端 `test_preopen.py` 鎖住 |
| T26 | CI | 主流族群前 20（#769） | 讀 `mainstream.json`、`candidates.json` 的 `trading_date` 與 `today-mainstream-1280.txt`、`today-mainstream-390` 截圖 JSON 的 `candidateRows`。最後一個整行 `主流族群前 20` 是標題（分頁也有一行）。`status` 不是 `computed` 或 `items` 空時：`missing` 有整行 `尚無主流族群名單`、其他有 `當日沒有主流族群`，且標題之後沒有名次列。有名單時：標題下一行的日期 badge 同 T7 的規則（`M` 與 `D` 同一天時沒有），之後依序 `<items 數> 檔` 與定義句 `近 <window> 個交易日相對加權指數最強的 <group_count> 個族群：<groups 依 rank 以「、」連接>；族群內個股依 <window> 日漲幅取前 20`（選到的族群少於 `group_count` 時寫 `<n> 個族群（上限 <group_count> 個）`）；名次列（`#<n> <代號> `）的數目 = `items` 數，每列依序是 `#<rank> <代號> <名稱> <上市／上櫃> · <groups[].name 以「、」連接>`、`近 <window> 日 <return_w>（較加權 <excess_w>）`（百分比兩位小數、正數帶 `+`、持平 `0.00%`），`today_list` 非 null 時再一行 `今日名單 #<today_list.rank>`（`M` 與 `candidates.json` 的 `C` 不同天時是 `<M/> 今日名單 #<rank>`：前端只在同一天時連到今日名單，review 6893655832）；這種標記行（可帶日期前綴）的行數 = `today_list` 非 null 的筆數。標題到 `熱門族群` 之間沒有 `進場`、`停損`、`目標`、`RR`、`總分`、`可買`，也沒有 `規則價位線：` 開頭的行（右側 K 線卡不畫規則價位線）。390 量到的列數 = `items` 數，沒有超出列邊的收盤欄、收盤欄不溢出。鏡像 `frontend/src/candidates/mainstream.ts`，改其一要同步 |
| T27 | CI | 接近年高前 20（#882） | 讀 `h2.json`、`candidates.json` 的 `trading_date` 與 `today-h2-1280.txt`、`today-h2-390` 截圖 JSON 的 `candidateRows`；判法與 T26 共用（`page_checks.screen_list`）。最後一個整行 `接近年高前 20` 是標題。`status` 不是 `computed` 或 `items` 空時：`missing` 有整行 `尚無接近年高名單`、其他有 `當日沒有股票進入母體`，且標題之後沒有名次列。有名單時：日期 badge 同 T7（`H` 與 `D` 同一天時沒有），之後依序 `<items 數> 檔` 與定義句 `收盤最接近一年高點（近 <window> 個交易日最高價，價格還原除權息）的 20 檔；母體 <universe_count 千分位> 檔，20 日均量 1,000 張以上的上市櫃股票；以入選後 60 個交易日為觀察期`；名次列數 = `items` 數，每列依序是 `#<rank> <代號> <名稱> <上市／上櫃>`、`距一年高點 <high_gap_240>`（百分比兩位小數、持平 `0.00%`、null 寫 `—`），`today_list` 非 null 時再一行 `今日名單 #<rank>`（`H` 與 `C` 不同天時帶 `<H/> ` 前綴）；標記行數 = `today_list` 非 null 的筆數。標題到 `熱門族群` 之間沒有 T26 的點位用詞，也沒有 `持有`、`回測`、`t 值`、`H2`、`X2`（#1 決定 7044998169、6881314294），沒有 `規則價位線：` 開頭的行。390 量到的列數 = `items` 數，收盤欄不被切、不溢出。鏡像 `frontend/src/candidates/h2.ts`，改其一要同步 |
| T28 | CI | 盈餘殖利率前 20（#1019） | 讀 `x4.json`（`/strategy-lists/x4`）、`candidates.json` 的 `trading_date` 與 `today-x4-1280.txt`、`today-x4-390` 截圖 JSON 的 `candidateRows`；判法與 T26、T27 共用（`page_checks.screen_list`）。最後一個整行 `盈餘殖利率前 20` 是標題；標題之後三行內要有整行 `前瞻觀察（未通過驗證）`（空狀態也要）。`status` 不是 `computed` 或 `items` 空時：`missing` 有整行 `尚無盈餘殖利率名單`；`zero` 依 `zero_reason`：`none_passed`（沒有 `zero_reason` 而 `universe_count` > 0 也算，同前端 `x4State`）有整行 `當日沒有月營收年增與 EPS 年增都為正的股票`，其他有 `當日沒有股票進入母體`；且標題之後沒有名次列。有名單時：日期 badge 同 T7（`X` 與 `D` 同一天時沒有），之後依序 `<items 數> 檔`、`前瞻觀察（未通過驗證）` 與定義句 `月營收年增與單季 EPS 年增都為正的股票中，盈餘殖利率（最新一季 EPS × 4 ÷ 收盤）最高的 <list_size> 檔（通過的不到 <list_size> 檔時只放那幾檔）；母體 <universe_count 千分位> 檔，20 日均量 1,000 張以上的上市櫃股票；以入選後 60 個交易日為觀察期`；名次列數 = `items` 數，每列依序是 `#<rank> <代號> <名稱> <上市／上櫃>`、`盈餘殖利率 <eps_yield_raw×100 兩位小數>% · 營收年增（<revenue_month 的月> 月）<revenue_yoy 帶號兩位小數> · <quarter_eps.quarter> EPS <eps 兩位小數>（去年同季 <year_before_eps 兩位小數>）`（缺值寫 `—`；沒有月份時 `營收年增 …`、沒有季別時 `EPS —`），`today_list` 非 null 時再一行 `今日名單 #<rank>`（`X` 與 `C` 不同天時帶 `<X/> ` 前綴）；標記行數 = `today_list` 非 null 的筆數。標題到 `熱門族群` 之間除了那一行 badge，沒有 T26 的點位用詞，也沒有 `持有`、`回測`、`t 值`、`X4`、`H2`、`研究`、`勝率`、`驗證`（#1 決定 7106346106），沒有 `規則價位線：` 開頭的行。390 量到的列數 = `items` 數，收盤欄不被切、不溢出。鏡像 `frontend/src/candidates/x4.ts`，改其一要同步 |
| T29 | CI | 近 60 日入選過（#1021） | 讀 `h2.json`、`x4.json` 的 `recent_picks` 與 `today-h2-recent-1280.txt`、`today-x4-recent-1280.txt`。最後一個整行標題（`接近年高前 20`／`盈餘殖利率前 20`）之後：`status` 是 `missing`、`recent_picks` 是 null 或 `days` 0 時沒有 `入選 … 次 · 首次 ` 開頭的行。其他時候要有整行 `近 60 日入選過 <recent_picks.items 數> 檔`（選中的膠囊）與窗口行（`days` ≥ `sessions` 時 `近 <sessions> 個交易日`，否則 `近 <days> 個交易日（名單從 <since 的 MM/DD> 起）`）；窗口行之後 `入選 ` 開頭的行數 = `items` 數，依前端 `recentPickRows` 的順序（`count` 多者先、`last_date` 晚者先、代號），每檔的前一行是 `<代號> <名稱> <上市／上櫃>`、該行是 `入選 <count> 次 · 首次 <MM/DD> · 最近 <MM/DD>`，`today_rank` 是 null 時下一行 `今日未入選`；整行 `今日未入選` 的數目 = `today_rank` 為 null 的筆數；沒有 `#<名次> ` 開頭的名次列；標題到 `熱門族群` 之間沒有 `持有`、`買進`、`賣出`、`該賣`、`權重`、`部位`。鏡像 `frontend/src/candidates/recentPicks.ts`，改其一要同步 |
| T30 | CI | AI 名單（#1146、#1148；兩份，#1232；兩份都能加入追蹤，#1234；同族群，#1504；每筆風險額度，#1508） | 兩份各驗一次：短線讀 `ai-list.json` 與 `today-1280.txt`（頁面預設的分頁），持有讀 `ai-list-hold.json` 與 `today-ai-hold-1280.txt`（`/?list=hold`）；API 的 `kind` 要等於那一份。段落從整行標題（`AI 短線名單` 或 `AI 持有名單`，要是那一份的）起、到其後 `規則名單（背景計算，對答案用的基準）` 開頭的收合區標題止（找不到就失敗）；段內整行 `AI 推論，未經驗證` 恰好 1 行（§7 badge；meta 行另含這幾個字但不是整行）。短線分頁段內有整行 `短線：預期 1～5 個交易日，波動大。AI 推論，未經驗證，不是下單指示`，持有分頁沒有。有 `failure` 時段內有整行 `failure.text`（`今天的 AI 持有名單沒有產出：<原因>`，AC-2）；`status` 不是 `done` 而沒有 `failure` 時有整行 `尚無 AI 短線名單（每個交易日 08:21 開盤前產出）`（持有是 `尚無 AI 持有名單…`）。`done` 時：標題的下一行是 `<session_date 的 YYYY/MM/DD> 開盤前產出（<finished_at 的台北 HH:mm>）`；有整行 `模型 <llm_model> · 提示 <prompt_version> · AI 推論，未經驗證`（AC-1）；今日狀態（#1603）：有 `briefing` 時標題後 3 行內有整行 `briefing.state_text`（`今日新單`／`今日無推薦`／`補跑`／`今日失敗`／`今日未產出` badge），`briefing.stale` 非 null 時標題後 5 行內有整行 `briefing.stale.text`（`舊單，非今日訊號（MM/DD）` warning badge）；沒有 `briefing` 的舊 API 照舊：`is_today` 為 false 時標題後 4 行內有整行 `<MM/DD> 的名單`；`picks` 每檔有以 `<rank> <代號> <名稱> ` 開頭的行，依 API 順序，結尾是 `method_text`，接著 `also_in.text`（有才有，`也在持有 #n`／`也在短線 #n`，另一份是別天的名單時接 `（MM/DD）`）與短線的 `horizon_text`（`短線到期 <MM/DD>`），以空格分隔；那一行起到下一檔是該檔的行：有 `levels` 時有整行價位（`進場 站上 <low>（不追價 <high>）` 或 `進場區 <low>～<high>`、`｜停損 …｜目標一 …（／二 …）｜RR <兩位小數> 倍｜有效至 <MM/DD>`，價位兩位小數、千分位），沒有時有整行 `expired_text` 或 `levels_text`（`價位未通過核對，未顯示`），且沒有 `進場 `／`進場區 ` 開頭的行；`corporate_action_text` 非 null 時有那一整行（除權息警示，已入庫或[已預告](../../../../docs/spec/ai_list.md#除權息預告)都算，決定 [7238366814](https://github.com/YiCheng0608/stock-lab/issues/1146#issuecomment-7238366814)；真資料模式要先照 [SKILL 前置](../SKILL.md#1-前置)第 4 步放好預告原檔，沒放時「除權息警示 0 檔」只代表已入庫的，要寫「沒有涵蓋除權息預告」，#1983）；有 `levels` 時恰好一行追蹤按鈕：`open_plan_id` 為 null 是整行 `加入追蹤`、否則整行 `已在追蹤`，沒有 `levels` 時兩種都沒有（兩份相同，#1234）；`open_check.text` 非 null 時有那一整行（`今日不適用（…）`，#1148）。同族群（#1504）：`group_overlap.text` 非 null 時段內有那一整行與整行 `group_overlap.summary`（收合的摘要，截圖時展開），以 `同族群：` 或 `族群無資料：` 開頭的行恰好 1 行、在第 1 檔之前；是 null 時沒有以這兩者開頭的行。同族群那一行的字由 API 給（`app.ai_list.group_overlap`），頁面照寫。每筆風險額度（#1508）：`done` 時段內有整行 `sizing.text`（名單之後的設定列摘要，`每筆風險額度 <N> 元，依 AI 價位換算張數` 或 `每筆風險額度：未設定（設定後依 AI 價位換算張數）`）；每檔 `sizing` 非 null 時該檔段內有整行 `sizing.text`（`依每筆風險額度換算 N 張（每張風險 …元）` 或 `每筆風險額度不足 1 張（…）`，在追蹤按鈕旁、innerText 自成一行）；`sizing` 是 null 的檔，段內沒有以 `依每筆風險額度換算` 或 `每筆風險額度不足` 開頭的行。這些字由 API 給（`app.ai_list.sizing_head`、`pick_sizing`），頁面照寫。文案與價位寫法鏡像 `frontend/src/today/aiList.ts`（`AI_LIST_*`、`AI_SHORT_NOTE`、`aiListMissing`、`aiListHead`、`aiListMeta`、`aiListStaleBadge`、`aiLevelsText`）。CI 假資料：持有是 T 的 done 名單，加上下一個交易日 `failed`（timeout）一列，所以頁面寫失敗句；CI 的實際日期晚於假資料，兩份的今日狀態都是 `今日未產出`，顯示的名單標 `舊單，非今日訊號（MM/DD）`（#1603）；四檔分別是有價位的突破、有除權息警示的拉回、價位核對不過、已過有效期（CI 的實際日期晚於假資料，有價位的兩檔有效至 2099-12-31）；9101 標 `也在短線 #1`；輸入快照的族群照 `GROUP_PLAN`，9101（#1）與 9201（#3）同屬半導體與示範先進封裝（合成一項）、9101 與 9103（#2）同屬示範 AI 伺服器，頁面有同族群 2 組。短線是 T 自己的 done 名單（沒有失敗句，`短線到期 10/22`），9101（有價位，`也在持有 #1`，`加入追蹤`）與 9102（價位核對不過）兩檔；短線的輸入快照每檔的 `groups` 是空陣列，沒有同族群那一行。假資料設每筆風險額度 20,000 元（`user_settings`）：持有的 9103 換算 4 張（每張風險 4,910 元），9101 兩份都是不足 1 張（每張風險 22,540 元），沒有價位的檔沒有張數行。空名單、沒有任何名單的畫面由前端 `today.test.tsx` 涵蓋；`今日不適用` 只讀今天（CI 的實際日期）的檢查，假資料不寫 `ai_list_open_checks`，那一行由前端 `today.test.tsx` 涵蓋，CI 上 `open_check` 都是 null |
| T31 | CI | 手機觸控區（#1667） | 讀 `today-390`、`today-touch-360`、`today-touch-430` 截圖 JSON 的 `touchTargets`（`screenshot.cjs` 在 640px 以下、展開所有 `<details>` 後量每個顯示中的連結、按鈕、表單控制項、搜尋建議項與分頁籤；文字連結 `text-link`、術語按鈕 `term-button` 與 `<summary>` 不算，勾選框連同它的 label 量）。每張 `checked` > 0、`smallCount` 為 0（寬高都至少 44px，[DESIGN_SYSTEM §8 觸控區](../../../../docs/DESIGN_SYSTEM.md#8-無障礙與動效)）；失敗時列出每個太小的元素（標籤、class、文字、寬×高）。量測前先等網頁字型載完，整次執行最多 5 秒；沒載到照樣量、照樣判，截圖 JSON 的 `fonts` 寫 `loaded: false` 與網址，失敗訊息補一句字型沒載到（#1844）。截圖未 ready 或 `touchTargets` 為 null（探針失敗）判無法判定（`--fixture` 算失敗；真資料下未 ready 是 `/api/` 5xx 而直接 GET 回 200 時記「無法判定（環境）」，同 `Run.text`）。限制：只量每個元素自己的框，不查互相遮擋或與鄰近元素重疊，也不量 [§8](../../../../docs/DESIGN_SYSTEM.md#8-無障礙與動效) 不列的 `text-link`、`term-button` 與 `<summary>` |

## 陷阱

- 候選在 1280 是表格（640px 以下改卡片，1280 的頁面文字沒有卡片）：一列的儲存格以 tab 分隔，股票欄在行首，第一行是 `#<名次> <代號> <名稱>`（#493）；明細列在 `<details>` 裡，截圖展開後才有 `來源：`、AI 說明區與免責句（#276）。熱門族群列也有 `#<n>`，所以名次列只數 `今日名單` 與 `熱門族群` 之間。
- `dashboard.as_of` 帶時間，`D` 只取前 10 字。`D` 本身是 API 的 `-` 分隔日期，頁面上的 badge 一律是 `/` 分隔：導覽列 `資料 <D/>`、各卡片 `資料 <B/>`、`資料 <C/>` 等（UI_COPY_SPEC §1，#270）。
- 頁面日期只標一處（#661，[DESIGN_SYSTEM §7](../../../../docs/DESIGN_SYSTEM.md#7-資料與狀態的視覺語言)）：導覽列的 `資料 <D/>` 是每頁唯一的日期；卡片 badge、列上的 `資料 …`、句子裡的日期與 `D` 同一天就不出現。檢查以 `page_checks.card_badge` 判：同天時那一行不能是 `資料 ` badge，不同天時必須是。假資料庫各處日期都等於 `D`，所以 CI 主要驗「同天不標」；「不同天仍標」由我的追蹤 A15（計畫卡較早的模擬日）與前端測試（研究截止日、財務卡季別、台指期晚一天）鎖住。
- 分數橫條（#654）與漲跌文字（#675，[DESIGN_SYSTEM §5](../../../../docs/DESIGN_SYSTEM.md#5-元件)）保留數字：明細「分項分數與理由」的四分項在頁面文字仍是 `<分項>` 一行、`<0–100 整數或 —>` 一行；熱門族群第二行仍是 `1 日 <±%> 5 日 <±%> 20 日 <±%>`（漲跌文字是 `<b>`，文字不變）。填色比例與「沒有底色」只能從 `graphics` 量測看到，由 T19 檢查。

## 判定

- 通過：T1～T9、T11～T30 全部通過；T10 由人工判讀另記。
- 失敗：任一條失敗，列出編號、預期與實際。
- 無法判定：沒有失敗，但有檢查無法判定（API 非 200、截圖未 ready，或上游沒通過，見 [README 三態與上游](README.md#三態與上游)）；列出 URL 或上游編號。

## 輸出格式

```markdown
### 今日名單 `/`：失敗

| 檢查 | 結果 | 原因類別 | 證據 |
| --- | --- | --- | --- |
| T1 | 通過 | — | 1280／390 ready，無錯誤，無橫向捲動 |
| T2 | 通過 | — | `資料 2099-01-02` = facts 2099-01-02 |
| T4 | 失敗 | 產品缺陷 | `熱門族群` 後第一個資料行是 `資料 2099/01/01`，預期 `資料 2099/01/02`（today-1280.txt 第 58 行） |

截圖：shots/today-1280.png、shots/today-390.png
```

記下供後續檔案使用：`B`、`today-board.json` 的 `items[0].theme_id` 與 `display_name`（族群路徑的起點）。
