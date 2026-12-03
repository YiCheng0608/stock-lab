<!-- owns: 目前產品能力 -->
# 目前產品能力

依領域分組，每列一項已完成的能力：「現況」寫做到哪與限制，「依據」是 Issue／PR，「規格」連到契約段落。

## 資料收集與回補

| 能力 | 現況 | 依據 | 規格 |
|---|---|---|---|
| 官方日資料 | TWSE／TPEx 整批日行情、法人、融資、官方事件的收集與回補 | — | — |
| 融券餘額 | 每日從同一份融資融券官方檔收融券今日餘額（張，`short_balance`），缺欄或非數字留空；2024-09-30 起的歷史以 `chips short-balance` 從已存 raw 補寫；不進策略、評分與候選，畫面不顯示 | [#662](https://github.com/YiCheng0608/stock-lab/issues/662) | [籌碼來源](DATA_SOURCES.md#籌碼來源) |
| 重大訊息 | 以 MOPS 日期查詢記每日已核實查詢日與空日，可單獨回補事件 | [#464](https://github.com/YiCheng0608/stock-lab/issues/464) | [重大訊息日期查詢](DATA_SOURCES.md#重大訊息日期查詢) |
| 季度財報 | 季度累計營收與基本 EPS 可用 MOPS 彙總報表回補近 8 季，可得日用各產業的法定申報期限，基本面快照保留首見出表日 | [#529](https://github.com/YiCheng0608/stock-lab/issues/529) | [季度財報回補](DATA_SOURCES.md#季度財報回補) |
| 月營收 | 每日收集官方快照、可回補近 24 個月（上市、上櫃的國內與國外公司），以可得日篩選；不納入訊號策略與評分，X4 名單讀它（[#1016](https://github.com/YiCheng0608/stock-lab/issues/1016)） | [#530](https://github.com/YiCheng0608/stock-lab/issues/530) | [月營收](DATA_SOURCES.md#月營收) |
| 月營收更正 | 快照出表後公司更正的月份以 MOPS 營業收入統計表為準，標「已更正」並保留原快照值，之後的快照不會改回 | [#543](https://github.com/YiCheng0608/stock-lab/issues/543) | — |
| 申報窗口自動回補 | `daily` 在申報期限前後的窗口自動回補最近 2 季與最近 2 個月，補上快照換期後才上市的新股與晚申報，失敗只記非核心警告 | [#536](https://github.com/YiCheng0608/stock-lab/issues/536) | [排程](ops/SCHEDULING.md#日誌與-run-記錄) |
| 長區間回補 | CLI 回補可跨多段 93 日視窗 | — | — |
| 普通股列與標的狀態 | 官方行情的普通股列不悄悄丟掉，主檔外的列寫入既有標的或記 `unmatched_bar`；標的的下市／轉上市／休眠狀態每日同步 | — | [標的狀態同步](DATA_SOURCES.md#標的狀態同步) |
| 交易日曆 | `daily` 的 trading_calendar 步驟保存官方休市表 | — | [交易日曆](DATA_SOURCES.md#交易日曆) |
| 指數日 K | 加權、櫃買兩個指數比照個股存真實開高低收與量值，2023-09-01 起回補（比個股的 2024-09-30 早約一年，個股第一天就有指數的季線、半年線與年線；2024-09-30 前的指數列不是交易日基準，不讓個股看起來缺資料）、daily 每日補，加權的收盤列原地升級、交易日基準不變 | [#563](https://github.com/YiCheng0608/stock-lab/issues/563)、[#552](https://github.com/YiCheng0608/stock-lab/issues/552) | [指數日 K](DATA_SOURCES.md#指數日-k) |
| 台指期 | 每日用期交所開放資料，2023-09-01 起到開放資料第一天之前以期交所網站下載 `futDataDown` 回補（另一個來源名稱，限本機個人研究，#563），存合約月份、未平倉與結算價；前一晚的夜盤（`futDataDown` 的盤後近月列）另存 `futures_night_bars`，每個交易日 08:15 抓（#1040），不混進日 K | [#552](https://github.com/YiCheng0608/stock-lab/issues/552)、[#1040](https://github.com/YiCheng0608/stock-lab/issues/1040) | [台指期](DATA_SOURCES.md#台指期) |
| 美股指數 | S&P 500、NASDAQ 綜合、道瓊工業與費城半導體指數的 FinMind 日線，收集後存在資料庫與 API，今日名單的隔夜美股一行顯示（#681；#633 起大盤頁不顯示）；獨立的 `index-bars us-collect`，scheduler 容器週二至週六 07:30、08:30、09:30 抓，2023-09-01 起；開高低收與量照存，費半來源沒有量；台股 daily 不再抓美股；API 的新鮮度仍帶資料日、「非最新」與「美股休市」判定；不進策略或回測 | [#568](https://github.com/YiCheng0608/stock-lab/issues/568)、[#547](https://github.com/YiCheng0608/stock-lab/issues/547) | [美股指數](DATA_SOURCES.md#美股指數) |

## 分析與策略

| 能力 | 現況 | 依據 | 規格 |
|---|---|---|---|
| 規則策略 | 現行 `breakout_v3`／`pullback_v4`，回踩型的 RR 以進場區中點計算；另有 `hot_group_v1` | [#580](https://github.com/YiCheng0608/stock-lab/issues/580) | — |
| 融資條件 | 非融資標的的融資條件記不適用；5 日前融資餘額為 0 時依餘額判定 | [#392](https://github.com/YiCheng0608/stock-lab/issues/392)、[#404](https://github.com/YiCheng0608/stock-lab/issues/404) | — |
| 舊版策略 | `breakout_v1`／`pullback_v1`、`breakout_v2`／`pullback_v2`、`pullback_v3` 的舊訊號照舊可讀 | — | — |
| 策略 registry | 策略已統一由 registry 宣告 | — | [策略框架與 registry](spec/README.md#策略框架與-registry) |
| 條件價位 | `daily` 的 strategy_levels 步驟為每個訊號保存下一交易日要達到的收盤與量、參考停損與目標；不影響訊號與 run 狀態；步驟失敗由看門狗回報 | — | [條件價位 `strategy_levels_v1`](spec/strategy_levels.md) |
| 規則最早執行日 | 由 trading_calendar 步驟保存的官方休市表推算，不再依賴之後的日線 | — | [價位、ETF 與生命週期](spec/README.md#價位etf-與生命週期) |
| 資料不足原因 | 策略判斷資料不足時，個股頁與行動摘要寫出原因句（上市未滿 60 日、停牌、官方無成交、官方行情表或法人／融資表未列、ETF 類別不適用等），狀態寫「資料不足，無法判斷」（只有 ETF 類別不適用時寫「不適用一般研究條件」）；策略總表的「差哪個條件」寫同主題的原因句，只有沒收到、可回補的缺口寫「待回補」 | [#511](https://github.com/YiCheng0608/stock-lab/issues/511)、[#524](https://github.com/YiCheng0608/stock-lab/issues/524) | [UI_COPY_SPEC §6.1](UI_COPY_SPEC.md#61-資料不足的原因句) |
| 族群分層 | 族群分官方產業與版本化題材表兩層；題材表 23 個題材，2026-11-24 起新收的成員附 MOPS 等官方證據，由 `themes verify` 抓頁核對引文、題材詞與代號，每週維護 | [#1015](https://github.com/YiCheng0608/stock-lab/issues/1015) | [題材表](INDUSTRY_CLASSIFICATION.md#7-題材表) |
| 新題材發現 | `daily` 的 theme_discovery 步驟每晚做量價共振分群（`theme_cluster_v1`，門檻可設定，存 `theme_cluster_runs`／`theme_cluster_members`）；題材表沒有的群交 `claude -p` 命名、提成員與 MOPS「主要經營業務」摘錄，證據過 `check_member` 核對才寫成待核實的候選題材（`theme_candidate`，不計分、不進榜），每晚最多 3 次呼叫；`theme-discovery --no-ai` 可重放某天的分群 | [#1018](https://github.com/YiCheng0608/stock-lab/issues/1018) | [排程：新題材發現](ops/SCHEDULING.md#新題材發現)、[候選題材](INDUSTRY_CLASSIFICATION.md#73-候選題材) |
| 族群熱度 | `hot_group_v1` 對兩層各算一榜並有排名 API；催化劑依 MOPS 日期覆蓋計算（窗口全部核實才有值，沒有事件是 0，#453），值是有事件成員比例的同榜 percentile（#474） | — | [hot_group_v1](spec/hot_group.md) |
| 題材熱度 | `daily` 在 H2 名單之後、X4 名單之前算 `theme_heat_v1`：題材表題材依 5／20 日超額、成交金額放大、法人買超比率、廣度與新聞題材詞則數六分項的同榜百分位加權排名（缺的分項不補 0、其餘權重重新正規化；沒有新聞收集 run 的日子新聞分項為 null）；題材與成員不回溯。存進 `theme_heat_runs`／`theme_heat_scores`，由 `/api/theme-heat` 提供；`theme-heat --since` 逐日回算。族群頁「熱度」分頁顯示名次、熱度與六分項，標「不是買賣訊號」；今日名單與其他名單不讀它 | [#1017](https://github.com/YiCheng0608/stock-lab/issues/1017)、[#1003](https://github.com/YiCheng0608/stock-lab/issues/1003) | [theme_heat_v1](spec/theme_heat.md)、[排程：題材熱度](ops/SCHEDULING.md#題材熱度) |
| 候選池 | `daily` 的 candidate_pool 步驟（theme_discovery 之後）寫 `candidate_pool_v2`（[#1222](https://github.com/YiCheng0608/stock-lab/issues/1222) 前的日子是 `candidate_pool_v1`，照讀不重算）的晚上那輪：自選、持股、規則名單（#1142 起在背景）、熱門題材成員、題材熱度上升（名次 5 個交易日內前進至少 5 名、進前 12 名但不在前 5 名）的題材成員、H2／X4 前 10、量價共振群、新聞（有 AI 判讀）、MOPS 重大訊息、月營收、法人買超、量能、近 240 日高點、漲停、跳空未補的聯集，每檔記來源、觸發值、資料日期與來源 id；依層級取前 40（其中 12 檔保留給量價、籌碼、新聞等市場訊號，H2／X4 另有 6 檔保底，用不完的依序讓回）、同一題材最多 4，沒選入的記 `cap`／`theme_cap` 也存。08:20 的 preopen 再補晚上之後收進來的新聞點到的股票，最多 10 檔。每天每輪一份、寫了不改，由 `/api/candidate-pool` 提供：早盤 AI 判讀讀它，今日名單（AI 名單，[#1142](https://github.com/YiCheng0608/stock-lab/issues/1142)）只從它挑；不是買賣訊號，背景的規則名單不讀它。每月檢討另跑候選池的對答案（`candidate_pool_score.py`，#1069）：每個來源入選的股票對早盤 AI 對答案的同一個母體的 T+5／T+20 每日超額與判定，輸給基準的來源列進「變差」 | [#1020](https://github.com/YiCheng0608/stock-lab/issues/1020)、[#1003](https://github.com/YiCheng0608/stock-lab/issues/1003)、[#1069](https://github.com/YiCheng0608/stock-lab/issues/1069) | [candidate_pool_v2](spec/candidate_pool.md)、[排程：候選池](ops/SCHEDULING.md#候選池)、[對答案](spec/candidate_pool.md#對答案) |
| 短線池 | `daily` 的 short_pool 步驟（candidate_pool 之後）寫 `short_pool_v1` 的晚上那輪：20 日均量 ≥ 5,000 張（每天都要有量，缺一天不算）的 `stock`／`ipo` 母體內，熱門題材成員、題材熱度上升的題材成員（同候選池的函式）、量比 ≥ 1.5 收紅、收盤突破前 20 根最高價、法人 5 日買超比率前 20 的聯集，依候選池 v1 的層級取前 60、同一題材最多 4，沒選入的也存。08:20 的 preopen 在候選池的早上那輪之後，補母體內隔夜新聞點到的股票，最多 10 檔。和候選池存在同兩張表，候選池的讀取端（API、早盤 AI、AI 名單、對答案）依版本篩、看不到它；給短線名單（#1231）當候選來源，不是買賣訊號 | [#1229](https://github.com/YiCheng0608/stock-lab/issues/1229)、[#1223](https://github.com/YiCheng0608/stock-lab/issues/1223) | [short_pool_v1](spec/short_pool.md)、[排程：短線池](ops/SCHEDULING.md#短線池) |
| 技術回測與研究介面 | 已有技術回測及研究介面 | — | — |

## 候選與追蹤

| 能力 | 現況 | 依據 | 規格 |
|---|---|---|---|
| 明日候選排序 | `daily` 在 analyze 之後以 candidate_score_v7（技術＋籌碼＋族群＋新聞情緒，各分項可見、只用於排序）對當日 conditional 普通股排序，保存明日候選至多 20 檔與規則式理由、所屬族群，由 `/api/candidates` 與個股 API 的 `candidate` 提供 | — | [`candidate_score_v7`](spec/candidate_score.md#candidate_score_v7) |
| 主流族群前 20 | `daily` 在今日名單之後另算一份（`mainstream_v1`）：官方產業與題材依成員 240 日報酬的前 ⌈n/3⌉ 檔平均減加權指數排名，去重後取 5 個族群；這 5 個族群的成員取 240 日報酬前 20 檔，不設族群上限。存進 `mainstream_runs`／`mainstream_items`，由 `/api/mainstream` 提供（主流族群、每檔的 240 日報酬與超額、收盤與漲跌、近 30 日收盤；當天也在今日名單時帶出名次與型態）。不附點位，不改今日名單；算失敗只記在 daily 的步驟列，不影響 run 狀態。今日名單頁清單上方的分頁「主流族群前 20」切到這份（網址 `?list=mainstream`，預設仍是今日名單；只在切過去時才查 API）：每檔列族群、240 日漲幅與較加權、收盤漲跌與走勢線，右側 K 線卡不畫規則價位線；當天也在今日名單的標「今日名單 #n」，點了回今日名單並選中那一檔 | [#768](https://github.com/YiCheng0608/stock-lab/issues/768)、[#769](https://github.com/YiCheng0608/stock-lab/issues/769) | [排程：主流族群前 20](ops/SCHEDULING.md#主流族群前-20)、[UI_COPY_SPEC §10](UI_COPY_SPEC.md#10-每日候選) |
| H2 名單 | `daily` 在主流族群前 20 之後另算一份（`explore_research_v2_X2`）：照凍結的研究定義 H2（第一輪 X2，通過探索與驗證兩段），從共同口徑母體依「收盤距 240 日最高價」（`high_gap_240`）大者先取 20 檔；產品與研究工具的名單由金樣鎖成逐筆相同。存進通用的策略名單表 `strategy_list_runs`／`strategy_list_items`（`strategy` 為 `h2`，每份記定義版本與研究定義雜湊；#1014 從 `h2_runs`／`h2_items` 搬入），由 `/api/h2` 與同內容的 `/api/strategy-lists/h2` 提供（名次、代號與名稱、`high_gap_240`、收盤與漲跌、近 30 個交易日收盤；當天也在今日名單時帶出名次與型態；`/api/strategy-lists/h2` 另帶 `recent_picks`，#1021）。不附點位，不改今日名單與主流族群前 20；算失敗只記在 daily 的步驟列，不影響 run 狀態。今日名單頁清單上方第三個分頁「接近年高前 20」切到這份（網址 `?list=h2`，#882；只在切過去時才查 API）：每檔列距一年高點、收盤漲跌與走勢線，右側 K 線卡不畫規則價位線，不放研究結果與 t；當天也在今日名單的標「今日名單 #n」。分頁內可切「當天」「近 60 日入選過」（#1021，`view=recent`）：近 60 個交易日的名單裡出現過的每一檔，依入選次數多者先，列入選次數與首次、最近入選日，當天不在名單的標「今日未入選」；API 是 `recent_picks`（窗口是最近 60 個有 stock 日線的交易日，`days` 是其中有名單的天數，不足 60 時頁面寫實際天數與起日），`worker.cli strategy-lists backfill` 逐日回補 60 個交易日、已存的日子不重寫 | [#1021](https://github.com/YiCheng0608/stock-lab/issues/1021)、[#881](https://github.com/YiCheng0608/stock-lab/issues/881)、[#882](https://github.com/YiCheng0608/stock-lab/issues/882)、[#1014](https://github.com/YiCheng0608/stock-lab/issues/1014)、[#1 7044998169](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7044998169) | [排程：H2 名單](ops/SCHEDULING.md#h2-名單)、[策略證據「狀態紀錄」](spec/evidence.md#狀態紀錄)、[UI_COPY_SPEC §10](UI_COPY_SPEC.md#10-每日候選) |
| X4 名單（盈餘殖利率前 20） | `daily` 在 H2 名單之後另算一份（`explore_research_v2_X4`）：照凍結的研究定義 X4（第一輪，驗證段前瞻觀察），母體同 H2，先篩月營收年增率 > 0 且單季 EPS 比去年同季高，再依「最新一季單季 EPS × 4 ÷ 未還原收盤」（`eps_yield_raw`）大者先取 20 檔，通過的不到 20 檔就只放那幾檔；產品與研究工具的名單由金樣鎖成逐筆相同。存進通用的策略名單表（`strategy` 為 `x4`），由 `/api/strategy-lists/x4` 提供（名次、代號與名稱、`eps_yield_raw`、月營收年增率與所屬月份、最新一季單季 EPS 與去年同季及季別、收盤與漲跌、近 30 個交易日收盤；當天也在今日名單時帶出名次與型態；沒算是 `missing`，名單空時以 `zero_reason` 分母體是空的與沒有一檔通過）。不附點位；算失敗只記在 daily 的步驟列，不影響 run 狀態。今日名單頁清單上方第四個分頁「盈餘殖利率前 20」切到這份（網址 `?list=x4`，#1019；只在切過去時才查 API）：標題列最右標 warning badge「前瞻觀察（未通過驗證）」，每檔列盈餘殖利率、營收年增（月份）與最新一季 EPS（季別、去年同季）、收盤漲跌與走勢線，右側 K 線卡不畫規則價位線，不放研究代號、研究數字與 t；當天也在今日名單的標「今日名單 #n」；「近 60 日入選過」同 H2 名單（#1021）。前瞻監測另加一列 `X4-product`（類別「已進產品」，起日＝上線日），判到「輸給基準」由統籌在 #1 提案下架 | [#1016](https://github.com/YiCheng0608/stock-lab/issues/1016)、[#1019](https://github.com/YiCheng0608/stock-lab/issues/1019)、[#1 7106346106](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7106346106)、[#1 7114503228](https://github.com/YiCheng0608/stock-lab/issues/1#issuecomment-7114503228) | [排程：X4 名單](ops/SCHEDULING.md#x4-名單)、[策略證據「前瞻監測與下架」](spec/evidence.md#前瞻監測與下架)、[UI_COPY_SPEC §10](UI_COPY_SPEC.md#10-每日候選) |
| 流動性門檻 | 20 日均量未達 1,000 張的股票不列候選，個股頁與我的追蹤在成立旁註明 | [#490](https://github.com/YiCheng0608/stock-lab/issues/490) | — |
| 候選 AI 進出點說明 | `daily` 以 `claude -p` 產生、標「AI 推論」的進出點說明 | — | [候選 AI 進出點說明](spec/candidate_score.md#候選-ai-進出點說明) |
| 進場方式 | 每檔候選的第一行以白話寫進場方式：突破型或回踩型、規則進場價或進場區（T+1 起）、停損與目標（訊號的成立價位；失效只看停損；陳述規則價位，不寫成下單指示，[#693](https://github.com/YiCheng0608/stock-lab/issues/693)），收合的完整條件列資料日的判定，缺價位時寫原因 | [#491](https://github.com/YiCheng0608/stock-lab/issues/491) | [UI_COPY_SPEC §10.2](UI_COPY_SPEC.md#102-進場方式) |
| 追蹤計畫 | 今日名單的明細與個股研究分頁的成立條件可「加入追蹤」；`daily` 的 `plan_tracking` 步驟每日以日線規則更新計畫的模擬成交與結果；可取消、不統計勝率 | — | [使用者追蹤計畫](spec/tracking.md#使用者追蹤計畫) |
| 追蹤口徑版本 | 現行 `tracking_v2` 在開盤已越過目標一或失效價時不進場、T+N 只用第 N 根以前的成交；settlement、technical backtest（`technical-backtest:v2`，技術回測頁顯示版本）與計畫（`plan_tracking_v2`）都記版本，舊版本的列不改寫 | — | [口徑版本](spec/tracking.md#口徑版本) |
| 行動摘要與持倉 | 已有行動摘要與持倉 | — | — |

## 新聞與 LLM

| 能力 | 現況 | 依據 | 規格 |
|---|---|---|---|
| 新聞收集 | 國內／國際財經新聞每 2 小時收集進 DB，以規則排除彩券與社會等非股市內容 | — | [新聞來源](DATA_SOURCES.md#新聞來源) |
| 規則關聯 | 以規則關聯個股與 ETF，含簡稱、兩字名稱與去掉產業尾詞的全名（`rule:exact-name-code/v3`，卡片標「規則核實」，#732 起不寫規則版本）；兩字名稱的誤配以唯讀量測工具判讀 | [#451](https://github.com/YiCheng0608/stock-lab/issues/451)、[#461](https://github.com/YiCheng0608/stock-lab/issues/461) | [NEWS_SPEC §2](NEWS_SPEC.md#規則關聯) |
| LLM 摘要與判讀 | 以 LLM 批次（`claude -p`）產生摘要、關聯候選與方向判讀；摘要以提示約束忠於原文、數字不在原文的那則不顯示；`news_v4` 起不產生題材候選（省輸出額度），`news_v3` 的舊結果照用、不重算，新聞詳情頁不顯示題材候選 | [#413](https://github.com/YiCheng0608/stock-lab/issues/413)、[#676](https://github.com/YiCheng0608/stock-lab/issues/676) | [NEWS_SPEC §5](NEWS_SPEC.md#5-ai-摘要與推論) |
| 個股候選核實 | 讀取時以規則核對名稱或代號是否出現在原文，畫面分「規則核實：原文提及」與「推論」 | [#465](https://github.com/YiCheng0608/stock-lab/issues/465) | — |
| 候選標示 | 候選一律寫代號與名稱；興櫃股的名稱取自 TPEx 興櫃名冊、標「（興櫃）」，已下市的標「（已下市）」，兩者都不連到個股頁；主檔與名冊都查不到的代號不顯示，原因留在 API | [#512](https://github.com/YiCheng0608/stock-lab/issues/512) | [興櫃名冊](DATA_SOURCES.md#興櫃名冊) |
| 處理額度 | 每輪新舊各半額度，3 天窗口內的新聞在當天的各輪間處理完，一批漏回一則時其餘照寫 | [#450](https://github.com/YiCheng0608/stock-lab/issues/450) | — |
| 分欄保存 | LLM 結果分欄保存並標推論 | — | [NEWS_SPEC §5](NEWS_SPEC.md#5-ai-摘要與推論) |

## 各頁面

| 能力 | 現況 | 依據 | 規格 |
|---|---|---|---|
| 主導航 | 六個主導航（今日名單、大盤、我的追蹤、族群、個股、策略說明，#493、#549）已存在；新聞清單與研究、資料品質、用語表由頁尾的「系統」頁（`/system`）進入（#631） | — | [六個主導航](PRODUCT_SPEC.md#2-主導航與資訊順序) |
| 今日名單（`/`） | #493 前的「明日候選」區；候選顯示排名、價位、四分項（null 附說明）、理由與族群，並附候選 AI 進出點說明；桌面表格七欄固定寬度、進場句放在「進場方式」欄，1280×800 第一屏 6 列，1279px 以下改卡片；名單下方是熱門族群一張卡，首頁不放新聞卡（#625）；顯示族群兩榜前 5 名；只留一行大盤摘要連到大盤頁 | [#549](https://github.com/YiCheng0608/stock-lab/issues/549) | — |
| 個股頁 K 線 | 日／週 K 線、成交量、MA5～120 與 MACD／RSI／KD／布林面板（讀 bars API），K 線可切 1M／3M／6M／1Y／全部區間（「全部」另取最多 1500 根） | [#600](https://github.com/YiCheng0608/stock-lab/issues/600) | — |
| 個股頁策略總表 | 「進出場」分頁最上方的策略總表為每個策略列出狀態（成立／觀察／資料不足／不適用）、差哪個條件、成立價位或「條件未成立・觀察價位」，候選股另有候選列（排名、價位、四分項、理由與族群）與 AI 推論 | [#274](https://github.com/YiCheng0608/stock-lab/issues/274) | [UI_COPY_SPEC §10.1](UI_COPY_SPEC.md#101-個股策略總表) |
| 個股頁財務分頁 | 季報下方列近 12 個月月營收 | — | — |
| 我的追蹤（`/watch`） | 原行動頁，舊網址 `/actions` 轉址；在行動列表之前分「我的庫存／追蹤計畫／追蹤回看」三區顯示狀態、模擬報酬與逐日明細；`/actions/:exchange/:symbol` 轉到個股頁進出場分頁 | — | — |
| 我的追蹤分級 | 依 `action_tier_v1` 分級排序（持倉風險、今日候選、其他成立條件、接近成立在前，其他觀察與資料不足在後），預設只列重點並隱藏 ETF，以篩選膠囊與「含 ETF」切換；接近成立卡只寫還差哪個條件與差距、不顯示價位，「暫無研究條件」的主要原因寫差項最少的策略差哪幾項 | [#278](https://github.com/YiCheng0608/stock-lab/issues/278)、[#279](https://github.com/YiCheng0608/stock-lab/issues/279) | [UI_COPY_SPEC §5](UI_COPY_SPEC.md#5-行動中心的分級與預設篩選) |
| 族群頁 | 可切換產業／題材兩榜看排名、五分項、品質與成員數，「熱度」分頁看題材熱度與六分項；族群詳情有近 20 日熱度走勢、成員（題材附證據）與相關新聞 | — | — |
| 大盤頁（`/market`） | 集中大盤概況（加權、櫃買指數、成交金額、漲跌家數） | — | — |
| 大盤頁指數總表 | 3 檔指數一張總表（加權、櫃買、台指期近月；#633 起頁面不列四檔美股，資料照收）：收盤、漲跌、漲跌幅、資料日與非最新、相對季線（各自的 `indicators/v1` `ma60`，判定同加權季線）、來源；台指期換月日不計漲跌、寫「換月」；點一列或 Tab 到列按 Enter 切換下方共用的一張日 K，網址 `?index=` 保留選擇 | [#564](https://github.com/YiCheng0608/stock-lab/issues/564) | — |
| 大盤頁日 K | 沿用個股頁 K 線元件（日／週切換與指標面板） | — | — |
| 加權指數與季線 | 大盤概況下方一行：加權指數與季線（MA60，讀指標批次已存的 `indicators/v1` `ma60`）：資料日收盤在季線之上、之下或持平，與近 250 個交易日內最近 3 段在季線之上的區段，定義同 #546 研究版 R3（收盤嚴格高於 MA60、需要 60 根收盤，不足時寫資料不足）；只當背景資訊顯示、不進策略與候選 | [#561](https://github.com/YiCheng0608/stock-lab/issues/561) | — |

## 排程與維運

| 能力 | 現況 | 依據 | 規格 |
|---|---|---|---|
| scheduler 容器 | `worker.cli serve` 排程 `daily`／`news`／`us`／`night`／`preopen`／`premarket-ai`／`notify`／`intraday` 工作 | — | [排程](ops/SCHEDULING.md#scheduler-容器的排程serve) |
| 看門狗與 run 記錄 | 看門狗與 `schedule_runs` run 記錄 | — | — |
| 開盤前檢查 | 每個交易日台北 08:20 對前一個交易日的今日名單，每檔列出名單產生之後才收到的新聞（`collected_at` 晚於 `candidate_runs.computed_at`、發布在名單日 00:00 到檢查時點之間，對應只看 `symbols_json`）與檢查當下已判讀好的 AI 方向，不另外呼叫 AI，每檔一列存進 `preopen_news_checks`；今日名單頁在隔夜美股下一行寫檢查時點，有隔夜新聞的列在名稱那一行之下標「隔夜新聞 N（可能負向 k）」，選中個股（1280px 以上在 K 線卡下、以下在明細裡）列出每則的時間、標題連結、來源與 AI 方向；還沒檢查或名單在檢查後重算時寫「尚未檢查」。只顯示，不改分數與排序 | [#755](https://github.com/YiCheng0608/stock-lab/issues/755) | [排程](ops/SCHEDULING.md#scheduler-容器的排程serve)、[UI_COPY_SPEC §10](UI_COPY_SPEC.md#10-每日候選) |
| 早盤 AI 判讀 | 每個交易日台北 08:21 用截止 08:15 的隔夜新聞（與截止前的 AI 判讀）、美股四檔、台指期一般時段與夜盤、加權指數，以及候選池（[candidate_pool](spec/candidate_pool.md) 名單日的晚上那輪加早上那輪，08:21 還沒有早上那輪就只用晚上那輪；沒有晚上那輪時退回暫代池：今日名單、規則訊號、H2、自選與隔夜新聞最多的 12 檔，上限 60，輸入與紀錄記 `pool_phase`）每檔的價量籌碼與產業題材（只有今日名單附規則價位），以 `claude -p`（sonnet、`premarket_v1`）判讀大盤、族群與每檔維持／依開盤價重算／暫緩；核對 schema、每檔恰好一次、新聞 id、指令用語與不補股，不過記 `rejected`；判讀紀錄與每檔判讀只新增，記提示版本與雜湊、模型與耗時；看門狗 09:15 判沒跑、失敗與錯過。自 [#1146](https://github.com/YiCheng0608/stock-lab/issues/1146) 起只記錄、照舊對答案，頁面與 Telegram 不顯示（#1042 起曾顯示）；`GET /api/premarket-ai` 照留 | [#1041](https://github.com/YiCheng0608/stock-lab/issues/1041)、[#1042](https://github.com/YiCheng0608/stock-lab/issues/1042) | [premarket_ai_v1](spec/premarket_ai.md) |
| 早盤 AI 判讀的對答案 | daily 的 `premarket_score` 步驟以寫死的口徑 `premarket_score_v1` 對每天每個提示版本與角色的 `done` 判讀對答案：大盤看多／中性／看空對加權指數 D 開盤到當日與 T+5 收盤（±0.5%／±1.5% 算平）；池內每檔 D 開盤進、T+5／T+20 收盤出的報酬，今日名單另照 `tracking_v2` 算原價位的結果（`defer` 是假設做了的結果）與 `reprice` 依開盤價重算後的結果（停損價、目標價不動，依 AI 給的門檻判暫緩）；整體列 AI 版本與規則版本對全市場普通股母體的超額、AI 判讀的價值（維持＋重算減暫緩）。T+N 到了才寫、寫了不改、重跑不重複寫；`worker.cli premarket-score` 手動補算，`premarket-score-report` 產月報（未滿 60 個交易日標 `insufficient_sample`，有 shadow 時列換版條件），統籌每月貼 #1。每月檢討另列上個月判錯的案例與同樣筆數的判對對照（`premarket_errors.py`），達門檻時由 `prompt_proposal.py` 呼叫一次 `claude -p`（opus）提出提示詞修改，核對後寫 `proposal.md`（AI 推論），採用要另開 PR 以 shadow 並行記錄、換版由使用者決定（#1069） | [#1043](https://github.com/YiCheng0608/stock-lab/issues/1043)、[#1069](https://github.com/YiCheng0608/stock-lab/issues/1069) | [對答案](spec/premarket_ai.md#對答案)、[判錯清單與改版提案](spec/premarket_ai.md#判錯清單與改版提案) |
| AI 名單 | 每個交易日台北 08:21 與早盤 AI 判讀同時起跑、各自的鎖與上限：用同一份截止 08:15 的輸入，加上候選池每檔名單日以前的價位事實（未還原日 K 換到名單日基準的均線、20／60 日高低點、ATR14、60 日量價密集區、D 的漲跌停與升降單位），以 `claude -p`（sonnet）只從候選池挑最多 10 檔、排名次；提示版本是持有版 `ai_hold_v1`（[#1230](https://github.com/YiCheng0608/stock-lab/issues/1230) 部署那天起，之前是 `ai_list_v1`）：判讀約 20 個交易日，輸入另加每檔最近 3 個月營收年增、最近一季 EPS 與 ROE、主流族群與 H2／X4 名次、20 日法人累積、題材熱度與名次，價位事實（`ai_list_facts_v2`）另加 240 日高低點，輸入沒有的本益比、季報、ADR、借券與全部無資料的 ROE 寫進 `input_gaps`。每檔給判讀方式（8 種型態、6 種依據、把握；`ai_list_v1` 是 6 種、5 種）、理由、進場區、停損、目標與有效期，大盤偏空可以空名單並寫原因；不給上一份名單。整份核對 schema 與代碼表（不過重試 1 次）、池外代號、重複、名次連號、空名單原因、新聞 id 與指令用語，不過記 `rejected`；每檔的價位由程式依升降單位取整，核對引用的價格欄位與 ATR 倍數（持有版到 ±5 倍）、漲跌停（持有版的目標不判）、價位順序與程式算的 RR ≥ 1.0，不過的那檔留名次與理由、不給顯示價位。判讀紀錄 `ai_list_readings` 與每檔 `ai_list_picks` 只新增，`list_kind` 記是哪一份（`short`／`hold`，0055），記提示版本與雜湊、模型、耗時與 token；`premarket_ai_*` 不動。看門狗 09:15 判沒跑、失敗與錯過。短線版 `ai_short_v1`（[#1231](https://github.com/YiCheng0608/stock-lab/issues/1231)）在同一時刻另跑一支、自己的鎖與日誌：從短線池挑最多 5 檔（1～5 個交易日，第 5 個交易日收盤到期，`horizon_end` 記在 `checks_json`），輸入是短線池每檔的價量、5 日法人、融資融券餘額、題材熱度與名次變化與價位事實（ADR、借券、當沖寫進 `input_gaps`），價位照 `ai_list_v1` 的核對，同題材超過 2 檔只記在 `checks_json.theme_over_limit`，存成 `list_kind=short`；頁面與 Telegram 還不顯示，`ai_list_score_v1` 不對它打分。今日名單頁（「今日名單」分頁的第一塊）與 08:45 的 Telegram 顯示最新一份（`GET /api/ai-list`）：名單日期與「AI 推論，未經驗證」、不是今天時的「MM/DD 的名單」badge、模型與提示、大盤與族群、每檔名次、判讀方式、AI 價位（核對過才有，否則「價位未通過核對，未顯示」；過了有效期寫「價位已過有效期」；名單日後有除權息時價位照寫並加警示）與理由；今天沒有自己的名單時寫原因並沿用上一份（換版那天持有版還沒產出時沿用 `ai_list_v1` 那份，不空窗）；右側 K 線卡畫 AI 價位線；背景的規則名單收合在下面。daily 的 `ai_list_score` 步驟（排在 `premarket_score` 之後）以寫死的口徑 `ai_list_score_v1` 對每天的 `done` 持有版名單對答案：每檔 D 開盤進、T+5／T+20 收盤出的報酬與對母體的超額；核對過的 AI 價位與有規則價位的檔的規則價位各照 `tracking_v2` 記成交、先碰目標一或停損與報酬；以 D 的官方開盤價判今日不適用（≤ 停損、≥ 目標一、突破型高於不追價上限）；daily 的 `ai_list_open_check` 步驟用同一個函式、以當天官方日 K 判頁面那份名單每檔的今日不適用並存進 `ai_list_open_checks`（只新增），頁面當晚標「今日不適用（原因）」；名單日後已入庫的除權息（D 之後才除權息的也算）照樣加警示；核對過、還在有效期內的檔可以「加入追蹤」，計畫存 AI 價位（`source_kind=ai_list`，計畫資料日是該股最新日 K、從下一個交易日起照 `plan_tracking_v2` 模擬；除權息後、過有效期、核對不過不能加入，[#1148](https://github.com/YiCheng0608/stock-lab/issues/1148)）；整體列 AI 名單對母體的超額、AI 價位對規則價位、AI 選股對背景規則名單。T+N 到了才寫、寫了不改；`worker.cli ai-list-score` 手動補算，`ai-list-score-report` 產依判讀方式（型態、主要依據、依據、把握、型態×把握、狀態）分組的月報，可比數不到 20 的組標樣本不足，每月檢討併成一段；規則名單是對答案的基準，只記錄、不提案 | [#1145](https://github.com/YiCheng0608/stock-lab/issues/1145)、[#1230](https://github.com/YiCheng0608/stock-lab/issues/1230)、[#1231](https://github.com/YiCheng0608/stock-lab/issues/1231)、[#1146](https://github.com/YiCheng0608/stock-lab/issues/1146)、[#1147](https://github.com/YiCheng0608/stock-lab/issues/1147)、[#1148](https://github.com/YiCheng0608/stock-lab/issues/1148)（母單 [#1144](https://github.com/YiCheng0608/stock-lab/issues/1144)） | [AI 名單](spec/ai_list.md)、[AI 短線名單](spec/ai_short.md)、[對答案](spec/ai_list.md#對答案) |
| 每日 Telegram 通知 | 每個交易日台北 08:45 以使用者自己的 Telegram bot 送一則圖片卡片（依手機螢幕比例分頁、兩頁以上以相簿送出，[#1178](https://github.com/YiCheng0608/stock-lab/issues/1178)；畫圖或送圖失敗退回文字版，[#754](https://github.com/YiCheng0608/stock-lab/issues/754)）到 1 對 1 對話：當天開盤前的 AI 名單（名單日期與「AI 推論，未經驗證」、大盤、族群、每檔名次、判讀方式、AI 價位與第一條理由；今天沒有自己的名單時寫原因並送上一份；文字版超過 4096 字先刪理由再刪末檔，[#1146](https://github.com/YiCheng0608/stock-lab/issues/1146)）、背景規則名單的檔數與隔夜美股四檔（資料日、來源），缺資料寫「無資料（原因）」；同一天不重送、網路錯誤與 5xx 重試一次、收盤後不補送，失敗或沒跑由看門狗在 #1 留言；沒設 `TELEGRAM_BOT_TOKEN`／`TELEGRAM_CHAT_ID` 時不送；`notify --dry-run` 印出當天內容 | [#728](https://github.com/YiCheng0608/stock-lab/issues/728) | [排程](ops/SCHEDULING.md#scheduler-容器的排程serve)、[設定](ops/SETUP.md#每日-telegram-通知) |
| 盤中即時通知 | 每個交易日台北 09:00～13:30，今日名單（頁面顯示的那份 AI 名單裡核對過、還在有效期內的檔；背景的規則名單不通知，[#1148](https://github.com/YiCheng0608/stock-lab/issues/1148)）觸及 AI 進場價或進場區、停損、目標一或目標二，與我的追蹤進行中的計畫（`pending`、`triggered`，09:00 以前建立）觸及它保存的價位時，以 08:45 通知同一個 Telegram bot 傳一則到 1 對 1 對話，寫價位、「HH:MM 前後」與最近成交價時間，漲跌停鎖住另寫一行；只陳述價位，AI 價位（含從 AI 名單加入的計畫）標「AI 推論，未經驗證」，不寫成下單指示。AI 名單的檔在第一個有開盤價的報價做開盤後檢查（≤ 停損、≥ 目標一、突破型高於不追價上限是今日不適用），不適用的傳一則「開盤後檢查：{代號 名稱} 今日不適用（原因）」、當天不再通知，訊息不帶富果的值；名單日（計畫是計畫資料日）之後已入庫的除權息，那檔當天不通知、只傳一則說明（除權息當天的那筆當晚才入庫，查不到）。報價來自富果行情 API 基本用戶（每檔每分鐘 1 次、最多 50 檔，[盤中報價](DATA_SOURCES.md#盤中報價)），用最高最低判斷觸及；停損與達標只在進場之後才算，跳空（開盤已在目標一以上或停損以下）不算進場、沒進場就跌破停損各發一則說明；同一事件一天一次，重啟從當天的 jsonl 接續。不寫 DB；沒有 `FUGLE_API_KEY` 時記 `not_configured` 就結束；整天輪詢成功不到 80% 或沒有日誌由看門狗在 #1 留言；`intraday --dry-run` 不送 | [#801](https://github.com/YiCheng0608/stock-lab/issues/801) | [排程](ops/SCHEDULING.md#scheduler-容器的排程serve)、[看門狗](ops/WATCHDOG.md) |
| 維護模式 | 回補、回測期間的維護模式只停 daily、news、preopen（#755）與 premarket-ai（#1041）；notify 與 intraday 照跑 | [#468](https://github.com/YiCheng0608/stock-lab/issues/468) | [維護模式](ops/SCHEDULING.md#維護模式) |

## 驗證、CI 與版本

| 能力 | 現況 | 依據 | 規格 |
|---|---|---|---|
| PR 驗證 | CI 每個 PR 依改動範圍在假資料庫上端到端驗證受影響的主導航，master 每晚跑全套 | — | — |
| V1 範圍 | 2026-10-17 基線的 M1～M3 核心條件都已實作 | — | [2026-10-17 基線](ROADMAP.md#v1-範圍基線2026-10-17-核定) |
| V1 發布驗收 | V1-G7 發布驗收已於 2026-11-02 結案（排程窗口 2026-10-27～11-02），V1 milestone 已關閉 | [V1-G7 發布驗收](https://github.com/YiCheng0608/stock-lab/issues/260) | — |
