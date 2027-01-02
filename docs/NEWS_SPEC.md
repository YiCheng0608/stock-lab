<!-- owns: 新聞目標與來源政策、新聞資料契約、新聞去重與事件影響、新聞時間與排序、新聞 AI 摘要與推論、新聞 UI 與 API 契約 -->
# 新聞與市場事件規格

本文定義新聞來源、事件、時間與呈現的目標契約；實作狀態見 [ROADMAP](ROADMAP.md)，來源 coverage 見 [DATA_SOURCES](DATA_SOURCES.md)。

## 1. 目標與來源政策

新聞需回答新增資訊、可得時間、受影響公司／題材、傳導理由與反面證據，並分開來源事實、系統推論與未知。新聞篇數或情緒不能直接作買賣訊號。

| `source_kind` | 內容 |
| --- | --- |
| `official_disclosure` | MOPS、交易所公告、公司行動、停復牌。 |
| `macro_official` | 政府、央行、官方統計與海外市場事件。 |
| `media` | 使用條件已確認的媒體、公司採訪與產業消息。 |

新增來源不得覆寫官方行情或把推論寫成官方事實，新增前的記錄要求見[資料來源](DATA_SOURCES.md#來源選用原則)。無法取得的內文不可由搜尋摘要或模型記憶補寫。feed URL 不是單篇原文。

## 2. 資料契約

| 領域 | 欄位／規則 |
| --- | --- |
| 來源 | source_kind、source_name、source_item_id、canonical URL、source_url_kind=item/feed/none、raw 參照。 |
| 分類 | `category`：官方事件投影為 `company`（有標的）／`taiwan`；新聞 feed 為 `domestic`（國內）／`international`（國際）。`/api/news?category=` 依值精確篩選。 |
| 內容 | 原始標題、可保存的內文／摘要、語言、content_hash；原文與 AI 摘要分欄。 |
| 事件 | event_type、群組 ID、新增資訊、修訂／撤回狀態、supersedes_id；既有版本不可覆寫。 |
| 時間 | published_at、event_at、event_date、collected_at、first_available_at、revision_available_at、generated_at，以及時區、精度與可信度。 |
| 關聯 | exchange+symbol、題材、方法、原始證據、程度與生效／失效時間；不能只靠 symbol 消除跨市場歧義。 |
| 影響 | scope、positive/negative/mixed/unknown、傳導理由、期間、反證與方法。 |
| 稽核 | 事實引用、抽取／模型／提示版本、輸入雜湊、驗證結果；必要時含 reviewer／reviewed_at。 |
| 官方事件投影 | `events` 投影成 `news_items`（`app.news`）。由寫入事件或族群成員的 worker 路徑在 commit 前投影；新聞 GET（`/api/news`、`/api/news/{id}`）只在投影指紋（`NEWS_PROJECTION_VERSION`、事件與成員）變了才重投影；首頁與 dashboard 的 GET 不檢查、不投影（[#1665](https://github.com/YiCheng0608/stock-lab/issues/1665)）（[action tier 預算與新聞投影](ops/SCHEDULING.md#action-tier-預算與新聞投影)）。 |

來源可信度、關聯證據、影響推論與預測機率必須分欄；confidence 不能一欄包辦或解讀為報酬把握。

### 規則關聯

新聞 feed 的已核實標的與產業由 `worker.news_batch.RelationMatcher` 以規則比對標題與描述，`impact_method` 記規則版本，目前 `rule:exact-name-code/v3`（[#461](https://github.com/YiCheng0608/stock-lab/issues/461)）。v1 到 v2 加了下列第 3、4 點的簡稱與兩字名稱，以及 ETF 與 `ipo`（[#451](https://github.com/YiCheng0608/stock-lab/issues/451)）。v2 到 v3 加了第 3 點去掉產業尾詞的全名，泰山移進兩字排除表，「亞昕科技」加進阻擋詞組（第 3、4、9 點）。

1. **對象與名稱來源**：上市／上櫃的普通股（含 `instrument_type=ipo`，上市 60 天內），以及 ETF。代號與三字以上名稱不論 `status`，兩字名稱只算上市中（`status` 為 `active`／`dormant`）的列（第 4 點）。名稱取 `instruments.name`，也就是 TWSE `t187ap03_L` 的「公司簡稱」、TPEx `mopsfin_t187ap03_O` 的 `CompanyAbbreviation`、ETF 的 `t187ap47_L`「基金簡稱」與 `etfFilter`（[DATA_SOURCES](DATA_SOURCES.md) 的 universe 來源）。公司全名（「公司名稱」）只用第 3 點那一種，其餘不用：多數已由簡稱或代號命中，又有「台灣半導體」（5425 台半）這類一般片語。不另抓資料，也不手寫別名表。
2. **代號**：只在有脈絡時算命中：同一檔的名稱也出現、代號後接 `-TW`／`.TW`／`-TWO`，或前面是「代號」；純數字不算（「ETF冠軍竟然不是0050」不算）。同一代號在兩個交易所都有時，只由名稱決定。ETF 帶字母的代號（`00981A`、`00679B`）同樣適用。
3. **名稱**：每檔普通股的名稱有正式簡稱、去掉上市標記（帶 dash 的 `-KY`、`-DR`、`-創`，以及 `*`）後的名稱，以及去掉結尾「投控」「控股」後的名稱（日月光投控 → 日月光）；最後一種若是別檔的正式簡稱就不用（中光電仍是 5371，不是 3718 中光電投控）。另外，公司全名（去掉「股份有限公司」）若以另一檔上市中普通股的兩字簡稱開頭（含去掉「投控」「控股」後成為兩字的名稱，即上面最後一種：上緯投控的上緯、中化控股的中化等 9 個，與第 4 點讀的兩字名稱一致，[#475](https://github.com/YiCheng0608/stock-lab/issues/475)），就當成自己公司的別名（聯華電子是 2303，不會被讀成 1229 聯華；中華電信是 2412）。媒體常省略全名結尾的產業詞，所以從全名結尾逐一去掉產業尾詞（`INDUSTRY_SUFFIXES`：科技、工業、化學、電能、碳素、實業、開發、生技、投資控股等），只要還剩三字以上，剩下的名稱也算別名（群光電能是 6412 群電，不是 2385 群光；中鋼碳素是 1723 中碳，不是 2002 中鋼）。與任一檔的正式簡稱相同，或兩家公司都會產生的名稱不收。這份名單由 `tools/research/news_full_name_aliases.py` 從已存的上市、上櫃公司基本資料 raw 機械產生，存成 `backend/data/news/full_name_aliases.json`，檔內記來源 endpoint、raw id、sha256 與出表日期；主檔變動後重跑並 commit。ETF 的名稱是基金簡稱，去掉括號內的舊名（「(原:元大電子)」）。
   - 三字以上、含中文、不在常用詞排除表（`NAME_ONLY_STOPWORDS`：台灣大、大台北、新天地等）的名稱單獨出現即算。ETF 名稱要 5 字以上（`ETF_NAME_MIN_LENGTH`）才單獨算，「新台灣」（0060）、「富邦科技」（0052）要代號。
   - 名稱落在文中更長的名稱或阻擋詞組（`NAME_BLOCKERS`：「中華電視」不是中華電、「大華銀投信」不是 9905 大華、「愛普生」不是 6531 愛普、「亞昕科技」（登興櫃的另一家公司）不是 5213 亞昕）內時不算，只算最長者。
4. **兩字名稱**：不帶代號也算。2026-11-05 副本（主檔 11/04）的上市中普通股有 1,996 檔，去掉上市標記後是兩字的有 1,370 檔（68.6%）。其中 1,366 個名稱沒有別檔同名，扣掉兩字排除表剩 1,342 個；加上去掉「投控」「控股」後才是兩字的 9 個（上緯投控 → 上緯等），可不帶代號比對的兩字名稱共 1,351 個，64 個屬一般詞名稱。這些名稱要同時符合：
   - **上市中且唯一**：只看 `status` 為 `active`／`dormant` 的列，沒有別檔上市中的普通股有同一個名稱。「台南」（1473 台南、5906 台南-KY）這類同名不同市場仍要代號；已下市或轉市的舊列不讓上市中的同名列變得不唯一（欣雄 TPEx `transferred`／TWSE `active`），下市股的兩字名稱要帶代號。
   - **不在更長的名稱內**：文中的更長名稱、阻擋詞組或排除詞蓋住它就不算（台聯電不算聯電，聯發科不算 1459 聯發）。
   - **位置**：在標題的段落開頭，也就是標題開頭，或前一字是標點、符號或空白；前一字是中文、英文字母或數字都不算（「東南亞」不算南亞，「12時報」「22日成」不算）。或在標題、描述中自成一段：前一字同上，後面是非中文字元或結尾（「群創、友達、鴻海」「捷迅Q3」「其中 全新(2455)」）。
   - **不在兩字排除表**（`TWO_CHAR_STOPWORDS`）：一般詞、地名、基金或他公司同名，只在帶代號時才算。表的來源：以 2026-10-20～11-02 的 3,863 則國內新聞逐一判讀新增命中，新增命中有一半以上錯誤者，以及知名同名（三星＝Samsung、惠普＝HP）。另有驗收時在 11/03～04 找到的「南港」「中華」，所以這兩個是樣本內調整（第 8 點）。佳能、大宇、大塚、康普（外國公司同名）與阻擋詞組「愛普生」是 #457 第二輪 review 加的，時間在事先登錄的樣本外抽樣之後（第 8 點）。泰山（地名，原在一般詞名稱）與阻擋詞組「亞昕科技」來自 #461 的量測（第 9 點）。
   - **一般詞名稱只在自成一段時算**（`TWO_CHAR_COMMON_WORDS`）：也是一般詞、地名或機構名（新興、全新、大量、信義、精英、光明、大成、美食、大同、中工等），作為詞出現在標題開頭（「新興市場」「全新iPhone」「大量資金」「信義區」「大同小異」，#457 review）時不算。前一字同上。後面先跳過空白，接著要是標點或結尾；字母、數字、中文都不算，所以「上詮、全新、前鼎」「其中 全新(2455)」「其中 全新」算，「全新iPhone」「全新 iPhone」「大量 資金」不算。名單是 #457 review 列出的詞，加上從唯一的上市兩字名稱中逐一挑出的一般詞與地名、機構名；陽明、南亞、博大、無敵是第二輪 review 在樣本外抽樣之後加的。列表中的一項仍算自成一段，所以地名放在列表裡（「桃園、泰山、台南」）仍會命中；這樣誤配的地名要移進兩字排除表（泰山，#461）。
5. **產業**：已核實的官方產業顯示名稱後接「股」「類股」「族群」「產業」「業」時，寫入 `theme_ids_json`；名稱落在公司名稱或更長的產業名稱內（「台光電股」的光電、「其他電子業」的電子）不算，「其他」「綜合」不比對。
6. **寫入**：`symbols_json` 寫 `exchange:symbol`（個股頁依 `exchange:symbol` 或官方投影的純代號比對）；`impact_scope` 有標的為 `instrument`，只有產業為 `theme`，都沒有時 `macro_official` 為 `market`，其他為 `unknown`。時間衝突的列不比對（`impact_method=time_consistency_conflict`）。
7. **版本與重算**：`news_items` 的 `symbols_json`、`theme_ids_json`、`impact_scope`、`impact_method` 是現行關聯，API、個股頁、[候選分數](spec/candidate_score.md)的新聞分項與 LLM 題材核對 B 都讀它們。規則升版時，每次新聞收集在抓 feed 之前，把 `status=active`、`impact_method` 是舊版規則、`published_at`（沒有時用 `collected_at`）在 3 天內（`RELATION_RERUN_WINDOW`，與 §5 LLM 升版的窗口相同）的列以新版重算並改寫這四欄；更早的列保留舊版結果，`impact_method` 照實記舊版，畫面顯示舊版本號。舊值保存在同一個 commit 寫入的 `run_type=news_relations` ingestion run：`metadata_json.items[]` 是關聯有變的列（`news_item_id`、`previous` 的 method、`symbols`、`theme_ids`、`impact_scope`，以及新值），`unchanged` 依舊 method 列出關聯沒變的 id；沒有要重算的列就不開 run。已寫入的候選 run 不重算（候選規格「同日不重算」），之後的候選以新關聯計算。
8. **誤配控制的驗收**（2026-11-04 正式 DB 副本，逐筆結果在 [PR #457](https://github.com/YiCheng0608/stock-lab/pull/457)）：
   - **樣本內（11/03～04，727 則國內 `active` 新聞）**：
     - 有標的的則數：v1 340（46.8%）→ v2 400（55.0%）；`news_v3` 已判讀的 303 則：122（40.3%）→ 152（50.2%）。
     - AI 個股候選落在規則命中內的比例：66.7% → 81.3%。
     - 修正前的 v2 新增約 115 個「新聞×標的」，全數檢視找到 3 個錯誤（9905 大華←大華銀投信、2101 南港←地名、2204 中華←截斷的中華電信），以阻擋詞組「大華銀」與排除詞「南港」「中華」修正。修正後新增 112 個，抽 30 個判讀全部正確。這次抽樣是在修正之後、對同一批資料重抽，所以 30/30 是樣本內數字，不代表新資料的正確率。#457 review 的修正（全名別名、一般詞名稱、只看上市中的列）沒有改變這兩天的結果。
   - **樣本外（10/16～19，562 則；副本中 10/20 以前只有這 4 天，調參與驗收都沒用過）**：
     - 有標的的則數：v1 275（48.9%）→ v2 312（55.5%），新增 94 個「新聞×標的」，沒有 v1 命中被移除。
     - 抽樣：在 PR 事先登錄種子（`random.seed(20261020)`）、方法與判準後，只抽一次 30 個，**30/30 正確**。
     - 抽樣外的 64 個另外看過一次，有 1 個錯：1218 泰山被「桃園、泰山、台南」這個地名命中。依事先登錄，抽完之後不再改規則，留給後續處理。
   - **抽樣之後的調整**（#457 第二輪 review）：一般詞名稱後面接空白不再算段落結尾，加了外國公司同名的排除詞、5 個一般詞與阻擋詞組「愛普生」。所以上面樣本外的 30/30 是調整前的規則。調整後重跑兩組資料：樣本內新增 111 個（少了 1 個），樣本外 v2 311 則（55.3%）、新增 93 個（少了 1 個）。少掉的 2 個都是正確的標題開頭「南亞」（1303），沒有因此移除錯誤命中；樣本外抽到的 30 個中，有 29 個在調整後仍命中。上面的泰山錯誤在列表中，調整後仍在，v3 才移除（第 9 點）。
9. **誤配的量測**（#461）：兩字名稱是最常誤配的一類，用兩支唯讀工具在正式 DB 唯讀副本上量，結果不進 DB。兩支都以台北日期取 `coalesce(published_at, collected_at)` 落在期間內、`status=active` 的新聞，預設 `category=domestic`。
   - `tools/research/news_two_char_hits.py --db <副本> --since <日期> --until <日期> --out <json>`：列出期間內只靠兩字名稱成立的「新聞×標的」，也就是拿掉第 4 點就不會命中的那些（沒有帶脈絡的代號，也沒有更長的名稱）。依名稱彙總則數、位置（標題開頭、標題段落、描述段落）、例句與新聞 id，給人工判讀用。
   - `tools/research/news_relation_diff.py --base-root <另一份 checkout>`：同一批新聞分別用這份 checkout 與另一份（例如 `git archive` 出來的上一版規則）的 `RelationMatcher` 比對，列出新增與移除的「新聞×標的」。`--sample N --seed S` 從新增的裡面只抽一次；新增不足 N 個時全部列入，其餘從兩字名稱命中抽。
   - **每次補排除表都記資料期間，驗收用沒用過的期間**。v3 的調參期間是 2026-10-16～11-04 的 5,324 則國內新聞（11/05 副本），都是 #451 用過的日期。兩字名稱命中有 753 個、197 個名稱，全部看過；錯誤命中只有泰山（地名列表，1/1）、亞昕（「亞昕科技」，3/3）與長榮（長榮航空，1/7）。前兩個依錯誤過半的標準補進排除表與阻擋詞組，長榮未過半，不收。同一期間 v2 → v3 新增 0 個、移除 4 個，移除的 4 個都是錯誤命中；去掉產業尾詞的全名在這段期間沒有出現。

## 3. 去重、新資訊與事件影響

1. 同來源先按 source_item_id／canonical URL 去重；缺 ID 時才以來源、標題、日期、標的與雜湊建立可重現鍵。
2. 不同來源的同一事件可合併成事件群組，但保留各來源；主卡只計一次催化劑並顯示其他來源數。
3. 首次事件、補充、更正、撤回與轉載分開，更新用版本或 supersedes 關係，不改寫歷史。
4. 影響預設 unknown。來源明示內容是事實；營收、成本、供需或價格影響是推論，需另列方法、證據與不確定性。
5. AI 可提出關聯候選；只有來源或規則已驗證者進入已核實標籤，低把握項留在待核實區。
6. 缺內文或必要證據時不生成摘要、精確期間或正負結論。有合法可用原文時，AI 摘要也必須獨立標示並附引用。
7. 價格反應只呈現具名窗口的相對報酬、量能、跳空／延伸與可能解釋，不宣稱已完全反映。負面事件或多篇轉載不得增加正向機會分數。

新聞 feed 的實作（`worker.news_batch`）：

- 同來源以 guid 為 `canonical_key`，沒有 guid 時用 canonical URL（統一 https、主機小寫，去掉 `utm_*`、`mod` 等追蹤參數、fragment 與結尾斜線）；guid 或 canonical URL 任一已存在就視為同一則。既有列重跑時不改寫，`published_at` 保持第一次寫入的值；例外只有下方非股市內容排除改 `status`，以及規則升版時重算近 3 天的關聯（[§2 規則關聯](#規則關聯)第 7 點）。
- 跨來源：標題經 NFKC、小寫並去掉空白、標點與符號後相同，且台北時間同一天者，給同一個 `dedupe_cluster_id`，各來源各保留一列；沒有來源時間的不併群。
- 規則關聯（標的、產業、`impact_scope`、版本與重算）見 [§2 規則關聯](#規則關聯)。
- `impact_direction` 一律 `unknown`，`confidence` 為 `unknown`。
- 非股市內容排除（`news-filter/v1`，`worker.news_sources.exclusion_reason`），只用下列規則，不用 LLM；分類或關鍵字有變動就升版：
  - 分類：單篇 URL 路徑的目錄段落屬於該來源的排除分類，原因記 `section:<段落>`。中央社排除 `ahel`（生活，含彩券開獎）、`asoc`（社會）、`amov`（娛樂）、`aspt`（運動）、`aloc`（地方）、`acul`（文化）；CNBC 排除 `make-it`（CNBC Make It）、`select`（CNBC Select）。其他來源的 URL 沒有分類段落，不套這條。
  - 標題關鍵字：標題經 NFKC 與小寫後含下列詞即排除，原因記 `title:<類別>`；只看標題，摘要提到不算。`lottery`：今彩539、大樂透、威力彩、雙贏彩、三星彩、四星彩、樂合彩、賓果賓果、刮刮樂、Powerball、Mega Millions。`society`：車禍、命案、兇殺、凶殺、墜樓、溺斃、性侵、酒駕。
  - 被排除的新聞照常寫入，`status=excluded`，不刪除，raw 照存。`/api/news`、個股頁新聞、候選新聞分項與 LLM 批次只讀 `status=active`，所以不顯示、不送判讀；同時是時間衝突的列仍會出現在 `time_consistency=conflict` 的稽核查詢。每個 feed 的 run `metadata_json.feeds[]` 記 `excluded`（筆數）與 `excluded_items`（`canonical_key`、標題、URL、原因）。
  - 既有列：每次收集先用目前規則檢查該來源 `status=active` 的列，符合者只把 `status` 改為 `excluded`，其他欄位不動，清單記在 run 的 `metadata_json.filter.existing_excluded`，`filter.version` 記規則版本。

## 4. 時間與排序

事件發生、來源發布、第一次可取得、系統收錄、模型產生與版本修訂是不同時間。決策不得使用當時尚不可得的資料；盤後新聞的 decision time 必須晚於其 availability，不可一律寫成 T 日 13:30 已知。日常顯示依序選擇已核實的 `published_at`、`event_at`、`event_date`。純日期不得補時分秒；皆未知時顯示「來源時間未提供」。無衝突時 `collected_at` 只作內部排序依據，不因此成為已驗證新消息，並歸入時間待核實區。`product-time/v1` 只投影既有值：`time_consistency` 不為 conflict、basis 在 allowlist 且 precision 為 date／datetime 時，對應時間角色才可標為已知。aware datetime 依 offset 正規化 UTC；date-only 仍只顯示日期。unverified／none、非法 basis/precision、naive、missing 與 conflict 均保留 unknown＋reason。`collected_at` 不等於 `first_available_at`，response 組裝時間也不是歷史 `generated_at`。

- 同一快照依 `display_time desc`，再依 time_basis（published、event、event_date、collected）、time_precision、canonical_key desc、id desc 穩定排序。
- cursor 綁定相同排序鍵、搜尋／篩選及快照或版本；更正排序時間須建立版本或讓舊 cursor 明確失效。
- MOPS 內文日期只可作衝突核對，不自動寫入 published／event time。衝突項不進預設最新串流或交易理由。
- 官方除權息日期是生效日（`event_date`，精度 date），不是公告發布日或第一次可得日；未來生效預告保留，不當作本次發布時間。
- 回測只讀決策時可取得版本。無法證明歷史 availability 的回補資料不能作精確 PIT 新聞特徵。

## 5. AI 摘要與推論

LLM 產出的摘要、關聯候選與方向判讀與來源事實分欄保存，並標「推論」與方法；用途與呼叫方式見 [ROADMAP](ROADMAP.md#保留的產品取捨)。有引用的摘要與可重現的規則關聯不要求每則人工核准。時間／來源衝突、重大影響但證據不足、低把握題材關聯、更正或撤回爭議進待覆核區，確認前不得作已核實交易理由。保留抽樣覆核、錯誤追蹤及撤回機制。來源內容只能當資料，不得改變規則、讀取帳密或觸發外部操作；AI 摘要不能繞過行情、籌碼或執行 gate。

LLM 批次的實作（`worker.news_llm`，執行方式見 [現有 worker CLI](ops/CLI.md#現有-worker-cli)）：

- **選取**：`status=active`、目前提示版本與其等價版本（見下方「等價版本」）都尚無 `done`／`skipped_stale`／`rejected` 結果，且 `published_at`（沒有時用 `collected_at`）在執行當下 3 天內的新聞。超過 3 天者標 `skipped_stale` 不送 LLM，之後也不再選取。
- **排程與額度**（[#450](https://github.com/YiCheng0608/stock-lab/issues/450)）：news 工作每 2 小時一輪，每輪結束後跑一次 news-llm（[排程](ops/SCHEDULING.md)），不另設補跑輪。
  - **每輪則數**：最多 `news_llm.DEFAULT_LIMIT` 100 則（4 次呼叫，每 25 則一批），只呼叫實際需要的批數。
  - **選取順序**：前一半額度（50 則）給最近 2 小時（`FRESH_WINDOW`，一輪的間隔）收錄的新聞，新的在前；其餘額度給窗口內其他還沒處理完的新聞，舊的在前（`published_at`，沒有時用 `collected_at`）。新進新聞再多，每輪至少有一半額度留給舊新聞，所以前一天的新聞不會被吃掉額度而變成 `skipped_stale`。
  - **每日上限**：同一台北日所有 run 合計最多 `DAILY_CALL_LIMIT` 48 次呼叫，即 12 輪 × 4 次，最多 1,200 則。平日收錄 450～600 則；以 11/03 的 588 則在正式 DB 副本上重播，沒有積壓時一天約 27 次。用滿只發生在升版或停機後的積壓：重播時窗口內 987 則積壓用 19 輪（約 38 小時）補完，11/02、11/03 的新聞都沒有變成 `skipped_stale`。
- **輸入**：每則只送 id、來源名稱、分類、標題、來源摘要（前 600 字）與台北時間的 `published_at`，不抓正文。新聞放在提示末尾的 `<news>` JSON 區塊，`<`、`>` 轉成 JSON escape，內文無法關閉或偽造區塊；提示要求把區塊內容當資料。呼叫帶 `--tools ""`（不提供任何內建工具）、`--strict-mcp-config`（不載入 MCP server）與 `--setting-sources ""`（不載入使用者、專案、本機設定，因此不含其中的 hook 與 CLAUDE.md），在空的暫存目錄執行；子程序環境移除 `CLAUDECODE`、`CLAUDE_PID`、`CLAUDE_EFFORT` 與所有 `CLAUDE_CODE_*`、`ANTHROPIC_*`（保留 `CLAUDE_CONFIG_DIR` 與容器用的 `CLAUDE_CODE_OAUTH_TOKEN`，見 [容器內的 claude 與 gh 認證（.env）](ops/SETUP.md#容器內的-claude-與-gh-認證env)）。環境有 `ANTHROPIC_API_KEY` 或 `ANTHROPIC_AUTH_TOKEN` 時拒絕執行，只用訂閱登入。
- **提示版本**：提示文字在 `backend/worker/prompts/<版本>.md`，目前 `news_v4`（[#676](https://github.com/YiCheng0608/stock-lab/issues/676)：`news_v3` 拿掉 `theme_candidates` 那一段，其餘逐字相同；不再產生題材候選，省下約 15% 的輸出 token，見 #676 AC-1）。`news_v3`（[#413](https://github.com/YiCheng0608/stock-lab/issues/413)：在 `news_v2` 之上要求題材候選只列原文寫出、或能由原文寫出的產品、技術、產業名稱直接推得的題材，不因公司的營收、股價替它補上原文沒寫的產業，英文新聞的題材名稱只能是原文寫出的英文詞，並逐字引用原文片段 `evidence`）。`news_v2`（[#262](https://github.com/YiCheng0608/stock-lab/issues/262)）在 `news_v1` 之上要求摘要的主體、數字、時間與事件都在標題或摘要找得到，數字照原文寫法抄，不把甲的事實接到乙，不補原文沒寫的因果、期望或議題，來源摘要在句中截斷時不替它補完；理由欄也只能用原文寫出的事實。程式釘住提示的 SHA-256，改提示必須升版。模型別名 `sonnet`（`news_llm.MODEL`；#262 起由 `haiku` 改為 `sonnet`：同一批 30 則以 `news_v2` 實測，haiku 兩輪各有摘要寫了原文沒有的事實，sonnet 沒有）。雜湊只涵蓋經 stdin 送出的提示文字；CLI 內建系統提示、模型別名對應的實際模型與管理員層（managed）設定不在雜湊內，實際模型另記在 `llm_model`。升版後 3 天內的新聞以新版本重跑並新增一列（選取規則與每日上限同上），舊版本結果保留；更早的新聞不重跑，畫面也不顯示它們的舊版本結果（見下方 API）。新版本與舊版本等價時例外（見下方「等價版本」）。新聞提示升版時，[候選評分](spec/candidate_score.md#candidate_score_v7)讀的 `llm_prompt_version` 要同時升版，或新版本與它等價（測試 `test_score_reads_the_news_prompt_version_the_news_llm_writes`）。
- **等價版本**（[#676](https://github.com/YiCheng0608/stock-lab/issues/676)）：`news_llm.EQUIVALENT_PROMPT_VERSIONS = ("news_v4", "news_v3")`。`news_v4` 的摘要、個股候選與方向判讀的提示與核對規則都和 `news_v3` 相同，只少了題材候選，所以這三部分的結果互相等價：
  - 等價的範圍：`ai_summary`、`ai_symbol_candidates_json`、`ai_impact_direction`／`ai_impact_scope`／`ai_impact_rationale`／`ai_unsupported`。題材候選不在內（`news_v4` 的列一律空陣列）。
  - 選取：已有 `news_v3` 的 `done`／`skipped_stale`／`rejected` 的新聞不再以 `news_v4` 送出，也不補 `skipped_stale` 列；`news_v3` 只到 `pending` 的照常以 `news_v4` 送。
  - 讀取：API（下方）、候選評分的新聞方向（`worker.candidates`）與候選說明的新聞摘要（`worker.candidate_notes`）都經 `news_llm.done_results` 取 `done` 結果，一則同時有兩版時取 `news_v4`。`candidate_score_v7` 的設定與 `config_json` 照舊寫 `llm_prompt_version: "news_v3"`，這個值涵蓋等價的 `news_v4`（`news_llm.read_versions`），不升評分版本。
  - 切換日：部署含 `news_v4` 的版本那天（日期與第一輪的輸出 token 記在 #676 AC-4）。之前判讀的新聞是 `news_v3` 列，之後是 `news_v4` 列，`news_v3` 已完成的列不重算。日後要比較兩版的方向判讀，用 `prompt_version` 欄位分開。
  - 撐住等價的檢查：測試 `test_news_v4_is_news_v3_without_the_theme_candidates_section` 比對兩份提示檔，只允許差在題材候選那一段；改了 `news_v4` 其他段落就失敗，必須升成新版本，新版本不沿用這組等價。
- **保存**：`news_llm_results` 每則×提示版本一列（unique），欄位 `ai_summary`（≤80 字繁中）、`ai_symbol_candidates_json`（`exchange:symbol`＋理由＋把握 high／medium／low）、`ai_theme_candidates_json`（題材名＋理由＋`evidence`，只存通過下方題材核對的候選；`news_v1`、`news_v2` 的列沒有 `evidence`；`news_v4` 起一律空陣列，欄位與舊列保留，#676）、`ai_impact_direction`（positive／negative／mixed／unknown）、`ai_impact_scope`（instrument／theme／market）、`ai_impact_rationale`、`ai_unsupported`，以及 `llm_model`（CLI 回報的實際模型）、`prompt_version`、`llm_input_hash`（送出內容的 SHA-256）、`llm_run_at`、`llm_status`（`done`／`pending`／`skipped_stale`／`rejected`）、`llm_error` 與 ingestion run、raw 參照。`news_items` 的 `symbols_json`、`theme_ids_json`、`summary`、`impact_*` 不被改寫。
- **驗證**：Python 端以同一份 schema 檢查：回應須含每個送出 id 恰一次，物件不得有 schema 以外的 key，代號須符合 `^(TWSE|TPEx):[0-9A-Z]{4,6}$`，摘要 ≤80 字、理由與方向理由 ≤120 字；`news_v4` 的 schema 沒有 `theme_candidates`，回了這個 key 的那則算不符 schema（#676）。逐則判定（#450）：漏回、同一 id 回了不只一次、或不符 schema 的那則標 `pending`，`llm_error` 寫 `item_failed <n>/3: <原因>`，同批其他則照常寫入；不是這批送出的 id 不寫入。回應整體結構不對（不是 `{"items": [...]}`），或沒有任何一則有效（空的 `items`、id 都不是整數這類系統性錯誤）時，才整批標 `pending`（`schema_mismatch`），不算進任何一則的次數（PR #455 review）。單則失敗的那則下一輪照一般選取重送；同批有其他則有效時的單則失敗累計 3 次（`MAX_ITEM_ATTEMPTS`，第一次加最多重試 2 次）時改存 `rejected`（`llm_error` 結尾 `not sent again`），不再送。整批失敗不算進該則的次數，也不歸零：`llm_error` 以 `item_failed <n>/3 earlier; ` 開頭保留計數。所以一批只有那一則、又被漏掉時不計次數，它的重送次數只受 3 天窗口限制。`unsupported=true` 時方向一律存 `unknown`。重試失敗只更新狀態與原因，不清掉同版本已有的 AI 欄位。
- **摘要核對**：通過 schema 後逐則核對。標題或摘要含漢字的新聞，`summary_zh` 裡每個數字（NFKC、去掉千分位逗號後的 `\d+(\.\d+)?`）都要以完整數字出現在送出的標題或摘要（`3` 不能靠 `30` 過關，`44` 不能靠 `44.28` 過關）；英文新聞因為允許把金額換成中文單位，不核對。不過的那則存 `rejected`，`llm_error` 寫 `summary_check: numbers <數字> not in the source`，不寫 AI 欄位（模型輸出留在 raw），同批其他則照常 `done`；`rejected` 算已完成，同版本不再送。主體錯接這類錯誤沒有低誤殺的確定性規則，只靠提示約束與 verify 的人工檢查 N7。
- **題材核對**（只用於 `news_v3` 的列，[#413](https://github.com/YiCheng0608/stock-lab/issues/413)；`news_v4` 不產生題材候選，核對程式隨 [#676](https://github.com/YiCheng0608/stock-lab/issues/676) 移除，以下記錄 `news_v3` 列當時的寫入規則）：通過摘要核對的那則，逐個題材候選以規則核對（`news_llm.theme_check`），不由 LLM 自評。比對前標題、摘要、題材名與 `evidence` 都做 NFKC、casefold、去掉所有空白；`evidence` 再去掉頭尾的引號、刪節號與標點。
  1. `evidence` 要整段出現在送出的標題或送出的摘要（前 600 字）其中之一，否則原因 `evidence_not_in_source`。
  2. 題材要符合下列其一，否則原因 `theme_not_in_source`：A. 題材名出現在標題或摘要（題材名的字之間可隔空白；題材名開頭或結尾是英數字時，原文那一端不能接著英數字，所以「AI」不算出現在 OpenAI、said 裡）；B. 這則新聞規則命中的標的（`news_items.symbols_json`，不是 LLM 的個股候選；裸代號比對所有交易所）在新聞台北日期屬於某個 active 的官方產業或題材表題材，且題材名與該群組的 `display_name_zh`／`name`（含以 `／`、`/`、`、` 分開的各段）互相包含，較短的一方至少 2 字（例：台積電→「半導體」）；C. 題材名的單位（每個漢字、每段連續英數字）過半出現在標題或摘要，2 個單位的題材要兩個都在（例：5943「光通訊」3 個字有 2 個、5961「雲端服務」4 個字都有；5942「電子檢測設備」6 個字、「電子檢測」4 個字都只有 2 個，「電力」在「台積電…」只有 1 個）。
  3. 英文來源（標題與摘要沒有漢字）的中文題材名沒有確定性的比對方式，C 只能靠英數單位過，實際上只有 A、B；國際新聞的題材因此變少，屬缺資料留空。
  不通過的候選不寫進 `ai_theme_candidates_json`，那則的摘要、個股候選與方向照常 `done`（模型原始輸出留在 raw）。丟棄紀錄寫 `data_quality`：`entity_type=news_llm_theme`、`entity_key=news:<id>:<提示版本>`、`as_of_date` 為 run 日、`status=theme_dropped`、`source=news_llm`，`checks_json.theme_check` 有 `news_item_id`、`prompt_version`、`llm_model`、`ingestion_run_id`、`raw_payload_id`、留下的數量 `kept` 與 `dropped`（每個候選原文＋`cause`＋`source_language`：`chinese`／`non_chinese`）；ingestion run 每批的 `theme_dropped` 與結果的 `themes_dropped` 也記。可用 `/api/system/data-quality?entity_type=news_llm_theme` 查。規則抓不到「字有對上、意思推不出」的題材，仍靠 verify 的人工檢查 N8。
- **失敗**：超時、非 JSON、回應結構不對只影響該批，其他批照跑。run 結束成 `failed` 或 `partial` 時，`error` 一定寫原因，`metadata_json.reason` 記原因代碼（多個時以逗號分隔，例如 `item_failed`、`invalid_json`、`daily_call_limit`）；收尾前發生例外時，當輪就記 `failed` 與 `run_error: <例外>`，已發出的呼叫照算進每日上限。未登入（含 token 過期或被撤銷，判定見 [容器內的 claude 與 gh 認證（.env）](ops/SETUP.md#容器內的-claude-與-gh-認證env)）、額度限制或 CLI 無法啟動時，該批標 `pending` 並停止本次執行，其餘批次記為 skipped、不寫列，不再呼叫。
- **API**：`/api/news`、`/api/news/{id}`、個股詳情的 `news`（`include=news` 才回，#601；個股頁新聞分頁讀 `/api/news`）每則有 `ai` 物件（`/api/dashboard` 不再帶 `news`，#625）（只取目前提示版本 `news_llm.PROMPT_VERSION` 與其等價版本的 `done` 結果，兩版都有時取 `news_v4`（`news_llm.done_results`，#676）；都沒有結果、是 `pending`／`skipped_stale`／`rejected` 時為 `null`，其他舊版本的 `done` 一律不顯示，因為舊版本沒經過目前版本的摘要核對（[#308](https://github.com/YiCheng0608/stock-lab/issues/308)：`news_v1` 的摘要在 N7 抽到寫了原文沒有的事）；前端照「無 AI 摘要」顯示，來源事實照常；同一則在各處相同，列表一次查完），`inference=true`，含摘要、候選、方向、範圍、理由、`unsupported`、模型、提示版本、輸入雜湊與 `generated_at`；`theme_candidates` 保留給舊客戶端，`news_v4` 的列是 `[]`、`news_v3` 的列照回已存的題材，頁面都不顯示（#676）（`llm_run_at` 存無時區 UTC，輸出 `+00:00` 結尾）。`ai.symbol_candidates` 每個標 `verified=false`，另有規則核對結果 `source_check`（[#465](https://github.com/YiCheng0608/stock-lab/issues/465)，`app.news_candidate_check`，規則版本 `ai.candidate_check_version`＝`ai-candidate-source/v2`，規則改變要升版；v2 起讀全名別名，[#475](https://github.com/YiCheng0608/stock-lab/issues/475)）：候選的代號（前後不接英數字與小數點、後面不接點、億、萬、元、%、年、月、日、季、倍、張等單位），或主檔名稱與規則關聯讀的同一組變體（去掉上市標記、ETF 舊名、控股結尾）與全名別名（[規則關聯](#規則關聯)的 `full_name_aliases.json`，例如 6412 的群光電能），出現在送出給模型的標題或摘要（前 600 字，NFKC、casefold、去掉空白）時為 `mentioned`，否則 `not_mentioned`；名稱只出現在另一檔更長的名稱或全名別名裡（華新科裡的華新；「群光電能營收」裡的群光不算 2385）不算。全部主檔名稱的變體與全名別名在 API process 內快取（`listed_name_keys`，[#475](https://github.com/YiCheng0608/stock-lab/issues/475)）：每次請求只查一列主檔名稱的彙總（依 id 串起全部名稱的雜湊），有任何一筆新增、刪除或改名時重算，所以 worker 在另一個 process 更新主檔後，下一個請求就讀到新名稱。核對只在讀取端做，不寫 DB、不加進 `symbols`，候選分數與篩選不變；正式 DB 11/04 副本上，規則關聯以外的 94 個候選有 73 個是 `mentioned`。模型常把交易所寫成同代號的另一市（[#264](https://github.com/YiCheng0608/stock-lab/issues/264)：正式 DB 1,570 個候選中 80 個），所以回傳的 `exchange` 與 `name` 依 instruments 主檔決定：模型寫的 `(exchange, symbol)` 是 `status=active` 的列時照用；否則同代號恰好只有一列 `active`（轉市的代號另一列是 `transferred`，取 `active` 那列）時，回傳那一列的 `exchange` 與 `name`，並標 `exchange_corrected=true`，前端的連結隨之指向主檔的交易所。其餘情況：模型寫的交易所有該代號的列，就用那一列的名稱（不論 `status`，`exchange_corrected=false`）；沒有，但同代號在主檔只有一列，就用那一列的交易所與名稱（`exchange_corrected=true`）。每個候選另有 `listing`（[#512](https://github.com/YiCheng0608/stock-lab/issues/512)）：用到的主檔列是 `active`／`dormant` 時為 `listed`，`delisted`／`transferred` 時為 `delisted`。主檔叫不出名稱（代號不在主檔，或同代號有多列、模型寫的交易所卻都沒有）時，改查[興櫃名冊](DATA_SOURCES.md#興櫃名冊)資料日期最新那份：有這個代號，就附名冊的簡稱，`listing=emerging`，交易所維持模型寫的（`exchange_corrected=false`）。兩者都叫不出名稱的代號不放進 `symbol_candidates`，改列在 `ai.hidden_symbol_candidates`（`exchange`、`symbol`、`reason`），供稽核，頁面不顯示：主檔有這個代號但叫不出名稱（同代號有多列、模型寫的交易所卻都沒有）時 `reason=code_ambiguous`，不查興櫃名冊；主檔與名冊都沒有時 `reason=code_unknown`。所以 `symbol_candidates` 的每一項都有 `name`。正式 DB 2026-10-29～11-05 的 news_v3 候選有 959 個，主檔沒有的 10 個全在興櫃名冊上（AC-1 分類見 #512）。前端不讀 `exchange_corrected`、不另標示更正；DB 的 `ai_symbol_candidates_json` 與寫入端不改，仍是模型原文，隱藏與名冊查找都只在讀取端做。規則命中的已核實標的仍只在 `symbols`／`instruments`。

## 6. UI 與 API 契約

- `/news` 顯示分類、來源、標題、摘要預覽、來源時間、已核實標的／題材及事實／推論狀態；unknown／conflict 顯示「待核實」。清單兩行與展開區、卡片順序、折疊與連結文案見 [UI 文案 §4](UI_COPY_SPEC.md#4-新聞卡文案與折疊)。
- **標題與摘要前綴清理**（[#523](https://github.com/YiCheng0608/stock-lab/issues/523)）：只在前端顯示時做（`cleanNewsLead`，`frontend/src/news/newsView.ts`），DB、API 與 `/news/:id` 的來源事實不改；verify 以同一規則比對頁面（`page_checks.display_title`），兩邊共用 `frontend/src/news/newsLead.cases.json` 的案例。先正規化連續空白，再從開頭重複去掉：① 符號 ■□▪▫◆◇◈●○◎◉•・‧∙★☆▲△▶►▸▷※；② 一對括號（`[]［］【】〔〕()（）`，內容 30 字內），內容含「記者」、或以「報導」「電」「新聞」結尾、或含「新聞網」時才去掉（「[FTNN新聞網]」「【時報記者郭鴻慧台北報導】」「（中央社記者潘智義新竹17日電）」「[Newtalk新聞]」）；③ 開頭的「（實習）記者某某／某某報導」（要有／、/ 或 ╱）。欄目標記（《營建股》【盤前】〈熱門股〉）、MOPS 的 [更新]、(影) 不符合 ② 而保留；去完沒有字時用原文。正式 DB 2026-11-05 副本的 7,114 則媒體新聞中，標題開頭是「■」的 1 則，署名前綴（「[FTNN新聞網]記者…／綜合報導」「【時報記者…報導】」「（中央社記者…電）」）都在摘要開頭（Yahoo奇摩股市 682、工商時報 482 則以括號開頭），所以規則同時用在標題與摘要預覽。
- `/news/:id` 顯示新資訊、來源／引用、影響、反證及可展開內文；時間品質與來源位置預設收合（#732 起不顯示版本與 raw／事件識別碼）。date-only 不顯示午夜。
- unknown 影響不使用買賣或紅綠暗示。
- 篩選包含 category、source_kind、q、symbol、theme_id、impact_direction、cursor、limit；實際支援的 query 以 API 為準。
- **關聯篩選**（[#523](https://github.com/YiCheng0608/stock-lab/issues/523)）：`/api/news` 的布林參數 `verified_only`（有已核實標的：`symbols_json` 不為空，與卡片上的標的 tag 同一份）與 `watchlist_only`（已核實標的裡至少一檔是自選股：`symbols_json` 的 `交易所:代號`，或官方公告的純代號，對到 `instruments.is_watchlisted` 為 true 的列；純代號只比代號，因為上市櫃代號不會重複）。兩個參數與 `q`、`theme_id`、`symbol` 都在 SQL 篩，篩完才去重（被篩掉的不會擋住同一群的其他則），去重、排序與總數也在 SQL 算，程式只讀這一頁（[#1961](https://github.com/YiCheng0608/stock-lab/issues/1961)）；國內、國際、官方公告三個分頁（與各自加 `verified_only`）的結果在新聞寫入後就算好存起來，開頁只讀一頁，內容相同（[清單怎麼更新](ops/SCHEDULING.md#action-tier-預算與新聞投影)，[#1978](https://github.com/YiCheng0608/stock-lab/issues/1978)），所以 cursor 分頁與 `meta.total` 都是篩選後的結果；同時給兩個等於 `watchlist_only`。自選清單在每次請求讀一次（一個查詢），不逐則查；自選清單為空時 `watchlist_only` 回 0 則。
- items/meta 明示 cursor、has_more 與 sort。response 有 `product_time` 時前端只用它，角色 unknown 就顯示待核實；完全沒有 `product_time` 的 response 才可格式化其中合法的日期欄。
- 時間以 UTC 保存、API 輸出 aware：`news_items` 的 `published_at`、`event_at`、`collected_at` 在 DB 是無時區的 UTC（不改儲存格式）；`/api/news` 與 `/api/news/{id}` 把它們輸出為 `+00:00` 結尾的 ISO 字串，頂層 `published_at`／`event_at`／`collected_at` 與 `product_time` 同值，`product_time` 對應角色因此為 known（`time_basis`／`time_precision`／`time_consistency` 的規則不變，conflict 仍為 unknown）。`display_time` 在 `time_precision=datetime` 時同為 aware UTC；`time_precision=date`（官方公告只有 `event_date`）的 `display_time` 是日期的午夜占位，不是時刻，維持無時區輸出，`event_date` 與 `product_time` 的 date 角色不做時區轉換。沒有 `published_at` 時照 §4 依序退到 `event_at`、`event_date`。前端以台北時間顯示 aware 時刻。
- 官方事件的時間換算：`events.details_json` 的 `published_at`（含 `PublishedAt`、`publication_time`、`publish_time`）與 `event_at`（含 `event_time`、`EventTime`）投影成 `news_items` 時，帶 offset（`Z`、`+08:00`）的值先換算成 UTC 再存成無時區 UTC，同一瞬間不因來源 offset 不同而存成不同值；沒有 offset 的值視為已是 UTC（與上述 DB 契約一致），所以來源給當地時間時 collector 必須先附 offset 再寫入 `details_json`，不得寫無 offset 的當地時間。只有日期、無法解析或超出日期範圍的值不是時刻：不補午夜，該角色留空並依 §4 退到下一個時間角色。`event_date` 是官方日曆日，不隨換算位移。媒體 feed 的來源時間換算見 [DATA_SOURCES](DATA_SOURCES.md)。
