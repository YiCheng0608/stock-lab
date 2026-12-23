# 新聞 `/news`

入口：頁尾「系統」頁（`/system`）的「新聞」連結（#631 起不在主導航；verify 直接開 `/news`），`NewsPage` → `NewsListView`（`frontend/src/news/NewsViews.tsx`）；詳情 `/news/:id` → `NewsDetailView`。

## API

| 檔名 | URL（前綴 `<API>/api`，`<API>` 為 API 的 origin） |
| --- | --- |
| `news-domestic.json` | `/news?category=domestic&limit=20` |
| `news-international.json` | `/news?category=international&limit=20` |
| `news-official.json` | `/news?source_kind=official_disclosure&limit=20` |
| `news-detail.json` | `/news/<id>`，`id` 取 `news-domestic.json` 第一則 `ai.status` 為 `done` 的項目（沒有就取第一則） |

## 驗證範圍

改到下列前端檔或 API route 時，CI 驗這一頁；規則見 [README 驗證範圍](README.md#驗證範圍)。

| 種類 | 對象 |
| --- | --- |
| 前端檔 | `frontend/src/news/NewsViews.tsx` |
| API route | `GET /dashboard` |
| API route | `GET /data-date` |
| API route | `GET /news` |
| API route | `GET /news/{news_id}` |

## 截圖

| 名稱 | 參數 |
| --- | --- |
| `news` | `--url <WEB>/news --name news`（1280 與 390） |
| `news-international` | `--url "<WEB>/news?tab=international" --name news-international --widths 1280` |
| `news-official` | `--url "<WEB>/news?tab=official" --name news-official --widths 1280` |
| `news-detail` | `--url <WEB>/news/<id> --name news-detail`（1280 與 390） |

## 預期資料與標記

| 區塊 | 資料來源 | 必須顯示的來源與資料日期 | 「推論」位置 | 空資料文案 |
| --- | --- | --- | --- | --- |
| 清單列（三個分頁，#523 起兩行一列，其餘在 `<details>` 展開區，`screenshot.cjs` 會展開） | 各分頁 API `items` | 標題（`display_title(title)`，見 N2）、來源（`source_name`；官方公告為來源標籤）、展開區的 `<分類> · <來源類型>`、時間行 `發布於／事件於／事件日 …`（或 `來源時間待核實／來源時間未提供`） | 有 AI 判讀的卡在方向後接整行 `AI 推論`；媒體新聞有已核實標的時，標的前有 `規則核實`（#732 起不帶規則版本，[NEWS_SPEC §2](../../../../docs/NEWS_SPEC.md#規則關聯)）；扣掉規則核實的標的後仍有 AI 候選時，相關標的之後多一行收合的 `AI 候選 · N 檔（規則核實 M、推論 K）`（只列非 0 的部分；不帶 `AI 推論` badge，所以 N4 的整行數不變；`screenshot.cjs` 會展開它，展開後是 `<代號> <名稱> · 規則核實：原文提及｜推論 · 模型把握…` 各行（#732 起沒有模型、提示版本與核對規則那一行）；#465 起不寫 `待核實`，[UI_COPY_SPEC §4](../../../../docs/UI_COPY_SPEC.md#4-新聞卡文案與折疊)） | 國內 `目前沒有符合條件的國內新聞。`、國際 `目前沒有符合條件的國際新聞。`、官方 `目前沒有符合條件的官方公告。` |
| 詳情：來源事實 | `news-detail.json` | 區塊 `來源事實`、來源名稱、時間行、`查看原文` 或來源說明 | — | 摘要空時 `NO_SUMMARY_TEXT` |
| 詳情：AI 摘要與判讀 | `news-detail.json` 的 `ai` | `產生時間 …`（#732 起不寫模型、提示版本與核對規則） | 標題 `AI 摘要與判讀` 下一行 `AI 推論`；候選標的每檔標 `規則核實：原文提及` 或 `推論`（#465 起不寫 `待核實`）；不顯示 AI 題材候選（#676） | `此則尚未產生 AI 摘要與判讀。` |

## 檢查

| 編號 | 類型 | 檢查 | 怎麼判 |
| --- | --- | --- | --- |
| N1 | CI | 頁面可用 | 每張截圖 `ready` true、`httpErrors` 與 `consoleErrors` 空、`overflow` false |
| N2 | CI | 列表與 API 一致 | 國內用 `news-1280.txt`、國際用 `news-international-1280.txt`、官方用 `news-official-1280.txt`（N3、N4 同）。三個分頁各自：API `items` 空時空資料文案為整行出現；否則前 3 則的顯示標題 `display_title(title)`（`page_checks.py`，與前端 `cleanNewsLead` 同規則、共用 `frontend/src/news/newsLead.cases.json`：去掉開頭的符號與署名，[NEWS_SPEC §6](../../../../docs/NEWS_SPEC.md#6-ui-與-api-契約)；官方公告的標題會被改寫，改比來源 badge 與時間行：badge 是 `newsSourceLabel(source_name)`（`frontend/src/presentation.ts`，例如 `MOPS` → `公開資訊觀測站公告`），時間行是 `事件日 <event_date 的 YYYY/MM/DD>`）依序為整行出現 |
| N3 | CI | 每張卡有時間 | 各分頁 `^(發布於\|事件於\|事件日) \|^來源時間(待核實\|未提供)$` 的行數 = API `items` 數 |
| N4 | CI | AI 標記 | 各分頁整行 `AI 推論` 的行數 = API `items` 中 `ai.status` 為 `done` 且 `ai.inference` 為 true 的數量 |
| N5 | CI | 新聞日期合理 | `facts.json` 的 `news_latest_published_at`（UTC，加 8 小時）不晚於現在的台北時間；國內第一則的時間行日期不晚於今天 |
| N6 | CI | 詳情分欄 | `news-detail-1280.txt` 有整行 `來源事實` 與 `AI 摘要與判讀`，`AI 摘要與判讀` 下一行是 `AI 推論`；`ai` 為 done 時有整行 `產生時間 <ai.generated_at 的台北時間 YYYY/MM/DD HH:mm>`（#732 起這一行只有時間）（`generated_at` 沒有時區為失敗，#234），否則有 `此則尚未產生 AI 摘要與判讀。`；沒有含 `候選題材` 或 `題材核對` 的行（#676，fixture 的 news 1 是帶題材的 `news_v3` 列） |
| N7 | 人工 | AI 摘要忠於原文 | 樣本：`/news?category=domestic&limit=100`（`/news` 沒有發布日篩選，所以依 `meta.next_cursor` 往後翻到 `D` 之前為止；安全上限 40 頁（`page_checks.NEWS_MAX_PAGES`，#1351：週一跑時週末三天的國內新聞就超過 500 則），上限到了仍沒翻過 `D` 記無法判定，原因寫第幾頁最舊的台北發布日與已取得幾則）中台北發布日等於 `D`、有 AI 判讀的前 5 則，API 順序（`manual/N7.json`，含 `/news/<id>` 的 `title`、`summary`、`description`、`source` 與 `ai`）。每則 `ai.summary` 的主體、數字、時間與事件都能在 `title`／`summary`／`description` 找到，沒有原文沒有的事實或結論；原文只有標題、無從核對的那則記無法判定。來源摘要被截斷（以「...」或半句結尾）時：摘要補完的內容若在同一則的 `title`／`summary`／`description` 找得到相同的主體、數字與時間，記符合；只補完被截斷的詞語、沒有新增主體、數字、時間或事件，記符合；補出三個欄位都沒有的內容（例如原文停在「能否快速」、摘要寫「能否快速止穩」），或把標題的內容寫成受訪者、機構說的，記不符。一則不符即失敗，證據寫 id、摘要原句與原文 |
| N8 | 人工 | AI 方向與關聯有原文依據 | 樣本同 N7（`manual/N8.json`）。每則 `ai.impact_direction` 與 `ai.impact_rationale` 能由原文推得（`ai.unsupported` 為 true 時方向應是未判定）；`ai.symbol_candidates` 依 `confidence` 判（#676 起不判題材候選：`news_v4` 不產生，`news_v3` 的舊題材頁面不顯示）：`high`、`medium` 的每一項在原文有提及或可直接推得；`low` 的（提示允許的題材或產業連想，#1818）原文沒提到該公司不算不符，但要同時符合兩點：頁面標「推論」與「模型把握低」（頁面依 `source_check` 不是 `mentioned`、`confidence` 是 `low` 標示，樣本沒有截圖時看這兩欄），且 `reason` 沒有寫出原文沒有的事實。代號與 `name` 對得上原文提及的公司就算有提及，交易所不在判準內（交易所與主檔不符時在證據附記代號與兩邊的交易所）。一則不符即失敗，證據寫 id、AI 的方向或候選與原文 |
| N9 | CI | 不出現已拿掉的說明文字（#732） | 讀三個分頁（`news-1280`／`390`、`news-international-1280`、`news-official-1280`）與 `news-detail-1280`／`390`。這些截圖都有第三方新聞的標題、摘要與 AI 摘要，所以只比 `page_checks.NEWS_UI_COPY` 的 9 句新聞頁自己的字（「提示版本」「核對規則」「候選標的不作為交易理由」「原始資料識別碼」「事件識別碼」「國內、國際財經新聞與官方公告」「規則核實 · v」「· 規則版本」「題材表版本」），不比 `REMOVED_COPY` 其他一般中文片語（例如新聞標題可能寫「不是越高越好」，PR #743 review 6884044663），任何一句出現就失敗，列出截圖、句子與所在行。#732 前清單頁首有「國內、國際財經新聞與官方公告；…」、AI 候選列與詳情判讀區末行有「模型 … · 提示版本 … · 核對規則 …」與「候選標的不作為交易理由」、詳情技術資訊有「原始資料識別碼：… · 事件識別碼：…」，所以改前失敗 |

## 陷阱

- 「有 AI 判讀」與前端 `usableAi` 相同：`ai.status` 為 `done` 且 `ai.inference` 為 true（方向欄位是 `ai.impact_direction`）。個股「新聞與公告」也用這個定義。
- DB 與 API 裡沒有時區的時間（例如 `news_items.published_at`、`ai.generated_at`）是 UTC，與台北時間比較前加 8 小時（N5）。
- `ai.symbol_candidates` 的 `exchange`／`name` 已依主檔更正（`exchange_corrected`，[NEWS_SPEC §5](../../../../docs/NEWS_SPEC.md#5-ai-摘要與推論)）；每項都有名稱，`listing` 是 `listed`、`delisted`（標「已下市」、不連結）或 `emerging`（名稱取自 TPEx 興櫃名冊，標「興櫃」、不連結，#512）。主檔與最新興櫃名冊都叫不出名稱的代號不在 `symbol_candidates`，改列在 `ai.hidden_symbol_candidates`（主檔與名冊都沒有為 `reason=code_unknown`，主檔同代號有多列、都不在模型寫的交易所為 `code_ambiguous`），頁面不顯示；N8 判讀時，這些代號不算模型提出的候選。
- `ai.prompt_version` 是 `news_v4` 或 `news_v3`（#676：兩版的摘要、個股候選、方向等價，切換前判讀的新聞仍是 `news_v3`，不重算；[NEWS_SPEC §5](../../../../docs/NEWS_SPEC.md#5-ai-摘要與推論) 等價版本）。`ai.theme_candidates` 在 `news_v4` 是 `[]`，`news_v3` 照回已存的題材，頁面都不顯示，N7、N8 不判。

## 判定

- 通過：N1～N6 全部通過；N7、N8 由人工判讀另記。
- 失敗：任一條失敗，列出編號、分頁、預期與實際。
- 無法判定：沒有失敗，但有檢查無法判定（截圖未 ready 或 API 非 200，或上游沒通過，見 [README 三態與上游](README.md#三態與上游)）；列出 URL 或上游編號。

## 輸出格式

```markdown
### 新聞 `/news`：通過

| 檢查 | 結果 | 原因類別 | 證據 |
| --- | --- | --- | --- |
| N1 | 通過 | — | 5 張截圖 ready，無錯誤，無橫向捲動 |
| N3 | 通過 | — | 國內 20／20、國際 20／20、官方 20／20 張卡有時間行 |
| N4 | 通過 | — | 國內 `AI 推論` 18 行 = API done 18 則 |

截圖：shots/news-1280.png、shots/news-390.png、shots/news-detail-1280.png
```
