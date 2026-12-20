# 我的追蹤 `/watch`

入口：主導航「我的追蹤」，`ActionsPage`（原行動中心，#493 起在 `/watch`，`frontend/src/App.tsx`；列表在 `frontend/src/actions/`）。舊網址 `/actions` 轉到 `/watch`（保留查詢與 `#plan-<id>`）。列表依 `action_tier_v1` 分級（[UI_COPY_SPEC §5](../../../../docs/UI_COPY_SPEC.md#5-行動中心的分級與預設篩選)）。`/actions/:exchange/:symbol` 轉到 `/stocks/:exchange/:symbol?tab=research`。路徑：個股檔的 `E`、`S`（[README 選股](README.md#選股)）→ 行動詳情（轉址後的個股進出場分頁）。

AI 計畫卡的「AI 推薦逐筆追蹤」連結（`aiTrace/AiTraceLink.tsx` 的 `PlanTraceLink`，[#1671](https://github.com/YiCheng0608/stock-lab/issues/1671)）：從 AI 名單加入的計畫卡在「價位是 AI 推論…」那行之下多一行，連到 `/ai-picks` 的那一檔；A14～A17 比對的字串不變，`page_checks.py` 不數這個連結，由前端測試（`aiTrace/aiTrace.test.tsx`）涵蓋。

## API

| 檔名 | URL（前綴 `<API>/api`，`<API>` 為 API 的 origin） |
| --- | --- |
| `actions.json` | `/actions?limit=20`（預設篩選：`view=focus`、不含 ETF） |
| `actions-tier<n>.json` | `/actions?tier=<n>&limit=5`：`actions.json` 的 `summary.tiers` 中 `shown` > 0、但 `items` 沒有該級列的每一級（頁面首屏另外載入的前 5 列） |
| `actions-holdings.json` | `/actions?tier=0&limit=100`（全部持倉，A8 用） |
| `portfolio.json` | `/portfolio?page=1&page_size=20` |
| `action-detail.json` | `/actions/<E>/<S>` |
| `tracking-open.json` | `/tracking?status=open&page=1&page_size=20` |
| `tracking-closed.json` | `/tracking?status=closed&page=1&page_size=20` |
| `tracking-plan.json` | `/tracking/plans/<P>`（`P` = `tracking-closed.json` 第一筆的 `id`；沒有已結束的計畫就不取，A11 只驗行數） |

## 驗證範圍

改到下列前端檔或 API route 時，CI 驗這一頁；規則見 [README 驗證範圍](README.md#驗證範圍)。

| 種類 | 對象 |
| --- | --- |
| 前端檔 | `frontend/src/candidates/CandidateViews.tsx` |
| 前端檔 | `frontend/src/actions/ActionViews.tsx` |
| 前端檔 | `frontend/src/actions/actionTiers.ts` |
| 前端檔 | `frontend/src/news/NewsViews.tsx` |
| 前端檔 | `frontend/src/stock/StockBarsChart.tsx` |
| 前端檔 | `frontend/src/stock/StockHeader.tsx` |
| 前端檔 | `frontend/src/tracking/TrackingViews.tsx` |
| 前端檔 | `frontend/src/stock/StrategyBoardPanel.tsx` |
| 前端檔 | `frontend/src/stock/strategyBoard.ts` |
| 前端檔 | `frontend/src/stock/stockTabs.ts` |
| API route | `GET /dashboard` |
| API route | `GET /data-date` |
| API route | `GET /actions` |
| API route | `GET /actions/{exchange}/{symbol}` |
| API route | `GET /portfolio` |
| API route | `GET /stocks/{exchange}/{symbol}` |
| API route | `GET /stocks/{exchange}/{symbol}/bars` |
| API route | `GET /news` |
| API route | `GET /tracking` |
| API route | `GET /tracking/plans/{plan_id}` |
| 前端檔 | `frontend/src/compare/AddToCompare.tsx` |
| 前端檔 | `frontend/src/compare/compare.ts` |
| 前端檔 | `frontend/src/aiTrace/AiTraceLink.tsx` |
| 前端檔 | `frontend/src/aiTrace/aiTrace.ts` |

## 截圖

| 名稱 | 參數 |
| --- | --- |
| `actions` | `--url <WEB>/watch --name actions`（1280 與 390）；`screenshot.cjs` 會展開所有 `<details>`：預設收合的「追蹤回看」（#649）與每張計畫卡的逐日明細（因此載入並出現在 `actions-1280.txt`）。640px 以下才顯示的「更多」（計畫卡與行動列表卡片）在 1280 是 `display: none`，不進 `actions-1280.txt`，不會重複計數 |
| `actions-legacy` | `--url "<WEB>/actions?from=legacy#plan-0" --name actions-legacy --widths 1280`（舊網址，A18 讀它的 `finalUrl`） |
| `action-detail` | `--url <WEB>/actions/<E>/<S> --name action-detail --widths 1280`（不點分頁：轉址後應已在進出場分頁） |

## 預期資料與標記

| 區塊 | 資料來源 | 必須顯示的來源與資料日期 | 「推論」位置 | 空資料文案 |
| --- | --- | --- | --- | --- |
| 我的庫存 | `portfolio.json` | 每筆 `記錄來源 … · 記錄日期 …`（在收合的「本地行情與試算」裡；#732 起不寫「本地記錄；來源／日期待核實…」等稽核說明句） | — | `尚未建立庫存。` |
| 追蹤計畫（進行中） | `tracking-open.json` | 每張卡 `計畫資料日 YYYY/MM/DD · 建立 YYYY/MM/DD`、右上 `資料 YYYY/MM/DD`（追蹤到的日期，與頁面日期 `D` 同一天時沒有、較早的照標，#661）；成交與結果寫「模擬成交」「模擬出場」「模擬報酬」（#732 起區塊下沒有說明句） | 不是 LLM 產出，標「模擬」不標「推論」 | `尚未建立追蹤計畫。可從今日候選或個股研究條件加入。` |
| 追蹤回看（已結束） | `tracking-closed.json`、`tracking-plan.json` | 同上；逐日明細每列 `YYYY/MM/DD`（交易日）與來源日線 | 同上 | `尚無已結束的計畫。` |
| 篩選與隱藏數 | `actions.json` 的 `summary`（只有選中的膠囊寫檔數，#649） | — | — | `summary.hidden` 都是 0 時沒有隱藏數 |
| 各級區塊與列 | `actions.json` 的 `items`、`summary.tiers` | 沒有 `資料日` 欄（#661）：與 `D` 不同天的列在股票欄寫一行 `資料 YYYY/MM/DD`，同天不寫；`單位：…` 只在第一張畫出來的價位表上方 | 本頁沒有 LLM 產出，不應出現 `推論` | `目前沒有符合篩選的標的。` |
| 行動詳情（轉址後的進出場分頁） | `action-detail.json` 的 `decision_summary` | `資料日期：…`、`資料日：…`（日期與 `D` 同一天時不寫，#661；`價位語意：…` 只在語意未驗證時寫，#729） | 同個股 S5 | `尚無行動摘要。` |

## 檢查

| 編號 | 類型 | 檢查 | 怎麼判 |
| --- | --- | --- | --- |
| A1 | CI | 頁面可用 | 每張截圖 `ready` true、`missingClicks` 空、`httpErrors` 與 `consoleErrors` 空、`overflow` false |
| A2 | CI | 庫存區 | `actions-1280.txt` 有整行 `我的庫存`；`portfolio.json` 的 `items` 空時有整行 `尚未建立庫存。`，否則 `記錄來源 ` 開頭的行數 = `items` 數 |
| A3 | CI | 各級區塊與分頁文字 | `summary.tiers` 中 `shown` > 0 的每一級：有整行 `第 <tier> 級`，下一行是 `label`，再下一行是 `顯示 <k>／<shown 千分位> 檔`（k 是頁面載入的該級列數：`actions.json` 的 `items` 有該級列時是那些列，沒有時是 `actions-tier<n>.json` 的列數）；`shown` > k 時區塊內有 `顯示更多（還有 <shown − k> 檔）`。`shown` 為 0 的級別沒有區塊；都沒有時有整行 `目前沒有符合篩選的標的。` |
| A4 | CI | 每列資料日 | 以 `<TAB>策略總表 →`（第 3 級為 `<TAB>價位見策略總表 →`）結尾的行（表格每列的連結格）數 k = 頁面載入的列數（`actions.json` 的 `items` 加上各 `actions-tier<n>.json` 的 `items`），列數非空時 k > 0（API 有資料、頁面沒有列判失敗）；#661 起沒有資料日欄：每列（從表頭的 `策略總表` 或上一列結尾到這一列結尾）的 `資料 YYYY/MM/DD` 行，與頁面日期 `D` 同一天的列不能有，其餘列（`data_cutoff`，沒有時 `price_as_of`，不等於 `D`）要有且日期相符（沒有日期寫 `資料 待核實`）；寫出的日期都等於 `meta.data_as_of` 的 `YYYY/MM/DD` 或更早，且 `meta.data_as_of` 等於 `facts.json` 的 `market_latest_trading_date` |
| A5 | CI | 沒有未標示的推論 | `actions-1280.txt` 不含 `AI 推論` 與 `（推論）` 兩個字串（`grep -F`；本頁不放 LLM 產出；出現就判失敗並記行號）。頁面沒有任何行動列（A4 的 k = 0）時判無法判定，不判通過：沒有內容可查 |
| A6 | CI | 轉址後的進出場分頁 | 截圖不點分頁；`action-detail-1280.txt` 有整行 `<S>` 與 `研究動作`（只在進出場分頁出現，證明 `/actions/<E>/<S>` 落在 `?tab=research`）；`decision_summary` 非 null 時：`data_cutoff` 與 `D` 同一天則沒有 `資料日：` 開頭的行、有 `規則最早執行日：` 開頭的行（#661；#729 起已驗證的價位語意不寫，改用這行確認面板有畫出來），否則有 `資料日：` 開頭的行，其日期等於 `decision_summary.data_cutoff` 的 `YYYY/MM/DD`（前 10 字）；null 時有 `尚無行動摘要。` |
| A7 | CI | 路徑一致 | 轉址後的 `action-detail` 頁首代號與名稱等於個股頁（`stock.json` 的 `instrument.symbol`、`name`） |
| A8 | CI | 今日候選 | `第 1 級`／`今日候選` 區塊內 `#<n><TAB>` 開頭的名次列依序等於頁面載入的第 1 級各列的 `candidate.rank`；`candidates.json` 的 `trading_date` 等於 `meta.data_as_of` 且第 1 級已全部載入（`shown` = 第 1 級列數）時，名次列等於 `candidates.json` 的 `items[].rank` 去掉持倉中的候選（`actions-holdings.json` 的標的歸第 0 級），列數等於 `candidate_count` 減去持倉中的候選數；持倉占掉第一頁時，名次列是它的前段；`trading_date` 不同日時不該有今日候選列 |
| A9 | CI | 預設清單沒有 ETF | `actions.json` 的 `summary.view` 為 `focus`、`include_etf` 為 false；頁面載入的列中，ETF 都是持倉（`tier` 0）或自選；頁面 `上市 · ETF`（或 `上櫃`、`市場待核實`）開頭的列數等於這些 ETF 數 |
| A10 | CI | 頁首隱藏數 | 有整行 `預設隱藏：ETF <etf> 檔、其他觀察 <observation> 檔、資料不足 <data_insufficient> 檔`（膠囊列上的隱藏數，#649；數字取自 `summary.hidden`，千分位，為 0 的項目不寫）（#732 起頁首沒有「說明」，隱藏的理由不寫在頁面）；三項都是 0 時沒有 `預設隱藏：` 開頭的行 |
| A11 | CI | 接近成立卡數 | `第 3 級`／`接近成立` 區塊內以 A4 的連結格結尾的列數等於頁面載入的第 3 級列數（`actions.json` 或 `actions-tier3.json`），每列的連結是 `價位見策略總表 →`，這些列的 `nearness.near` 都是 true。`summary.tiers` 第 3 級 `shown` 為 0 時判無法判定：沒有接近卡可查 |
| A12 | CI | 每張接近卡有「差：」 | 第 3 級每列（區塊內兩個列尾之間的行）至少一行以 `差：` 開頭（或在 tab 後接 `差：`）；上游 A11 |
| A13 | CI | 接近卡沒有價位 | 第 3 級每列去掉倍數（`1.20 倍`、`0.60～1.20 倍`）與百分比（`2.10%`、`+0.50%`）後，兩位小數的數字只能是該級列的最近收盤（`current_price` 千分位兩位小數）；有其他價格數字（進場、停損、目標、觀察價位）判失敗並列出；上游 A11 |
| A14 | CI | 追蹤計畫區 | `actions-1280.txt` 有整行 `追蹤計畫` 與 `追蹤回看`。`tracking-open.json` 的 `items` 空時有整行 `尚未建立追蹤計畫。可從今日候選或個股研究條件加入。`，`tracking-closed.json` 空時有整行 `尚無已結束的計畫。`；但 `facts.json` 的 `tracking_plans_open`（或 `tracking_plans_closed`）> 0 時判失敗。否則 `計畫資料日 ` 開頭的行依序對應兩份 `items`（進行中在前），每行的日期等於該筆 `plan_date`、`建立 ` 後的日期等於 `created_at` 的台北日期 |
| A15 | CI | 狀態與模擬結果 | 在 A14 之後。每張卡（第 i 個 `計畫資料日` 行對應第 i 筆）往上 15 行內最近的狀態標籤行是該筆的狀態（`pending` 待觸發、`triggered` 已觸發、`target_hit` 達標、`invalidated` 失效、`incomparable` 無法比較、`expired` 到期、`closed` 期滿結算、`cancelled` 已取消）；狀態標籤的下一行：卡片日期（`last_session_date`，沒有時 `plan_date`）與 `D` 同一天時不能是 `^資料 YYYY/MM/DD$`，不同天時必須是 `資料 <該日>`（#661，fixture 的較早模擬日就是「不同仍另標」的案例）；狀態（或日期 badge）與 `計畫資料日` 之間的行有 `行情有更正，狀態待核對` 若且唯若 `data_quality` 為 `transition_conflict`；往下到 `來源與逐日明細`（#732 前是 `版本、來源與逐日明細`）之前：進行中的卡沒有 `模擬報酬` 開頭的行，已結束且 `result_comparable` 為 true 的卡有整行 `模擬報酬 ±x.xx%`（`result_return × 100` 四捨五入兩位，正數帶 `+`），其餘已結束的卡有 `模擬報酬：無法比較` 開頭的行。全頁沒有含 `勝率` 的行（#732 起沒有例外） |
| A16 | CI | 計畫、模擬與持倉分開 | 整行 `我的庫存` < `追蹤計畫` < 第一個整行 `第 <n> 級`（行動列表，沒有就略過）≤ `追蹤回看`（#637）；`記錄來源 ` 開頭的行都在 `我的庫存` 與 `追蹤計畫` 之間；`模擬成交`、`模擬出場`、`模擬報酬` 開頭的行都在 `追蹤計畫` 與行動列表之間，或在 `追蹤回看` 之後 |
| A17 | CI | 回看明細 | 在 A14 之後。逐日明細列（`^YYYY/MM/DD\t第 n 日\t`）的行數 = 兩份 `items` 的 `sessions_observed` 總和；`tracking-plan.json` 的每個 `sessions[]` 有一列 `<session_date 斜線>\t第 <session_no> 日\t<狀態>`（`not_triggered` 未觸發、`active` 已模擬成交、`target_1_hit` 達標、`invalidated` 失效、`ambiguous` 順序不明、`suspended` 停牌），最後一列日期等於該計畫的 `last_session_date` |
| A18 | CI | 我的追蹤與舊網址轉址 | `actions`（`/watch`）與 `actions-legacy`（`/actions?from=legacy#plan-0`）兩份 1280 文字都沒有 `找不到此頁。`，而且整行 `追蹤與提醒` 的下一行是 `我的追蹤`（頁面標題；導覽列也有 `我的追蹤`，所以以眉標定位）；`actions-legacy` 截圖結果的 `finalUrl`（`screenshot.cjs` 回報瀏覽器最後停在的網址）的路徑、查詢與錨點是 `/watch?from=legacy#plan-0`：只看文字分不出轉址與在 `/actions` 直接渲染（#493 review） |
| A19 | CI | 我的追蹤不出現已拿掉的說明文字（#732） | 讀 `actions-1280.txt`、`actions-390.txt` 與 `actions-legacy-1280.txt`。`REMOVED_COPY`（同今日 T23）任何一句出現就失敗，列出截圖、句子與所在行。#732 前頁首「說明」有用途句與「自選標的一律顯示…」、我的庫存有「持倉風險列在行動列表最上方」「來源稽核原股數」「記錄資料時間 … .000000」與算式標籤、計畫區有「計畫價位來自建立當日…」、每筆展開標題是「版本、來源與逐日明細」且來源行有 `plan_tracking_v2` 等版本、逐日表有「價格為當日原始日線…」，所以改前失敗。展開標題改為 `來源與逐日明細`，A14 以它切每張卡的範圍 |
| A20 | CI | 手機觸控區（#1667） | 判法同 today T31，量 `actions-390`、`actions-touch-360`、`actions-touch-430` |

## 陷阱

- **私人資料**：`facts.json` 的 `portfolio_positions` 或 `per_trade_risk_set` 大於 0 時是私人模式（後者是今日頁的每筆風險額度，#1508），範圍是本次所有導覽，不只本檔（[SKILL 私人資料](../SKILL.md#私人資料)）：`page_checks.py` 的輸出整個寫到 `$OUT/.private/`，推送的 summary 只列每條檢查的狀態，人工檢查的證據只寫行號與行數，不抄庫存行。
- A5 只比 LLM 產出的標記 `AI 推論` 與 `（推論）`；說明文字裡的一般用語「推論」不算。
- `/actions/:exchange/:symbol` 轉址到個股頁，`action-detail` 截圖的是轉址後的個股進出場分頁；分頁按鈕 id 同個股（`#stock-tab-research`）。
- 桌面表格每列在 innerText 裡可能分成幾行（收盤格有兩行，第 3 級的差哪個條件格每條一行），A4 只認列的最後一行（連結格），列上的 `資料 …` 行（與頁面不同天時）在股票欄、列的前幾行；A11～A13 以列尾切出每一列。390 的手機卡片在 1280 不顯示，不會重複計數。
- 追蹤計畫每頁 20 筆（`PLAN_PAGE_SIZE`）；超過 20 筆時 A14、A17 只比第一頁，與兩份 `tracking-*.json` 同一頁。
- 從 AI 名單加入的計畫（#1148）卡上有「價位是 AI 推論，未經驗證」，會碰到 A5，所以 CI 假資料的計畫都從規則訊號建立；卡片標份別（「AI 短線名單 MM/DD」／「AI 持有名單 MM/DD」，#1234）由前端 `tracking.test.tsx` 驗，本頁不另設檢查。
- 計畫卡的「模擬」不是 LLM 推論，A5 不比；頁面任何一行出現 `勝率` 都讓 A15 失敗（#732 前的例外是區塊說明「計畫價位來自建立當日的研究條件…也不統計勝率」，那句已拿掉）。

## 判定

- 通過：A1～A18 全部通過。
- 失敗：任一條失敗，列出編號、預期與實際。
- 無法判定：沒有失敗，但有檢查無法判定（截圖未 ready、分頁按鈕找不到、API 非 200、沒有選到個股，或上游沒通過，見 [README 三態與上游](README.md#三態與上游)）；列出 URL 或上游編號。

## 輸出格式

```markdown
### 我的追蹤 `/watch`：通過

| 檢查 | 結果 | 原因類別 | 證據 |
| --- | --- | --- | --- |
| A3 | 通過 | — | 今日候選 `顯示 20／20 檔`；其他成立條件 `顯示 0／51 檔` |
| A4 | 通過 | — | 20 列各有資料日 ≤ 2026/10/22；data_as_of = facts |
| A6 | 通過 | — | TWSE 3004 研究動作 `暫無研究條件`，`資料日：2026/10/21` = data_cutoff |

截圖：shots/actions-1280.png、shots/actions-390.png、shots/action-detail-1280.png
```
