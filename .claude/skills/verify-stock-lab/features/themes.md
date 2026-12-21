# 族群 `/themes`

入口：主導航「族群」，`ThemesPage` → `ThemesBoardView`（`frontend/src/themes/ThemeViews.tsx`）；詳情 `/themes/:id` → `ThemeDetailView`。路徑：今日熱門族群 #1 → 族群詳情。

選股工作台（`/workbench`，`frontend/src/workbench/`，[#1711](https://github.com/YiCheng0608/stock-lab/issues/1711)，[選股工作台](../../../../docs/spec/workbench.md)）從族群頁 h1 旁與今日名單「熱門族群」標題列的「選股工作台 →」進入，不在主導航，歸在本頁的驗證範圍：改到工作台、入口或 `GET /workbench/*` 時 CI 驗本頁（入口元件同時驗今日）。`page_checks.py` 不截工作台、也沒有它的檢查；四區的順序、各自載入與重試、網址的分頁窗口排序、缺值原因、「AI 推論」只標一次與「我的 N 檔」由前端測試（`workbench/workbench.test.tsx`、`copy.test.tsx`）涵蓋，三支端點由 `backend/tests/test_group_flow.py`、`test_workbench_flow_store.py`、`test_list_status.py` 涵蓋。族群頁本身只多 h1 旁一個連結，G1～G9 照舊。

## API

| 檔名 | URL（前綴 `<API>/api`，`<API>` 為 API 的 origin） |
| --- | --- |
| `themes-industry.json` | `/themes?board=industry&limit=100` |
| `themes-theme.json` | `/themes?board=theme&limit=100` |
| `theme-detail.json` | `/themes/<T>`，`T` = 今日記下的 `items[0].theme_id` |
| `theme-members.json` | `/themes/<T>/members?page=1&page_size=30&sort=turnover` |
| `theme-heat.json` | `/theme-heat`（「熱度」分頁，#1017；假資料庫只核對 API 值，頁面沒有截圖，見陷阱） |

## 驗證範圍

改到下列前端檔或 API route 時，CI 驗這一頁；規則見 [README 驗證範圍](README.md#驗證範圍)。

| 種類 | 對象 |
| --- | --- |
| 前端檔 | `frontend/src/themes/ThemeViews.tsx` |
| 前端檔 | `frontend/src/workbench/WorkbenchPage.tsx` |
| 前端檔 | `frontend/src/workbench/workbench.ts` |
| 前端檔 | `frontend/src/workbench/WorkbenchLink.tsx` |
| 前端檔 | `frontend/src/workbench/workbenchPath.ts` |
| 前端檔 | `frontend/src/aiTrace/aiTrace.ts` |
| API route | `GET /dashboard` |
| API route | `GET /data-date` |
| API route | `GET /themes` |
| API route | `GET /themes/{theme_id}` |
| API route | `GET /themes/{theme_id}/members` |
| API route | `GET /theme-heat` |
| API route | `GET /news` |
| API route | `GET /workbench/flow` |
| API route | `GET /workbench/hot-stocks` |
| API route | `GET /workbench/mine` |

## 截圖

| 名稱 | 參數 |
| --- | --- |
| `themes` | `--url <WEB>/themes --name themes`（1280 與 390） |
| `themes-theme` | `--url "<WEB>/themes?board=theme" --name themes-theme --widths 1280` |
| `theme-detail` | `--url <WEB>/themes/<T> --name theme-detail`（1280 與 390） |

## 預期資料與標記

| 區塊 | 資料來源 | 必須顯示的來源與資料日期 | 「推論」位置 | 空資料文案 |
| --- | --- | --- | --- | --- |
| 產業／題材榜 | `themes-*.json` | 整行 `共 <meta.total> 個`（#666 起不寫榜名，分頁籤已標）的下一行 `資料 <B/>`（與頁面日期 `D` 同一天時沒有，#661）；`meta.data_as_of` 與 `trading_date` 不同時再接 `官方資料 <data_as_of>` | — | `meta.empty_message` 或 `此榜目前沒有族群` |
| 族群詳情 | `theme-detail.json`、`theme-members.json` | 標頭 `資料 <B/>`；`熱度走勢` 與 `五分項` 卡各有 `資料 <B/>`（與頁面日期 `D` 同一天時沒有，#661）；`成員資料截至 <M/>`（`M` 等於 `D` 時沒有）；成員最新日線早於 `M` 的列在收盤下寫 `資料 <該根日期/>` | — | `走勢資料不足（需至少 2 個交易日的分數）`、`此日期沒有有效成員`、`此族群尚無已核實關聯的新聞` |

`B` = 該榜 `meta.trading_date`；`M` = `theme-members.json` 的 `meta.data_as_of`。

## 檢查

| 編號 | 類型 | 檢查 | 怎麼判 |
| --- | --- | --- | --- |
| G1 | CI | 頁面可用 | 每張截圖 `ready` true、`httpErrors` 與 `consoleErrors` 空、`overflow` false |
| G2 | CI | 榜單資料日期標記 | `themes-1280.txt`（產業榜）整行 `共 <total> 個`（#666）的下一行是 `資料 <B/>`；`themes-theme-1280.txt`（題材榜）的 `共 <total> 個` 同樣；`B` 等於 `D` 時下一行不能是 `資料 ` badge（#661）；`B` 等於 `facts.json` 的 `group_scores_latest_trading_date` |
| G3 | CI | 榜單內容 | 在 G2 之後（G2 沒通過時 G3 的失敗記「無法判定（上游 G2）」）。`items` 空時同 today T5 的[空狀態交叉核對](README.md#空狀態交叉核對)：DB 或 dashboard 有該日名次就失敗，都沒有才查空資料文案。兩行清單（#522）：1280 沒有以 `排名\t族群` 開頭的表頭；1280 與 390 各自對 `items[0]` 與 `items[-1]` 查：`#<rank>` 為整行、下一行為 `display_name`；其後第一個 `分數 ` 開頭的行再隔一行（「五分項」按鈕）起，依序是 `相對報酬`、`廣度`、`量能`、`法人`、`催化劑` 與各自的值（`components` × 100 取整數，進位同 JS `toFixed`；null 為 `—`），再接 `成員（檔）` 與 `<eligible_members>／<member_count>` |
| G4 | CI | 沒有新聞題材建議區 | `themes-1280.txt` 沒有整行 `新聞題材建議`、`新聞聚合 · AI 推論`、`目前沒有新聞題材建議`（族群頁已移除這一區，#627） |
| G5 | CI | 詳情日期（用 `T`，上游 today T5） | `theme-detail-1280.txt` 整行 `熱度走勢` 與 `五分項` 的下一行都是 `資料 <B/>`（`B` 等於 `D` 時下一行不能是 `資料 ` badge，#661）；`M` 不等於 `D` 時有 `成員資料截至 <M/>` 這行，等於時沒有以 `成員資料截至` 開頭的行 |
| G6 | CI | 詳情成員（用 `T`，上游 today T5） | 表頭以 `代號\t名稱\t市場\t收盤（元）\t漲跌幅（%）\t成交金額（億元）\t5 日相對（%）\t20 日相對（%）` 開頭的行存在（題材榜後接 `\t證據`）；`theme-members.json` 第一個成員的 `symbol` 與 `name` 出現在同一行；`第 1／<total_pages> 頁 · 共 <meta.total> 檔` 存在（`total_pages` 以每頁 30 檔計；只有 1 頁時 `MemberPager` 只顯示 `共 <meta.total> 檔`） |
| G7 | CI | 今日到族群一致（用 `T`，上游 today T5） | 今日頁 `#1` 的族群名稱 = 本頁產業榜 `items[0].display_name` = `theme-detail.json` 的 `theme.display_name`，且這個名稱在 `theme-detail-1280.txt` 的 `← 回到…榜` 之後、`排名` 之前為整行出現 |
| G8 | CI | 成員依成交金額排序（用 `T`，上游 today T5） | 頁面預設排序：`theme-members.json`（`sort=turnover`）的 `items` 依 `turnover` 由大到小、null 在最後、同值依代號；`theme-detail-1280.txt` 以 `<symbol>\t` 開頭的成員列，代號順序等於 `items` 的 `symbol` 順序 |
| G9 | CI | 五分項橫條與漲跌文字（#654、#675；詳情用 `T`，上游 today T5） | 在 G2 之後。讀 `themes-1280`、`themes-theme-1280`、`theme-detail-1280` 截圖 JSON 的 `graphics`。兩個榜：每列三個漲跌文字（1／5／20 日）與五條五分項橫條（相對報酬、廣度、量能、法人、催化劑），依 `items` 順序；詳情：`theme-detail.json` 的 `board` 榜上 `theme_id` = `T` 那一列的五分項（不在榜上時五條都是無資料）與 `relative_returns`（不在榜上時用 `theme.metrics.relative_return_1d／5d／20d`）。橫條與漲跌文字（沒有底色）的判法同 today T19 |
| G10 | CI | 不出現已拿掉的說明文字（#732） | 讀 `themes-1280`／`390`、`themes-theme-1280` 與 `theme-detail-1280`／`390`（`T` 有值時）。`REMOVED_COPY`（同今日 T23）任何一句出現就失敗；族群詳情列有相關新聞標題，所以詳情只比 `NEWS_UI_COPY`（同 N9），列出截圖、句子與所在行。#732 前榜單「說明」有計分方法「產業與題材各自成榜…」、「名稱後的兩個分項…」與「今日名單 N 檔是當日今日名單中…」，所以改前失敗；「分數 0–100…「—」表示該項無資料」保留 |

## 陷阱

- 族群榜（#522）兩個寬度是同一份兩行清單，`#<rank>` 一行、名稱在下一行，G3 兩個寬度同一個判法。五分項收在每列的 `<details>`，`screenshot.cjs` 會展開它們，txt 有每一列的五分項；族群榜不收「顯示其餘」。
- 390 的成員卡超過 10 張時，其餘收在「顯示其餘 N 檔」`<details>` 裡（#300）；`screenshot.cjs` 會展開它們，`theme-detail-390.txt` 仍有每一張卡。#666 起每張卡的成交金額與題材證據在卡內「更多」`<details>`，截圖展開後也在文字裡。
- 族群詳情（#666）：排名、分數、有效成員是頁首一行統計，頁面文字仍是 `排名` 開頭的一行（G7 以它為族群名之後的界線）；成員表單位／空白說明句在「族群成員」標題列的「說明」`<details>` 裡（#732 起沒有題材表版本），截圖展開後在成員表頭之前。
- 「說明」`<details>` 在 `共 N 個` 那一行的右側，展開後的單位句（#732 起只剩這一句）在 `資料 <B/>` 之後，不影響 G2。
- 產業榜是 `/themes` 預設分頁，題材榜要帶 `?board=theme`；兩榜的 `B` 各自取該榜的 `meta.trading_date`。
- 「熱度」分頁（`?board=heat`，[theme_heat_v1](../../../../docs/spec/theme_heat.md)，#1017）讀 `/theme-heat`，列的版面同族群榜，展開是六分項（5 日超額、20 日超額、成交金額、法人、廣度、新聞）；工具列有「不是買賣訊號」badge，當日沒有新聞分項時另有「新聞無資料（…）」badge。G1～G10 都不讀這一頁：CI 模式只以 `fixture_data.EXPECTED` 核對 `/theme-heat` 的值，`page_checks.py` 的截圖清單沒有它；人工驗收時以 `screenshot.cjs --url "<WEB>/themes?board=heat"` 拍 1280 與 390，對 `/theme-heat` 的 `items` 順序、`heat` × 100 與六分項百分位核對。
- 分數橫條（#654）與漲跌文字（#675）保留數字：族群榜明細五分項的值行與族群詳情「五分項」卡的值仍是 0–100 整數或 `—`（G3 照舊比對）；1／5／20 日相對報酬是沒有底色的紅漲綠跌文字，文字仍是 `±N.NN%`。列標題後的最高、最低分項與族群成員表的 5／20 日相對維持純數字。圖形由 G9 讀 `graphics` 檢查。

## 判定

- 通過：G1～G8 全部通過。
- 失敗：任一條失敗，列出編號、預期與實際。
- 無法判定：沒有失敗，但有檢查無法判定（截圖未 ready 或 API 非 200，或上游沒通過，見 [README 三態與上游](README.md#三態與上游)）；列出 URL 或上游編號。

## 輸出格式

```markdown
### 族群 `/themes`：失敗

| 檢查 | 結果 | 原因類別 | 證據 |
| --- | --- | --- | --- |
| G2 | 失敗 | 產品缺陷 | `共 34 個` 的下一行是空白與表格說明，缺 `資料 2026/10/21`（themes-1280.txt 第 17～19 行） |
| G5 | 通過 | — | 熱度走勢、五分項皆 `資料 2026/10/21`；成員資料截至 2026/10/21 |

截圖：shots/themes-1280.png、shots/themes-390.png、shots/theme-detail-1280.png
```
