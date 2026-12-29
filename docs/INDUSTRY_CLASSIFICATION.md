<!-- owns: 官方產業代碼、市場別代碼對照、mapper fail-closed、membership 日期語意、membership 期間轉換、錯配 membership 修復、群組成員與候選身分、題材表 -->
# TWSE／TPEx 產業分類契約

本文規範官方產業代碼對照、mapper 的 fail-closed 規則、collector 對一般產業／ETF／新上市 membership 的期間轉換，群組成員與候選的身分契約，以及人工維護的[題材表](#7-題材表)。Mapper 在 `backend/app/taxonomy.py`，membership 轉換在 `backend/worker/pipeline.py`。
## 1. 官方代碼來源

TWSE current 表由 B.12.00 基表加官方格式公告的變更組成，並與 OpenAPI 公司基本資料的 code 交叉檢查；TPEx 以 v5.41 完整表為主、V12.14 為交叉驗證。API 出表日只識別公司基本資料 snapshot，不是每檔分類的生效日。

| 來源 | 內容 |
| --- | --- |
| [TWSE IP 行情網路 B.12.00](https://www.twse.com.tw/staticFiles/product/broker/ff80808166388ea1016676ac941001e0.pdf) | 附錄三 01–31 基表。 |
| [TWSE 產業格式公告](https://eshop.twse.com.tw/zh/news/detail/0000000087e9b84901886b8d96940024) | 2023-07-03 起 code 16 更名並新增 35–38。 |
| [TWSE 公司基本資料](https://openapi.twse.com.tw/v1/opendata/t187ap03_L) | 上市公司產業別 code；另含 TDR code 91。 |
| [TPEx IP 行情網路 v5.41](https://dsp.tpex.org.tw/storage/eb_data/11405/1140500476-1.pdf) | current 完整表；2023-07-03 新增 35–38、停用 18／34。 |
| [TPEx 上櫃股票 IP V12.14](https://dsp.tpex.org.tw/storage/eb_data/11309/1130500936-1.pdf) | 分類表與 v5.41 一致。 |
| [TPEx 公司基本資料](https://www.tpex.org.tw/openapi/v1/mopsfin_t187ap03_O) | 上櫃公司產業別 code。 |

## 2. 市場別代碼對照表

`—` 表示 current 一般產業表不支援。internal canonical 是穩定的 group identity；官方市場別名稱以本表為準。`Tourism`、`Financial` 保留既有 key，觀光共用中文顯示為「觀光餐旅」。

| code | TWSE current 官方名稱 | TPEx current 官方名稱 | internal canonical／處理 |
| --- | --- | --- | --- |
| 01 | 水泥工業 | — | `Cement`（TWSE only） |
| 02 | 食品工業 | 食品工業 | `Food` |
| 03 | 塑膠工業 | 塑膠工業 | `Plastic` |
| 04 | 紡織纖維 | 紡織纖維 | `Textile` |
| 05 | 電機機械 | 電機機械 | `Electrical Machinery` |
| 06 | 電器電纜 | 電器電纜 | `Electrical Cable` |
| 07 | — | — | unsupported |
| 08 | 玻璃陶瓷 | 玻璃陶瓷 | `Glass` |
| 09 | 造紙工業 | — | `Paper`（TWSE only） |
| 10 | 鋼鐵工業 | 鋼鐵工業 | `Iron and Steel` |
| 11 | 橡膠工業 | 橡膠工業 | `Rubber` |
| 12 | 汽車工業 | — | `Automobile`（TWSE only） |
| 13 | — | — | unsupported |
| 14 | 建材營造 | 建材營造 | `Construction` |
| 15 | 航運業 | 航運業 | `Shipping` |
| 16 | 觀光餐旅 | 觀光餐旅 | `Tourism` |
| 17 | 金融保險 | 金融業 | `Financial`；市場原文分別追溯 |
| 18 | 貿易百貨 | — | `Wholesale and Retail`（TWSE only）；TPEx 已停用 |
| 19 | 綜合 | — | `Composite`（TWSE only） |
| 20 | 其他 | 其他 | `Other`；只接受精確 code 20 |
| 21 | 化學工業 | 化學工業 | `Chemical` |
| 22 | 生技醫療業 | 生技醫療 | `Biotechnology` |
| 23 | 油電燃氣業 | 油電燃氣業 | `Oil, Gas and Electricity` |
| 24 | 半導體業 | 半導體業 | `Semiconductor` |
| 25 | 電腦及週邊設備業 | 電腦及週邊設備業 | `Computer and Peripherals` |
| 26 | 光電業 | 光電業 | `Optoelectronics` |
| 27 | 通信網路業 | 通信網路業 | `Communications` |
| 28 | 電子零組件業 | 電子零組件業 | `Electronic Parts` |
| 29 | 電子通路業 | 電子通路業 | `Electronic Distribution` |
| 30 | 資訊服務業 | 資訊服務業 | `Information Service` |
| 31 | 其他電子業 | 其他電子業 | `Other Electronics` |
| 32 | — | 文化創意業 | `Cultural Innovation`（TPEx only） |
| 33 | — | 農業科技業 | `Agriculture Technology`（TPEx only） |
| 34 | — | — | TPEx 已停用的電子商務碼；unsupported |
| 35 | 綠能環保 | 綠能環保 | `Green Energy` |
| 36 | 數位雲端 | 數位雲端 | `Digital Cloud` |
| 37 | 運動休閒 | 運動休閒 | `Sports and Leisure` |
| 38 | 居家生活 | 居家生活 | `Household` |
| 80 | — | 管理股票 | 特殊狀態；不建一般產業排行 membership |
| 91 | 一般表未列；TWSE API 僅見於 TDR | — | 特殊證券碼；不建一般產業排行 membership |

## 3. Mapper 與 fail-closed 規則

- 官方 numeric input 必須同時有可辨識的 `exchange` 與兩位數 `code`；只對該市場 current ordinary code 回 canonical，其餘為 `None`。查表一律用 `(exchange, code)`，不得先跨市場查全域 code，因為市場專屬、停用與特殊碼不同。
- blank、`00`、TWSE 91、TPEx 80／18／34、未列碼、缺 exchange 或格式錯誤，都不建立 verified `official_industry`；`Other` 不能代表 unknown。
- current 官方 feed 必須保留 exchange＋numeric code 證據；英文 canonical label 只用於讀取既有列（`canonical_industry_label`），不能升格為官方事實。
- 只有 ordinary industry 可合併成跨市場 canonical group；membership source 至少保留 exchange。

## 4. 日期語意

| 欄位 | 語意 |
| --- | --- |
| `classification_evidence_at` | 官方碼表擷取／核對日，不是公司分類生效日。 |
| `membership_effective_date` | membership period 的起日，即本系統開始採用該觀測的日期，不是來源生效日。 |
| `market_data_as_of` | 價格、籌碼、features、group scores 與 signals 的市場截點。 |

`instruments.industry` 沒有 revision history，三種日期不得互換；上市日、raw 收錄日與 market as-of 都不能補造分類生效日。

## 5. Membership 期間轉換

Collector 對三個 domain 各自計算 desired state，只操作自己擁有的 membership：stock／IPO 的 ordinary `official_industry`、`group_type=etf`、`daily_hot_group` 的 `new-listings`；manual、其他熱門族群與 universe 中缺席的標的不動。

- **觀測日 D**：每筆 instrument 須唯一綁定同 batch、相符市場與 endpoint 的 capture；`captured_at` 取 `FetchedPayload.collected_at`（collector 寫入的 naive 值按 UTC 解讀），確認不在未來後轉 Asia/Taipei 日曆日為 D。D 是本系統開始採用該觀測的下限，不是來源生效日；`D > score_date` 時該 instrument 全部 skip 並記 warning。
- **一般產業**：current ordinary code 形成單一 desired group；可信的 non-empty numeric unknown／special／unsupported 形成空集合，只關閉舊 membership；blank、non-numeric 或有歧義的證據 fail-closed。只出現在新上市 endpoint 的 IPO 沒有產業來源，skip 並記 warning。
- **ETF**：`normalize_etf_category`（`backend/worker/sources.py`）把 TWSE `FundType`／TPEx `indexName` 對到本地 heuristic 類別，無法辨識的文字歸 `thematic`，不是官方 taxonomy；類別缺失或非法時整批 rollback，不關既有 ETF membership。ETF 轉為 stock／IPO 只接受相符的官方 current record。
- **期間**：同日同 group 不變更；改分類時舊 open row 關於 `D-1`、自 D 開新 row；可信空集合只關閉；不回填歷史。same-day 錯誤、future open、overlap／multiple-open、inactive 或 metadata 衝突在變更前拒絕，不刪歷史、不改日期、不任選一列；raw 可保留，membership／group 變更整筆 rollback。
- **新上市**：窗口為 `0 <= D-L <= 60` 個曆日（`L` 為官方掛牌日，`E=L+60`），與 20／60 根 bars 的可行動門檻分離。只有 `L<=D<=E` 才新建 bounded `[max(D,L), E]`；`L>D` 不預建，`D>E` 不回填；舊 open row 在窗口內補 `valid_to=E`，已過期只 forward-close 於 `D-1`；既有 bounded row 的 `valid_to` 與 E 不符時拒絕。缺 L 為 unresolved 並保留舊 membership。

### 5.1 既有錯配 membership 修復

Baseline（2026-09-14）之前匯入的 1984 筆一般產業 membership 用了錯誤的代碼→label 對照（例如 17 掛在 `Communications`、25 掛在 `Financial`），`valid_from` 填的是上市日。群組本身的 id、`name` 與 `display_name_zh` 和 label 一致，錯的是成員所在的群組。`python -m worker.cli industry repair`（`backend/worker/industry_repair.py`，[現有 worker CLI](ops/CLI.md#現有-worker-cli)）依下列規則修正：

- **證據**：`raw_payloads` 已保存的 `t187ap03_L`／`mopsfin_t187ap03_O` 擷取；每份都要核對檔案 sha256。同一檔在各份擷取的代碼不同，或和 `instruments.industry` 不一致，整批拒絕。
- **D0**：每檔第一次出現在擷取中的 Asia/Taipei 日期（正式 DB 多數是 2026-09-08），等同補做 collector 當天略過的觀測（§4 的 `membership_effective_date`），不是分類生效日。
- **membership**：錯誤群組的 row 關在 `D0-1`，canonical 群組從 D0 開新 row，source 與 collector 相同；collector 已在 Ds 轉換的標的補 `[D0, Ds-1]`。特殊碼（TDR 91）只關不開。不刪 row、不改 `valid_from`。
- **群組**：沿用 canonical id，不改名也不新建同義群組；canonical id 在 DB 不存在時才新建（正式 DB 有 11 個 label 原本沒有群組，例如 `Cement`、`Information Service`）。佔位群組的 id 是佔位 label 的雜湊，不能改名沿用。label 不屬於現行對照的群組（`Agriculture`、`Digital Content`、`Electronics`、`Industry · 31` 等佔位群組）設 `active=0`；canonical 群組的 `display_name_zh` 同步成 `INDUSTRY_DISPLAY_ZH`。collector 之後每次觀測也會同步顯示名。
- **收據與冪等**：預設 dry-run 不寫入；`--apply` 先驗證全部再寫，`ingestion_runs`（`run_type=industry_repair`）的 `metadata_json` 記證據 raw、每檔關閉與新開的期間。第二次執行回 `no_change`，不寫任何列。
- **D0 之前**：沒有觀測證據，舊 row 原樣保留。產品驗證（`news._is_verified_theme_for_instrument`）以現行代碼核對，含錯配成員的群組在這些日期 fail-closed，不對外顯示；成員本來就全對的群組（例如半導體）不受影響。個股頁（`GET /api/stocks/{exchange}/{symbol}`）的 `groups` 只回截止日當天有效的列，每列以同一截止日跑族群頁的 `api._product_group_taxonomy_verified`，官方群組再以 `_is_verified_theme_for_instrument` 核對該列本身：通過才回 `verified=true`、`display_name`（`display_name_zh`）與 `name`；未通過（例如截止日早於 D0 的舊錯配列）回 `verified=false`，`name` 與 `display_name` 為 null，前端顯示「族群關聯待核實」，不顯示產業名稱。

## 6. 群組成員與候選身分

`GroupDailyScore.details_json` 以 `member_return_identity_version` 與 `candidate_identity_version`（皆為 `instrument-id-v1`）標記 typed 身分；`hot_group_v1` 公式、候選排序與 top 4 上限不受本節影響。`Instrument.status`、類型與 ETF 類別沒有歷史版本，下列核對不構成 PIT 證明。

- **結構**：`member_returns[]` 與 `candidate_instruments[]`（score 已排序成員的 top 4）每列有正整數且非布林的 `instrument_id`（同一 DB 的本地鍵）與非空 `exchange`、`symbol`，ID 與 pair 各自唯一；`candidate_symbols` 是等長同序的文字投影，不能反推身分。沒有 marker、marker 未知、結構錯誤、重複或投影不一致時，該 score 的成員報酬或候選來源整份 fail-closed，不以 symbol 猜測。
- **策略輸入**（`worker.pipeline._resolve_group_member_return`）：以 `instrument_id` 找列並核對 exchange＋symbol；`excess_return_20d` 只接受有限數值；結果寫入 Signal 的 `rule_evidence_json.group_member_return_lookup`，拒絕時走缺資料語意。
- **Decision 候選**（`decision._group_candidate_ids`）：先以 `score.trading_date` 驗證 ID 對應、當日有效 membership 與 producer 的類型／ETF 類別 gate，任一列不合即拒絕整個 score；再以 requested as-of 逐 ID 排除已退出或 inactive 者，不改綁同 symbol 的另一列。
- **回補與 coverage**（`worker.backfill._candidate_instrument_keys`）：合法 typed 候選逐列對照 Instrument 後，納入目前 active 的 ID；不套 decision 的 membership 縮選，malformed score 只移除該 score。
- **Public API**（`api._public_candidate_identity`）：另回 `public_candidate_identity_version="instrument-id-string-v1"` 與十進位字串 `instrument_id`；以來源日 `score.trading_date` 驗證 membership 與 gate，任一不合即整份 `candidate_instruments` 為空。族群詳情只在 typed 身分合法時連到 `/stocks/{exchange}/{symbol}`；候選「評分日期」讀 score `trading_date`，成員表讀 members response `meta.data_as_of`。

## 7. 題材表

題材是人工維護、可跨產業、一家公司可屬多個題材的族群，與官方產業分開排行（[hot_group_v1](spec/hot_group.md)）。驗證在 `backend/app/theme_table.py`，寫入在 `backend/worker/themes.py`。

**檔案格式**：`backend/data/themes/themes_v1.json`，`schema_version="theme-table/v1"`，頂層有 `table`（`themes_v1`）、`version`（`YYYY.MM.DD` 或 `YYYY.MM.DD.N`）與 `themes[]`。

| 層級 | 欄位 |
| --- | --- |
| 題材 | `id`（小寫 kebab-case）、`name`（顯示名，不得含 ETF）、`description`、`keywords`（題材詞與產品詞，供[證據核對](#71-證據核對)；只存在檔案，不寫 DB）、`valid_from`（必填）、`valid_to`（可空）、`members[]` |
| 成員 | `instrument`（`TWSE:XXXX` 或 `TPEx:XXXX`）、`name`（只供人工對照，不參與比對）、`relation`、`relevance`、`valid_from`／`valid_to`（可省略，預設沿用題材日期，且必須落在題材期間內）、`evidence[]`（至少一筆；每筆的 `url`、`title`、`quote` 皆必填，`quote` 是頁面原文摘錄） |

`relation` 的值：`core_business` 表示主要業務就是該題材；`product_line` 表示有該題材的產品線；`supply_chain` 表示供應該題材的零組件、設備或材料。`relevance` 的值為 `high`、`medium`、`low`。證據只收公開、可開啟的頁面；找不到證據的成員不收。2026-11-24 起新收的成員只用 B 類官方證據：MOPS 公司基本資料的「主要經營業務」、公司年報或法說簡報（公司官網）；初版的成員有一部分是財經媒體報導。

**驗證**：缺證據或證據缺 `title`／`quote`、URL 不是 http(s)、日期倒置、成員日期超出題材期間、同題材重複成員、重複題材 id、代號格式錯誤、DB 查無代號、代號不是股票，或寫入 `source` 的 JSON 超過 500 字，都會讓整批拒絕。錯誤訊息會指出位置：`themes[序號]` 後接括號內的題材 id，`members[序號]` 後接括號內的代號，再接欄位名（如 `.evidence`）。

**DB 對照**

- `theme_groups`：`id="theme-<id>"`、`group_type="theme"`、`definition_version="<table>:<version>"`（如 `themes_v1:2026.10.17`）、`source` 與 `name_source` 為 `theme_table:backend/data/themes/themes_v1.json`、`display_category="題材"`、`name_status="verified"`。
- `group_memberships`：`valid_from`／`valid_to` 取上述成員期間，`role="member"`、`confidence=1.0`。`source` 是精簡 JSON，欄位固定為 `kind`（`theme_table`）、`url`（第一筆證據）、`relation`、`relevance`、`theme_version`（同 `definition_version`）。其餘證據、標題與引文只保存在 JSON 檔。

**版本與生效／失效**：每次修改表都要更新 `version`，sync 時把新版本寫入 `definition_version`。sync 比對 DB 現有題材的 `definition_version`：表版本較舊時整批拒絕；版本相同但題材欄位或成員期間、證據 JSON 有任何不同時也整批拒絕，並列出每個異動的題材／成員位置（檔案路徑不算內容）。題材與成員不從表中刪除，失效一律填 `valid_to`；sync 只關閉期間，不刪列。DB 有開放中的題材 membership、表內卻沒有該題材或成員時，整批拒絕。同一成員改用較晚的 `valid_from` 重新納入時，舊的開放期間關在新起日前一天。重跑同一版本不改任何列。

**初版與回溯限制**：`2026.10.17` 收 12 個題材、77 筆成員，生效日統一為 2026-01-01，是人工回溯判定的起日；表版本日（2026-10-17）之前算出的題材榜含後見之明，不代表當時就能取得這份分類，這段期間的題材榜與回測不能當成當時可知的結果。`2026.11.24` 加 11 個題材（被動元件、導線架、封測、銅箔／銅箔基板、PCB、機器人、電源／BBU、軍工／無人機、ASIC／矽智財、矽晶圓、資安），成員取自 [#1003](https://github.com/YiCheng0608/stock-lab/issues/1003) 的草案、過[證據核對](#71-證據核對)才收；`valid_from` 是加入當天 2026-11-24，不回溯，所以這 11 個題材在 2026-11-24 前沒有分數。草案是看過去哪些股票一起漲擬的，成員名單本身仍帶後見之明，只是不再回填到過去的日期。`2026.12.18` 加工業電腦（凌華、廣積、威強電），來自每週核對的候選題材（[#1634](https://github.com/YiCheng0608/stock-lab/issues/1634)），`valid_from` 是加入當天 2026-12-18，不回溯；這 3 檔是因為近期一起動才被找出來，同樣帶後見之明。`2026.12.29` 加網通設備（中磊、智易、普萊德、海華、建漢、正文、啟碁），也來自每週核對（[#1965](https://github.com/YiCheng0608/stock-lab/issues/1965)），`valid_from` 是加入當天 2026-12-29，不回溯，同樣帶後見之明；成員來自走勢分開的兩群：前 4 檔是候選題材那一群，後 3 檔是同樣做網通設備、由統籌補進來的另一群，兩群之間的相關比群內低，題材的漲跌不代表 7 檔同步。

**候選題材群組**：`group_type="theme_candidate"`（`active=false`、`name_status="pending_verification"`、成員 `role="candidate"`）由 daily 的新題材發現寫入，等統籌核對，產生方式與核對流程見 [7.3 候選題材](#73-候選題材)；這類群組即使誤設為 active 也不計分、不進榜。

**欄位值域（現行）**

| 欄位 | 值與意義 |
| --- | --- |
| `theme_groups.group_type` | `official_industry` 官方產業；`etf` ETF 類別；`instrument_theme` 舊 ETF 主題；`daily_hot_group` 新上市觀察；`theme` 題材表題材；`theme_candidate` 待核實候選題材（[7.3](#73-候選題材)） |
| `theme_groups.name_status` | `pending` 名稱未對照；`official`／`verified`／`approved` 可顯示（`app.news.is_verified_theme`）；`pending_verification` 候選題材待核實 |
| `group_memberships.role` | `member` 一般成員；`candidate` 候選題材的待核實成員 |

### 7.1 證據核對

`python -m worker.cli themes verify`（[現有 worker CLI](ops/CLI.md#現有-worker-cli)），程式在 `backend/worker/theme_evidence.py`。一筆成員要全部通過才收：

1. 代號在執行環境的 DB 存在而且是股票（`instrument_type` 為 `stock` 或 `ipo`）。在 worktree 的測試容器跑時 DB 是空的，代號全部回 `unknown instrument`；要對正式標的核對，在 scheduler 容器跑，或像 [#1015](https://github.com/YiCheng0608/stock-lab/issues/1015) 那樣以 `verify_table` 搭配本機 `/api/instruments` 的型別。
2. 每筆證據的頁面抓得到（HTTP 200），`quote` 逐字出現在頁面文字裡。頁面去掉 HTML 標記與 `<script>`／`<style>`；頁面與 `quote` 兩邊都做 NFKC（全形英數轉半形）並刪掉所有空白，所以頁面的換行與 `<br>` 不影響比對，但字要一字不差（分大小寫）。
3. MOPS 公司基本資料的網址寫成 `https://mops.twse.com.tw/mops/#/web/t05st03?companyId=<代號>`（給人看的頁，可以直接打開；其他寫法的 `t05st03` 網址，包括舊站的，一律判不過、不送請求）。這種頁由程式改向新站的 `POST https://mops.twse.com.tw/mops/api/t05st03` 讀（[來源](DATA_SOURCES.md#mops-舊站與電子書的搬移)），另有兩條：網址的 `companyId` 要等於成員代號；`quote` 只比「主要經營業務」（公司名稱或其他欄位裡的詞不算），而且頁面與 `quote` 兩邊都先去掉「、」，因為新站把這一欄的換行寫成「、」。其他頁不去「、」。回應的 `code` 不是 200、不是 JSON 或沒有這個欄位，都算頁面抓不到。
4. 每筆 `quote` 至少含題材 `keywords` 裡的一個詞（不分大小寫）。沒有 `keywords` 的題材不能核對。

範圍用 `--theme <id>`（可重複）與 `--since <YYYY-MM-DD>`（成員生效日在這天以後）選，兩個都給時取交集。一般只跑 `--since <當天>`：新題材與新換進來的成員生效日都是當天，已涵蓋。不指定範圍就核對全部，但初版成員有一部分的 `quote` 不含題材詞、證據多半是媒體頁，過不了全表核對，這是已知限制；所以全表核對不當成合併條件。

頁面一次抓一頁、間隔 3 秒，同一網址一次執行只抓一次，抓不到也不再抓（MOPS 各公司的 API 網址相同，快取與存檔以帶代號的頁面網址分開）；`--save-dir` 把抓到的頁面（MOPS 是 API 回的 JSON）與 `index.json`（網址、檔名、SHA-256、抓取日）存下來，`--pages-dir` 讀存下來的頁面重核、不連網。任何成員不過就 exit 1，結果列出每個不過的位置（寫法同上面「驗證」的錯誤訊息）與原因；不寫 DB。

限制：

- 工具只讀 HTML 與 MOPS 新站的 JSON。年報、法說簡報的 PDF 一律判不過，現在只能用 MOPS 主要經營業務或公司官網的 HTML 頁當證據。
- 連網核對直接連 `mops.twse.com.tw` 與公司官網，不經 collect 的官方來源節流（`sources._throttle_official_host`），所以避開台北 21:15～23:30（daily）。
- 只讀公開頁面（MOPS、公司官網），低頻、不註冊帳戶、不改 User-Agent 繞過拒絕；TPEx 產業價值鏈平台的條款拒絕自動讀取，不用它。
- 核對只證明引文真的在官方頁面上、而且提到題材；成員的 `relation`／`relevance` 合不合理由統籌 review 判斷。題材詞是提案的人自己定的標準（像「測試」「晶圓」都很寬），所以改 `keywords` 要在 PR 本文列出新增或刪除的詞與理由，不能只為了讓單一成員過關而加詞。

### 7.2 維護流程

每週一次，表的所有修改都走同一條路：

1. **提案**：AI（本機 [LLM CLI](ops/AGENT_PROVIDERS.md)）提出新題材與成員，每筆成員附 B 類證據的 `url`、`title`、`quote`。提案的 Issue 或 PR 本文記模型與提示版本。新題材的 AI 提案由 daily 自動寫成候選題材（[7.3](#73-候選題材)），統籌每週從候選題材挑；既有題材的新成員仍由工程師或統籌照同樣格式手動提案。
2. **改表**：在任務 branch 改 `themes_v1.json`，`version` 改成當天（同一天第二次改用 `YYYY.MM.DD.N`）。
3. **核對**：跑 `themes verify --since <當天> --save-dir <目錄>`（避開上面的 daily 時段），不過的成員刪掉不收，不改寫 `quote` 去湊頁面；存下來的頁面放 evidence 目錄並寫 `SHA256SUMS`。
4. **review 與合併**：PR 附核對結果；統籌看 `relation`／`relevance`、`keywords` 的異動與證據來源後合併。合併後統籌在正式 DB 跑 `themes sync`（驗證失敗 exit 1 且不寫入），題材榜由下一次 analyze／daily 計分。

改表的規則：

- **新題材**：補 `id`、`name`、`description`、`keywords`、`valid_from`（加入當天，不回溯）與至少 3 筆過核對的成員。
- **新成員**：加進題材的 `members[]`，成員 `valid_from` 填加入當天。
- **換掉成員**：在舊成員填 `valid_to`（最後一天），不刪列；同一檔之後要再收，改用較晚的 `valid_from`，sync 會把舊的開放期間關在新起日前一天。
- **停用題材**：題材填 `valid_to`，成員跟著題材的期間結束；不從表刪除。題材熱度長期沒有、或產品已經不是公司的主要業務時停用。

### 7.3 候選題材

題材表以外、正在一起動的一群股票，由 daily 的 theme_discovery 步驟每晚找出來，寫成待核實的候選題材（[#1018](https://github.com/YiCheng0608/stock-lab/issues/1018)；分群的方法、門檻、AI 呼叫上限與重放見[排程「新題材發現」](ops/SCHEDULING.md#新題材發現)）。

**產生方式**

1. 量價共振分群存進 `theme_cluster_runs`／`theme_cluster_members`。
2. 至少 3 檔、而且沒有一個現有題材或候選題材佔超過一半的群，交本機 [LLM CLI](ops/AGENT_PROVIDERS.md) 判斷是不是同一個題材；是的話回 `id`、`name`、`description`、`keywords` 與成員（只能從群內挑），每個成員附 `relation`、`relevance`，以及從程式附上的 MOPS「主要經營業務」逐字摘錄的 `quote`。`keywords` 是 AI 自己給的（1～8 個，每個 2～10 字，一個字的詞擋掉），程式保證的是 `quote` 出現在那一欄（只容許「、」的差異）而且含其中一個詞，`relation`／`relevance` 與詞選得合不合理留給統籌核對。模型與提示版本（`theme_discovery_v1`）記在 run 與每一列的 `source`。
3. 每個成員以 [7.1 證據核對](#71-證據核對)的 `check_member` 核對：證據網址是該檔的 MOPS 公司基本資料，`quote` 要出現在「主要經營業務」（比對時不看「、」）、含 `keywords` 裡的詞，代號要是股票。沒過的成員不寫入；過的不到 3 檔、名稱或 id 和現有題材相同、或回應格式不對時，整個提案不寫入。
4. 寫入 `theme_groups`：`id="candidate-<id>"`、`group_type="theme_candidate"`、`active=false`、`name_status="pending_verification"`、`display_category="候選題材"`、`definition_version` 與 `name_source` 記提示版本，`source` 是精簡 JSON（`kind="theme_discovery"`、`keywords`、`model`、`prompt_version`、分群 run 與群號）。成員 `role="candidate"`，`valid_from` 是那天（不回溯），`source` 記 `evidence="mops_t05st03"`（網址由代號重建，不存，`source` 才不會超過 500 字）、`quote`、`relation`、`relevance` 與同樣的模型、提示版本、分群日期與群號（`cluster_run_id` 在同一天重跑分群後會指到已換掉的 run，以日期與群號為準）。任何一個成員的 `source` 超過 500 字時整個提案不寫入，那次呼叫的 raw 照樣保存。同一個 id 之後再出現時，只補上還沒有開放期間的成員。

**不計分**：候選題材不進題材榜與族群分數（`_group_board` 回 `None`），今日名單的族群分項、主流族群前 20、策略的族群確認與個股頁的「所屬族群」也都不讀它（AI 提的關聯不出現在事實欄）；候選池只以「量價共振群」來源使用分群結果（[#1020](https://github.com/YiCheng0608/stock-lab/issues/1020)），不把候選題材當題材來源。這幾點由 `backend/tests/test_theme_discovery.py` 鎖住。

**核對流程**：統籌每週一次看候選題材（`group_type="theme_candidate"` 的群組與成員 `source`）。要收的，照 [7.2 維護流程](#72-維護流程)把題材與成員寫進 `themes_v1.json`（`valid_from` 填收進表的那天、證據重跑 `themes verify`），合併後 `themes sync` 寫成 `theme` 群組；候選題材本身不改成 `theme`，也不刪。不收的留著，之後同一群再出現時因為已有候選題材佔多數，不會再送 AI。
